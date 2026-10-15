# -*- coding: utf-8 -*-
"""v2.0.11 #2：cleanup 范围收窄单元测试。

原实现 rm -rf {DATA_DIR}/* 与 rm -rf /home/<u>/* 在共享目录/多实例场景
是灾难（删其它实例数据、删客户文件、删 vbbackup 备份）。收窄后只准删
本实例拥有的精准路径。
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import MagicMock


def _make_installer(username="vastbase", data_dir="/data"):
    from stages.install import Installer

    inst = Installer.__new__(Installer)
    inst.username = username
    inst.groupname = username
    inst.home_site = f"/home/{username}/vasthome"
    inst.tool_site = f"/home/{username}/tool"
    inst.soft_site = f"{data_dir}/soft"
    inst.has_site = f"/home/{username}/has"
    inst.data_dir = data_dir
    inst.pgport = "5432"
    inst.config = {}
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    inst.ssh.execute.return_value = ("", "", 1)   # systemctl/test 全不存在
    inst.ssh.execute_sudo.return_value = ("", "", 0)
    inst._cleanup_scope = "full"
    return inst


def _sudo_cmds(inst):
    return [c[0][0] for c in inst.ssh.execute_sudo.call_args_list]


def test_cleanup_targets_precise_paths():
    """收窄：只删本实例精准路径，不得出现 rm -rf DATA_DIR/* 或 /home/<u>/* """
    inst = _make_installer(username="vastbase9", data_dir="/data9")
    assert inst.cleanup_old_installation() is True
    cmds = _sudo_cmds(inst)
    rm_cmds = " ; ".join(cmds)
    # 精准目标必须清
    for expected in [
        "rm -rf /data9/vastdata",
        "rm -rf /data9/vblogs",
        "rm -rf /data9/tmp",
        "rm -rf /data9/soft/vastbase-installer",
        "rm -rf /home/vastbase9/vasthome",
        "rm -rf /home/vastbase9/tool",
        "rm -rf /home/vastbase9/has",
        "rm -rf /home/vastbase9/vasthome_*",   # gs_preinstall 版本后缀目录（GAUSS-50202）
    ]:
        assert expected in rm_cmds, f"缺少精准清理: {expected}"
    # 危险的宽域删除必须绝迹
    assert "rm -rf /data9/*" not in rm_cmds, "不得再删 DATA_DIR/*"
    assert "rm -rf /home/vastbase9/*" not in rm_cmds, "不得再删 /home/<u>/*"


def test_cleanup_keeps_soft_packages_and_vbbackup():
    """客户资产保留：soft 下的安装包、home 下的 vbbackup 不在删除命令中"""
    inst = _make_installer()
    assert inst.cleanup_old_installation() is True
    rm_cmds = _sudo_cmds(inst)
    joined = " ; ".join(rm_cmds)
    assert "/soft/*" not in joined.replace("/soft/vastbase-installer", ""), \
        "不得清 soft 全目录（客户安装包源）"
    assert "vbbackup" not in joined, "不得动备份目录 vbbackup"


def test_cleanup_still_removes_vastbase_rc_and_service():
    """.Vastbase（GAUSS-50219）与 set_tmpfs_owner_<u>.service 仍清理"""
    inst = _make_installer(username="vastbase8", data_dir="/data8")
    assert inst.cleanup_old_installation() is True
    joined = " ; ".join(_sudo_cmds(inst))
    assert "/home/vastbase8/.Vastbase" in joined
    assert "set_tmpfs_owner_vastbase8" in joined
    # .bashrc 用 sed 精准删块（非整文件删除）
    assert any("sed -i" in c and ".bashrc" in c for c in _sudo_cmds(inst))
    assert not any("rm -rf /home/vastbase8/.bashrc" in c for c in _sudo_cmds(inst))


def test_cleanup_default_data_dir_not_wiped():
    """默认 DATA_DIR=/data：绝不能出现 rm -rf /data/*（复用仲裁场景灾难）"""
    inst = _make_installer(username="vastbase3", data_dir="/data")
    assert inst.cleanup_old_installation() is True
    joined = " ; ".join(_sudo_cmds(inst))
    assert "rm -rf /data/*" not in joined
    assert "rm -rf /data/vastdata" in joined   # 本实例子目录仍清
