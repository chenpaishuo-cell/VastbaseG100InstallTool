import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import MagicMock


def _make_installer():
    """构造不连 SSH 的 Installer（仅填 __init__ 需要的属性）"""
    from stages.install import Installer

    inst = Installer.__new__(Installer)
    inst.username = "vastbase"
    inst.groupname = "vastbase"
    inst.data_dir = "/data/vastbase/vastdata"
    inst.logger = MagicMock()
    return inst


def _stat_responses(owner_by_path):
    """返回一个 execute mock：对 stat 命令按路径返回属主"""
    def fake_execute(cmd, timeout=None):
        for path, owner in owner_by_path.items():
            if path in cmd:
                if owner is None:
                    # 目录不存在：stdout 空
                    return ("", "", 0)
                return (owner + "\n", "", 0)
        return ("", "", 0)
    return fake_execute


def test_residual_owner_root_fails():
    """残留 vblogs/vastbase 属主 root → 预检失败并给修复指引"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _stat_responses({
        "/data/vastbase/vastdata/vblogs/vastbase": "root",
    })
    assert inst._check_residual_dirs_owner() is False
    # 错误日志应含 GAUSS-50102 提示与 chown 指引
    msg = inst.logger.error.call_args[0][0]
    assert "GAUSS-50102" in msg
    assert "chown -R vastbase:vastbase" in msg
    assert "/data/vastbase/vastdata/vblogs/vastbase" in msg


def test_residual_owner_vastbase_passes():
    """属主正确 → 通过"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _stat_responses({
        "/data/vastbase/vastdata/vblogs": "vastbase",
        "/data/vastbase/vastdata/vastdata": "vastbase",
    })
    assert inst._check_residual_dirs_owner() is True


def test_residual_absent_passes():
    """目录不存在（干净环境）→ 通过"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = _stat_responses({
        "/data/vastbase/vastdata/vblogs": None,
        "/data/vastbase/vastdata/tmp": None,
    })
    assert inst._check_residual_dirs_owner() is True


def test_mkdir_chown_failure_aborts():
    """mkdir/chown 返回非 0 → create_user_and_directories 返回 False（不再静默）"""
    from stages.install import Installer

    inst = Installer.__new__(Installer)
    inst.username = "vastbase"
    inst.groupname = "vastbase"
    inst.data_dir = "/data"
    inst.backup_dir = "/backup"
    inst.soft_site = "/soft"
    inst.tool_site = "/tool"
    inst.has_site = "/has"
    inst.home_site = "/home/vastbase/vasthome"
    inst.pgport = "5432"
    inst.db_password = "pw12345678"
    inst.config = {"SUDOERS_FULL_RANGE": True}
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    # getent group / id 都成功（用户组已存在）
    inst.ssh.execute.return_value = ("", "", 0)
    inst.ssh.execute_sudo.return_value = ("", "", 0)
    inst.cmd = MagicMock()
    # mkdir 第一项失败
    inst.cmd.mkdir.return_value = ("", "Read-only file system", 1)
    assert inst.create_user_and_directories() is False
    inst.logger.error.assert_called()


def test_traversal_check_detects_blocked_parent():
    """dbuser touch 失败（父目录 700 无 x）→ 预检报错并给 chmod 711 指引"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    # touch 失败；祖先定位返回 /data（v2.0.11 起 runuser 走 execute_sudo 提权）
    inst.ssh.execute_sudo.side_effect = [
        ("sh: /data/vb_g100/.vb_install_probe: Permission denied", "", 1),
        ("/data\n", "", 0),
    ]
    assert inst._check_dbuser_path_traversal() is False
    msg = inst.logger.error.call_args[0][0]
    assert "GAUSS-50102" in msg
    assert "chmod 711 /data" in msg, "应给出精确的 chmod 711 修复命令"


