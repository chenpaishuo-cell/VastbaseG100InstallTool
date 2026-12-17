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
# v3.0.1：vector_standalone（向量单机）命名不带 _single，但同属单机形态须同等守护
SINGLES = [p for p in ALL_SCRIPTS
           if '_single' in os.path.basename(p) or '_standalone' in os.path.basename(p)]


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
    2210 例外：老文档 pg_hba 用 md5（password_encryption_type=0 年代，
    v2.0.12 修正，sha256 会导致远程登录认证失败）。
    """
    for path in SINGLES:
        name = os.path.basename(path)
        c = _content(path)
        if name.startswith('vb_guc_conf_2210'):
            assert 'host all all 0.0.0.0/0 md5' in c, f"{name} 缺 pg_hba 放行（md5）"
        else:
            assert 'host all all 0.0.0.0/0 sha256' in c, f"{name} 缺 pg_hba 放行"
        if name.startswith('vb_guc_conf_2215'):
            continue
        assert 'password_effect_time' in c, \
            f"{name} 缺 password_effect_time（DB 密码不过期）"


def test_v2012_std_refresh():
    """v2.0.12 标准化文档对齐刷新（2026-11-24，12 份官方文档对拍）：
    - wal_receiver_timeout=10s / max_files_per_process=20000 / 磁盘阈值 99（全族）
    - keep_sync_window=6：308/309 全变体 + generic（2215 文档无此参数）
    - 同步提交语义：单机 local、集群 on（按各文档）
    - 2210_cluster 存在且 gs_guc 形态（2210 文档 0 处 vb_guc）+ md5 放行
    - WDR：脚本标准化 off（验收 on 由工具 WDR 选项叠加，见 WebUI）
    """
    assert len(ALL_SCRIPTS) >= 12, f"应至少 12 套脚本（含 2210_cluster），实际 {len(ALL_SCRIPTS)}"
    for path in ALL_SCRIPTS:
        name = os.path.basename(path)
        c = _content(path)
        if '_2210' not in name:
            # 2210 老文档本就无这两个参数；其余族按新文档值
            assert 'wal_receiver_timeout=10s' in c, f"{name}: wal_receiver_timeout 应为 10s（新文档）"
            assert 'wal_receiver_timeout=60s' not in c, f"{name}: wal_receiver_timeout=60s 为旧值"
            assert 'max_files_per_process=20000' in c, f"{name}: max_files_per_process 应为 20000"
        assert 'datastorage_threshold_value_check=99' in c, f"{name}: 磁盘阈值应为 99"
        assert 'datastorage_threshold_value_check=95' not in c, f"{name}: 阈值 95 为旧值"
        assert '"enable_wdr_snapshot=on"' not in c, f"{name}: WDR 脚本层应 off（选项层叠加 on）"
        if '_2210' in name:
            assert 'vb_guc set' not in c, f"{name}: 2210 族应为 gs_guc 形态（该年代无 vb_guc）"
        else:
            assert '"keep_sync_window=6"' in c or name.startswith('vb_guc_conf_2215'), \
                f"{name}: 缺 keep_sync_window=6（新文档新增）"
    # 同步提交语义抽查
    assert '"synchronous_commit=local"' in _content(os.path.join(CONF_DIR, 'vb_guc_conf_309_single.sh'))
    assert '"synchronous_commit=local"' in _content(os.path.join(CONF_DIR, 'vb_guc_conf_2215_single.sh'))
    assert '"synchronous_commit=on"' in _content(os.path.join(CONF_DIR, 'vb_guc_conf_308_cluster.sh'))
    assert '"synchronous_commit=on"' in _content(os.path.join(CONF_DIR, 'vb_guc_conf_309_cluster.sh'))
    # 集群 has_agent 步骤（308/309 集群形态；2215/2210 文档无）
    for fn in ('vb_guc_conf_308_cluster.sh', 'vb_guc_conf_309_cluster.sh',
               'vb_guc_conf_308_2cm2dn.sh', 'vb_guc_conf_309_2cm2dn.sh'):
        assert 'dn_net_isolation_timeout=2' in _content(os.path.join(CONF_DIR, fn)), \
            f"{fn}: 缺 has_agent 网络隔离超时（官方集群文档装后步骤）"
    # 2210_cluster 专查
    c2210c = _content(os.path.join(CONF_DIR, 'vb_guc_conf_2210_cluster.sh'))
    assert 'gs_guc set -N all -I all -c' in c2210c
    assert 'host all all 0.0.0.0/0 md5' in c2210c


def test_password_effect_time_not_zero():
    """v2.0.11：password_effect_time=0 在 3.0.8 等版本有效域外（30~36500）被 vb_guc
    静默拒绝，脚本意图不落盘（2026-09-17 客户实测）。所有脚本一律 36500。

    v3.0.1 例外（T6）：309 全变体（含 vector 两变体）改采标准化团队 2026-12-16
    基线 password_effect_time=0（用户决策采纳，3.0.9 有效域接受 0，两族两策：
    309=0 / 2215=36500）。本守卫收敛为只约束非 309 族。
    """
    import glob
    base = os.path.join(os.path.dirname(__file__), '..', 'config')
    for path in glob.glob(os.path.join(base, 'vb_guc_conf*.sh')):
        name = os.path.basename(path)
        c = _content(path)
        if 'password_effect_time' not in c:
            continue
        if name.startswith('vb_guc_conf_309'):
            continue  # v3.0.1：309 族按团队基线用 0（见 test_v301_309_baseline_refresh）
        assert 'password_effect_time=0"' not in c and "password_effect_time=0'" not in c, \
            f"{name} password_effect_time=0 越界（vb_guc 静默拒绝），须用 36500"


# ---------- v3.0.1（T2+T6）：参数脚本新基线回归钉 ----------

V309_VARIANTS = ('vb_guc_conf_309_cluster.sh', 'vb_guc_conf_309_single.sh',
                 'vb_guc_conf_309_2cm2dn.sh', 'vb_guc_conf_309_vector_cluster.sh',
                 'vb_guc_conf_309_vector_standalone.sh')


def test_v301_309_baseline_refresh():
    """T6：309 基线刷新（标准化团队 2026-12-16 交付，用户决策采纳）：
    - password_effect_time 36500→0（两族两策：309=0 / 2215=36500）
    - 新增 instr_unique_sql_max_mem=1024（随 instr_unique_sql_count 提档）
    - qrw_inlist2join_optmode 值 'disable' 须带引号（枚举型字面量）
    - archive_dest 保持 {{BACKUP_DIR}} 模板化（团队稿硬编码为工具侧有意改造）
    """
    for fn in V309_VARIANTS:
        c = _content(os.path.join(CONF_DIR, fn))
        assert 'password_effect_time=0"' in c, f"{fn}: password_effect_time 应为 0（团队基线）"
        assert 'password_effect_time=36500' not in c, f"{fn}: 36500 为旧值"
        assert 'instr_unique_sql_max_mem=1024' in c, f"{fn}: 缺 instr_unique_sql_max_mem=1024"
        assert "instr_unique_sql_count=200000" in c, f"{fn}: instr_unique_sql_count 应保持 200000"
        assert "qrw_inlist2join_optmode='disable'" in c, f"{fn}: qrw 值须带引号 'disable'"
        assert 'qrw_inlist2join_optmode=disable"' not in c, f"{fn}: qrw 值缺引号形态必须在场外"
        assert "{{BACKUP_DIR}}/archive_wals/" in c, f"{fn}: archive_dest 须保持模板化"


def test_v301_2215_supp_params():
    """T2：2215 补充参数块（文档钦定"不支持 guc 配置"→直编 postgresql.conf）：
    - supp_append 幂等守卫（grep 命中不重写）
    - 四参数：lower_case_table_names=1 / password_effect_time=36500 /
      enable_oranumber_type=off / resource_limit=off（PSU10+ 运行时探测）
    - resource_limit 用 vsql -p {{PGPORT}} 探测：低 PSU 写未知 GUC=实例拒启
    - vb_guc 主体不得写这三个非 GUC 参数（会被静默拒绝→假配置）
    """
    for variant in ('cluster', '2cm2dn', 'single'):
        fn = f'vb_guc_conf_2215_{variant}.sh'
        c = _content(os.path.join(CONF_DIR, fn))
        assert 'SUPP_CONF="${PGDATA}/postgresql.conf"' in c, f"{fn}: 缺 SUPP_CONF 定义"
        assert 'grep -q "^${1}=" "${SUPP_CONF}"' in c, f"{fn}: 缺幂等守卫 grep"
        for args in ('supp_append lower_case_table_names 1',
                     'supp_append password_effect_time 36500',
                     'supp_append enable_oranumber_type off',
                     'supp_append resource_limit off'):
            assert args in c, f"{fn}: 缺 {args}"
        assert 'vsql -p {{PGPORT}} -d vastbase -c "show resource_limit"' in c, \
            f"{fn}: resource_limit 须运行时探测（{{PGPORT}} 占位符）"
        # vb_guc 主体写非 GUC 参数 = 静默拒绝假配置（B1 哨兵也会漏掉这三名）
        for bad in ('vb_guc set -c "lower_case_table_names', 'vb_guc set -c "enable_oranumber_type',
                    'vb_guc set -c "password_effect_time'):
            assert bad not in c, f"{fn}: {bad} 不允许（2215 文档钦定非 GUC，直编配置文件）"
        # 2215 password_effect_time 保持 36500（两族两策）
        assert 'password_effect_time=36500' in c, f"{fn}: 2215 族保持 36500"


def test_20261217_presync_recheck():
    """2026-12-17 打包前标准化参数复核对齐（官方 dump 全文行级对拍裁决）：
    - recovery_max_workers 全族统一 1（串行回放）：官方注释"备机读/VEM 快照下
      并行回放均会导致夯库"；2215/308 六模板旧值 4 全部下线，309/2210 本就 1
    - 308 族补官方 v2.0.10/11 新增五参数直编块：enable_oranumber_type=off、
      resource_limit=off、new_sort=off、vb_enable_remove_unused_outputs=on、
      b_format_behavior_compat_options（值去引号传给 supp_append：D2 备机镜像
      echo "{name}={value}" 遇嵌套引号会断裂；无空格逗号串 conf 语义等价）
    - b_format 等 4 参数 vsql show 运行时探测：低 PSU 写未知 GUC=实例拒启
      （与 2215 PSU10 resource_limit 同款护栏）
    - 人工按需块不自动写：2cm2dn 场景（wait_static_primary_times/
      cms_enable_*/third_party_gateway_ip/most_available_sync=on reload）官方钦定
      "运维介入"，工具不落盘（对齐 HAS 禁自动 failover 定案）
    """
    import glob
    base = os.path.join(os.path.dirname(__file__), '..', 'config')
    for path in glob.glob(os.path.join(base, 'vb_guc_conf*.sh')):
        name = os.path.basename(path)
        c = _content(path)
        assert 'recovery_max_workers=4' not in c, f"{name}: recovery_max_workers=4 为旧值（官方统一 1）"
        if 'recovery_max_workers' in c:
            assert 'recovery_max_workers=1' in c, f"{name}: recovery_max_workers 须为 1"
    # 308 三变体五参数直编块
    for variant in ('cluster', '2cm2dn', 'single'):
        fn = f'vb_guc_conf_308_{variant}.sh'
        c = _content(os.path.join(CONF_DIR, fn))
        assert 'SUPP_CONF="${PGDATA}/postgresql.conf"' in c, f"{fn}: 缺 SUPP_CONF 定义"
        assert 'supp_append enable_oranumber_type off' in c, f"{fn}: 缺 oranumber 直编"
        for args in ('supp_append resource_limit off',
                     'supp_append new_sort off',
                     'supp_append vb_enable_remove_unused_outputs on',
                     'supp_append b_format_behavior_compat_options set_keyword_as_colname,b_format_escape,show_attalias_as_colname,pg_todate_format,enable_autoinc_adaptive_maxvalue'):
            assert args in c, f"{fn}: 缺 {args.split(' ')[1]}"
            # 引擎新参数必须探测后写（低 PSU 未知 GUC 拒启）
            guc = args.split(' ')[1]
            assert f'vsql -p {{{{PGPORT}}}} -d vastbase -c "show {guc}"' in c, \
                f"{fn}: {guc} 须运行时探测"
        # 值带引号传给 supp_append → D2 备机镜像 echo 嵌套引号断裂，禁止
        assert "supp_append b_format_behavior_compat_options '" not in c and \
               'supp_append b_format_behavior_compat_options "' not in c, \
            f"{fn}: b_format 值不得带引号（D2 镜像 echo 嵌套引号断裂）"
    # 2215 族 recovery=1 落位（带复核注释）
    for variant in ('cluster', '2cm2dn', 'single'):
        fn = f'vb_guc_conf_2215_{variant}.sh'
        c = _content(os.path.join(CONF_DIR, fn))
        assert 'recovery_max_workers=1' in c, f"{fn}: recovery 须为 1（2026-12-17 复核）"


def test_v301_vector_memory_tiers():
    """T6：309 vector 两变体内存分档（团队向量场景基线）：
    - ≤8G：vector_buffers 固定 512MB、work_mem=16MB、maintenance=128MB
    - >8G：shared_buffers 降 1/10 让内存给 vector_buffers（2/10~3/10）
    - 顶档 maintenance_work_mem=1GB、wal_buffers=256MB
    - 头部须有"手动选择"提示（包名无法自动区分向量版）
    """
    for fn in ('vb_guc_conf_309_vector_cluster.sh', 'vb_guc_conf_309_vector_standalone.sh'):
        c = _content(os.path.join(CONF_DIR, fn))
        assert 'vector_buffers=512MB' in c, f"{fn}: 低档 vector_buffers 应 512MB"
        assert 'work_mem=16MB' in c and 'maintenance_work_mem=128MB' in c, f"{fn}: 低档 work/maintenance 缺"
        assert 'shared_buffers=$((memory*1/10))GB' in c, f"{fn}: 高档 shared_buffers 应 1/10"
        assert 'vector_buffers=$((memory*2/10))GB' in c, f"{fn}: 中档 vector_buffers 应 2/10"
        assert 'vector_buffers=$((memory*3/10))GB' in c, f"{fn}: 顶档 vector_buffers 应 3/10"
        assert 'maintenance_work_mem=1GB' in c, f"{fn}: 顶档 maintenance 应 1GB"
        assert 'wal_buffers=256MB' in c, f"{fn}: 顶档 wal_buffers 应 256MB"
        assert '手动选择' in c, f"{fn}: 头部缺'WebUI 手动选择'提示"
        assert 'vector_buffer_thread_num=2' in c, f"{fn}: 向量专属参数缺"


def test_v301_pgport_replacement_pinned():
    """T2 静态钉形态：post_install 引擎必须含 {{PGPORT}} 替换（2215 resource_limit
    探测端口占位符）。缺此替换=2215 脚本带着字面量 {{PGPORT}} 上机=vsql 语法炸。
    （repo 惯例：inspect.getsource 断言好形态在场——pytest 面钉不住远端执行面）
    """
    import inspect
    from stages import post_install
    src = inspect.getsource(post_install)
    assert src.count("'{{PGPORT}}'") >= 1, "post_install 须包含 {{PGPORT}} 占位符替换逻辑"
    assert "replace(\n            '{{PGPORT}}'" in src or "'{{PGPORT}}'" in src, \
        "post_install 的 {{PGPORT}} 替换形态须保留"
