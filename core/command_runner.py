#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
命令封装层
封装常用系统命令，提供高层 API
"""

from typing import Tuple
from pathlib import Path
from .ssh_executor import SSHExecutor


class CommandRunner:
    """命令执行器，封装常用系统命令"""
    
    def __init__(self, ssh_executor: SSHExecutor):
        """
        初始化命令执行器
        
        Args:
            ssh_executor: SSH 执行器实例
        """
        self.ssh = ssh_executor
    
    def _run(self, cmd: str, sudo: bool = False, timeout: int = None) -> Tuple[str, str, int]:
        """
        执行命令的内部方法
        
        Args:
            cmd: 命令字符串
            sudo: 是否使用 sudo 执行
            timeout: 超时时间
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        if sudo:
            return self.ssh.execute_sudo(cmd, timeout=timeout)
        return self.ssh.execute(cmd, timeout=timeout)
    
    def mkdir(self, path: str, mode: str = "755", sudo: bool = False) -> Tuple[str, str, int]:
        """
        创建目录（支持递归创建）
        
        Args:
            path: 目录路径
            mode: 权限模式，默认 755
            sudo: 是否使用 sudo
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        cmd = f"mkdir -p -m {mode} {path}"
        return self._run(cmd, sudo=sudo)
    
    def chmod(self, path: str, mode: str, recursive: bool = False, 
              sudo: bool = False) -> Tuple[str, str, int]:
        """
        修改文件/目录权限
        
        Args:
            path: 文件/目录路径
            mode: 权限模式
            recursive: 是否递归修改
            sudo: 是否使用 sudo
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        recursive_flag = "-R" if recursive else ""
        cmd = f"chmod {recursive_flag} {mode} {path}"
        return self._run(cmd, sudo=sudo)
    
    def chown(self, path: str, owner: str, group: str = None, 
              recursive: bool = False, sudo: bool = False) -> Tuple[str, str, int]:
        """
        修改文件/目录所有者
        
        Args:
            path: 文件/目录路径
            owner: 所有者
            group: 所属组，None 时不指定
            recursive: 是否递归修改
            sudo: 是否使用 sudo
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        recursive_flag = "-R" if recursive else ""
        owner_group = f"{owner}:{group}" if group else owner
        cmd = f"chown {recursive_flag} {owner_group} {path}"
        return self._run(cmd, sudo=sudo)
    
    def cp(self, src: str, dst: str, recursive: bool = False, 
           sudo: bool = False) -> Tuple[str, str, int]:
        """
        复制文件/目录
        
        Args:
            src: 源路径
            dst: 目标路径
            recursive: 是否递归复制
            sudo: 是否使用 sudo
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        recursive_flag = "-r" if recursive else ""
        cmd = f"cp {recursive_flag} {src} {dst}"
        return self._run(cmd, sudo=sudo)
    
    def rm(self, path: str, recursive: bool = False, force: bool = False, 
           sudo: bool = False) -> Tuple[str, str, int]:
        """
        删除文件/目录
        
        Args:
            path: 文件/目录路径
            recursive: 是否递归删除
            force: 是否强制删除
            sudo: 是否使用 sudo
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        flags = []
        if recursive:
            flags.append("-r")
        if force:
            flags.append("-f")
        flag_str = " ".join(flags)
        cmd = f"rm {flag_str} {path}".strip()
        return self._run(cmd, sudo=sudo)
    
    def mv(self, src: str, dst: str, sudo: bool = False) -> Tuple[str, str, int]:
        """
        移动/重命名文件/目录
        
        Args:
            src: 源路径
            dst: 目标路径
            sudo: 是否使用 sudo
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        cmd = f"mv {src} {dst}"
        return self._run(cmd, sudo=sudo)
    
    def extract_tar(self, archive: str, dest: str, gzip: bool = True, 
                    sudo: bool = False) -> Tuple[str, str, int]:
        """
        解压 tar 包
        
        Args:
            archive: 压缩包路径
            dest: 目标目录
            gzip: 是否为 gzip 压缩
            sudo: 是否使用 sudo
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        z_flag = "z" if gzip else ""
        cmd = f"tar -x{z_flag}f {archive} -C {dest}"
        return self._run(cmd, sudo=sudo)
    
    def create_user(self, username: str, password: str = None, 
                    shell: str = "/bin/bash", sudo: bool = True) -> Tuple[str, str, int]:
        """
        创建用户
        
        Args:
            username: 用户名
            password: 密码，None 则不设置
            shell: 登录 shell
            sudo: 是否使用 sudo
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        cmd = f"useradd -m -s {shell} {username}"
        stdout, stderr, exit_code = self._run(cmd, sudo=sudo)
        
        if exit_code == 0 and password:
            # 设置用户密码
            cmd = f"echo '{username}:{password}' | chpasswd"
            stdout, stderr, exit_code = self._run(cmd, sudo=sudo)
        
        return stdout, stderr, exit_code
    
    def create_group(self, groupname: str, sudo: bool = True) -> Tuple[str, str, int]:
        """
        创建用户组
        
        Args:
            groupname: 组名
            sudo: 是否使用 sudo
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        cmd = f"groupadd {groupname}"
        return self._run(cmd, sudo=sudo)
    
    def add_user_to_group(self, username: str, groupname: str, 
                          sudo: bool = True) -> Tuple[str, str, int]:
        """
        将用户添加到组
        
        Args:
            username: 用户名
            groupname: 组名
            sudo: 是否使用 sudo
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        cmd = f"usermod -aG {groupname} {username}"
        return self._run(cmd, sudo=sudo)
    
    def file_exists(self, path: str) -> bool:
        """
        检查文件是否存在
        
        Args:
            path: 文件路径
            
        Returns:
            bool: 存在返回 True
        """
        cmd = f"test -e {path}"
        _, _, exit_code = self._run(cmd)
        return exit_code == 0
    
    def directory_exists(self, path: str) -> bool:
        """
        检查目录是否存在
        
        Args:
            path: 目录路径
            
        Returns:
            bool: 存在返回 True
        """
        cmd = f"test -d {path}"
        _, _, exit_code = self._run(cmd)
        return exit_code == 0
