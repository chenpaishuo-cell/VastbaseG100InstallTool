#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
文件传输模块
实现本地文件上传到远程主机
"""

import os
from typing import Tuple
from utils.logger import get_logger


class FileTransfer:
    """文件传输类"""
    
    def __init__(self, ssh_executor, project_root: str = None):
        """
        初始化文件传输器
        
        Args:
            ssh_executor: SSH 执行器实例
            project_root: 项目根目录路径
        """
        self.ssh = ssh_executor
        self.logger = get_logger()
        self.project_root = project_root or os.getcwd()
    
    def _resolve_local_path(self, path: str) -> str:
        """
        解析本地路径（支持相对路径）
        
        Args:
            path: 文件路径（相对或绝对）
            
        Returns:
            str: 绝对路径
        """
        if os.path.isabs(path):
            return path
        return os.path.join(self.project_root, path)
    
    def upload(self, local_path: str, remote_path: str, timeout: int = 300) -> Tuple[str, str, int]:
        """
        上传文件到远程主机
        
        Args:
            local_path: 本地文件路径
            remote_path: 远程目标路径
            timeout: 超时时间（秒）
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, return_code)
        """
        local_abs = self._resolve_local_path(local_path)
        
        if not os.path.exists(local_abs):
            self.logger.error(f"本地文件不存在: {local_abs}")
            return "", f"本地文件不存在: {local_abs}", 1
        
        file_size = os.path.getsize(local_abs)
        self.logger.info(f"上传文件: {local_path} -> {remote_path} ({file_size / 1024 / 1024:.2f} MB)")
        
        # 使用 SSH 执行器的 SCP 上传功能
        return self.ssh.upload_file(local_abs, remote_path, timeout=timeout)
    
    def upload_package(self, local_path: str, remote_dir: str) -> bool:
        """
        上传安装包到远程目录
        
        Args:
            local_path: 本地安装包路径（相对或绝对）
            remote_dir: 远程目标目录
            
        Returns:
            bool: 成功返回 True
        """
        local_abs = self._resolve_local_path(local_path)
        
        if not os.path.exists(local_abs):
            self.logger.error(f"安装包不存在: {local_abs}")
            return False
        
        filename = os.path.basename(local_abs)
        remote_path = f"{remote_dir}/{filename}"
        
        stdout, stderr, code = self.upload(local_abs, remote_path)
        
        if code != 0:
            self.logger.error(f"上传失败: {stderr}")
            return False
        
        self.logger.info(f"安装包已上传: {remote_path}")
        return True
    
    def check_local_file(self, path: str) -> bool:
        """
        检查本地文件是否存在
        
        Args:
            path: 文件路径
            
        Returns:
            bool: 存在返回 True
        """
        local_abs = self._resolve_local_path(path)
        exists = os.path.exists(local_abs)
        
        if exists:
            size = os.path.getsize(local_abs)
            self.logger.debug(f"本地文件存在: {local_abs} ({size / 1024 / 1024:.2f} MB)")
        else:
            self.logger.warning(f"本地文件不存在: {local_abs}")
        
        return exists
