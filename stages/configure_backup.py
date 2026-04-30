#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
备份配置模块
移植自 db_scripts/auto_backup.sh，通过 SSH 远程执行 vb_probackup 备份初始化
"""

from core.command_runner import CommandRunner
from core.expect_handler import ExpectHandler
from utils.logger import get_logger

BACKUP_SCRIPT_TEMPLATE = r'''#!/bin/bash

load_backup_environment() {
    local user_home="$HOME"
    local vastbase_rc="$user_home/.Vastbase"
    local bashrc="$user_home/.bashrc"

    [ -f "$vastbase_rc" ] && source "$vastbase_rc" 2>/dev/null
    [ -f "$bashrc" ] && source "$bashrc" 2>/dev/null

    if [ -z "$GAUSSHOME" ] && [ -z "$HOME_SITE" ]; then
        for path in "$HOME/vasthome" "/home/__USERNAME__/vasthome"; do
            if [ -d "$path/bin" ] && [ -f "$path/bin/vb_probackup" ]; then
                export GAUSSHOME="$path"
                export PATH="$path/bin:$PATH"
                export LD_LIBRARY_PATH="$path/lib:${LD_LIBRARY_PATH:-}"
                break
            fi
        done
    fi

    if ! command -v vb_probackup &>/dev/null; then
        echo "$(date +'%Y-%m-%d %H:%M:%S') ERROR: vb_probackup not found" >> "__BACKUP_LOG__"
        exit 1
    fi
}

load_backup_environment

backup_path="__BACKUP_DIR__"
instance_name="__INSTANCE_NAME__"
backup_log_path="__BACKUP_LOG_PATH__"
backup_log="__BACKUP_LOG__"
node_log="__BACKUP_LOG_PATH__/db_node.log"
job_num="__JOB_NUM__"
retention_window="__RETENTION_WINDOW__"
retention_redundancy="__RETENTION_REDUNDANCY__"
wal_depth="__WAL_DEPTH__"
compress_algorithm="__COMPRESS_ALGORITHM__"
compress_level="__COMPRESS_LEVEL__"

cur_time=$(date +'%Y-%m-%d %H:%M:%S')
week_day=$(date +%w)
first_full_day=0

primary_or_standby=$(vsql --pset=pager=off -q -A -t -c "select case when pg_is_in_recovery()='f' then 'primary' else 'standby' end;")

mkdir -p "$backup_log_path"
[ ! -f "$node_log" ] && { touch "$node_log"; echo "$cur_time,init_time,none" >> "$node_log"; }

backup_policy() {
    vb_probackup set-config -B "$backup_path" --instance "$instance_name" \
        --retention-window="$retention_window" \
        --retention-redundancy="$retention_redundancy" \
        --compress-algorithm "$compress_algorithm" \
        --compress-level "$compress_level" \
        --log-level-file=info \
        --log-directory="$backup_log_path" \
        --log-filename="full_backup-%Y%m%d.log"
}

full_backup() {
    vb_probackup backup -B "$backup_path" --instance "$instance_name" --stream -b full -j "$job_num"
}

incre_backup() {
    vb_probackup backup -B "$backup_path" --instance "$instance_name" --stream -b PTRACK -j "$job_num"
}

delete_backup_wal() {
    vb_probackup delete -B "$backup_path" --instance "$instance_name" \
        --delete-expired --delete-wal --wal-depth "$wal_depth"
}

show_backup() {
    vb_probackup show -B "$backup_path" --instance "$instance_name"
}

clean_cbm() {
    cbm_lsn=$(vb_probackup show -B "$backup_path" --instance "$instance_name" --format=json | \
              grep start-lsn | tail -1 | sed -e 's/"//g' -e 's/,//g' -e 's/ //g' | awk -F ":" '{print $2}')
    vsql vastbase --pset=pager=off -f "$backup_log" -q -A -t -c \
         "select clock_timestamp()::timestamp(0) ||',clean_cbm,'||pg_cbm_recycle_file('$cbm_lsn');"
}

yest_result=$(tail -1 "$node_log" | awk -F "," '{print $3}')

backup_policy >> "$backup_log"

if [ "$primary_or_standby" == 'primary' ]; then
    if [ "$yest_result" != 'full_backup' ]; then
        if [ "$week_day" == "$first_full_day" ]; then
            { echo "$cur_time,Starting clean cbm info"; clean_cbm; echo "$cur_time,End clean cbm info"; } >> "$backup_log"
            { echo "$cur_time,Starting Full Backup"; full_backup; echo "$cur_time,End Full Backup"; } >> "$backup_log"
            echo "$cur_time,$primary_or_standby,full_backup" >> "$node_log"
            sleep 1
            { echo "$cur_time,Starting Delete Backup and Wal"; delete_backup_wal; echo "$cur_time,End Delete Backup and Wal"; } >> "$backup_log"
            sleep 1
            show_backup >> "$backup_log"
        else
            if [ "$yest_result" == 'incre_backup' ]; then
                { echo "$cur_time,Starting clean cbm info"; clean_cbm; echo "$cur_time,End clean cbm info"; } >> "$backup_log"
                { echo "$cur_time,Starting incremental page backup"; incre_backup; echo "$cur_time,End incremental page backup"; } >> "$backup_log"
                echo "$cur_time,$primary_or_standby,incre_backup" >> "$node_log"
                sleep 1
                { echo "$cur_time,Starting Delete Backup and Wal"; delete_backup_wal; echo "$cur_time,End Delete Backup and Wal"; } >> "$backup_log"
                sleep 1
            else
                { echo "$cur_time,Starting Full Backup"; full_backup; echo "$cur_time,End Full Backup"; } >> "$backup_log"
                echo "$cur_time,$primary_or_standby,full_backup" >> "$node_log"
                show_backup >> "$backup_log"
            fi
        fi
    else
        { echo "$cur_time,Starting incremental page backup"; incre_backup; echo "$cur_time,End incremental page backup"; } >> "$backup_log"
        echo "$cur_time,$primary_or_standby,incre_backup" >> "$node_log"
        sleep 1
        { echo "$cur_time,Starting Delete Backup and Wal"; delete_backup_wal; echo "$cur_time,End Delete Backup and Wal"; } >> "$backup_log"
        sleep 1
        show_backup >> "$backup_log"
    fi
else
    { echo "$cur_time,Starting Delete Backup and Wal"; delete_backup_wal; echo "$cur_time,End Delete Backup and Wal"; } >> "$backup_log"
    echo "$cur_time,$primary_or_standby,delete_backup_wal" >> "$node_log"
    sleep 1
    show_backup >> "$backup_log"
fi
'''


class ConfigureBackup:
    """备份配置（移植自 db_scripts/auto_backup.sh）"""

    def __init__(self, ssh_executor, config: dict):
        self.ssh = ssh_executor
        self.config = config
        self.cmd = CommandRunner(ssh_executor)
        self.expect = ExpectHandler(ssh_executor)
        self.logger = get_logger()

        self.username = config.get('USERNAME', 'vastbase')
        self.data_dir = config.get('DATA_DIR', '/data')
        self.pgport = config.get('PGPORT', '5432')

        backup_cfg = config.get('_BACKUP', {})
        self.backup_root = config.get('BACKUP_DIR', '/backup')
        self.backup_dir = f"{self.backup_root}/backup"
        self.vastdata_path = f"{self.data_dir}/vastdata"
        self.instance_name = backup_cfg.get('instance', 'BACKUP')
        self.backup_log_path = backup_cfg.get('logDir', f'/home/{self.username}/vbbackup')
        self.backup_log = f"{self.backup_log_path}/backup.log"
        self.crontab_log = f"{self.backup_log_path}/crontab.log"
        self.job_num = backup_cfg.get('parallel', '4')
        self.retention_window = backup_cfg.get('retentionDays', '7')
        self.retention_redundancy = backup_cfg.get('fullCopies', '2')
        self.wal_depth = backup_cfg.get('archiveDays', '3')
        self.compress_algorithm = backup_cfg.get('compress', 'zlib')
        self.compress_level = backup_cfg.get('compressLevel', '5')

    # ---- helpers ----

    def _run_as_user(self, command: str, timeout: int = 300):
        return self.expect.run_command_as_user(self.username, command, timeout=timeout)

    def _check_command(self, name: str) -> bool:
        stdout, _, code = self._run_as_user(f"command -v {name}")
        return code == 0 and bool(stdout.strip())

    # ---- steps ----

    def cleanup_old_state(self) -> bool:
        self.logger.info("清理旧备份状态...")

        # remove backup dir only when both backups/ and wal/ subdirs exist
        stdout, _, code = self._run_as_user(
            f'[ -d "{self.backup_dir}/backups" ] && [ -d "{self.backup_dir}/wal" ] && echo YES || echo NO'
        )
        if stdout.strip() == "YES":
            self.logger.warning(f"检测到旧备份目录: {self.backup_dir}，清理中...")
            self.ssh.execute_sudo(f"rm -rf {self.backup_dir} {self.backup_log_path}")
            self.logger.info("旧备份目录已清理")
            self._cleanup_crontab()

        # remove old backup instance if vb_probackup is available
        if self._check_command("vb_probackup"):
            stdout, _, _ = self._run_as_user(
                f'vb_probackup show -B "{self.backup_dir}" --instance "{self.instance_name}"'
            )
            if "does not exist" not in stdout and "ERROR" not in stdout:
                self.logger.info(f"删除旧备份实例: {self.instance_name}")
                self._run_as_user(
                    f'vb_probackup del-instance -B "{self.backup_dir}" --instance "{self.instance_name}"'
                )

        self.logger.info("旧备份状态清理完成")
        return True

    def _cleanup_crontab(self):
        self.logger.info("清理旧备份 crontab...")
        stdout, _, _ = self._run_as_user("crontab -l 2>/dev/null")
        if "vb_backup.sh" not in stdout:
            return
        filtered = "\n".join(
            line for line in stdout.splitlines() if "vb_backup.sh" not in line
        ).strip()
        if filtered:
            self._run_as_user(f"echo '{filtered}' | crontab -")
        else:
            self._run_as_user("crontab -r 2>/dev/null")
        self.logger.info("旧备份 crontab 已清理")

    def init_backup(self) -> bool:
        self.logger.info("初始化备份环境...")

        if not self._check_command("vb_probackup"):
            self.logger.error("vb_probackup 命令未找到，请检查环境变量")
            return False

        self.ssh.execute_sudo(f"mkdir -p {self.backup_dir} {self.backup_log_path}")
        self.ssh.execute_sudo(f"chown -R {self.username}:{self.username} {self.backup_dir} {self.backup_log_path}")

        if not self.cmd.directory_exists(self.vastdata_path):
            self.logger.error(f"数据库数据目录不存在: {self.vastdata_path}")
            return False

        _, stderr, code = self._run_as_user(f'vb_probackup init -B "{self.backup_dir}"')
        if code != 0:
            self.logger.error(f"初始化备份目录失败: {stderr}")
            return False

        _, stderr, code = self._run_as_user(
            f'vb_probackup add-instance -B "{self.backup_dir}" -D "{self.vastdata_path}" --instance "{self.instance_name}"'
        )
        if code != 0:
            self.logger.error(f"添加备份实例失败: {stderr}")
            return False

        self.logger.info("备份目录和实例初始化完成")
        return True

    def modify_db_params(self) -> bool:
        self.logger.info("配置数据库备份参数...")

        archive_dest = f"{self.backup_dir}/wal/{self.instance_name}/"

        if self._check_command("vb_guc"):
            self.logger.info("使用 vb_guc 修改数据库参数")
            from utils.xml_generator import parse_topology
            _, dn_count = parse_topology(self.config.get('MODE', '1dn'))
            node_flag = "-N all" if dn_count > 1 else ""
            for guc_cmd in [
                f'vb_guc set {node_flag} -c "archive_mode = on"',
                f'vb_guc reload {node_flag} -c "archive_dest = \'{archive_dest}\'"',
                f'vb_guc reload {node_flag} -c "enable_cbm_tracking = on"',
            ]:
                _, stderr, code = self._run_as_user(f"source ~/.Vastbase && {guc_cmd}", timeout=120)
                if code != 0:
                    self.logger.error(f"vb_guc 命令失败: {guc_cmd} -> {stderr}")
                    return False
            self.logger.info("数据库参数已通过 vb_guc 修改完成")

        elif self._check_command("vsql"):
            self.logger.warning("vb_guc 未找到，通过 postgresql.conf 修改参数")
            conf_path = f"{self.vastdata_path}/postgresql.conf"

            for setting, value in [
                ("archive_mode", "on"),
                ("archive_dest", f"'{archive_dest}'"),
                ("enable_cbm_tracking", "on"),
            ]:
                sed = f"sed -i 's|^#*{setting} =.*|{setting} = {value}|' {conf_path}"
                self.ssh.execute_sudo(sed)

            self.logger.warning("postgresql.conf 修改完成，需要重启数据库生效")
        else:
            self.logger.error("未找到 vb_guc 或 vsql 命令，无法修改数据库参数")
            return False

        self.logger.info("数据库备份参数配置完成")
        return True

    def restart_database(self) -> bool:
        """重启数据库使 enable_cbm_tracking 生效（POSTMASTER 级参数需要重启）"""
        from utils.xml_generator import parse_topology
        _, dn_count = parse_topology(self.config.get('MODE', '1dn'))

        self.logger.info("重启数据库使 CBM 追踪参数生效...")
        if dn_count > 1:
            _, stderr, code = self._run_as_user(
                "source ~/.Vastbase && gs_om -t restart", timeout=300
            )
        else:
            _, stderr, code = self._run_as_user(
                "source ~/.Vastbase && vb_ctl restart", timeout=300
            )
        if code != 0:
            self.logger.error(f"数据库重启失败: {stderr}")
            return False

        self.logger.info("数据库重启完成，等待就绪...")
        import time
        time.sleep(10)
        return True

    def validate_backup(self) -> bool:
        self.logger.info("验证备份功能（全备 + 增备）...")

        if not self._check_command("vb_probackup"):
            self.logger.warning("vb_probackup 未找到，跳过备份验证")
            return True

        _, stderr, code = self._run_as_user(
            f'vb_probackup backup -B "{self.backup_dir}" --instance "{self.instance_name}" '
            f'-d vastbase -p {self.pgport} -b full -j {self.job_num}',
            timeout=600,
        )
        if code != 0:
            self.logger.error(f"全备验证失败: {stderr}")
            return False

        _, stderr, code = self._run_as_user(
            f'vb_probackup backup -B "{self.backup_dir}" --instance "{self.instance_name}" '
            f'-d vastbase -p {self.pgport} -b ptrack -j {self.job_num}',
            timeout=600,
        )
        if code != 0:
            self.logger.error(f"增量备份验证失败: {stderr}")
            return False

        self.logger.info("备份功能验证完成")
        return True

    def create_backup_script(self) -> bool:
        self.logger.info("生成定时备份脚本...")

        script = BACKUP_SCRIPT_TEMPLATE
        replacements = {
            "__USERNAME__": self.username,
            "__BACKUP_DIR__": self.backup_dir,
            "__INSTANCE_NAME__": self.instance_name,
            "__BACKUP_LOG_PATH__": self.backup_log_path,
            "__BACKUP_LOG__": self.backup_log,
            "__JOB_NUM__": self.job_num,
            "__RETENTION_WINDOW__": self.retention_window,
            "__RETENTION_REDUNDANCY": self.retention_redundancy,
            "__RETENTION_REDUNDANCY__": self.retention_redundancy,
            "__WAL_DEPTH__": self.wal_depth,
            "__COMPRESS_ALGORITHM__": self.compress_algorithm,
            "__COMPRESS_LEVEL__": self.compress_level,
        }
        for placeholder, value in replacements.items():
            script = script.replace(placeholder, value)

        script_path = f"{self.backup_log_path}/vb_backup.sh"
        upload_cmd = f"cat > {script_path} << 'VB_BACKUP_EOF'\n{script}\nVB_BACKUP_EOF"
        self._run_as_user(upload_cmd)
        self._run_as_user(f"chmod +x {script_path}")

        self.logger.info(f"备份脚本已生成: {script_path}")
        return True

    def setup_crontab(self) -> bool:
        self.logger.info("配置备份 crontab 定时任务...")

        script_path = f"{self.backup_log_path}/vb_backup.sh"
        crontab_entry = f"0 1 * * * sh {script_path} >> {self.crontab_log} 2>&1"

        stdout, _, _ = self._run_as_user("crontab -l 2>/dev/null")
        if "vb_backup.sh" in stdout:
            self.logger.info("备份 crontab 已存在，跳过")
            return True

        self._run_as_user(f"(crontab -l 2>/dev/null; echo '{crontab_entry}') | crontab -")
        self.logger.info("备份 crontab 已添加 (每天 01:00)")
        return True

    def show_backup_result(self) -> bool:
        if self._check_command("vb_probackup"):
            self.logger.info("当前备份信息:")
            stdout, _, _ = self._run_as_user(
                f'vb_probackup show -B "{self.backup_dir}" --instance "{self.instance_name}"'
            )
            for line in stdout.strip().splitlines():
                self.logger.info(f"  {line}")

        stdout, _, _ = self._run_as_user("crontab -l 2>/dev/null")
        self.logger.info("当前 crontab:")
        for line in stdout.strip().splitlines():
            self.logger.info(f"  {line}")
        return True

    # ---- entry point ----

    def run(self) -> bool:
        self.logger.info("=" * 60)
        self.logger.info("开始配置数据库备份")
        self.logger.info("=" * 60)

        steps = [
            ("清理旧备份状态", self.cleanup_old_state),
            ("初始化备份目录", self.init_backup),
            ("配置数据库备份参数", self.modify_db_params),
            ("重启数据库", self.restart_database),
            ("验证备份功能", self.validate_backup),
            ("生成定时备份脚本", self.create_backup_script),
            ("配置 crontab 定时任务", self.setup_crontab),
            ("显示备份结果", self.show_backup_result),
        ]

        for step_name, step_func in steps:
            self.logger.info(f"---------- {step_name} ----------")
            try:
                if not step_func():
                    self.logger.error(f"{step_name} 失败")
                    return False
            except Exception as e:
                self.logger.error(f"{step_name} 异常: {e}")
                return False

        self.logger.info("=" * 60)
        self.logger.info("数据库备份配置完成")
        self.logger.info("=" * 60)
        return True
