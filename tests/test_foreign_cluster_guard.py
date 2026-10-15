# -*- coding: utf-8 -*-
"""v2.0.11 #3/#4：cleanup 跨集群保护 + 复用仲裁端口前置校验 单元测试。"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import MagicMock


def _make_installer(username="vastbase", home_site=None, data_dir="/data"):
    from stages.install import Installer

    inst = Installer.__new__(Installer)
    inst.username = username
    inst.groupname = username
    inst.home_site = home_site or f"/home/{username}/vasthome"
    inst.data_dir = data_dir
    inst.config = {}
    inst.logger = MagicMock()
    return inst


def _ps_response(lines):
    def fake_execute(cmd, timeout=None):
        if "ps -eo user:32" in cmd:
            return ("\n".join(lines), "", 0)
        return ("", "", 0)
    return fake_execute


# ---------- _check_foreign_cluster_processes ----------

def test_foreign_other_user_degrades_to_user_only():
    """异集群进程全在其它用户下 → 降级 user-only 清理（放行，全局 pkill 跳过）"""
    inst = _make_installer(username="vastbase2", home_site="/home/vastbase2/vasthome", data_dir="/data/vb2")
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _ps_response([
        "vastbase /home/vastbase/vasthome/bin/vastbase -D /data/vastdata -M primary",
    ])
    assert inst._check_foreign_cluster_processes() is True
    assert inst._cleanup_scope == "user-only"
    assert inst.logger.warning.called


def test_foreign_same_user_blocks_cleanup():
    """异集群进程与本实例同用户（同用户多实例，无法区分）→ 中止"""
    inst = _make_installer(username="vastbase2", home_site="/home/vastbase2/vasthome", data_dir="/data/vb2")
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _ps_response([
        "vastbase2 /home/vastbase2_old/vasthome/bin/vastbase -D /data/old/vastdata -M primary",
    ])
    assert inst._check_foreign_cluster_processes() is False
    all_msgs = "\n".join(str(c.args[0]) for c in inst.logger.error.call_args_list)
    assert "跨集群保护" in all_msgs


def test_own_instance_processes_pass():
    """进程均属于本实例（HOME_SITE/DATA_DIR 匹配）→ 放行"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _ps_response([
        "vastbase /home/vastbase/vasthome/bin/vastbase -D /data/vastdata -M primary",
        "vastbase /home/vastbase/vasthome/bin/om_monitor -L /data/vblogs",
        "vastbase /home/vastbase/vasthome/bin/has_agent",
    ])
    assert inst._check_foreign_cluster_processes() is True


def test_username_prefix_boundary():
    """本实例 vastbase，共存实例 vastbase1 的进程须判为异集群（子串陷阱：
    /home/vastbase 不得因前缀匹配 /home/vastbase1）；异用户 → 降级 user-only"""
    inst = _make_installer(username="vastbase")
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _ps_response([
        "vastbas+ /home/vastbase1/vasthome/bin/vastbase -D /data1/vastdata",
    ])
    assert inst._check_foreign_cluster_processes() is True
    # 未因子串误判为自己：触发了降级（若误判为同用户会中止、误判为本实例则 full）
    assert inst._cleanup_scope == "user-only"


def test_force_cleanup_overrides_guard():
    """_FORCE_CLEANUP=True → 同用户异实例也豁免（强警告并继续）"""
    inst = _make_installer(username="vastbase2", home_site="/home/vastbase2/vasthome", data_dir="/data/vb2")
    inst.config = {"_FORCE_CLEANUP": True}
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _ps_response([
        "vastbase2 /home/vastbase2_old/vasthome/bin/vastbase -D /data/old/vastdata",
    ])
    assert inst._check_foreign_cluster_processes() is True
    assert inst.logger.warning.called


def test_no_processes_pass():
    """无相关进程 → 放行"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _ps_response([])
    assert inst._check_foreign_cluster_processes() is True


# ---------- _check_port_conflicts ----------

def _port_response(ss_line, args_by_pid):
    def fake_execute(cmd, timeout=None):
        if "ss -lntp" in cmd:
            return ((ss_line + "\n") if ss_line else "", "", 0 if ss_line else 1)
        if "ps -p" in cmd:
            for pid, args in args_by_pid.items():
                if f"ps -p {pid} " in cmd:
                    return (args + "\n", "", 0)
            return ("", "", 1)
        return ("", "", 0)
    return fake_execute


def test_port_owned_by_foreign_process_fails():
    """PGPORT 被异实例进程占用 → 前置校验失败"""
    inst = _make_installer()
    inst.pgport = "5432"
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _port_response(
        "LISTEN 0 128 0.0.0.0:5432 users:((\"vastbase\",pid=1234,fd=3))",
        {1234: "/home/vastbase1/vasthome/bin/vastbase -D /data1/vastdata"},
    )
    assert inst._check_port_conflicts() is False
    all_msgs = "\n".join(str(c.args[0]) for c in inst.logger.error.call_args_list)
    assert "5432" in all_msgs


def test_port_owned_by_own_residual_passes():
    """PGPORT 被本实例残留进程占用 → 放行（重装场景）"""
    inst = _make_installer()
    inst.pgport = "5432"
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _port_response(
        "LISTEN 0 128 0.0.0.0:5432 users:((\"vastbase\",pid=1234,fd=3))",
        {1234: "/home/vastbase/vasthome/bin/vastbase -D /data/vastdata -M primary"},
    )
    assert inst._check_port_conflicts() is True


def test_port_free_passes():
    """端口空闲 → 放行"""
    inst = _make_installer()
    inst.pgport = "5432"
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _port_response(None, {})
    assert inst._check_port_conflicts() is True
