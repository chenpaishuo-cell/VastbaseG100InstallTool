#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装包 × HAS 包已知雷配对警示（v2.0.12，backlog #3）。

2026-10-22 实测：G100 3.0_Build9(32736) + HAS 3.6.1_7182 组合 DN 启动即
crash-loop（反复重启 + core 转储洪水，3 分钟 90 个 100M+ 转储塞满小盘）。
工具侧 xml/判据修复让该组合"能装上"，但雷在配对本身——装前必须警示。
"""

# (db 包名子串, has 包名子串, 警示文案)；子串对文件名（basename）做包含匹配
KNOWN_BAD_COMBOS = [
    (
        "32736",
        "7182",
        "G100 3.0_Build9(32736) × HAS 3.6.1_7182：实测组合下 DN 启动即 crash-loop"
        "（反复重启 + core 转储洪水）。建议更换 HAS 包（如 3.6.2_7410）或其它"
        "已验证配对；若必须使用请先在测试环境验证并盯紧 core 目录磁盘水位",
    ),
    (
        "_31338",
        "_6866",
        "G100 2.2_Build19(31338) × HAS 3.5.2(6866)：HAS 3.5.x 走老 xml 模板"
        "（含 audit_enabled 等），2219 的 DN 已移除该参数 → gs_install GAUSS-50007"
        "（2026-11-24 真机实测）。2219 新 DB 请配 HAS ≥3.6（如 3.6.2_7410）",
    ),
]


def combo_warnings(db_package, has_package):
    """按上传的安装包文件名返回已知风险配对警示列表。

    Args:
        db_package: 数据库安装包路径/文件名（PACKAGE_NORMAL）
        has_package: HAS 安装包路径/文件名（PACKAGE_HAS）

    Returns:
        list[str]：命中的警示文案（空列表=无已知雷）
    """
    import os

    db_name = os.path.basename(str(db_package or ""))
    has_name = os.path.basename(str(has_package or ""))
    if not db_name or not has_name:
        return []
    return [
        msg
        for db_key, has_key, msg in KNOWN_BAD_COMBOS
        if db_key in db_name and has_key in has_name
    ]
