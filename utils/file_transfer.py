#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
文件传输模块
使用 SFTP 实现本地文件上传到远程主机
"""

import os
import time
from typing import Optional, Tuple
from pathlib import Path

from utils.logger import get_logger


class FileTransfer:
    """文件传输器，使用 SFTP 上传文件"""
    
    def __init__(self, ssh_executor, project_root: str = None):
        """
        初始化文件传输器
        
        Args:
            ssh_executor: SSH 执行器实例（需要支持获取 transport）
            project_root: 项目根目录（用于定位本地 packages）
        """
        self.ssh = ssh_executor
        self.project_root = project_root or os.getcwd()
        self._sftp = None
    
    def check_local_file(self, relative_path: str) -> bool:
        """
        检查本地文件是否存在
        
        Args:
            relative_path: 相对于项目根目录的路径
            
        Returns:
            bool: 文件存在返回 True
        """
        full_path = os.path.join(self.project_root, relative_path)
        return os.path.exists(full_path)
    
    @property
    def sftp(self):
        """获取 SFTP 客户端（延迟初始化）"""
        if self._sftp is None:
            # 从 SSH client 获取 transport 并创建 SFTP
            transport = self.ssh.client.get_transport()
            self._sftp = transport.open_sftp_client()
        return self._sftp
    
    @staticmethod
    def _fmt_size(n):
        for unit in ('B', 'KB', 'MB', 'GB'):
            if n < 1024:
                return f"{n:.1f} {unit}"
            n /= 1024
        return f"{n:.1f} TB"

    def upload(self, local_path: str, remote_path: str,
               progress_callback=None) -> Tuple[bool, str]:
        """
        上传文件到远程主机，超过 3 秒后每秒打印进度

        Args:
            local_path: 本地文件路径（相对于 project_root 或绝对路径）
            remote_path: 远程目标路径
            progress_callback: 进度回调函数 (transferred, total)

        Returns:
            Tuple[bool, str]: (成功与否, 错误信息或成功消息)
        """
        full_path = os.path.join(self.project_root, local_path) \
            if not os.path.isabs(local_path) else local_path

        if not os.path.exists(full_path):
            return False, f"本地文件不存在: {full_path}"

        local_size = os.path.getsize(full_path)
        logger = get_logger()

        try:
            # 确保远程目录存在
            remote_dir = os.path.dirname(remote_path)
            try:
                self.sftp.stat(remote_dir)
            except FileNotFoundError:
                self.ssh.execute_sudo(f"mkdir -p {remote_dir}")

            filename = os.path.basename(full_path)
            transferred = [0]
            start_time = [time.time()]
            last_log = [0.0]
            logged = [False]

            def _cb(sent, _total):
                transferred[0] = sent
                elapsed = time.time() - start_time[0]
                if progress_callback:
                    progress_callback(sent, local_size)
                if elapsed >= 3 and time.time() - last_log[0] >= 1:
                    pct = sent * 100 / local_size if local_size else 0
                    speed = sent / elapsed if elapsed > 0 else 0
                    logger.info(
                        f"  {filename}: {pct:.0f}% "
                        f"({self._fmt_size(sent)}/{self._fmt_size(local_size)}) "
                        f"{self._fmt_size(speed)}/s"
                    )
                    last_log[0] = time.time()
                    logged[0] = True

            with open(full_path, 'rb') as f:
                self.sftp.putfo(f, remote_path, callback=_cb)

            elapsed = time.time() - start_time[0]
            if logged[0]:
                speed = local_size / elapsed if elapsed > 0 else 0
                logger.info(
                    f"  {filename}: 完成 "
                    f"({self._fmt_size(local_size)}, "
                    f"{elapsed:.1f}s, "
                    f"{self._fmt_size(speed)}/s)"
                )

            # 验证上传
            remote_stat = self.sftp.stat(remote_path)
            if remote_stat.st_size != local_size:
                return False, f"文件大小不匹配: 本地 {local_size}, 远程 {remote_stat.st_size}"

            return True, f"上传成功: {full_path} -> {remote_path}"

        except Exception as e:
            return False, f"上传失败: {e}"
    
    def upload_directory(self, local_dir: str, remote_dir: str,
                         progress_callback=None) -> Tuple[bool, list]:
        """
        上传整个目录到远程主机
        
        Args:
            local_dir: 本地目录路径
            remote_dir: 远程目标目录
            progress_callback: 进度回调
            
        Returns:
            Tuple[bool, list]: (整体成功与否, 各文件结果列表)
        """
        if not os.path.isdir(local_dir):
            return False, [{"error": f"本地目录不存在: {local_dir}"}]
        
        results = []
        all_success = True
        
        # 遍历本地目录
        for root, dirs, files in os.walk(local_dir):
            for filename in files:
                local_path = os.path.join(root, filename)
                
                # 计算相对路径
                rel_path = os.path.relpath(local_path, local_dir)
                remote_path = os.path.join(remote_dir, rel_path)
                
                # 上传文件
                success, message = self.upload(local_path, remote_path)
                results.append({
                    "local": local_path,
                    "remote": remote_path,
                    "success": success,
                    "message": message
                })
                
                if not success:
                    all_success = False
        
        return all_success, results
    
    def close(self):
        """关闭 SFTP 连接"""
        if self._sftp:
            self._sftp.close()
            self._sftp = None
    
    def __enter__(self):
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False
