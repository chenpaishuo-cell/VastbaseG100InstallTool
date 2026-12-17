# -*- coding: utf-8 -*-
"""v3.0.1 backlog 修复单元测试（2026-12-16）。

B2 osPatches 真值闸门（stages.pre_install.patch_os_distribution）：
  键存在 → 严格按选集过滤，空列表 = 显式全不选 = 全跳过
  键缺失 → 旧行为全跑（CLI 直跑/旧配置兼容）
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import MagicMock


def _make_patch_cls(name, applied):
    """构造不依赖真实 OSPatchManager 构造链的哑补丁类（构造函数零副作用）"""

    class _Patch:
        METADATA = {"name": name}

        def __init__(self, ssh, logger, config=None):
            pass

        def apply_patch(self):
            applied.append(name)
            return True

    _Patch.__name__ = name
    return _Patch


def _pre_with_patches(monkeypatch, applied, os_id="uos"):
    import utils.os_patches as os_patches_mod
    from stages.pre_install import PreInstall

    cls_a = _make_patch_cls("PatchUosFoo", applied)
    cls_b = _make_patch_cls("PatchUosBar", applied)
    monkeypatch.setattr(
        os_patches_mod, "OS_PATCHES", {"uos": [cls_a, cls_b]}, raising=True
    )

    inst = PreInstall.__new__(PreInstall)
    inst.ssh = MagicMock()
    inst.ssh.execute.return_value = (os_id + "\n", "", 0)
    inst.logger = MagicMock()
    inst.config = {"USERNAME": "vastbase", "DATA_DIR": "/data"}
    return inst


# ---------- B2: osPatches 真值闸门 ----------

def test_b2_key_absent_runs_all(monkeypatch):
    """键缺失（CLI 直跑/旧配置）：保持旧行为，全部补丁执行"""
    applied = []
    inst = _pre_with_patches(monkeypatch, applied)
    inst.config = {"USERNAME": "vastbase", "DATA_DIR": "/data"}  # 无 _INSTALL_FLOW
    assert inst.patch_os_distribution() is True
    assert applied == ["PatchUosFoo", "PatchUosBar"]


def test_b2_empty_selection_skips_all(monkeypatch):
    """键存在+空列表（WebUI 取消全部勾选）：全跳过——旧代码此处会强制全跑"""
    applied = []
    inst = _pre_with_patches(monkeypatch, applied)
    inst.config["_INSTALL_FLOW"] = {"osPatches": []}
    assert inst.patch_os_distribution() is True
    assert applied == []


def test_b2_partial_selection_runs_only_selected(monkeypatch):
    """键存在+部分选择：只跑选中的补丁"""
    applied = []
    inst = _pre_with_patches(monkeypatch, applied)
    inst.config["_INSTALL_FLOW"] = {"osPatches": ["PatchUosBar"]}
    assert inst.patch_os_distribution() is True
    assert applied == ["PatchUosBar"]


def test_b2_full_selection_runs_all(monkeypatch):
    """键存在+全选（WebUI 默认勾选态）：全跑，默认行为不回归"""
    applied = []
    inst = _pre_with_patches(monkeypatch, applied)
    inst.config["_INSTALL_FLOW"] = {"osPatches": ["PatchUosFoo", "PatchUosBar"]}
    assert inst.patch_os_distribution() is True
    assert applied == ["PatchUosFoo", "PatchUosBar"]


def test_b2_patch_failure_aborts(monkeypatch):
    """选中补丁执行失败：中止返回 False（回归保护）"""
    applied = []

    class _Bad(_make_patch_cls("PatchUosFoo", applied)):
        def apply_patch(self):
            return False

    _Bad.__name__ = "PatchUosFoo"  # 选集过滤按 cls.__name__ 匹配

    import utils.os_patches as os_patches_mod
    from stages.pre_install import PreInstall

    monkeypatch.setattr(os_patches_mod, "OS_PATCHES", {"uos": [_Bad]}, raising=True)
    inst = PreInstall.__new__(PreInstall)
    inst.ssh = MagicMock()
    inst.ssh.execute.return_value = ("uos\n", "", 0)
    inst.logger = MagicMock()
    inst.config = {"_INSTALL_FLOW": {"osPatches": ["PatchUosFoo"]}}
    assert inst.patch_os_distribution() is False


# ---------- B1: 参数复核动态哨兵 ----------

def test_b1_extract_prefers_whitelist_and_skips_tiered():
    """309/308 形态：优选名单排序；内存分档参数（出厂同名+同名多值）排除"""
    from stages.post_install import _extract_guc_sentinels
    script = "\n".join([
        'vb_guc set -N all -I all -c "wal_level=hot_standby"',
        'vb_guc set -N all -I all -c "max_connections=800"',
        'vb_guc set -N all -I all -c "session_timeout=\'30min\'"',
        'vb_guc set -N all -I all -c "max_process_memory=16GB"',
        'gs_guc reload -c "vb_enable_compute_xid_horizon=off"',
    ])
    sentinels = _extract_guc_sentinels(script)
    names = [n for n, _ in sentinels]
    # 优选名单优先：session_timeout 排在 wal_level 前
    assert names == ["session_timeout", "wal_level"]
    assert "max_connections" not in names
    assert "max_process_memory" not in names


def test_b1_extract_2215_append_form():
    """2215 形态：vb_guc set + T2 补充参数 echo 追加，两种形态都能提取"""
    from stages.post_install import _extract_guc_sentinels
    script = "\n".join([
        'vb_guc set -N all -I all -c "session_timeout=\'30min\'"',
        'vb_guc set -N all -I all -c "wal_level=hot_standby"',
        'grep -q "^password_effect_time=" conf || echo "password_effect_time=36500" >> conf',
        'grep -q "^enable_oranumber_type=" conf || echo "enable_oranumber_type=off" >> conf',
    ])
    sentinels = dict(_extract_guc_sentinels(script))
    # 默认 max_count=3：优选前三 = session_timeout/password_effect_time/wal_level
    assert sentinels["password_effect_time"] == "36500"
    assert set(sentinels) == {"session_timeout", "password_effect_time", "wal_level"}
    # 放宽上限时 echo 追加形态的第 4 顺位也能提取
    wider = dict(_extract_guc_sentinels(script, max_count=5))
    assert wider["enable_oranumber_type"] == "off"
    # 旧静态探针在此形态数不到 3 → B1 病理；动态哨兵 ≥2 即可复核
    assert len(sentinels) >= 3


def test_b1_extract_insufficient():
    """空/无参数脚本 → 哨兵不足 2（configure_database_params 据此中止）"""
    from stages.post_install import _extract_guc_sentinels
    assert _extract_guc_sentinels("") == []
    assert _extract_guc_sentinels("#!/bin/bash\necho hello\n") == []


def test_b1_norm_value():
    from stages.post_install import _norm_guc_value
    assert _norm_guc_value("  '30min' ") == "30min"
    assert _norm_guc_value('"hot_standby"') == "hot_standby"
    assert _norm_guc_value("36500") == "36500"


def _post_with_conf(conf_map):
    """构造带 postgresql.conf 模拟的 PostInstall：按 grep 的参数名回 conf 行"""
    import re as _re
    from stages.post_install import PostInstall

    inst = PostInstall.__new__(PostInstall)
    inst.logger = MagicMock()
    inst.pgdata = "/data/vastbase"

    def fake_sudo(cmd):
        m = _re.search(r"\*([A-Za-z_][A-Za-z0-9_]*)\[", cmd)
        name = m.group(1) if m else ""
        if name in conf_map:
            return (conf_map[name], "", 0)
        return ("", "", 1)

    inst.ssh = MagicMock()
    inst.ssh.execute_sudo.side_effect = fake_sudo
    return inst


def test_b1_verify_ok():
    inst = _post_with_conf({
        "session_timeout": "session_timeout = '30min'\n",
        "wal_level": "wal_level = hot_standby\n",
    })
    assert inst._verify_guc_written(
        [("session_timeout", "'30min'"), ("wal_level", "hot_standby")],
        "config/vb_guc_conf_309_cluster.sh",
    ) is True


def test_b1_verify_name_missing():
    """名未命中：脚本没写入 → False（B6 病理一）"""
    inst = _post_with_conf({"session_timeout": "session_timeout = '30min'\n"})
    assert inst._verify_guc_written(
        [("session_timeout", "'30min'"), ("password_effect_time", "36500")],
        "config/x.sh",
    ) is False


def test_b1_verify_value_mismatch():
    """名在但值不一致：被覆盖/渲染异常 → False（B6 病理二）"""
    inst = _post_with_conf({"session_timeout": "session_timeout = 0\n"})
    assert inst._verify_guc_written([("session_timeout", "'30min'")], "config/x.sh") is False


def test_b1_verify_last_line_wins():
    """同名多行：PG 语义后行覆盖前行，以最后一条为生效值"""
    inst = _post_with_conf({
        "session_timeout": "session_timeout = '10min'\nsession_timeout = '30min'\n",
    })
    assert inst._verify_guc_written([("session_timeout", "'30min'")], "config/x.sh") is True
    assert inst._verify_guc_written([("session_timeout", "'10min'")], "config/x.sh") is False


# ---------- R1-D1: 2215 参数复核假 mismatch（行尾工厂注释未剥离） ----------

def test_d1_norm_strips_trailing_comment():
    """R1-F10 真机证据原文：期望值与实际值相等，差异仅行尾出厂注释"""
    from stages.post_install import _norm_guc_value
    assert _norm_guc_value(
        " '30min'\t\t\t# allowed duration of any unused session, "
        "0s-86400s(1 day), 0 is disabled"
    ) == "30min"
    assert _norm_guc_value(
        "hot_standby\t\t\t# minimal, archive, hot_standby or logical"
    ) == "hot_standby"
    # 注释内含单引号（R1-F10 password_force_alter 证据形态）也须先于引号感知截断
    assert _norm_guc_value(
        "off      #The user's password is forced to alter, when it is new"
    ) == "off"


def test_d1_comment_inside_quotes_preserved():
    """引号内的 # 是值的一部分（postgresql.conf 语义），不得截断"""
    from stages.post_install import _norm_guc_value
    assert _norm_guc_value("'a#b'") == "a#b"
    assert _norm_guc_value('"x # y" # real comment') == "x # y"


