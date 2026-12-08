from io import BytesIO

from web_app import app, parse_cpu_online, parse_memory_gb


def test_index_contains_machine_rendering_hooks():
    response = app.test_client().get("/")

    assert response.status_code == 200
    html = response.data.decode("utf-8")
    assert 'id="machineGrid"' in html
    assert 'id="machineTemplate"' in html
    assert 'class="machine-card' in html
    assert "webui.js" in html


def test_backup_compress_algorithm_is_single_choice():
    response = app.test_client().get("/")

    assert response.status_code == 200
    html = response.data.decode("utf-8")
    assert 'type="radio" name="backupCompress"' in html
    assert 'type="checkbox" name="backupCompress"' not in html


def test_config_download_uses_packages_filename_for_upload_paths():
    data = {
        "mode": "1dn",
        "machines": '[{"ip":"192.0.2.10","port":"22","rootPassword":"secret"}]',
        "username": "vastbase",
        "groupname": "vastbase",
        "dbPassword": "secret",
        "compatibility": "Oracle",
    }
    upload = {
        "dbPackage": ("Vastbase-G100.tar.gz", b"fake"),
        "hasPackage": ("HAS-G100.tar.gz", b"fake"),
        "licenseFile": ("license.dat", b"fake"),
    }
    payload = {
        **data,
        **{
            key: (BytesIO(content), filename)
            for key, (filename, content) in upload.items()
        },
    }

    response = app.test_client().post(
        "/api/config/download",
        data=payload,
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert "attachment; filename=install_config.json" in response.headers["Content-Disposition"]
    config = response.get_json()
    assert config["PACKAGE_NORMAL"] == "packages/Vastbase-G100.tar.gz"
    assert config["PACKAGE_HAS"] == "packages/HAS-G100.tar.gz"
    # v2.0.13（12-08）：license 记忆名仅在文件真实在 packages/ 时引用——
    # 下载的配置不再含附件名拼的死路径（安装侧提示 将使用临时许可证）。
    # 安装包字段保留拼名（GUC 自动匹配按文件名解析版本的用途不受影响）。
    assert config.get("LICENSE_FILE", "") == ""


def test_resource_parsers_handle_online_cpu_and_meminfo():
    assert parse_cpu_online("0-15") == 16
    assert parse_cpu_online("0-3,8,10-11") == 7
    assert parse_cpu_online("4") == 1
    assert parse_memory_gb("MemTotal:       32878656 kB\n") == 31


def test_index_has_guc_editor_button():
    response = app.test_client().get("/")
    html = response.data.decode("utf-8")
    assert 'href="/guc-editor' in html or 'id="gucEditorBtn"' in html


def test_config_download_preserves_hostname_slots_for_partial_changes():
    payload = {
        "mode": "2cm2dn",
        "machines": (
            '[{"ip":"192.0.2.10","port":"22","rootPassword":"a","hostname":"node1","changeHostname":true},'
            '{"ip":"192.0.2.11","port":"22","rootPassword":"a","hostname":"node2","changeHostname":false}]'
        ),
        "username": "vastbase",
        "groupname": "vastbase",
        "dbPassword": "secret",
        "compatibility": "PostgreSQL",
    }

    response = app.test_client().post(
        "/api/config/download",
        data=payload,
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    config = response.get_json()
    assert config["NODE_NAMES"] == ["node1", ""]


def test_config_download_preserves_multi_nic_slots_for_all_nodes():
    payload = {
        "mode": "2cm2dn",
        "machines": (
            '[{"ip":"192.0.2.10","port":"22","rootPassword":"a","multiNic":true,"serviceIp":"10.0.0.10","internalIp":"172.16.0.10"},'
            '{"ip":"192.0.2.11","port":"22","rootPassword":"a","multiNic":true,"serviceIp":"","internalIp":""}]'
        ),
        "username": "vastbase",
        "groupname": "vastbase",
        "dbPassword": "secret",
        "compatibility": "PostgreSQL",
    }

    response = app.test_client().post(
        "/api/config/download",
        data=payload,
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    config = response.get_json()
    assert config["SSH_IP_LIST"] == ["10.0.0.10", ""]
    assert config["DATA_LISTEN_IPS"] == ["172.16.0.10", ""]
