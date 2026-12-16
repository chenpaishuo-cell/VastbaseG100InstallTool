#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.0.1（B10）：安装失败残留清理清单 + 下轮预检消费 + 共存集群识别。

12-11 客户案：同一晚 7 次安装尝试连撞 GAUSS-50306/51808/50202/51806，其中
工具命令超时直接杀 gs_install 留下半装状态是残留主要来源——用户只能猜路径。

三件套：
  1. 失败时 generate_residue_report()：按配置推导本工具可能动过的全部路径，
     逐节点探测存在性，本地 logs/ 生成"残留清理清单"（带 root 命令块）；
     同时在节点侧 /tmp/vb_install_residual_<user>.json 落标记（下轮预检消费，
     /tmp 生命周期与"当晚连续重试"的真实痛点窗口匹配）。
  2. 装前 check_residual_state()：读到节点侧标记 → 打印精确路径与清理指引；
     顺带检测同机共存 vastbase 实例（其它用户名下 gaussdb/has_server/cm_agent
     进程）→ 仲裁复用/多实例提示（本工具清理范围按用户隔离，勿动他人目录）。

注意：清单是给人看的排障资产，绝不由工具自动执行——删除动作仍走既有的
cleanup_old_installation（有跨集群保护）或人工确认。
"""
import json
import time

# 节点侧失败标记（每用户一份，重试失败覆盖更新）
MARKER_TMPL = "/tmp/vb_install_residual_{user}.json"

# 共存探测的 vastbase 特征进程（comm 名）
_COEXIST_COMMS = ("gaussdb", "has_server", "cm_agent", "om_monitor")


def build_residue_items(config):
    """按配置推导可能残留的 (label, path) 清单（不探测，纯推导）。"""
    username = config.get('USERNAME', 'vastbase')
    data_dir = (config.get('DATA_DIR', '/data') or '/data').rstrip('/')
    home_site = (config.get('HOME_SITE', f'/home/{username}/vasthome') or '').rstrip('/')
    tool_site = (config.get('TOOL_SITE', f'/home/{username}/tool') or '').rstrip('/')
    soft_site = (config.get('SOFT_SITE', '/data/soft') or '').rstrip('/')
    has_site = (config.get('HAS_SITE', f'/home/{username}/has') or '').rstrip('/')
    backup_dir = (config.get('BACKUP_DIR', '/backup') or '/backup').rstrip('/')
    stats_root = (config.get('STATS_TEMP_ROOT', '/stat_tmp') or '/stat_tmp').rstrip('/')

    items = [
        ("数据库数据目录", f"{data_dir}/vastdata"),
        ("数据库日志目录", f"{data_dir}/vblogs"),
        ("共享 tmp（gs_preinstall 要求空）", f"{data_dir}/tmp"),
        ("vastbase 子目录", f"{data_dir}/vastbase"),
        ("数据库 Home", home_site),
        ("工具目录", tool_site),
        ("软件包目录", soft_site),
        ("HAS 目录", has_site),
        ("备份目录", backup_dir),
        ("stats tmpfs 挂载点", stats_root),
        ("环境文件", f"/home/{username}/.Vastbase"),
        ("vcheck 临时目录", "/tmp/vcheck_install"),
        ("本工具 systemd 单元", f"/etc/systemd/system/set_tmpfs_owner_{username}.service"),
    ]
    return username, items


def probe_node_residual(node_ssh, config, logger=None):
    """在节点上探测残留项存在性，返回 (username, [(label, path, exists), ...])。"""
    username, items = build_residue_items(config)
    probed = []
    for label, path in items:
        _, _, code = node_ssh.execute_sudo(f'test -e "{path}"')
        probed.append((label, path, code == 0))
    # crontab 单独探测（非路径）
    out, _, code = node_ssh.execute(f"crontab -u {username} -l 2>/dev/null | head -1")
    probed.append(("crontab 定时任务（%s）" % username, f"crontab -u {username}", code == 0 and bool((out or '').strip())))
    if logger:
        existing = [p for _, p, e in probed if e]
        logger.info(f"残留探测 [{node_ssh.host}]: {len(existing)}/{len(probed)} 项在盘")
    return username, probed


def write_node_marker(node_ssh, config, logger=None, probed=None):
    """节点侧落失败标记（下轮预检消费）。返回 marker 路径。

    probed 可传入已探测结果避免重复探测（generate_residue_report 复用）。
    """
    if probed is None:
        username, probed = probe_node_residual(node_ssh, config, logger)
    else:
        username = config.get('USERNAME', 'vastbase')
    marker = MARKER_TMPL.format(user=username)
    payload = {
        "ts": int(time.time()),
        "host": getattr(node_ssh, "host", ""),
        "username": username,
        "paths": [{"label": lb, "path": p} for lb, p, exists in probed if exists],
    }
    # root 会话写 /tmp 属 root，预检同样 root 读，无权限问题；内容经 shlex 安全化
    import shlex
    node_ssh.execute_sudo(
        "echo {} > {}".format(shlex.quote(json.dumps(payload, ensure_ascii=False)), marker)
    )
    if logger:
        logger.info(f"节点侧残留标记已写入 [{node_ssh.host}]: {marker}")
    return marker


def _cleanup_command_block(username, probed, config):
    """生成 root 手工清理命令块（人类执行，工具绝不自动跑）。"""
    lines = [
        "# —— 以下命令逐条人工确认后以 root 执行（工具不自动执行）——",
        "# 0) 停本用户残留进程（只杀本用户，勿动其它实例）",
        f"pkill -KILL -u {username} 2>/dev/null || true",
        "# 1) 定时任务",
        f"crontab -u {username} -r 2>/dev/null || true",
        "# 2) systemd 单元（仅本工具生成的）",
        f"systemctl disable --now set_tmpfs_owner_{username} 2>/dev/null || true",
        f"rm -f /etc/systemd/system/set_tmpfs_owner_{username}.service",
        "systemctl daemon-reload",
        "# 3) stats tmpfs（fstab 行 + 卸载）",
        "umount /stat_tmp 2>/dev/null || true",
        r"sed -i '\|/stat_tmp|d' /etc/fstab",
        "# 4) 目录（★同机共存其它实例时，只删本用户名下路径，严禁扩大范围）",
    ]
    dir_paths = [p for lb, p, e in probed if e and p.startswith('/') and 'crontab' not in p
                 and not p.startswith('/etc/systemd') and p != '/stat_tmp']
    if dir_paths:
        lines.append("rm -rf " + " ".join("'{}'".format(p) for p in dir_paths))
    lines += [
        "# 5) 用户与组（可选，最后执行；确认无其它数据后再删）",
        f"userdel -r {username} 2>/dev/null || true",
        f"groupdel $(id -gn {username} 2>/dev/null) 2>/dev/null || true",
    ]
    return "\n".join(lines)


def generate_residue_report(ssh, config, project_root, logger=None):
    """失败路径总入口：主节点探测 + 节点侧标记 + 本地清单 md。

    只处理主连接节点（失败现场通常主节点即第一现场；其余节点由预检标记
    机制在重试时兜底提示）。返回本地报告路径，异常由调用方兜底。
    """
    from pathlib import Path
    username, probed = probe_node_residual(ssh, config, logger)
    write_node_marker(ssh, config, logger, probed=probed)

    ts = int(time.time())
    local_dir = Path(project_root) / 'logs'
    local_dir.mkdir(parents=True, exist_ok=True)
    report = local_dir / f"residue_cleanup_{ts}.md"

    existing = [(lb, p) for lb, p, e in probed if e]
    mode = config.get('MODE', '1dn')
    lines = [
        "# 安装失败残留清理清单",
        "",
        f"- 生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 节点: {getattr(ssh, 'host', '?')}（主节点；多节点时其余节点重试时由预检标记提示）",
        f"- 模式/用户: {mode} / {username}",
        f"- 在盘残留: {len(existing)} 项",
        "",
        "## 残留项",
        "",
    ]
    if existing:
        for lb, p in existing:
            lines.append(f"- [{lb}] `{p}`")
    else:
        lines.append("- （无——主要残留可能在用户/组或本清单未覆盖的自定义路径）")
    lines += [
        "",
        "## 手工清理命令（root，逐条确认）",
        "",
        "```bash",
        _cleanup_command_block(username, probed, config),
        "```",
        "",
        "## 说明",
        "",
        "- 重装可直接勾选“清理旧安装”由工具清理（跨集群保护只动本用户范围）；",
        "  本清单用于工具清理不可达/不想全清时的精准手工路径。",
        "- 同机共存其它 vastbase 实例（仲裁复用/多实例）：严禁清理他人用户目录，",
        "  端口须错开，DATA_DIR/HOME 不要与现有实例重叠。",
        f"- 节点侧已落标记 {MARKER_TMPL.format(user=username)}，",
        "  下次安装预检会自动提示（重启后 /tmp 清空属正常）。",
        "",
    ]
    report.write_text("\n".join(lines), encoding="utf-8")
    if logger:
        logger.info(f"残留清理清单已生成: {report}")
    return str(report)


def check_residual_state(ssh, config, logger):
    """装前预检：读节点侧失败标记 + 同机共存实例识别（全部只告警不阻断）。"""
    username = config.get('USERNAME', 'vastbase')
    marker = MARKER_TMPL.format(user=username)
    out, _, code = ssh.execute(f"cat {marker} 2>/dev/null")
    if code == 0 and (out or '').strip():
        try:
            payload = json.loads(out.strip())
            paths = [it.get("path", "") for it in payload.get("paths", []) if it.get("path")]
            ts = payload.get("ts")
            when = time.strftime('%Y-%m-%d %H:%M', time.localtime(ts)) if ts else "未知时间"
            logger.warning(
                f"检测到上次安装失败残留标记（{when} 生成，{marker}）："
                f"在盘残留 {len(paths)} 项"
            )
            for p in paths:
                logger.warning(f"  残留: {p}")
            logger.warning(
                "重装请勾选“清理旧安装”（范围仅限用户 {}），或按 logs/residue_cleanup_*.md "
                "清单手工精准清理；同机共存其它实例时严禁扩大清理范围。".format(username)
            )
        except (ValueError, TypeError):
            logger.warning(f"残留标记解析失败（忽略）: {marker}")

    # 同机共存实例识别：vastbase 特征进程按属主用户过滤（Python 侧精确排除
    # 本用户——grep -v 正则对含元字符用户名/前缀用户名不可靠）
    out, _, code = ssh.execute(
        "ps -eo user:32,comm= 2>/dev/null | grep -E '{}' || true".format(
            "|".join(_COEXIST_COMMS)
        )
    )
    others = set()
    if code == 0 and (out or '').strip():
        for ln in out.strip().splitlines():
            parts = ln.split()
            if len(parts) >= 2 and parts[0] != username:
                others.add(parts[0])
    if others:
        logger.warning(
            "检测到同机其它 vastbase 实例正在运行（用户: {}）——仲裁复用/多实例场景："
            "本工具的清理与安装范围仅限用户 {}；请确认端口已错开、"
            "DATA_DIR/HOME 等路径不与现有实例重叠。".format(", ".join(sorted(others)), username)
        )
    return True
