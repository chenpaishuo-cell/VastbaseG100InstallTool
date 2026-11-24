#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CM 拓扑配置测试（2026-09-11 cm_ctl 缺失修复，2026-09-14 门槛放宽）：
- 2cm2dn：始终配 cm_server 全套（源码 ≥2 节点合法，此前误判 ≥3 被错杀）
- 1cm1dn + HAS ≥3.5.2：配 cm_server（单节点豁免自 3.5.2 起，源码实测）
- 1cm1dn + HAS 3.5.1 及更早：只配 cmDir（GAUSS-51236 硬限制）
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.xml_generator import generate_xml


def _cfg(**kw):
    base = {
        'HOME_SITE': '/home/vastbase/vasthome', 'DATA_DIR': '/data', 'BACKUP_DIR': '/backup',
        'TOOL_SITE': '/home/vastbase/tool', 'HAS_SITE': '/home/vastbase/has', 'PGPORT': '5432',
        'VIP': '', 'SSH_PORT': '', 'SSH_IP_LIST': [], 'DATA_LISTEN_IPS': [],
        'PACKAGE_HAS': 'packages/HAS-G100-3.5.1_6112-Linux-x86_64.tar.gz',
    }
    base.update(kw)
    return base


def test_2cm2dn_has_cm_server_regardless_of_has_version():
    """2cm2dn：3.5.1 与 3.6.1 都应配 cm_server（≥2 节点 + 2 CM 合法）"""
    for has_pkg in ('HAS-G100-3.5.1_6112-x.tar.gz', 'HAS-G100-3.6.1_7298-x.tar.gz'):
        xml = generate_xml(_cfg(
            PACKAGE_HAS=f'packages/{has_pkg}',
            CLUSTER_IP=['192.168.100.1', '192.168.100.2'],
            NODE_NAMES=['vdb1', 'vdb2'], VIP='10.0.10.4',
        ), '2cm2dn')
        assert 'cmsNum' in xml, f'{has_pkg}: 2cm2dn 应有 cmsNum'
        assert 'cmServerRelation' in xml and 'vdb1,vdb2' in xml, f'{has_pkg}: Relation 应含两节点'
        assert 'cmServerPortStandby' in xml, f'{has_pkg}: standby 应有 PortStandby'


def test_1cm1dn_has36_gets_full_cm():
    """1cm1dn + HAS 3.6.1：单节点豁免 → cm_server 全套（cm_ctl 可用）"""
    xml = generate_xml(_cfg(
        PACKAGE_HAS='packages/HAS-G100-3.6.1_7298-Linux-x86_64.tar.gz',
        CLUSTER_IP=['192.168.100.1'], NODE_NAMES=['vdb1'],
    ), '1cm1dn')
    assert 'cmsNum' in xml, 'HAS 3.6 的 1cm1dn 应配 cmsNum'
    assert 'cmServerRelation' in xml and 'vdb1' in xml
    assert 'cmServerListenIp1' in xml and '192.168.100.1' in xml
    assert 'cmDir' in xml


def test_1cm1dn_has352_gets_full_cm():
    """1cm1dn + HAS 3.5.2：单节点豁免自 3.5.2 起（源码实测）→ cm_server 全套"""
    xml = generate_xml(_cfg(
        PACKAGE_HAS='packages/HAS-G100-3.5.2_6866-Linux-x86_64.tar.gz',
        CLUSTER_IP=['192.168.100.1'], NODE_NAMES=['vdb1'],
    ), '1cm1dn')
    assert 'cmsNum' in xml, 'HAS 3.5.2 的 1cm1dn 应配 cmsNum（豁免门槛 ≥3.5.2）'
    assert 'cmServerRelation' in xml and 'vdb1' in xml
    assert 'cmDir' in xml


def test_1cm1dn_has351_cmserver_forbidden():
    """1cm1dn + HAS 3.5.1：GAUSS-51236 硬限制（3.5.1 源码无豁免）→ 只配 cmDir"""
    xml = generate_xml(_cfg(
        PACKAGE_HAS='packages/HAS-G100-3.5.1_6112-Linux-x86_64.tar.gz',
        CLUSTER_IP=['192.168.100.1'], NODE_NAMES=['vdb1'],
    ), '1cm1dn')
    assert 'cmDir' in xml, '1cm1dn 应有 cmDir（cm_agent 部署点）'
    assert 'cmsNum' not in xml and 'cmServer' not in xml, 'HAS 3.5.1 单节点不应配 cm_server（51236）'


def test_1cm1dn_no_has_pkg_defaults_conservative():
    """1cm1dn + 未识别 HAS 包：保守按 3.5 处理（只 cmDir，不会 51236）"""
    xml = generate_xml(_cfg(
        PACKAGE_HAS='',
        CLUSTER_IP=['192.168.100.1'], NODE_NAMES=['vdb1'],
    ), '1cm1dn')
    assert 'cmDir' in xml and 'cmsNum' not in xml


def test_3cm_topology_unchanged():
    """3cm2dn/3cm3dn：行为不变（cm_server 全套 + 各节点 cmDir）"""
    xml = generate_xml(_cfg(
        PACKAGE_HAS='packages/HAS-G100-3.5.1_6112.tar.gz',
        CLUSTER_IP=['.1', '.2', '.3'], NODE_NAMES=['vdb1', 'vdb2', 'vdb3'],
    ), '3cm2dn')
    assert 'cmServerRelation' in xml and xml.count('cmDir') == 3


def test_1cm1dn_two_segment_has36_gets_full_cm():
    """2026-10-22 实报（HAS-G100-3.6_7182）：两段版本号此前匹配不上三段正则，
    被误判为老 HAS → 1cm1dn XML 丢 cm_server 全套。两段按补丁号 0 处理：
    3.6 → (3,6,0) ≥ (3,5,2) → 配 cm_server 全套"""
    xml = generate_xml(_cfg(
        PACKAGE_HAS='/data/soft/HAS-G100-3.6_7182-Linux-x86_64-202601231001_release.tar.gz',
        CLUSTER_IP=['192.168.100.1'], NODE_NAMES=['vdb1'],
    ), '1cm1dn')
    assert 'cmsNum' in xml, 'HAS 3.6_7182 的 1cm1dn 应配 cmsNum（两段=补丁号0）'
    assert 'cmServerPortBase' in xml and 'cmServerRelation' in xml
    assert 'cmDir' in xml


def test_1cm1dn_two_segment_has35_still_no_cm():
    """两段 3.5 → (3,5,0) < (3,5,2)：只配 cmDir（两段放行不能误放老版本）"""
    xml = generate_xml(_cfg(
        PACKAGE_HAS='/data/soft/HAS-G100-3.5_6800-Linux-x86_64.tar.gz',
        CLUSTER_IP=['192.168.100.1'], NODE_NAMES=['vdb1'],
    ), '1cm1dn')
    assert 'cmDir' in xml and 'cmsNum' not in xml, '两段 3.5 仍应走只配 cmDir 分支'