def test_d1_verify_2215_inplace_with_comment():
    """2215 vb_guc 原地改写保留出厂注释的 conf 形态：复核须通过。

    R1 六段（F10/F11/F12×2）全被此形态误杀——值已真实写入。
    """
    inst = _post_with_conf({
        "session_timeout": "session_timeout = '30min'\t\t\t"
                           "# allowed duration of any unused session\n",
        "wal_level": "wal_level = hot_standby\t\t\t"
                     "# minimal, archive, hot_standby or logical\n",
        "password_force_alter": "password_force_alter = off      "
                                "#The user's password is forced to alter, when it is new\n",
    })
    assert inst._verify_guc_written(
        [("session_timeout", "'30min'"), ("wal_level", "hot_standby"),
         ("password_force_alter", "off")],
        "config/vb_guc_conf_2215_single.sh",
    ) is True


# ---------- R2-D2: 2215 补充参数未写入备 DN（集群单点执行） ----------

_SUPP_TPL = (
    'SUPP_CONF="${PGDATA}/postgresql.conf"\n'
    'supp_append() {\n'
    '    grep -q "^${1}=" "${SUPP_CONF}" 2>/dev/null || echo "${1}=${2}" >> "${SUPP_CONF}"\n'
    '}\n'
    'supp_append lower_case_table_names 1\n'
    'supp_append password_effect_time 36500\n'
    'supp_append enable_oranumber_type off\n'
    'if vsql -p 5432 -d vastbase -c "show resource_limit" >/dev/null 2>&1; then\n'
    '    supp_append resource_limit off\n'
    'fi\n'
)


