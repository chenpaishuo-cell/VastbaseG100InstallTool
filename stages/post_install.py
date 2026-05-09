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
        self.file_transfer = FileTransfer(ssh_executor, config.get('_PROJECT_ROOT', ''))

        # 从配置中提取常用变量
        self.username = config.get('USERNAME', 'vastbase')
        self.data_dir = config.get('DATA_DIR', '/data/vastbase')
        self.backup_dir = config.get('BACKUP_DIR', '/backup/vastbase')
        from utils.xml_generator import parse_topology
        self.cm_count, self.dn_count = parse_topology(config.get('MODE', '1dn'))

        # 建立 dbuser SSH 会话（gs_preinstall 后优先密钥认证，回退密码认证）
        self.dbuser_ssh = connect_dbuser(ssh_executor, self.username, config, self.logger)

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

        # 上传脚本
        script_path = f"/home/{self.username}/vb_guc_conf.sh"
        cmd = f"cat > {script_path} << 'EOF'\n{script_content}\nEOF"
        self.ssh.execute_sudo(cmd)

        # 赋予执行权限
        self.ssh.execute_sudo(f"chmod +x {script_path}")
        self.ssh.execute_sudo(f"chown {self.username}:{self.username} {script_path}")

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

        self.logger.info("数据库参数配置完成")

        # 重启数据库以应用参数
        self.logger.info("重启数据库以应用参数...")
        if self.dn_count <= 1:
            restart_cmd = "source ~/.Vastbase && vb_ctl -D {}/vastdata restart".format(self.data_dir)
        else:
            restart_cmd = "source ~/.Vastbase && gs_om -t restart"
        stdout, stderr, code = self.dbuser_ssh.execute(restart_cmd, timeout=300)

        for line in stdout.strip().splitlines():
            self.logger.info("[restart] {}".format(line))
        for line in stderr.strip().splitlines():
            self.logger.info("[restart] {}".format(line))

        if code != 0:
            self.logger.warning("数据库重启失败(rc={}): {}".format(code, stderr.strip()))
        else:
            self.logger.info("数据库重启完成")

        # 集群模式查询各节点状态
        if self.dn_count > 1:
            stdout, stderr, _ = self.dbuser_ssh.execute(
                "source ~/.Vastbase && gs_om -t query", timeout=60
            )
            for line in stdout.strip().splitlines():
                self.logger.info("[query] {}".format(line))

        return True

    def configure_stats_directory(self) -> bool:
        """
        配置统计数据目录 (tmpfs) 并 reload 数据库参数

        每个节点独立执行：先建 tmpfs 目录，再 gs_guc reload -D $PGDATA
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

        # gs_guc reload（依赖本地 tmpfs 已就绪，用 -D 而非 -N all -I all）
        pgdata = f"{self.data_dir}/vastdata"
        stdout, stderr, code = self.dbuser_ssh.execute(
            f"source ~/.Vastbase && gs_guc reload -D {pgdata} "
            f"-c \"stats_temp_directory='{stats_dir}/pg_stat_tmp'\"",
            timeout=60
        )
        if code != 0:
            self.logger.warning("gs_guc reload rc={}: {}".format(code, stderr.strip()))
        else:
            self.logger.info("stats_temp_directory 已生效")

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
        vastdata = f"{data_dir}/vastdata"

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

        stdout, _, _ = self.dbuser_ssh.execute("crontab -l")

        if "checkOSWatch.sh" not in stdout:
            self.dbuser_ssh.execute(
                f"(crontab -l 2>/dev/null; echo '{crontab_entry}') | crontab -"
            )
            self.logger.info("OSWatch crontab 已添加")
        else:
            self.logger.info("OSWatch crontab 已存在")

        self.logger.info("OSWatch 配置完成")
        return True

    def run_all_nodes(self) -> bool:
        """执行各节点的装后配置（stats + oswatch）"""
        self.logger.info("开始执行节点装后配置...")

        steps = [
            ("配置统计数据目录", self.configure_stats_directory),
            ("配置 OSWatch 监控", self.configure_oswatch),
        ]

        for step_name, step_func in steps:
            self.logger.info(f"========== {step_name} ==========")
            try:
                if not step_func():
                    self.logger.warning(f"{step_name} 失败")
            except Exception as e:
                self.logger.error(f"{step_name} 异常: {e}")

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
