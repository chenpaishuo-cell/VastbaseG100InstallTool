# -*- coding: utf-8 -*-
"""v2.0.12 backlog 修复单元测试（2026-11-24）。

#0 日志收集扩大（main._snapshot_and_pack_script / _collect_node_logs）
#1 postcheck 磁盘水位告警（PostInstall.check_disk_watermark）
#2 core 洪水防护（PostInstall.configure_core_protection / _core_guard_script）
#3 已知雷配对警示（utils.combo_warnings + build_runtime_config 接入）
"""
import sys
import os
import json
import importlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import MagicMock


CONFIG = {
    "USERNAME": "vastbase",
    "DATA_DIR": "/data",
    "SOFT_SITE": "/data/soft",
    "TOOL_SITE": "/home/vastbase/tool",
    "BACKUP_DIR": "/backup",
    "BACKUP": {"instance": "BACKUP"},
}


# ---------- #0 日志收集脚本 ----------

def test_snapshot_script_full():
    import main
    s = main._snapshot_and_pack_script(CONFIG, "/tmp/stage", "/tmp/a.tar.gz", full=True)
    # 配置快照
    assert "/data/vastdata/postgresql.conf" in s
    assert "/data/vastdata/pg_hba.conf" in s
    assert "/home/vastbase/vb_guc_conf.sh" in s
    # 备份现场 + precheck 报告
    assert "/home/vastbase/vbbackup" in s
    assert "/home/vastbase/*.html" in s
    assert "vb_probackup show -B /backup" in s
    assert "vb_probackup show-config -B /backup --instance=BACKUP" in s
    # 集群/进程/系统快照
    assert "cm_ctl query -Cvd" in s
    assert "dmesg" in s and "tail -200" in s
    assert "tail -n 500 /var/log/messages" in s
    assert "df -h" in s and "free -m" in s
    assert "ss -lntp" in s
    assert "crontab -l -u vastbase" in s
    # 失败节点关键日志 + pg_log 体积控制
    assert "/home/vastbase/tool/script/gs_local.log" in s
    assert "head -20 | xargs -r cp" in s
    assert "--exclude='*pg_log/dn*'" in s
    # 原有核心日志保留
    assert "/data/vblogs" in s
    assert "cluster_config.xml" in s


def test_snapshot_script_light():
    """轻量包（非主节点）：保留快照与 gs_local.log，去掉备份现场/precheck"""
    import main
    s = main._snapshot_and_pack_script(CONFIG, "/tmp/stage2", "/tmp/b.tar.gz", full=False)
    assert "/home/vastbase/tool/script/gs_local.log" in s
    assert "cm_ctl query -Cvd" in s
    assert "df -h" in s
    assert "vb_probackup" not in s
    assert "vbbackup" not in s
    assert "*.html" not in s


# ---------- #1 磁盘水位 ----------

def _post_with_df(df_output):
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    inst.config = dict(CONFIG)
    inst.logger = MagicMock()
    inst.data_dir = "/data"
    inst.username = "vastbase"
    inst.groupname = "vastbase"
    inst.ssh = MagicMock()
    inst.ssh.execute_sudo = MagicMock(return_value=(df_output, "", 0))
    return inst


def test_parse_df_use_percent():
    from stages.post_install import PostInstall
    out = ("Filesystem      Size  Used Avail Use% Mounted on\n"
           "/dev/sdb1        27G   25G  499M  99% /data\n")
    assert PostInstall._parse_df_use_percent(out) == 99
    assert PostInstall._parse_df_use_percent("Filesystem Size Use%\n") is None
    assert PostInstall._parse_df_use_percent("") is None


def test_disk_watermark_warns_at_99():
    out = ("Filesystem      Size  Used Avail Use% Mounted on\n"
           "/dev/sdb1        27G   25G  499M  99% /data\n")
    inst = _post_with_df(out)
    assert inst.check_disk_watermark() is True
    warned = [c.args[0] for c in inst.logger.warning.call_args_list]
    assert any("read_only_threshold" in w and "只读" in w for w in warned), warned


def test_disk_watermark_warns_at_95():
    out = ("Filesystem      Size  Used Avail Use% Mounted on\n"
           "/dev/sdb1        27G   25G  1.4G  95% /data\n")
    inst = _post_with_df(out)
    inst.check_disk_watermark()
    warned = [c.args[0] for c in inst.logger.warning.call_args_list]
    assert any("95%" in w for w in warned), warned


def test_disk_watermark_quiet_below_threshold():
    out = ("Filesystem      Size  Used Avail Use% Mounted on\n"
           "/dev/sdb1       100G   40G   60G  40% /data\n")
    inst = _post_with_df(out)
    inst.check_disk_watermark()
    assert not inst.logger.warning.call_args_list


# ---------- #2 core 洪水防护 ----------

def test_core_guard_script_content():
    from stages.post_install import PostInstall
    s = PostInstall._core_guard_script("/data/backup/core_pattern")
    assert "CORE_DIR='/data/backup/core_pattern'" in s
    assert "-mtime +7" in s          # 7 天前旧转储清除
    assert "tail -n +11" in s        # 只保留最新 10 个