def test_d2_extract_supp_append_params():
    """supp_append 调用行提取：含缩进的条件行；定义行/其他族不误命中"""
    from stages.post_install import _extract_supp_append_params
    assert _extract_supp_append_params(_SUPP_TPL) == [
        ("lower_case_table_names", "1"),
        ("password_effect_time", "36500"),
        ("enable_oranumber_type", "off"),
        ("resource_limit", "off"),
    ]
    # 3.x 模板（无 supp_append 约定）返回空
    assert _extract_supp_append_params(
        'vb_guc set -N all -I all -c "wal_level=hot_standby"\n') == []
    # 同名重复取首个（与 _extract_guc_sentinels 同语义）
    assert _extract_supp_append_params(
        "supp_append a 1\nsupp_append a 2\n") == [("a", "1")]


class _FakeStandbySSH:
    """备节点 SSH 假体：有状态解释 post_install 的三种命令形态。

    conf 用行列表模拟：test -f 探测 vastdata、grep -q 幂等追加（未命中才
    落行，与产品同款守卫语义）、grep -E 复核取命中行（含空白容差）。
    类属性配置场景（conf_lines/fail_connect），实例挂在 last 供断言。
    """
    conf_lines = []
    fail_connect = False
    last = None

    def __init__(self, host, port=22, username="root", password="", timeout=30):
        self.host = host
        self.lines = list(type(self).conf_lines)
        self.calls = []
        type(self).last = self

    def connect(self):
        return not type(self).fail_connect

    def disconnect(self):
        pass

    def execute_sudo(self, cmd):
        import re as _re
        self.calls.append(cmd)
        cmd = cmd.strip()
        if cmd.startswith("test -f "):
            return ("", "", 0
                    if "/data/vastbase/vastdata/postgresql.conf" in cmd else 1)
        m = _re.match(r'grep -q "\^([A-Za-z_][A-Za-z0-9_]*)="', cmd)
        if m and "2>/dev/null ||" in cmd:
            name = m.group(1)
            if not any(_re.match("^" + name + "=", l) for l in self.lines):
                mm = _re.search(r'echo "[A-Za-z_][A-Za-z0-9_]*=([^"]*)"', cmd)
                self.lines.append("{}={}".format(name, mm.group(1)))
            return ("", "", 0)
        m = _re.match(
            r"grep -E '\^\[\[:space:\]\]\*([A-Za-z_][A-Za-z0-9_]*)"
            r"\[\[:space:\]\]\*='", cmd)
        if m:
            pat = _re.compile(r"^\s*" + m.group(1) + r"\s*=")
            hits = [l for l in self.lines if pat.match(l)]
            return ("\n".join(hits) + "\n" if hits else "", "",
                    0 if hits else 1)
        raise AssertionError("FakeStandbySSH 未识别的命令: " + cmd)


def _post_for_d2(primary_conf):
    """3cm2dn 主节点视角的 PostInstall（.23 主/.24 备/.25 CM-only）"""
    inst = _post_with_conf(primary_conf)
    inst.config = {
        "CLUSTER_IP": ["172.17.148.23", "172.17.148.24", "172.17.148.25"],
        "MODE": "3cm2dn",
        "GUC_CONF": "config/vb_guc_conf_2215_cluster.sh",
    }
    inst.dn_count = 2
    inst.data_dir = "/data/vastbase"
    inst.ssh.host = "172.17.148.23"
    return inst


def _patch_d2_env(monkeypatch, fake_cls):
    monkeypatch.setattr("core.ssh_executor.SSHExecutor", fake_cls)
    monkeypatch.setattr(
        "utils.node_access.resolve_node_creds",
        lambda config, base_ssh, ip: ("root", "pw", 22))


_D2_SENTINELS = [
    ("session_timeout", "'30min'"), ("wal_level", "hot_standby"),
    ("password_effect_time", "36500"), ("lower_case_table_names", "1"),
    ("enable_oranumber_type", "off"),
]


