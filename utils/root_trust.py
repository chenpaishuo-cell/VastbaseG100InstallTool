#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SSH 互信建立模块

- build_root_trust:  异步 root 密码模式或 deb 生态下手动建立 root SSH 互信
- build_dbuser_trust: deb 生态集群下手动建立 dbuser SSH 互信（规避 gs_sshexkey 兼容问题）
"""

from utils.logger import get_logger


def sanitize_etc_hosts(cluster_ips, hostnames, connect_node, release_node,
                       extra_ips=None, add_entries=True):
    """清理 /etc/hosts 中与目标 hostname 冲突的旧条目，可选添加正确映射

    多节点安装前，将 /etc/hosts 中已存在的同 hostname 但**IP 不匹配**的行注释掉，
    避免 gs_preinstall pssh 解析到错误地址。
    **保留** IP 正确的条目（不注释），避免 gs_preinstall setHostIpEnv 因 hostname 无法解析而失败。

    Args:
        add_entries: True 时同时写入正确映射（异步密码模式）；
                     False 时仅清理冲突项，由 gs_sshexkey 自动写入（同步密码模式）。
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
                correct_ip = host_ips[i]
                # 只注释"含该 hostname 但 IP 不是正确 IP"的行（冲突条目）。
                # 保留 IP 正确的行，避免 gs_preinstall setHostIpEnv hostname 解析失败。
                # 策略：先注释所有含 hostname 的行，再写回正确的条目。
                # 这样无论原始 /etc/hosts 是什么状态，最终都有正确的条目。
                node_ssh.execute_sudo(
                    "sed -i '/{h}/s/^\\([^#]\\)/#\\1/' /etc/hosts".format(h=h)
                )
                # 无论 add_entries 是否为 True，都确保写入正确映射
                # （原设计 add_entries=False 时靠 gs_sshexkey，但 gs_preinstall 的
                # setHostIpEnv 在 gs_sshexkey 之前执行，需要 /etc/hosts 有条目）
                node_ssh.execute_sudo(
                    "echo '{correct_ip} {h}' >> /etc/hosts".format(
                        correct_ip=correct_ip, h=h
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
            # v2.0.13：先清 known_hosts 旧条目再验证。机器重装/换 IP 后 host key
            # 变更，known_hosts 残留旧 key 时 StrictHostKeyChecking=no 也救不了
            # （REMOTE HOST IDENTIFICATION HAS CHANGED 硬失败）→ 此前直接
            # RuntimeError 停装（用户实报"host key 验证失败然后直接停止"）。
            # 清掉后本条 ssh 会把新 key 收录进 known_hosts，gs_preinstall 的
            # pssh 互信检查可复用（不留脏 known_hosts 给厂商工具踩雷）。
            primary.execute_sudo(
                "ssh-keygen -R {} >/dev/null 2>&1 || true".format(target)
            )
            stdout, _, code = primary.execute(
                "ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 "
                "root@{} 'hostname' 2>&1".format(target),
                timeout=10
            )
            if code != 0:
                logger.error("host key 验证失败: root@{} (rc={}) {}".format(
                    target, code, stdout.strip()[:200]))
                all_ok = False
    finally:
        release_node(primary)
    logger.info("root host key 验证完成（{} 个地址）".format(len(all_targets)))

    return all_ok


def build_dbuser_trust(cluster_ips, hostnames, connect_node, release_node,
                       username, os_password, extra_ips=None):
    """在所有节点之间建立 dbuser SSH 互信

    deb 生态下 gs_preinstall 内置的 gs_sshexkey 因库兼容问题无法创建 dbuser 互信，
    需在 Phase 1（用户已创建）之后、Phase 2（gs_preinstall）之前手动完成。

    Args:
        cluster_ips: 节点 IP 列表
        hostnames: 节点 hostname 列表（可为空）
        connect_node: callable(ip) -> SSHExecutor，获取节点 root SSH 连接
        release_node: callable(SSHExecutor)，释放非主节点的连接
        username: dbuser 用户名
        os_password: dbuser 密码
        extra_ips: 额外需要 host key 验证的 IP 列表（如内网 IP）

    Returns:
        bool: 成功返回 True
    """
    from core.ssh_executor import SSHExecutor

    logger = get_logger()
    ssh_dir = "/home/{}/.ssh".format(username)

    # 1. 所有节点生成 dbuser SSH 密钥
    for ip in cluster_ips:
        node_ssh = connect_node(ip)
        if not node_ssh:
            return False
        try:
            node_ssh.execute_sudo("mkdir -p {} && chmod 700 {}".format(ssh_dir, ssh_dir))
            node_ssh.execute_sudo("chown {u}:{u} {d}".format(u=username, d=ssh_dir))
            node_ssh.execute_sudo(
                "test -f {d}/id_rsa || "
                "sudo -u {u} ssh-keygen -t rsa -N '' -f {d}/id_rsa -q".format(
                    d=ssh_dir, u=username
                )
            )
        finally:
            release_node(node_ssh)
    logger.info("所有节点 {} SSH 密钥已就绪".format(username))

    # 2. 收集所有 dbuser 公钥
    all_keys = ""
    for ip in cluster_ips:
        node_ssh = connect_node(ip)
        if not node_ssh:
            return False
        try:
            stdout, stderr, code = node_ssh.execute_sudo("cat {}/id_rsa.pub".format(ssh_dir))
            if code == 0 and stdout.strip():
                all_keys += stdout.strip() + "\n"
        finally:
            release_node(node_ssh)

    if not all_keys.strip():
        logger.error("未收集到任何 {} 公钥".format(username))
        return False

    # 3. 分发 authorized_keys 到所有节点
    import tempfile
    import os
    keys_content = all_keys.encode("utf-8")
    tmp_path = "/tmp/.{}_authorized_keys.tmp".format(username)
    tmp_local = tempfile.NamedTemporaryFile(delete=False, suffix=".pub")
    tmp_local.write(keys_content)
    tmp_local.close()
    try:
        for ip in cluster_ips:
            node_ssh = connect_node(ip)
            if not node_ssh:
                return False
            try:
                node_ssh.execute_sudo("mkdir -p {} && chmod 700 {}".format(ssh_dir, ssh_dir))
                node_ssh.upload_file(tmp_local.name, tmp_path)
                node_ssh.execute_sudo(
                    "touch {d}/authorized_keys && "
                    "cat {t} >> {d}/authorized_keys && "
                    "rm -f {t}".format(d=ssh_dir, t=tmp_path)
                )
                node_ssh.execute_sudo(
                    "awk '!seen[$0]++' {d}/authorized_keys "
                    "> {d}/authorized_keys.tmp && "
                    "mv {d}/authorized_keys.tmp {d}/authorized_keys".format(d=ssh_dir)
                )
                node_ssh.execute_sudo("chmod 600 {}/authorized_keys".format(ssh_dir))
                node_ssh.execute_sudo("chown {u}:{u} {d}/authorized_keys".format(
                    u=username, d=ssh_dir))
            finally:
                release_node(node_ssh)
    finally:
        os.unlink(tmp_local.name)
    logger.info("{} authorized_keys 已分发到所有节点".format(username))

    # 4. 汇总所有访问目标
    all_targets = list(cluster_ips)
    if extra_ips:
        for ip in extra_ips:
            if ip not in all_targets:
                all_targets.append(ip)
    for h in hostnames:
        if h and h not in all_targets:
            all_targets.append(h)

    # 5. Host key 验证：每个节点 dbuser SSH 到所有目标
    all_ok = True
    for src_ip in cluster_ips:
        # 创建 dbuser SSH 连接
        node_root = connect_node(src_ip)
        if not node_root:
            all_ok = False
            continue
        try:
            node_root.execute_sudo(
                "faillock --user {} --reset 2>/dev/null || true".format(username)
            )
            dbuser_ssh = SSHExecutor(
                host=node_root.host,
                port=node_root.port,
                username=username,
                password=os_password,
            )
            if not dbuser_ssh.connect():
                logger.error("dbuser SSH 连接失败: {}@{}".format(username, src_ip))
                all_ok = False
                continue
        finally:
            release_node(node_root)

        try:
            for target in all_targets:
                # v2.0.13：先清 known_hosts 旧条目（同 build_root_trust，
                # host key 变更后残留旧条目会硬失败停装）
                dbuser_ssh.execute(
                    "ssh-keygen -R {} >/dev/null 2>&1 || true".format(target)
                )
                stdout, stderr, code = dbuser_ssh.execute(
                    "ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 "
                    "{u}@{t} 'hostname' 2>&1".format(u=username, t=target),
                    timeout=10
                )
                if code != 0:
                    logger.error("dbuser host key 验证失败: {}@{} -> {}@{} (rc={}) {}".format(
                        username, src_ip, username, target, code,
                        stdout.strip()[:200]))
                    all_ok = False
        finally:
            dbuser_ssh.disconnect()

    logger.info("{} host key 验证完成（{} 个节点 x {} 个地址）".format(
        username, len(cluster_ips), len(all_targets)))

    return all_ok
