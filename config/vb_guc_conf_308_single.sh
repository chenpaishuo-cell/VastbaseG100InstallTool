#!/bin/bash
# 数据库参数配置脚本（3.0.8+Has3.5（单机/集群 v2.0.6） 单机）
# 自动生成自官方标准化文档权威脚本 + 工具模板壳

detect_pgdata() {
    local pgdata="{{DATA_DIR}}/vastdata"
    if [ ! -f "${pgdata}/postgresql.conf" ] && [ -f "{{DATA_DIR}}/postgresql.conf" ]; then
        pgdata="{{DATA_DIR}}"
    fi
    echo "$pgdata"
}
PGDATA=$(detect_pgdata)

cp "${PGDATA}/postgresql.conf" "${PGDATA}/postgresql.conf.$(date +"%Y%m%d")"

function SecureAccess(){
# 磁盘使用率阈值（有 CM 时设置；1dn 纯单机无 cm_ctl 自动跳过）
command -v cm_ctl >/dev/null 2>&1 && cm_ctl set --param --server -k "datastorage_threshold_value_check=99"
vb_guc set -c "listen_addresses = '*'"
vb_guc set -c "password_force_alter=off"
vb_guc set -c "vastbase_login_info=off"
vb_guc set -c "session_timeout='30min'"
vb_guc set -c "password_effect_time=36500"
}
function WAL(){
vb_guc set -c "wal_level=hot_standby"
vb_guc set -c "full_page_writes=off"
vb_guc set -c "wal_log_hints=on"
vb_guc set -c "xloginsert_locks=8"
vb_guc set -c "advance_xlog_file_num=10"
vb_guc set -c "archive_mode=on"
vb_guc set -c "archive_dest='{{BACKUP_DIR}}/archive_wals/'"
}
function replicationAndSlots(){
vb_guc set -c "wal_keep_segments=128"
vb_guc set -c "max_wal_senders=8"
vb_guc set -c "most_available_sync=on"
vb_guc set -c "keep_sync_window=6"
vb_guc set -c "catchup2normal_wait_time=0"
vb_guc set -c "wal_receiver_timeout=10s"
vb_guc set -c "sync_config_strategy=none_node"
vb_guc set -c "wal_sender_timeout=10s"
vb_guc set -c "synchronous_commit=local"
#vb_guc set -c "synchronous_standby_names = '*'"
vb_guc set -c "enable_slot_log=on"
}
function dbLog(){
vb_guc set -c "log_duration=on"
vb_guc set -c "log_line_prefix='%m %r %d %u [%x] [%p]'"
vb_guc set -c "log_checkpoints=on"
vb_guc set -c "log_statement='ddl'"
vb_guc set -c "log_lock_waits=on"
vb_guc set -c "log_timezone= 'PRC'"
}
function VACUUM(){
vb_guc set -c "autovacuum_mode=mix"
vb_guc set -c "autovacuum_max_workers=5"
vb_guc set -c "autovacuum_naptime=20s"
vb_guc set -c "autovacuum_vacuum_cost_delay=10"
vb_guc set -c "autovacuum_vacuum_scale_factor=0.05"
vb_guc set -c "autovacuum_analyze_scale_factor=0.02"
vb_guc set -c "autovacuum_vacuum_threshold=200"
vb_guc set -c "autovacuum_analyze_threshold=200"
vb_guc set -c "vacuum_cost_limit=10000"
vb_guc set -c "autoanalyze_timeout=300"
}
function perfStats(){
vb_guc set -c "enable_instr_cpu_timer=on"
vb_guc set -c "enable_stmt_track=on"
vb_guc set -c "enable_resource_track=on"
vb_guc set -c "enable_wdr_snapshot=off"
vb_guc set -c "enable_auto_clean_unique_sql=on"
vb_guc set -c "instr_unique_sql_count=200000"
vb_guc set -c "track_stmt_stat_level='off,L1'"
vb_guc set -c "log_min_duration_statement=3s"
vb_guc set -c "track_activities=on"
vb_guc set -c "track_activity_query_size=4096"
vb_guc set -c "track_sql_count=on"
vb_guc set -c "enable_instr_rt_percentile=off"
vb_guc set -c "enable_opfusion=off"
}
function audit(){
vb_guc set -c "audit_enabled=off"
vb_guc set -c "audit_login_logout=7"
vb_guc set -c "audit_grant_revoke=1"
vb_guc set -c "audit_database_process=0"
vb_guc set -c "audit_user_locked=0"
vb_guc set -c "audit_user_violation=0"
vb_guc set -c "audit_system_object=0"
vb_guc set -c "audit_set_parameter=0"
vb_guc set -c "audit_xid_info=0"
vb_guc set -c "audit_resource_policy=off"
vb_guc set -c "audit_file_remain_time=7"
vb_guc set -c "audit_space_limit=5GB"
}
function otherKeyParams(){
vb_guc set -c "lower_case_table_names=1"
vb_guc set -c "enable_cbm_tracking=on"
vb_guc set -c "behavior_compat_options='display_leading_zero,skip_insert_gs_source,end_month_calculate'"
vb_guc set -c "cstore_buffers=16MB"
vb_guc set -c "standby_shared_buffers_fraction=1"
vb_guc set -c "checkpoint_segments=128"
vb_guc set -c "checkpoint_completion_target=0.9"
vb_guc set -c "max_files_per_process=20000"
vb_guc set -c "lc_messages='en_US.UTF-8'"
vb_guc set -c "lc_monetary='en_US.UTF-8'"
vb_guc set -c "lc_numeric='en_US.UTF-8'"
vb_guc set -c "lc_time='en_US.UTF-8'"
vb_guc set -c "timezone= 'PRC'"
vb_guc set -c "enable_mergejoin=on"
vb_guc set -c "enable_nestloop=off"
vb_guc set -c "enable_pbe_optimization=off"
vb_guc set -c "qrw_inlist2join_optmode=disable"
vb_guc set -c "enable_hashsaop=on"
vb_guc set -c "enable_asp=on"
vb_guc set -c "asp_retention_days=7"
vb_guc set -c "recovery_max_workers=1" # 2026-12-17 复核 v2.0.10：官方统一 1（串行回放），旧值 4 下线
vb_guc set -c "enable_alarm=off"
vb_guc set -c "enable_codegen=off"
vb_guc set -c "update_lockwait_timeout=5min"
vb_guc set -c "lockwait_timeout=5min"
vb_guc set -c "max_size_for_xlog_prune='100GB'"
vb_guc set -c "enable_ustore=off"
vb_guc set -c "random_page_cost=1.1"
vb_guc set -c "enable_thread_pool=off"
vb_guc set -c "temp_file_limit=50GB"
vb_guc set -c "use_workload_manager=off"
vb_guc set -c "rewrite_rule='magicset,enable_any_sublink_pullup_enhanced'"
vb_guc set -c "enable_bbox_dump=on"
vb_guc set -c "enable_partition_analyze=off"
vb_guc set -c "max_compile_functions=2147483647"
vb_guc set -c "use_part_stat_to_get_cost=off"
vb_guc set -c "num_internal_lock_partitions='CLOG_PART=256,CSNLOG_PART=512,LOG2_LOCKTABLE_PART=4,TWOPHASE_PART=1,FASTPATH_PART=100'"
vb_guc set -c "enable_db_ts_space_limit=off"
}
memory=`free -g|awk '{print $2}' |sed -n 2p`
if [[ $memory -le 8 ]]
then
vb_guc set -c "max_process_memory=8GB"
vb_guc set -c "effective_cache_size=4GB"
vb_guc set -c "shared_buffers=128MB"
vb_guc set -c "max_connections=100"
vb_guc set -c "work_mem=4MB"
vb_guc set -c "maintenance_work_mem=64MB"
vb_guc set -c "wal_buffers=16MB"
vb_guc set -c "max_prepared_transactions=200"
elif [[ $memory -gt 8 ]] && [[ $memory -le 14 ]]
then
vb_guc set -c "max_process_memory=$((memory*9/10))GB"
vb_guc set -c "effective_cache_size=$((memory*9/10))GB"
vb_guc set -c "shared_buffers=$((memory*2/10))GB"
vb_guc set -c "max_connections=500"
vb_guc set -c "work_mem=4MB"
vb_guc set -c "maintenance_work_mem=128MB"
vb_guc set -c "wal_buffers=16MB"
vb_guc set -c "max_prepared_transactions=500"
elif [[ $memory -gt 14 ]] && [[ $memory -le 62 ]]
then
vb_guc set -c "max_process_memory=$((memory*8/10))GB"
vb_guc set -c "effective_cache_size=$((memory*8/10))GB"
vb_guc set -c "shared_buffers=$((memory*2/10))GB"
vb_guc set -c "max_connections=1000"
vb_guc set -c "work_mem=8MB"
vb_guc set -c "maintenance_work_mem=256MB"
vb_guc set -c "wal_buffers=64MB"
vb_guc set -c "max_prepared_transactions=1000"
elif [[ $memory -gt 62 ]]
then
vb_guc set -c "max_process_memory=$((memory*8/10))GB"
vb_guc set -c "effective_cache_size=$((memory*8/10))GB"
vb_guc set -c "shared_buffers=$((memory*3/10))GB"
vb_guc set -c "max_connections=2000"
vb_guc set -c "work_mem=16MB"
vb_guc set -c "maintenance_work_mem=512MB"
vb_guc set -c "wal_buffers=128MB"
vb_guc set -c "max_prepared_transactions=3000"
else
echo "There may be a problem with the script, please contact us for support"
fi

