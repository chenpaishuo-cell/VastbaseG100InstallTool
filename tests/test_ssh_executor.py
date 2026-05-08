#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SSH Executor 集成测试
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.ssh_executor import SSHExecutor
from utils.logger import get_logger


def _ssh_test_config():
    host = os.environ.get("TEST_HOST", "").strip()
    if not host:
        pytest.skip("未设置 TEST_HOST，跳过 SSH 集成测试")

    return {
        "host": host,
        "port": int(os.environ.get("TEST_PORT", "22")),
        "user": os.environ.get("TEST_USER", "root"),
        "password": os.environ.get("TEST_PASSWORD", ""),
    }


def test_ssh_connection():
    """测试 SSH 连接、命令执行和 sudo。"""
    logger = get_logger(level="DEBUG")
    cfg = _ssh_test_config()

    logger.info("测试 SSH 连接到 {}:{}".format(cfg["host"], cfg["port"]))

    ssh = SSHExecutor(
        host=cfg["host"],
        port=cfg["port"],
        username=cfg["user"],
        password=cfg["password"],
    )

    try:
        assert ssh.connect(), "SSH 连接失败"

        stdout, stderr, exit_code = ssh.execute("echo 'Hello from SSH'")
        logger.info("命令输出: {}".format(stdout.strip()))
        logger.info("退出码: {}".format(exit_code))
        assert exit_code == 0, "命令执行失败: {}".format(stderr)

        stdout, stderr, exit_code = ssh.execute_sudo("whoami")
        logger.info("sudo whoami: {}".format(stdout.strip()))
        assert exit_code == 0, "sudo 命令执行失败: {}".format(stderr)
        assert "root" in stdout, "sudo whoami 未返回 root"

        stdout, stderr, exit_code = ssh.execute("hostname && uname -a")
        logger.info("系统信息: {}".format(stdout.strip()))
        assert exit_code == 0, "获取系统信息失败: {}".format(stderr)
        assert stdout.strip(), "系统信息为空"
    finally:
        ssh.disconnect()

