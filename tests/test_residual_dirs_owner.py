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
    # touch 失败；祖先定位返回 /data
    inst.ssh.execute.side_effect = [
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
    inst.ssh.execute.return_value = ("", "", 0)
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
    inst.db_password = "pw12345678"
    inst.config = {"SUDOERS_FULL_RANGE": True}
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    inst.ssh.execute.return_value = ("", "", 0)
    inst.ssh.execute_sudo.return_value = ("", "", 0)
    inst.cmd = MagicMock()
    inst.cmd.mkdir.return_value = ("", "", 0)
    inst.cmd.chown.return_value = ("", "", 0)
    # touch 命令失败（第 4 次 execute 调用是 traversal probe）
    def execute_side_effect(cmd, timeout=None):
        if ".vb_install_probe" in cmd:
            return ("Permission denied", "", 1)
        return ("", "", 0)
    inst.ssh.execute.side_effect = execute_side_effect
    assert inst.create_user_and_directories() is False
    args = inst.logger.error.call_args[0][0]
    assert "无法写入" in args
