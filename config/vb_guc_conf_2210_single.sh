#!/bin/bash
# 数据库参数配置脚本（2.2.5&2.2.10 单机部署方案v1.4.10）
# 自动生成自官方标准化文档 conf 清单 + 工具模板壳
# v2.0.12：vb_guc→gs_guc -D 形态（2.2.5/2.2.10 文档 0 处 vb_guc，该年代无此二进制）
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
gs_guc set -D ${PGDATA} -c "listen_addresses = '*'"
gs_guc set -D ${PGDATA} -c "max_connections = 1000"
gs_guc set -D ${PGDATA} -c "maintenance_work_mem=64MB"
gs_guc set -D ${PGDATA} -c "shared_buffers=1GB"
gs_guc set -D ${PGDATA} -c "effective_cache_size=6GB"
gs_guc set -D ${PGDATA} -c "max_process_memory=6GB"
gs_guc set -D ${PGDATA} -c "work_mem=2MB"
gs_guc set -D ${PGDATA} -c "cstore_buffers=16MB"
gs_guc set -D ${PGDATA} -c "wal_buffers=16MB"
gs_guc set -D ${PGDATA} -c "archive_mode=on"
gs_guc set -D ${PGDATA} -c "archive_dest='{{BACKUP_DIR}}/archive_wals/'"
gs_guc set -D ${PGDATA} -c "vacuum_cost_limit=10000"
gs_guc set -D ${PGDATA} -c "autovacuum=on"
gs_guc set -D ${PGDATA} -c "autovacuum_mode=mix"
gs_guc set -D ${PGDATA} -c "autovacuum_max_workers=5"
gs_guc set -D ${PGDATA} -c "autovacuum_naptime=20s"
gs_guc set -D ${PGDATA} -c "autovacuum_vacuum_cost_delay=10"
gs_guc set -D ${PGDATA} -c "autovacuum_vacuum_scale_factor=0.05"
gs_guc set -D ${PGDATA} -c "autovacuum_analyze_scale_factor=0.1"
gs_guc set -D ${PGDATA} -c "track_sql_count=on"
gs_guc set -D ${PGDATA} -c "session_timeout=0"
gs_guc set -D ${PGDATA} -c "enable_cbm_tracking=on"
gs_guc set -D ${PGDATA} -c "enable_thread_pool=off"
gs_guc set -D ${PGDATA} -c "password_encryption_type=0"
gs_guc set -D ${PGDATA} -c "password_force_alter=off"
gs_guc set -D ${PGDATA} -c "password_effect_time=36500"
gs_guc set -D ${PGDATA} -c "failed_login_attempts=10"
gs_guc set -D ${PGDATA} -c "remote_read_mode='non_authentication'"
gs_guc set -D ${PGDATA} -c "enable_resource_track=on"
gs_guc set -D ${PGDATA} -c "instr_unique_sql_count=200000"
gs_guc set -D ${PGDATA} -c "enable_auto_clean_unique_sql=on"
gs_guc set -D ${PGDATA} -c "enable_wdr_snapshot=off"  # 标准化建议 off；验收需 on 时由工具 WDR 选项叠加
gs_guc set -D ${PGDATA} -c "asp_retention_days=7"
gs_guc set -D ${PGDATA} -c "temp_file_limit='50GB'"
gs_guc set -D ${PGDATA} -c "xloginsert_locks=8"
gs_guc set -D ${PGDATA} -c "log_lock_waits=on"
gs_guc set -D ${PGDATA} -c "behavior_compat_options='display_leading_zero,skip_insert_gs_source,end_month_calculate'"
gs_guc set -D ${PGDATA} -c "lc_messages='en_US.utf8'"
gs_guc set -D ${PGDATA} -c "lc_monetary='en_US.utf8'"
gs_guc set -D ${PGDATA} -c "lc_numeric='en_US.utf8'"
gs_guc set -D ${PGDATA} -c "lc_time='en_US.utf8'"
gs_guc set -D ${PGDATA} -c "timezone= 'PRC'"
gs_guc set -D ${PGDATA} -c "log_timezone= 'PRC'"
gs_guc set -D ${PGDATA} -c "wal_level=hot_standby"
gs_guc set -D ${PGDATA} -c "hot_standby=on"
gs_guc set -D ${PGDATA} -c "max_wal_senders=4"
gs_guc set -D ${PGDATA} -c "vastbase_login_info=off"
gs_guc set -D ${PGDATA} -c "log_statement='ddl'"
gs_guc set -D ${PGDATA} -c "log_line_prefix='%m %r %d %u [%x] [%p]'"
gs_guc set -D ${PGDATA} -c "shared_preload_libraries='pg_stat_statements,decoderbufs,jdbc_fdw'"
gs_guc set -D ${PGDATA} -c "pg_stat_statements.max=10000"
gs_guc set -D ${PGDATA} -c "pg_stat_statements.track=all"
gs_guc set -D ${PGDATA} -c "track_activity_query_size=4096"
gs_guc set -D ${PGDATA} -c "use_workload_manager=off"
gs_guc set -D ${PGDATA} -c "enable_opfusion=off"
gs_guc set -D ${PGDATA} -c "idle_in_transaction_session_timeout=30min"
gs_guc set -D ${PGDATA} -c "enable_instr_cpu_timer=on"
gs_guc set -D ${PGDATA} -c "max_size_for_xlog_prune='100GB'"
gs_guc set -D ${PGDATA} -c "enable_slot_log=on"
gs_guc set -D ${PGDATA} -c "random_page_cost=1.1"
gs_guc set -D ${PGDATA} -c "enable_nestloop=off"
gs_guc set -D ${PGDATA} -c "max_compile_functions=2147483647"
gs_guc set -D ${PGDATA} -c "most_available_sync=on"
gs_guc set -D ${PGDATA} -c "synchronous_commit=local"
gs_guc set -D ${PGDATA} -c "num_internal_lock_partitions='CLOG_PART=256,CSNLOG_PART=512,LOG2_LOCKTABLE_PART=4,TWOPHASE_PART=1,FASTPATH_PART=100'"
gs_guc set -D ${PGDATA} -c "track_stmt_stat_level='off,L1'"
gs_guc set -D ${PGDATA} -c "enable_stmt_track=on"
gs_guc set -D ${PGDATA} -c "log_duration=on"
gs_guc set -D ${PGDATA} -c "log_min_duration_statement='3s'"
gs_guc set -D ${PGDATA} -c "enable_ustore=off"  # v1.4.13 新增
}

SecureAccess

# pg_hba 放行远程连接（单机无 cluster_static_config，用 echo）
grep -q "host all all 0.0.0.0/0 md5" ${PGDATA}/pg_hba.conf 2>/dev/null || \
echo "host all all 0.0.0.0/0 md5" >> ${PGDATA}/pg_hba.conf  # 2210 老文档 md5（password_encryption_type=0）
