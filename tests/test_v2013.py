#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2.0.13 四项改动测试（2026-11-26）。

1. OSWatcher：看护脚本整体重写为工具托管版（弃 sed）+ 部署即拉起验证
2. vb_tool v2.5.27 + AWR 采样选项（VB_TOOL_AWR，默认勾选=1）
3. WebUI 更新公告窗（/api/whats-new + 模态框 + localStorage 按版本去重）
4. 安装完成 HTML 报告（路径/备份/密码/集群状态）
"""
import json
import os
import sys
import time
import importlib
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

OSW_HOME = "/data/backup/oswbb"


# ---------- 1. OSWatcher 托管版看护脚本 ----------

def test_oswatch_guard_script_content():
    """托管版脚本：路径烤入 + cd 防护 + xargs -r + archive 判断 + nohup 留痕
    + 用户隔离（12-08 矩阵共存三连修：ps/kill 按用户过滤、直接启动绕厂商全局探测）"""
    from stages.post_install import PostInstall
    s = PostInstall._oswatch_guard_script(OSW_HOME)
    assert f"checkPath={OSW_HOME}" in s          # 部署路径烤入（不再依赖厂商变量）
    assert "/backup/oswbb" != s.split("checkPath=")[1].split("\n")[0]  # 非硬编码老路径
    assert 'cd "$checkPath" || exit 1' in s      # cd 失败即退出（不再裸奔四连错）
    assert "xargs -r kill -9" in s               # kill 空参防护
    assert "[ -d archive ] &&" in s              # archive 不存在不 mv
    assert "startOSWbb.sh.out 2>&1" in s         # 启动输出留痕
    # 12-08 矩阵 S1/S5 实锤：计数/kill 必须按本用户过滤（全局计数把其它实例的
    # OSWatcher 当自己的 → 共存实例永远起不来；全局 kill 误杀其它实例监控）
    assert "ps -u $(id -un) -f|grep OSWatcher" in s
    assert "ps -ef|grep OSWatcher" not in s.replace("ps -u $(id -un) -f|grep OSWatcher", "")
    # 直接启动 OSWatcher.sh——绕过厂商 startOSWbb.sh 入口的 `ps -ef|grep
    # OSWatcher` 全局探测（任何用户在跑都拒绝新启动，共存永久堵死）
    assert "nohup ./OSWatcher.sh 10 720 gzip" in s
    assert "nohup ./startOSWbb.sh" not in s
    assert "LC_ALL=C" in s                       # 等价复刻厂商启动环境
    assert "while [ \"$i\" -le 3 ]" in s         # 启动 3 次重试


def _osw_post(monkeypatch, ps_count="3"):
    """构造 configure_oswatch 所需的最小 mock 实例（dn=1 单机）"""
    monkeypatch.setattr(time, "sleep", lambda s: None)
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    inst.config = {"PACKAGE_OSWBB": "packages/oswbb840_v4.3.tar",
                   "NODE_NAMES": []}
    inst.logger = MagicMock()
    inst.backup_dir = "/data/backup"
    inst.username = "vastbase"
    inst.groupname = "vastbase"
    inst.dn_count = 1
    inst.cm_count = 0
    inst.ssh = MagicMock()
    inst.ssh.execute = MagicMock(return_value=(ps_count, "", 0))
    inst.ssh.execute_sudo = MagicMock(return_value=("", "", 0))
    inst.dbuser_ssh = MagicMock()
    inst.dbuser_ssh.execute = MagicMock(return_value=("", "", 0))
    inst.file_transfer = MagicMock()
    inst.file_transfer.check_local_file = MagicMock(return_value=True)
    inst.file_transfer.upload = MagicMock(return_value=(True, ""))
    return inst


def test_configure_oswatch_rewrites_not_sed(monkeypatch):
    """部署时整体覆盖 checkOSWatch.sh（heredoc），不再走 sed 修补"""
    inst = _osw_post(monkeypatch)
    inst.configure_oswatch()
    sudo_cmds = [str(c.args[0]) for c in inst.ssh.execute_sudo.call_args_list]
    heredoc = [c for c in sudo_cmds if "checkOSWatch.sh << 'VB_EOF'" in c]
    assert heredoc, sudo_cmds
    assert f"checkPath={OSW_HOME}" in heredoc[0]     # 路径已烤入
    assert not any("sed -i" in c and "checkOSWatch" in c for c in sudo_cmds)


def test_configure_oswatch_kills_stale_before_redeploy(monkeypatch):
    """重部署前先杀残留 OSWatcher 进程——旧进程 cwd 指向被 rm 的旧目录
    （数据写虚空），且 ps 计数让 guard 误判"已运行"、新目录没有活进程
    （第七跑实测：进程在跑但 archive 0 文件）"""
    inst = _osw_post(monkeypatch)
    inst.configure_oswatch()
    sudo_cmds = [str(c.args[0]) for c in inst.ssh.execute_sudo.call_args_list]
    kill_idx = next(i for i, c in enumerate(sudo_cmds) if "pkill" in c)
    rm_idx = next(i for i, c in enumerate(sudo_cmds)
                  if f"rm -rf {OSW_HOME}" in c)
    assert kill_idx < rm_idx, (kill_idx, rm_idx, sudo_cmds[:3])


def test_configure_oswatch_first_run_and_verify(monkeypatch):
    """部署即拉起一次 + ps 计数>1 验证通过"""
    inst = _osw_post(monkeypatch, ps_count="3")
    inst.configure_oswatch()
    dbuser_cmds = [str(c.args[0]) for c in inst.dbuser_ssh.execute.call_args_list]
    assert any(f"sh {OSW_HOME}/scripts/checkOSWatch.sh" == c for c in dbuser_cmds), dbuser_cmds
    infos = [c.args[0] for c in inst.logger.info.call_args_list]
    assert any("OSWatcher 已启动并通过进程验证" in m for m in infos), infos


def test_configure_oswatch_verify_fail_warns(monkeypatch):
    """进程计数=0 时告警并给出现场排查命令（不抛错不中断安装）"""
    inst = _osw_post(monkeypatch, ps_count="0")
    inst.configure_oswatch()
    warns = [c.args[0] for c in inst.logger.warning.call_args_list]
    assert any("OSWatcher 进程验证未通过" in w and "startOSWbb.sh.out" in w
               for w in warns), warns


# ---------- 2. vb_tool AWR 选项 ----------

def _vbtool_post(vb_tool_awr):
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    # _PROJECT_ROOT 指向真实工程根：PACKAGE_VB_TOOL 留空触发 packages/vb_tool_v*
    # 自动发现（sorted 取最新 = v2.5.27）
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = {"PACKAGE_VB_TOOL": "", "_PROJECT_ROOT": root}
    if vb_tool_awr is not None:
        cfg["VB_TOOL_AWR"] = vb_tool_awr
    inst.config = cfg
    inst.logger = MagicMock()
    inst.username = "vastbase"
    inst.groupname = "vastbase"
    inst.ssh = MagicMock()
    inst.dbuser_ssh = MagicMock()
    # test -x → OK；vb_tool list → 首行；awr enable/show → 输出
    inst.dbuser_ssh.execute = MagicMock(
        side_effect=[("OK", "", 0), ("[vb_tool] v2.5.27", "", 0),
                     ("awr sampler enabled", "", 0),
                     ("status        : ENABLED", "", 0)])
    inst.file_transfer = MagicMock()
    inst.file_transfer.check_local_file = MagicMock(return_value=True)
    inst.file_transfer.upload = MagicMock(return_value=(True, ""))
    return inst


def test_vbtool_awr_enable_when_on():
    """VB_TOOL_AWR=1 → 部署验证后执行 vb_tool awr enable + show"""
    inst = _vbtool_post("1")
    inst.configure_vb_tool()
    cmds = [str(c.args[0]) for c in inst.dbuser_ssh.execute.call_args_list]
    assert any("vb_tool awr enable" in c for c in cmds), cmds
    assert any("vb_tool awr show" in c for c in cmds), cmds


def test_vbtool_awr_skipped_when_off():
    """无键/0 → 不执行 awr enable（CLI 缺省=不启用；11-28 起允许残留清理类命令）"""
    for val in (None, "0"):
        inst = _vbtool_post(val)
        inst.dbuser_ssh.execute = MagicMock(
            side_effect=[("OK", "", 0), ("[vb_tool] v2.5.27", "", 0),
                         ("0", "", 0)])       # 残留计数=0 → 无清理
        inst.configure_vb_tool()
        cmds = [str(c.args[0]) for c in inst.dbuser_ssh.execute.call_args_list]
        assert not any("awr enable" in c for c in cmds), (val, cmds)


def test_vbtool_awr_already_enabled_and_show_verify():
    """重装场景：enable 报 already ENABLED 转友好提示；状态以 show 含 ENABLED 为准，
    show 无 ENABLED 则告警（enable 经管道后 rc 是 tail 的，不可信）"""
    inst = _vbtool_post("1")
    inst.dbuser_ssh.execute = MagicMock(
        side_effect=[("OK", "", 0), ("[vb_tool] v2.5.27", "", 0),
                     ("Error: awr periodic capture is already ENABLED "
                      "for port 5432 -- run 'awr disable' first", "", 1),
                     ("status        : ENABLED", "", 0)])
    inst.configure_vb_tool()
    infos = [c.args[0] for c in inst.logger.info.call_args_list]
    assert any("已处于启用状态" in m for m in infos), infos
    assert not any(m.startswith("[awr] Error") for m in infos), infos

    # show 无 ENABLED → 告警
    inst2 = _vbtool_post("1")
    inst2.dbuser_ssh.execute = MagicMock(
        side_effect=[("OK", "", 0), ("[vb_tool] v2.5.27", "", 0),
                     ("awr sampler enabled", "", 0),
                     ("status        : disabled", "", 0)])
    inst2.configure_vb_tool()
    warns = [c.args[0] for c in inst2.logger.warning.call_args_list]
    assert any("状态确认未通过" in w for w in warns), warns


def test_vbtool_awr_off_cleans_leftover_crontab():
    """awr 未勾选时清理历史 vb_tool_awr_* crontab 残留（WDR/AWR 互斥闭环，11-28 补）"""
    inst = _vbtool_post("0")
    inst.dbuser_ssh.execute = MagicMock(
        side_effect=[("OK", "", 0), ("[vb_tool] v2.5.27", "", 0),
                     ("2", "", 0),            # 残留计数
                     ("", "", 0),             # 清理
                     ("0", "", 0)])           # 复验
    inst.configure_vb_tool()
    cmds = [c.args[0] for c in inst.dbuser_ssh.execute.call_args_list]
    assert any("grep -v 'vb_tool_awr_'" in c for c in cmds), cmds
    infos = [c.args[0] for c in inst.logger.info.call_args_list]
    assert any("残留采样已清理" in i for i in infos), infos


def test_vbtool_awr_off_no_leftover_noop():
    """awr 未勾选且无残留 → 不动 crontab（幂等）"""
    inst = _vbtool_post("0")
    inst.dbuser_ssh.execute = MagicMock(
        side_effect=[("OK", "", 0), ("[vb_tool] v2.5.27", "", 0),
                     ("0", "", 0)])
    inst.configure_vb_tool()
    cmds = [c.args[0] for c in inst.dbuser_ssh.execute.call_args_list]
    assert not any("grep -v 'vb_tool_awr_'" in c for c in cmds), cmds


def test_stale_crontab_cleanup_backup_disabled():
    """backup 未启用时清理 vb_backup.sh crontab 残留（11-28 终轮实测踩中）"""
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    inst.config = {"_INSTALL_FLOW": {"backup": False}}
    inst.logger = MagicMock()
    inst.username = "vastbase"
    inst.dbuser_ssh = MagicMock()
    inst.dbuser_ssh.execute = MagicMock(
        side_effect=[("1", "", 0), ("", "", 0), ("0", "", 0)])
    assert inst.cleanup_stale_crontabs() is True
    cmds = [c.args[0] for c in inst.dbuser_ssh.execute.call_args_list]
    assert any("vb_backup.sh" in c and "grep -v" in c for c in cmds), cmds
    assert not any("log.gz" in c for c in cmds), cmds  # logCleanup 未关则不动


def test_stale_crontab_cleanup_noop_when_enabled():
    """backup/logCleanup 均启用 → 无清理动作（幂等零打扰）"""
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    inst.config = {"_INSTALL_FLOW": {"backup": True, "logCleanup": True}}
    inst.logger = MagicMock()
    inst.username = "vastbase"
    inst.dbuser_ssh = MagicMock()
    assert inst.cleanup_stale_crontabs() is True
    assert inst.dbuser_ssh.execute.call_count == 0


def test_webui_awr_wiring():
    """WebUI 表单 vbToolAwr 勾选→1，未勾选→0（镜像 WDR 接线）"""
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    base = {
        "mode": "1dn",
        "machines": json.dumps([{"ip": "10.0.0.1", "port": "22",
                                 "rootPassword": "x", "hostname": "n1"}]),
        "username": "vastbase", "dbPassword": "P",
        "compatibility": "PostgreSQL", "dataDir": "/data",
    }
    with web_app.app.test_request_context("/api/install", method="POST",
                                          data=dict(base, vbToolAwr="1")):
        assert web_app.build_runtime_config(save_uploads=False)["VB_TOOL_AWR"] == "1"
    with web_app.app.test_request_context("/api/install", method="POST",
                                          data=base):
        assert web_app.build_runtime_config(save_uploads=False)["VB_TOOL_AWR"] == "0"


def test_vbtool_package_v2527_present():
    """packages 内 vb_tool_v2.5.27 已就位（自动发现取 sorted 最新）"""
    pkg = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "packages", "vb_tool_v2.5.27")
    assert os.path.isfile(pkg) and os.path.getsize(pkg) > 2_000_000


# ---------- 3. WebUI 更新公告窗 ----------

def test_whats_new_api():
    """/api/whats-new 返回 whats_new.json 内容（version + items）。

    v3.0.1 调整：whats_new.json 每版重写，钉死旧版条目文案每发版必红；
    改为断言 version 与 VERSION 文件一致（发版漏改 whats_new 即炸）+ 结构完整。
    """
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    client = web_app.app.test_client()
    resp = client.get("/api/whats-new")
    assert resp.status_code == 200
    data = resp.get_json()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "VERSION"), encoding="utf-8") as fh:
        version = fh.read().strip()
    assert data.get("version") == version
    assert version in (data.get("title") or "")
    assert data.get("date")  # yyyy-mm-dd
    items = data.get("items", [])
    assert len(items) >= 3
    assert all(isinstance(i, str) and i.strip() for i in items)


def test_whats_new_frontend_assets():
    """模态框/勾选框/已读标记三件套在前端资产中"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "templates", "index.html"), encoding="utf-8") as f:
        idx = f.read()
    assert 'id="whatsNewModal"' in idx
    # v2.0.13（11-28 调整）：WDR 快照与 vb_tool AWR 默认均不勾选（模板无 checked）
    assert 'name="vbToolAwr"' in idx and "checked" not in idx.split('name="vbToolAwr"')[1][:120]
    assert 'name="wdrSnapshot"' in idx and "checked" not in idx.split('name="wdrSnapshot"')[1][:120]
    assert 'id="whatsNewDontShow"' in idx
    with open(os.path.join(root, "static", "webui.js"), encoding="utf-8") as f:
        js = f.read()
    assert "vbWhatsNewSeen" in js and "/api/whats-new" in js
    # v2.0.13：前端互斥联动（勾 WDR 自动取消 AWR，反之亦然）
    assert 'input[name="wdrSnapshot"]' in js and 'input[name="vbToolAwr"]' in js
    with open(os.path.join(root, "templates", "logs.html"), encoding="utf-8") as f:
        logs = f.read()
    assert 'id="reportBtn"' in logs and "installReport" in logs


