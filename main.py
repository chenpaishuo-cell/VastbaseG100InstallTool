#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
auto-install-python 主入口
"""

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

from core.ssh_executor import SSHExecutor
from stages.pre_install import PreInstall
from stages.install import Installer
from stages.post_install import PostInstall
from stages.configure_backup import ConfigureBackup
from utils.logger import get_logger, get_tool_logger


def _snapshot_and_pack_script(config, stage, archive, full=True):
    """构造单节点日志/现场收集脚本（v2.0.12，backlog #0 范围扩大）。

    输出落文件再打包，一次 SSH 跑完，覆盖排障常见盲区：
    - 系统层尾部：df/free/dmesg tail-200/messages tail-500（磁盘满/OOM 类
      排障关键——实测磁盘 99% 会伪装成 GAUSS-51615，df 在包里当场定性）
    - 进程/端口现场：ps（vasthome/cm/has/gaussdb）、ss -lntp
    - 集群状态：cm_ctl query -Cvd（dbuser 环境下执行）
    - crontab：root 与安装用户各一份
    - 备份现场（仅主节点 full）：vb_probackup show / show-config 输出
    - 配置快照：postgresql.conf / pg_hba.conf / vb_guc_conf.sh（随 tar 提权打包）
    - 备份日志目录 vbbackup/、precheck 报告 *.html（仅主节点）
    - pg_log 体积控制：vblogs 整包排除 pg_log，仅另拷最近 20 个日志文件
    """
    u = config.get('USERNAME', 'vastbase')
    data_dir = config.get('DATA_DIR', '/data')
    pgdata = f"{data_dir}/vastdata"
    soft_site = config.get('SOFT_SITE', f"{data_dir}/soft")
    tool_site = config.get('TOOL_SITE', f"/home/{u}/tool")
    backup_dir = config.get('BACKUP_DIR', '/backup')
    backup_inst = config.get('BACKUP', {}).get('instance', 'BACKUP')
    home_u = f"/home/{u}"

    lines = [
        f"mkdir -p {stage}",
        # --- 系统层快照 ---
        f"df -h > {stage}/df_h.txt 2>&1",
        f"free -m > {stage}/free_m.txt 2>&1",
        f"dmesg 2>/dev/null | tail -200 > {stage}/dmesg_tail200.txt",
        f"(tail -n 500 /var/log/messages 2>/dev/null || journalctl --no-pager -n 500 2>/dev/null) > {stage}/syslog_tail500.txt",
        # --- 进程/端口现场 ---
        f"ps -ef | grep -E 'vasthome|cm_server|cm_agent|has_server|has_agent|gaussdb' | grep -v grep > {stage}/ps_vb.txt 2>&1",
        f"(ss -lntp 2>/dev/null || netstat -lntp 2>/dev/null) > {stage}/port_listen.txt 2>&1",
        # --- 集群状态 ---
        f"su - {u} -c 'source ~/.Vastbase 2>/dev/null; command -v cm_ctl >/dev/null 2>&1 && cm_ctl query -Cvd' > {stage}/cm_ctl_query.txt 2>&1",
        # --- crontab 现场 ---
        f"crontab -l > {stage}/crontab_root.txt 2>&1",
        f"crontab -l -u {u} > {stage}/crontab_{u}.txt 2>&1",
    ]
    if full:
        lines += [
            # --- 备份现场（命令输出落文件） ---
            f"su - {u} -c 'source ~/.Vastbase 2>/dev/null; command -v vb_probackup >/dev/null 2>&1 && vb_probackup show -B {backup_dir}' > {stage}/vb_probackup_show.txt 2>&1",
            f"su - {u} -c 'source ~/.Vastbase 2>/dev/null; command -v vb_probackup >/dev/null 2>&1 && vb_probackup show-config -B {backup_dir} --instance={backup_inst}' > {stage}/vb_probackup_showconfig.txt 2>&1",
        ]
    # --- pg_log 体积控制：只另拷最近 20 个（vblogs 整包排除 pg_log/dn*） ---
    lines += [
        f"mkdir -p {stage}/recent_pg_log",
        f"ls -t {data_dir}/vblogs/vastbase/pg_log/dn*/postgresql* 2>/dev/null | head -20 | xargs -r cp -t {stage}/recent_pg_log/ 2>/dev/null",
    ]
    members = [
        f"{data_dir}/vblogs",
        f"{soft_site}/install.log",
        f"{soft_site}/*.log",
        f"{soft_site}/vastbase-installer/cluster_config.xml",
        # --- 配置快照（参数排障第一现场，700 目录 root 视角 tar 可读） ---
        f"{pgdata}/postgresql.conf",
        f"{pgdata}/pg_hba.conf",
        f"{home_u}/vb_guc_conf.sh",
        # --- 失败节点排查关键：OM 本地执行日志 ---
        f"{tool_site}/script/gs_local.log",
        stage,
    ]
    if full:
        members += [
            # --- 备份日志目录 / precheck 报告 ---
            f"{home_u}/vbbackup",
            f"{home_u}/*.html",
        ]
    lines.append(
        f"tar -czf {archive} --ignore-failed-read --exclude='*pg_log/dn*' "
        + " ".join(f"'{m}'" for m in members)
        + " 2>/dev/null || true"
    )
    return "\n".join(lines) + "\n"


def _collect_node_logs(node_ssh, config, archive_base, full=True):
    """在单节点执行收集脚本并下载归档，返回本地路径（失败返回 None）。"""
    logger = get_logger()
    tool_logger = get_tool_logger()
    timestamp = int(time.time())
    stage = f"/tmp/install_snapshot_{timestamp}" + ("" if full else "_light")
    remote_archive = f"/tmp/{archive_base}.tar.gz"
    label = "主节点（全量）" if full else "节点（轻量）"

    node_ssh.execute_sudo(_snapshot_and_pack_script(config, stage, remote_archive, full=full),
                          timeout=300)

    stdout, _, code = node_ssh.execute(f"stat -c %s {remote_archive} 2>/dev/null || echo 0")
    if stdout.strip() == "0" or code != 0:
        logger.warning(f"远程日志打包失败或为空 [{label} {node_ssh.host}]")
        tool_logger.error(f"远程日志打包失败或为空（工具层：远程 SSH/tar 执行异常）[{node_ssh.host}]")
        return None

    local_dir = str(Path(config.get('_PROJECT_ROOT', '.')) / 'logs')
    Path(local_dir).mkdir(parents=True, exist_ok=True)
    local_archive = os.path.join(local_dir, f'{archive_base}.tar.gz')

    _, stderr, code = node_ssh.download_file(remote_archive, local_archive)
    if code != 0:
        logger.error(f"日志下载失败 [{node_ssh.host}]: {stderr}")
        tool_logger.error(f"日志下载失败（工具层：SFTP 传输异常）[{node_ssh.host}]: {stderr}")
        return None

    node_ssh.execute(f"rm -rf {remote_archive} {stage}")
    logger.info(f"安装日志已打包 [{label} {node_ssh.host}]: {local_archive}")
    return local_archive


def collect_failed_logs(ssh, config, project_root, config_path=None):
    """安装失败/完成时收集远程日志并下载到本地（v2.0.12 范围扩大，backlog #0）。

    主节点：全量归档（vblogs + 配置快照 + 备份现场 + precheck + 集群/系统快照）。
    其余节点：轻量归档（本节点 vblogs + gs_local.log + 快照），逐台下载——
    集群失败节点信息此前只能靠主日志转述，现在每台都有第一现场。
    本地侧：本次 JSON 配置 + install.log/tool.log 快照入 logs/，整目录可发支持。
    """
    from utils.node_access import resolve_node_creds
    from core.ssh_executor import SSHExecutor

    logger = get_logger()
    timestamp = int(time.time())

    logger.info("正在收集远程安装日志...")
    local_archive = _collect_node_logs(ssh, config, f"install_logs_{timestamp}", full=True)
    if local_archive:
        print(f"__LOG_ARCHIVE__:{local_archive}", flush=True)

    # 本次任务的 JSON 配置快照
    local_dir = str(Path(project_root) / 'logs')
    Path(local_dir).mkdir(parents=True, exist_ok=True)
    if config_path and os.path.isfile(config_path):
        shutil.copy2(config_path, os.path.join(local_dir, f'install_config_{timestamp}.json'))

    # 工具侧本地日志快照（与归档同目录，整目录发支持即可）
    for src, dst in (('install.log', f'install_{timestamp}.log'),
                     ('tool.log', f'tool_{timestamp}.log')):
        src_path = os.path.join(local_dir, src)
        if os.path.isfile(src_path):
            shutil.copy2(src_path, os.path.join(local_dir, dst))

    # 其余节点轻量收集（集群多节点；连接失败仅告警不中断）
    cluster_ips = config.get('CLUSTER_IP', [])
    if isinstance(cluster_ips, str):
        cluster_ips = [cluster_ips]
    for ip in cluster_ips:
        try:
            ssh_user, ssh_pw, node_port = resolve_node_creds(config, ssh, ip)
            if ip == ssh.host and int(node_port) == int(ssh.port):
                continue  # 主节点已全量收集
            node_ssh = SSHExecutor(host=ip, port=node_port,
                                   username=ssh_user, password=ssh_pw)
            if not node_ssh.connect():
                logger.warning(f"节点日志收集跳过（SSH 连接失败）: {ip}")
                continue
            try:
                _collect_node_logs(node_ssh, config,
                                   f"install_logs_{ip}_{timestamp}", full=False)
            finally:
                node_ssh.disconnect()
        except Exception as e:
            logger.warning(f"节点日志收集异常 [{ip}]: {e}")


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
        '--skip-cleanup',
        action='store_true',
        help='跳过清理旧安装（cleanup_old_installation：停服务/杀进程/清目录）'
    )
    parser.add_argument(
        '--force-cleanup',
        action='store_true',
        help='豁免跨集群保护：检测到异集群 VastBase/GaussDB 进程仍执行清理'
             '（pkill 按进程名全局杀，可能影响同机其它实例/旧集群仲裁，风险自负）'
    )
    parser.add_argument(
        '--skip-prepare',
        action='store_true',
        help='跳过装前准备（create_user + 防火墙/SELinux/依赖包/内核参数等 OS 级配置）'
    )
    parser.add_argument(
        '--skip-preinstall',
        action='store_true',
        help='跳过预安装（gs_preinstall）'
    )
    parser.add_argument(
        '--skip-install',
        action='store_true',
        help='跳过数据库安装（gs_install）'
    )
    parser.add_argument(
        '--skip-postcheck',
        action='store_true',
        help='跳过安装后检查（vcheck 上线检查 + 集群主备切换测试）'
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
    if args.force_cleanup:
        config['_FORCE_CLEANUP'] = True
    cluster_ip = config.get('CLUSTER_IP', ['127.0.0.1'])
    ssh_host = args.host or (cluster_ip[0] if isinstance(cluster_ip, list) else cluster_ip)
    root_pw = config.get('ROOT_PASSWORD', '')
    if isinstance(root_pw, list):
        ssh_password = args.password or (root_pw[0] if root_pw else '')
    else:
        ssh_password = args.password or root_pw

    # 标准化脚本自动匹配（与 web 链路一致）：GUC_CONF 为 auto/空时
    # 按安装包版本+模式选脚本（2219 按 build 阈值 29407 分 308/309 系）
    import os as _os
    _guc = str(config.get('GUC_CONF', '')).strip()
    if _guc in ('', 'auto'):
        from utils.guc_match import match_guc_script, describe_match
        _pkg = _os.path.basename(str(config.get('PACKAGE_NORMAL', '') or ''))
        _matched = match_guc_script(_pkg, args.mode)
        if _matched:
            config['GUC_CONF'] = _matched
            logger.info(f"标准化脚本自动匹配: {_matched}（{_pkg}）")
            _d = describe_match(_pkg)
            if _d:
                logger.info(f"  匹配依据: {_d}")
        else:
            config['GUC_CONF'] = 'config/vb_guc_conf.sh'
            logger.warning(f"无法按包名自动匹配标准化脚本（{_pkg}），回退通用脚本")

    # v2.0.12：数据库包 × HAS 包已知雷配对警示（backlog #3；WebUI 链路在
    # 任务日志置顶推送同内容）
    from utils.combo_warnings import combo_warnings
    for _warn in combo_warnings(config.get('PACKAGE_NORMAL', ''),
                                config.get('PACKAGE_HAS', '')):
        logger.warning("⚠ 已知风险配对: " + _warn)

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
    tool_logger = get_tool_logger()

    ssh = None
    log_archive_collected = False
    try:
        ssh = SSHExecutor(
            host=ssh_host,
            port=args.port,
            username=args.user,
            password=ssh_password
        )

        if not ssh.connect():
            tool_logger.error(f"SSH 连接失败（工具层）：host={ssh_host}:{args.port} user={args.user}")
            raise RuntimeError("SSH 连接失败")

        stdout, stderr, exit_code = ssh.execute("echo 'SSH 连接测试成功'")
        if exit_code == 0:
            logger.info(stdout.strip())
        else:
            tool_logger.error(f"SSH 连接测试失败（工具层）：{stderr}")
            raise RuntimeError(f"SSH 连接测试失败: {stderr}")

        # 根据模式执行
        cluster_ips = config.get('CLUSTER_IP', ['127.0.0.1'])
        if isinstance(cluster_ips, str):
            cluster_ips = [cluster_ips]

        # 计算 DN 节点列表（post_install / backup 只在 DN 节点执行）
        # parse_topology 对非拓扑模式（如 uninstall）返回 (0,0)，安全
        from utils.xml_generator import parse_topology
        cm_count, dn_count = parse_topology(args.mode)
        dn_ips = cluster_ips[:max(dn_count, 1)] if dn_count else cluster_ips

        def connect_node(ip):
            """创建到指定节点的 SSH 连接，复用主连接。

            支持同 IP 不同端口（NAT/端口映射）：从 SSH_PORTS 列表读各节点端口，
            IP+端口都匹配才复用主连接。
            """
            ssh_ports = config.get('SSH_PORTS', [])
            try:
                idx = cluster_ips.index(ip)
                node_port = int(ssh_ports[idx]) if idx < len(ssh_ports) else args.port
            except ValueError:
                node_port = args.port
            if ip == ssh.host and node_port == args.port:
                return ssh
            # ROOT_PASSWORD 为 list 时按 CLUSTER_IP 索引取对应密码
            node_password = ssh_password
            if isinstance(root_pw, list):
                try:
                    idx = cluster_ips.index(ip)
                    node_password = root_pw[idx]
                except (ValueError, IndexError):
                    pass
            node_ssh = SSHExecutor(
                host=ip, port=node_port,
                username=args.user, password=node_password
            )
            if not node_ssh.connect():
                logger.error(f"SSH 连接失败: {ip}:{node_port}")
                tool_logger.error(f"节点 SSH 连接失败（工具层）：{ip}:{node_port} user={args.user}")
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
                    raise RuntimeError(f"卸载时 SSH 连接失败: {ip}")
                try:
                    inst = Installer(node_ssh, config, project_root=project_root)
                    if not inst.cleanup_old_installation():
                        raise RuntimeError(f"卸载失败: {ip}")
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
                raise RuntimeError("主机名配置失败")

            # --- Phase 0.5 / 0.6: 仅在真正执行核心安装时才做互信/hosts 准备 ---
            # root 互信与 /etc/hosts 清理是为 gs_preinstall+gs_install 服务的预备步骤。
            # 跳过核心安装（如单独配置备份/装后配置）时不应动 hosts，否则会清掉用户手动配置。
            if not args.skip_install:
                # --- Phase 0.5: 异步密码模式或 deb 生态系统下手动建立 root 互信 ---
                _force_manual_trust = isinstance(root_pw, list) or config.get('PKG_ECOSYSTEM') == 'deb'
                if _force_manual_trust and len(cluster_ips) >= 2:
                    reason = "deb 生态系统" if config.get('PKG_ECOSYSTEM') == 'deb' else "异步 root 密码模式"
                    logger.info("\n阶段 0.5: {}，手动建立 root 互信".format(reason))
                    from utils.root_trust import build_root_trust
                    if not build_root_trust(
                        cluster_ips,
                        config.get('NODE_NAMES', []),
                        connect_node,
                        release_node,
                        extra_ips=config.get('DATA_LISTEN_IPS', []),
                    ):
                        raise RuntimeError("root 互信建立失败")

                # --- Phase 0.6: 非异步多节点模式清理 /etc/hosts ---
                elif len(cluster_ips) >= 2 and config.get('NODE_NAMES', []):
                    logger.info("\n阶段 0.6: 清理 /etc/hosts 冲突条目")
                    from utils.root_trust import sanitize_etc_hosts
                    sanitize_etc_hosts(
                        cluster_ips,
                        config.get('NODE_NAMES', []),
                        connect_node,
                        release_node,
                        extra_ips=config.get('DATA_LISTEN_IPS', []),
                        add_entries=False,
                    )
            else:
                logger.info("\n跳过核心安装，Phase 0.5/0.6（互信/hosts 清理）一并跳过")

            # --- Phase 1: 装前准备 (all nodes) ---
            # 三类装前操作各自独立控制：
            #   --skip-cleanup   跳过清理旧安装
            #   --skip-prepare   跳过 create_user + OS 级配置（防火墙/依赖/内核参数）
            # （gs_preinstall 由 --skip-preinstall 控制，归入 Phase 2）
            if not (args.skip_cleanup and args.skip_prepare):
                # 时间同步：节点数>=2 时用最后一个节点作为 NTP server
                if len(cluster_ips) >= 2 and config.get('IF_CHROND', '0') == '1':
                    config['_NTP_SERVER_IP'] = cluster_ips[-1]
                    logger.info(f"NTP 服务器节点: {cluster_ips[-1]} (末尾节点)")
                    # v2.0.13：NTP server 的 chronyd 先于各客户端拉起——
                    # 客户端在 server 不存在时开始轮询会退避放大选源时间
                    # （实测 4.5 分钟才选中源）；server 先在位时客户端 ~25 秒
                    # 即选中（2026-11-27 三节点实测）
                    ntp_ssh = connect_node(cluster_ips[-1])
                    if ntp_ssh:
                        try:
                            logger.info(f"预拉起 NTP 服务器 chronyd: {cluster_ips[-1]}")
                            PreInstall(ntp_ssh, config).configure_chrony()
                        finally:
                            release_node(ntp_ssh)
                else:
                    config['_NTP_SERVER_IP'] = ''

                for i, ip in enumerate(cluster_ips):
                    logger.info(f"\n阶段 1: 装前准备 [{ip}] ({i+1}/{len(cluster_ips)})")
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        raise RuntimeError(f"装前准备 SSH 连接失败: {ip}")
                    try:
                        node_inst = Installer(node_ssh, config)
                        if not args.skip_cleanup:
                            node_inst.cleanup_old_installation()
                        else:
                            logger.info(f"[{ip}] 跳过清理旧安装")
                        if not args.skip_prepare:
                            if not node_inst.create_user_and_directories():
                                raise RuntimeError(f"创建用户/目录失败（含预建用户安全检查）: {ip}")
                            pre = PreInstall(node_ssh, config)
                            if not pre.run():
                                raise RuntimeError(f"装前准备失败: {ip}")
                        else:
                            logger.info(f"[{ip}] 跳过装前准备（create_user + OS 配置）")
                    finally:
                        release_node(node_ssh)
            else:
                logger.info("跳过装前准备（清理 + OS 配置）")

            # --- Phase 1.5: dbuser SSH 互信 (集群 + deb 生态 / 异步 root 密码) ---
            # v2.0.13：异步 root 密码模式 rpm 生态也手动建——gs_preinstall 内置的
            # gs_sshexkey 只接受单一密码，各机 root 密码不一致时它在密码不同的节点
            # 建信失败，后续厂商工具的跨节点 dbuser 操作（gs_om 参数对比 /
            # cm_ctl switchover 切回）全部连不通（用户实报 2026-11-26）。
            # 手动建信用统一的 OS_PASSWORD（dbuser 密码各机一致），不依赖 root 密码。
            _force_dbuser_trust = (
                config.get('PKG_ECOSYSTEM') == 'deb' or isinstance(root_pw, list)
            ) and len(cluster_ips) >= 2
            if _force_dbuser_trust:
                _dbuser = config.get('USERNAME', 'vastbase')
                _trust_reason = (
                    "deb 生态系统" if config.get('PKG_ECOSYSTEM') == 'deb'
                    else "异步 root 密码模式（gs_sshexkey 单密码建信不可靠）"
                )
                logger.info("\n阶段 1.5: {}，手动建立 {} 用户 SSH 互信".format(
                    _trust_reason, _dbuser))
                from utils.root_trust import build_dbuser_trust
                if not build_dbuser_trust(
                    cluster_ips,
                    config.get('NODE_NAMES', []),
                    connect_node,
                    release_node,
                    username=_dbuser,
                    os_password=config.get('OS_PASSWORD', ''),
                    extra_ips=config.get('DATA_LISTEN_IPS', []),
                ):
                    raise RuntimeError("dbuser SSH 互信建立失败")

            # --- Phase 2: 核心安装 (primary only) ---
            # gs_preinstall（预安装）与 gs_install（数据库安装）独立控制；
            # 解压/XML/license 始终执行（gs_install 依赖）。
            # 两者都跳过时才整体跳过 Phase 2。
            if not (args.skip_preinstall and args.skip_install):
                logger.info(f"\n阶段 2: 核心安装流程 [主节点 {cluster_ips[0]}]")
                if not installer.run(
                    skip_preinstall=args.skip_preinstall,
                    skip_install=args.skip_install,
                ):
                    logger.error("核心安装失败")
                    collect_failed_logs(ssh, config, project_root, config_path=args.config)
                    log_archive_collected = True
                    raise RuntimeError("核心安装失败")
            else:
                logger.info("跳过核心安装（gs_preinstall + gs_install）")

            # --- Phase 3: 装后配置 ---
            if not args.skip_postinstall:
                # v2.0.11：装后配置各步骤成败汇总（需求3：失败项一眼可见）
                phase3_results = []

                # 环境变量：所有节点
                for i, ip in enumerate(cluster_ips):
                    logger.info(f"\n阶段 3: 配置环境变量 [{ip}] ({i+1}/{len(cluster_ips)})")
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        raise RuntimeError(f"装后环境变量 SSH 连接失败: {ip}")
                    try:
                        node_inst = Installer(node_ssh, config)
                        node_inst.add_bashrc()
                        phase3_results.append((ip, "配置环境变量", "成功"))
                    except Exception as e:
                        phase3_results.append((ip, "配置环境变量", f"异常: {e}"))
                        raise
                    finally:
                        release_node(node_ssh)

                # stats + oswatch + systemd：仅 DN 节点
                for i, ip in enumerate(dn_ips):
                    logger.info(f"\n阶段 3: 装后配置 [{ip}] ({i+1}/{len(dn_ips)})")
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        raise RuntimeError(f"装后配置 SSH 连接失败: {ip}")
                    try:
                        post = PostInstall(node_ssh, config)
                        try:
                            post.run_all_nodes()
                            for _n, _s in post.results.items():
                                phase3_results.append((ip, _n, _s))

                            flow = config.get('_INSTALL_FLOW', {})
                            if flow.get('systemd', False) and config.get('MODE', '1dn') == '1dn':
                                try:
                                    if post.configure_systemd():
                                        phase3_results.append((ip, "配置 systemd 服务", "成功"))
                                    else:
                                        phase3_results.append((ip, "配置 systemd 服务", "失败"))
                                except Exception as e:
                                    phase3_results.append((ip, "配置 systemd 服务", f"异常: {e}"))
                        finally:
                            post.close()
                    finally:
                        release_node(node_ssh)

                # CM-only 节点（cluster_ips 中不在 dn_ips 的）补跑「清理换选残留 crontab」。
                # cleanup_stale_crontabs 是历史残留清理，需覆盖全部节点；但 run_all_nodes
                # 只对 DN 节点执行（oswatch/stats/core_guard 等为 DN 专属），CM 节点上
                # 历史 logCleanup/backup 残留（如指向不存在的 dn*/pg_log 的日志清理行）
                # 因此清不掉。2026-12-02 B 轮 .25(CM) 实测残留 logCleanup 行实锤。
                cm_only_ips = [ip for ip in cluster_ips if ip not in dn_ips]
                for i, ip in enumerate(cm_only_ips):
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        logger.warning(f"CM 节点换选残留清理 SSH 连接失败: {ip}")
                        continue
                    try:
                        post = PostInstall(node_ssh, config)
                        try:
                            if post.cleanup_stale_crontabs():
                                phase3_results.append((ip, "清理换选残留 crontab", "成功"))
                            else:
                                phase3_results.append((ip, "清理换选残留 crontab", "失败"))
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
                            # v2.0.13（12-08 矩阵 S5/S6 实锤）：参数配置失败含
                            # 「数据库不就绪/集群终态非 Normal」门禁——继续装只会
                            # 产出假成功（后续 vbadmin/备份/precheck 全软失败，
                            # 作业照样 success）。升级为致命。
                            raise RuntimeError(
                                "数据库参数配置失败（含数据库就绪/集群终态 Normal 门禁）")
                        logger.info("数据库参数配置: 成功")
                        phase3_results.append((dn_ips[0], "刷入标准化参数", "成功"))
                    finally:
                        post.close()
                else:
                    phase3_results.append(("-", "刷入标准化参数", "跳过（flow.standardParams=False）"))

                # vbadmin 密码仅在主 DN 节点配置（受 flow.vbadmin 控制）
                if flow.get('vbadmin', True):
                    logger.info(f"\n阶段 3: 配置 vbadmin 密码 [主节点 {dn_ips[0]}]")
                    post = PostInstall(ssh, config)
                    try:
                        if not post.configure_vbadmin_password():
                            logger.warning("vbadmin 密码配置失败")
                            phase3_results.append((dn_ips[0], "配置 vbadmin 密码", "失败"))
                        else:
                            logger.info("vbadmin 密码配置: 成功")
                            phase3_results.append((dn_ips[0], "配置 vbadmin 密码", "成功"))
                    except Exception as e:
                        phase3_results.append((dn_ips[0], "配置 vbadmin 密码", f"异常: {e}"))
                    finally:
                        post.close()
                else:
                    logger.info("跳过 vbadmin 密码配置（flow.vbadmin=False）")
                    phase3_results.append(("-", "配置 vbadmin 密码", "跳过（flow.vbadmin=False）"))

                # 汇总表（需求3）
                logger.info("\n" + "=" * 60)
                logger.info("装后配置汇总:")
                failed = [r for r in phase3_results if r[2] not in ("成功",) and not r[2].startswith("跳过")]
                for node, step, status in phase3_results:
                    logger.info(f"  [{node}] {step}: {status}")
                if failed:
                    logger.warning(f"  ⚠ 有 {len(failed)} 个失败/异常项（详见上方各步骤日志）")
                else:
                    logger.info("  ✓ 全部成功（或按 flow 跳过）")
                logger.info("=" * 60)
            else:
                logger.info("跳过装后配置")

            # --- Phase 3.5: 安装后检查 (vcheck 上线检查 + 集群主备切换测试) ---
            # vcheck 每个 DN 节点跑；主备切换仅集群（dn_count>1）。
            if not args.skip_postcheck:
                # vcheck：在所有 DN 节点跑（单机=1个DN，集群=多个DN；纯CM节点无DN数据跳过）
                for i, ip in enumerate(dn_ips):
                    logger.info(f"\n阶段 3.5: vcheck 上线检查 [{ip}] ({i+1}/{len(dn_ips)})")
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        logger.warning(f"vcheck SSH 连接失败，跳过: {ip}")
                        continue
                    try:
                        post = PostInstall(node_ssh, config)
                        try:
                            post.run_vcheck()
                        finally:
                            post.close()
                    except Exception as e:
                        logger.warning(f"vcheck 异常 [{ip}]: {e}")
                    finally:
                        release_node(node_ssh)

                # 主备切换测试：仅集群
                if dn_count > 1:
                    logger.info(f"\n阶段 3.5: 集群主备切换测试 [主节点 {dn_ips[0]}]")
                    post = PostInstall(ssh, config)
                    try:
                        post.cluster_switchover_test()
                    except Exception as e:
                        logger.warning(f"主备切换测试异常: {e}")
                    finally:
                        post.close()
                else:
                    logger.info("单机模式，跳过主备切换测试")
            else:
                logger.info("跳过安装后检查（vcheck 上线检查 + 主备切换）")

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

            # v2.0.13：安装完成 HTML 报告（成功/失败均生成）。WebUI 以
            # __INSTALL_REPORT__ 协议行捕获路径，任务页自动弹出下载。
            if args.mode != 'uninstall':
                try:
                    from utils.install_report import generate_install_report
                    _report = generate_install_report(ssh, config, args.mode,
                                                      success=True)
                    if _report:
                        logger.info(f"安装报告已生成: {_report}")
                        print(f"__INSTALL_REPORT__:{_report}", flush=True)
                except Exception as e:
                    logger.warning(f"安装报告生成失败: {e}")

            # 始终收集远程安装日志到本地（不管成功失败）
            if ssh and args.mode != 'uninstall':
                try:
                    collect_failed_logs(ssh, config, project_root, config_path=args.config)
                except Exception as e:
                    logger.warning(f"安装日志收集失败: {e}")

    except Exception as e:
        if ssh and args.mode != 'uninstall' and not log_archive_collected:
            try:
                collect_failed_logs(ssh, config, project_root, config_path=args.config)
                log_archive_collected = True
            except Exception as collect_err:
                logger.warning("失败日志收集异常: {}".format(collect_err))
        # v3.0.1（B10）：失败现场残留清单——按配置推导路径逐项探测，本地出
        # 清理报告 + 节点侧落 /tmp 标记（下轮预检消费）。只告警绝不清删。
        if ssh and args.mode != 'uninstall':
            try:
                from utils.residue import generate_residue_report
                _residue = generate_residue_report(ssh, config, project_root, logger)
                if _residue:
                    logger.info(f"★残留清理清单已生成: {_residue}")
            except Exception as residue_err:
                logger.warning(f"残留清单生成失败（不影响失败处理）: {residue_err}")
        logger.error(f"执行失败: {e}")
        # v2.0.13：失败也出报告（含失败信息，便于交付留档/排障）
        if args.mode != 'uninstall':
            try:
                from utils.install_report import generate_install_report
                _report = generate_install_report(ssh, config, args.mode,
                                                  success=False, error=str(e))
                if _report:
                    print(f"__INSTALL_REPORT__:{_report}", flush=True)
            except Exception:
                pass
        sys.exit(1)
    finally:
        if ssh:
            ssh.disconnect()


if __name__ == '__main__':
    main()
