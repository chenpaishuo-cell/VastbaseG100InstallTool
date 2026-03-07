#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SSH 通用执行框架
使用 paramiko 库实现 SSH 连接和命令执行
"""

import time
import paramiko
from typing import Tuple, Optional


class SSHExecutor:
    """SSH 执行器，支持密码认证和 sudo 命令"""
    
    def __init__(self, host: str, port: int = 22, username: str = "root", 
                 password: str = "", timeout: int = 30):
        """
        初始化 SSH 执行器
        
        Args:
            host: 主机地址（支持 localhost/127.0.0.1 用于本地执行）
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
        self.client: Optional[paramiko.SSHClient] = None
        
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
                password=self.password,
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
        if self.client:
            self.client.close()
            self.client = None
    
    def execute(self, cmd: str, timeout: Optional[int] = None) -> Tuple[str, str, int]:
        """
        执行命令并返回结果
        
        Args:
            cmd: 要执行的命令
            timeout: 命令执行超时时间（秒），None 使用默认超时
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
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
            
            return stdout_str, stderr_str, exit_code
        except Exception as e:
            return "", str(e), -1
    
    def execute_sudo(self, cmd: str, sudo_password: Optional[str] = None, 
                     timeout: Optional[int] = None) -> Tuple[str, str, int]:
        """
        执行 sudo 命令，自动处理密码输入
        
        Args:
            cmd: 要执行的命令（不需要加 sudo 前缀）
            sudo_password: sudo 密码，None 时使用 SSH 密码
            timeout: 命令执行超时时间（秒）
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        password = sudo_password if sudo_password else self.password
        sudo_cmd = f"sudo -S {cmd}"
        
        if not self.client:
            if not self.connect():
                return "", "SSH 连接未建立", -1
        
        try:
            exec_timeout = timeout if timeout else self.timeout
            stdin, stdout, stderr = self.client.exec_command(sudo_cmd, timeout=exec_timeout)
            
            # 输入 sudo 密码
            if password:
                stdin.write(f"{password}\n")
                stdin.flush()
            
            stdout_str = stdout.read().decode('utf-8', errors='replace')
            stderr_str = stderr.read().decode('utf-8', errors='replace')
            exit_code = stdout.channel.recv_exit_status()
            
            return stdout_str, stderr_str, exit_code
        except Exception as e:
            return "", str(e), -1
    
    def __enter__(self):
        """上下文管理器入口"""
        self.connect()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口"""
        self.disconnect()
        return False