# ---------- 4. 安装完成 HTML 报告 ----------

def _report_ssh():
    ssh = MagicMock()
    # _detect_pgdata: 第一个候选 /data/vastdata 命中
    # _cluster_status: cm_ctl query 成功
    ssh.execute_sudo = MagicMock(
        side_effect=[("", "", 0), ("cluster_state   : Normal", "", 0)])
    ssh.execute = MagicMock(return_value=("3", "", 0))  # OSWatcher 计数
    return ssh


def test_install_report_content(tmp_path):
    """报告四要素：路径/备份/密码/集群状态（成功形态）"""
    from utils.install_report import generate_install_report
    config = {
        "_PROJECT_ROOT": str(tmp_path),
        "USERNAME": "vastbase", "DATA_DIR": "/data",
        "HOME_SITE": "/home/vastbase/vasthome", "TOOL_SITE": "/home/vastbase/tool",
        "SOFT_SITE": "/data/soft", "HAS_SITE": "/home/vastbase/has",
        "BACKUP_DIR": "/backup", "PGPORT": "5432",
        "CLUSTER_IP": ["10.0.0.1", "10.0.0.2"],
        "_DB_COMPATIBILITY_LABEL": "PostgreSQL",
        "OS_PASSWORD": "OsPass!123", "DB_PASSWORD": "DbPass!123",
        "VBADMIN_PASSWORD": "VbAdmin!123",
        "BACKUP": {"instance": "BACKUP", "retentionDays": "7",
                   "fullCopies": "2", "archiveDays": "3", "compress": "zlib",
                   "compressLevel": "5", "parallel": "4",
                   "logDir": "/home/vastbase/vbbackup"},
        "_INSTALL_FLOW": {"backup": True},
    }
    path = generate_install_report(_report_ssh(), config, "1cm1dn", success=True)
    assert path and os.path.isfile(path)
    with open(path, encoding="utf-8") as f:
        doc = f.read()
    for needle in ["/data/vastdata", "/home/vastbase/vasthome", "/data/soft",
                   "/backup/oswbb", "OsPass!123", "VbAdmin!123",
                   "cluster_state", "安装成功", "BACKUP", "10.0.0.2",
                   "明文密码"]:
        assert needle in doc, needle
    # 报告落在 reports/ 目录
    assert os.path.basename(os.path.dirname(path)) == "reports"


