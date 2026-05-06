#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
XML 生成器单元测试
验证各拓扑模式生成的 XML 与 xml_references 目录下的参考文件结构一致
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from utils.xml_generator import generate_xml, parse_topology

REF_DIR = Path(__file__).parent / 'xml_references'


def _base_config(**overrides):
    """基础配置，路径值与参考文件一致"""
    config = {
        'HOME_SITE': '/home/vastbase/vasthome',
        'DATA_DIR': '/data',
        'BACKUP_DIR': '/backup',
        'TOOL_SITE': '/home/vastbase/tool',
        'HAS_SITE': '/home/vastbase/has',
        'PGPORT': '5432',
        'VIP': '',
        'SSH_PORT': '',
        'SSH_IP_LIST': [],
        'CLUSTER_IP': [],
        'NODE_NAMES': [],
        'DATA_LISTEN_IPS': [],
    }
    config.update(overrides)
    return config


def _get_params(element):
    """从元素中提取 PARAM name→value 字典"""
    return {p.get('name'): p.get('value') for p in element.findall('PARAM')}


def _assert_xml_matches(generated_xml, reference_path, label):
    """比较生成的 XML 与参考文件（子集匹配：参考中的 PARAM 必须在生成结果中存在且值一致）"""
    gen_root = ET.fromstring(generated_xml)
    ref_root = ET.parse(reference_path).getroot()

    # CLUSTER
    gen_cluster_params = _get_params(gen_root.find('CLUSTER'))
    ref_cluster_params = _get_params(ref_root.find('CLUSTER'))
    for name, value in ref_cluster_params.items():
        assert gen_cluster_params.get(name) == value, \
            f"{label} CLUSTER PARAM '{name}': expected '{value}', got '{gen_cluster_params.get(name)}'"

    # DEVICEs — 按 sn 匹配
    gen_devices = {d.get('sn'): d for d in gen_root.findall('.//DEVICE')}
    ref_devices = ref_root.findall('.//DEVICE')
    assert len(gen_devices) == len(ref_devices), \
        f"{label}: DEVICE count {len(gen_devices)} != {len(ref_devices)}"

    for ref_dev in ref_devices:
        sn = ref_dev.get('sn')
        assert sn in gen_devices, f"{label}: missing DEVICE sn='{sn}'"
        gen_params = _get_params(gen_devices[sn])
        ref_params = _get_params(ref_dev)
        for name, value in ref_params.items():
            assert gen_params.get(name) == value, \
                f"{label} DEVICE[{sn}] PARAM '{name}': expected '{value}', got '{gen_params.get(name)}'"


# ---------- parse_topology ----------

class TestParseTopology:
    def test_1dn(self):
        assert parse_topology('1dn') == (0, 1)

    def test_1cm1dn(self):
        assert parse_topology('1cm1dn') == (1, 1)

    def test_2cm2dn(self):
        assert parse_topology('2cm2dn') == (2, 2)

    def test_3cm2dn(self):
        assert parse_topology('3cm2dn') == (3, 2)

    def test_3cm3dn(self):
        assert parse_topology('3cm3dn') == (3, 3)


# ---------- generate_xml ----------

class TestGenerateXML:
    def test_1dn(self):
        config = _base_config(
            CLUSTER_IP=['192.168.100.1'],
            NODE_NAMES=['vdb1'],
        )
        xml = generate_xml(config, '1dn')
        _assert_xml_matches(xml, REF_DIR / '1dn.xml', '1dn')

    def test_1cm1dn(self):
        config = _base_config(
            CLUSTER_IP=['192.168.100.1'],
            NODE_NAMES=['vdb1'],
            SSH_PORT='22',
        )
        xml = generate_xml(config, '1cm1dn')
        _assert_xml_matches(xml, REF_DIR / '1cm1dn.xml', '1cm1dn')

    def test_2cm2dn(self):
        config = _base_config(
            CLUSTER_IP=['192.168.100.1', '192.168.100.2'],
            NODE_NAMES=['vdb1', 'vdb2'],
            VIP='10.0.10.4',
            DATA_LISTEN_IPS=['10.0.10.1', '10.0.10.2'],
        )
        xml = generate_xml(config, '2cm2dn')
        _assert_xml_matches(xml, REF_DIR / '2cm2dn.xml', '2cm2dn')

    def test_3cm2dn(self):
        config = _base_config(
            CLUSTER_IP=['192.168.100.1', '192.168.100.2', '192.168.100.3'],
            NODE_NAMES=['vdb1', 'vdb2', 'vdb3'],
            VIP='10.0.10.4',
            SSH_PORT='22',
            DATA_LISTEN_IPS=['10.0.10.1', '10.0.10.2'],
        )
        xml = generate_xml(config, '3cm2dn')
        _assert_xml_matches(xml, REF_DIR / '3cm2dn.xml', '3cm2dn')

    def test_3cm3dn(self):
        config = _base_config(
            CLUSTER_IP=['192.168.100.1', '192.168.100.2', '192.168.100.3'],
            NODE_NAMES=['vdb1', 'vdb2', 'vdb3'],
            VIP='10.0.10.4',
            SSH_PORT='22',
            DATA_LISTEN_IPS=['10.0.10.1', '10.0.10.2', '10.0.10.3'],
        )
        xml = generate_xml(config, '3cm3dn')
        _assert_xml_matches(xml, REF_DIR / '3cm3dn.xml', '3cm3dn')

    def test_3cm3dn_cloud(self):
        config = _base_config(
            CLUSTER_IP=['8.163.57.169', '8.134.67.227', '8.163.23.59'],
            NODE_NAMES=[
                'i-7xvebejb4pj5ysyxfxvu.cn-guangzhou.ecs.internal',
                'i-7xvebejb4pj5ysyxfxvt.cn-guangzhou.ecs.internal',
                'i-7xvebejb4pj5ysyxfxvs.cn-guangzhou.ecs.internal',
            ],
            SSH_PORT='22',
            SSH_IP_LIST=['8.163.57.169', '8.134.67.227', '8.163.23.59'],
            DATA_LISTEN_IPS=['172.29.153.16', '172.29.153.15', '172.29.153.17'],
            CM_SERVER_PORT='15000',
        )
        xml = generate_xml(config, '3cm3dn')
        _assert_xml_matches(xml, REF_DIR / '3cm3dn_cloud.xml', '3cm3dn_cloud')


# ---------- 错误处理 ----------

class TestValidation:
    def test_missing_node_names_raises(self):
        config = _base_config(CLUSTER_IP=['192.168.100.1'])
        with pytest.raises(ValueError, match="NODE_NAMES"):
            generate_xml(config, '1dn')

    def test_ip_count_mismatch_raises(self):
        config = _base_config(
            CLUSTER_IP=['192.168.100.1'],
            NODE_NAMES=['vdb1', 'vdb2'],
        )
        with pytest.raises(ValueError, match="IP"):
            generate_xml(config, '2cm2dn')

    def test_hostname_count_mismatch_raises(self):
        config = _base_config(
            CLUSTER_IP=['192.168.100.1', '192.168.100.2'],
            NODE_NAMES=['vdb1'],
        )
        with pytest.raises(ValueError, match="hostname"):
            generate_xml(config, '2cm2dn')
