"""R9 两问题回归（2026-12-08 用户 .23 实测 R8 报障）：

问题1：覆盖安装后 crontab 被清空（om_monitor/OSWatch 自愈行全丢，只剩备份行）。
  根因：configure_backup._cleanup_crontab 把过滤后的 crontab 内容拼进
  `echo '{filtered}'`。vb_tool awr 的采样行自带单引号
  （/bin/bash -lc '...' >/dev/null 2>&1），提前闭合外层引号后，
  行内的 >/dev/null 变成 echo 自身的输出重定向 → 管道送出【空输入】→
  `crontab -` 把整个 crontab 清空（12-08 日志 20371~20376 行实锤，rc=0）。

问题2：DATA_DIR/BACKUP_DIR 顶目录（/data、/backup）被 chmod 700——
  顶目录常被多应用共享，整目录 700 把其它应用挡在门外。
  修正为用户装机标准：顶目录 755 + chown（非递归），仅专用子目录 700。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import MagicMock


# 12-08 .23 清空事故现场同款 crontab（含单引号的 awr 采样行是关键触发器）
CRON_WITH_AWR = "\n".join([
    "*/1 * * * * source /etc/profile;nohup /home/vastbase/vasthome/bin/om_monitor "
    "-L /data/vblogs/vastbase/cm/om_monitor >>/dev/null 2>&1 &",
    "*/5 * * * * sh /backup/oswbb/scripts/checkOSWatch.sh "
    "1> /backup/oswbb/scripts/checkOSWatch.sh.out 2>&1",
    "* * * * * /bin/bash -lc 'PGPORT=5432 /home/vastbase/vb_tool awr "
    "_gated-create >/dev/null 2>&1'  # vb_tool_awr_p5432",
    "30 1 * * * bash /home/vastbase/vb_core_guard.sh >> /home/vastbase/vbbackup/crontab.log 2>&1",
    "0 1 * * * sh /home/vastbase/vbbackup/vb_backup.sh >> /home/vastbase/vbbackup/crontab.log 2>&1",
])


def _make_backup():
    from stages.configure_backup import ConfigureBackup
    inst = ConfigureBackup.__new__(ConfigureBackup)
    inst.username = "vastbase"
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    return inst


def test_cleanup_crontab_uses_pipeline_not_echo_interpolation():
    """清理备份行必须走管道内 grep -v：内容零拼接，含单引号的行也安全。

    旧形态 `echo '{filtered}' | crontab -` 在 crontab 含 awr 单引号行时
    把整个 crontab 清空——这是 12-08 清空事故的直接根因。
    """
    inst = _make_backup()
    inst.ssh.execute.side_effect = [
        (CRON_WITH_AWR, "", 0),  # crontab -l（含 vb_backup.sh → 触发清理）
        ("", "", 0),             # 管道重写
    ]

    inst._cleanup_crontab()

    cmds = [c[0][0] for c in inst.ssh.execute.call_args_list]
    assert len(cmds) == 2, cmds
    rewrite = cmds[1]
    # 新形态：管道内过滤，crontab 内容不经过本地字符串拼接
    assert "grep -v -F 'vb_backup.sh'" in rewrite
    assert rewrite.endswith("| crontab -u vastbase -")
    # 禁止 echo 引号拼接回归（单引号内容注入 = 清空事故根因）
    assert "echo '" not in rewrite
    # awr 行内容绝不能被拼进命令（无论它含不含单引号）
    assert "vb_tool_awr_p5432" not in rewrite
    assert "om_monitor" not in rewrite


def test_cleanup_crontab_noop_without_backup_line():
    """crontab 无 vb_backup.sh 行 → 只读不写（幂等安全）"""
    inst = _make_backup()
    cron_no_backup = "\n".join([
        "*/1 * * * * nohup /home/vastbase/vasthome/bin/om_monitor ...",
        "30 1 * * * bash /home/vastbase/vb_core_guard.sh ...",
    ])
    inst.ssh.execute.return_value = (cron_no_backup, "", 0)

    inst._cleanup_crontab()

    assert inst.ssh.execute.call_count == 1
    assert "crontab -u vastbase -l" in inst.ssh.execute.call_args_list[0][0][0]


def _make_installer():
    from stages.install import Installer
    inst = Installer.__new__(Installer)
    inst.username = "vastbase"
    inst.groupname = "vastbase"
    inst.data_dir = "/data"
    inst.backup_dir = "/backup"
    inst.soft_site = "/data/soft"
    inst.tool_site = "/home/vastbase/tool"
    inst.has_site = "/home/vastbase/has"
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    inst.cmd = MagicMock()
    inst.cmd.mkdir.return_value = ("", "", 0)
    inst.cmd.chown.return_value = ("", "", 0)
    return inst


def test_instance_dirs_top_755_subdirs_700():
    """顶目录（/data、/backup）755 + chown 非递归；专用子目录 700。

    用户装机标准：chmod 700 只给 /data/{soft,vastdata,vblogs} 与
    /backup/{archive_wals,core_pattern}，顶目录保持 755 可遍历。
    """
    inst = _make_installer()

    assert inst._create_instance_dirs() is True

    mkdir_calls = {c[0][0]: c[1].get("mode") for c in inst.cmd.mkdir.call_args_list}
    # 顶目录 755（含修复旧版 700 的显式 chmod）
    assert mkdir_calls["/data"] == "755"
    assert mkdir_calls["/backup"] == "755"
    sudo_cmds = "\n".join(c[0][0] for c in inst.ssh.execute_sudo.call_args_list)
    assert "chmod 755 /data" in sudo_cmds
    assert "chmod 755 /backup" in sudo_cmds
    # 专用子目录 700
    for d in ["/data/soft", "/data/vastdata", "/data/vblogs", "/data/tmp",
              "/backup/core_pattern", "/backup/archive_wals",
              "/home/vastbase/tool", "/home/vastbase/has"]:
        assert mkdir_calls[d] == "700", d
    # 全部目录 chown 到 dbuser（非递归：不抢同机其它应用目录）
    chown_paths = [c[0][0] for c in inst.cmd.chown.call_args_list]
    for d in ["/data", "/backup", "/data/soft", "/data/vastdata", "/data/vblogs",
              "/data/tmp", "/backup/core_pattern", "/backup/archive_wals",
              "/home/vastbase/tool", "/home/vastbase/has"]:
        assert d in chown_paths, d
    for c in inst.cmd.chown.call_args_list:
        assert c[1].get("recursive") is not True  # 默认非递归


def test_instance_dirs_no_700_on_tops():
    """/data、/backup 顶目录绝不能 chmod 700（多应用共享禁区）"""
    inst = _make_installer()

    assert inst._create_instance_dirs() is True

    for c in inst.cmd.mkdir.call_args_list:
        path, mode = c[0][0], c[1].get("mode")
        if path in ("/data", "/backup"):
            assert mode == "755", f"顶目录 {path} 权限必须是 755，实际 {mode}"
    sudo_cmds = "\n".join(c[0][0] for c in inst.ssh.execute_sudo.call_args_list)
    assert "chmod 700 /data" not in sudo_cmds
    assert "chmod 700 /backup" not in sudo_cmds


# ============================================================================
# 问题3：集群路径 license GUC 缺口（12-08 .23 深挖实锤）
#   show license_path = /etc/vastbase/.license（boot_val），licensetool --dump
#   报 No such file——集群路径无任何代码写 GUC，正式授权不生效。
# ============================================================================


def _make_post(dn_count=1):
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    inst.username = "vastbase"
    inst.pgdata = "/data/vastdata"
    inst.dn_count = dn_count
    inst.logger = MagicMock()
    inst.ssh = MagicMock()          # root 通道（execute_sudo）
    inst.dbuser_ssh = MagicMock()    # dbuser 通道（vb_guc）
    inst.dbuser_ssh.execute.return_value = ("", "", 0)
    return inst


def test_license_guc_written_when_license_present():
    """$HOME/.license 在场且 conf 无 GUC → vb_guc 写入 + 复核（单机 -D / 集群 -N all）"""
    inst = _make_post(dn_count=1)
    inst.ssh.execute_sudo.side_effect = [
        ("", "", 0),   # test -f /home/vastbase/.license → 存在
        ("0", "", 0),  # grep -c license_path → 无
        ("1", "", 0),  # 写后复核 → 有
    ]
    assert inst._ensure_license_guc() is True
    cmd = inst.dbuser_ssh.execute.call_args_list[0][0][0]
    assert "vb_guc set -D /data/vastdata" in cmd
    assert "license_path='/home/vastbase/.license'" in cmd
    # 单机路径不得带 -N all -I all（vb_guc 会去寻 cluster_static_config 炸 malloc）
    assert "-N all" not in cmd

    # 集群形态（dn_count>1）：-N all -I all 全节点分发
    inst2 = _make_post(dn_count=3)
    inst2.ssh.execute_sudo.side_effect = [
        ("", "", 0), ("0", "", 0), ("1", "", 0),
    ]
    assert inst2._ensure_license_guc() is True
    cmd2 = inst2.dbuser_ssh.execute.call_args_list[0][0][0]
    assert "vb_guc set -N all -I all" in cmd2
    assert "-D /data" not in cmd2


def test_license_guc_idempotent_when_already_set():
    """conf 已有 license_path → 跳过（不重复写）"""
    inst = _make_post()
    inst.ssh.execute_sudo.side_effect = [
        ("", "", 0),   # test -f → 存在
        ("1", "", 0),  # grep -c → 已有
    ]
    assert inst._ensure_license_guc() is True
    inst.dbuser_ssh.execute.assert_not_called()


def test_license_guc_not_written_when_license_missing():
    """license 缺失 → 绝不写 GUC（指向缺失文件会在下次重启时 shutdown 炸库）"""
    inst = _make_post()
    inst.ssh.execute_sudo.side_effect = [
        ("", "", 1),   # test -f → 不存在
        ("", "", 1),   # grep 残留 GUC → 无
    ]
    assert inst._ensure_license_guc() is True
    inst.dbuser_ssh.execute.assert_not_called()
    infos = [c.args[0] for c in inst.logger.info.call_args_list]
    assert any("临时许可" in m for m in infos), infos


def test_license_guc_warns_on_dangling_guc():
    """license 缺失但 conf 残留 license_path → 醒目警告（下次重启会炸）"""
    inst = _make_post()
    inst.ssh.execute_sudo.side_effect = [
        ("", "", 1),                                   # test -f → 不存在
        ("license_path = '/x/.license", "", 0),         # grep → 残留
    ]
    assert inst._ensure_license_guc() is True
    inst.dbuser_ssh.execute.assert_not_called()
    warns = [c.args[0] for c in inst.logger.warning.call_args_list]
    assert any("shutdown" in w for w in warns), warns


def test_license_guc_fallback_append_when_vbguc_silent():
    """vb_guc rc=0 但 conf 仍无 GUC（写进了 .auto 等兼容差异）→ 直接追加兜底 + 复验"""
    inst = _make_post()
    inst.ssh.execute_sudo.side_effect = [
        ("", "", 0),   # test -f → 存在
        ("0", "", 0),  # grep → 无
        ("0", "", 0),  # vb_guc 后复核 → 仍无（触发兜底）
        ("", "", 0),   # printf 直接追加
        ("1", "", 0),  # 兜底追加后复核 → 有
    ]
    assert inst._ensure_license_guc() is True
    sudo_cmds = [c[0][0] for c in inst.ssh.execute_sudo.call_args_list]
    # 兜底追加 = 单机路径 _install_single_license 同款写法
    assert any("printf" in c and "license_path" in c for c in sudo_cmds), sudo_cmds


def test_upload_license_no_license_still_backs_up_stale():
    """无 license 分支也必须先把上一轮正式授权改名备份（12-08 前移修复）。

    旧实现备份块在早退之后：无 license 重装时上一轮 .license 原样存活，
    _ensure_license_guc 把它重新激活——"无 license 安装"装完却带正式授权。
    """
    from stages.install import Installer
    inst = Installer.__new__(Installer)
    inst.username = "vastbase"
    inst.groupname = "vastbase"
    inst.soft_site = "/data/soft"
    inst.license_file = ""            # 本轮无 license
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    inst.ssh.execute_sudo.return_value = ("", "", 0)
    inst.file_transfer = MagicMock()
    inst.cmd = MagicMock()

    assert inst.upload_license() is True

    joined = "\n".join(c[0][0] for c in inst.ssh.execute_sudo.call_args_list)
    assert "mv -f /home/vastbase/.license" in joined
    assert ".bak." in joined


def test_port_check_skips_cm_port_in_1dn():
    """1dn（cm_count==0）不检查 CM 端口——共存场景防误杀（12-08 矩阵 S1 实锤）。

    旧逻辑取 CM_SERVER_PORT 缺省 15000 一律入检查清单：同机既有 1cm1dn 占
    15000，另装 1dn 被端口预检误杀，而 1dn 根本不用 CM 端口。
    """
    from stages.install import Installer
    inst = Installer.__new__(Installer)
    inst.username = "vastbase1"
    inst.pgport = "15432"
    inst.cm_count = 0                      # 1dn
    inst.home_site = "/home/vastbase1/vasthome"
    inst.data_dir = "/data1"
    inst.config = {}
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    # 探测一律返回空（无监听）；若实现错误把 CM 15000 入清单，断言 ':15000 '
    # 不在已执行命令中即可证伪——本用例的判据是"检查了什么"，不是"发现了什么"
    inst.ssh.execute.return_value = ("", "", 0)

    assert inst._check_port_conflicts() is True

    checked = [c[0][0] for c in inst.ssh.execute.call_args_list]
    joined = "\n".join(checked)
    assert ":15432 " in joined          # PGPORT 检查了
    assert ":15000 " not in joined      # CM 端口绝不检查


def test_port_check_cm_port_in_cluster_mode():
    """集群形态（cm_count>0）仍须检查 CM 端口（回归保护）"""
    from stages.install import Installer
    inst = Installer.__new__(Installer)
    inst.username = "vastbase"
    inst.pgport = "5432"
    inst.cm_count = 1
    inst.home_site = "/home/vastbase/vasthome"
    inst.data_dir = "/data"
    inst.config = {"CM_SERVER_PORT": "15000"}
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    inst.ssh.execute.return_value = ("", "", 0)   # 无监听 → 全过

    assert inst._check_port_conflicts() is True
    joined = "\n".join(c[0][0] for c in inst.ssh.execute.call_args_list)
    assert ":15000 " in joined


def test_stale_crontab_cleanup_om_lines_in_1dn():
    """1dn 覆盖安装清 OM 自启残留行（12-08 矩阵 S2 实锤死路径）。

    1dn 的 vasthome 是纯数据库包（无 OM 组件），上轮集群留下的
    om_monitor/CheckSshAgent 行每分钟报错——cm_count==0 时无条件清理。
    """
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    inst.config = {"_INSTALL_FLOW": {"backup": True, "logCleanup": True}}
    inst.cm_count = 0
    inst.logger = MagicMock()
    inst.username = "vastbase"
    inst.dbuser_ssh = MagicMock()
    # 两次计数探测（om_monitor / CheckSshAgent）各命中 1 → 触发两次清理+两次复验
    inst.dbuser_ssh.execute.side_effect = [
        ("1", "", 0), ("", "", 0), ("0", "", 0),   # om_monitor: 有 → 清 → 无
        ("1", "", 0), ("", "", 0), ("0", "", 0),   # CheckSshAgent.py: 有 → 清 → 无
    ]
    assert inst.cleanup_stale_crontabs() is True
    cmds = [c.args[0] for c in inst.dbuser_ssh.execute.call_args_list]
    assert any("grep -v -F 'om_monitor'" in c for c in cmds), cmds
    assert any("grep -v -F 'CheckSshAgent.py'" in c for c in cmds), cmds


def test_stale_crontab_keeps_om_lines_in_cluster():
    """集群形态 OM 自启行是正常行为，绝不清（回归保护）"""
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    inst.config = {"_INSTALL_FLOW": {"backup": True, "logCleanup": True}}
    inst.cm_count = 1
    inst.logger = MagicMock()
    inst.username = "vastbase"
    inst.dbuser_ssh = MagicMock()
    assert inst.cleanup_stale_crontabs() is True
    inst.dbuser_ssh.execute.assert_not_called()


def test_port_precheck_rejects_derived_port_collision():
    """CM 端口与数据端口派生段相撞必须预检拦截（12-08 矩阵 S5/S6 实锤）。

    VastBase 约定：DN 主备 HA 端口 = dataPort+1、CM HA 端口 = cmPort+1。
    dbPort=16200/cmPort=16201 时 DN 的 HA 通道撞上 cm_server → cm_agent
    协议包打进 CM（invalid frontend message type 0）→ 集群永久 Unavailable。
    """
    from stages.install import Installer

    def _mk(dbp, cmp_):
        inst = Installer.__new__(Installer)
        inst.username = "vastbase"
        inst.pgport = dbp
        inst.cm_count = 1
        inst.home_site = "/home/vastbase/vasthome"
        inst.data_dir = "/data"
        inst.config = {"CM_SERVER_PORT": cmp_}
        inst.logger = MagicMock()
        inst.ssh = MagicMock()
        inst.ssh.execute.return_value = ("", "", 0)
        return inst

    # cmPort = dbPort+1（事故原型）→ 拒绝
    assert _mk("16200", "16201")._check_port_conflicts() is False
    # cmPort = dbPort-1（cm HA=dbPort 撞数据端口）→ 拒绝
    assert _mk("16000", "15999")._check_port_conflicts() is False
    # cmPort == dbPort → 拒绝（同端口）
    assert _mk("16200", "16200")._check_port_conflicts() is False
    # 正常组合（5432/15000）→ 放行（端口探测返回无监听）
    assert _mk("5432", "15000")._check_port_conflicts() is True


def test_oswatch_deploy_pkill_scoped_to_user():
    """部署期残留清理 pkill 必须带 -u（12-08 矩阵 S1 实锤：全局 pkill 误杀
    同机其它实例的 OSWatcher）"""
    import time as _t
    from unittest.mock import patch
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    inst.config = {"PACKAGE_OSWBB": "packages/oswbb840_v4.3.tar", "NODE_NAMES": []}
    inst.logger = MagicMock()
    inst.backup_dir = "/data/backup"
    inst.username = "vastbase1"
    inst.groupname = "vastbase1"
    inst.dn_count = 1
    inst.cm_count = 0
    inst.ssh = MagicMock()
    inst.ssh.execute = MagicMock(return_value=("0", "", 0))
    inst.ssh.execute_sudo = MagicMock(return_value=("", "", 0))
    inst.dbuser_ssh = MagicMock()
    inst.dbuser_ssh.execute = MagicMock(return_value=("", "", 0))
    inst.file_transfer = MagicMock()
    inst.file_transfer.check_local_file = MagicMock(return_value=True)
    inst.file_transfer.upload = MagicMock(return_value=(True, ""))

    with patch.object(_t, "sleep", lambda s: None):
        inst.configure_oswatch()

    sudo_cmds = "\n".join(c[0][0] for c in inst.ssh.execute_sudo.call_args_list)
    assert "pkill -u vastbase1 -f OSWatcher.sh" in sudo_cmds, sudo_cmds
    # 裸全局 pkill（不带 -u）不得回归
    import re as _re
    bare = _re.search(r"pkill (-9 )?-f OSWatcher", sudo_cmds)
    assert bare is None, sudo_cmds
    # 验证计数也按用户过滤
    exec_cmds = "\n".join(c[0][0] for c in inst.ssh.execute.call_args_list)
    assert "ps -u vastbase1 -f" in exec_cmds, exec_cmds


def test_oswatch_chown_uses_groupname_not_username():
    """oswbb chown 的组必须用 GROUPNAME——用户名当组名在组名≠用户名表单下
    invalid group 静默失败，oswbb 整树 root:root，看护脚本 Permission denied
    三连起不来（12-08 用户 vastbase4 + groupname=vastbase 实锤）"""
    import time as _t
    from unittest.mock import patch
    from stages.post_install import PostInstall
    inst = PostInstall.__new__(PostInstall)
    inst.config = {"PACKAGE_OSWBB": "packages/oswbb840_v4.3.tar", "NODE_NAMES": []}
    inst.logger = MagicMock()
    inst.backup_dir = "/backup4"
    inst.username = "vastbase4"
    inst.groupname = "vastbase"          # 组名≠用户名的现场形态
    inst.dn_count = 1
    inst.cm_count = 0
    inst.ssh = MagicMock()
    inst.ssh.execute = MagicMock(return_value=("0", "", 0))
    inst.ssh.execute_sudo = MagicMock(return_value=("", "", 0))
    inst.dbuser_ssh = MagicMock()
    inst.dbuser_ssh.execute = MagicMock(return_value=("", "", 0))
    inst.file_transfer = MagicMock()
    inst.file_transfer.check_local_file = MagicMock(return_value=True)
    inst.file_transfer.upload = MagicMock(return_value=(True, ""))

    with patch.object(_t, "sleep", lambda s: None):
        inst.configure_oswatch()

    sudo_cmds = "\n".join(c[0][0] for c in inst.ssh.execute_sudo.call_args_list)
    assert "chown -R vastbase4:vastbase /backup4/oswbb" in sudo_cmds, sudo_cmds
    assert "vastbase4:vastbase4" not in sudo_cmds, sudo_cmds