# 跨版本参数（部分版本不存在，忽略报错继续）
vb_guc set -c "vb_enable_compute_xid_horizon=off" 2>/dev/null || true

WAL
replicationAndSlots
dbLog
VACUUM
perfStats
otherKeyParams
audit
SecureAccess

# pg_hba 放行远程连接（单机无 cluster_static_config，用 echo）
grep -q "host all all 0.0.0.0/0 sha256" ${PGDATA}/pg_hba.conf 2>/dev/null || \
echo "host all all 0.0.0.0/0 sha256" >> ${PGDATA}/pg_hba.conf

# ---------- 补充参数（2026-12-17 复核新增；308 族官方 v2.0.10 钦定直编 postgresql.conf）----------
# 《3.0.8+Has3.5 单机部署方案 v2.0.10》参数配置章：enable_oranumber_type=off、resource_limit=off、
# new_sort=off、vb_enable_remove_unused_outputs=on、b_format_behavior_compat_options=...。
# （password_effect_time/lower_case 本族官方走 vb_guc set，上面 otherKeyParams 已含；单机直接编辑配置文件。）
# b_format 值去引号传入：官方引号仅习惯（值无空格，conf 语义等价）。
SUPP_CONF="${PGDATA}/postgresql.conf"
supp_append() {
    grep -q "^${1}=" "${SUPP_CONF}" 2>/dev/null || echo "${1}=${2}" >> "${SUPP_CONF}"
}
supp_append enable_oranumber_type off
# 引擎参数按二进制认识才写：低 PSU 追加未知 GUC = 实例拒启（FATAL），
# vsql show 运行时探测自校准（2215 PSU10 同款护栏）
if vsql -p {{PGPORT}} -d vastbase -c "show resource_limit" >/dev/null 2>&1; then
    supp_append resource_limit off
