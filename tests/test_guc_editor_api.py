# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import web_app
from web_app import app


def test_get_guc_editor_returns_groups():
    client = app.test_client()
    resp = client.get("/api/guc-editor?script=config/vb_guc_conf.sh")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["base"] == "config/vb_guc_conf.sh"
    groups = data["groups"]
    names = [g["name"] for g in groups]
    assert "SecureAccess" in names and "WAL" in names
    # session_timeout 在 SecureAccess
    sa = next(g for g in groups if g["name"] == "SecureAccess")
    keys = [it["key"] for it in sa["items"]]
    assert "session_timeout" in keys


def test_get_guc_editor_rejects_path_traversal():
    client = app.test_client()
    resp = client.get("/api/guc-editor?script=../../etc/passwd")
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False


def test_save_new_script(tmp_path, monkeypatch):
    # 重定向 BASE_DIR 到临时目录，避免污染真 config/
    monkeypatch.setattr(web_app, "BASE_DIR", tmp_path)
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "vb_guc_conf.sh").write_text(
        'function SecureAccess(){\n'
        '    vb_guc set -I all -N all -c "session_timeout=0"\n'
        '}\n', encoding="utf-8")

    client = app.test_client()
    resp = client.post("/api/guc-editor/save", json={
        "base_script": "config/vb_guc_conf.sh",
        "new_name": "clientA",
        "items": [
            {"key": "session_timeout", "value": "60", "is_hba": False},
        ],
    })
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["script_path"] == "config/vb_guc_conf_clientA.sh"
    new_text = (tmp_path / "config" / "vb_guc_conf_clientA.sh").read_text("utf-8")
    assert 'session_timeout=60' in new_text
    assert 'session_timeout=0' not in new_text


def test_save_rejects_bad_name():
    client = app.test_client()
    resp = client.post("/api/guc-editor/save", json={
        "base_script": "config/vb_guc_conf.sh",
        "new_name": "../evil",
        "items": [],
    })
    assert resp.status_code == 400


def test_guc_editor_page_renders():
    client = app.test_client()
    resp = client.get("/guc-editor?script=config/vb_guc_conf.sh")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "标准化参数编辑" in html
    assert "guc-editor-app" in html  # 容器 hook
    # v2.0.11：新增参数按钮 hook
    assert "添加参数" in html


def _setup_tmp_base(tmp_path):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "vb_guc_conf.sh").write_text(
        'function SecureAccess(){\n'
        '    vb_guc set -I all -N all -c "session_timeout=0"\n'
        '    vb_guc set -I all -N all -c "password_effect_time=36500"\n'
        '}\n'
        '\n'
        'function Memory(){\n'
        '    vb_guc set -I all -N all -c "work_mem=64MB"\n'
        '}\n', encoding="utf-8")
    return cfg_dir


def test_save_with_new_param_inserts_into_group(tmp_path, monkeypatch):
    """v2.0.11：新增参数按所属分组插入组内最后一条命令之后，且渲染结果可再解析。"""
    monkeypatch.setattr(web_app, "BASE_DIR", tmp_path)
    _setup_tmp_base(tmp_path)

    client = app.test_client()
    resp = client.post("/api/guc-editor/save", json={
        "base_script": "config/vb_guc_conf.sh",
        "new_name": "addone",
        "items": [
            {"key": "session_timeout", "value": "30min", "is_hba": False},
            {"key": "enable_audit", "value": "off", "is_hba": False,
             "is_new": True, "group": "SecureAccess"},
            {"key": "my_cache_size", "value": "1GB", "is_hba": False,
             "is_new": True, "group": "Memory"},
        ],
    })
    assert resp.status_code == 200, resp.get_json()
    new_text = (tmp_path / "config" / "vb_guc_conf_addone.sh").read_text("utf-8")

    # enable_audit 落在 SecureAccess 组内（password_effect_time 之后、} 之前）
    sa_block = new_text.split("function Memory(){")[0]
    assert 'enable_audit=off' in sa_block
    assert sa_block.index('password_effect_time=36500') < sa_block.index('enable_audit=off')
    # my_cache_size 落在 Memory 组内
    mem_block = new_text.split("function Memory(){")[1]
    assert 'my_cache_size=1GB' in mem_block
    # 前缀/缩进继承组内既有命令
    assert '    vb_guc set -I all -N all -c "enable_audit=off"' in new_text
    # 往返：渲染结果可被完整再解析，且新增参数在内
    from utils.guc_parser import parse_script_full
    doc = parse_script_full(new_text)
    keys = [ln["key"] for ln in doc if ln["type"] == "cmd"]
    assert "enable_audit" in keys and "my_cache_size" in keys


def test_save_rejects_bad_new_param_name(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "BASE_DIR", tmp_path)
    _setup_tmp_base(tmp_path)
    client = app.test_client()
    resp = client.post("/api/guc-editor/save", json={
        "base_script": "config/vb_guc_conf.sh",
        "new_name": "bad1",
        "items": [{"key": "evil;rm -rf /", "value": "x", "is_hba": False,
                   "is_new": True, "group": "Memory"}],
    })
    assert resp.status_code == 400


def test_save_rejects_quoted_new_param_value(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "BASE_DIR", tmp_path)
    _setup_tmp_base(tmp_path)
    client = app.test_client()
    resp = client.post("/api/guc-editor/save", json={
        "base_script": "config/vb_guc_conf.sh",
        "new_name": "bad2",
        "items": [{"key": "k1", "value": 'v"2', "is_hba": False,
                   "is_new": True, "group": "Memory"}],
    })
    assert resp.status_code == 400


def test_save_rejects_duplicate_new_param(tmp_path, monkeypatch):
    """新增参数与基础脚本已有参数重名 → 拒绝（应改原行而不是新增）。"""
    monkeypatch.setattr(web_app, "BASE_DIR", tmp_path)
    _setup_tmp_base(tmp_path)
    client = app.test_client()
    resp = client.post("/api/guc-editor/save", json={
        "base_script": "config/vb_guc_conf.sh",
        "new_name": "dup1",
        "items": [{"key": "work_mem", "value": "128MB", "is_hba": False,
                   "is_new": True, "group": "Memory"}],
    })
    assert resp.status_code == 400
