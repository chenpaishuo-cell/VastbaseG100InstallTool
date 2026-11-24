#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WDR 性能快照选项测试（v2.0.12，2026-11-24）。

标准化脚本基线 enable_wdr_snapshot=off（官方文档[高危]提示磁盘膨胀/
内存耗尽）；验收需要开启 → WebUI 主页独立选项默认勾选=on，装后由
post_install 在标准化参数之上叠加（配置键 WDR_SNAPSHOT）。
CLI 缺省（无键）= 保持标准化基线 off。
"""
import sys
import os
import json
import importlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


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


def _build(**extra):
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install", method="POST", data=_form_data(**extra),
    ):
        return web_app.build_runtime_config(save_uploads=False)


def test_wdr_checked_maps_on():
    """主页勾选（默认勾选形态）→ WDR_SNAPSHOT=1"""
    config = _build(wdrSnapshot="1")
    assert config["WDR_SNAPSHOT"] == "1"


def test_wdr_unchecked_maps_off():
    """未勾选 → WDR_SNAPSHOT=0（保持标准化基线 off）"""
    config = _build()
    assert config["WDR_SNAPSHOT"] == "0"


def test_wdr_2210_cluster_script_md5_and_off():
    """2210_cluster 脚本：WDR 基线 off + pg_hba md5（老文档形态）"""
    conf_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config')
    with open(os.path.join(conf_dir, 'vb_guc_conf_2210_cluster.sh'), encoding='utf-8') as f:
        c = f.read()
    assert '"enable_wdr_snapshot=off"' in c
    assert 'host all all 0.0.0.0/0 md5' in c
    assert 'gs_guc set -N all -I all -c' in c
