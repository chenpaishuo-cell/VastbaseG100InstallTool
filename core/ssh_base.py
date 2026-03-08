#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SSH 底层执行框架
完全复刻原shell脚本的SSH逻辑
- 所有SSH连接使用 StrictHostKeyChecking=no
- 文件传输使用SCP，不使用SFTP
- 支持交互和非交互两种模式
"""

import subprocess
import tempfile
import time
from typing import Tuple, Optional
from pathlib import Path


class SSHBase:
    """
    SSH 底层执行框架
    
    设计原则：
    1. 所有SSH连接使用 StrictHostKeyChecking=no
    2. 文件传输使用SCP（复用22端口）
    3. expect脚本通过SSH执行，不上传临时文件
    4. 所有命令封装在shell中，让shell管理环境变量
    """
    
    def __init__(self, host: str, port: int = 22, username: str = "root", 
                 password: str = "", timeout: int = 30):
        """
        初始化 SSH 执行器
        
        Args:
            host: 主机地址
            port: SSH 端口，默认 22
            username: SSH 用户名，默认 root
            password: SSH 密码
            timeout: 连接超时时间（秒），默认 30
        """
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.timeout = timeout
        
    def _build_ssh_cmd(self, cmd: str) -> list:
        """
        构建 SSH 命令
        
        关键参数：
        - StrictHostKeyChecking=no: 不检查主机密钥
        - UserKnownHostsFile=/dev/null: 不保存主机密钥
        - BatchMode=no: 允许密码输入
        """
        return [
            "ssh",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", f"ConnectTimeout={self.timeout}",
            "-p", str(self.port),
            f"{self.username}@{self.host}",
            cmd
        ]
    
    def _build_scp_cmd(self, src: str, dst: str, upload: bool = True) -> list:
        """
        构建 SCP 命令
        
        关键参数：
        - StrictHostKeyChecking=no: 不检查主机密钥
        - UserKnownHostsFile=/dev/null: 不保存主机密钥
        - P: 指定端口
        """
        scp_cmd = [
            "scp",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", f"ConnectTimeout={self.timeout}",
            "-P", str(self.port)
        ]
        
        if upload:
            scp_cmd.extend([src, f"{self.username}@{self.host}:{dst}"])
        else:
            scp_cmd.extend([f"{self.username}@{self.host}:{src}", dst])
        
        return scp_cmd
    
    def _run_with_password(self, cmd: list, input_text: Optional[str] = None, 
                           timeout: Optional[int] = None) -> Tuple[str, str, int]:
        """
        执行命令并自动输入密码（如果需要）
        
        Args:
            cmd: 命令列表
            input_text: 要输入的文本（如密码）
            timeout: 超时时间
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        try:
            exec_timeout = timeout if timeout else self.timeout
            
            # 如果有密码，使用 sshpass 自动输入
            if self.password and input_text is None:
                # 使用 sshpass 自动输入密码
                full_cmd = ["sshpass", "-p", self.password] + cmd
            else:
                full_cmd = cmd
            
            result = subprocess.run(
                full_cmd,
                input=input_text,
                capture_output=True,
                text=True,
                timeout=exec_timeout
            )
            
            return result.stdout, result.stderr, result.returncode
            
        except subprocess.TimeoutExpired:
            return "", f"命令执行超时（{exec_timeout}秒）", -1
        except Exception as e:
            return "", f"命令执行失败: {str(e)}", -1
    
    def execute_command(self, cmd: str, timeout: Optional[int] = None) -> Tuple[str, str, int]:
        """
        执行无需交互的shell命令
        
        Args:
            cmd: 要执行的shell命令
            timeout: 超时时间（秒）
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
            
        示例:
            >>> ssh = SSHBase(host="192.168.1.100", username="root", password="password")
            >>> stdout, stderr, code = ssh.execute_command("ls /tmp")
            >>> print(stdout)
        """
        ssh_cmd = self._build_ssh_cmd(cmd)
        return self._run_with_password(ssh_cmd, timeout=timeout)
    
    def execute_interactive(self, cmd: str, expect_patterns: dict, 
                            timeout: int = 600) -> Tuple[str, str, int]:
        """
        执行需要交互的命令（如gs_preinstall、gs_install）
        
        Args:
            cmd: 要执行的shell命令
            expect_patterns: {"pattern": "response", ...}
                            例如：{"Password:": "mypassword\n", "Are you sure": "yes\n"}
            timeout: 超时时间（秒）
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
            
        设计原理：
        - 将expect脚本上传到远程服务器
        - 在远程服务器上直接执行expect脚本
        - 不使用嵌套SSH，避免shell解析问题
        """
        import os
        
        # 构建 expect 匹配规则
        expect_rules = []
        for pattern, response in expect_patterns.items():
            # 转义单引号
            pattern_escaped = pattern.replace("'", "'\\''")
            response_escaped = response.replace("'", "'\\''")
            expect_rules.append(f'"{pattern_escaped}" {{ send "{response_escaped}" }}')
        
        expect_rules_str = "\n        ".join(expect_rules)
        
        # 构建 expect 脚本
        expect_script = f'''#!/usr/bin/expect -f
set timeout {timeout}
log_user 1

spawn {cmd}

expect {{
        {expect_rules_str}
        eof {{
            puts "\\n命令执行完成"
        }}
        timeout {{
            puts "\\n错误: 命令执行超时"
            exit 1
        }}
}}

catch wait result
set exit_code [lindex $result 3]
exit $exit_code
'''
        
        # 创建本地临时expect脚本
        with tempfile.NamedTemporaryFile(mode='w', suffix='.exp', delete=False) as f:
            f.write(expect_script)
            local_script_path = f.name
        
        remote_script_path = f"/tmp/expect_script_{int(time.time())}.exp"
        
        try:
            # 1. 上传expect脚本到远程服务器
            upload_success = self.upload_file_scp(local_script_path, remote_script_path)
            if not upload_success:
                return "", "上传expect脚本失败", -1
            
            # 2. 在远程服务器上赋予执行权限
            _, _, code = self.execute_command(f"chmod +x {remote_script_path}")
            if code != 0:
                return "", "赋予执行权限失败", -1
            
            # 3. 在远程服务器上执行expect脚本
            stdout, stderr, code = self.execute_command(
                f"expect -f {remote_script_path}",
                timeout=timeout
            )
            
            return stdout, stderr, code
            
        finally:
            # 4. 清理远程临时文件
            self.execute_command(f"rm -f {remote_script_path}", timeout=10)
            
            # 5. 清理本地临时文件
            if os.path.exists(local_script_path):
                os.unlink(local_script_path)
    def upload_file_scp(self, local_path: str, remote_path: str, 
                        timeout: Optional[int] = None) -> bool:
        """
        使用SCP上传文件（复用22端口）
        
        Args:
            local_path: 本地文件路径
            remote_path: 远程目标路径
            timeout: 超时时间（秒）
            
        Returns:
            bool: 上传成功返回 True
            
        示例:
            >>> result = ssh.upload_file_scp("/tmp/file.txt", "/tmp/file.txt")
            >>> assert result, "上传失败"
        """
        if not Path(local_path).exists():
            print(f"错误: 本地文件不存在 - {local_path}")
            return False
        
        scp_cmd = self._build_scp_cmd(local_path, remote_path, upload=True)
        _, stderr, code = self._run_with_password(scp_cmd, timeout=timeout)
        
        if code == 0:
            print(f"✓ SCP上传成功: {local_path} -> {remote_path}")
            return True
        else:
            print(f"✗ SCP上传失败: {stderr}")
            return False
    
    def download_file_scp(self, remote_path: str, local_path: str,
                          timeout: Optional[int] = None) -> bool:
        """
        使用SCP下载文件
        
        Args:
            remote_path: 远程文件路径
            local_path: 本地目标路径
            timeout: 超时时间（秒）
            
        Returns:
            bool: 下载成功返回 True
            
        示例:
            >>> result = ssh.download_file_scp("/tmp/file.txt", "/tmp/file.txt")
            >>> assert result, "下载失败"
        """
        # 确保本地目录存在
        local_dir = Path(local_path).parent
        local_dir.mkdir(parents=True, exist_ok=True)
        
        scp_cmd = self._build_scp_cmd(remote_path, local_path, upload=False)
        _, stderr, code = self._run_with_password(scp_cmd, timeout=timeout)
        
        if code == 0:
            return True
        else:
            print(f"SCP下载失败: {stderr}")
            return False
    
    def test_connection(self) -> bool:
        """
        测试SSH连接
        
        Returns:
            bool: 连接成功返回 True
        """
        stdout, stderr, code = self.execute_command("echo 'SSH连接测试成功'")
        
        if code == 0 and "SSH连接测试成功" in stdout:
            print(f"✓ SSH连接成功: {self.username}@{self.host}:{self.port}")
            return True
        else:
            print(f"✗ SSH连接失败: {stderr}")
            return False


if __name__ == "__main__":
    # 简单测试
    import sys
    
    if len(sys.argv) < 4:
        print("用法: python ssh_base.py <host> <username> <password>")
        sys.exit(1)
    
    host = sys.argv[1]
    username = sys.argv[2]
    password = sys.argv[3]
    
    ssh = SSHBase(host=host, username=username, password=password)
    
    # 测试连接
    if ssh.test_connection():
        print("\n测试非交互命令:")
        stdout, stderr, code = ssh.execute_command("ls /tmp && whoami")
        print(f"输出: {stdout}")
        print(f"错误: {stderr}")
        print(f"退出码: {code}")
    else:
        print("连接测试失败")
        sys.exit(1)
