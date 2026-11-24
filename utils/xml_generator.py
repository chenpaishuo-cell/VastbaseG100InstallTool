#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
XML 配置文件生成器
根据 CM/DN 拓扑自动生成 Vastbase 集群 XML 配置
"""

import os
import re as _re
import xml.etree.ElementTree as ET
from xml.dom.minidom import parseString
from typing import Tuple


def parse_topology(mode: str) -> Tuple[int, int]:
    """
    解析拓扑模式字符串

    Args:
        mode: 拓扑模式，如 '1dn', '1cm1dn', '3cm2dn'；'uninstall' 等非拓扑模式返回 (0,0)

    Returns:
        (cm_count, dn_count)
    """
    # 非拓扑模式（如 uninstall）不参与解析，返回 (0,0) 避免后续 int() 报错
    if 'dn' not in mode:
        return 0, 0
    if 'cm' not in mode:
        return 0, int(mode.replace('dn', ''))
    cm_str, dn_str = mode.split('cm')
    return int(cm_str), int(dn_str.replace('dn', ''))


def _param(parent: ET.Element, name: str, value: str):
    """添加 PARAM 子元素"""
    ET.SubElement(parent, 'PARAM', {'name': name, 'value': value})


def generate_xml(config: dict, mode: str) -> str:
    """
    根据拓扑模式生成集群 XML 配置

    Args:
        config: 配置字典，支持 DATA_LISTEN_IPS（可选）指定数据监听 IP
        mode: 拓扑模式，如 '1dn', '1cm1dn', '3cm2dn'

    Returns:
        XML 字符串
    """
    cm_count, dn_count = parse_topology(mode)
    node_count = max(cm_count, dn_count)

    if node_count == 0:
        raise ValueError(f"无效的拓扑模式: {mode}")

    # HAS 版本检测（决定 1cm1dn 单节点能否配 cm_server）：
    # __check_cms_config 的"单节点+1 cm_server"豁免（cmscount==1 && nodes==1 → return）
    # 从 HAS 3.5.2 开始加入（3.5.1 源码无此豁免仍报 GAUSS-51236；3.5.2/3.6.1 均实测有）。
    # 2026-10-22 修正：补丁段改为可选——HAS 版本号有两段形态（如 HAS-G100-3.6_7182），
    # 此前三段强制正则匹配不上 → 3.6 被误判为老 HAS → 1cm1dn XML 丢 cm_server 全套
    # （客户 2026-10-22 实报）。两段按补丁号 0 处理：3.6 → (3,6,0) ≥ (3,5,2)。
    has_pkg = os.path.basename(str(config.get('PACKAGE_HAS', '')))
    m = _re.search(r'HAS-G100-(\d+)\.(\d+)(?:\.(\d+))?', has_pkg)
    has_supports_single_cm = bool(m) and (
        (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) >= (3, 5, 2)
    )

    ips = config.get('CLUSTER_IP', ['127.0.0.1'])
    if isinstance(ips, str):
        ips = [ips]
    if len(ips) < node_count:
        raise ValueError(
            f"模式 {mode} 需要 {node_count} 个 IP，配置中只有 {len(ips)} 个"
        )

    node_names = config.get('NODE_NAMES')
    if not node_names:
        raise ValueError(
            "缺少 NODE_NAMES 配置。请在配置文件中设置各节点的真实 hostname，"
            "或由安装程序自动获取"
        )
    hostnames = node_names if isinstance(node_names, list) else [n.strip() for n in node_names.split(',')]
    if len(hostnames) < node_count:
        raise ValueError(
            f"模式 {mode} 需要 {node_count} 个 hostname，配置中只有 {len(hostnames)} 个"
        )

    # 路径配置
    home = config.get('HOME_SITE', '/home/vastbase')
    # 防御性 rstrip 尾斜杠（web 层已处理，CLI config 兜底）：
    # 否则 XML 产出 /data/vastbase3//vblogs 双斜杠路径
    data = config.get('DATA_DIR', '/data').rstrip('/') or '/'
    backup = config.get('BACKUP_DIR', '/backup/vastbase')
    tool = config.get('TOOL_SITE', '/home/vastbase/tool')
    has_dir = config.get('HAS_SITE', '/home/vastbase/has')
    port = config.get('PGPORT', '5432')
    cm_server_port = config.get('CM_SERVER_PORT', '15000')
    vip = config.get('VIP', '')
    ssh_port = config.get('SSH_INTERNAL_PORT', '') or config.get('SSH_PORT', '')
    ssh_ip_list = config.get('SSH_IP_LIST', [])
    data_listen_ips = config.get('DATA_LISTEN_IPS', [])

    # 多网卡：backIp 用 internalIp，sshIp 用 serviceIp（用户按场景填：NAT填内网IP，云填公网IP）
    # 单网卡：backIp 用 CLUSTER_IP，不设 sshIp
    multi_nic = bool(ssh_ip_list)
    # 多网卡但 data_listen_ips 未填（误勾多网卡没填内网 IP）→ 用 CLUSTER_IP 兜底，
    # 避免 backIp 空（否则 gs_preinstall GAUSS-51207 backIp from node）
    back_ips = data_listen_ips[:node_count] if (multi_nic and data_listen_ips) else ips[:node_count]
    ssh_ips = ssh_ip_list[:node_count] if multi_nic else []

    # ===== 构建树 =====
    root = ET.Element('ROOT')

    # CLUSTER
    cluster = ET.SubElement(root, 'CLUSTER')
    _param(cluster, 'clusterName', 'vastbase')
    # nodeNames 截断到 node_count，与 DEVICELIST 一致（否则用户填多节点跑小拓扑如 1cm1dn/1dn 时，
    # nodeNames 列了多余节点但 DEVICELIST 没有，gs_preinstall 找不到 backIp → GAUSS-51207）
    _param(cluster, 'nodeNames', ','.join(hostnames[:node_count]))
    _param(cluster, 'gaussdbAppPath', home)
    _param(cluster, 'gaussdbLogPath', f'{data}/vblogs')
    _param(cluster, 'tmpMppdbPath', f'{data}/tmp')
    _param(cluster, 'gaussdbToolPath', tool)
    _param(cluster, 'corePath', f'{backup}/core_pattern')
    _param(cluster, 'backIp1s', ','.join(back_ips))
    if vip:
        _param(cluster, 'floatIp1', vip)

    # DEVICELIST
    device_list = ET.SubElement(root, 'DEVICELIST')

    # ===== Primary DEVICE (node 1) =====
    primary = ET.SubElement(device_list, 'DEVICE', {'sn': hostnames[0]})
    _param(primary, 'name', hostnames[0])
    _param(primary, 'azName', 'AZ1')
    _param(primary, 'azPriority', '1')
    _param(primary, 'backIp1', back_ips[0])
    if ssh_ips:
        _param(primary, 'sshIp1', ssh_ips[0])
        if ssh_port:
            _param(primary, 'sshPort', ssh_port)

    # CM 主。cm_server 校验规则（gs_install DbClusterInfo.__check_cms_config 源码）：
    #   节点数 < 2 配 cm_server → GAUSS-51236；cm_server 总数 < 2 → GAUSS-51236；
    #   HAS ≥3.5.2 例外：单节点 + 1 个 cm_server 放行（3.5.1 及更早不支持）。
    # 故 2cm2dn（2 节点 2 CM）始终合法；1cm1dn 仅 HAS ≥3.5.2 时配 cm_server 全套
    # （gs_install 才会启动 CM 监控栈，cm_ctl 可用）；更老 HAS 的 1cm1dn 只配
    # cmDir（cm_agent 部署点，但 gs_install startCluster 对 cmscount==0 不拉起 CM）。
    # 2026-09-11 修正：此前误判需 ≥3 节点，2cm2dn 被错杀无 CM 监控。
    # 2026-09-14 修正：单节点豁免门槛从 ≥3.6 放宽到 ≥3.5.2（3.5.2 源码实测已有豁免）。
    single_with_cm = node_count == 1 and has_supports_single_cm
    if cm_count > 0 and (node_count >= 2 or single_with_cm):
        # 非多网卡 CM 节点也需 sshPort（多网卡已在上面 ssh_ips 块设过）
        if ssh_port and not ssh_ips:
            _param(primary, 'sshPort', ssh_port)
        cm_ips = ','.join(back_ips[:cm_count])
        cm_hosts = ','.join(hostnames[:cm_count])
        _param(primary, 'cmsNum', '1')
        _param(primary, 'cmServerPortBase', cm_server_port)
        _param(primary, 'cmServerListenIp1', cm_ips)
        _param(primary, 'cmServerHaIp1', cm_ips)
        _param(primary, 'cmServerlevel', '1')
        _param(primary, 'cmServerRelation', cm_hosts)
        _param(primary, 'cmDir', has_dir)
    elif cm_count > 0:
        # 单节点（1cm1dn）+ HAS <3.5.2：cm_server 硬限制（GAUSS-51236），
        # 仅 cmDir。gs_install 不拉 CM——cm_ctl 在此组合下不可用（HAS 版本限制，
        # 非配置问题），需 HAS ≥3.5.2 才有单机 CM 监控。
        _param(primary, 'cmDir', has_dir)

    # DN 主
    data_node = f'{data}/vastdata'
    for i in range(1, dn_count):
        data_node += f',{hostnames[i]},{data}/vastdata'

    _param(primary, 'dataNum', '1')
    _param(primary, 'dataPortBase', port)
    _param(primary, 'dataNode1', data_node)

    if dn_count >= 2:
        _param(primary, 'dataNode1_syncNum', '1')
        if vip:
            listen_ips = data_listen_ips[:dn_count] if data_listen_ips else back_ips[:dn_count]
            _param(primary, 'dataListenIp1', ','.join(listen_ips))
            _param(primary, 'floatIpMap1', ','.join(['floatIp1'] * dn_count))

    # ===== Standby DEVICEs =====
    for i in range(1, node_count):
        standby = ET.SubElement(device_list, 'DEVICE', {'sn': hostnames[i]})
        _param(standby, 'name', hostnames[i])
        _param(standby, 'azName', 'AZ1')
        _param(standby, 'azPriority', '1')
        _param(standby, 'backIp1', back_ips[i])
        if ssh_ips:
            _param(standby, 'sshIp1', ssh_ips[i])
            if ssh_port:
                _param(standby, 'sshPort', ssh_port)
        if i < cm_count:
            if ssh_port and not ssh_ips:
                _param(standby, 'sshPort', ssh_port)
            _param(standby, 'cmServerPortStandby', cm_server_port)
            _param(standby, 'cmDir', has_dir)

    raw = ET.tostring(root, encoding='unicode')
    pretty = parseString(raw).toprettyxml(indent='  ', encoding=None)
    # minidom 输出自带 <?xml ...?> 声明，替换为 utf-8 版本
    return pretty.replace('version="1.0"', 'version="1.0" encoding="utf-8"', 1)
