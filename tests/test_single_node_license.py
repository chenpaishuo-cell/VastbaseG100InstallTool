import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import MagicMock


def _make_installer():
    from stages.install import Installer
    inst = Installer.__new__(Installer)
    inst.username = "vastbase1"
    inst.groupname = "vastbase1"
    inst.home_site = "/home/vastbase1/vasthome"
    inst.soft_site = "/data/soft"
    inst.license_file = "packages/vb_license.lic"
    inst.logger = MagicMock()
    return inst


def _capture(inst):
    """返回 execute_sudo 收到的所有命令文本列表"""
    return [c[0][0] for c in inst.ssh.execute_sudo.call_args_list]


def test_single_license_installs_to_gausshome_etc_lic():
    """单机 license 落到 $GAUSSHOME/etc/.lic（600 dbuser），不写 license_path GUC。

    回归 2026-12-02：旧逻辑装 $HOME/.license + 写 license_path GUC（真实 GUC 名
    vb_license_path），干净单机启动报 RSA_public_encrypt fopen Permission denied。
    """
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute_sudo.return_value = ("", "", 0)
    inst.ssh.execute.return_value = ("", "", 0)  # test -f soft_license
    # 上传成功
    ft = MagicMock()
    ft.check_local_file.return_value = True
    ft.upload.return_value = (True, "")
    inst.file_transfer = ft
    inst.cmd = MagicMock()

    assert inst._install_single_license("/data1/vastdata") is True

    cmds = _capture(inst)
    joined = "\n".join(cmds)
    # license 落到 GAUSSHOME/etc/.lic，chmod 600
    assert "/home/vastbase1/vasthome/etc/.lic" in joined
    assert any("chmod 600" in c for c in cmds)
    # 不再写 license_path GUC
    assert not any("license_path" in c for c in cmds)


def test_single_license_no_soft_license_fails():
    """soft 下无 license 文件 → 返回 False 并告警"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    # 第 2 步 test -f soft_license 走 execute_sudo（返回非 0 = 文件不存在）
    inst.ssh.execute_sudo.return_value = ("", "", 1)
    ft = MagicMock()
    ft.check_local_file.return_value = False
    inst.file_transfer = ft
    inst.cmd = MagicMock()

    assert inst._install_single_license("/data1/vastdata") is False
    inst.logger.warning.assert_called()


def test_allow_user_crontab_appends_idempotently():
    """_allow_user_crontab 把 dbuser 幂等追加进 /etc/cron.allow。

    回归 2026-12-02：vastbase1 不在 cron.allow → vb_tool awr enable 报
    not allowed to use this program (crontab)。
    """
    inst = _make_installer()
    inst.ssh = MagicMock()
    # grep -qxF 复核：第一次(加入后)返回 0 = 已存在
    inst.ssh.execute_sudo.side_effect = [
        ("", "", 0),   # touch + grep||echo（首次加入）
        ("", "", 0),   # grep -qxF 复核 = 存在
    ]
    assert inst._allow_user_crontab() is True
    # 首次命令含 touch + grep -qxF + echo >> 幂等追加
    first = inst.ssh.execute_sudo.call_args_list[0][0][0]
    assert "touch /etc/cron.allow" in first
    assert "grep -qxF vastbase1" in first
    assert ">> /etc/cron.allow" in first


def test_allow_user_crontab_verify_fails_warns():
    """追加后复核仍失败 → 返回 False + warning"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute_sudo.side_effect = [
        ("", "", 0),   # touch + 追加
        ("", "", 1),   # grep 复核失败
    ]
    assert inst._allow_user_crontab() is False
    inst.logger.warning.assert_called()