def test_d2_mirror_appends_missing_params_to_standby(monkeypatch):
    """F12 病理→修复：备 DN 缺 supp 三参数，镜像补齐（含主节点有的
    resource_limit）且哨兵复核通过"""
    _FakeStandbySSH.conf_lines = [
        "session_timeout = '30min'", "wal_level = hot_standby"]
    _FakeStandbySSH.fail_connect = False
    _patch_d2_env(monkeypatch, _FakeStandbySSH)
    inst = _post_for_d2({
        "session_timeout": "session_timeout = '30min'\n",
        "wal_level": "wal_level = hot_standby\n",
        "password_effect_time": "password_effect_time=36500\n",
        "lower_case_table_names": "lower_case_table_names=1\n",
        "enable_oranumber_type": "enable_oranumber_type=off\n",
        "resource_limit": "resource_limit=off\n",
    })
    sentinels = _D2_SENTINELS + [("resource_limit", "off")]
    assert inst._distribute_supp_params_to_standby(
        _SUPP_TPL, sentinels) is True
    appended = [l for l in _FakeStandbySSH.last.lines
                if "=" in l and not l.startswith(("session_timeout",
                                                  "wal_level"))]
    assert sorted(appended) == [
        "enable_oranumber_type=off", "lower_case_table_names=1",
        "password_effect_time=36500", "resource_limit=off",
    ]


def test_d2_resource_limit_skipped_when_primary_lacks(monkeypatch):
    """主节点无 resource_limit 行（PSU<10 运行时探测跳过）→ 备节点同步
    跳过：低 PSU 写未知 GUC = 实例拒启（模板注释钦定的雷）"""
    _FakeStandbySSH.conf_lines = [
        "session_timeout = '30min'", "wal_level = hot_standby"]
    _patch_d2_env(monkeypatch, _FakeStandbySSH)
    inst = _post_for_d2({
        "session_timeout": "session_timeout = '30min'\n",
        "wal_level": "wal_level = hot_standby\n",
        "password_effect_time": "password_effect_time=36500\n",
        "lower_case_table_names": "lower_case_table_names=1\n",
        "enable_oranumber_type": "enable_oranumber_type=off\n",
    })
    assert inst._distribute_supp_params_to_standby(
        _SUPP_TPL, _D2_SENTINELS) is True
    assert not any(l.startswith("resource_limit=")
                   for l in _FakeStandbySSH.last.lines)


def test_d2_mirror_grep_guard_no_duplicate(monkeypatch):
    """幂等：备 DN 已有 password_effect_time=36500 时不得重复落行"""
    _FakeStandbySSH.conf_lines = [
        "session_timeout = '30min'", "wal_level = hot_standby",
        "password_effect_time=36500", "lower_case_table_names=1",
        "enable_oranumber_type=off"]
    _patch_d2_env(monkeypatch, _FakeStandbySSH)
    inst = _post_for_d2({
        "session_timeout": "session_timeout = '30min'\n",
        "wal_level": "wal_level = hot_standby\n",
        "password_effect_time": "password_effect_time=36500\n",
        "lower_case_table_names": "lower_case_table_names=1\n",
        "enable_oranumber_type": "enable_oranumber_type=off\n",
    })
    assert inst._distribute_supp_params_to_standby(
        _SUPP_TPL, _D2_SENTINELS) is True
    assert sum(1 for l in _FakeStandbySSH.last.lines
               if l.startswith("password_effect_time=")) == 1


def test_d2_standby_missing_vb_guc_sentinel_fatal(monkeypatch):
    """哨兵复核扩到备 DN：vb_guc 分发的 wal_level 未落备节点 → False
    （原单点门禁对此失明，R2-D2 修复的另一半）"""
    _FakeStandbySSH.conf_lines = ["session_timeout = '30min'"]
    _patch_d2_env(monkeypatch, _FakeStandbySSH)
    inst = _post_for_d2({
        "session_timeout": "session_timeout = '30min'\n",
        "wal_level": "wal_level = hot_standby\n",
        "password_effect_time": "password_effect_time=36500\n",
        "lower_case_table_names": "lower_case_table_names=1\n",
        "enable_oranumber_type": "enable_oranumber_type=off\n",
    })
    assert inst._distribute_supp_params_to_standby(
        _SUPP_TPL, _D2_SENTINELS) is False


def test_d2_standby_value_mismatch_fatal(monkeypatch):
    """备 DN 残留 lower_case_table_names=0（主备漂移形态）：grep 守卫不
    覆盖旧值 → 复核 mismatch → False（标准化工具不认证非自己产出的 conf）"""
    _FakeStandbySSH.conf_lines = [
        "session_timeout = '30min'", "wal_level = hot_standby",
        "password_effect_time=36500", "lower_case_table_names=0",
        "enable_oranumber_type=off"]
    _patch_d2_env(monkeypatch, _FakeStandbySSH)
    inst = _post_for_d2({
        "session_timeout": "session_timeout = '30min'\n",
        "wal_level": "wal_level = hot_standby\n",
        "password_effect_time": "password_effect_time=36500\n",
        "lower_case_table_names": "lower_case_table_names=1\n",
        "enable_oranumber_type": "enable_oranumber_type=off\n",
    })
    assert inst._distribute_supp_params_to_standby(
        _SUPP_TPL, _D2_SENTINELS) is False


