#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
装后配置模块
参考 auto_install.sh 中的 post_install_config() 函数
"""

from typing import Dict
from core.command_runner import CommandRunner
from core.expect_handler import ExpectHandler
from utils.logger import get_logger


class PostInstall:
    """装后配置"""
    
    def __init__(self, ssh_executor, config: dict):
        """
        初始化装后配置
        
        Args:
            ssh_executor: SSH 执行器实例
            config: 配置字典
        """
        self.ssh = ssh_executor
        self.config = config
        self.cmd = CommandRunner(ssh_executor)
        self.expect = ExpectHandler(ssh_executor)
        self.logger = get_logger()
        
        # 从配置中提取常用变量
        self.username = config.get('USERNAME', 'vastbase')
        self.data_dir = config.get('DATA_DIR', '/data/vastbase')
        self.backup_dir = config.get('BACKUP_DIR', '/backup/vastbase')
    
    def configure_database_params(self) -> bool:
        """
        配置数据库参数
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始配置数据库参数...")
        
        # 创建 vb_guc_conf.sh 脚本
        script_content = f'''#!/bin/bash
# 数据库参数配置脚本

# 备份 postgresql.conf
cp {self.data_dir}/vastdata/postgresql.conf {self.data_dir}/vastdata/postgresql.conf.$(date +"%Y%m%d")

function SecureAccess(){{
    vb_guc set -I all -N all -c "listen_addresses = '*'"
    vb_guc set -I all -N all -c "password_force_alter=off"
    vb_guc set -I all -N all -c "vastbase_login_info=false"
    vb_guc set -I all -N all -c "session_timeout='30min'"
}}

function WAL(){{
    vb_guc set -I all -N all -c "wal_level=hot_standby"
    vb_guc set -I all -N all -c "full_page_writes=off"
    vb_guc set -I all -N all -c "wal_log_hints=on"
    vb_guc set -I all -N all -c "xloginsert_locks=8"
    vb_guc set -I all -N all -c "advance_xlog_file_num=10"
    vb_guc set -N all -I all -c "archive_mode=on"
    vb_guc set -N all -I all -c "archive_dest='{self.backup_dir}/archive_wals/'"
}}

function replicationAndSlots(){{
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
}}

function dbLog(){{
    vb_guc set -I all -N all -c "log_duration=on"
    vb_guc set -I all -N all -c "log_line_prefix='%m %r %d %u [%x] [%p]'"
    vb_guc set -I all -N all -c "log_checkpoints=on"
    vb_guc set -I all -N all -c "log_statement='ddl'"
    vb_guc set -I all -N all -c "log_lock_waits=on"
    vb_guc set -I all -N all -c "log_timezone= 'PRC'"
}}

function VACUUM(){{
    vb_guc set -I all -N all -c "autovacuum_mode=mix"
    vb_guc set -I all -N all -c "autovacuum_max_workers=5"
    vb_guc set -I all -N all -c "autovacuum_naptime=20s"
    vb_guc set -I all -N all -c "autovacuum_vacuum_cost_delay=10"
    vb_guc set -I all -N all -c "autovacuum_vacuum_scale_factor=0.05"
    vb_guc set -I all -N all -c "autovacuum_analyze_scale_factor=0.02"
    vb_guc set -I all -N all -c "autovacuum_vacuum_threshold=200"
    vb_guc set -I all -N all -c "autovacuum_analyze_threshold=200"
    vb_guc set -I all -N all -c "vacuum_cost_limit=10000"
}}

function perfStats(){{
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
}}

function audit(){{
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
}}

# 执行所有配置函数
SecureAccess
WAL
replicationAndSlots
dbLog
VACUUM
perfStats
audit

echo "数据库参数配置完成"
'''
        
        # 上传脚本
        script_path = f"/home/{self.username}/vb_guc_conf.sh"
        cmd = f"cat > {script_path} << 'EOF'\n{script_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        
        # 赋予执行权限
        self.ssh.execute_sudo(f"chmod +x {script_path}")
        self.ssh.execute_sudo(f"chown {self.username}:{self.username} {script_path}")
        
        # 执行脚本
        self.logger.info("执行数据库参数配置脚本...")
        stdout, stderr, code = self.expect.run_command_as_user(
            self.username,
            f"source ~/.Vastbase && {script_path}",
            timeout=600
        )
        
        if code != 0:
            self.logger.error(f"数据库参数配置失败: {stderr}")
            return False
        
        self.logger.info("数据库参数配置完成")
        
        # 重启数据库以应用参数
        self.logger.info("重启数据库以应用参数...")
        stdout, stderr, code = self.expect.run_command_as_user(
            self.username,
            "source ~/.Vastbase && gs_om -t restart",
            timeout=300
        )
        
        if code != 0:
            self.logger.warning(f"数据库重启失败: {stderr}")
        
        return True
    
    def configure_stats_directory(self) -> bool:
        """
        配置统计数据目录 (tmpfs)
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始配置统计数据目录...")
        
        # 创建 tmpfs 挂载点
        stats_dir = f"{self.data_dir}/stats_temp"
        self.cmd.mkdir(stats_dir, sudo=True)
        self.cmd.chown(stats_dir, self.username, self.username, sudo=True)
        
        # 添加到 fstab
        fstab_entry = f"tmpfs {stats_dir} tmpfs size=512M,mode=1777 0 0"
        
        stdout, stderr, code = self.ssh.execute(f"grep '{stats_dir}' /etc/fstab")
        if code != 0:
            self.ssh.execute_sudo(f"echo '{fstab_entry}' >> /etc/fstab")
            self.logger.info(f"已添加 fstab 条目: {fstab_entry}")
        
        # 挂载 tmpfs
        self.ssh.execute_sudo(f"mount {stats_dir}")
        
        self.logger.info("统计数据目录配置完成")
        return True
    
    def configure_oswatch(self) -> bool:
        """
        配置 OSWatch 监控
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始配置 OSWatch 监控...")
        
        # OSWatch 通常已随数据库安装，这里只是配置启动
        oswatch_dir = f"{self.data_dir}/oswatch"
        
        # 创建目录
        self.cmd.mkdir(oswatch_dir, sudo=True)
        self.cmd.chown(oswatch_dir, self.username, self.username, sudo=True)
        
        # 添加定时任务
        crontab_entry = f"*/10 * * * * source ~/.Vastbase && {self.data_dir}/oswatch/oswatch.sh > /dev/null 2>&1"
        
        # 检查是否已添加
        stdout, stderr, code = self.expect.run_command_as_user(
            self.username,
            "crontab -l"
        )
        
        if "oswatch.sh" not in stdout:
            # 添加定时任务
            self.expect.run_command_as_user(
                self.username,
                f"(crontab -l 2>/dev/null; echo '{crontab_entry}') | crontab -"
            )
            self.logger.info("OSWatch 定时任务已添加")
        else:
            self.logger.info("OSWatch 定时任务已存在")
        
        self.logger.info("OSWatch 监控配置完成")
        return True
    
    def run(self) -> bool:
        """
        执行装后配置
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("=" * 60)
        self.logger.info("开始执行装后配置")
        self.logger.info("=" * 60)
        
        # 交互式选择
        self.logger.info("装后配置选项:")
        self.logger.info("1. 配置数据库参数（需要重启数据库）")
        self.logger.info("2. 配置统计数据目录（tmpfs）")
        self.logger.info("3. 配置 OSWatch 监控")
        self.logger.info("4. 执行所有装后步骤")
        self.logger.info("0. 跳过装后配置")
        
        # 默认执行所有步骤
        steps = [
            ("配置数据库参数", self.configure_database_params),
            ("配置统计数据目录", self.configure_stats_directory),
            ("配置 OSWatch 监控", self.configure_oswatch)
        ]
        
        for step_name, step_func in steps:
            self.logger.info(f"========== {step_name} ==========")
            try:
                if not step_func():
                    self.logger.warning(f"{step_name} 失败，继续执行后续步骤")
            except Exception as e:
                self.logger.error(f"{step_name} 异常: {e}")
        
        self.logger.info("=" * 60)
        self.logger.info("装后配置完成")
        self.logger.info("=" * 60)
        
        return True
