#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
备份配置模块
移植自 db_scripts/auto_backup.sh，通过 SSH 远程执行 vb_probackup 备份初始化
"""

from core.command_runner import CommandRunner
from core.ssh_executor import connect_dbuser
from utils.logger import get_logger

BACKUP_SCRIPT_TEMPLATE = r'''#!/bin/bash

load_backup_environment() {
    local user_home="$HOME"
    local vastbase_rc="$user_home/.Vastbase"
    local bashrc="$user_home/.bashrc"

    [ -f "$vastbase_rc" ] && source "$vastbase_rc" 2>/dev/null
    [ -f "$bashrc" ] && source "$bashrc" 2>/dev/null

    # 非默认用户/1dn 单机：vsql 与 vb_probackup 的默认库名=PGUSER（如 vastbase1），
    # 但 vb_initdb 实例只有 postgres 库 → "database does not exist" → 判主失败走
    # standby 分支（永不做备份）/ backup --stream 连接失败。统一钉死到 postgres。
    export PGDATABASE=postgres

    if [ -z "$GAUSSHOME" ]; then
        # v2.0.11：优先用安装时的真实 HOME_SITE（渲染写死），兼容非默认路径的 cron 环境
        for path in "__HOME_SITE__" "$HOME/vasthome" "/home/__USERNAME__/vasthome"; do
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

primary_or_standby=$(vsql -d postgres --pset=pager=off -q -A -t -c "select case when pg_is_in_recovery()='f' then 'primary' else 'standby' end;")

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
    vsql -d postgres --pset=pager=off -f "$backup_log" -q -A -t -c \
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
        self.logger = get_logger()

        self.username = config.get('USERNAME', 'vastbase')
        # v2.0.13（12-08）：chown 组必须用 GROUPNAME（用户名当组名在组名≠
        # 用户名表单下 invalid group 静默失败）
        self.groupname = config.get('GROUPNAME', self.username)
        self.data_dir = config.get('DATA_DIR', '/data')
        self.pgport = config.get('PGPORT', '5432')
        # v2.0.11：备份脚本环境兜底用（非默认 HOME_SITE 的 cron 环境探测）
        self.home_site = config.get('HOME_SITE', f'/home/{self.username}/vasthome')
        from utils.xml_generator import parse_topology
        self.cm_count, self.dn_count = parse_topology(config.get('MODE', '1dn'))

        backup_cfg = config.get('BACKUP', {})
        self.backup_root = config.get('BACKUP_DIR', '/backup')
        self.backup_dir = f"{self.backup_root}/backup"
        # 探测实际 PGDATA（兼容手动安装/非标准路径，Linux 路径用正斜杠）
        _base = self.data_dir.rstrip("/")
        _vastdata = _base + "/vastdata"
        self.vastdata_path = _vastdata  # 默认
        for _c in [_vastdata, _base]:
            # v2.0.11 改提权：vastdata 目录 dbuser 700，非 root 登录用户 test 不了
            _, _, rc = ssh_executor.execute_sudo('test -f "{}/postgresql.conf"'.format(_c))
            if rc == 0:
                self.vastdata_path = _c
                if _c != _vastdata:
                    self.logger.info("PGDATA 探测：{}（非标准 {}/vastdata）".format(_c, _base))
                break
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

        # 建立 dbuser SSH 会话（gs_preinstall 后优先密钥认证，回退密码认证）
        self.dbuser_ssh = connect_dbuser(ssh_executor, self.username, config, self.logger)

    def close(self):
        """释放 dbuser SSH 会话（幂等）"""
        self.dbuser_ssh.disconnect()

    # ---- helpers ----

    def _dbuser_cmd(self, cmd, timeout=None):
        """通过 dbuser SSH 执行命令，自动 source 环境变量"""
        wrapped = "source ~/.Vastbase 2>/dev/null; source ~/.bashrc 2>/dev/null; {}".format(cmd)
        if timeout:
            return self.dbuser_ssh.execute(wrapped, timeout=timeout)
        return self.dbuser_ssh.execute(wrapped)

    def _check_command(self, name: str) -> bool:
        stdout, _, code = self._dbuser_cmd("command -v {}".format(name))
        return code == 0 and bool(stdout.strip())

    # ---- steps ----

    def cleanup_old_state(self) -> bool:
        self.logger.info("清理旧备份状态...")

        # remove backup dir when any vb_probackup subdirectory exists
        stdout, _, code = self.dbuser_ssh.execute(
            f'[ -d "{self.backup_dir}/backups" ] || [ -d "{self.backup_dir}/wal" ] && echo YES || echo NO'
        )
        if stdout.strip() == "YES":
            self.logger.warning(f"检测到旧备份目录: {self.backup_dir}，清理中...")
            self.ssh.execute_sudo(f"rm -rf {self.backup_dir} {self.backup_log_path}")
            self.logger.info("旧备份目录已清理")
            self._cleanup_crontab()

        # remove old backup instance if vb_probackup is available
        if self._check_command("vb_probackup"):
            stdout, _, _ = self._dbuser_cmd(
                f'vb_probackup show -B "{self.backup_dir}" --instance "{self.instance_name}"'
            )
            if "does not exist" not in stdout and "ERROR" not in stdout:
                self.logger.info(f"删除旧备份实例: {self.instance_name}")
                self._dbuser_cmd(
                    f'vb_probackup del-instance -B "{self.backup_dir}" --instance "{self.instance_name}"'
                )

        self.logger.info("旧备份状态清理完成")
        return True

    def _cleanup_crontab(self):
        self.logger.info("清理旧备份 crontab...")
        # root 用 crontab -u 操作 vastbase 的 crontab（不经 su，最可靠）
        u = self.username
        stdout, _, _ = self.ssh.execute(f"crontab -u {u} -l 2>/dev/null")
        if "vb_backup.sh" not in stdout:
            return
        # v2.0.13（2026-12-08 R8 覆盖安装实测事故）：旧实现把过滤后的 crontab
        # 内容拼进 `echo '{filtered}'` 传给 shell。crontab 里 vb_tool awr 的采样
        # 行自带单引号（/bin/bash -lc '...'），提前闭合外层引号后，行内的
        # >/dev/null 变成 echo 自身的输出重定向 → 送到管道的是【空输入】→
        # `crontab -` 把整个 crontab 清空（om_monitor/OSWatch/core_guard/awr
        # 自愈行全丢，只剩后续 setup_crontab 补回的备份一行）。
        # 修法：管道内 grep -v 过滤——crontab 内容零经过本地字符串拼接，
        # 含引号/重定向符的行也天然安全（与 cleanup_stale_crontabs 同款形态）。
        self.ssh.execute(
            f"crontab -u {u} -l 2>/dev/null | grep -v -F 'vb_backup.sh' | crontab -u {u} -"
        )
        self.logger.info("旧备份 crontab 已清理")

    def init_backup(self) -> bool:
        self.logger.info("初始化备份环境...")

        if not self._check_command("vb_probackup"):
            self.logger.error("vb_probackup 命令未找到，请检查环境变量")
            return False

        # 父级备份根目录可能由 Phase 1 以 700 创建（root 所有），dbuser 无法在其下建子目录。
        # 这里用 root 确保整条父链存在并放开到 755（vastbase 工具约定备份目录可遍历），
        # 再 chown 给 dbuser；之后 backup/backup 子目录改由 dbuser 自己 mkdir，保证 vb_probackup
        # init 时能正常创建 backups/ 等下级目录（规避 Permission denied）。
        self.ssh.execute_sudo(f"mkdir -p {self.backup_root}")
        self.ssh.execute_sudo(f"chmod 755 {self.backup_root}")
        self.ssh.execute_sudo(f"mkdir -p {self.backup_log_path}")
        self.ssh.execute_sudo(
            f"chown -R {self.username}:{self.groupname} {self.backup_root} {self.backup_log_path}"
        )

        # 备份实例目录由 dbuser 自己创建（确保属主与权限正确，vb_probackup init 需可写）。
        # v2.0.13（2026-12-08）：按装机标准 chmod 700——dbuser mkdir 受 umask 影响
        # 落成 755，与其他备份子目录（archive_wals/core_pattern）权限不一致。
        self._dbuser_cmd(f'mkdir -p "{self.backup_dir}" && chmod 700 "{self.backup_dir}"')

        # v2.0.11 改提权检查：vastdata 目录 dbuser 700，非 root 登录用户
        # 裸 test -d 误报"不存在"（实测 23 机 ops 账户 3cm2dn 场景）
        _, _, rc = self.ssh.execute_sudo('test -d "{p}"'.format(p=self.vastdata_path))
        if rc != 0:
            self.logger.error(f"数据库数据目录不存在: {self.vastdata_path}")
            return False

        _, stderr, code = self._dbuser_cmd(f'vb_probackup init -B "{self.backup_dir}"')
        if code != 0:
            self.logger.error(f"初始化备份目录失败: {stderr}")
            return False

        _, stderr, code = self._dbuser_cmd(
            f'vb_probackup add-instance -B "{self.backup_dir}" -D "{self.vastdata_path}" --instance "{self.instance_name}"'
        )
        if code != 0:
            self.logger.error(f"添加备份实例失败: {stderr}")
            return False

        # 安装时立即持久化保留策略+压缩（此前只在生成的 vb_backup.sh 里做，
        # 目录一直停在 0/0/none：初始备份裸跑不压缩，保留策略要等首次 cron
        # 才生效——同事反馈的"单机备份作业有问题"一部分即源于此）。
        _, stderr, code = self._dbuser_cmd(
            f'vb_probackup set-config -B "{self.backup_dir}" --instance "{self.instance_name}" '
            f'--retention-window={self.retention_window} '
            f'--retention-redundancy={self.retention_redundancy} '
            f'--compress-algorithm {self.compress_algorithm} '
            f'--compress-level {self.compress_level} '
            f'--log-level-file=info '
            f'--log-directory="{self.backup_log_path}" '
            f'--log-filename="full_backup-%Y%m%d.log"'
        )
        if code != 0:
            self.logger.warning(f"安装时 set-config 失败（将由备份脚本重试）: {stderr}")
        else:
            self.logger.info(
                "备份策略已持久化: retention={}/{}, compress={}/{}".format(
                    self.retention_redundancy, self.retention_window,
                    self.compress_algorithm, self.compress_level,
                )
            )

        self.logger.info("备份目录和实例初始化完成")
        return True

    def modify_db_params(self) -> bool:
        self.logger.info("配置数据库备份参数...")

        archive_dest = f"{self.backup_dir}/wal/{self.instance_name}/"

        if self._check_command("vb_guc"):
            self.logger.info("使用 vb_guc 修改数据库参数")
            # 集群用 -N all 下发到所有 DN；单机不带 -N all。
            # 注意：构造命令时去掉空 flag，避免 "vb_guc set  -c" 这种多余空格导致的参数解析问题。
            node_flag = "-N all" if self.dn_count > 1 else ""
            # archive_mode 属 PGC_POSTMASTER（需重启生效），用 set 写入；其余用 reload 即时生效。
            guc_cmds = [
                "vb_guc set {} -c \"archive_mode = on\"".format(node_flag).replace("  ", " "),
                "vb_guc reload {} -c \"archive_dest = '{}'\"".format(node_flag, archive_dest).replace("  ", " "),
                "vb_guc reload {} -c \"enable_cbm_tracking = on\"".format(node_flag).replace("  ", " "),
            ]
            for guc_cmd in guc_cmds:
                _, stderr, code = self._dbuser_cmd(guc_cmd, timeout=120)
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

    def validate_backup(self) -> bool:
        self.logger.info("验证备份功能（全备 + 增备）...")

        if not self._check_command("vb_probackup"):
            self.logger.warning("vb_probackup 未找到，跳过备份验证")
            return True

        _, stderr, code = self._dbuser_cmd(
            f'vb_probackup backup -B "{self.backup_dir}" --instance "{self.instance_name}" '
            f'-d vastbase -p {self.pgport} -b full -j {self.job_num}',
            timeout=600,
        )
        if code != 0:
            self.logger.error(f"全备验证失败: {stderr}")
            return False

        _, stderr, code = self._dbuser_cmd(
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
            "__HOME_SITE__": self.home_site,
            "__BACKUP_DIR__": self.backup_dir,
            "__INSTANCE_NAME__": self.instance_name,
            "__BACKUP_LOG_PATH__": self.backup_log_path,
            "__BACKUP_LOG__": self.backup_log,
            "__JOB_NUM__": self.job_num,
            "__RETENTION_WINDOW__": self.retention_window,
            "__RETENTION_REDUNDANCY__": self.retention_redundancy,
            "__WAL_DEPTH__": self.wal_depth,
            "__COMPRESS_ALGORITHM__": self.compress_algorithm,
            "__COMPRESS_LEVEL__": self.compress_level,
        }
        for placeholder, value in replacements.items():
            script = script.replace(placeholder, value)

        script_path = f"{self.backup_log_path}/vb_backup.sh"
        # 提权写文件（避开 su -c 传递大 here-doc 的引号风险），再 chown 给 dbuser。
        # v2.0.11：vbbackup 目录 dbuser 属主，非 root 登录用户裸 cat > 无写权（静默失败）
        upload_cmd = f"cat > {script_path} << 'VB_BACKUP_EOF'\n{script}\nVB_BACKUP_EOF"
        _, _, rc = self.ssh.execute_sudo(upload_cmd)
        if rc != 0:
            self.logger.error(f"备份脚本写入失败: {script_path}")
            return False
        self.ssh.execute_sudo(f"chmod +x {script_path} && chown {self.username}:{self.groupname} {script_path}")

        self.logger.info(f"备份脚本已生成: {script_path}")
        return True

    def setup_crontab(self) -> bool:
        self.logger.info("配置备份 crontab 定时任务...")

        script_path = f"{self.backup_log_path}/vb_backup.sh"
        crontab_entry = f"0 1 * * * sh {script_path} >> {self.crontab_log} 2>&1"

        # crontab -u 是 root 专属命令（v2.0.11 改提权：非 root 登录用户无权 -u，
        # 此前静默失败导致非默认用户定时备份缺失）；here-doc 经 bash -c 提权可靠传递
        u = self.username
        stdout, _, _ = self.ssh.execute_sudo(f"crontab -u {u} -l 2>/dev/null")
        existing = stdout

        # 幂等：已有备份脚本条目则跳过，缺失才追加。
        # 注：DN 日志清理 crontab 已迁移到 PostInstall.configure_log_cleanup（装后处理）
        new_entries = []
        if "vb_backup.sh" not in existing:
            new_entries.append(crontab_entry)

        if not new_entries:
            self.logger.info("备份 crontab 已存在，跳过")
            return True

        # 用 here-doc 把"已有 crontab + 新条目"整体喂给 crontab（提权执行）
        new_block = "\n".join(new_entries)
        install_cmd = (
            f"(crontab -u {u} -l 2>/dev/null; cat <<'CRON_EOF'\n{new_block}\nCRON_EOF\n) | crontab -u {u} -"
        )
        _, _, rc = self.ssh.execute_sudo(install_cmd)
        if rc != 0:
            self.logger.error("备份 crontab 写入失败")
            return False
        self.logger.info("备份 crontab 已添加（备份每天01:00）")
        return True

    def show_backup_result(self) -> bool:
        if self._check_command("vb_probackup"):
            self.logger.info("当前备份信息:")
            stdout, _, _ = self._dbuser_cmd(
                f'vb_probackup show -B "{self.backup_dir}" --instance "{self.instance_name}"'
            )
            for line in stdout.strip().splitlines():
                self.logger.info(f"  {line}")

        stdout, _, _ = self.ssh.execute_sudo(f"crontab -u {self.username} -l 2>/dev/null")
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