def test_d2_standby_ssh_failure_fatal(monkeypatch):
    """备节点 SSH 连不上 → False（致命而非静默跳过：连不上=无法保证
    主备一致，与 pg_hba 分发的 warning-only 语义不同属正确性门禁）"""
    _FakeStandbySSH.conf_lines = []
    _FakeStandbySSH.fail_connect = True
    _patch_d2_env(monkeypatch, _FakeStandbySSH)
    inst = _post_for_d2({})
    assert inst._distribute_supp_params_to_standby(
        _SUPP_TPL, _D2_SENTINELS) is False


def test_d2_3x_no_supp_still_gates_standby(monkeypatch):
    """3.x 模板无 supp_append：仍做备节点哨兵复核（缺 wal_level → False）"""
    _FakeStandbySSH.conf_lines = ["session_timeout = '30min'"]
    _FakeStandbySSH.fail_connect = False
    _patch_d2_env(monkeypatch, _FakeStandbySSH)
    inst = _post_for_d2({
        "session_timeout": "session_timeout = '30min'\n",
        "wal_level": "wal_level = hot_standby\n",
    })
    script = 'vb_guc set -N all -I all -c "wal_level=hot_standby"\n'
    assert inst._distribute_supp_params_to_standby(
        script, [("session_timeout", "'30min'"),
                 ("wal_level", "hot_standby")]) is False


def test_d2_no_standby_noop(monkeypatch):
    """1dn/1cm1dn 无备节点：短路 True 且不建任何 SSH（构造即炸的哨兵类）"""

    class _Boom:
        def __init__(self, *a, **k):
            raise AssertionError("单机形态不应创建备节点 SSH")

    _patch_d2_env(monkeypatch, _Boom)
    inst = _post_for_d2({})
    inst.config["CLUSTER_IP"] = ["172.17.148.23"]
    inst.config["MODE"] = "1dn"
    inst.dn_count = 1
    assert inst._distribute_supp_params_to_standby(
        _SUPP_TPL, _D2_SENTINELS) is True


def test_d2_call_site_wired():
    """configure_database_params 集群分支必须接线镜像+哨兵并集（防回归）"""
    import inspect
    from stages import post_install as pi
    src = inspect.getsource(pi.PostInstall.configure_database_params)
    assert "_distribute_supp_params_to_standby" in src
    assert "_extract_supp_append_params" in src


# ---------- B9: 装前全对全端口连通性预检 ----------

def _make_mesh(cluster_ip, host, rc_map=None, cm_count=1):
    from stages.install import Installer

    inst = Installer.__new__(Installer)
    inst.cluster_ip = cluster_ip
    inst.pgport = "5432"
    inst.config = {"CM_SERVER_PORT": "15000"}
    inst.cm_count = cm_count
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    inst.ssh.host = host

    probes = []

    def fake_execute(cmd, timeout=None):
        probes.append(cmd)
        key = None
        m = __import__("re").search(r"/dev/tcp/([\d.]+)/(\d+)", cmd)
        if m:
            key = (m.group(1), m.group(2))
        val = (rc_map or {}).get(key, 1)
        if isinstance(val, tuple):
            rc, err = val
        elif val == 1:
            rc, err = 1, "bash: connect: Connection refused"
        else:
            rc, err = val, ""
        return ("", err, rc)

    inst.ssh.execute.side_effect = fake_execute
    inst._probes = probes
    return inst


def test_b9_single_node_skips():
    """单机无对端：直接放行，零探测"""
    inst = _make_mesh(["10.0.0.1"], "10.0.0.1")
    assert inst._check_mesh_connectivity() is True
    assert inst._probes == []


def test_b9_refused_all_passes():
    """全对端 refused（秒败=可达无人听）= 装前正常形态；端口集 5 个全覆盖"""
    inst = _make_mesh(["10.0.0.1", "10.0.0.2", "10.0.0.3"], "10.0.0.1")
    assert inst._check_mesh_connectivity() is True
    # 2 对端 × 5 端口（5432/5433 DN+HA、15000/15001/15002 CM）= 10 探测
    assert len(inst._probes) == 10
    probed = set()
    for cmd in inst._probes:
        m = __import__("re").search(r"/dev/tcp/([\d.]+)/(\d+)", cmd)
        probed.add((m.group(1), m.group(2)))
    assert ("10.0.0.2", "5432") in probed and ("10.0.0.3", "15002") in probed
    assert ("10.0.0.1", "5432") not in probed  # 不测自己


def test_b9_timeout_blocks():
    """rc=124（约 3s=SYN 被丢）→ 中止，报文含 host:port 定位"""
    inst = _make_mesh(
        ["10.0.0.1", "10.0.0.2"], "10.0.0.1",
        rc_map={("10.0.0.2", "15000"): 124},
    )
    assert inst._check_mesh_connectivity() is False
    errs = "\n".join(str(c.args[0]) for c in inst.logger.error.call_args_list)
    assert "10.0.0.2:15000" in errs
    assert "安全组" in errs


def test_b9_open_port_warns_but_passes():
    """rc=0（对端有人听）→ 警示不中止（归属判断归本机端口冲突预检）"""
    inst = _make_mesh(
        ["10.0.0.1", "10.0.0.2"], "10.0.0.1",
        rc_map={("10.0.0.2", "5432"): 0},
    )
    assert inst._check_mesh_connectivity() is True
    warns = "\n".join(str(c.args[0]) for c in inst.logger.warning.call_args_list)
    assert "10.0.0.2:5432" in warns


