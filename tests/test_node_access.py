#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨节点 SSH 凭据解析测试（v2.0.12 异步密码修复，2026-11-24）。

背景：异步密码（asyncPassword）下 SSH_LOGIN_PASSWORD / ROOT_PASSWORD 是
按 CLUSTER_IP 顺序的每机密码列表；跨节点 SSH（pg_hba 分发、switchover
切回）此前误用主连接密码，root 密码不一致的集群上静默失败。
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.node_access import resolve_node_creds


class _FakeSSH:
    def __init__(self, host='192.168.100.1', port=22, username='root', password='pw-main'):
        self.host, self.port = host, port
        self.username, self.password = username, password


def _cfg(**kw):
    base = {
        'CLUSTER_IP': ['192.168.100.1', '192.168.100.2', '192.168.100.3'],
        'SSH_PORTS': [22, 22, 22],
        'SSH_LOGIN_PASSWORD': ['pw1', 'pw2', 'pw3'],   # 异步密码：每机不同
        'ROOT_PASSWORD': ['rpw1', 'rpw2', 'rpw3'],
        'SSH_USER': 'root',
    }
    base.update(kw)
    return base


def test_async_password_per_node_login_pw_wins():
    """异步密码：第 2/3 台用各自的 SSH_LOGIN_PASSWORD，非主连接密码"""
    ssh = _FakeSSH()  # 主连接连第 1 台
    for ip, expect in [('192.168.100.2', 'pw2'), ('192.168.100.3', 'pw3')]:
        _, pw, _ = resolve_node_creds(_cfg(), ssh, ip)
        assert pw == expect, f'{ip}: 期望 {expect}，实得 {pw}'


def test_async_password_falls_back_to_root_pw_list():
    """无 SSH_LOGIN_PASSWORD 时按 ROOT_PASSWORD 列表取（root 登录两者相同）"""
    cfg = _cfg(SSH_LOGIN_PASSWORD='')
    _, pw, _ = resolve_node_creds(cfg, _FakeSSH(), '192.168.100.3')
    assert pw == 'rpw3'


def test_sync_password_single_value():
    """同步模式：单值密码 → 每台都用该值（等于主连接密码）"""
    cfg = _cfg(SSH_LOGIN_PASSWORD='same-pw', ROOT_PASSWORD='same-pw')
    _, pw, _ = resolve_node_creds(cfg, _FakeSSH(), '192.168.100.2')
    assert pw == 'same-pw'


def test_fallback_to_main_connection_pw():
    """两处密码都缺 → 回退主连接密码（同步模式兜底）"""
    cfg = _cfg(SSH_LOGIN_PASSWORD='', ROOT_PASSWORD='')
    _, pw, _ = resolve_node_creds(cfg, _FakeSSH(password='fallback'), '192.168.100.2')
    assert pw == 'fallback'


def test_unknown_ip_falls_back():
    """目标 IP 不在 CLUSTER_IP → 回退主连接凭据，不抛异常"""
    _, pw, port = resolve_node_creds(_cfg(), _FakeSSH(port=2222), '10.9.9.9')
    assert pw == 'pw-main'
    assert port == 2222


def test_per_node_port():
    """SSH_PORTS 列表按 IP 索引（NAT/端口映射）"""
    cfg = _cfg(SSH_PORTS=[22, 16002, 22])
    _, _, port = resolve_node_creds(cfg, _FakeSSH(), '192.168.100.2')
    assert port == 16002


def test_ssh_user_override():
    """SSH_USER 覆盖主连接用户名（非 root 堡垒机）"""
    cfg = _cfg(SSH_USER='ops')
    user, _, _ = resolve_node_creds(cfg, _FakeSSH(), '192.168.100.2')
    assert user == 'ops'


def test_cluster_ip_string_form():
    """CLUSTER_IP 单值字符串形态（配置容错）"""
    cfg = _cfg(CLUSTER_IP='192.168.100.1', SSH_LOGIN_PASSWORD='only-pw')
    _, pw, _ = resolve_node_creds(cfg, _FakeSSH(), '192.168.100.1')
    assert pw == 'only-pw'