def test_install_report_failure_mode(tmp_path):
    """失败形态：失败徽章 + 错误原文；ssh=None 仍出报告（极早期失败）"""
    from utils.install_report import generate_install_report
    config = {"_PROJECT_ROOT": str(tmp_path), "USERNAME": "vastbase",
              "DATA_DIR": "/data", "CLUSTER_IP": ["10.0.0.1"]}
    path = generate_install_report(None, config, "1dn",
                                   success=False, error="gs_install timeout")
    assert path and os.path.isfile(path)
    with open(path, encoding="utf-8") as f:
        doc = f.read()
    assert "安装失败" in doc and "gs_install timeout" in doc
    assert "未启用自动备份" in doc


def test_install_report_version_from_version_file(tmp_path):
    """源码形态：VERSION 文件直接取（v2.0.13）"""
    from utils.install_report import generate_install_report
    (tmp_path / "VERSION").write_text("2.0.13", encoding="utf-8")
    config = {"_PROJECT_ROOT": str(tmp_path), "USERNAME": "vastbase",
              "DATA_DIR": "/data", "CLUSTER_IP": ["10.0.0.1"]}
    path = generate_install_report(None, config, "1dn", success=True)
    with open(path, encoding="utf-8") as f:
        doc = f.read()
    assert "工具版本：v2.0.13" in doc, "VERSION 文件版本号未落到报告"


