#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Expect 交互处理器
封装 expect 自动应答功能
"""

import tempfile
from typing import Tuple, Optional
from pathlib import Path


class ExpectHandler:
    """Expect 交互处理器"""
    
    def __init__(self, ssh_executor):
        """
        初始化 Expect 处理器
        
        Args:
            ssh_executor: SSH 执行器实例
        """
        self.ssh = ssh_executor
    
    def run_expect_script(
        self, 
        script_content: str, 
        timeout: int = 600,
        remote_tmp_dir: str = "/tmp"
    ) -> Tuple[str, str, int]:
        """
        执行 expect 脚本
        
        Args:
            script_content: expect 脚本内容
            timeout: 超时时间（秒）
            remote_tmp_dir: 远程临时目录
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        # 创建远程临时文件
        script_path = f"{remote_tmp_dir}/expect_script_{id(self)}.exp"
        
        # 上传脚本
        upload_cmd = f"cat > {script_path} << 'EXPECT_SCRIPT_EOF'\n{script_content}\nEXPECT_SCRIPT_EOF"
        stdout, stderr, exit_code = self.ssh.execute(upload_cmd, timeout=30)
        
        if exit_code != 0:
            return "", f"上传 expect 脚本失败: {stderr}", -1
        
        # 赋予执行权限
        self.ssh.execute(f"chmod +x {script_path}", timeout=10)
        
        # 执行脚本
        cmd = f"expect -f {script_path}"
        stdout, stderr, exit_code = self.ssh.execute(cmd, timeout=timeout)
        
        # 清理临时文件
        self.ssh.execute(f"rm -f {script_path}", timeout=10)
        
        # 修复:检查stdout中是否包含成功标志
        if "Preinstallation succeeded" in stdout or "Installation succeeded" in stdout or "安装成功" in stdout:
            return stdout, stderr, 0
        
        return stdout, stderr, exit_code
    
    def gs_preinstall_interact(
        self,
        script_dir: str,
        username: str,
        groupname: str,
        xml_path: str,
        log_path: str,
        env_file: str,
        user_password: str = "Vastbase@123",
        timeout: int = 600
    ) -> Tuple[str, str, int]:
        """
        gs_preinstall 交互
        
        Args:
            script_dir: 脚本所在目录
            username: 数据库用户名
            groupname: 数据库组名
            xml_path: XML 配置文件路径
            log_path: 日志文件路径
            env_file: 环境变量文件路径
            user_password: 用户密码
            timeout: 超时时间（秒）
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        script = f'''#!/usr/bin/expect -f
set timeout {timeout}

log_user 1

spawn bash -c "cd {script_dir} && ./gs_preinstall -U {username} -G {groupname} -X {xml_path} --sep-env-file={env_file} -l {log_path}"

expect {{
    "Are you sure you want to create the user" {{
        send "yes\\r"
        exp_continue
    }}
    "Password:" {{
        send "{user_password}\\r"
        exp_continue
    }}
    "Please enter password" {{
        send "{user_password}\\r"
        exp_continue
    }}
    "Preinstallation succeeded" {{
        puts "\\n预安装成功"
        exit 0
    }}
    "Installation environment contains some warning messages" {{
        puts "\\n检测到环境警告，继续执行"
        exp_continue
    }}
    timeout {{
        puts "\\n错误: 预安装超时"
        exit 1
    }}
    eof {{
        puts "\\n预安装完成"
    }}
}}

catch wait result
set exit_code [lindex $result 3]
if {{$exit_code != 0}} {{
    puts "\\n预安装进程异常退出: $exit_code"
    exit 1
}}
exit 0
'''
        return self.run_expect_script(script, timeout=timeout)
    
    def gs_install_interact(
        self,
        script_dir: str,
        xml_path: str,
        db_password: str,
        db_compatibility: str = "A",
        encoding: str = "UTF8",
        locale: str = "en_US.UTF8",
        max_process_memory: str = "12GB",
        timeout: int = 1200
    ) -> Tuple[str, str, int]:
        """
        gs_install 交互
        
        Args:
            script_dir: 脚本所在目录
            xml_path: XML 配置文件路径
            db_password: 数据库密码
            db_compatibility: 数据库兼容模式（A/B/C/PG）
            encoding: 编码
            locale: 区域设置
            max_process_memory: 最大进程内存
            timeout: 超时时间（秒）
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        script = f'''#!/usr/bin/expect -f
set timeout {timeout}
log_user 1

spawn bash -c "su - vastbase -c \\"source ~/.Vastbase && cd {script_dir} && ./gs_install -X {xml_path} --gsinit-parameter=--encoding={encoding} --gsinit-parameter=--locale={locale} --gsinit-parameter=--dbcompatibility={db_compatibility} --dn-guc=max_process_memory={max_process_memory}\\"" 

expect {{
    "Please enter password for database:" {{
        send "{db_password}\\r"
        exp_continue
    }}
    "Please repeat for database:" {{
        send "{db_password}\\r"
        exp_continue
    }}
    "Password:" {{
        send "{db_password}\\r"
        exp_continue
    }}
    "Cluster installation is completed" {{
        puts "\\n数据库安装初步完成，等待初始化完成..."
        exp_continue
    }}
    "continue" {{
        send "yes\\r"
        exp_continue
    }}
    timeout {{
        puts "\\n错误: 安装过程超时"
        exit 1
    }}
    eof {{
        puts "\\n安装进程结束"
    }}
}}

catch wait result
set exit_code [lindex $result 3]
if {{$exit_code != 0}} {{
    puts "\\n安装进程异常退出: $exit_code"
    exit 1
}}
exit 0
'''
        return self.run_expect_script(script, timeout=timeout)
    
    def run_command_as_user(
        self,
        username: str,
        command: str,
        timeout: int = 300
    ) -> Tuple[str, str, int]:
        """
        以指定用户身份执行命令
        
        Args:
            username: 用户名
            command: 要执行的命令
            timeout: 超时时间（秒）
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        cmd = f'su - {username} -c "{command}"'
        return self.ssh.execute(cmd, timeout=timeout)
