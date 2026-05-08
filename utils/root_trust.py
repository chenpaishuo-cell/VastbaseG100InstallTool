#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
异步 root 密码模式下手动建立 root SSH 互信

用于 WebUI 勾选"root 密码异步"时，各节点 root 密码不同，
gs_preinstall 无法自动创建 root 互信，需在装前手动完成。
"""

from utils.logger import get_logger


def sanitize_etc_hosts(cluster_ips, hostnames, connect_node, release_node,
                       extra_ips=None, add_entries=True):
    """清理 /etc/hosts 中与目标 hostname 冲突的旧条目，可选添加正确映射

    多节点安装前，将 /etc/hosts 中已存在的同 hostname 行注释掉，
    避免旧条目导致 gs_preinstall pssh 解析到错误地址。

    Args:
        add_entries: True 时同时写入正确映射（异步密码模式）；
                     False 时仅清理，由 gs_sshexkey 自动写入（同步密码模式）。
    """
    if not hostnames:
        return

    logger = get_logger()
    host_ips = extra_ips if extra_ips and len(extra_ips) >= len(hostnames) else cluster_ips

    for ip in cluster_ips:
        node_ssh = connect_node(ip)
        if not node_ssh:
            continue
        try:
            for i, h in enumerate(hostnames):
                if i >= len(host_ips):
                    break
                # 注释掉所有包含该 hostname 的未注释行
                node_ssh.execute_sudo(
                    "sed -i '/{h}/s/^\\([^#]\\)/#\\1/' /etc/hosts".format(h=h)
                )
                if add_entries:
                    target_ip = host_ips[i]
                    node_ssh.execute_sudo(
                        "echo '{target_ip} {h}' >> /etc/hosts".format(
                            target_ip=target_ip, h=h
                        )
                    )
        finally:
            release_node(node_ssh)

    action = "清理并写入" if add_entries else "清理"
    logger.info("/etc/hosts 已{}冲突条目（{}个节点）".format(action, len(cluster_ips)))


def build_root_trust(cluster_ips, hostnames, connect_node, release_node, extra_ips=None):
    """在所有节点之间建立 root SSH 互信

    Args:
        cluster_ips: 节点 IP 列表
        hostnames: 节点 hostname 列表（可为空）
        connect_node: callable(ip) -> SSHExecutor，获取节点 SSH 连接
        release_node: callable(SSHExecutor)，释放非主节点的连接
        extra_ips: 额外需要 host key 验证的 IP 列表（如内网 IP）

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
    import tempfile
    import os
    keys_content = all_keys.encode("utf-8")
    tmp_path = "/tmp/.root_authorized_keys.tmp"
    # 写本地临时文件
    tmp_local = tempfile.NamedTemporaryFile(delete=False, suffix=".pub")
    tmp_local.write(keys_content)
    tmp_local.close()
    try:
        for ip in cluster_ips:
            node_ssh = connect_node(ip)
            if not node_ssh:
                return False
            try:
                node_ssh.execute_sudo("mkdir -p /root/.ssh && chmod 700 /root/.ssh")
                # 通过 SFTP 上传公钥文件，避免 shell 转义问题
                node_ssh.upload_file(tmp_local.name, tmp_path)
                # 追加到 authorized_keys
                node_ssh.execute_sudo(
                    "touch /root/.ssh/authorized_keys && "
                    "cat {} >> /root/.ssh/authorized_keys && "
                    "rm -f {}".format(tmp_path, tmp_path)
                )
                # 去重（保留顺序）
                node_ssh.execute_sudo(
                    "awk '!seen[$0]++' /root/.ssh/authorized_keys "
                    "> /root/.ssh/authorized_keys.tmp && "
                    "mv /root/.ssh/authorized_keys.tmp /root/.ssh/authorized_keys"
                )
                node_ssh.execute_sudo("chmod 600 /root/.ssh/authorized_keys")
            finally:
                release_node(node_ssh)
    finally:
        os.unlink(tmp_local.name)
    logger.info("root authorized_keys 已分发到所有节点")

    # 4. 分发 /etc/hosts 条目（清理旧冲突 + 添加正确映射）
    if hostnames:
        sanitize_etc_hosts(cluster_ips, hostnames, connect_node, release_node, extra_ips)

    # 5. Host key 验证：从 node[0] SSH 到所有地址（公网 IP + 内网 IP + hostname）
    all_targets = list(cluster_ips)
    if extra_ips:
        for ip in extra_ips:
            if ip not in all_targets:
                all_targets.append(ip)
    for h in hostnames:
        if h not in all_targets:
            all_targets.append(h)
    primary = connect_node(cluster_ips[0])
    if not primary:
        return False
    all_ok = True
    try:
        for target in all_targets:
            stdout, _, code = primary.execute(
                "ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 "
                "root@{} 'hostname' 2>&1".format(target),
                timeout=10
            )
            if code != 0:
                logger.error("host key 验证失败: root@{} (rc={})".format(target, code))
                all_ok = False
    finally:
        release_node(primary)
    logger.info("root host key 验证完成（{} 个地址）".format(len(all_targets)))

    return all_ok
