#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
auto-install-python 主入口
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from core.ssh_executor import SSHExecutor
from stages.pre_install import PreInstall
from stages.install import Installer
from stages.post_install import PostInstall
from stages.configure_backup import ConfigureBackup
from utils.logger import get_logger


def collect_failed_logs(ssh, config, project_root):
    """安装失败时收集远程 OM 日志并下载到本地"""
    logger = get_logger()
    data_dir = config.get('DATA_DIR', '/data')
    soft_site = config.get('SOFT_SITE', '/data/soft')
    timestamp = int(time.time())
    remote_archive = f"/tmp/install_logs_{timestamp}.tar.gz"

    logger.info("正在收集远程安装日志...")
    ssh.execute(
        f"cd / && tar -czf {remote_archive} --ignore-failed-read "
        f"{data_dir}/vblogs {soft_site}/install.log 2>/dev/null || true",
        timeout=120
    )

    stdout, _, code = ssh.execute(f"stat -c %s {remote_archive} 2>/dev/null || echo 0")
    if stdout.strip() == "0" or code != 0:
        logger.warning("远程日志打包失败或为空")
        return

    local_dir = str(Path(project_root) / 'logs')
    Path(local_dir).mkdir(parents=True, exist_ok=True)
    local_archive = os.path.join(local_dir, f'install_logs_{timestamp}.tar.gz')

    _, stderr, code = ssh.download_file(remote_archive, local_archive)
    if code != 0:
        logger.error(f"日志下载失败: {stderr}")
        return

    ssh.execute(f"rm -f {remote_archive}")
    logger.info(f"安装日志已打包: {local_archive}")
    print(f"__LOG_ARCHIVE__:{local_archive}", flush=True)


def load_config(config_path: str) -> dict:
    """
    加载 JSON 配置文件
    
    Args:
        config_path: 配置文件路径
        
    Returns:
        dict: 配置字典
    """
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            config = json.load(f)
        return config
    except FileNotFoundError:
        print(f"错误: 配置文件不存在 - {config_path}")
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"错误: 配置文件格式错误 - {e}")
        sys.exit(1)


