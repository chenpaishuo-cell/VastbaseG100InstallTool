#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨节点 SSH 凭据解析（v2.0.12，2026-11-24 异步密码修复）。

异步密码（WebUI asyncPassword）模式下，SSH_LOGIN_PASSWORD / ROOT_PASSWORD
是按 CLUSTER_IP 顺序的**每机密码列表**；同步模式为单值。任何跨节点 SSH
都必须经 resolve_node_creds 按目标 IP 索引取凭据——禁止直接用主连接的
ssh.password（那是第一台机的密码；异步模式下 root 密码不一致的集群上，
pg_hba 分发、新主节点上的 switchover 切回会静默失败，2026-11-24 用户实报）。

密码优先级（与登录用户走）：
  1. SSH_LOGIN_PASSWORD 列表按 IP 索引（非 root 堡垒机场景唯一可用的密码）
  2. ROOT_PASSWORD 列表按 IP 索引（root 登录时两者本就相同）
  3. 回退主连接密码（同步模式 / 索引失败兜底）
"""


def _pick_per_node(value, cluster_ips, ip):
    """value 为 list 时按 CLUSTER_IP 索引取 ip 对应项；单值/索引失败返回 None。"""
    if isinstance(value, list):
        try:
            idx = cluster_ips.index(ip)
            if 0 <= idx < len(value) and value[idx]:
                return value[idx]
        except ValueError:
            pass
        return None
    return value or None


def resolve_node_creds(config, base_ssh, ip):
    """解析到节点 ip 的 SSH 凭据 (username, password, port)。

    Args:
        config: 运行时配置 dict（CLUSTER_IP / SSH_PORTS /
                SSH_LOGIN_PASSWORD / ROOT_PASSWORD / SSH_USER）
        base_ssh: 工具主连接（fallback 凭据来源）
        ip: 目标节点 IP

    Returns:
        (username, password, port)
    """
    cluster_ips = config.get('CLUSTER_IP', [])
    if isinstance(cluster_ips, str):
        cluster_ips = [cluster_ips]

    fallback_pw = getattr(base_ssh, 'password', '') or ''
    password = _pick_per_node(config.get('SSH_LOGIN_PASSWORD'), cluster_ips, ip)
    if password is None:
        password = _pick_per_node(config.get('ROOT_PASSWORD'), cluster_ips, ip)
    if password is None:
        password = fallback_pw

    port = getattr(base_ssh, 'port', 22)
    ssh_ports = config.get('SSH_PORTS', [])
    try:
        idx = cluster_ips.index(ip)
        if idx < len(ssh_ports) and ssh_ports[idx]:
            port = int(ssh_ports[idx])
    except ValueError:
        pass

    username = config.get('SSH_USER') or getattr(base_ssh, 'username', None) or 'root'
    return username, password, port
