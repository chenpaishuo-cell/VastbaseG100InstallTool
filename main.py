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


def collect_failed_logs(ssh, config, project_root, config_path=None):
    """安装失败时收集远程 OM 日志并下载到本地"""
    logger = get_logger()
    tool_logger = get_tool_logger()  # 工具层错误（日志收集/网络传输）单独记 tool.log
    data_dir = config.get('DATA_DIR', '/data')
    soft_site = config.get('SOFT_SITE', '/data/soft')
    timestamp = int(time.time())
    remote_archive = f"/tmp/install_logs_{timestamp}.tar.gz"

    xml_path = f"{soft_site}/vastbase-installer/cluster_config.xml"

    logger.info("正在收集远程安装日志...")
    ssh.execute(
        f"cd / && tar -czf {remote_archive} --ignore-failed-read "
        f"{data_dir}/vblogs {soft_site}/install.log {soft_site}/*.log {xml_path} "
        f"2>/dev/null || true",
        timeout=120
    )

    # 将本次任务的 JSON 配置也追加到归档
    if config_path and os.path.isfile(config_path):
        local_dir = str(Path(project_root) / 'logs')
        Path(local_dir).mkdir(parents=True, exist_ok=True)
        local_config = os.path.join(local_dir, f'install_config_{timestamp}.json')
        shutil.copy2(config_path, local_config)

    stdout, _, code = ssh.execute(f"stat -c %s {remote_archive} 2>/dev/null || echo 0")
    if stdout.strip() == "0" or code != 0:
        logger.warning("远程日志打包失败或为空")
        tool_logger.error("远程日志打包失败或为空（工具层：远程 SSH/tar 执行异常）")
        return

    local_dir = str(Path(project_root) / 'logs')
    Path(local_dir).mkdir(parents=True, exist_ok=True)
    local_archive = os.path.join(local_dir, f'install_logs_{timestamp}.tar.gz')

    _, stderr, code = ssh.download_file(remote_archive, local_archive)
    if code != 0:
        logger.error(f"日志下载失败: {stderr}")
        tool_logger.error(f"日志下载失败（工具层：SFTP 传输异常）: {stderr}")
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
        help='跳过安装后检查（precheck 脚本 + 集群主备切换测试）'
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

            # --- Phase 1.5: dbuser SSH 互信 (集群 + deb 生态系统) ---
            _force_dbuser_trust = config.get('PKG_ECOSYSTEM') == 'deb' and len(cluster_ips) >= 2
            if _force_dbuser_trust:
                _dbuser = config.get('USERNAME', 'vastbase')
                logger.info("\n阶段 1.5: 建立 {} 用户 SSH 互信".format(_dbuser))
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

                # 数据库参数仅在主 DN 节点配置
                flow = config.get('_INSTALL_FLOW', {})
                if flow.get('standardParams', True):
                    logger.info(f"\n阶段 3: 配置数据库参数 [主节点 {dn_ips[0]}]")
                    post = PostInstall(ssh, config)
                    try:
                        if not post.configure_database_params():
                            logger.warning("数据库参数配置失败")
                            phase3_results.append((dn_ips[0], "刷入标准化参数", "失败"))
                        else:
                            logger.info("数据库参数配置: 成功")
                            phase3_results.append((dn_ips[0], "刷入标准化参数", "成功"))
                    except Exception as e:
                        phase3_results.append((dn_ips[0], "刷入标准化参数", f"异常: {e}"))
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

            # --- Phase 3.5: 安装后检查 (precheck + 集群主备切换测试) ---
            # precheck 每个节点跑；主备切换仅集群（dn_count>1）。
            if not args.skip_postcheck:
                # precheck：在所有 DN 节点跑（单机=1个DN，集群=多个DN；纯CM节点无DN数据跳过）
                for i, ip in enumerate(dn_ips):
                    logger.info(f"\n阶段 3.5: precheck 检查 [{ip}] ({i+1}/{len(dn_ips)})")
                    node_ssh = connect_node(ip)
                    if not node_ssh:
                        logger.warning(f"precheck SSH 连接失败，跳过: {ip}")
                        continue
                    try:
                        post = PostInstall(node_ssh, config)
                        try:
                            post.run_precheck()
                        finally:
                            post.close()
                    except Exception as e:
                        logger.warning(f"precheck 异常 [{ip}]: {e}")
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
                logger.info("跳过安装后检查（precheck + 主备切换）")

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
        logger.error(f"执行失败: {e}")
        sys.exit(1)
    finally:
        if ssh:
            ssh.disconnect()


if __name__ == '__main__':
    main()
