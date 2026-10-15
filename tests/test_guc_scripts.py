#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GUC 参数脚本结构回归防护（2026-09-17 客户事故）。

事故：308_single/309_single 模板 memory if/elif 链缺 fi → bash
"unexpected end of file" → 40+ 参数静默漏配 + pg_hba 未放行（v2.0.5
重新生成脚本时引入，单机参数自此一直没生效）。工具侧已加 bash -n
门禁，本测试从源码层守住：if/fi 平衡、占位符完整、single 有磁盘阈值。
"""
import os
import re
import glob

CONF_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config')

ALL_SCRIPTS = sorted(glob.glob(os.path.join(CONF_DIR, 'vb_guc_conf*.sh')))
SINGLES = [p for p in ALL_SCRIPTS if '_single' in os.path.basename(p)]


def _content(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def test_scripts_found():
    assert len(ALL_SCRIPTS) >= 7, f"应至少 7 套脚本，实际 {len(ALL_SCRIPTS)}"


def test_if_fi_balance_all_scripts():
    """每套脚本 if 数 == fi 数（缺 fi = bash 语法错 = 参数全漏）"""
    for path in ALL_SCRIPTS:
        c = _content(path)
        n_if = len(re.findall(r'(?m)^\s*if\b', c))
        n_fi = len(re.findall(r'(?m)^\s*fi\b', c))
        assert n_if == n_fi, (
            f"{os.path.basename(path)}: if={n_if} fi={n_fi} 不平衡"
            "（2026-09-17 事故形态：缺 fi → 脚本暴毙参数漏配）"
        )


def test_placeholders_complete():
    """模板占位符成对存在（{{DATA_DIR}}/{{BACKUP_DIR}}），供 post_install 替换"""
    for path in ALL_SCRIPTS:
        c = _content(path)
        assert '{{DATA_DIR}}' in c, f"{os.path.basename(path)} 缺 {{DATA_DIR}} 占位符"
        assert '{{BACKUP_DIR}}' in c, f"{os.path.basename(path)} 缺 {{BACKUP_DIR}} 占位符"


def test_singles_have_disk_threshold():
    """三套 single 脚本必须有守护版磁盘阈值（2026-09-17 客户问题②）"""
    for path in SINGLES:
        c = _content(path)
        assert 'datastorage_threshold_value_check=99' in c, \
            f"{os.path.basename(path)} 缺磁盘使用率阈值设置"
        assert 'command -v cm_ctl' in c, \
            f"{os.path.basename(path)} 阈值行须有 cm_ctl 存在性守护（1dn 无 CM 跳过）"


def test_singles_have_pg_hba_and_password_effect():
    """single 脚本须含 pg_hba 放行；308/309 须含 password_effect_time。

    2215 例外：其参考文档本就无 password_effect_time（v2.0.5 既定设计）。
    """
    for path in SINGLES:
        name = os.path.basename(path)
        c = _content(path)
        assert 'host all all 0.0.0.0/0 sha256' in c, f"{name} 缺 pg_hba 放行"
        if name.startswith('vb_guc_conf_2215'):
            continue
        assert 'password_effect_time' in c, \
            f"{name} 缺 password_effect_time（DB 密码不过期）"


def test_password_effect_time_not_zero():
    """v2.0.11：password_effect_time=0 在 3.0.8 等版本有效域外（30~36500）被 vb_guc
    静默拒绝，脚本意图不落盘（2026-09-17 客户实测）。所有脚本一律 36500。
    """
    import glob
    base = os.path.join(os.path.dirname(__file__), '..', 'config')
    for path in glob.glob(os.path.join(base, 'vb_guc_conf*.sh')):
        name = os.path.basename(path)
        c = _content(path)
        if 'password_effect_time' not in c:
            continue
        assert 'password_effect_time=0"' not in c and "password_effect_time=0'" not in c, \
            f"{name} password_effect_time=0 越界（vb_guc 静默拒绝），须用 36500"
