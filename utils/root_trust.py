#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
异步 root 密码模式下手动建立 root SSH 互信

用于 WebUI 勾选"root 密码异步"时，各节点 root 密码不同，
gs_preinstall 无法自动创建 root 互信，需在装前手动完成。
"""

from utils.logger import get_logger


def build_root_trust(cluster_ips, hostnames, connect_node, release_node):
    """在所有节点之间建立 root SSH 互信

    Args:
        cluster_ips: 节点 IP 列表
        hostnames: 节点 hostname 列表（可为空）
        connect_node: callable(ip) -> SSHExecutor，获取节点 SSH 连接
        release_node: callable(SSHExecutor)，释放非主节点的连接

    Returns:
        bool: 成功返回 True
    """
    logger = get_logger()

    # 1. 所有节点生成 root SSH 密钥
    for ip in cluster_ips:
        node_ssh = connect_node(ip)
        if not node_ssh:
            return False
        try:
            node_ssh.execute_sudo(
                "mkdir -p /root/.ssh && chmod 700 /root/.ssh"
            )
            node_ssh.execute_sudo(
                "test -f /root/.ssh/id_rsa || "
                "ssh-keygen -t rsa -N '' -f /root/.ssh/id_rsa -q"
            )
        finally:
            release_node(node_ssh)
    logger.info("所有节点 root SSH 密钥已就绪")

    # 2. 收集所有公钥
    all_keys = ""
    for ip in cluster_ips:
        node_ssh = connect_node(ip)
        if not node_ssh:
            return False
        try:
            stdout, _, code = node_ssh.execute_sudo("cat /root/.ssh/id_rsa.pub")
            if code == 0 and stdout.strip():
                all_keys += stdout.strip() + "\n"
        finally:
            release_node(node_ssh)

    if not all_keys.strip():
        logger.error("未收集到任何 root 公钥")
        return False

    # 3. 分发 authorized_keys 到所有节点
    for ip in cluster_ips:
        node_ssh = connect_node(ip)
        if not node_ssh:
            return False
        try:
            node_ssh.execute_sudo("mkdir -p /root/.ssh && chmod 700 /root/.ssh")
            node_ssh.execute_sudo(
                "grep -qF '{}' /root/.ssh/authorized_keys 2>/dev/null || "
                "(cat >> /root/.ssh/authorized_keys << 'EOF'\n{}EOF)"
                .format(all_keys.splitlines()[0], all_keys)
            )
            node_ssh.execute_sudo("chmod 600 /root/.ssh/authorized_keys")
        finally:
            release_node(node_ssh)
    logger.info("root authorized_keys 已分发到所有节点")

    # 4. Host key 验证：从 node[0] SSH 到所有节点 IP + hostname
    primary = connect_node(cluster_ips[0])
    if not primary:
        return False
    try:
        for i, ip in enumerate(cluster_ips):
            primary.execute(
                "ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 "
                "root@{} 'hostname' 2>/dev/null || true".format(ip),
                timeout=10
            )
            if hostnames and i < len(hostnames):
                primary.execute(
                    "ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 "
                    "root@{} 'hostname' 2>/dev/null || true".format(hostnames[i]),
                    timeout=10
                )
    finally:
        release_node(primary)
    logger.info("root host key 验证完成（IP + hostname）")

    return True