else
    echo "[supp] resource_limit GUC 不被当前二进制识别，跳过（低 PSU 写未知 GUC 会拒启）"
fi
if vsql -p {{PGPORT}} -d vastbase -c "show new_sort" >/dev/null 2>&1; then
    supp_append new_sort off
else
    echo "[supp] new_sort GUC 不被当前二进制识别，跳过（低 PSU 写未知 GUC 会拒启）"
fi
if vsql -p {{PGPORT}} -d vastbase -c "show vb_enable_remove_unused_outputs" >/dev/null 2>&1; then
    supp_append vb_enable_remove_unused_outputs on
else
    echo "[supp] vb_enable_remove_unused_outputs GUC 不被当前二进制识别，跳过（低 PSU 写未知 GUC 会拒启）"
fi
if vsql -p {{PGPORT}} -d vastbase -c "show b_format_behavior_compat_options" >/dev/null 2>&1; then
    supp_append b_format_behavior_compat_options set_keyword_as_colname,b_format_escape,show_attalias_as_colname,pg_todate_format,enable_autoinc_adaptive_maxvalue
else
    echo "[supp] b_format_behavior_compat_options GUC 不被当前二进制识别，跳过（低 PSU 写未知 GUC 会拒启）"
fi
echo "[supp] 308 补充参数处理完成"
