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


def test_single_license_installs_to_home_license_with_guc():
    """单机正式 license 落 $HOME/.license（600 dbuser）+ 幂等写 license_path GUC。

    2026-12-03 .23 真机六段实验定案（勿凭推测改）：
      - 正式 license 装到 $HOME/.license（对齐 gs_install 集群形态，.24/.25 现场
        实例实测 /home/vastbase/.license 与 etc/.lic 并存）
      - 必须配 license_path GUC 才是权威读取路径：无 GUC 时正式 license 放
        $HOME/.license / $GAUSSHOME/.license / etc/.license 三个落点实测全部
        "license reload failed → shutdown database"（gaussdb boot_val 默认
        /etc/vastbase/.license，该路径不存在）
      - GUC 名就是 license_path（pg_settings 实测存在且被识别，
        vb_license_path 是同源别名，两者 setting 相同）
    """
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute_sudo.return_value = ("", "", 0)
    inst.ssh.execute.return_value = ("", "", 0)  # test -f soft_license
    ft = MagicMock()
    ft.check_local_file.return_value = True
    ft.upload.return_value = (True, "")
    inst.file_transfer = ft
    inst.cmd = MagicMock()

    assert inst._install_single_license("/data1/vastdata") is True

    cmds = _capture(inst)
    joined = "\n".join(cmds)
    # 正式 license 落到 $HOME/.license，chmod 600
    assert "/home/vastbase1/.license" in joined
    assert any("chmod 600" in c for c in cmds)
    # 幂等写 license_path GUC 指向该文件
    assert "license_path" in joined
    assert any("grep -qE" in c and "license_path" in c for c in cmds)
    assert any("postgresql.conf" in c for c in cmds)


def test_single_license_never_overwrites_etc_lic():
    """绝不覆盖 $GAUSSHOME/etc/.lic——那是临时许可位，覆盖会炸库。

    2026-12-03 .23 实测：正式 license cp 覆盖 etc/.lic 后启动报
    "license reload failed: ERROR fopen error No such file or directory,
    , shutdown database."（临时许可被顶掉 → gaussdb 解析 etc/.lic 失败直接
    shutdown）。
    """
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute_sudo.return_value = ("", "", 0)
    inst.ssh.execute.return_value = ("", "", 0)
    ft = MagicMock()
    ft.check_local_file.return_value = True
    ft.upload.return_value = (True, "")
    inst.file_transfer = ft
    inst.cmd = MagicMock()

    assert inst._install_single_license("/data1/vastdata") is True

    joined = "\n".join(_capture(inst))
    assert "etc/.lic" not in joined


def test_single_license_missing_does_not_block_install():
    """soft 下无正式 license → 不阻断安装（返回 True），仅告警。

    2026-12-03 现场故障根因：旧实现此处直接 return False，导致客户用
    v2.0.13 r7 装 1dn 时因「未找到 license」整个安装失败——但实测
    vb_initdb 会自动生成临时许可（etc/.lic，3 个月有效），数据库完全能起来
    （.23 实测 server started + 端口监听 + status running）。
    """
    inst = _make_installer()
    inst.ssh = MagicMock()
    # test -f soft_license 走 execute_sudo（返回非 0 = 文件不存在）
    inst.ssh.execute_sudo.return_value = ("", "", 1)
    ft = MagicMock()
    ft.check_local_file.return_value = False
    inst.file_transfer = ft
    inst.cmd = MagicMock()

    assert inst._install_single_license("/data1/vastdata") is True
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


def test_upload_license_backs_up_home_license_instead_of_deleting():
    """集群路径 upload_license 不再 rm 正式 license，改为备份式改名。

    回归 2026-12-03：旧实现 `rm -rf /home/<u>/.license` 会把 gs_install
    已装好的正式 license 删掉（幂等重跑时正式授权不可逆丢失）。
    """
    from stages.install import Installer
    inst = Installer.__new__(Installer)
    inst.username = "vastbase"
    inst.groupname = "vastbase"
    inst.soft_site = "/data/soft"
    inst.license_file = "packages/license"
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    inst.ssh.execute_sudo.return_value = ("", "", 0)
    ft = MagicMock()
    ft.check_local_file.return_value = True
    ft.upload.return_value = (True, "")
    inst.file_transfer = ft
    inst.cmd = MagicMock()

    assert inst.upload_license() is True

    joined = "\n".join(_capture(inst))
    assert "rm -rf /home/vastbase/.license" not in joined
    assert "mv -f /home/vastbase/.license" in joined
    assert ".bak." in joined