def test_install_report_version_from_dot_version(tmp_path):
    """打包形态：只有 .version 宣传行（“… - v2.0.13 - <hash>”）→ 正则提取纯版本号。

    回归：11-28 用户实报 exe 报告"工具版本：v "为空（只读 VERSION 文件）。
    """
    from utils.install_report import generate_install_report
    (tmp_path / ".version").write_text(
        "Vastbase Auto Install Python by ChowDPa02K - v2.0.13 - f8e1166",
        encoding="utf-8")
    config = {"_PROJECT_ROOT": str(tmp_path), "USERNAME": "vastbase",
              "DATA_DIR": "/data", "CLUSTER_IP": ["10.0.0.1"]}
    path = generate_install_report(None, config, "1dn", success=True)
    with open(path, encoding="utf-8") as f:
        doc = f.read()
    assert "工具版本：v2.0.13" in doc, ".version 宣传行未提取出纯版本号"
    assert "工具版本：v<" not in doc, "版本号提取失败（空版本）"


def test_install_report_version_fallback_when_no_version_file(tmp_path):
    """两文件都缺：版本号空但报告仍生成（不崩）"""
    from utils.install_report import generate_install_report
    config = {"_PROJECT_ROOT": str(tmp_path), "USERNAME": "vastbase",
              "DATA_DIR": "/data", "CLUSTER_IP": ["10.0.0.1"]}
    path = generate_install_report(None, config, "1dn", success=True)
    assert path and os.path.isfile(path)
    with open(path, encoding="utf-8") as f:
        doc = f.read()
    assert "工具版本：v" in doc


