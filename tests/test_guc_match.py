#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GUC 脚本自动匹配测试（2026-09-17，PSU 阈值方案）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.guc_match import parse_package, resolve_family, match_guc_script, describe_match

P = "Vastbase-G100-{pkg}-Linux-x86_64-no_mot-202601010000.tar.gz"


def test_parse_package():
    assert parse_package(P.format(pkg="3.0_Build8_28146")) == ("308", 28146)
    assert parse_package(P.format(pkg="3.0_Build9_31338")) == ("309", 31338)
    assert parse_package(P.format(pkg="2.2_Build19_29407")) == ("2219", 29407)
    assert parse_package(P.format(pkg="2.2_Build15_31056")) == ("2215", 31056)
    assert parse_package(P.format(pkg="2.2_Build10_32294")) == ("2210", 32294)
    assert parse_package("random.tar.gz") == (None, None)


def test_2219_psu_threshold():
    """2219: build<=29407(PSU0~4)→308 系；>29407(PSU5~7)→309 系"""
    assert resolve_family("2219", 24875) == "308"  # PSU0
    assert resolve_family("2219", 29407) == "308"  # PSU4（分界含）
    assert resolve_family("2219", 30156) == "309"  # PSU5
    assert resolve_family("2219", 32736) == "309"  # PSU7
    assert resolve_family("2219", 99999) == "309"  # 未来 PSU8+


def test_match_by_mode():
    assert match_guc_script(P.format(pkg="3.0_Build8_28146"), "1dn") == "config/vb_guc_conf_308_single.sh"
    assert match_guc_script(P.format(pkg="3.0_Build9_31338"), "3cm2dn") == "config/vb_guc_conf_309_cluster.sh"
    # 2cm2dn 优先专属变体（2215/309 有文档；308 无则回退 cluster）
    assert match_guc_script(P.format(pkg="309" and "2.2_Build19_31338"), "2cm2dn") == "config/vb_guc_conf_309_2cm2dn.sh"
    assert match_guc_script(P.format(pkg="2.2_Build19_31338"), "2cm2dn") == "config/vb_guc_conf_309_2cm2dn.sh"
    assert match_guc_script(P.format(pkg="3.0_Build8_28146"), "2cm2dn") == "config/vb_guc_conf_308_cluster.sh"
    # 2210/2215
    assert match_guc_script(P.format(pkg="2.2_Build10_32294"), "1dn") == "config/vb_guc_conf_2210_single.sh"
    assert match_guc_script(P.format(pkg="2.2_Build15_31056"), "2cm2dn") == "config/vb_guc_conf_2215_2cm2dn.sh"
    # 未知包
    assert match_guc_script("Vastbase-unknown.tar.gz", "1dn") is None


def test_describe_match():
    d = describe_match(P.format(pkg="2.2_Build19_29407"))
    assert "PSU4" in d and "308" in d
    d = describe_match(P.format(pkg="2.2_Build19_31338"))
    assert "PSU6" in d and "309" in d


def test_web_auto_resolution():
    """web_app: gucConf=auto → 按包自动匹配（端到端）"""
    import json
    import importlib
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install", method="POST",
        data={
            "mode": "1cm1dn",
            "machines": json.dumps([
                {"ip": "10.0.0.1", "port": "22", "rootPassword": "x", "hostname": "n1",
                 "changeHostname": True},
            ]),
            "username": "vastbase", "dbPassword": "P", "compatibility": "PostgreSQL",
            "dataDir": "/data",
            "gucConf": "auto",
            "dbPackageName": P.format(pkg="2.2_Build19_31338"),
        },
    ):
        config = web_app.build_runtime_config(save_uploads=False)
    assert config["GUC_CONF"] == "config/vb_guc_conf_309_single.sh", config["GUC_CONF"]
    assert "PSU" in config.get("_GUC_AUTO_MATCHED", "")
