#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SSH Executor 集成测试
"""

import os
import sys
import logging
import shutil

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.ssh_executor import SSHExecutor
import utils.logger as logger_module
from utils.logger import get_logger


class _FakeChannel:
    def __init__(self, exit_code):
        self._exit_code = exit_code

    def recv_exit_status(self):
        return self._exit_code


class _FakeStream:
    def __init__(self, data, exit_code=0):
        self._data = data.encode("utf-8")
        self.channel = _FakeChannel(exit_code)

    def read(self):
        return self._data


class _FakeStdin:
    def __init__(self):
        self.writes = []
        self.flushed = False

    def write(self, data):
        self.writes.append(data)

    def flush(self):
        self.flushed = True


class _FakeClient:
    def __init__(self, stdout, stderr, exit_code=0):
        self.stdout = stdout
        self.stderr = stderr
        self.exit_code = exit_code
        self.commands = []
        self.stdin = _FakeStdin()

    def exec_command(self, cmd, timeout=None):
        self.commands.append((cmd, timeout))
        return (
            self.stdin,
            _FakeStream(self.stdout, self.exit_code),
            _FakeStream(self.stderr, self.exit_code),
        )


class _ErrorClient:
    def __init__(self, error):
        self.error = error
        self.commands = []

    def exec_command(self, cmd, timeout=None):
        self.commands.append((cmd, timeout))
        raise self.error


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


@pytest.fixture
def debug_logger(request):
    logger_module._logger = None
    log_dir = os.path.join(os.path.dirname(__file__), "_tmp_logs")
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, "{}.log".format(request.node.name))
    logger = get_logger(level="DEBUG", log_file=log_file)
    yield logger
    logger_module._logger = None
    shutil.rmtree(log_dir, ignore_errors=True)


def test_execute_logs_debug_result(caplog, debug_logger):
    """execute() 应默认记录完整 debug 日志。"""
    ssh = SSHExecutor(host="127.0.0.1", username="root", password="secret")
    ssh.client = _FakeClient("hello\n", "", exit_code=0)

    with caplog.at_level(logging.DEBUG, logger="auto-install"):
        stdout, stderr, exit_code = ssh.execute("echo hello", timeout=12)

    assert (stdout, stderr, exit_code) == ("hello\n", "", 0)
    assert ssh.client.commands == [("echo hello", 12)]
    assert "[command] cmd=echo hello rc=0" in caplog.text
    assert "[command] stdout=hello" in caplog.text
    assert "[command] stderr=" in caplog.text


def test_execute_sudo_logs_debug_result(caplog, debug_logger):
    """execute_sudo() 应默认记录完整 debug 日志，并保留原始返回值。"""
    ssh = SSHExecutor(host="127.0.0.1", username="root", password="secret")
    ssh.client = _FakeClient("root\n", "", exit_code=0)

    with caplog.at_level(logging.DEBUG, logger="auto-install"):
        stdout, stderr, exit_code = ssh.execute_sudo("whoami", timeout=8)

    assert (stdout, stderr, exit_code) == ("root\n", "", 0)
    # v2.0.11：整条命令包 bash -c（非 root 登录时管道右侧也要提权执行）
    assert len(ssh.client.commands) == 1
    actual_cmd, actual_timeout = ssh.client.commands[0]
    assert actual_cmd.startswith("sudo -S bash -c ")
    assert "whoami" in actual_cmd
    assert actual_timeout == 8
    assert ssh.client.stdin.writes == ["secret\n"]
    assert ssh.client.stdin.flushed is True
    assert "[command] cmd=whoami rc=0" in caplog.text
    assert "[command] stdout=root" in caplog.text
    assert "[command] stderr=" in caplog.text


def test_execute_logs_exception_result(caplog, debug_logger):
    """execute() 异常路径也应记录 debug 日志。"""
    ssh = SSHExecutor(host="127.0.0.1", username="root", password="secret")
    ssh.client = _ErrorClient(RuntimeError("boom"))

    with caplog.at_level(logging.DEBUG, logger="auto-install"):
        stdout, stderr, exit_code = ssh.execute("broken command", timeout=5)

    assert stdout == ""
    assert stderr == "boom"
    assert exit_code == -1
    assert "[command] cmd=broken command rc=-1" in caplog.text
    assert "[command] stdout=" in caplog.text
    assert "[command] stderr=boom" in caplog.text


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


# ---------- v2.0.11 #9：非 root SSH + sudo 提权 ----------

def test_maybe_sudo_root_passthrough():
    """root 登录：命令原样返回（不包 sudo）"""
    from unittest.mock import MagicMock
    from core.expect_handler import ExpectHandler

    ssh = MagicMock()
    ssh.username = "root"
    eh = ExpectHandler(ssh)
    assert eh._maybe_sudo("cd /x && ./gs_preinstall") == "cd /x && ./gs_preinstall"


def test_maybe_sudo_nonroot_wraps():
    """非 root 登录：整条命令包 sudo -n bash -c（shlex 安全引用）"""
    from unittest.mock import MagicMock
    from core.expect_handler import ExpectHandler

    ssh = MagicMock()
    ssh.username = "ops"
    eh = ExpectHandler(ssh)
    wrapped = eh._maybe_sudo("su - vastbase -c 'echo hi'")
    assert wrapped.startswith("sudo -n bash -c ")
    # 原命令被安全引用保留（单引号经 shlex 转义，检查主体内容）
    assert 'su - vastbase -c' in wrapped
    assert 'echo hi' in wrapped


def test_dbuser_executor_uses_sudo():
    """DbUserExecutor 走 execute_sudo（su 需根权限，裸 execute 非 root 会卡密码）"""
    from unittest.mock import MagicMock
    from core.ssh_executor import DbUserExecutor

    root_ssh = MagicMock()
    root_ssh.execute_sudo.return_value = ("", "", 0)
    ex = DbUserExecutor(root_ssh, "vastbase")
    out, err, rc = ex.execute("vsql -c 'select 1'")
    assert rc == 0
    wrapped = root_ssh.execute_sudo.call_args[0][0]
    assert wrapped.startswith("su - vastbase -c ")
    root_ssh.execute.assert_not_called()
