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
    assert config["LICENSE_FILE"] == "packages/license.dat"


def test_resource_parsers_handle_online_cpu_and_meminfo():
    assert parse_cpu_online("0-15") == 16
    assert parse_cpu_online("0-3,8,10-11") == 7
    assert parse_cpu_online("4") == 1
    assert parse_memory_gb("MemTotal:       32878656 kB\n") == 31
