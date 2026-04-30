#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SSH 通用执行框架
使用 paramiko 库实现 SSH 连接和命令执行
"""

import io
import os
import time
import warnings

warnings.filterwarnings(
    "ignore",
    message="Python 3.6 is no longer supported by the Python core team.*",
)

import paramiko
from typing import Tuple, Optional


class SSHExecutor:
    """SSH 执行器，支持密码认证和 sudo 命令"""
    
    def __init__(self, host: str, port: int = 22, username: str = "root",
                 password: str = "", pkey=None, timeout: int = 30):
        """
        初始化 SSH 执行器

        Args:
            host: 主机地址（支持 localhost/127.0.0.1 用于本地执行）
            port: SSH 端口，默认 22
            username: SSH 用户名，默认 root
            password: SSH 密码
            pkey: paramiko PKey 对象，用于密钥认证
            timeout: 连接超时时间（秒），默认 30
        """
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.pkey = pkey
        self.timeout = timeout
        self.client: Optional[paramiko.SSHClient] = None
        self.sftp: Optional[paramiko.SFTPClient] = None
        self.sftp: Optional[paramiko.SFTPClient] = None
        
    def connect(self) -> bool:
        """
        建立 SSH 连接
        
        Returns:
            bool: 连接成功返回 True，否则返回 False
        """
        try:
            self.client = paramiko.SSHClient()
            self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            self.client.connect(
                hostname=self.host,
                port=self.port,
                username=self.username,
                password=self.password if not self.pkey else None,
                pkey=self.pkey,
                timeout=self.timeout,
                allow_agent=False,
                look_for_keys=False
            )
            return True
        except Exception as e:
            print(f"SSH 连接失败: {e}")
            return False
    
    def disconnect(self) -> None:
        """关闭 SSH 连接"""
        if self.sftp:
            self.sftp.close()
            self.sftp = None
        if self.client:
            self.client.close()
            self.client = None
    
    def _get_sftp(self) -> paramiko.SFTPClient:
        """
        获取 SFTP 客户端
        
        Returns:
            paramiko.SFTPClient: SFTP 客户端
        """
        if not self.sftp:
            if not self.client:
                self.connect()
            self.sftp = self.client.open_sftp()
        return self.sftp
    
    def upload_file(self, local_path: str, remote_path: str, 
                    timeout: int = 300) -> Tuple[str, str, int]:
        """
        上传文件到远程主机
        
        Args:
            local_path: 本地文件路径
            remote_path: 远程目标路径
            timeout: 超时时间（秒），默认 300
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        try:
            if not self.client:
                if not self.connect():
                    return "", "SSH 连接未建立", -1
            
            # 确保远程目录存在
            remote_dir = os.path.dirname(remote_path)
            if remote_dir:
                self.execute_sudo(f"mkdir -p {remote_dir}")
            
            # 获取文件大小用于进度显示
            file_size = os.path.getsize(local_path)
            transferred = [0]  # 使用列表便于回调修改
            
            def callback(transferred_bytes, total_bytes):
                transferred[0] = transferred_bytes
                if transferred_bytes % (100 * 1024 * 1024) == 0:  # 每 100MB 输出一次
                    percent = (transferred_bytes / total_bytes * 100) if total_bytes > 0 else 0
                    print(f"上传进度: {percent:.1f}% ({transferred_bytes / 1024 / 1024:.2f} MB / {total_bytes / 1024 / 1024:.2f} MB)")
            
            # 使用 SFTP 上传
            sftp = self._get_sftp()
            sftp.put(local_path, remote_path, callback=callback)
            
            # 设置文件权限
            self.execute_sudo(f"chmod 644 {remote_path}")
            
            return f"文件已上传: {remote_path}", "", 0
            
        except Exception as e:
            return "", f"上传失败: {str(e)}", -1

    def download_file(self, remote_path: str, local_path: str,
                      timeout: int = 300) -> Tuple[str, str, int]:
        """从远程主机下载文件"""
        try:
            if not self.client:
                if not self.connect():
                    return "", "SSH 连接未建立", -1
            local_dir = os.path.dirname(local_path)
            if local_dir:
                os.makedirs(local_dir, exist_ok=True)
            sftp = self._get_sftp()
            sftp.get(remote_path, local_path)
            return f"文件已下载: {local_path}", "", 0
        except Exception as e:
            return "", f"下载失败: {str(e)}", -1

    @staticmethod
    def _log_result(cmd: str, stdout_str: str, stderr_str: str, exit_code: int):
        from utils.logger import get_logger
        logger = get_logger()
        # trim for readability: skip logging empty outputs
        if stdout_str.strip():
            for line in stdout_str.splitlines():
                logger.debug(f"[cmd] {line}")
        if stderr_str.strip():
            for line in stderr_str.splitlines():
                logger.debug(f"[cmd-err] {line}")
        if exit_code != 0:
            logger.debug(f"[cmd-exit] rc={exit_code} | {cmd.strip()[:120]}")

    def execute(self, cmd: str, timeout: Optional[int] = None) -> Tuple[str, str, int]:
        """
        执行命令并返回结果
        """
        if not self.client:
            if not self.connect():
                return "", "SSH 连接未建立", -1

        try:
            exec_timeout = timeout if timeout else self.timeout
            stdin, stdout, stderr = self.client.exec_command(cmd, timeout=exec_timeout)

            stdout_str = stdout.read().decode('utf-8', errors='replace')
            stderr_str = stderr.read().decode('utf-8', errors='replace')
            exit_code = stdout.channel.recv_exit_status()

            self._log_result(cmd, stdout_str, stderr_str, exit_code)
            return stdout_str, stderr_str, exit_code
        except Exception as e:
            return "", str(e), -1
    
    def execute_sudo(self, cmd: str, sudo_password: Optional[str] = None,
                     timeout: Optional[int] = None) -> Tuple[str, str, int]:
        """
        执行 sudo 命令，自动处理密码输入
        """
        password = sudo_password if sudo_password else self.password
        sudo_cmd = f"sudo -S {cmd}"

        if not self.client:
            if not self.connect():
                return "", "SSH 连接未建立", -1

        try:
            exec_timeout = timeout if timeout else self.timeout
            stdin, stdout, stderr = self.client.exec_command(sudo_cmd, timeout=exec_timeout)

            if password:
                stdin.write(f"{password}\n")
                stdin.flush()

            stdout_str = stdout.read().decode('utf-8', errors='replace')
            stderr_str = stderr.read().decode('utf-8', errors='replace')
            exit_code = stdout.channel.recv_exit_status()

            self._log_result(cmd, stdout_str, stderr_str, exit_code)
            return stdout_str, stderr_str, exit_code
        except Exception as e:
            return "", str(e), -1
    
    def execute_interactive(self, cmd, prompts, timeout=600, log_prefix=""):
        # type: (str, list, int, str) -> Tuple[str, str, int]
        """
        执行交互式命令，实时流式输出并自动应答。

        Args:
            cmd: 要执行的 shell 命令
            prompts: [(pattern, response), ...] 应答规则列表
            timeout: 总超时（秒）
            log_prefix: 每行日志前缀，空则不实时打印

        Returns:
            (full_stdout, stderr_str, exit_code)
        """
        if not self.client:
            if not self.connect():
                return "", "SSH 连接未建立", -1

        full_output = []
        exit_code = -1
        try:
            stdin, stdout, stderr = self.client.exec_command(
                cmd, timeout=timeout, get_pty=True
            )
            channel = stdout.channel
            channel.set_combine_stderr(True)

            buf = ""
            deadline = time.time() + timeout

            while True:
                if time.time() > deadline:
                    channel.close()
                    return "".join(full_output), "command timed out", -1

                if channel.recv_ready():
                    data = channel.recv(4096).decode("utf-8", errors="replace")
                    if not data:
                        break
                    buf += data
                    full_output.append(data)

                    if log_prefix:
                        from utils.logger import get_logger
                        _lg = get_logger()
                        for line in data.splitlines():
                            if line.strip():
                                _lg.info("[{}] {}".format(log_prefix, line))

                    for pattern, response in prompts:
                        if pattern in buf:
                            actual = response(buf) if callable(response) else response
                            stdin.write(actual + "\n")
                            stdin.flush()
                            idx = buf.index(pattern) + len(pattern)
                            buf = buf[idx:]
                            break

                elif channel.exit_status_ready():
                    while channel.recv_ready():
                        data = channel.recv(4096).decode("utf-8", errors="replace")
                        if data:
                            full_output.append(data)
                            if log_prefix:
                                from utils.logger import get_logger
                                _lg = get_logger()
                                for line in data.splitlines():
                                    if line.strip():
                                        _lg.info("[{}] {}".format(log_prefix, line))
                    exit_code = channel.recv_exit_status()
                    break
                else:
                    time.sleep(0.1)

        except Exception as e:
            return "".join(full_output) if full_output else "", str(e), -1

        return "".join(full_output), "", exit_code

    def __enter__(self):
        """上下文管理器入口"""
        self.connect()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口"""
        self.disconnect()
        return False


def connect_dbuser(ssh_executor, username, config, logger):
    """
    建立 dbuser SSH 会话。

    优先使用 gs_preinstall 生成的 SSH 密钥 (id_om, Ed25519) 认证，
    回退到密码认证（先重置 faillock）。

    Args:
        ssh_executor: root SSH 会话
        username: dbuser 用户名
        config: 配置字典（需要 OS_PASSWORD）
        logger: 日志实例

    Returns:
        SSHExecutor: 已连接的 dbuser SSH 会话

    Raises:
        RuntimeError: 所有认证方式均失败
    """
    key_path = f"/home/{username}/.ssh/id_om"
    stdout, _, code = ssh_executor.execute(f"cat {key_path} 2>/dev/null")

    if code == 0 and "BEGIN" in stdout:
        try:
            pkey = paramiko.Ed25519Key.from_private_key(io.StringIO(stdout))
            dbuser_ssh = SSHExecutor(
                host=ssh_executor.host, port=ssh_executor.port,
                username=username, pkey=pkey,
            )
            if dbuser_ssh.connect():
                logger.info("dbuser SSH 密钥认证成功")
                return dbuser_ssh
        except Exception as e:
            logger.warning(f"SSH 密钥认证失败: {e}")

    # 回退到密码认证
    db_password = config.get('OS_PASSWORD', '')
    ssh_executor.execute_sudo(f"faillock --user {username} --reset 2>/dev/null || true")
    logger.info("尝试 dbuser SSH 密码认证...")
    dbuser_ssh = SSHExecutor(
        host=ssh_executor.host, port=ssh_executor.port,
        username=username, password=db_password,
    )
    if dbuser_ssh.connect():
        return dbuser_ssh

    raise RuntimeError(f"dbuser ({username}) SSH 连接失败: {ssh_executor.host}")
