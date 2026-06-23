import sys
import os
import json
import importlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_ssh_ports_list_in_config():
    """web_app build_runtime_config 产出 SSH_PORTS 列表"""
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install",
        method="POST",
        data={
            "mode": "2cm2dn",
            "machines": json.dumps([
                {"ip": "10.0.0.1", "port": "42322", "rootPassword": "x", "hostname": "n1",
                 "changeHostname": True, "multiNic": True, "serviceIp": "wan1",
                 "internalIp": "10.0.0.1"},
                {"ip": "10.0.0.2", "port": "42422", "rootPassword": "x", "hostname": "n2",
                 "changeHostname": True, "multiNic": True, "serviceIp": "wan2",
                 "internalIp": "10.0.0.2"},
            ]),
            "username": "vastbase",
            "dbPassword": "P",
            "compatibility": "PostgreSQL",
            "dataDir": "/data",
            "internalSshPort": "4422",
        },
    ):
        config = web_app.build_runtime_config(save_uploads=False)
        assert config["SSH_PORTS"] == ["42322", "42422"], "SSH_PORTS 应为端口列表"
        assert config["SSH_INTERNAL_PORT"] == "4422", "SSH_INTERNAL_PORT 应读取表单"


def test_ssh_internal_port_defaults_to_external():
    """不填内部SSH端口时，默认=外部端口"""
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install",
        method="POST",
        data={
            "mode": "1dn",
            "machines": json.dumps([
                {"ip": "10.0.0.1", "port": "22", "rootPassword": "x", "hostname": "n1",
                 "changeHostname": True, "multiNic": False},
            ]),
            "username": "vastbase",
            "dbPassword": "P",
            "compatibility": "PostgreSQL",
            "dataDir": "/data",
        },
    ):
        config = web_app.build_runtime_config(save_uploads=False)
        assert config["SSH_PORTS"] == ["22"], "SSH_PORTS 应为列表"
        assert config["SSH_INTERNAL_PORT"] == "22", "不填内部端口时默认=外部端口"


def test_xml_multinic_uses_internal_ip_and_port():
    """多网卡XML：sshIp1=内网IP（不是serviceIp外网）、sshPort=内网端口、所有节点都有sshPort"""
    from utils.xml_generator import generate_xml
    config = {
        "CLUSTER_IP": ["wan1.example", "wan2.example"],
        "NODE_NAMES": ["n1", "n2"],
        "MODE": "2cm2dn",
        "DATA_DIR": "/data",
        "HOME_SITE": "/home/vastbase/vasthome",
        "TOOL_SITE": "/home/vastbase/tool",
        "BACKUP_DIR": "/backup",
        "HAS_SITE": "/home/vastbase/has",
        "SSH_IP_LIST": ["wan1.example", "wan2.example"],
        "DATA_LISTEN_IPS": ["10.0.0.1", "10.0.0.2"],
        "SSH_PORT": "42322",
        "SSH_INTERNAL_PORT": "4422",
    }
    xml = generate_xml(config, "2cm2dn")
    assert "10.0.0.1" in xml, "sshIp1 应含内网IP"
    assert 'sshIp1" value="wan1' not in xml, "sshIp1 不应用外网映射地址"
    assert 'sshPort" value="4422"' in xml, "sshPort 应为内网端口"
    assert 'sshPort" value="42322"' not in xml, "sshPort 不应用外网端口"
    assert xml.count('sshPort') >= 2, "至少2个节点都应有sshPort"


def test_xml_single_nic_unchanged():
    """单网卡XML：不设sshIp1/sshPort（行为不变）"""
    from utils.xml_generator import generate_xml
    config = {
        "CLUSTER_IP": ["192.168.1.1"],
        "NODE_NAMES": ["n1"],
        "MODE": "1dn",
        "DATA_DIR": "/data",
        "HOME_SITE": "/home/vastbase/vasthome",
        "TOOL_SITE": "/home/vastbase/tool",
        "BACKUP_DIR": "/backup",
        "HAS_SITE": "/home/vastbase/has",
    }
    xml = generate_xml(config, "1dn")
    assert "sshIp1" not in xml, "单网卡不应有sshIp1"