def test_b9_1dn_drops_cm_ports():
    """1dn（cm_count=0）多 IP 场景：只测数据端口段，不测 CM 段"""
    inst = _make_mesh(["10.0.0.1", "10.0.0.2"], "10.0.0.1", cm_count=0)
    assert inst._check_mesh_connectivity() is True
    ports = {__import__("re").search(r"/(\d+)\"$", c).group(1) for c in inst._probes}
    assert ports == {"5432", "5433"}


def test_b9_unreachable_blocks():
    """rc=1 但 Network is unreachable（路由不通）→ 中止——与 refused 同 rc 不同病理"""
    inst = _make_mesh(
        ["10.0.0.1", "10.0.0.2"], "10.0.0.1",
        rc_map={("10.0.0.2", "5432"): (1, "bash: connect: Network is unreachable")},
    )
    assert inst._check_mesh_connectivity() is False
    errs = "\n".join(str(c.args[0]) for c in inst.logger.error.call_args_list)
    assert "10.0.0.2:5432" in errs and "网络不可达" in errs


def test_b9_refused_in_stdout_passes():
    """pty 合流形态：refused 文本只出现在 stdout → 仍按正常放行"""
    inst = _make_mesh(["10.0.0.1", "10.0.0.2"], "10.0.0.1")
    inst.ssh.execute.side_effect = None
    inst.ssh.execute.return_value = ("bash: connect: Connection refused", "", 1)
    assert inst._check_mesh_connectivity() is True


# ---------- B3: UOS 内核兼容检查消息形态 ----------

def _uos_kernel(kernel, edition_lines):
    from utils.os_patches import UOSKernelCompatibilityCheck

    ssh = MagicMock()

    def fake_execute(cmd, timeout=None):
        if "uname -r" in cmd:
            return (kernel + "\n", "", 0)
        if "/etc/os-version" in cmd:
            return (edition_lines, "", 0)
        return ("", "", 1)

    ssh.execute.side_effect = fake_execute
    logger = MagicMock()
    return UOSKernelCompatibilityCheck(ssh, logger, {}), logger


def test_b3_kernel_affected_blocks_with_distinct_message():
    """命中不兼容区间：阻断 + 文案点名"策略性阻断"并给豁免指引，不再冒充补丁失败"""
    inst, logger = _uos_kernel("4.19.90-2304.5.0.x86_64", "EditionName=E\n")
    assert inst.apply_patch() is False
    errs = "\n".join(str(c.args[0]) for c in logger.error.call_args_list)
    assert "策略性阻断" in errs
    assert "补丁应用失败" not in errs
    assert "取消勾选" in errs


def test_b3_kernel_clean_passes():
    """内核不在区间：通过"""
    inst, logger = _uos_kernel("4.19.90-2212.5.0.x86_64", "EditionName=E\n")
    assert inst.apply_patch() is True


# ---------- B4: chpasswd 失败日志带 stderr + pwhistory 根因提示 ----------

def _installer_with_chpasswd(rc, stderr="", stdout=""):
    from stages.install import Installer

    inst = Installer.__new__(Installer)
    inst.username = "vastbase"
    inst.db_password = "Vbase@admin"
    inst.logger = MagicMock()
    inst.ssh = MagicMock()
    inst.ssh.execute_sudo.return_value = (stdout, stderr, rc)
    return inst


def test_b4_chpasswd_success():
    inst = _installer_with_chpasswd(0)
    assert inst._chpasswd() is True
    inst.logger.error.assert_not_called()


def test_b4_chpasswd_failure_logs_stderr():
    """rc!=0：错误日志必须含 rc 与 stderr 原文——12-09 UOS 案旧日志只有一行无 stderr"""
    inst = _installer_with_chpasswd(1, stderr="chpasswd: password for vastbase was already used\n")
    assert inst._chpasswd() is False
    errs = "\n".join(str(c.args[0]) for c in inst.logger.error.call_args_list)
    assert "rc=1" in errs
    assert "was already used" in errs


def test_b4_chpasswd_pwhistory_hint_en():
    """stderr 含英文"already been used" → 追加 pam_pwhistory 根因提示与换密码指引"""
    inst = _installer_with_chpasswd(1, stderr="passwd: Authentication token manipulation error")
    # 该 stderr 不含关键词——换真实 pwhistory 形态
    inst2 = _installer_with_chpasswd(1, stderr="Password has already been used.")
    assert inst2._chpasswd() is False
    errs = "\n".join(str(c.args[0]) for c in inst2.logger.error.call_args_list)
    assert "pam_pwhistory" in errs
    assert "opasswd" in errs


def test_b4_chpasswd_pwhistory_hint_cn():
    """中文"密码已使用"形态同样触发提示"""
    inst = _installer_with_chpasswd(1, stderr="密码已使用。请选择其他密码")
    assert inst._chpasswd() is False
    errs = "\n".join(str(c.args[0]) for c in inst.logger.error.call_args_list)
    assert "pam_pwhistory" in errs


