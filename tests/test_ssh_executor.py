#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SSH Executor 单元测试
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.ssh_executor import SSHExecutor
from utils.logger import get_logger


def test_ssh_connection():
    """测试 SSH 连接"""
    logger = get_logger(level="DEBUG")
    
    # 测试参数（从环境变量或命令行获取）
    host = os.environ.get("TEST_HOST", "192.168.1.113")
    port = int(os.environ.get("TEST_PORT", "22"))
    user = os.environ.get("TEST_USER", "root")
    password = os.environ.get("TEST_PASSWORD", "Vast@2026")
    
    logger.info(f"测试 SSH 连接到 {host}:{port}")
    
    ssh = SSHExecutor(
        host=host,
        port=port,
        username=user,
        password=password
    )
    
    # 测试连接
    if not ssh.connect():
        logger.error("SSH 连接失败")
        return False
    
    logger.info("SSH 连接成功")
    
    # 测试执行命令
    stdout, stderr, exit_code = ssh.execute("echo 'Hello from SSH'")
    logger.info(f"命令输出: {stdout.strip()}")
    logger.info(f"退出码: {exit_code}")
    
    if exit_code != 0:
        logger.error(f"命令执行失败: {stderr}")
        return False
    
    # 测试 sudo 命令
    stdout, stderr, exit_code = ssh.execute_sudo("whoami")
    logger.info(f"sudo whoami: {stdout.strip()}")
    
    if "root" not in stdout:
        logger.error("sudo 命令执行失败")
        return False
    
    # 测试获取系统信息
    stdout, stderr, exit_code = ssh.execute("hostname && uname -a")
    logger.info(f"系统信息: {stdout}")
    
    # 关闭连接
    ssh.disconnect()
    logger.info("SSH 连接已关闭")
    
    return True


if __name__ == "__main__":
    success = test_ssh_connection()
    sys.exit(0 if success else 1)