def test_traversal_check_passes_when_writable():
    """dbuser touch 成功 → 放行"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute_sudo.return_value = ("", "", 0)
    assert inst._check_dbuser_path_traversal() is True


def test_traversal_integrated_in_create_user():
    """集成：touch 失败时 create_user_and_directories 整体失败"""
    from stages.install import Installer

    inst = Installer.__new__(Installer)
    inst.username = "vastbase3"
    inst.groupname = "vastbase3"
    inst.data_dir = "/data/vb_g100"
    inst.backup_dir = "/backup"
    inst.soft_site = "/soft"
    inst.tool_site = "/tool"
    inst.has_site = "/has"
    inst.home_site = "/home/vastbase3/vasthome"
    inst.pgport = "5432"
    inst.db_password = "pw12345678"
    inst.config = {"SUDOERS_FULL_RANGE": True}
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    inst.ssh.execute.return_value = ("", "", 0)
    inst.ssh.execute_sudo.return_value = ("", "", 0)
    inst.cmd = MagicMock()
    inst.cmd.mkdir.return_value = ("", "", 0)
    inst.cmd.chown.return_value = ("", "", 0)
    # touch 命令失败；home 健康检查/复核返回正确状态
    def execute_side_effect(cmd, timeout=None):
        if ".vb_install_probe" in cmd:
            return ("Permission denied", "", 1)
        if "echo OK" in cmd:
            return ("OK\n", "", 0)
        if "stat -c '%U' /home/" in cmd:
            return ("vastbase3\n", "", 0)
        return ("", "", 0)
    inst.ssh.execute.side_effect = execute_side_effect
    # v2.0.11 起 runuser/traversal 走 execute_sudo（su/runuser 需根权限），
    # 两个通道配同一 side_effect 保持语义
    inst.ssh.execute_sudo.side_effect = execute_side_effect
    assert inst.create_user_and_directories() is False
    args = inst.logger.error.call_args[0][0]
    assert "无法写入" in args


def test_ensure_user_home_healthy_passes():
    """home 存在且属主正确 → 通过；bashrc 兜底仍执行（cleanup 可能删过内容）"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    # test -d && stat 返回正确属主（execute）；复核返回 OK（v2.0.11 起复核走提权）
    inst.ssh.execute.side_effect = [("vastbase\n", "", 0)]
    inst.ssh.execute_sudo.side_effect = [
        ("", "", 0), ("", "", 0), ("", "", 0), ("OK\n", "", 0)
    ]
    assert inst._ensure_user_home() is True
    # 不应有 mkdir 重建 / chown -R（home 健康，仅 bashrc 兜底）
    sudo_cmds = [c[0][0] for c in inst.ssh.execute_sudo.call_args_list]
    assert not any("mkdir" in c or "chown -R" in c for c in sudo_cmds), sudo_cmds


def test_ensure_user_home_missing_recreates():
    """home 不存在 → 重建（mkdir+skel+chown）并复核通过"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    # 第一次检查：不存在（rc=1，execute）；后续 sudo 操作全成功、复核返回 OK
    inst.ssh.execute.side_effect = [("", "", 1)]

    def sudo_side(cmd, timeout=None):
        if "echo OK" in cmd:
            return ("OK\n", "", 0)
        return ("", "", 0)
    inst.ssh.execute_sudo.side_effect = sudo_side
    assert inst._ensure_user_home() is True
    sudo_cmds = [c[0][0] for c in inst.ssh.execute_sudo.call_args_list]
    assert any("mkdir -p /home/vastbase" in c and "skel" in c for c in sudo_cmds), \
        f"应重建 home 含 skel 模板: {sudo_cmds}"


def test_ensure_user_home_wrong_owner_fixed():
    """home 属主 root → chown 修正（不清内容）"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute.side_effect = [("root\n", "", 0)]

    def sudo_side(cmd, timeout=None):
        if "echo OK" in cmd:
            return ("OK\n", "", 0)
        return ("", "", 0)
    inst.ssh.execute_sudo.side_effect = sudo_side
    assert inst._ensure_user_home() is True
    sudo_cmds = [c[0][0] for c in inst.ssh.execute_sudo.call_args_list]
    assert any("chown -R vastbase:vastbase /home/vastbase" in c for c in sudo_cmds)
    # 不应执行 mkdir 重建（home 有内容不能动）
    assert not any("mkdir" in c for c in sudo_cmds)


def test_ensure_user_home_repair_fails_aborts():
    """修复后复核仍失败 → 返回 False"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    # 第一次检查不存在（execute）；修复走 sudo；复核仍失败（echo OK 判定失败）
    inst.ssh.execute.side_effect = [("", "", 1)]

    def sudo_side(cmd, timeout=None):
        if "echo OK" in cmd:
            return ("", "", 1)
        return ("", "", 0)
    inst.ssh.execute_sudo.side_effect = sudo_side
    assert inst._ensure_user_home() is False
    assert inst.logger.error.called