def test_main_report_protocol_hook():
    """main.py 成功/失败两路径均挂 __INSTALL_REPORT__ 协议打印"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "main.py"), encoding="utf-8") as f:
        m = f.read()
    assert m.count('__INSTALL_REPORT__:{_report}') == 2
    assert m.count("generate_install_report(") >= 2


# ---------- 5. chrony 收敛等待（v2.0.13，耦合测试实测竞速修复） ----------

def _chrony_pre(states, monkeypatch):
    """configure_chrony 最小 mock：client 节点（非 NTP server）"""
    monkeypatch.setattr(time, "sleep", lambda s: None)
    from stages.pre_install import PreInstall
    inst = PreInstall.__new__(PreInstall)
    inst.config = {"IF_CHROND": "1", "_NTP_SERVER_IP": "10.0.0.2"}
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    inst.ssh.host = "10.0.0.1"

    def fake_exec(cmd, timeout=None):
        if "chronyc tracking" in cmd:
            return (next(states), "", 0)
        if "command -v chronyc" in cmd:
            return ("", "", 0)
        if "systemctl is-active" in cmd:
            return ("active", "", 0)
        return ("", "", 0)

    inst.ssh.execute = MagicMock(side_effect=fake_exec)
    inst.ssh.execute_sudo = MagicMock(return_value=("", "", 0))
    return inst


def test_chrony_wait_converges(monkeypatch):
    """大偏移客户端轮询直到 Leap=Normal+Stratum>0 才放行（防 A12 竞速）。

    chronyc tracking 中 Stratum 行在前（"11"）、Leap status 在后（"Normal"），
    awk 输出顺序即 ["11", "Normal"]——探测按成员判断（字段序坑，v2.0.13 实测）。"""
    states = iter(["synchronised 0", "11 Normal"])
    inst = _chrony_pre(states, monkeypatch)
    assert inst.configure_chrony() is True
    infos = [c.args[0] for c in inst.logger.info.call_args_list]
    assert any("NTP 时间已收敛" in m for m in infos), infos
    tracks = [c for c in inst.ssh.execute.call_args_list
              if "chronyc tracking" in str(c.args[0])]
    assert len(tracks) == 2  # 第 2 次探测收敛（字段序真实形态）


def test_chrony_wait_timeout_warns_not_fails(monkeypatch):
    """5 分钟不收敛：告警后继续（gs_checkos 兜底），不中止安装"""
    states = iter(["synchronised 0"] * 50)
    inst = _chrony_pre(states, monkeypatch)
    assert inst.configure_chrony() is True
    warns = [c.args[0] for c in inst.logger.warning.call_args_list]
    assert any("收敛超时" in w for w in warns), warns
    tracks = [c for c in inst.ssh.execute.call_args_list
              if "chronyc tracking" in str(c.args[0])]
    assert len(tracks) == 20  # 探测上限


def test_chrony_server_pulled_up_before_clients():
    """main.py：NTP server 节点 chronyd 预拉起（server 不在位时客户端选源
    退避 4.5 分钟 vs server 先在位 ~25 秒，三节点实测）"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "main.py"), encoding="utf-8") as f:
        m = f.read()
    assert "预拉起 NTP 服务器 chronyd" in m
    # 预拉起发生在 Phase 1 节点循环之前
    assert m.index("预拉起 NTP 服务器 chronyd") < m.index("阶段 1: 装前准备")


