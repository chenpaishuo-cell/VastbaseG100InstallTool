#!/bin/bash
# 数据库参数配置脚本（2.2.5&2.2.10+Has1.x 集群部署方案v1.8.16） 集群
# 自动生成自官方标准化文档 conf 清单 + 工具模板壳
# v2.0.12 新建：2210 族此前仅有单机脚本。
# 形态说明：2.2.5/2.2.10 官方文档 0 处 vb_guc（gs_guc/手工 conf 时代），
# 故本脚本用 gs_guc -N all -I all 集群形态（在主节点执行，OM 分发全节点）。
# 内存参数按文档 8GB 参考档固定（老族文档无四档内存分支），大内存机器装后手调。
# pg_hba 按老文档用 md5（该年代 password_encryption_type=0 = md5 存储）。

detect_pgdata() {
    local pgdata="{{DATA_DIR}}/vastdata"
    if [ ! -f "${pgdata}/postgresql.conf" ] && [ -f "{{DATA_DIR}}/postgresql.conf" ]; then
        pgdata="{{DATA_DIR}}"
    fi
    echo "$pgdata"
}
PGDATA=$(detect_pgdata)

cp "${PGDATA}/postgresql.conf" "${PGDATA}/postgresql.conf.$(date +"%Y%m%d")"

# CM 磁盘水位阈值（HAS1.x 时代无 cm_ctl 命令则自动跳过）
command -v cm_ctl >/dev/null 2>&1 && cm_ctl set --param --server -k "datastorage_threshold_value_check=99"

function SecureAccess(){
gs_guc set -N all -I all -c "listen_addresses = '*'"
gs_guc set -N all -I all -c "password_force_alter=off"
gs_guc set -N all -I all -c "vastbase_login_info=off"
gs_guc set -N all -I all -c "session_timeout=0"
gs_guc set -N all -I all -c "password_effect_time=36500"
gs_guc set -N all -I all -c "password_encryption_type=0"
gs_guc set -N all -I all -c "failed_login_attempts=10"
gs_guc set -N all -I all -c "remote_read_mode='non_authentication'"
}
function WAL(){
gs_guc set -N all -I all -c "wal_level=hot_standby"
gs_guc set -N all -I all -c "archive_mode=on"
gs_guc set -N all -I all -c "archive_dest='{{BACKUP_DIR}}/archive_wals/'"
gs_guc set -N all -I all -c "xloginsert_locks=8"
gs_guc set -N all -I all -c "max_size_for_xlog_prune='100GB'"
gs_guc set -N all -I all -c "enable_cbm_tracking=on"
}
function replicationAndSlots(){
gs_guc set -N all -I all -c "hot_standby=on"
gs_guc set -N all -I all -c "max_wal_senders=4"
gs_guc set -N all -I all -c "most_available_sync=on"
gs_guc set -N all -I all -c "synchronous_commit=on"
gs_guc set -N all -I all -c "enable_slot_log=on"
gs_guc set -N all -I all -c "recovery_max_workers=1"
gs_guc set -N all -I all -c "replication_type=1"
}
function dbLog(){
gs_guc set -N all -I all -c "log_statement='ddl'"
gs_guc set -N all -I all -c "log_duration=on"
gs_guc set -N all -I all -c "log_line_prefix='%m %r %d %u [%x] [%p]'"
gs_guc set -N all -I all -c "log_lock_waits=on"
gs_guc set -N all -I all -c "log_min_duration_statement='3s'"
gs_guc set -N all -I all -c "log_directory='../pg_log'"
gs_guc set -N all -I all -c "idle_in_transaction_session_timeout=30min"
gs_guc set -N all -I all -c "lc_messages='en_US.utf8'"
gs_guc set -N all -I all -c "lc_monetary='en_US.utf8'"
gs_guc set -N all -I all -c "lc_numeric='en_US.utf8'"
gs_guc set -N all -I all -c "lc_time='en_US.utf8'"
gs_guc set -N all -I all -c "timezone='PRC'"
gs_guc set -N all -I all -c "log_timezone='PRC'"
}
function VACUUM(){
gs_guc set -N all -I all -c "autovacuum=on"
gs_guc set -N all -I all -c "autovacuum_mode=mix"
gs_guc set -N all -I all -c "autovacuum_max_workers=5"
gs_guc set -N all -I all -c "autovacuum_naptime=20s"
gs_guc set -N all -I all -c "autovacuum_vacuum_cost_delay=10"
gs_guc set -N all -I all -c "autovacuum_vacuum_scale_factor=0.05"
gs_guc set -N all -I all -c "autovacuum_analyze_scale_factor=0.1"
gs_guc set -N all -I all -c "vacuum_cost_limit=10000"
}
function perfStats(){
gs_guc set -N all -I all -c "enable_resource_track=on"
gs_guc set -N all -I all -c "enable_instr_cpu_timer=on"
gs_guc set -N all -I all -c "enable_stmt_track=on"
gs_guc set -N all -I all -c "track_sql_count=on"
gs_guc set -N all -I all -c "track_stmt_stat_level='off,L1'"
gs_guc set -N all -I all -c "instr_unique_sql_count=200000"
gs_guc set -N all -I all -c "enable_auto_clean_unique_sql=on"
gs_guc set -N all -I all -c "track_activity_query_size=4096"
gs_guc set -N all -I all -c "enable_wdr_snapshot=off"  # 标准化建议 off；验收需 on 时由工具 WDR 选项叠加
gs_guc set -N all -I all -c "asp_retention_days=7"
}
function otherKeyParams(){
gs_guc set -N all -I all -c "temp_file_limit='50GB'"
gs_guc set -N all -I all -c "behavior_compat_options='display_leading_zero,skip_insert_gs_source,end_month_calculate'"
gs_guc set -N all -I all -c "num_internal_lock_partitions='CLOG_PART=256,CSNLOG_PART=512,LOG2_LOCKTABLE_PART=4,TWOPHASE_PART=1,FASTPATH_PART=100'"
gs_guc set -N all -I all -c "random_page_cost=1.1"
gs_guc set -N all -I all -c "enable_nestloop=off"
gs_guc set -N all -I all -c "enable_opfusion=off"
gs_guc set -N all -I all -c "enable_thread_pool=off"
gs_guc set -N all -I all -c "enable_ustore=off"
gs_guc set -N all -I all -c "use_workload_manager=off"
gs_guc set -N all -I all -c "max_compile_functions=2147483647"
gs_guc set -N all -I all -c "shared_preload_libraries='decoderbufs,jdbc_fdw'"
gs_guc set -N all -I all -c "cstore_buffers=16MB"
# 内存参数（文档 8GB 参考档固定）
gs_guc set -N all -I all -c "maintenance_work_mem=128MB"
gs_guc set -N all -I all -c "shared_buffers=1GB"
gs_guc set -N all -I all -c "effective_cache_size=6GB"
gs_guc set -N all -I all -c "max_process_memory=6GB"
gs_guc set -N all -I all -c "wal_buffers=16MB"
gs_guc set -N all -I all -c "max_connections=1000"
}

WAL
replicationAndSlots
dbLog
VACUUM
perfStats
otherKeyParams
SecureAccess

# pg_hba 放行远程连接（2210 老文档形态：md5）
gs_guc set -h "host all all 0.0.0.0/0 md5"