def test_b4_chpasswd_empty_stderr_shows_placeholder():
    """stderr/stdout 全空：日志明示（空）而非吞掉"""
    inst = _installer_with_chpasswd(1)
    assert inst._chpasswd() is False
    errs = "\n".join(str(c.args[0]) for c in inst.logger.error.call_args_list)
    assert "(空)" in errs


def test_b4_chpasswd_unrelated_error_no_false_hint():
    """无关错误（如用户不存在）不误报 pwhistory"""
    inst = _installer_with_chpasswd(1, stderr="chpasswd: user 'vastbase' does not exist")
    assert inst._chpasswd() is False
    errs = "\n".join(str(c.args[0]) for c in inst.logger.error.call_args_list)
    assert "pam_pwhistory" not in errs


# ---------- B5: 表单默认密码常量重装陷阱提示 ----------

def test_b5_form_password_tooltip_and_warning():
    """index.html：默认密码输入框带 pwhistory 陷阱 tooltip + 显式警示行"""
    import io, os
    html_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "templates", "index.html",
    )
    with io.open(html_path, "r", encoding="utf-8") as f:
        html = f.read()
    # 默认值保留（避免每次安装手输的回归）+ tooltip 指向密码历史陷阱
    assert 'name="dbPassword" value="Vbase@admin"' in html
    assert "pam_pwhistory" in html
    # 独立警示行（非仅 hover 可见）
    assert "重装请更换新密码" in html


# ---------- B11: stats tmpfs 组名动态探测 ----------

def _post_stats(id_gn_out, id_gn_rc=0):
    """构造 configure_stats_directory 最小执行环境，返回 (inst, sudo_cmds, chown_calls)"""
    from stages.post_install import PostInstall

    inst = PostInstall.__new__(PostInstall)
    inst.logger = MagicMock()
    inst.config = {"STATS_TEMP_ROOT": "/stat_tmp"}
    inst.username = "vastbase3"
    inst.groupname = "vastbase3"  # 12-11 案：配置沿用用户名，实际组是 vastbase
    inst.pgdata = "/data/vastbase"
    inst.ssh = MagicMock()
    inst.dbuser_ssh = MagicMock()
    inst.dbuser_ssh.execute.return_value = ("", "", 0)  # gs_guc reload 成功

    def fake_execute(cmd, timeout=None):
        if cmd.startswith("id -gn"):
            return (id_gn_out, "", id_gn_rc)
        if "fstab" in cmd:
            return ("", "", 1)  # fstab 无条目 → 追加
        return ("", "", 0)

    inst.ssh.execute.side_effect = fake_execute
    sudo_cmds = []
    inst.ssh.execute_sudo.side_effect = lambda c, **k: (sudo_cmds.append(c), ("", "", 0))[1]

    chown_calls = []
    cmd = MagicMock()
    cmd.chown.side_effect = lambda path, u, g, sudo=True: chown_calls.append((path, u, g))
    inst.cmd = cmd
    return inst, sudo_cmds, chown_calls


def test_b11_group_dynamic_probe_wins():
    """OS 实际组≠配置组：chown 与 systemd 单元两处都用实际组 vastbase"""
    inst, sudo_cmds, chown_calls = _post_stats("vastbase\n")
    assert inst.configure_stats_directory() is True
    assert ("/stat_tmp/pg_stat_tmp", "vastbase3", "vastbase") in chown_calls
    assert ("/stat_tmp", "vastbase3", "vastbase") in chown_calls
    unit = next(c for c in sudo_cmds if "set_tmpfs_owner_vastbase3.service" in c)
    assert "chown -R vastbase3:vastbase /stat_tmp" in unit
    infos = "\n".join(str(c.args[0]) for c in inst.logger.info.call_args_list)
    assert "OS 实际为准" in infos


def test_b11_probe_failure_falls_back_to_config():
    """id -gn 失败：回退 GROUPNAME 配置值（旧行为不回归）"""
    inst, sudo_cmds, chown_calls = _post_stats("", id_gn_rc=1)
    assert inst.configure_stats_directory() is True
    assert ("/stat_tmp/pg_stat_tmp", "vastbase3", "vastbase3") in chown_calls
    unit = next(c for c in sudo_cmds if "set_tmpfs_owner_vastbase3.service" in c)
    assert "chown -R vastbase3:vastbase3 /stat_tmp" in unit


def test_b11_same_group_no_noise():
    """组名一致：正常路径，不产生"以 OS 实际为准"噪音日志"""
    inst, _, _ = _post_stats("vastbase3\n")
    assert inst.configure_stats_directory() is True
    infos = "\n".join(str(c.args[0]) for c in inst.logger.info.call_args_list)
    assert "OS 实际为准" not in infos


# ---------- B10: 失败残留清理清单 + 预检消费 + 共存识别 ----------

def _residue_ssh(exists_paths, marker_content=None, ps_out=""):
    """伪 SSH：test -e 按路径回 rc；cat marker / ps 按命令回固定内容"""
    ssh = MagicMock()
    ssh.host = "10.0.0.1"

    def fake_execute(cmd, timeout=None):
        if cmd.startswith("cat /tmp/vb_install_residual"):
            if marker_content is None:
                return ("", "", 1)
            return (marker_content, "", 0)
        if cmd.startswith("ps -eo"):
            if not ps_out:
                return ("", "", 1)
            return (ps_out, "", 0)
        if cmd.startswith("crontab -u"):
            return ("# no crontab\n", "", 1)
        return ("", "", 1)

    def fake_sudo(cmd, **kw):
        if cmd.startswith("test -e"):
            path = cmd.split('"')[1]
            return ("", "", 0 if path in exists_paths else 1)
        return ("", "", 0)

    ssh.execute.side_effect = fake_execute
    ssh.execute_sudo.side_effect = fake_sudo
    return ssh