def main():
    """主函数"""
    parser = argparse.ArgumentParser(
        description='Vastbase 自动化安装工具',
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    
    parser.add_argument(
        '--config', '-c',
        default='config/install_config.json',
        help='配置文件路径 (默认: config/install_config.json)'
    )
    parser.add_argument(
        '--host', '-H',
        help='SSH 主机地址'
    )
    parser.add_argument(
        '--port', '-P',
        type=int,
        default=22,
        help='SSH 端口 (默认: 22)'
    )
    parser.add_argument(
        '--user', '-u',
        default='root',
        help='SSH 用户名 (默认: root)'
    )
    parser.add_argument(
        '--password', '-p',
        help='SSH 密码'
    )
    parser.add_argument(
        '--mode', '-m',
        type=str,
        choices=['1dn', '1cm1dn', '2cm2dn', '3cm2dn', '3cm3dn', 'uninstall'],
        default='1dn',
        help='安装模式: 1dn=单机, 1cm1dn, 2cm2dn, 3cm2dn, 3cm3dn, uninstall=卸载 (默认: 1dn)'
    )
    parser.add_argument(
        '--skip-preinstall',
        action='store_true',
        help='跳过装前配置'
    )
    parser.add_argument(
        '--skip-install',
        action='store_true',
        help='跳过核心安装'
    )
    parser.add_argument(
        '--skip-postinstall',
        action='store_true',
        help='跳过装后配置'
    )
    parser.add_argument(
        '--log-level',
        choices=['DEBUG', 'INFO', 'WARN', 'ERROR'],
        default='INFO',
        help='日志级别 (默认: INFO)'
    )
    
    args = parser.parse_args()
    
    # 初始化日志
    logger = get_logger(level=args.log_level)
    
    # 确定项目根目录（用于定位本地 packages）
    project_root = str(Path(__file__).parent.resolve())
    
    # 加载配置
    logger.info(f"加载配置文件: {args.config}")
    config = load_config(args.config)
    
    # 命令行参数覆盖配置文件
    config['MODE'] = args.mode
    config['_PROJECT_ROOT'] = project_root
    cluster_ip = config.get('CLUSTER_IP', ['127.0.0.1'])
    ssh_host = args.host or (cluster_ip[0] if isinstance(cluster_ip, list) else cluster_ip)
    ssh_password = args.password or config.get('ROOT_PASSWORD', '')
    
    logger.info("=" * 60)
    logger.info("配置加载成功")
    logger.info("=" * 60)
    logger.info(f"项目根目录: {project_root}")
    logger.info(f"SSH 主机: {ssh_host}:{args.port}")
    logger.info(f"SSH 用户: {args.user}")
    logger.info(f"安装模式: {args.mode}")
    logger.info(f"数据目录: {config.get('DATA_DIR', 'N/A')}")
    logger.info(f"数据库端口: {config.get('PGPORT', 'N/A')}")
    logger.info(f"数据库用户: {config.get('USERNAME', 'N/A')}")
    logger.info(f"兼容模式: {config.get('DB_COMPATIBILITY', 'N/A')}")
    logger.info(f"Home 目录: {config.get('HOME_SITE', 'N/A')}")
    logger.info(f"工具目录: {config.get('TOOL_SITE', 'N/A')}")
    logger.info("=" * 60)
    
    # 初始化 SSH 连接
    logger.info("初始化 SSH 连接...")
    
    try:
        ssh = SSHExecutor(
            host=ssh_host,
            port=args.port,
            username=args.user,
            password=ssh_password
        )
        
        # 测试连接
        if not ssh.connect():
            logger.error("SSH 连接失败")
            sys.exit(1)
        
        stdout, stderr, exit_code = ssh.execute("echo 'SSH 连接测试成功'")
        if exit_code == 0:
            logger.info(stdout.strip())
        else:
            logger.error(f"SSH 连接测试失败: {stderr}")
            sys.exit(1)
        
        # 根据模式执行
        cluster_ips = config.get('CLUSTER_IP', ['127.0.0.1'])
        if isinstance(cluster_ips, str):
            cluster_ips = [cluster_ips]

        # 计算 DN 节点列表（post_install / backup 只在 DN 节点执行）
        from utils.xml_generator import parse_topology
        cm_count, dn_count = parse_topology(args.mode)
        dn_ips = cluster_ips[:dn_count]

        def connect_node(ip):
            """创建到指定节点的 SSH 连接，复用主连接"""
            if ip == ssh.host:
                return ssh
            # 异步密码模式：按 IP 查找对应密码
            node_password = ssh_password
            if config.get('_ASYNC_ROOT_PASSWORD'):
                for m in config.get('_WEB_NODES', []):
                    if m.get('ip', '').strip() == ip and m.get('rootPassword'):
                        node_password = m['rootPassword']
                        break
            node_ssh = SSHExecutor(
                host=ip, port=args.port,
                username=args.user, password=node_password
            )
            if not node_ssh.connect():
                logger.error(f"SSH 连接失败: {ip}")
                return None
            return node_ssh

        def release_node(node_ssh):
            """释放非主节点的 SSH 连接"""
            if node_ssh is not ssh:
                node_ssh.disconnect()

        if args.mode == 'uninstall':
            # 卸载模式：所有节点
            logger.info("=" * 60)
            logger.info("开始卸载")
            logger.info("=" * 60)

            for ip in cluster_ips:
                logger.info(f"卸载节点: {ip}")
                node_ssh = connect_node(ip)
                if not node_ssh:
                    sys.exit(1)
                try:
                    inst = Installer(node_ssh, config, project_root=project_root)
                    if not inst.cleanup_old_installation():
                        logger.error(f"卸载失败: {ip}")
                        sys.exit(1)
                finally:
                    release_node(node_ssh)

            logger.info("卸载完成")
        else:
            # 安装模式: 1dn / 1cm1dn / 2cm2dn / 3cm2dn / 3cm3dn
            logger.info("=" * 60)
            logger.info(f"开始安装 (模式: {args.mode}, 节点数: {len(cluster_ips)})")
            logger.info("=" * 60)

            installer = Installer(ssh, config, project_root=project_root)

            # --- Phase 0: 配置 hostname (all nodes) ---
            logger.info("\n阶段 0: 配置主机名")
            if not installer.configure_hostname():
                logger.error("主机名配置失败")
                sys.exit(1)

            # --- Phase 0.5: 异步密码模式下手动建立 root 互信 ---
            if config.get('_ASYNC_ROOT_PASSWORD') and len(cluster_ips) >= 2:
                logger.info("\n阶段 0.5: 异步 root 密码模式，手动建立 root 互信")
                hostnames = config.get('NODE_NAMES', [])

                # 1. 所有节点生成 root SSH 密钥
                for ip in cluster_ips:
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        sys.exit(1)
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
                        sys.exit(1)
                    try:
                        stdout, _, code = node_ssh.execute_sudo("cat /root/.ssh/id_rsa.pub")
                        if code == 0 and stdout.strip():
                            all_keys += stdout.strip() + "\n"
                    finally:
                        release_node(node_ssh)

                if not all_keys.strip():
                    logger.error("未收集到任何 root 公钥")
                    sys.exit(1)

                # 3. 分发 authorized_keys 到所有节点
                for ip in cluster_ips:
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        sys.exit(1)
                    try:
                        node_ssh.execute_sudo("mkdir -p /root/.ssh && chmod 700 /root/.ssh")
                        node_ssh.execute_sudo(
                            f"grep -qF '{all_keys.splitlines()[0]}' /root/.ssh/authorized_keys 2>/dev/null || "
                            f"(cat >> /root/.ssh/authorized_keys << 'EOF'\n{all_keys}EOF)"
                        )
                        node_ssh.execute_sudo("chmod 600 /root/.ssh/authorized_keys")
                    finally:
                        release_node(node_ssh)
                logger.info("root authorized_keys 已分发到所有节点")

                # 4. Host key 验证：从 node[0] SSH 到所有节点 IP + hostname
                primary = connect_node(cluster_ips[0])
                if not primary:
                    sys.exit(1)
                try:
                    for i, ip in enumerate(cluster_ips):
                        primary.execute(
                            f"ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 "
                            f"root@{ip} 'hostname' 2>/dev/null || true",
                            timeout=10
                        )
                        if hostnames and i < len(hostnames):
                            primary.execute(
                                f"ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 "
                                f"root@{hostnames[i]} 'hostname' 2>/dev/null || true",
                                timeout=10
                            )
                finally:
                    release_node(primary)
                logger.info("root host key 验证完成（IP + hostname）")

            # --- Phase 1: 装前系统配置 (all nodes) ---
            if not args.skip_preinstall:
                # 时间同步：节点数>=2 时用最后一个节点作为 NTP server
                if len(cluster_ips) >= 2 and config.get('IF_CHROND', '0') == '1':
                    config['_NTP_SERVER_IP'] = cluster_ips[-1]
                    logger.info(f"NTP 服务器节点: {cluster_ips[-1]} (末尾节点)")
                else:
                    config['_NTP_SERVER_IP'] = ''

                for i, ip in enumerate(cluster_ips):
                    logger.info(f"\n阶段 1: 装前系统配置 [{ip}] ({i+1}/{len(cluster_ips)})")
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        sys.exit(1)
                    try:
                        node_inst = Installer(node_ssh, config)
                        node_inst.cleanup_old_installation()
                        node_inst.create_user_and_directories()
                        pre = PreInstall(node_ssh, config)
                        if not pre.run():
                            logger.error(f"装前配置失败: {ip}")
                            sys.exit(1)
                    finally:
                        release_node(node_ssh)
            else:
                logger.info("跳过装前配置")

            # --- Phase 2: 核心安装 (primary only) ---
            if not args.skip_install:
                logger.info(f"\n阶段 2: 核心安装流程 [主节点 {cluster_ips[0]}]")
                if not installer.run():
                    logger.error("核心安装失败")
                    collect_failed_logs(ssh, config, project_root)
                    sys.exit(1)
            else:
                logger.info("跳过核心安装")

            # --- Phase 3: 装后配置 ---
            if not args.skip_postinstall:
                # 环境变量：所有节点
                for i, ip in enumerate(cluster_ips):
                    logger.info(f"\n阶段 3: 配置环境变量 [{ip}] ({i+1}/{len(cluster_ips)})")
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        sys.exit(1)
                    try:
                        node_inst = Installer(node_ssh, config)
                        node_inst.add_bashrc()
                    finally:
                        release_node(node_ssh)

                # stats + oswatch + systemd：仅 DN 节点
                for i, ip in enumerate(dn_ips):
                    logger.info(f"\n阶段 3: 装后配置 [{ip}] ({i+1}/{len(dn_ips)})")
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        sys.exit(1)
                    try:
                        post = PostInstall(node_ssh, config)
                        try:
                            post.run_all_nodes()

                            flow = config.get('_INSTALL_FLOW', {})
                            if flow.get('systemd', False) and config.get('MODE', '1dn') == '1dn':
                                post.configure_systemd()
                        finally:
                            post.close()
                    finally:
                        release_node(node_ssh)

                # 数据库参数仅在主 DN 节点配置
                flow = config.get('_INSTALL_FLOW', {})
                if flow.get('standardParams', True):
                    logger.info(f"\n阶段 3: 配置数据库参数 [主节点 {dn_ips[0]}]")
                    post = PostInstall(ssh, config)
                    try:
                        if not post.configure_database_params():
                            logger.warning("数据库参数配置失败")
                    finally:
                        post.close()

                # vbadmin 密码仅在主 DN 节点配置
                logger.info(f"\n阶段 3: 配置 vbadmin 密码 [主节点 {dn_ips[0]}]")
                post = PostInstall(ssh, config)
                try:
                    if not post.configure_vbadmin_password():
                        logger.warning("vbadmin 密码配置失败")
                finally:
                    post.close()
            else:
                logger.info("跳过装后配置")

            # --- Phase 4: 备份配置 (primary node, opt-in) ---
            flow = config.get('_INSTALL_FLOW', {})
            if flow.get('backup', False):
                logger.info(f"\n阶段 4: 配置数据库备份 [主节点 {dn_ips[0]}]")
                backup = ConfigureBackup(ssh, config)
                try:
                    if not backup.run():
                        logger.warning("备份配置失败")
                finally:
                    backup.close()

                # 其余 DN 节点：部署备份实例 + 脚本 + crontab
                # 主节点已通过 vb_guc -N all 下发了参数，其余节点只需本地初始化
                for ip in dn_ips[1:]:
                    logger.info(f"\n阶段 4: 部署备份脚本 [{ip}]")
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        continue
                    try:
                        nb = ConfigureBackup(node_ssh, config)
                        try:
                            nb.cleanup_old_state()
                            nb.init_backup()
                            nb.create_backup_script()
                            nb.setup_crontab()
                            nb.show_backup_result()
                        finally:
                            nb.close()
                    except Exception as e:
                        logger.warning(f"备份部署失败 [{ip}]: {e}")
                    finally:
                        release_node(node_ssh)
            else:
                logger.info("跳过备份配置")

            logger.info("=" * 60)
            logger.info(f"安装完成 (模式: {args.mode})")
            logger.info("=" * 60)
        
        # 关闭连接
        ssh.disconnect()
        
    except Exception as e:
        logger.error(f"执行失败: {e}")
        sys.exit(1)


if __name__ == '__main__':
    main()