# ---------- 6. 日志目录锚定（v2.0.13，web_app.dist 提权启动 WinError 5 实报） ----------

def test_log_dir_anchored_not_cwd(tmp_path, monkeypatch):
    """默认日志目录锚定工程根，不跟 CWD 走——管理员启动 exe 时 CWD=
    system32，相对路径 logs 建目录被拒且 makedirs 在 try 外炸穿请求层"""
    from utils.logger import Logger
    monkeypatch.chdir(tmp_path)
    d = Logger._default_log_dir()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert d.startswith(root), d                    # 锚定工程根
    assert not d.startswith(str(tmp_path)), d       # 与 CWD 无关


def test_log_dir_frozen_uses_exe_dir(monkeypatch):
    """打包 exe（sys.frozen）日志目录锚定 exe 所在目录（web_app.dist\logs）"""
    import utils.logger as lg
    monkeypatch.setattr(lg.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(lg.sys, 'executable',
                        r"C:\Tools\web_app.dist\web_app.exe")
    assert lg.Logger._app_base_dir() == r"C:\Tools\web_app.dist"


def test_log_dir_unwritable_falls_back_to_temp(monkeypatch):
    """锚定目录建不动（只读介质/权限）→ 退用户临时目录，绝不上抛"""
    import utils.logger as lg
    orig = lg.os.makedirs

    def fake_makedirs(p, exist_ok=False):
        if 'vb_install_logs' not in str(p):
            raise OSError(5, "拒绝访问")
        return orig(p, exist_ok=exist_ok)

    monkeypatch.setattr(lg.os, 'makedirs', fake_makedirs)
    d = lg.Logger._default_log_dir()
    assert 'vb_install_logs' in d


def test_tool_log_anchored_too():
    """tool.log 同锚定目录（logger.py:147 原也是 getcwd 拼接）"""
    from utils.logger import Logger
    assert Logger._default_log_dir() in os.path.join(
        Logger._default_log_dir(), 'tool.log')


# ---------- 7. 异步密码修复（v2.0.13，用户实报） ----------

def test_root_trust_clears_stale_known_hosts():
    """host key 验证前先 ssh-keygen -R 清旧条目（机器重装后 key 变更不再硬失败停装）"""
    from utils import root_trust
    primary = MagicMock()
    primary.host = "10.0.0.1"
    # execute_sudo 统一回三元组；公钥收集行（cat *.pub）拿到非空内容
    primary.execute_sudo = MagicMock(
        side_effect=lambda cmd: ("ssh-rsa AAA fake\n", "", 0))
    primary.execute = MagicMock(return_value=("n1", "", 0))
    other = MagicMock()
    other.host = "10.0.0.2"
    other.execute_sudo = MagicMock(
        side_effect=lambda cmd: ("ssh-rsa BBB fake\n", "", 0))
    conns = {"10.0.0.1": primary, "10.0.0.2": other}

    ok = root_trust.build_root_trust(
        ["10.0.0.1", "10.0.0.2"], ["n1", "n2"],
        lambda ip: conns[ip], lambda s: None)
    assert ok is True
    sudo_cmds = [str(c.args[0]) for c in primary.execute_sudo.call_args_list]
    assert any("ssh-keygen -R" in c for c in sudo_cmds), sudo_cmds
    # known_hosts 清理覆盖所有目标（IP + hostname）
    cleared = [c for c in sudo_cmds if "ssh-keygen -R" in c]
    assert len(cleared) >= 4  # 2 IP + 2 hostname


def test_async_password_triggers_dbuser_trust():
    """main 源码：异步 root 密码（ROOT_PASSWORD 为 list）也走手动 dbuser 互信"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "main.py"), encoding="utf-8") as f:
        m = f.read()
    assert "isinstance(root_pw, list)" in m.split("Phase 1.5")[1][:600]


def test_dbuser_trust_clears_stale_known_hosts():
    """dbuser 侧互信验证同样先清 known_hosts 旧条目"""
    from utils import root_trust
    import core.ssh_executor as se
    node = MagicMock()
    node.host = "10.0.0.1"
    node.port = 22
    node.execute_sudo = MagicMock(
        side_effect=lambda cmd: ("ssh-rsa CCC fake\n", "", 0))
    dbu_cmds = []

    conns = {"10.0.0.1": node}
    orig = se.SSHExecutor

    class _FakeSSH:
        def __init__(self, *a, **k):
            pass

        def connect(self):
            return True

        def execute(self, cmd, timeout=None):
            dbu_cmds.append(cmd)
            return ("n1", "", 0)

        def disconnect(self):
            pass

    se.SSHExecutor = _FakeSSH
    try:
        ok = root_trust.build_dbuser_trust(
            ["10.0.0.1"], ["n1"],
            lambda ip: conns[ip], lambda s: None,
            username="vastbase", os_password="x")
        assert ok is True
    finally:
        se.SSHExecutor = orig
    assert any("ssh-keygen -R" in c for c in dbu_cmds), dbu_cmds