_RESIDUE_CFG = {
    "USERNAME": "vastbase3",
    "DATA_DIR": "/data",
    "HOME_SITE": "/home/vastbase3/vasthome",
    "GROUPNAME": "vastbase",
    "MODE": "1dn",
}


def test_b10_build_items_covers_all_axes():
    """路径推导：数据目录四件套 + Home/工具/软包/HAS/备份/stat_tmp/环境/单元全覆盖"""
    from utils.residue import build_residue_items
    username, items = build_residue_items(_RESIDUE_CFG)
    assert username == "vastbase3"
    paths = {p for _, p in items}
    for expect in (
        "/data/vastdata", "/data/vblogs", "/data/tmp", "/data/vastbase",
        "/home/vastbase3/vasthome", "/stat_tmp",
        "/home/vastbase3/.Vastbase", "/tmp/vcheck_install",
        "/etc/systemd/system/set_tmpfs_owner_vastbase3.service",
    ):
        assert expect in paths, expect


def test_b10_report_lists_only_existing_and_has_cleanup_block(tmp_path):
    """报告：只列在盘项 + root 清理命令块含 systemd/crontab/umount/rm -rf 精准路径"""
    from utils.residue import generate_residue_report
    ssh = _residue_ssh(exists_paths={"/data/vastdata", "/home/vastbase3/vasthome"})
    logger = MagicMock()
    report = generate_residue_report(ssh, _RESIDUE_CFG, str(tmp_path), logger)
    text = open(report, encoding="utf-8").read()
    assert "/data/vastdata" in text and "/home/vastbase3/vasthome" in text
    assert "/data/vblogs" not in text  # 不在盘的不列
    assert "rm -rf '/data/vastdata' '/home/vastbase3/vasthome'" in text
    assert "set_tmpfs_owner_vastbase3" in text
    assert "umount /stat_tmp" in text
    assert "userdel -r vastbase3" in text
    # 节点侧标记：existing 路径写入 /tmp marker
    sudo_cmds = [str(c.args[0]) for c in ssh.execute_sudo.call_args_list]
    marker_write = next(c for c in sudo_cmds if "vb_install_residual_vastbase3.json" in c)
    assert "/data/vastdata" in marker_write


def test_b10_check_reads_marker_and_warns_paths():
    """预检：读到标记 → 逐条 warning 精确路径 + 清理指引"""
    import json as _json
    from utils.residue import check_residual_state
    marker = _json.dumps({
        "ts": 1765000000, "username": "vastbase3",
        "paths": [{"label": "数据库数据目录", "path": "/data/vastdata"}],
    })
    ssh = _residue_ssh([], marker_content=marker)
    logger = MagicMock()
    assert check_residual_state(ssh, _RESIDUE_CFG, logger) is True
    warns = "\n".join(str(c.args[0]) for c in logger.warning.call_args_list)
    assert "/data/vastdata" in warns
    assert "清理旧安装" in warns


def test_b10_check_no_marker_no_warning():
    from utils.residue import check_residual_state
    ssh = _residue_ssh([])
    logger = MagicMock()
    check_residual_state(ssh, _RESIDUE_CFG, logger)
    logger.warning.assert_not_called()


def test_b10_coexistence_other_user_warns():
    """其它用户名下有 gaussdb/cm 进程 → 仲裁复用/多实例告警"""
    from utils.residue import check_residual_state
    ps_out = "old_vastbase                  gaussdb\nold_vastbase                  cm_agent\n"
    ssh = _residue_ssh([], ps_out=ps_out)
    logger = MagicMock()
    check_residual_state(ssh, _RESIDUE_CFG, logger)
    warns = "\n".join(str(c.args[0]) for c in logger.warning.call_args_list)
    assert "old_vastbase" in warns
    assert "仲裁复用" in warns or "多实例" in warns


def test_b10_coexistence_own_user_silent():
    """本用户进程（正常安装残留/复装）不触发共存告警"""
    from utils.residue import check_residual_state
    ps_out = "vastbase3                     gaussdb\n"
    ssh = _residue_ssh([], ps_out=ps_out)
    logger = MagicMock()
    check_residual_state(ssh, _RESIDUE_CFG, logger)
    logger.warning.assert_not_called()


def test_b10_main_failure_hook_wired():
    """main.py 失败分支已挂 generate_residue_report（源码静态钉——import 链在位）"""
    import io, os
    main_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py"
    )
    with io.open(main_path, "r", encoding="utf-8") as f:
        src = f.read()
    assert "from utils.residue import generate_residue_report" in src
    assert "generate_residue_report(ssh, config, project_root, logger)" in src


def test_b10_preinstall_hook_wired():
    """pre_install.py run() 头部已挂 check_residual_state"""
    import io, os
    pi_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "stages", "pre_install.py",
    )
    with io.open(pi_path, "r", encoding="utf-8") as f:
        src = f.read()
    assert "from utils.residue import check_residual_state" in src
    assert "check_residual_state(self.ssh, self.config, self.logger)" in src
