# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from utils.guc_parser import parse_guc_script


def test_parse_vb_guc_command():
    text = 'function WAL(){\n    vb_guc set -I all -N all -c "wal_level=hot_standby"\n}'
    items = parse_guc_script(text)
    assert len(items) == 1
    it = items[0]
    assert it["group"] == "WAL"
    assert it["tool"] == "vb_guc"
    assert it["prefix"] == "-I all -N all"
    assert it["flag"] == "c"
    assert it["key"] == "wal_level"
    assert it["sep"] == "="
    assert it["value"] == "hot_standby"
    assert it["is_hba"] is False


def test_parse_reverse_prefix_order():
    text = '    vb_guc set -N all -I all -c "archive_mode=on"'
    it = parse_guc_script(text)[0]
    assert it["prefix"] == "-N all -I all"
    assert it["key"] == "archive_mode"


def test_parse_sep_with_spaces():
    text = '    vb_guc set -I all -N all -c "listen_addresses = \'*\'"'
    it = parse_guc_script(text)[0]
    assert it["key"] == "listen_addresses"
    assert it["sep"] == " = "
    assert it["value"] == "'*'"


def test_parse_pg_hba():
    text = '    gs_guc set -I all -N all -h "host all all 0.0.0.0/0 sha256"'
    it = parse_guc_script(text)[0]
    assert it["tool"] == "gs_guc"
    assert it["flag"] == "h"
    assert it["is_hba"] is True
    assert it["key"] == "pg_hba"
    assert it["value"] == "host all all 0.0.0.0/0 sha256"


def test_parse_groups_items_by_function():
    text = (
        "function SecureAccess(){\n"
        '    vb_guc set -I all -N all -c "session_timeout=0"\n'
        "}\n"
        "function WAL(){\n"
        '    vb_guc set -I all -N all -c "wal_level=hot_standby"\n'
        "}"
    )
    items = parse_guc_script(text)
    assert [i["group"] for i in items] == ["SecureAccess", "WAL"]


# --- Task 2: render_guc_script ---
from utils.guc_parser import render_guc_script


def test_render_single_cmd():
    items = [{
        "group": "WAL", "indent": "    ", "tool": "vb_guc",
        "prefix": "-I all -N all", "flag": "c",
        "key": "wal_level", "sep": "=", "value": "hot_standby",
        "is_hba": False,
    }]
    assert render_guc_script(items) == (
        '    vb_guc set -I all -N all -c "wal_level=hot_standby"'
    )


def test_render_pg_hba():
    items = [{
        "group": "SecureAccess", "indent": "    ", "tool": "gs_guc",
        "prefix": "-I all -N all", "flag": "h",
        "key": "pg_hba", "sep": "", "value": "host all all 0.0.0.0/0 sha256",
        "is_hba": True,
    }]
    assert render_guc_script(items) == (
        '    gs_guc set -I all -N all -h "host all all 0.0.0.0/0 sha256"'
    )


# --- Task 3: parse_script_full / render_full_script roundtrip ---
from utils.guc_parser import parse_script_full, render_full_script

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = [
    "config/vb_guc_conf.sh",
    "config/vb_guc_conf_2215.sh",
    "config/vb_guc_conf_308.sh",
    "config/vb_guc_conf_309.sh",
]


def test_roundtrip_all_scripts():
    for rel in SCRIPTS:
        path = os.path.join(PROJECT_ROOT, rel.replace("/", os.sep))
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            original = f.read()
        doc = parse_script_full(original)
        rebuilt = render_full_script(doc)
        assert rebuilt == original, "往返不一致: {}".format(rel)
