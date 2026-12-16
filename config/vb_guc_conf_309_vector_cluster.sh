#!/bin/bash
# 数据库参数配置脚本（3.0.9 向量场景 +Has3.6 集群；基线源自标准化团队 2026-12-16 交付）
# 自动生成自官方标准化文档权威脚本 + 工具模板壳
# 向量场景内存策略（相对常规 309）：vector_buffers 大幅提档（≤8G 固定 512MB、
# 以上按 2/10~3/10 分档）、shared_buffers 高档降至 1/10 让内存给向量缓冲、
# work_mem/maintenance_work_mem 加大、顶档 wal_buffers 256MB。
# 注意：安装包文件名无法自动区分向量版，本变体需在 WebUI 参数脚本处手动选择。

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
cm_ctl set --param --server -k "datastorage_threshold_value_check=99"
# has_agent 网络隔离超时（官方集群文档装后步骤，v2.0.12 接入）
cm_ctl set --param --agent -k "dn_net_isolation_timeout=2"
cm_ctl reload --param --agent
vb_guc set -N all -I all -c "listen_addresses = '*'"
vb_guc set -N all -I all -c "password_force_alter=off"
vb_guc set -N all -I all -c "vastbase_login_info=off"
vb_guc set -N all -I all -c "session_timeout='30min'"
vb_guc set -N all -I all -c "password_effect_time=0"
}
function WAL(){
vb_guc set -N all -I all -c "wal_level=hot_standby"
vb_guc set -N all -I all -c "full_page_writes=off"
vb_guc set -N all -I all -c "wal_log_hints=on"
vb_guc set -N all -I all -c "xloginsert_locks=8"
vb_guc set -N all -I all -c "advance_xlog_file_num=10"
vb_guc set -N all -I all -c "archive_mode=on"
vb_guc set -N all -I all -c "archive_dest='{{BACKUP_DIR}}/archive_wals/'"
}
function replicationAndSlots(){
vb_guc set -N all -I all -c "wal_keep_segments=128"
vb_guc set -N all -I all -c "max_wal_senders=8"
vb_guc set -N all -I all -c "most_available_sync=on"
vb_guc set -N all -I all -c "keep_sync_window=6"
vb_guc set -N all -I all -c "catchup2normal_wait_time=0"
vb_guc set -N all -I all -c "wal_receiver_timeout=10s"
vb_guc set -N all -I all -c "sync_config_strategy=none_node"
vb_guc set -N all -I all -c "wal_sender_timeout=10s"
vb_guc set -N all -I all -c "synchronous_commit=on"
#vb_guc set -c "synchronous_standby_names = '*'"
vb_guc set -N all -I all -c "enable_slot_log=on"
vb_guc set -N all -I all -c "recovery_max_workers=1"
vb_guc set -N all -I all -c "recovery_show_time_stats=on"
vb_guc set -N all -I all -c "recovery_optimization_mask='0,0,0,0,0,0,0,0'"
vb_guc set -N all -I all -c "hot_standby_lock_redo_opt=off"
}
function dbLog(){
vb_guc set -N all -I all -c "log_duration=on"
vb_guc set -N all -I all -c "log_line_prefix='%m %r %d %u [%x] [%p]'"
vb_guc set -N all -I all -c "log_checkpoints=on"
vb_guc set -N all -I all -c "log_statement='ddl'"
vb_guc set -N all -I all -c "log_lock_waits=on"
vb_guc set -N all -I all -c "log_timezone= 'PRC'"
}
function VACUUM(){
vb_guc set -N all -I all -c "autovacuum_mode=mix"
vb_guc set -N all -I all -c "autovacuum_max_workers=5"
vb_guc set -N all -I all -c "autovacuum_naptime=20s"
vb_guc set -N all -I all -c "autovacuum_vacuum_cost_delay=10"
vb_guc set -N all -I all -c "autovacuum_vacuum_scale_factor=0.05"
vb_guc set -N all -I all -c "autovacuum_analyze_scale_factor=0.02"
vb_guc set -N all -I all -c "autovacuum_vacuum_threshold=200"
vb_guc set -N all -I all -c "autovacuum_analyze_threshold=200"
vb_guc set -N all -I all -c "vacuum_cost_limit=10000"
vb_guc set -N all -I all -c "autoanalyze_timeout=300"
}
function perfStats(){
vb_guc set -N all -I all -c "enable_instr_cpu_timer=on"
vb_guc set -N all -I all -c "enable_stmt_track=on"
vb_guc set -N all -I all -c "enable_resource_track=on"
vb_guc set -N all -I all -c "enable_wdr_snapshot=off"
vb_guc set -N all -I all -c "enable_auto_clean_unique_sql=on"
vb_guc set -N all -I all -c "instr_unique_sql_count=200000"
vb_guc set -N all -I all -c "instr_unique_sql_max_mem=1024"
vb_guc set -N all -I all -c "track_stmt_stat_level='off,L1'"
vb_guc set -N all -I all -c "log_min_duration_statement=3s"
vb_guc set -N all -I all -c "track_activities=on"
vb_guc set -N all -I all -c "track_activity_query_size=4096"
vb_guc set -N all -I all -c "track_sql_count=on"
vb_guc set -N all -I all -c "enable_instr_rt_percentile=off"
vb_guc set -N all -I all -c "enable_opfusion=off"
vb_guc set -N all -I all -c "vb_auto_analyze_stmt_track=off"
}
function audit(){
vb_guc set -N all -I all -c "enable_audit=off"
vb_guc set -N all -I all -c "audit_directory_size=1048576"
}
function otherKeyParams(){
vb_guc set -N all -I all -c "lower_case_table_names=1"
vb_guc set -N all -I all -c "enable_cbm_tracking=on"
vb_guc set -N all -I all -c "behavior_compat_options='display_leading_zero,skip_insert_gs_source,end_month_calculate'"
vb_guc set -N all -I all -c "cstore_buffers=16MB"
vb_guc set -N all -I all -c "standby_shared_buffers_fraction=1"
vb_guc set -N all -I all -c "checkpoint_segments=128"
vb_guc set -N all -I all -c "checkpoint_completion_target=0.9"
vb_guc set -N all -I all -c "max_files_per_process=20000"
vb_guc set -N all -I all -c "lc_messages='en_US.UTF-8'"
vb_guc set -N all -I all -c "lc_monetary='en_US.UTF-8'"
vb_guc set -N all -I all -c "lc_numeric='en_US.UTF-8'"
vb_guc set -N all -I all -c "lc_time='en_US.UTF-8'"
vb_guc set -N all -I all -c "timezone= 'PRC'"
vb_guc set -N all -I all -c "enable_mergejoin=on"
vb_guc set -N all -I all -c "enable_nestloop=off"
vb_guc set -N all -I all -c "enable_pbe_optimization=off"
vb_guc set -N all -I all -c "qrw_inlist2join_optmode='disable'"
vb_guc set -N all -I all -c "enable_hashsaop=on"
vb_guc set -N all -I all -c "enable_asp=on"
vb_guc set -N all -I all -c "asp_retention_days=7"
vb_guc set -N all -I all -c "enable_alarm=off"
vb_guc set -N all -I all -c "enable_codegen=off"
vb_guc set -N all -I all -c "update_lockwait_timeout=5min"
vb_guc set -N all -I all -c "lockwait_timeout=5min"
vb_guc set -N all -I all -c "max_size_for_xlog_prune='100GB'"
vb_guc set -N all -I all -c "enable_ustore=off"
vb_guc set -N all -I all -c "random_page_cost=1.1"
vb_guc set -N all -I all -c "enable_thread_pool=off"
vb_guc set -N all -I all -c "temp_file_limit=50GB"
vb_guc set -N all -I all -c "use_workload_manager=off"
vb_guc set -N all -I all -c "rewrite_rule='magicset,pullup_empty_from_list_subquery,not_in_null_elimination,enable_any_sublink_pullup_enhanced'"
vb_guc set -N all -I all -c "enable_bbox_dump=on"
vb_guc set -N all -I all -c "enable_partition_analyze=off"
vb_guc set -N all -I all -c "max_compile_functions=2147483647"
vb_guc set -N all -I all -c "use_part_stat_to_get_cost=off"
vb_guc set -N all -I all -c "vector_buffer_thread_num=2"
vb_guc set -N all -I all -c "num_internal_lock_partitions='CLOG_PART=256,CSNLOG_PART=512,LOG2_LOCKTABLE_PART=4,TWOPHASE_PART=1,FASTPATH_PART=100'"
vb_guc set -N all -I all -c "enable_oranumber_type=off"
vb_guc set -N all -I all -c "resource_limit=off"
vb_guc set -N all -I all -c "new_sort=off"
vb_guc set -N all -I all -c "vb_enable_remove_unused_outputs=on"
vb_guc set -N all -I all -c "vb_enable_compute_xid_horizon=off"
vb_guc set -N all -I all -c "enable_db_ts_space_limit=off"
}
memory=`free -g|awk '{print $2}' |sed -n 2p`
if [[ $memory -le 8 ]]
then
vb_guc set -N all -I all -c "max_process_memory=8GB"
vb_guc set -N all -I all -c "effective_cache_size=4GB"
vb_guc set -N all -I all -c "shared_buffers=128MB"
vb_guc set -N all -I all -c "vector_buffers=512MB"
vb_guc set -N all -I all -c "max_connections=100"
vb_guc set -N all -I all -c "work_mem=16MB"
vb_guc set -N all -I all -c "maintenance_work_mem=128MB"
vb_guc set -N all -I all -c "wal_buffers=16MB"
vb_guc set -N all -I all -c "max_prepared_transactions=200"
elif [[ $memory -gt 8 ]] && [[ $memory -le 14 ]]
then
vb_guc set -N all -I all -c "max_process_memory=$((memory*9/10))GB"
vb_guc set -N all -I all -c "effective_cache_size=$((memory*9/10))GB"
vb_guc set -N all -I all -c "shared_buffers=$((memory*1/10))GB"
vb_guc set -N all -I all -c "vector_buffers=$((memory*2/10))GB"
vb_guc set -N all -I all -c "max_connections=500"
vb_guc set -N all -I all -c "work_mem=16MB"
vb_guc set -N all -I all -c "maintenance_work_mem=256MB"
vb_guc set -N all -I all -c "wal_buffers=16MB"
vb_guc set -N all -I all -c "max_prepared_transactions=500"
elif [[ $memory -gt 14 ]] && [[ $memory -le 62 ]]
then
vb_guc set -N all -I all -c "max_process_memory=$((memory*8/10))GB"
vb_guc set -N all -I all -c "effective_cache_size=$((memory*8/10))GB"
vb_guc set -N all -I all -c "shared_buffers=$((memory*1/10))GB"
vb_guc set -N all -I all -c "vector_buffers=$((memory*2/10))GB"
vb_guc set -N all -I all -c "max_connections=1000"
vb_guc set -N all -I all -c "work_mem=32MB"
vb_guc set -N all -I all -c "maintenance_work_mem=512MB"
vb_guc set -N all -I all -c "wal_buffers=64MB"
vb_guc set -N all -I all -c "max_prepared_transactions=1000"
elif [[ $memory -gt 62 ]]
then
vb_guc set -N all -I all -c "max_process_memory=$((memory*8/10))GB"
vb_guc set -N all -I all -c "effective_cache_size=$((memory*8/10))GB"
vb_guc set -N all -I all -c "shared_buffers=$((memory*1/10))GB"
vb_guc set -N all -I all -c "vector_buffers=$((memory*3/10))GB"
vb_guc set -N all -I all -c "max_connections=2000"
vb_guc set -N all -I all -c "work_mem=64MB"
vb_guc set -N all -I all -c "maintenance_work_mem=1GB"
vb_guc set -N all -I all -c "wal_buffers=256MB"
vb_guc set -N all -I all -c "max_prepared_transactions=3000"
else
echo "There may be a problem with the script, please contact us for support"
fi

# 跨版本参数（部分版本不存在，忽略报错继续）
gs_guc reload -c "vb_enable_compute_xid_horizon=off" 2>/dev/null || true

WAL
replicationAndSlots
dbLog
VACUUM
perfStats
otherKeyParams
audit
SecureAccess

# pg_hba 放行远程连接（集群走 gs_guc）
gs_guc set -h "host all all 0.0.0.0/0 sha256"
