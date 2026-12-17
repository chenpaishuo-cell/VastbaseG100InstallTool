#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.0.1（T5）：内置参数脚本更新时间标注回归。

- config/guc_builtin_meta.json ↔ 实际脚本双向对账（发版闸门 scripts/check_guc_meta.py）
- /api/guc-scripts 携带 meta（synced_at/source/stale）
- WebUI 静态钉：选项更新时间标注 + 汇总提示 + 漂移警示
"""
import json
import os
import subprocess
import sys

PROJ_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
META_PATH = os.path.join(PROJ_ROOT, "config", "guc_builtin_meta.json")
CHECKER = os.path.join(PROJ_ROOT, "scripts", "check_guc_meta.py")

EXPECTED_KEYS = {
    "generic",
    "2210_cluster", "2210_single",
    "2215_cluster", "2215_2cm2dn", "2215_single",
    "308_cluster", "308_2cm2dn", "308_single",
    "309_cluster", "309_2cm2dn", "309_single",
    "309_vector_cluster", "309_vector_standalone",
}


def _load_meta():
    with open(META_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def test_meta_covers_all_builtin_scripts():
    """双向：meta 条目集合 == config/vb_guc_conf*.sh 文件集合"""
    meta = _load_meta()
    assert set(meta) == EXPECTED_KEYS, f"差集: {set(meta) ^ EXPECTED_KEYS}"
    for key, entry in meta.items():
        for field in ("file", "sha256", "synced_at", "source"):
            assert entry.get(field), f"{key} 缺 {field}"
        assert os.path.isfile(os.path.join(PROJ_ROOT, entry["file"])), f"{key} 文件不存在"
        assert len(entry["sha256"]) == 64
        assert entry["synced_at"].count("-") == 2  # yyyy-mm-dd


def test_checker_green():
    """发版闸门脚本对当前仓库跑绿（改脚本未重新登记会被此测试与 release.sh 双拦）"""
    rc = subprocess.run([sys.executable, CHECKER], capture_output=True)
    assert rc.returncode == 0, rc.stderr.decode("utf-8", "replace")


def test_checker_catches_drift():
    """漂移路径：指纹函数被换成错值 → 校验必须报非零（防闸门空转）"""
    sys.path.insert(0, os.path.join(PROJ_ROOT, "scripts"))
    import check_guc_meta
    orig = check_guc_meta.sha256_normalized
    check_guc_meta.sha256_normalized = lambda p: "0" * 64
    try:
        assert check_guc_meta.main() == 1
    finally:
        check_guc_meta.sha256_normalized = orig
        assert check_guc_meta.main() == 0


def test_api_guc_scripts_carries_meta():
    import web_app
    client = web_app.app.test_client()
    data = client.get("/api/guc-scripts").get_json()
    assert data["ok"]
    meta = data.get("meta", {})
    assert meta.get("309_cluster", {}).get("synced_at") == "2026-12-16"
    assert meta.get("2215_cluster", {}).get("synced_at") == "2026-12-17"
    assert meta.get("308_cluster", {}).get("synced_at") == "2026-12-17"
    # 当前仓库指纹一致 → 无 stale
    assert not any(v.get("stale") for v in meta.values())


def test_meta_sync_dates_reflect_refresh_history():
    """2215/308 全系=2026-12-17（打包前复核对齐：recovery 4→1、308 补五参数直编块）；
    309 全系=2026-12-16（T6 团队基线）；2210/generic=2026-11-24（v2.0.12，本轮复核无改动）"""
    meta = _load_meta()
    for key in ("2215_cluster", "2215_2cm2dn", "2215_single",
                "308_cluster", "308_single", "308_2cm2dn"):
        assert meta[key]["synced_at"] == "2026-12-17", key
    for key in ("309_cluster", "309_2cm2dn", "309_single",
                "309_vector_cluster", "309_vector_standalone"):
        assert meta[key]["synced_at"] == "2026-12-16", key
    for key in ("2210_cluster", "2210_single", "generic"):
        assert meta[key]["synced_at"] == "2026-11-24", key
    # 向量变体来源标注（WebUI 手动选择的说明依据）
    assert "向量" in meta["309_vector_cluster"]["source"]


def test_static_pins_ui_meta_surface():
    js = open(os.path.join(PROJ_ROOT, "static", "webui.js"), encoding="utf-8").read()
    assert "更新 ${entry.synced_at}" in js          # 选项级更新时间标注
    assert "已改动未登记" in js                       # 漂移警示
    assert "2.2.19 按 PSU 段自动归入" in js            # 2219 映射口径提示
    idx = open(os.path.join(PROJ_ROOT, "templates", "index.html"), encoding="utf-8").read()
    assert 'id="gucBuiltinMeta"' in idx
    rel = open(os.path.join(PROJ_ROOT, "release.sh"), encoding="utf-8").read()
    assert "check_guc_meta.py" in rel                 # 发版闸门挂钩
    # Win 包打包清场白名单必须保留 meta（2026-12-17 实锤：白名单漏 meta →
    # exe 分发丢 guc_builtin_meta.json → WebUI 更新时间/漂移警示静默消失）
    bw = open(os.path.join(PROJ_ROOT, "build-windows.ps1"), encoding="utf-8").read()
    assert '$n -ne "guc_builtin_meta.json"' in bw, \
        "build-windows.ps1 config 清场白名单缺 guc_builtin_meta.json（win 包会丢 meta）"
    # v3.0.1 追加：meta 必须在打包 json 白名单里（漏带=包内更新时间标注空转）
    assert "! -name 'guc_builtin_meta.json'" in rel
