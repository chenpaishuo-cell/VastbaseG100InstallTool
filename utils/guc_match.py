#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GUC 标准化脚本自动匹配（2026-09-17）。

按 PACKAGE_NORMAL 文件名解析 (产品线, 版本, build号)，结合安装模式选脚本：
  3.0_Build8*      -> 308 系
  3.0_Build9*      -> 309 系
  2.2_Build15*     -> 2215 系
  2.2_Build10*     -> 2210 系（单机/集群，v2.0.12 新增集群脚本）
  2.2_Build19*     -> PSU 阈值：build <= 29407 -> 308 系（PSU0~4），
                      > 29407 -> 309 系（PSU5~7+）
                      （PSU 对照：0=24875 1=26351 2=27185 3=28146 4=29407
                        5=30156 6=31338 7=32736，客户提供 2026-09-17）
模式 -> 变体：1dn/1cm1dn -> single；2cm2dn -> 2cm2dn（无则回退 cluster）；
          其余集群 -> cluster。
build 号是跨产品线全局流水号（2219_29407 与 3.0.8_29407 同基线，实测配对），
包内无 PSU 字段（version.cfg 为安装后 OM 生成物），故用 build 阈值判定。
"""

# 2cm2dn 专属变体仅 2215/309 有官方文档；308/2219-308 段用 cluster 变体
HAS_2CM2DN = {"2215", "309"}


def parse_package(package_name: str):
    """解析安装包文件名 -> (产品族, build号)。

    如 Vastbase-G100-2.2_Build19_29407-... -> ('2219', 29407)
        Vastbase-G100-3.0_Build8_28146-... -> ('308', 28146)
    解析失败返回 (None, None)。
    """
    import re
    m = re.search(r"Vastbase-G100-(\d+)\.(\d+)_Build(\d+)_(\d+)", package_name or "")
    if not m:
        return None, None
    product = f"{m.group(1)}{m.group(2)}{m.group(3)}"  # 308/309/2219/2215/2210
    return product, int(m.group(4))


def resolve_family(product: str, build):
    """产品族名（2215/2210/308/309...）+ build -> 标准化脚本族。"""
    if product == "2219":
        # PSU 阈值判定（<=29407=PSU0~4=308 系）
        return "308" if build is not None and build <= 29407 else "309"
    return product


def match_guc_script(package_name: str, mode: str = "1dn"):
    """返回匹配的 config/ 相对脚本路径；无法判定返回 None。

    mode 决定变体：1dn/1cm1dn -> single；2cm2dn 优先专属变体。
    """
    import os
    product, build = parse_package(package_name)
    if not product:
        return None
    family = resolve_family(product, build)

    single_like = mode in ("1dn", "1cm1dn")
    if single_like:
        variant = "single"
    elif mode == "2cm2dn" and family in HAS_2CM2DN:
        variant = "2cm2dn"
    else:
        variant = "cluster"

    path = f"config/vb_guc_conf_{family}_{variant}.sh"
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if not os.path.exists(os.path.join(root, path)):
        return None
    return path


def describe_match(package_name: str):
    """人话描述匹配结果（供 WebUI 提示/日志）。"""
    product, build = parse_package(package_name)
    if not product:
        return None
    family = resolve_family(product, build)
    if product == "2219":
        psu = {24875: 0, 26351: 1, 27185: 2, 28146: 3, 29407: 4,
               30156: 5, 31338: 6, 32736: 7}.get(build, "?")
        seg = "308" if build <= 29407 else "309"
        return f"2.2.19 build={build}（约 PSU{psu}）→ 按官方映射使用 {seg} 系标准化参数"
    return f"{product} build={build} → {family} 系标准化参数"
