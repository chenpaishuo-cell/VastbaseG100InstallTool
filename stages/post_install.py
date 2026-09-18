#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
装后配置模块
参考 auto_install.sh 中的 post_install_config() 函数
"""

import os
from core.command_runner import CommandRunner
from core.ssh_executor import connect_dbuser
from utils.file_transfer import FileTransfer
from utils.logger import get_logger


class PostInstall:
    """装后配置"""

    def __init__(self, ssh_executor, config: dict):
        """
        初始化装后配置

        Args:
            ssh_executor: SSH 执行器实例（root 会话）
            config: 配置字典
        """
        self.ssh = ssh_executor
        self.config = config
        self.cmd = CommandRunner(ssh_executor)
        self.logger = get_logger()
        self.results = {}  # 装后配置各步骤结果（成功/失败/异常）
        self.file_transfer = FileTransfer(ssh_executor, config.get('_PROJECT_ROOT', ''))

        # 从配置中提取常用变量
        self.username = config.get('USERNAME', 'vastbase')
        self.data_dir = config.get('DATA_DIR', '/data/vastbase')
        self.backup_dir = config.get('BACKUP_DIR', '/backup/vastbase')
        from utils.xml_generator import parse_topology
        self.cm_count, self.dn_count = parse_topology(config.get('MODE', '1dn'))
        # 探测实际 PGDATA（兼容正常安装 {DATA_DIR}/vastdata 和手动安装 DATA_DIR 直接含 postgresql.conf）
        self.pgdata = self._detect_pgdata()
        # 建立 dbuser SSH 会话（gs_preinstall 后优先密钥认证，回退密码认证）
        self.dbuser_ssh = connect_dbuser(ssh_executor, self.username, config, self.logger)

    def _detect_pgdata(self):
        """探测实际 PGDATA 路径（Linux 路径，必须用正斜杠拼接）。

        正常工具安装：{DATA_DIR}/vastdata/postgresql.conf 存在 → {DATA_DIR}/vastdata
        手动安装/特殊路径：{DATA_DIR}/postgresql.conf 直接存在 → {DATA_DIR}
        都找不到：回退 {DATA_DIR}/vastdata（保持旧行为）
        """
        base = self.data_dir.rstrip("/")
        vastdata_sub = base + "/vastdata"
        candidates = [vastdata_sub, base]
        for candidate in candidates:
            _, _, code = self.ssh.execute('test -f "{}/postgresql.conf"'.format(candidate))
            if code == 0:
                if candidate != vastdata_sub:
                    self.logger.info(
                        "PGDATA 探测：{}（DATA_DIR 直接含 postgresql.conf，"
                        "非标准 {}/vastdata 结构）".format(candidate, base)
                    )
                return candidate
        self.logger.warning(
            "PGDATA 探测：未找到 postgresql.conf，回退 {}".format(vastdata_sub)
        )
        return vastdata_sub

    def close(self):
        """释放 dbuser SSH 会话（幂等）"""
        self.dbuser_ssh.disconnect()

    def configure_vbadmin_password(self) -> bool:
        """配置 vbadmin 用户密码"""
        password = self.config.get('VBADMIN_PASSWORD', '')
        if not password:
            self.logger.info("未设置 vbadmin 密码，跳过")
            return True

        self.logger.info("配置 vbadmin 密码...")
        port = self.config.get('PGPORT', '5432')
        stdout, stderr, code = self.dbuser_ssh.execute(
            f"source ~/.Vastbase && vsql -d vastbase -p {port} "
            f"-c \"alter user vbadmin password '{password}';\"",
            timeout=60,
        )
        if code != 0:
            self.logger.error(f"vbadmin 密码配置失败: {stderr}")
            return False

        self.logger.info("vbadmin 密码配置完成")
        return True

    def configure_database_params(self) -> bool:
        """
        配置数据库参数

        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始配置数据库参数...")

        # 从模板文件读取脚本内容
        guc_conf = self.config.get('GUC_CONF', 'config/vb_guc_conf.sh')
        if not guc_conf.startswith('config/') or '..' in guc_conf:
            self.logger.error("GUC_CONF 路径不合法: {}".format(guc_conf))
            return False
        template_path = os.path.join(
            self.config.get('_PROJECT_ROOT', ''),
            guc_conf
        )
        with open(template_path, 'r', encoding='utf-8') as f:
            script_content = f.read()
        script_content = script_content.replace('{{DATA_DIR}}', self.data_dir)
        script_content = script_content.replace('{{BACKUP_DIR}}', self.backup_dir)

        # 单机模式去掉 -N all -I all
        if self.dn_count <= 1:
            script_content = script_content.replace(' -N all', '')
            script_content = script_content.replace(' -I all', '')
            # 单机无 cluster_static_config（无 cm），gs_guc 报 malloc 0 失败 →
            # pg_hba 改 echo 直接追加 pg_hba.conf（grep 幂等，参考旧脚本 install_db_conf）
            script_content = script_content.replace(
                'gs_guc set -h "host all all 0.0.0.0/0 sha256"',
                'grep -q "host all all 0.0.0.0/0 sha256" {0}/pg_hba.conf 2>/dev/null || '
                'echo "host all all 0.0.0.0/0 sha256" >> {0}/pg_hba.conf'.format(self.pgdata)
            )
            # vb_guc set -c 单机（去 -N all -I all）需 -D pgdata 定位，否则参数不写入 postgresql.conf.auto
            script_content = script_content.replace(
                'vb_guc set -c', 'vb_guc set -D {} -c'.format(self.pgdata)
            )

        # 上传脚本
        script_path = f"/home/{self.username}/vb_guc_conf.sh"
        cmd = f"cat > {script_path} << 'EOF'\n{script_content}\nEOF"
        self.ssh.execute_sudo(cmd)

        # 赋予执行权限
        self.ssh.execute_sudo(f"chmod +x {script_path}")
        self.ssh.execute_sudo(f"chown {self.username}:{self.username} {script_path}")

        # 语法门禁：bash -n 预检。2026-09-17 客户事故：308/309_single 模板
        # 缺 fi → 脚本 "unexpected end of file" 暴毙 → 40+ 参数一条没写、
        # pg_hba 也没放行，且安装仍显示成功（静默漏配）。此后语法错直接中止。
        stdout, stderr, code = self.ssh.execute(f"bash -n {script_path} 2>&1")
        if code != 0:
            self.logger.error(
                "参数脚本语法错误（中止，防止静默漏配）: {} | 模板: {}".format(
                    (stdout or stderr).strip(), guc_conf
                )
            )
            return False

        # 执行脚本
        self.logger.info("执行数据库参数配置脚本...")
        stdout, stderr, code = self.dbuser_ssh.execute(
            f"source ~/.Vastbase && {script_path}",
            timeout=600
        )

        for line in stdout.strip().splitlines():
            self.logger.debug("[vb_guc_conf] {}".format(line))
        for line in stderr.strip().splitlines():
            self.logger.info("[vb_guc_conf] {}".format(line))

        if code != 0:
            self.logger.error("数据库参数配置失败(rc={}): {}".format(code, stderr.strip()))
            return False

        # 效果复核：关键参数必须已写入 postgresql.conf（防脚本"成功"但没写参）
        conf = f"{self.pgdata}/postgresql.conf"
        stdout, _, _ = self.ssh.execute(
            f"grep -cE '^(session_timeout|password_effect_time|wal_level)' {conf}"
        )
        written = int(stdout.strip() or 0)
        if written < 3:
            self.logger.error(
                "参数复核失败：postgresql.conf 关键参数只命中 {} 处（期望≥3），"
                "脚本可能未真正写入，请检查 [vb_guc_conf] 日志".format(written)
            )
            return False

        self.logger.info("数据库参数配置完成（关键参数复核通过）")

        # 集群模式：分发 pg_hba 0.0.0.0/0 到备 DN 节点（2026-09-18 修复）
        # 根因：gs_guc set -h 只写主节点本地 pg_hba，备节点只有 OM 管理的逐 IP
        # 条目（集群内部通信 OK），外部客户端直连备节点缺全放行条目。
        # 此处在主节点参数配置完成后、重启前，SSH 到各备 DN 追加（幂等）。
        if self.dn_count > 1:
            self._distribute_pg_hba_to_standby()

        # 重启数据库以应用参数
        self.logger.info("重启数据库以应用参数...")
        if self.dn_count <= 1:
            restart_cmd = "source ~/.Vastbase && vb_ctl -D {} restart".format(self.pgdata)
        else:
            # CM 管理的集群用 cm_ctl stop/start（cm_ctl 无 restart 子命令，拆两步）。
            # 用 && 保证 stop 成功后再 start；单 & 是 shell 后台符，会致未停完即 start 冲突。
            restart_cmd = "source ~/.Vastbase && cm_ctl stop && cm_ctl start"
        stdout, stderr, code = self.dbuser_ssh.execute(restart_cmd, timeout=600)

        for line in stdout.strip().splitlines():
            self.logger.info("[restart] {}".format(line))
        for line in stderr.strip().splitlines():
            self.logger.info("[restart] {}".format(line))

        if code != 0:
            self.logger.warning("数据库重启失败(rc={}): {}".format(code, stderr.strip()))

        # 重启后等待数据库就绪（restart 可能因 OOM/资源紧张导致 start 短暂失败，
        # 数据库会自动恢复。循环检查 vsql 连通性，确保后续 vbadmin/precheck 能连上）
        import time as _time
        self.logger.info("等待数据库就绪...")
        ready = False
        for attempt in range(6):
            _time.sleep(10)
            _, _, rc = self.dbuser_ssh.execute(
                "source ~/.Vastbase 2>/dev/null && vsql -d vastbase -p {} "
                "-c 'select 1' >/dev/null 2>&1 && echo READY".format(
                    self.config.get('PGPORT', '5432')),
                timeout=15,
            )
            if rc == 0:
                self.logger.info("数据库已就绪（{}秒后）".format((attempt + 1) * 10))
                ready = True
                break
            self.logger.info("数据库未就绪，{}0秒后重试({}/6)...".format(attempt + 1, attempt + 1))
        if not ready:
            self.logger.warning("数据库重启后 60 秒仍未就绪，后续操作可能失败")
        else:
            self.logger.info("数据库重启完成")

        # 集群模式查询各节点状态
        if self.dn_count > 1:
            stdout, stderr, _ = self.dbuser_ssh.execute(
                "source ~/.Vastbase && cm_ctl query", timeout=60
            )
            for line in stdout.strip().splitlines():
                self.logger.info("[query] {}".format(line))

        return True

    def _distribute_pg_hba_to_standby(self):
        """集群模式：将 pg_hba 0.0.0.0/0 sha256 分发到备 DN 节点。

        gs_guc set -h 只写主节点本地 pg_hba.conf；备节点由 OM 管理的条目
        仅覆盖集群内部通信 IP，外部客户端直连备节点缺全放行。
        此处 SSH 到各备 DN 节点追加（grep 幂等）。
        """
        from core.ssh_executor import SSHExecutor as _SSH

        cluster_ips = self.config.get('CLUSTER_IP', [])
        dn_ips = cluster_ips[:max(self.dn_count, 1)]
        primary_ip = dn_ips[0] if dn_ips else ""
        pg_hba_line = "host all all 0.0.0.0/0 sha256"
        pgdata = self.pgdata  # 集群各节点 PGDATA 结构一致（同一 XML 生成）

        root_pw = self.config.get('ROOT_PASSWORD', '')
        if isinstance(root_pw, list):
            root_pw = root_pw[0] if root_pw else ''

        ssh_ports = self.config.get('SSH_PORTS', [])
        distributed = 0
        for standby_ip in dn_ips[1:]:
            if standby_ip == primary_ip or standby_ip == self.ssh.host:
                continue
            try:
                idx = cluster_ips.index(standby_ip)
                port = int(ssh_ports[idx]) if idx < len(ssh_ports) and ssh_ports[idx] else 22
            except (ValueError, IndexError):
                port = 22
            standby_ssh = _SSH(host=standby_ip, port=port, username="root",
                               password=root_pw, timeout=30)
            if not standby_ssh.connect():
                self.logger.warning(
                    "pg_hba 分发：备节点 {} SSH 连接失败，跳过".format(standby_ip))
                continue
            try:
                cmd = (f'grep -q "{pg_hba_line}" {pgdata}/pg_hba.conf 2>/dev/null || '
                       f'echo "{pg_hba_line}" >> {pgdata}/pg_hba.conf')
                _, stderr, code = standby_ssh.execute_sudo(cmd)
                if code != 0:
                    self.logger.warning(
                        "pg_hba 分发到 {} 失败: {}".format(standby_ip, (stderr or '').strip()))
                else:
                    # 复核
                    stdout, _, rc = standby_ssh.execute(
                        f'grep -c "{pg_hba_line}" {pgdata}/pg_hba.conf')
                    if rc == 0 and stdout.strip() != "0":
                        distributed += 1
                        self.logger.info(
                            "pg_hba 0.0.0.0/0 已分发到备节点: {}".format(standby_ip))
                    else:
                        self.logger.warning(
                            "pg_hba 分发到 {} 复核失败".format(standby_ip))
            finally:
                standby_ssh.disconnect()
        if distributed > 0:
            self.logger.info(
                "pg_hba 备节点分发完成: {}/{} 节点".format(distributed, len(dn_ips) - 1))

    def configure_stats_directory(self) -> bool:
        """
        配置统计数据目录 (tmpfs) —— 标准化方案。

        每节点独立执行：
          1. 独立 tmpfs 挂载点 /stat_tmp（不耦合 PGDATA，避免与数据目录相互遮蔽）
          2. mkdir pg_stat_tmp 子目录（关键：数据库不主动创建 stats_temp_directory，
             必须预建，否则报 "...pg_stat_tmp/pgstat.tmp: No such file"）
          3. fstab 开机挂载 + systemd set_tmpfs_owner 开机 chown vastbase
             （tmpfs 重启后 owner 重置为 root，必须 systemd 兜底，否则重启后 vastbase 写不进）
          4. gs_guc reload stats_temp_directory=/stat_tmp/pg_stat_tmp

        路径/大小可经 config 覆盖：STATS_TEMP_ROOT（默认 /stat_tmp）、STATS_TEMP_SIZE（默认 1G）。
        """
        self.logger.info("开始配置统计数据目录（标准化 /stat_tmp tmpfs）...")

        stats_root = self.config.get('STATS_TEMP_ROOT', '/stat_tmp')   # tmpfs 挂载点
        stats_dir = f"{stats_root}/pg_stat_tmp"                         # stats_temp_directory 指向
        size = self.config.get('STATS_TEMP_SIZE', '1G')
        u, g = self.username, self.username

        # 1. 建挂载点 /stat_tmp（仅挂载点本身；pg_stat_tmp 必须在 mount 之后建，
        #    否则 mount tmpfs 会遮蔽磁盘上预建的 pg_stat_tmp）
        self.cmd.mkdir(stats_root, sudo=True)

        # 2. fstab 开机挂载 tmpfs
        fstab_entry = f"tmpfs {stats_root} tmpfs defaults,size={size},noatime 1 1"
        stdout, _, code = self.ssh.execute(
            f"grep -qsE '^[^#]*[[:space:]]{stats_root}[[:space:]]' /etc/fstab"
        )
        if code != 0:
            self.ssh.execute_sudo(f"echo '{fstab_entry}' >> /etc/fstab")
            self.logger.info(f"已添加 fstab: {fstab_entry}")

        # 3. 立即挂载（首次无需重启）
        self.ssh.execute_sudo(f"mount {stats_root} 2>/dev/null || true")

        # 3.5 mount 之后在 tmpfs 上建 pg_stat_tmp 子目录 + chown vastbase。
        #     关键：必须在 mount 之后（否则被 tmpfs 遮蔽）；数据库不主动创建 stats_temp_directory。
        #     tmpfs 重启清空，由下面 systemd 兜底重建。
        self.cmd.mkdir(stats_dir, sudo=True)
        self.cmd.chown(stats_dir, u, g, sudo=True)
        # chmod 1777 消除 mkdir→chown 过渡窗口的 Permission denied
        # （gs_guc reload 后 BACKEND 立即抢写，若 owner 尚未 chown 到 vastbase 则报错）
        self.ssh.execute_sudo(f"chmod 1777 {stats_dir}")

        # 4. systemd set_tmpfs_owner.service —— tmpfs 重启后清空 + owner 归 root，
        #    开机自动 mkdir pg_stat_tmp + chown vastbase（数据库启动前确保目录就绪）。
        #    Type=oneshot 支持多条 ExecStart 顺序执行。
        service_content = (
            "[Unit]\n"
            "Description=Set tmpfs mount point owner to Vastbase\n"
            "After=local-fs.target\n"
            "Requires=local-fs.target\n"
            "[Service]\n"
            "Type=oneshot\n"
            f"ExecStart=/bin/mkdir -p {stats_dir}\n"
            f"ExecStart=/bin/chown -R {u}:{g} {stats_root}\n"
            f"ExecStart=/bin/chmod 1777 {stats_dir}\n"
            "[Install]\n"
            "WantedBy=multi-user.target\n"
        )
        svc = "set_tmpfs_owner"
        self.ssh.execute_sudo(
            f"cat > /etc/systemd/system/{svc}.service << 'EOF'\n{service_content}EOF"
        )
        self.ssh.execute_sudo("systemctl daemon-reload")
        self.ssh.execute_sudo(f"systemctl enable {svc} 2>/dev/null || true")
        self.ssh.execute_sudo(f"systemctl start {svc}")

        # 5. 首次 chown（systemd 已做，这里兜底确保当前 vastbase 可写）
        self.cmd.chown(stats_root, u, g, sudo=True)

        # 6. gs_guc reload stats_temp_directory（每节点本地 reload，集群/单机通用）
        pgdata = self.pgdata
        stdout, stderr, code = self.dbuser_ssh.execute(
            f"source ~/.Vastbase && gs_guc reload -D {pgdata} "
            f"-c \"stats_temp_directory='{stats_dir}'\"",
            timeout=60
        )
        if code != 0:
            self.logger.warning("gs_guc reload rc={}: {}".format(code, stderr.strip()))
        else:
            self.logger.info(f"stats_temp_directory='{stats_dir}' 已生效")

        self.logger.info("统计数据目录配置完成")
        return True

    def configure_systemd(self) -> bool:
        """生成 vastbase systemd 服务文件并启用"""
        self.logger.info("配置 vastbase systemd 服务...")

        home_site = self.config.get('HOME_SITE', f'/home/{self.username}/vasthome')
        data_dir = self.config.get('DATA_DIR', '/data')
        service_file = self.config.get('SERVICE_FILE', '/usr/lib/systemd/system/vastbase.service')

        # detect arch for JRE lib path
        stdout, _, _ = self.ssh.execute("uname -m")
        arch = stdout.strip()
        jre_arch = "amd64" if arch in ("x86_64", "amd64") else "aarch64"

        # get total memory in KB for LimitCORE
        stdout, _, _ = self.ssh.execute("awk '/MemTotal/ {print $2}' /proc/meminfo")
        mem_total_kb = stdout.strip() or "33554432"

        ld_path = f"{home_site}/lib:{home_site}/jre/lib/{jre_arch}:{home_site}/jre/lib/{jre_arch}/server"
        vastdata = self.pgdata

        service_content = f"""[Unit]
Description=Vastbase G100 server
After=network.target network-online.target

[Service]
Environment="LD_LIBRARY_PATH={ld_path}"
Environment="GAUSSHOME={home_site}"
Environment="LANG=en_US.UTF-8"
Type=forking
Restart=always
RestartSec=3
User={self.username}
LimitNOFILE=1000000
LimitNPROC=infinity
LimitSTACK=infinity
LimitCORE={mem_total_kb}
LimitMEMLOCK=infinity
OOMScoreAdjust=-1000
ExecStart={home_site}/bin/vb_ctl -t 3600 -D {vastdata} start
ExecStop={home_site}/bin/vb_ctl -t 3600 -D {vastdata} stop
TimeoutSec=3600

[Install]
WantedBy=multi-user.target
"""

        cmd = f"cat > {service_file} << 'EOF'\n{service_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        self.ssh.execute_sudo("systemctl daemon-reload")
        self.ssh.execute_sudo("systemctl enable vastbase.service")

        self.logger.info(f"systemd 服务已配置: {service_file}")
        return True

    def configure_oswatch(self) -> bool:
        """部署 OSWatch 并配置 crontab 自拉起"""
        self.logger.info("开始配置 OSWatch...")
        oswbb_pkg = self.config.get('PACKAGE_OSWBB', '')
        oswbb_home = f"{self.backup_dir}/oswbb"

        # 上传并解压 oswbb 包
        if oswbb_pkg:
            if self.file_transfer.check_local_file(oswbb_pkg):
                self.logger.info(f"上传 OSWatch 包: {oswbb_pkg}")
                success, msg = self.file_transfer.upload(oswbb_pkg, f'{oswbb_home}.tar')
                if not success:
                    self.logger.warning(f"OSWatch 包上传失败: {msg}")
                else:
                    parent = self.backup_dir
                    self.ssh.execute_sudo(f"rm -rf {oswbb_home}")
                    self.ssh.execute_sudo(f"mkdir -p {parent} && tar xf {oswbb_home}.tar -C {parent}")
                    self.ssh.execute_sudo(f"rm -f {oswbb_home}.tar")
                    self.ssh.execute_sudo(f"chmod +x {oswbb_home}/scripts/checkOSWatch.sh {oswbb_home}/startOSWbb.sh")
                    # 修改 checkOSWatch.sh 中的 checkPath 为实际部署路径
                    self.ssh.execute_sudo(
                        f"sed -i 's|^checkPath=.*|checkPath={oswbb_home}|' "
                        f"{oswbb_home}/scripts/checkOSWatch.sh"
                    )
                    self.ssh.execute_sudo(f"chown -R {self.username}:{self.username} {oswbb_home}")

                    # 集群模式：生成 private.net（节点网络监控）
                    if self.dn_count > 1:
                        node_names = self.config.get('NODE_NAMES', [])
                        if node_names:
                            lines = ["#!/bin/sh"]
                            for name in node_names:
                                lines.append(
                                    f"echo \"$(date +'%Y-%m-%d %H:%M:%S') "
                                    f"$(traceroute -r -F {name} | grep -v '^traceroute' "
                                    f"| tr '\\n' ' ')\""
                                )
                            lines.append("rm locks/lock.file")
                            private_net = '\n'.join(lines) + '\n'
                            cmd = f"cat > {oswbb_home}/private.net << 'EOF'\n{private_net}\nEOF"
                            self.ssh.execute_sudo(cmd)
                            self.ssh.execute_sudo(
                                f"chmod +x {oswbb_home}/private.net && "
                                f"chown {self.username}:{self.username} {oswbb_home}/private.net"
                            )
                            self.logger.info(f"private.net 已生成 ({self.dn_count} 节点)")

                    self.logger.info("OSWatch 包部署完成")
            else:
                self.logger.warning(f"OSWatch 包不存在: {oswbb_pkg}")

        # crontab 自拉起
        crontab_entry = (
            "## Monitor OSWatch every 5 minutes\n"
            f"*/5 * * * * sh {oswbb_home}/scripts/checkOSWatch.sh "
            f"1> {oswbb_home}/scripts/checkOSWatch.sh.out 2>&1"
        )

        # root 用 crontab -u 操作 vastbase 的 crontab（不经 su，最可靠）
        u = self.username
        stdout, _, _ = self.ssh.execute(f"crontab -u {u} -l 2>/dev/null")

        if "checkOSWatch.sh" not in stdout:
            self.ssh.execute(
                f"(crontab -u {u} -l 2>/dev/null; cat <<'OSW_EOF'\n{crontab_entry}\nOSW_EOF\n) | crontab -u {u} -"
            )
            self.logger.info("OSWatch crontab 已添加")
        else:
            self.logger.info("OSWatch crontab 已存在")

        self.logger.info("OSWatch 配置完成")
        return True

    def configure_vb_tool(self) -> bool:
        """部署 vb_tool 运维工具到用户 home 目录。

        上传 packages/vb_tool_v* 到 /home/<username>/vb_tool（重命名去版本号），
        chmod +x 赋可执行权限，chown 给数据库用户。配置即用。
        """
        self.logger.info("开始配置 vb_tool...")
        vb_tool_pkg = self.config.get('PACKAGE_VB_TOOL', '')

        # 未显式配置时，自动扫描 packages/ 下的 vb_tool_v* 文件
        if not vb_tool_pkg:
            import glob
            project_root = self.config.get('_PROJECT_ROOT', '')
            candidates = sorted(glob.glob(os.path.join(project_root, 'packages', 'vb_tool_v*')))
            candidates = [c for c in candidates if not c.endswith(('.sha256', '.md5', '.txt'))]
            if candidates:
                vb_tool_pkg = candidates[-1]  # 取最新版本
                self.logger.info(f"自动发现 vb_tool 包: {vb_tool_pkg}")
            else:
                self.logger.info("未配置 vb_tool 包且 packages/ 无 vb_tool_v*，跳过")
                return True

        if not self.file_transfer.check_local_file(vb_tool_pkg):
            self.logger.warning(f"vb_tool 包不存在: {vb_tool_pkg}")
            return True

        # 目标固定名 vb_tool（去版本号），便于后续脚本/运维引用稳定路径
        dest_path = f"/home/{self.username}/vb_tool"

        self.logger.info(f"上传 vb_tool: {vb_tool_pkg} -> {dest_path}")
        success, msg = self.file_transfer.upload(vb_tool_pkg, dest_path)
        if not success:
            self.logger.warning(f"vb_tool 上传失败: {msg}")
            return True

        # 赋可执行权限 + 属主
        self.ssh.execute_sudo(f"chmod +x {dest_path}")
        self.ssh.execute_sudo(f"chown {self.username}:{self.username} {dest_path}")

        # 校验部署结果
        stdout, _, code = self.dbuser_ssh.execute(f"test -x {dest_path} && echo OK")
        if code == 0 and "OK" in stdout:
            self.logger.info(f"vb_tool 配置完成: {dest_path}")
        else:
            self.logger.warning(f"vb_tool 可执行权限校验失败: {dest_path}")
        return True

    def configure_log_cleanup(self) -> bool:
        """配置 DN pg_log 定期清理 crontab（删除 90 天前的 postgresql 压缩日志）。

        从 configure_backup.setup_crontab 迁移而来，纳入装后处理（每节点独立）。
        幂等：crontab 已含 'postgresql*.log.gz' 关键字则跳过。
        """
        self.logger.info("配置 DN 日志清理 crontab...")

        # crontab 日志路径：复用备份日志目录，未配置则回退默认 vbbackup 目录
        backup_cfg = self.config.get('BACKUP', {})
        backup_log_path = backup_cfg.get('logDir', f'/home/{self.username}/vbbackup')
        crontab_log = f"{backup_log_path}/crontab.log"

        # 确保日志目录存在（crontab 重定向需要）
        self.ssh.execute_sudo(
            f"mkdir -p {backup_log_path} && "
            f"chown {self.username}:{self.username} {backup_log_path}"
        )

        dn_log_clean = (
            f"0 1 * * * find {self.data_dir}/vblogs/vastbase/pg_log/dn*/ "
            f"-maxdepth 1 -name \"postgresql*.log.gz\" -mtime +90 -exec rm -f {{}} \\; "
            f">> {crontab_log} 2>&1"
        )

        u = self.username
        stdout, _, _ = self.ssh.execute(f"crontab -u {u} -l 2>/dev/null")
        if "postgresql*.log.gz" in stdout:
            self.logger.info("DN 日志清理 crontab 已存在，跳过")
            return True

        install_cmd = (
            f"(crontab -u {u} -l 2>/dev/null; cat <<'CRON_EOF'\n{dn_log_clean}\nCRON_EOF\n) "
            f"| crontab -u {u} -"
        )
        self.ssh.execute(install_cmd)
        self.logger.info("DN 日志清理 crontab 已添加")
        return True

    def run_precheck(self) -> bool:
        """上传并运行 precheck 脚本，下载产出的检查报告 html 到本地。

        步骤：上传 precheck*.sh 到 /home/<username>/precheck.sh → chmod +x →
        以 vastbase 用户运行 → 找到生成的 html → 下载到本地 logs/precheck_<host>_<时间>.html。
        单机集群都跑。
        """
        self.logger.info("开始运行 precheck 检查...")
        precheck_pkg = self.config.get('PACKAGE_PRECHECK', '')

        # 未配置时自动扫描 packages/ 下的 precheck*.sh
        if not precheck_pkg:
            import glob
            project_root = self.config.get('_PROJECT_ROOT', '')
            candidates = sorted(glob.glob(os.path.join(project_root, 'packages', 'precheck*.sh')))
            if candidates:
                precheck_pkg = candidates[-1]
                self.logger.info(f"自动发现 precheck 脚本: {precheck_pkg}")
            else:
                self.logger.info("未配置 precheck 脚本且 packages/ 无 precheck*.sh，跳过")
                return True

        if not self.file_transfer.check_local_file(precheck_pkg):
            self.logger.warning(f"precheck 脚本不存在: {precheck_pkg}")
            return True

        remote_script = f"/home/{self.username}/precheck.sh"
        self.logger.info(f"上传 precheck 脚本: {precheck_pkg} -> {remote_script}")
        success, msg = self.file_transfer.upload(precheck_pkg, remote_script)
        if not success:
            self.logger.warning(f"precheck 脚本上传失败: {msg}")
            return True

        self.ssh.execute_sudo(f"chmod +x {remote_script}")
        self.ssh.execute_sudo(f"chown {self.username}:{self.username} {remote_script}")

        # 以 vastbase 用户运行（source 环境变量后执行）。
        # 默认传 nofio：跳过 fio 磁盘压测（fio 需额外装依赖，大部分内网环境装不了，
        # 不跳过会导致 precheck 失败）。需要压测时在配置设 PRECHECK_FIO=true。
        run_fio_val = self.config.get('PRECHECK_FIO', False)
        if isinstance(run_fio_val, str):
            run_fio = run_fio_val.strip().lower() in ("1", "true", "yes", "on")
        else:
            run_fio = bool(run_fio_val)
        precheck_arg = "" if run_fio else " nofio"
        self.logger.info(f"以 {self.username} 用户运行 precheck{precheck_arg}...")
        stdout, stderr, code = self.dbuser_ssh.execute(
            f"cd /home/{self.username} && sh {remote_script}{precheck_arg}",
            timeout=600,
        )
        for line in stdout.strip().splitlines():
            self.logger.info(f"[precheck] {line}")
        if code != 0:
            self.logger.warning(f"precheck 运行返回非零(rc={code}): {stderr.strip()[:500]}")

        # 查找生成的 html 报告（取最新的一份 .html）
        find_cmd = (
            f"cd /home/{self.username} && ls -t *.html 2>/dev/null | head -1"
        )
        html_name, _, _ = self.dbuser_ssh.execute(find_cmd)
        html_name = html_name.strip()
        if not html_name:
            self.logger.warning("未找到 precheck 生成的 html 报告")
            return True

        remote_html = f"/home/{self.username}/{html_name}"
        # 下载到本地 logs/，文件名带 host 区分多节点
        import time
        local_dir = os.path.join(self.config.get('_PROJECT_ROOT', os.getcwd()), 'logs')
        os.makedirs(local_dir, exist_ok=True)
        local_html = os.path.join(local_dir, f"precheck_{self.ssh.host}_{int(time.time())}.html")
        _, dl_err, dl_code = self.ssh.download_file(remote_html, local_html)
        if dl_code != 0:
            self.logger.warning(f"precheck html 下载失败: {dl_err}")
        else:
            self.logger.info(f"precheck 报告已下载: {local_html}")
        return True

    def cluster_switchover_test(self) -> bool:
        """集群主备切换测试：switchover 到备库，再切回原主（验证主备切换功能）。

        仅集群模式调用。流程：
        1. cm_ctl query 查询当前拓扑，记录原主节点
        2. cm_ctl switchover 切到备库（用原主的 data 目录）
        3. 等待切换完成（再 query 确认主已变更）
        4. switchover 切回原主
        5. query 确认主已恢复
        """
        self.logger.info("开始集群主备切换测试...")
        dn_data = self.pgdata

        def _query_primary():
            """解析当前 Datanode Primary 节点的 IP。

            用 gs_om -t status --detail 的 Datanode State 段，输出形如：
                1  vdb1 172.17.148.23 6001 /data/vastdata P Primary Normal
                2  vdb2 172.17.148.24 6002 /data/vastdata S Standby Normal
            Primary 行含 'P Primary'，取其 node_ip（第3列）。
            返回 node_ip 或 None。
            """
            stdout, _, code = self.dbuser_ssh.execute(
                "source ~/.Vastbase && gs_om -t status --detail", timeout=120
            )
            if code != 0:
                self.logger.warning(f"gs_om status 失败:\n{stdout[:300]}")
                return None
            # 找 Datanode State 段里的 Primary 行：行尾含 'Primary'，且含 data_path(/data/vastdata)
            in_datanode = False
            for line in stdout.splitlines():
                if "Datanode State" in line:
                    in_datanode = True
                    continue
                if in_datanode:
                    if line.strip().startswith("[") or (line.strip() and "node" in line and "state" in line):
                        continue
                    # Datanode 行：node idx name ip instance data_path P/S Primary/Standby Normal
                    if "Primary" in line and self.data_dir in line:
                        parts = line.split()
                        # parts: [1, vdb1, 172.17.148.23, 6001, /data/vastdata, P, Primary, Normal]
                        # node_ip 是第3个字段（含.的IP）
                        for p in parts:
                            if all(c.isdigit() or c == "." for c in p) and "." in p:
                                return p
            self.logger.warning("未能从 gs_om status 解析出 Datanode Primary 节点")
            return None

        # 1. 查原主
        self.logger.info("查询当前主节点...")
        original_primary = _query_primary()
        if not original_primary:
            self.logger.warning("无法确定原主节点，跳过主备切换测试")
            return True
        self.logger.info(f"当前主节点: {original_primary}")

        # 2. switchover 切到备库
        #    cm_ctl switchover -n <备库node序号> -D <主data_dir>
        #    在当前主库执行。备库 node 序号这里用 2（典型 vdb1主/vdb2备 拓扑），
        #    若集群拓扑不同需调用方确认。-D 用主库 data 目录。
        self.logger.info("执行 switchover 切换到备库...")
        sw_cmd = f'source ~/.Vastbase && cm_ctl switchover -n 2 -D {dn_data}'
        stdout, stderr, code = self.dbuser_ssh.execute(sw_cmd, timeout=300)
        for line in stdout.strip().splitlines():
            self.logger.info(f"[switchover] {line}")
        if code != 0:
            self.logger.warning(f"switchover 切换失败(rc={code}): {stderr.strip()[:500]}")
            return True

        # 3. 等待并确认主已变更
        self.logger.info("等待切换完成，重新查询主节点...")
        new_primary = _query_primary()
        if new_primary and new_primary != original_primary:
            self.logger.info(f"主已切换: {original_primary} -> {new_primary}")
        else:
            self.logger.warning("切换后主节点未变更或无法确认，跳过切回")
            return True

        # 4. 切回原主 —— ⚠️ 关键：必须在【新主库】上执行 switchover，
        #    因为此时原主已变备库，在备库上 switchover 会报 "can not do switchover at current role"。
        #    新建到 new_primary 的 root SSH 会话，再用 su - <user> 执行（不依赖 dbuser 密码）。
        self.logger.info(f"切回原主 {original_primary}（在新主 {new_primary} 上执行）...")
        try:
            from core.ssh_executor import SSHExecutor, DbUserExecutor
            root_pw = self.config.get('ROOT_PASSWORD', '')
            root_pw = root_pw[0] if isinstance(root_pw, list) else root_pw
            back_root = SSHExecutor(host=new_primary, port=self.ssh.port, username="root", password=root_pw, timeout=30)
            if not back_root.connect():
                self.logger.warning(f"无法连接新主 {new_primary}（root）执行切回，请人工切回")
                return True
            try:
                back_dbuser = DbUserExecutor(back_root, self.username, self.logger)
                sw_back_cmd = f'source ~/.Vastbase && cm_ctl switchover -n 1 -D {dn_data}'
                stdout, stderr, code = back_dbuser.execute(sw_back_cmd, timeout=300)
                for line in stdout.strip().splitlines():
                    self.logger.info(f"[switchover-back] {line}")
                if code != 0:
                    self.logger.warning(f"切回主失败(rc={code}): {stderr.strip()[:500]}")
                    return True
            finally:
                back_root.disconnect()
        except Exception as e:
            self.logger.warning(f"切回操作异常: {e}，请人工确认集群主备状态")
            return True

        # 5. 确认主已恢复
        restored = _query_primary()
        if restored == original_primary:
            self.logger.info(f"主备切换测试完成，主已恢复: {original_primary}")
        else:
            self.logger.warning(f"主备切换测试后主节点为 {restored}（预期 {original_primary}），请人工核查")
        return True

    def run_all_nodes(self) -> bool:
        """执行各节点的装后配置（按 _INSTALL_FLOW 子项选择性执行）。

        flow key 默认 True（向后兼容：flow 缺失或 key 缺失 = 执行）。
        systemd/standardParams/vbadmin 不在此处（由 main.py 单独按 flow 调度）。
        """
        self.logger.info("开始执行节点装后配置...")
        flow = self.config.get('_INSTALL_FLOW', {})

        # (步骤名, 方法, flow key)。flow key 缺失默认 True。
        steps = [
            ("配置统计数据目录", self.configure_stats_directory, 'statsDir'),
            ("配置 OSWatch 监控", self.configure_oswatch, 'oswatch'),
            ("配置 vb_tool", self.configure_vb_tool, 'vbtool'),
            ("配置 DN 日志清理", self.configure_log_cleanup, 'logCleanup'),
        ]

        for step_name, step_func, flow_key in steps:
            if not flow.get(flow_key, True):
                self.logger.info(f"跳过 {step_name}（flow.{flow_key}=False）")
                self.results[step_name] = "跳过"
                continue
            self.logger.info(f"========== {step_name} ==========")
            try:
                if step_func():
                    self.results[step_name] = "成功"
                else:
                    self.results[step_name] = "失败"
                    self.logger.warning(f"{step_name} 失败")
            except Exception as e:
                self.results[step_name] = "异常"
                self.logger.error(f"{step_name} 异常: {e}")

        # 汇总输出
        self.logger.info("=" * 50)
        self.logger.info("装后配置结果:")
        for name, result in self.results.items():
            self.logger.info(f"  {name}: {result}")
        self.logger.info("=" * 50)

        return True

    def run(self) -> bool:
        """
        执行完整装后配置（单机模式入口）

        集群模式下，main.py 分别调用 run_all_nodes() 和
        configure_database_params() 以区分执行范围。
        """
        self.logger.info("=" * 60)
        self.logger.info("开始执行装后配置")
        self.logger.info("=" * 60)

        self.run_all_nodes()
        self.configure_database_params()

        self.logger.info("=" * 60)
        self.logger.info("装后配置完成")
        self.logger.info("=" * 60)
        return True
