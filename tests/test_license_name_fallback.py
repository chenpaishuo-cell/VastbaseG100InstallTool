"""license 名字 fallback 修复回归（2026-12-08 用户实锤报障）

场景：本轮未上传 license，但表单隐藏域 licenseFileName 记着上次会话选择的
文件名（浏览器 file input 不回传已选文件，draft 只恢复名字）→ 旧实现凭名字
拼 packages/<名> 死路径 → 安装时报"本地许可证文件不存在: packages/xxx"，
别扭且误导（用户以为要失败，实际会走临时许可）。

修复语义：记忆名字仅在文件确实被手工放进 packages/ 时才引用；否则当作
未配置 → 安装侧提示"未配置许可证文件，将使用临时许可证"。
真上传任意名字的文件不受影响（save_upload 存 packages/uploads/<uuid>/<原名>）。
"""
import importlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _form_data(**extra):
    base = {
        "mode": "1dn",
        "machines": json.dumps([
            {"ip": "10.0.0.1", "port": "22", "rootPassword": "x",
             "hostname": "n1", "changeHostname": True},
        ]),
        "username": "vastbase",
        "dbPassword": "P",
        "compatibility": "PostgreSQL",
        "dataDir": "/data",
    }
    base.update(extra)
    return base


def _config_with(extra):
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context("/api/install", method="POST",
                                          data=_form_data(**extra)):
        return web_app.build_runtime_config(save_uploads=False)


def test_no_upload_with_stale_name_means_unconfigured():
    """未上传 + 隐藏域记着旧名字（packages/ 里无此文件）→ 不配置 LICENSE_FILE"""
    cfg = _config_with({"licenseFileName": "Vastbase_G100_license"})
    assert cfg.get("LICENSE_FILE", "") == "", cfg.get("LICENSE_FILE")


def test_saved_name_referenced_only_when_file_exists(tmp_path, monkeypatch):
    """packages/ 里确有同名文件（用户手工放置）→ 引用该路径"""
    import web_app
    importlib.reload(web_app)
    lic = tmp_path / "packages" / "my_custom_license.bin"
    lic.parent.mkdir(parents=True)
    lic.write_bytes(b"LIC")
    monkeypatch.setattr(web_app, "BASE_DIR", tmp_path)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
            "/api/install", method="POST",
            data=_form_data(licenseFileName="my_custom_license.bin")):
        cfg = web_app.build_runtime_config(save_uploads=False)
    assert cfg.get("LICENSE_FILE") == "packages/my_custom_license.bin"


def test_db_saved_name_still_feeds_guc_match():
    """安装包记忆名不受收紧影响（GUC 自动匹配按文件名解析版本号）"""
    cfg = _config_with({"dbPackageName": "Vastbase-G100-2.2_Build19_31338-Linux-x86_64.tar.gz"})
    assert cfg.get("PACKAGE_NORMAL", "").endswith("Vastbase-G100-2.2_Build19_31338-Linux-x86_64.tar.gz")


def test_any_uploaded_filename_works(tmp_path, monkeypatch):
    """真上传任意名字 → save_upload 落 packages/uploads/<uuid>/<原名> 并被引用"""
    import io
    from pathlib import Path
    from werkzeug.datastructures import MultiDict
    import web_app
    importlib.reload(web_app)
    # BASE_DIR 与 import 时派生的 UPLOAD_DIR 都要指到 tmp（否则误写真工程）
    monkeypatch.setattr(web_app, "BASE_DIR", tmp_path)
    monkeypatch.setattr(web_app, "UPLOAD_DIR", tmp_path / "packages" / "uploads")
    web_app.app.config["TESTING"] = True
    form = MultiDict()
    for k, v in _form_data().items():
        form.add(k, v)
    form.add("licenseFile", (io.BytesIO(b"LIC-XYZ"), "my_custom_auth.lic"))
    with web_app.app.test_request_context("/api/install", method="POST", data=form):
        cfg = web_app.build_runtime_config(save_uploads=True)
    lp = cfg.get("LICENSE_FILE", "")
    assert lp.startswith("packages/uploads/") and "my_custom_auth" in lp, lp
    assert (tmp_path / lp).exists()