def _post_with_core_env(crontab_existing="", core_pattern="/data/backup/core_pattern/core.%e.%p"):
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    inst.config = dict(CONFIG)
    inst.logger = MagicMock()
    inst.data_dir = "/data"
    inst.username = "vastbase"
    inst.groupname = "vastbase"
    inst.ssh = MagicMock()
    inst.ssh.execute = MagicMock(
        side_effect=lambda cmd, timeout=None: ((crontab_existing, "", 0)
                                               if "crontab" in cmd
                                               else (core_pattern, "", 0)))
    inst.ssh.execute_sudo = MagicMock(return_value=("", "", 0))
    return inst


def test_core_protection_deploys_script_and_cron():
    inst = _post_with_core_env()
    assert inst.configure_core_protection() is True
    sudo_cmds = [c.args[0] for c in inst.ssh.execute_sudo.call_args_list]
    deploy = [c for c in sudo_cmds if "vb_core_guard.sh" in c and "cat >" in c]
    assert deploy, sudo_cmds
    cron_cmds = [c.args[0] for c in inst.ssh.execute.call_args_list
                 if "crontab -u vastbase -" in c.args[0]]
    assert any("30 1 * * * bash /home/vastbase/vb_core_guard.sh" in c for c in cron_cmds), \
        cron_cmds


def test_core_protection_idempotent():
    inst = _post_with_core_env(crontab_existing="30 1 * * * bash /home/vastbase/vb_core_guard.sh\n")
    assert inst.configure_core_protection() is True
    cron_installs = [c for c in inst.ssh.execute.call_args_list
                     if "crontab -u vastbase -" in c.args[0] and "CRON_EOF" in c.args[0]]
    assert not cron_installs  # 已存在则不再安装


def test_core_protection_warns_on_pattern_without_path():
    inst = _post_with_core_env(core_pattern="core")
    assert inst.configure_core_protection() is True
    warned = [c.args[0] for c in inst.logger.warning.call_args_list]
    assert any("无绝对路径" in w for w in warned), warned


# ---------- #3 已知雷配对警示 ----------

def test_combo_warnings_known_pair():
    from utils.combo_warnings import combo_warnings
    warns = combo_warnings(
        "Vastbase-G100-3.0_Build9.1_32736-Linux-x86_64.tar.gz",
        "HAS-G100-3.6.1_7182-Linux-x86_64.tar.gz")
    assert len(warns) == 1 and "crash-loop" in warns[0]


def test_combo_warnings_safe_pair():
    from utils.combo_warnings import combo_warnings
    assert combo_warnings("Vastbase-G100-3.0_Build9.1_32738-Linux-x86_64.tar.gz",
                          "HAS-G100-3.6.1_7182-Linux-x86_64.tar.gz") == []
    assert combo_warnings("Vastbase-G100-3.0_Build9.1_32736-Linux-x86_64.tar.gz", "") == []


def test_combo_warnings_31338_6866_pair():
    """2219(31338) × HAS 3.5.2(6866)：老 xml 模板 audit_enabled 不被 2219 支持
    （2026-11-24 真机实测 GAUSS-50007）"""
    from utils.combo_warnings import combo_warnings
    warns = combo_warnings(
        "Vastbase-G100-2.2_Build19_31338-Linux-x86_64-no_mot-202603301932.tar.gz",
        "HAS-G100-3.5.2_6866-Linux-x86_64-202510301856_release.tar.gz")
    assert len(warns) == 1 and "GAUSS-50007" in warns[0]


def _build_config_with_packages(db_name, has_name):
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    form = {
        "mode": "1dn",
        "machines": json.dumps([
            {"ip": "10.0.0.1", "port": "22", "rootPassword": "x", "hostname": "n1",
             "changeHostname": True},
        ]),
        "username": "vastbase",
        "dbPassword": "P",
        "compatibility": "PostgreSQL",
        "dataDir": "/data",
        "packagesOnTarget": "1",
        "remoteDbPackage": f"/tmp/{db_name}",
        "remoteHasPackage": f"/tmp/{has_name}",
    }
    with web_app.app.test_request_context("/api/install", method="POST", data=form):
        return web_app.build_runtime_config(save_uploads=False)


def test_build_config_carries_combo_warning():
    config = _build_config_with_packages(
        "Vastbase-G100-3.0_Build9.1_32736-Linux-x86_64.tar.gz",
        "HAS-G100-3.6.1_7182-Linux-x86_64.tar.gz")
    assert config.get("_KNOWN_COMBO_WARNINGS"), "雷配对应写入配置并在任务日志置顶告警"


def test_build_config_no_warning_for_safe_pair():
    config = _build_config_with_packages(
        "Vastbase-G100-3.0_Build9.1_32738-Linux-x86_64.tar.gz",
        "HAS-G100-3.6.2_7410-Linux-x86_64.tar.gz")
    assert "_KNOWN_COMBO_WARNINGS" not in config
