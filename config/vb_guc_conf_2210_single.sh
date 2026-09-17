#!/bin/bash
# 数据库参数配置脚本（2.2.5&2.2.10 单机部署方案v1.4.10）
# 自动生成自官方标准化文档 conf 清单 + 工具模板壳
# 注: 按文档固定 8GB 参考档；末 5 项为文档标注 version>=2.2.10 条目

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
vb_guc set -c "max_connections = 1000"
vb_guc set -c "maintenance_work_mem=64MB"
vb_guc set -c "shared_buffers=1GB"
vb_guc set -c "effective_cache_size=6GB"
vb_guc set -c "max_process_memory=6GB"
vb_guc set -c "work_mem=2MB"
vb_guc set -c "cstore_buffers=16MB"
vb_guc set -c "wal_buffers=16MB"
vb_guc set -c "archive_mode=on"
vb_guc set -c "archive_dest='{{BACKUP_DIR}}/archive_wals/'"
vb_guc set -c "vacuum_cost_limit=10000"
vb_guc set -c "autovacuum=on"
vb_guc set -c "autovacuum_mode=mix"
vb_guc set -c "autovacuum_max_workers=5"
vb_guc set -c "autovacuum_naptime=20s"
vb_guc set -c "autovacuum_vacuum_cost_delay=10"
vb_guc set -c "autovacuum_vacuum_scale_factor=0.05"
vb_guc set -c "autovacuum_analyze_scale_factor=0.1"
vb_guc set -c "track_sql_count=on"
vb_guc set -c "session_timeout=0"
vb_guc set -c "enable_cbm_tracking=on"
vb_guc set -c "enable_thread_pool=off"
vb_guc set -c "password_encryption_type=0"
vb_guc set -c "password_force_alter=off"
vb_guc set -c "password_effect_time=36500"
vb_guc set -c "failed_login_attempts=10"
vb_guc set -c "remote_read_mode='non_authentication'"
vb_guc set -c "enable_resource_track=on"
vb_guc set -c "instr_unique_sql_count=200000"
vb_guc set -c "enable_auto_clean_unique_sql=on"
vb_guc set -c "enable_wdr_snapshot=on"
vb_guc set -c "asp_retention_days=7"
vb_guc set -c "temp_file_limit='50GB'"
vb_guc set -c "xloginsert_locks=8"
vb_guc set -c "log_lock_waits=on"
vb_guc set -c "behavior_compat_options='display_leading_zero,skip_insert_gs_source,end_month_calculate'"
vb_guc set -c "lc_messages='en_US.utf8'"
vb_guc set -c "lc_monetary='en_US.utf8'"
vb_guc set -c "lc_numeric='en_US.utf8'"
vb_guc set -c "lc_time='en_US.utf8'"
vb_guc set -c "timezone= 'PRC'"
vb_guc set -c "log_timezone= 'PRC'"
vb_guc set -c "wal_level=hot_standby"
vb_guc set -c "hot_standby=on"
vb_guc set -c "max_wal_senders=4"
vb_guc set -c "vastbase_login_info=off"
vb_guc set -c "log_statement='ddl'"
vb_guc set -c "log_line_prefix='%m %r %d %u [%x] [%p]'"
vb_guc set -c "shared_preload_libraries='pg_stat_statements,decoderbufs,jdbc_fdw'"
vb_guc set -c "pg_stat_statements.max=10000"
vb_guc set -c "pg_stat_statements.track=all"
vb_guc set -c "track_activity_query_size=4096"
vb_guc set -c "use_workload_manager=off"
vb_guc set -c "enable_opfusion=off"
vb_guc set -c "idle_in_transaction_session_timeout=30min"
vb_guc set -c "enable_instr_cpu_timer=on"
vb_guc set -c "max_size_for_xlog_prune='100GB'"
vb_guc set -c "enable_slot_log=on"
vb_guc set -c "random_page_cost=1.1"
vb_guc set -c "enable_nestloop=off"
vb_guc set -c "max_compile_functions=2147483647"
vb_guc set -c "most_available_sync=on"
vb_guc set -c "synchronous_commit=local"
vb_guc set -c "num_internal_lock_partitions='CLOG_PART=256,CSNLOG_PART=512,LOG2_LOCKTABLE_PART=4,TWOPHASE_PART=1,FASTPATH_PART=100'"
vb_guc set -c "track_stmt_stat_level='off,L1'"
vb_guc set -c "enable_stmt_track=on"
vb_guc set -c "log_duration=on"
vb_guc set -c "log_min_duration_statement='3s'"
}

SecureAccess

# pg_hba 放行远程连接（单机无 cluster_static_config，用 echo）
grep -q "host all all 0.0.0.0/0 sha256" ${PGDATA}/pg_hba.conf 2>/dev/null || \
echo "host all all 0.0.0.0/0 sha256" >> ${PGDATA}/pg_hba.conf
