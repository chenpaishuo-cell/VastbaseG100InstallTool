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
