import sys
import os
import json
import importlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import MagicMock


def _form_data(**extra):
    base = {
        "mode": "1dn",
        "machines": json.dumps([
            {"ip": "10.0.0.1", "port": "22", "rootPassword": "x", "hostname": "n1",
             "changeHostname": True},
        ]),
        "username": "vastbase",
        "dbPassword": "P",
        "compatibility": "PostgreSQL",
        "dataDir": "/data",
    }
    base.update(extra)
    return base


def test_remote_packages_config_flow():
    """勾选机器内安装包 → REMOTE_PACKAGES 标记 + 路径覆盖 PACKAGE_NORMAL/HAS"""
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install", method="POST",
        data=_form_data(
            packagesOnTarget="1",
            remoteDbPackage="/tmp/Vastbase-G100-3.0_Build9_31338.tar.gz",
            remoteHasPackage="/tmp/HAS-G100-3.6.1_7298.tar.gz",
        ),
    ):
        config = web_app.build_runtime_config(save_uploads=False)
    assert config["REMOTE_PACKAGES"] is True
    assert config["REMOTE_PACKAGE_NORMAL"] == "/tmp/Vastbase-G100-3.0_Build9_31338.tar.gz"
    assert config["PACKAGE_NORMAL"] == "/tmp/Vastbase-G100-3.0_Build9_31338.tar.gz"
    assert config["REMOTE_PACKAGE_HAS"] == "/tmp/HAS-G100-3.6.1_7298.tar.gz"


def test_password_semantics_root_login():
    """v2.0.11 密码语义：root 登录（默认）→ ROOT_PASSWORD = SSH 登录密码（行为不变）"""
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install", method="POST",
        data=_form_data(sshUser="root"),
    ):
        config = web_app.build_runtime_config(save_uploads=False)
    assert config["SSH_USER"] == "root"
    assert config["SSH_LOGIN_PASSWORD"] == "x"
    assert config["ROOT_PASSWORD"] == "x"   # 留空回退：root 登录两套一致


def test_password_semantics_ops_login_separated():
    """v2.0.11 密码语义：非 root 登录 + 填节点 root 密码 → 两套密码分离。
    v2.0.11 修正后 SSH 登录用户名在机器卡片（machines JSON 的 user 字段）。"""
    import json as _json
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    machines = [_json.dumps([
        {"ip": "10.0.0.1", "port": "22", "rootPassword": "x", "hostname": "n1",
         "changeHostname": True, "user": "ops"},
    ])]
    with web_app.app.test_request_context(
        "/api/install", method="POST",
        data=_form_data(sshRootPassword="rootpw99", machines=machines),
    ):
        config = web_app.build_runtime_config(save_uploads=False)
    assert config["SSH_USER"] == "ops"
    assert config["SSH_LOGIN_PASSWORD"] == "x"          # 机器卡片密码=登录密码
    assert config["ROOT_PASSWORD"] == "rootpw99"        # gs_preinstall 互信用 root 真密码


def test_password_semantics_ops_login_no_root_pw_fallback():
    """非 root 登录但未填节点 root 密码 → 回退登录密码（单机场景可用，集群互信会失败）"""
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install", method="POST",
        data=_form_data(sshUser="ops"),
    ):
        config = web_app.build_runtime_config(save_uploads=False)
    assert config["ROOT_PASSWORD"] == "x"


def test_remote_packages_not_checked_unchanged():
    """未勾选 → 不产生 REMOTE_PACKAGES（行为不变）"""
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install", method="POST",
        data=_form_data(remoteDbPackage="/tmp/should-be-ignored.tar.gz"),
    ):
        config = web_app.build_runtime_config(save_uploads=False)
    assert not config.get("REMOTE_PACKAGES")
    assert config.get("REMOTE_PACKAGE_NORMAL", "") == ""


def _make_installer():
    from stages.install import Installer
    inst = Installer.__new__(Installer)
    inst.username = "vastbase"
    inst.groupname = "vastbase"
    inst.soft_site = "/data/soft"
    inst.remote_package_normal = "/tmp/Vastbase-G100-test.tar.gz"
    inst.remote_package_has = "/tmp/HAS-G100-test.tar.gz"
    inst.package_normal = "/tmp/Vastbase-G100-test.tar.gz"
    inst.package_has = "/tmp/HAS-G100-test.tar.gz"
    inst.logger = MagicMock()
    return inst


def test_stage_remote_packages_copies():
    """路径存在 → cp 到 soft 目录成功"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    # v2.0.11：test -r 与 cp 均走提权（包常在 root 目录下，非 root 登录读不了）
    def sudo_side(cmd, timeout=None):
        if "test -r" in cmd:
            return ("FOUND\n", "", 0)
        return ("", "", 0)
    inst.ssh.execute_sudo.side_effect = sudo_side
    assert inst._stage_remote_packages(need_has=True) is True
    # 两次 test -r + 两次 cp（normal + has）
    assert inst.ssh.execute_sudo.call_count == 4
    cp_cmds = [c[0][0] for c in inst.ssh.execute_sudo.call_args_list]
    assert any("cp -f /tmp/Vastbase-G100-test.tar.gz /data/soft" in c for c in cp_cmds)


def test_stage_remote_packages_missing_path_fails():
    """机内路径不存在 → 报错（含路径提示）并中止"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    # test -r 失败（sudo）→ ls hint 列目录（sudo）
    def sudo_side(cmd, timeout=None):
        if "test -r" in cmd:
            return ("", "No such file", 1)
        if "ls -lh" in cmd:
            return ("-rw------- 1 root root 253M /tmp/other.tar.gz\n", "", 0)
        return ("", "", 0)
    inst.ssh.execute_sudo.side_effect = sudo_side
    assert inst._stage_remote_packages(need_has=False) is False
    msg = inst.logger.error.call_args[0][0]
    assert "/tmp/Vastbase-G100-test.tar.gz" in msg
    assert "不存在或不可读" in msg
    assert "/tmp/other.tar.gz" in msg  # 目录内可见包列表帮助定位


def test_stage_remote_packages_cp_failure_fails():
    """cp 失败 → 报错中止（不再静默）"""
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute.return_value = ("FOUND\n", "", 0)
    inst.ssh.execute_sudo.return_value = ("", "Read-only file system", 1)
    assert inst._stage_remote_packages(need_has=False) is False
    assert inst.logger.error.called


def test_precleanup_excludes_has_source_in_1dn():
    """2026-11-24 实测 bug：1dn 模式预清理把机内所有 HAS 包删光（含后续要用的）。
    修复后排除名单始终含配置的 HAS 源——1dn 本就不解压 HAS，无 glob 冲突。"""
    from stages.install import Installer
    inst = _make_installer()
    inst.ssh = MagicMock()
    inst.ssh.execute_sudo.return_value = ("", "", 0)   # 预清理 find + 后续解压步骤
    inst.cmd = MagicMock()
    inst.cm_count = 0                       # 1dn：need_has=False
    inst.remote_packages = True             # 走机内包预清理分支
    inst._packages_already_extracted = MagicMock(return_value=False)
    inst._stage_remote_packages = MagicMock(return_value=True)
    inst.file_transfer = MagicMock()
    assert inst.extract_packages() is True
    find_cmds = [c[0][0] for c in inst.ssh.execute_sudo.call_args_list
                 if "find" in c[0][0] and "HAS-G100" in c[0][0]]
    assert find_cmds, "预清理 find 命令应执行"
    # 排除名单须含 HAS 源（即使本安装不用 HAS）
    assert any("! -name HAS-G100-test.tar.gz" in c for c in find_cmds), find_cmds
