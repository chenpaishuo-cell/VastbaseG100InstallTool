#!/bin/bash
# 数据库参数配置脚本

# 探测实际 PGDATA（兼容正常安装 {DATA_DIR}/vastdata 和手动安装 DATA_DIR 直接含 postgresql.conf）
detect_pgdata() {
    local pgdata="{{DATA_DIR}}/vastdata"
    if [ ! -f "${pgdata}/postgresql.conf" ] && [ -f "{{DATA_DIR}}/postgresql.conf" ]; then
        pgdata="{{DATA_DIR}}"
    fi
    echo "$pgdata"
}
PGDATA=$(detect_pgdata)

# 备份 postgresql.conf
cp "${PGDATA}/postgresql.conf" "${PGDATA}/postgresql.conf.$(date +"%Y%m%d")"

function SecureAccess(){
    vb_guc set -I all -N all -c "listen_addresses = '*'"
    vb_guc set -I all -N all -c "password_force_alter=off"
    vb_guc set -I all -N all -c "vastbase_login_info=false"
    vb_guc set -I all -N all -c "session_timeout=0"
    # 放行远程连接（pg_hba）：允许任意 IP 以 sha256 连接。生产环境请按实际网段收紧。
    gs_guc set -I all -N all -h "host all all 0.0.0.0/0 sha256"
}

function WAL(){
    vb_guc set -I all -N all -c "enable_cbm_tracking=on"
    vb_guc set -I all -N all -c "wal_level=hot_standby"
    vb_guc set -I all -N all -c "full_page_writes=off"
    vb_guc set -I all -N all -c "wal_log_hints=on"
    vb_guc set -I all -N all -c "xloginsert_locks=8"
    vb_guc set -I all -N all -c "advance_xlog_file_num=10"
    vb_guc set -N all -I all -c "archive_mode=on"
}

function replicationAndSlots(){
    vb_guc set -I all -N all -c "wal_keep_segments=128"
    vb_guc set -I all -N all -c "max_wal_senders=8"
    vb_guc set -I all -N all -c "most_available_sync=on"
    vb_guc set -I all -N all -c "catchup2normal_wait_time=0"
    vb_guc set -I all -N all -c "wal_receiver_timeout=60s"
    vb_guc set -I all -N all -c "sync_config_strategy=none_node"
    vb_guc set -I all -N all -c "wal_sender_timeout=10s"
    vb_guc set -I all -N all -c "synchronous_commit=on"
    vb_guc set -I all -N all -c "synchronous_standby_names = '*'"
    vb_guc set -N all -I all -c "enable_slot_log=on"
    # recovery_optimization_mask 全部禁用（规避备库回放异常，2026-07-07）
    vb_guc set -I all -N all -c "recovery_optimization_mask='0,0,0,0,0,0,0,0'"
}

function dbLog(){
    vb_guc set -I all -N all -c "log_duration=on"
    vb_guc set -I all -N all -c "log_line_prefix='%m %r %d %u [%x] [%p]'"
    vb_guc set -I all -N all -c "log_checkpoints=on"
    vb_guc set -I all -N all -c "log_statement='ddl'"
    vb_guc set -I all -N all -c "log_lock_waits=on"
    vb_guc set -I all -N all -c "log_timezone= 'PRC'"
}

function VACUUM(){
    vb_guc set -I all -N all -c "autovacuum_mode=mix"
    vb_guc set -I all -N all -c "autovacuum_max_workers=5"
    vb_guc set -I all -N all -c "autovacuum_naptime=20s"
    vb_guc set -I all -N all -c "autovacuum_vacuum_cost_delay=10"
    vb_guc set -I all -N all -c "autovacuum_vacuum_scale_factor=0.05"
    vb_guc set -I all -N all -c "autovacuum_analyze_scale_factor=0.02"
    vb_guc set -I all -N all -c "autovacuum_vacuum_threshold=200"
    vb_guc set -I all -N all -c "autovacuum_analyze_threshold=200"
    vb_guc set -I all -N all -c "vacuum_cost_limit=10000"
}

function perfStats(){
    vb_guc set -I all -N all -c "enable_stmt_track=on"
    vb_guc set -I all -N all -c "enable_resource_track=on"
    vb_guc set -I all -N all -c "enable_wdr_snapshot=on"
    vb_guc set -I all -N all -c "enable_auto_clean_unique_sql=on"
    vb_guc set -I all -N all -c "instr_unique_sql_count=200000"
    vb_guc set -I all -N all -c "track_stmt_stat_level='off,L1'"
    vb_guc set -I all -N all -c "log_min_duration_statement=3s"
    vb_guc set -I all -N all -c "track_activities=on"
    vb_guc set -I all -N all -c "track_activity_query_size=4096"
    vb_guc set -N all -I all -c "track_sql_count=on"
    vb_guc set -I all -N all -c "enable_instr_rt_percentile=off"
    vb_guc set -I all -N all -c "enable_opfusion=off"
    # 高风险参数调整（2026-07-07）：
    # vb_auto_analyze_stmt_track=off（原 full 有宕库风险，3.0.9 PSU1）
    vb_guc set -I all -N all -c "vb_auto_analyze_stmt_track=off"
    # enable_pbe_optimization=off（高并发/复杂查询 PBE 可能计划缓存失效）
    vb_guc set -I all -N all -c "enable_pbe_optimization=off"
    # rewrite_rule 移除 naaj_optimizer（可能影响特定查询执行计划）
    vb_guc set -I all -N all -c "rewrite_rule='magicset,pullup_empty_from_list_subquery,not_in_null_elimination,enable_any_sublink_pullup_enhanced'"
}

function audit(){
    vb_guc set -N all -I all -c "audit_enabled=off"
    vb_guc set -N all -I all -c "audit_login_logout=7"
    vb_guc set -N all -I all -c "audit_grant_revoke=1"
    vb_guc set -N all -I all -c "audit_database_process=0"
    vb_guc set -N all -I all -c "audit_user_locked=0"
    vb_guc set -N all -I all -c "audit_user_violation=0"
    vb_guc set -N all -I all -c "audit_system_object=0"
    vb_guc set -N all -I all -c "audit_set_parameter=0"
    vb_guc set -N all -I all -c "audit_xid_info=0"
    vb_guc set -N all -I all -c "audit_resource_policy=off"
    vb_guc set -N all -I all -c "audit_file_remain_time=7"
    vb_guc set -N all -I all -c "audit_space_limit=5GB"
    # audit_directory_size 提升至 1GB（原 128MB 易写满夯库，2026-07-07）
    vb_guc set -N all -I all -c "audit_directory_size=1048576"
}

# 执行所有配置函数
SecureAccess
WAL
replicationAndSlots
dbLog
VACUUM
perfStats
audit

echo "数据库参数配置完成"
