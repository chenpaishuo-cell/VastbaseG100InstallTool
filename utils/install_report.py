#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装完成 HTML 报告（v2.0.13，2026-11-26）。

需求：安装完成后输出一份可下载到本地的报告，内容含安装路径、备份路径、
用户密码（vastbase / vbadmin）、集群状态。选 HTML 而非 PDF：零外部依赖、
浏览器可直接打开、Ctrl+P 即可另存 PDF，WebUI 下载后离线可看。

生成时机：main.py 收尾处调用（成功/失败均生成），路径以
`__INSTALL_REPORT__:` 前缀行打印——WebUI 以 subprocess 跑 main 并逐行读
stdout（与 __LOG_ARCHIVE__ 同协议），任务页自动弹出下载。

安全提示：报告含明文密码，仅限交付留存；文件落在安装机本地 reports/ 目录，
WebUI 下载后建议删除。
"""
import html
import os
import re
import time

_REPORT_CSS = """
body { font-family: 'Segoe UI', 'Microsoft YaHei', sans-serif; color: #1e293b;
       background: #f1f5f9; margin: 0; padding: 24px; }
.sheet { max-width: 860px; margin: 0 auto; background: #fff; border-radius: 10px;
         box-shadow: 0 2px 8px rgba(15,23,42,.08); padding: 32px 36px; }
h1 { font-size: 22px; margin: 0 0 4px 0; }
h2 { font-size: 16px; margin: 28px 0 10px 0; padding-bottom: 6px;
     border-bottom: 2px solid #e2e8f0; }
table { border-collapse: collapse; width: 100%; font-size: 13.5px; }
th, td { border: 1px solid #e2e8f0; padding: 7px 10px; text-align: left; }
th { background: #f8fafc; width: 220px; }
.meta { color: #64748b; font-size: 12.5px; margin: 0 0 8px 0; }
.badge { display: inline-block; padding: 2px 12px; border-radius: 999px;
         font-size: 12.5px; font-weight: 700; color: #fff; }
.badge.ok { background: #16a34a; }
.badge.fail { background: #dc2626; }
.warn { background: #fef2f2; border: 1px solid #fecaca; color: #b91c1c;
        border-radius: 8px; padding: 10px 14px; font-size: 13px; margin-top: 10px; }
pre { background: #0f172a; color: #e2e8f0; border-radius: 8px; padding: 12px 14px;
      font-size: 12.5px; line-height: 1.55; overflow-x: auto; white-space: pre-wrap;
      word-break: break-all; }
.muted { color: #64748b; font-size: 12px; }
"""


def _table(rows):
    """rows: [(label, value)] → 两列表格 HTML"""
    body = "".join(
        f"<tr><th>{html.escape(str(k))}</th><td>{html.escape(str(v))}</td></tr>"
        for k, v in rows
    )
    return f"<table>{body}</table>"


def _detect_pgdata(ssh, data_dir):
    """探测实际 PGDATA（与 PostInstall._detect_pgdata 同判据，root 视角）"""
    if not ssh or not data_dir:
        return ""
    base = data_dir.rstrip("/")
    for candidate in (base + "/vastdata", base):
        try:
            _, _, code = ssh.execute_sudo(
                'test -f "{}/postgresql.conf"'.format(candidate))
            if code == 0:
                return candidate
        except Exception:
            return ""
    return base + "/vastdata"


def _cluster_status(ssh, config, pgdata):
    """采集集群状态：优先 cm_ctl query（CM 接管形态），回退 vb_ctl status。"""
    if not ssh:
        return "(SSH 会话不可用，未采集)", ""
    user = config.get('USERNAME', 'vastbase')
    out, err, rc = ("", "", 1)
    method = ""
    try:
        out, err, rc = ssh.execute_sudo(
            "su - {u} -c 'source ~/.Vastbase && cm_ctl query'".format(u=user),
            timeout=40)
        if rc == 0 and "cluster_state" in (out or ""):
            method = "cm_ctl query"
    except Exception:
        pass
    if method != "cm_ctl query":
        try:
            out2, err2, rc2 = ssh.execute_sudo(
                "su - {u} -c 'source ~/.Vastbase && vb_ctl status -D {d}'".format(
                    u=user, d=pgdata or config.get('DATA_DIR', '')),
                timeout=40)
            if rc2 == 0 or (out2 or "").strip():
                out, rc, method = out2, rc2, "vb_ctl status"
            else:
                method = method or "cm_ctl query / vb_ctl status"
        except Exception:
            method = method or "cm_ctl query / vb_ctl status"
    text = ((out or "") + ("\n[stderr]\n" + err if err and err.strip() else ""))
    if not text.strip():
        text = "(未取得输出，rc={})".format(rc)
    return text, method


def _oswatch_status(ssh):
    if not ssh:
        return ""
    try:
        out, _, _ = ssh.execute(
            "ps -ef | grep OSWatcher | grep -v grep | wc -l")
        n = (out or "0").strip()
        return n + " 个相关进程" + ("（运行中）" if n.isdigit() and int(n) > 1 else "（未见运行）")
    except Exception:
        return "(采集失败)"


def generate_install_report(ssh, config, mode, success=True, error=None,
                            project_root=None):
    """生成 HTML 安装报告并落盘，返回本地路径（失败返回 None）。

    Args:
        ssh: 主节点 root SSH 会话（可为 None——极早期失败时仍有报告）
        config: 安装配置字典
        mode: 安装模式（1dn / 1cm1dn / 3cm2dn ...）
        success: 安装是否成功
        error: 失败时的错误信息
        project_root: 工程根（写 reports/；缺省用 _PROJECT_ROOT）
    """
    project_root = project_root or config.get('_PROJECT_ROOT', '.') or '.'
    timestamp = int(time.time())
    gen_time = time.strftime('%Y-%m-%d %H:%M:%S')

    # 源码形态读 VERSION；exe/打包形态只有 .version（宣传行，含 v2.0.13 - <hash>），
    # 依次兜底并从 .version 中提取纯版本号
    version = ""
    for vfile in ('VERSION', '.version'):
        try:
            with open(os.path.join(project_root, vfile), encoding='utf-8') as f:
                raw = f.read().strip()
        except OSError:
            continue
        if vfile == 'VERSION':
            version = raw
        else:
            m = re.search(r'v(\d+\.\d+\.\d+(?:-\w+)?)', raw)
            version = m.group(1) if m else raw
        if version:
            break

    username = config.get('USERNAME', 'vastbase')
    data_dir = config.get('DATA_DIR', '')
    pgdata = _detect_pgdata(ssh, data_dir)
    cluster_text, cluster_method = _cluster_status(ssh, config, pgdata)
    oswatch = _oswatch_status(ssh)

    cluster_ips = config.get('CLUSTER_IP', [])
    if isinstance(cluster_ips, str):
        cluster_ips = [cluster_ips]
    nodes = "、".join(cluster_ips) if cluster_ips else "（单机 / 未配置）"

    compat = config.get('_DB_COMPATIBILITY_LABEL', '') or config.get('DB_COMPATIBILITY', '')

    # ---- 路径表 ----
    path_rows = [
        ("数据目录 DATA_DIR", data_dir or "—"),
        ("实例目录 PGDATA", pgdata or "—"),
        ("数据库安装目录 HOME_SITE", config.get('HOME_SITE', '') or "—"),
        ("工具目录 TOOL_SITE", config.get('TOOL_SITE', '') or "—"),
        ("软件包目录 SOFT_SITE", config.get('SOFT_SITE', '') or "—"),
        ("HAS 目录 HAS_SITE", config.get('HAS_SITE', '') or "—"),
        ("备份目录 BACKUP_DIR", config.get('BACKUP_DIR', '') or "—"),
        ("OSWatcher 部署目录", (config.get('BACKUP_DIR', '').rstrip('/') + '/oswbb') or "—"),
    ]

    # ---- 备份表 ----
    flow = config.get('_INSTALL_FLOW', {}) or {}
    backup_cfg = config.get('BACKUP', {}) or {}
    if flow.get('backup'):
        backup_rows = [
            ("备份根目录", config.get('BACKUP_DIR', '') or "—"),
            ("备份实例名", backup_cfg.get('instance', 'BACKUP')),
            ("保留天数", str(backup_cfg.get('retentionDays', '7')) + " 天"),
            ("全备份保留份数", str(backup_cfg.get('fullCopies', '2'))),
            ("归档日志保留", str(backup_cfg.get('archiveDays', '3')) + " 天"),
            ("压缩算法", str(backup_cfg.get('compress', 'zlib'))
             + "（级别 " + str(backup_cfg.get('compressLevel', '5')) + "）"),
            ("并行度", str(backup_cfg.get('parallel', '4'))),
            ("备份日志目录", backup_cfg.get('logDir', '') or "—"),
            ("定时策略", "crontab 每日 01:00 全量备份"),
        ]
        backup_html = _table(backup_rows)
    else:
        backup_html = "<p class='muted'>本次安装未启用自动备份配置。</p>"

    # ---- 密码表 ----
    def _mask(p):
        return p if p else "（未设置 / 未采集）"
    password_rows = [
        ("OS 用户 {}（登录密码）".format(username), _mask(config.get('OS_PASSWORD', ''))),
        ("数据库初始密码（DB_PASSWORD）", _mask(config.get('DB_PASSWORD', ''))),
        ("vbadmin 数据库用户密码", _mask(config.get('VBADMIN_PASSWORD', ''))),
    ]

    status_badge = ("<span class='badge ok'>安装成功</span>" if success
                    else "<span class='badge fail'>安装失败</span>")
    error_block = ""
    if error:
        error_block = ("<h2>失败信息</h2><pre>{}</pre>").format(html.escape(str(error)[:4000]))

    title_mode = {"1dn": "单机（1dn）", "1cm1dn": "单机带CM（1cm1dn）"}.get(mode, mode)

    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>Vastbase 安装报告 {gen_time}</title>
<style>{_REPORT_CSS}</style></head>
<body><div class="sheet">
<h1>Vastbase G100 自动安装报告 {status_badge}</h1>
<p class="meta">生成时间：{html.escape(gen_time)} ｜ 安装模式：{html.escape(title_mode)} ｜
工具版本：v{html.escape(version)} ｜ 报告编号：install_report_{timestamp}_{html.escape(mode)}</p>

<h2>一、集群与节点</h2>
{_table([
    ("安装模式", title_mode),
    ("节点 IP", nodes),
    ("数据库端口", config.get('PGPORT', '5432')),
    ("数据库用户", username),
    ("兼容模式", compat or "—"),
    ("OSWatcher 监控", oswatch or "—"),
])}

<h2>二、安装路径</h2>
{_table(path_rows)}

<h2>三、备份配置</h2>
{backup_html}

<h2>四、用户密码（交付留存）</h2>
{_table(password_rows)}
<div class="warn">⚠ 本报告包含明文密码，仅限安装交付留存使用。请妥善保管，
建议交接完成后立即删除本文件，或转移至受控的密码管理渠道。</div>

<h2>五、集群状态（{html.escape(cluster_method or '采集方式未知')}）</h2>
<pre>{html.escape(cluster_text)}</pre>
{error_block}
<p class="muted">报告由 Vastbase Auto Install v{html.escape(version)} 自动生成；
集群状态为生成时刻快照，后续可用 cm_ctl query / vb_tool health 实时查询。</p>
</div></body></html>
"""

    reports_dir = os.path.join(project_root, 'reports')
    try:
        os.makedirs(reports_dir, exist_ok=True)
        report_path = os.path.join(
            reports_dir, "install_report_{}_{}.html".format(timestamp, mode))
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write(doc)
        return report_path
    except OSError:
        return None
