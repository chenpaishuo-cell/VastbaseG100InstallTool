#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
装前系统配置模块
参考 auto_install.sh 中的 pre_install() 函数
"""

from typing import Dict
from core.command_runner import CommandRunner
from utils.file_transfer import FileTransfer
from utils.logger import get_logger


class PreInstall:
    """装前系统配置"""

    def __init__(self, ssh_executor, config: dict):
        """
        初始化装前配置

        Args:
            ssh_executor: SSH 执行器实例
            config: 配置字典
        """
        self.ssh = ssh_executor
        self.config = config
        self.cmd = CommandRunner(ssh_executor)
        self.file_transfer = FileTransfer(ssh_executor, config.get('_PROJECT_ROOT', ''))
        self.logger = get_logger()

        # 依赖安装失败处理策略：True=失败即中止，False=失败只警告继续
        # v2.0.11 起默认 False（WebUI 默认不勾，两级保持一致）
        self.strict_deps = config.get('_INSTALL_FLOW', {}).get('strictDeps', False)

        # 结果字典
        self.results: Dict[str, bool] = {
            'firewalld': False,
            'selinux': False,
            'transparent_hugepage': False,
            'ipc': False,
            'limits': False,
            'sysctl': False,
            'dependencies': False,
            'python3': False
        }
    
    def disable_firewalld(self) -> bool:
        """关闭防火墙（firewalld / ufw + iptables 残留清理）"""
        self.logger.info("开始配置防火墙...")

        found = False

        # 检查 firewalld（多种检测方式，兼容 Kylin 等）
        stdout, stderr, code = self.ssh.execute("command -v firewall-cmd")
        if code != 0:
            # 某些系统 firewall-cmd 不在 PATH，但 firewalld 服务存在
            stdout2, _, code2 = self.ssh.execute("systemctl list-unit-files | grep firewalld")
            if code2 == 0 and "firewalld" in stdout2:
                code = 0  # 按找到处理

        if code == 0:
            found = True
            stdout, stderr, code = self.ssh.execute("systemctl is-active firewalld")
            if code == 0 and "active" in stdout:
                self.ssh.execute_sudo("systemctl stop firewalld.service")
                self.ssh.execute_sudo("systemctl disable firewalld.service")
                self.logger.info("firewalld 已停止并禁用")
            else:
                self.logger.info("firewalld 未运行，无需操作")

        # 检查 ufw
        stdout, stderr, code = self.ssh.execute("command -v ufw")
        if code == 0:
            found = True
            stdout, stderr, code = self.ssh.execute("ufw status")
            if "active" in stdout.lower():
                self.ssh.execute_sudo("ufw disable")
                self.logger.info("ufw 已禁用")
            else:
                self.logger.info("ufw 未启用，无需操作")

        # 清理 iptables 残留规则（Docker/旧配置可能留下阻断规则）
        self.ssh.execute_sudo("iptables -F 2>/dev/null || true")
        self.ssh.execute_sudo("iptables -X 2>/dev/null || true")
        self.ssh.execute_sudo("iptables -P INPUT ACCEPT 2>/dev/null || true")
        self.ssh.execute_sudo("iptables -P FORWARD ACCEPT 2>/dev/null || true")
        self.logger.info("iptables 规则已清理")

        if not found:
            self.logger.warning("未检测到 firewalld 或 ufw，但已清理 iptables 规则")

        self.results['firewalld'] = True
        return True
    
    def disable_selinux(self) -> bool:
        """关闭 SELinux"""
        self.logger.info("开始配置 SELinux...")
        
        # 临时禁用
        stdout, stderr, code = self.ssh.execute("getenforce")
        if code == 0 and "Disabled" not in stdout:
            self.ssh.execute_sudo("setenforce 0")
            self.logger.info("SELinux 已临时禁用")
        
        # 永久禁用
        stdout, stderr, code = self.ssh.execute("grep 'SELINUX=enforcing' /etc/selinux/config")
        if code == 0:
            self.ssh.execute_sudo(
                "sed -ri 's/^SELINUX=.*/SELINUX=disabled/g' /etc/selinux/config"
            )
            self.logger.info("SELinux 已永久禁用")
        else:
            self.logger.info("SELinux 已禁用，无需操作")
        
        self.results['selinux'] = True
        return True
    
    def disable_transparent_hugepage(self) -> bool:
        """关闭透明大页"""
        self.logger.info("开始配置透明大页...")
        
        # 创建 systemd 服务文件
        service_content = '''[Unit]
Description=Disable Transparent Huge Pages (THP)

[Service]
Type=simple
ExecStart=/bin/sh -c "echo 'never' > /sys/kernel/mm/transparent_hugepage/enabled && echo 'never' > /sys/kernel/mm/transparent_hugepage/defrag"

[Install]
WantedBy=multi-user.target
'''
        
        # 上传服务文件
        cmd = f"cat > /etc/systemd/system/disable-thp.service << 'EOF'\n{service_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        
        # 重载并启动服务
        self.ssh.execute_sudo("systemctl daemon-reload")
        self.ssh.execute_sudo("systemctl start disable-thp.service")
        self.ssh.execute_sudo("systemctl enable disable-thp.service")
        
        # 验证
        stdout, stderr, code = self.ssh.execute(
            "grep '\\[never\\]' /sys/kernel/mm/transparent_hugepage/enabled"
        )
        
        if code == 0:
            self.logger.info("透明大页已禁用")
            self.results['transparent_hugepage'] = True
        else:
            self.logger.warning("透明大页禁用失败")
        
        return self.results['transparent_hugepage']
    
    def configure_ipc(self) -> bool:
        """配置 IPC (RemoveIPC=no)"""
        self.logger.info("开始配置 IPC...")
        
        service_file = "/usr/lib/systemd/system/systemd-logind.service"
        
        # 检查文件是否存在
        stdout, stderr, code = self.ssh.execute(f"test -f {service_file}")
        
        if code != 0:
            self.logger.warning(f"未找到 {service_file} 文件")
            return False
        
        # 检查是否已配置
        stdout, stderr, code = self.ssh.execute(f"grep '^RemoveIPC=no' {service_file}")
        
        if code != 0:
            # 添加配置
            self.ssh.execute_sudo(f"echo 'RemoveIPC=no' >> {service_file}")
            self.logger.info("已添加 RemoveIPC=no 配置")
        
        # 重启服务
        self.ssh.execute_sudo("systemctl daemon-reload")
        self.ssh.execute_sudo("systemctl restart systemd-logind")
        self.logger.info("systemd-logind 服务已重启")
        
        self.results['ipc'] = True
        return True
    
    def configure_limits(self) -> bool:
        """配置资源限制 /etc/security/limits.conf"""
        self.logger.info("开始配置资源限制...")
        
        username = self.config.get('USERNAME', 'vastbase')
        
        # 删除旧配置
        self.ssh.execute_sudo("sed -i '/##vastbase##/,/##vastbase##/d' /etc/security/limits.conf")
        
        # 添加新配置
        limits_content = f'''##vastbase##
{username} soft nproc unlimited
{username} hard nproc unlimited
{username} soft nofile 1024000
{username} hard nofile 1024000
{username} soft stack unlimited
{username} hard stack unlimited
{username} soft core unlimited
{username} hard core unlimited
{username} soft memlock unlimited
{username} hard memlock unlimited
##vastbase##
'''
        
        cmd = f"cat >> /etc/security/limits.conf << 'EOF'\n{limits_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        
        self.logger.info("资源限制配置完成")
        self.results['limits'] = True
        return True
    
    def configure_sysctl(self) -> bool:
        """配置内核参数 /etc/sysctl.conf"""
        self.logger.info("开始配置内核参数...")
        
        # 获取内存信息并计算参数
        stdout, stderr, code = self.ssh.execute("cat /proc/sys/kernel/sem")
        sem = stdout.strip() if code == 0 else "250 32000 100 900"
        
        # 删除旧配置
        self.ssh.execute_sudo("sed -i '/##vastbase##/,/##vastbase##/d' /etc/sysctl.conf")
        
        backup_dir = self.config.get('BACKUP_DIR', '/backup/vastbase')
        
        # 添加新配置
        sysctl_content = f'''##vastbase##
fs.aio-max-nr=1048576
fs.file-max=76724600
kernel.sem = {sem}
kernel.shmall = 196296329
kernel.shmmax = 803907608576
kernel.shmmni = 4096
net.core.netdev_max_backlog = 10000
net.core.rmem_default = 262144
net.core.rmem_max = 4194304
net.core.wmem_default = 262144
net.core.wmem_max = 4194304
net.core.somaxconn = 4096
net.ipv4.tcp_fin_timeout = 5
vm.overcommit_memory = 0
vm.swappiness = 10
net.ipv4.ip_local_port_range = 40000 65535
fs.nr_open = 20480000
kernel.core_pattern = {backup_dir}/core_pattern/core-%e-%p-%t
##vastbase##
'''
        
        cmd = f"cat >> /etc/sysctl.conf << 'EOF'\n{sysctl_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        
        # 应用配置
        self.ssh.execute_sudo("sysctl -p")
        
        self.logger.info("内核参数配置完成")
        self.results['sysctl'] = True
        return True
    
    def install_dependencies(self) -> bool:
        """安装依赖包（根据 PKG_ECOSYSTEM 选择 yum 或 apt）"""
        ecosystem = self.config.get('PKG_ECOSYSTEM', '') or self._detect_ecosystem()
        self.logger.info("开始安装依赖包 (ecosystem={})...".format(ecosystem))

        # 配置本地 yum 源（仅 rpm 系）
        if ecosystem in ('rpm', 'rhel'):
            self._setup_yum_repo()

        packages = self._get_package_list(ecosystem)
        if not packages:
            self.logger.warning("不支持的包管理体系: {}".format(ecosystem))
            self.results['dependencies'] = True
            return True

        if ecosystem == 'deb':
            self.logger.info("更新 apt 包索引...")
            self.ssh.execute_sudo("apt-get update", timeout=300)

        install_cmd, check_cmd = self._get_pkg_commands(ecosystem)
        deb_fallbacks = {"libaio1t64": ["libaio1", "libaio"]}
        failed_packages = []

        for package in packages:
            stdout, stderr, code = self.ssh.execute(check_cmd.format(package))
            if code != 0:
                self.logger.info("正在安装依赖包: {}".format(package))
                stdout, stderr, code = self.ssh.execute_sudo(
                    install_cmd.format(package), timeout=300
                )
                if code != 0 and ecosystem == 'deb' and package in deb_fallbacks:
                    for alt in deb_fallbacks[package]:
                        self.logger.info("尝试替代包: {}".format(alt))
                        stdout, stderr, code = self.ssh.execute_sudo(
                            install_cmd.format(alt), timeout=300
                        )
                        if code == 0:
                            self.logger.info("替代包 {} 安装成功".format(alt))
                            break
                if code != 0:
                    self.logger.error("依赖包 {} 安装失败".format(package))
                    failed_packages.append(package)
                else:
                    self.logger.info("依赖包 {} 安装成功".format(package))
            else:
                self.logger.debug("依赖包 {} 已安装".format(package))

        if failed_packages:
            self.logger.warning(
                "有 {} 个依赖包安装失败: {}".format(
                    len(failed_packages), ", ".join(failed_packages)
                )
            )
            if self.strict_deps:
                self.logger.error("strictDeps=True，依赖失败即中止安装")
                return False
            self.logger.warning(
                "strictDeps=False，忽略依赖失败继续后续步骤（风险自负）"
            )
        else:
            self.logger.info("依赖包安装完成")

        self.results['dependencies'] = True
        return True

    def _detect_ecosystem(self):
        """自动检测包管理体系"""
        stdout, _, code = self.ssh.execute("command -v apt-get")
        if code == 0:
            return "deb"
        stdout, _, code = self.ssh.execute("command -v dnf")
        if code == 0:
            return "rhel"
        stdout, _, code = self.ssh.execute("command -v yum")
        if code == 0:
            return "rpm"
        return "rpm"

    def _setup_yum_repo(self):
        """配置本地 yum 源（rpm 系专用）"""
        yum_repo = self.config.get('YUM_REPO', '')
        if not yum_repo:
            return
        self.logger.info("配置本地 yum 源...")
        local_path = yum_repo
        remote_pkg = '/tmp/yum_repo.tar.gz'

        if self.file_transfer.check_local_file(local_path):
            success, msg = self.file_transfer.upload(local_path, remote_pkg)
            if not success:
                self.logger.warning("yum 源包上传失败: {}".format(msg))
            else:
                self.ssh.execute_sudo('rm -rf /opt/vastbase.repo')
                if local_path.endswith('.tar.gz') or local_path.endswith('.tgz'):
                    self.ssh.execute_sudo('tar -zxf {} -C /opt'.format(remote_pkg))
                else:
                    self.ssh.execute_sudo('tar -xf {} -C /opt'.format(remote_pkg))
                self.ssh.execute_sudo('rm -f {}'.format(remote_pkg))

                stdout, _, _ = self.ssh.execute("cat /etc/os-release | grep '^ID=' | cut -d= -f2")
                os_id = stdout.strip().strip('"') or 'centos'
                stdout, _, _ = self.ssh.execute("uname -m")
                arch = stdout.strip() or 'x86_64'

                repo_content = (
                    "[vastbase]\n"
                    "name=Vastbase G100 for {} {}\n"
                    "baseurl=file:///opt/vastbase.repo\n"
                    "enabled=1\n"
                    "gpgcheck=0\n"
                ).format(os_id, arch)
                cmd = "cat > /etc/yum.repos.d/vastbase.repo << 'EOF'\n{}\nEOF".format(repo_content)
                self.ssh.execute_sudo(cmd)
                self.ssh.execute_sudo("yum clean all")
                self.logger.info("本地 yum 源已配置 ({} {})".format(os_id, arch))

    @staticmethod
    def _get_package_list(ecosystem):
        """返回对应生态的依赖包列表"""
        RPM_PACKAGES = [
            "python3", "policycoreutils", "bc",
            "zlib-devel", "libaio", "libuuid", "krb5-libs", "libicu",
            "libxslt", "tcl", "perl", "openldap", "pam", "openssl-devel",
            "libxml2", "libaio-devel", "flex", "bison", "ncurses-devel",
            "glibc-devel", "patch", "readline-devel", "expect", "bzip2",
            "gcc", "net-tools", "gdb", "fio", "perf", "iotop", "sysstat",
            "procps-ng", "iproute", "lsof", "dmidecode", "traceroute",
        ]
        RHEL_EXTRA = ["redhat-lsb-core"]
        DEB_PACKAGES = [
            "python3", "policycoreutils", "bc",
            "zlib1g-dev", "libaio1t64", "libaio-dev",
            "uuid-dev", "libkrb5-dev", "libicu-dev",
            "libxslt1-dev", "tcl", "perl",
            "libldap2-dev", "libpam0g-dev", "libssl-dev",
            "libxml2-dev", "flex", "bison",
            "libncurses-dev", "libc6-dev", "patch",
            "libreadline-dev", "expect", "bzip2",
            "gcc", "net-tools", "gdb", "fio", "iotop", "sysstat",
            "procps", "iproute2", "lsof", "dmidecode", "traceroute",
        ]
        if ecosystem == 'rpm':
            return RPM_PACKAGES
        if ecosystem == 'rhel':
            return RPM_PACKAGES + RHEL_EXTRA
        if ecosystem == 'deb':
            return DEB_PACKAGES
        return []

    @staticmethod
    def _get_pkg_commands(ecosystem):
        """返回 (install_cmd, check_cmd)，用 {} 占位包名"""
        if ecosystem == 'deb':
            return "apt-get install -y {}", "dpkg -s {}"
        return "yum install -y {}", "rpm -q {} 2>/dev/null"
    
    def check_python3(self) -> bool:
        """检查 Python3 环境"""
        self.logger.info("开始检查 Python3 环境...")
        
        # 检查 python3 命令
        stdout, stderr, code = self.ssh.execute("python3 --version")
        
        if code != 0:
            self.logger.error("Python 3 未安装")
            return False
        
        # 检查版本
        stdout, stderr, code = self.ssh.execute(
            "python3 -c 'import sys; print(sys.version_info.major, sys.version_info.minor)'"
        )
        
        if code == 0:
            version_parts = stdout.strip().split()
            if len(version_parts) >= 2:
                major = int(version_parts[0])
                minor = int(version_parts[1])
                
                if major < 3 or (major == 3 and minor < 6):
                    self.logger.warning(f"Python 3 版本过低 ({major}.{minor})，建议升级到 3.6+")
                    return False
        
        # 检查共享库支持
        stdout, stderr, code = self.ssh.execute(
            "python3 -c 'import sysconfig; print(sysconfig.get_config_var(\"Py_ENABLE_SHARED\"))'"
        )
        
        if code != 0 or stdout.strip() != "1":
            self.logger.warning("Python 3 未启用共享库支持")
            return False
        
        self.logger.info("Python 3 环境检查通过")
        self.results['python3'] = True
        return True

    def patch_os_distribution(self) -> bool:
        """检测 OS 发行版并执行已注册的兼容性补丁，任何补丁失败则中止"""
        from utils.os_patches import OS_PATCHES

        stdout, _, code = self.ssh.execute(
            "if [ -f /etc/os-release ]; then . /etc/os-release; echo \"$ID\"; fi"
        )
        os_id = stdout.strip().lower() if code == 0 else ""
        if not os_id:
            self.logger.info("无法检测 OS 发行版，跳过 OS 补丁")
            return True

        patches = []
        for key, classes in OS_PATCHES.items():
            if key in os_id:
                patches.extend(classes)

        if not patches:
            self.logger.info("OS '{}' 无需补丁".format(os_id))
            return True

        # v3.0.1(B2)：osPatches 键存在即严格按选集过滤——空列表=显式全不选=全跳过
        #（WebUI 取消全部勾选的语义，修复旧代码"空选集 falsy 直通=强制全跑"）；
        # 键缺失（CLI 直跑/旧配置文件）保持旧行为全跑，兼容不回归
        flow = self.config.get('_INSTALL_FLOW', {})
        has_selection = 'osPatches' in flow
        selected = flow.get('osPatches') or []
        for cls in patches:
            if has_selection and cls.__name__ not in selected:
                self.logger.info("跳过未选中的补丁: {}".format(cls.METADATA.get("name", "")))
                continue
            patch = cls(self.ssh, self.logger, self.config)
            if not patch.apply_patch():
                return False

        return True

    def print_results(self):
        """打印配置结果"""
        self.logger.info("=" * 50)
        self.logger.info("装前配置结果:")
        self.logger.info("=" * 50)
        
        result_names = {
            'firewalld': '防火墙',
            'selinux': 'SELinux',
            'transparent_hugepage': '透明大页',
            'ipc': 'IPC 配置',
            'limits': '资源限制',
            'sysctl': '内核参数',
            'dependencies': '依赖包',
            'python3': 'Python3 环境'
        }
        
        for key, name in result_names.items():
            status = "成功" if self.results.get(key, False) else "失败"
            self.logger.info(f"{name}: {status}")
        
        self.logger.info("=" * 50)
    
    def configure_chrony(self) -> bool:
        """配置 chrony 时间同步（节点数>=2 时最后一个节点为 server）"""
        if self.config.get('IF_CHROND', '0') != '1':
            self.logger.info("时间同步未启用 (IF_CHROND=0)，跳过")
            return True

        ntp_server_ip = self.config.get('_NTP_SERVER_IP', '')
        is_server = bool(ntp_server_ip) and self.ssh.host == ntp_server_ip

        self.logger.info("配置时间同步...")

        # 时区
        self.ssh.execute_sudo(
            "timedatectl set-timezone 'Asia/Shanghai' 2>/dev/null || true"
        )

        # 禁用 ntpd
        self.ssh.execute_sudo("systemctl disable ntpd 2>/dev/null || true")
        self.ssh.execute_sudo("systemctl stop ntpd 2>/dev/null || true")

        # 检查 chrony 是否可用（不自动安装，不支持则报错）
        stdout, _, code = self.ssh.execute("command -v chronyc")
        if code != 0:
            self.logger.error("当前操作系统不支持 chrony，时间同步配置失败")
            return False

        chrony_conf = "/etc/chrony.conf"
        self.ssh.execute_sudo(
            f"cp {chrony_conf} {chrony_conf}.bak.$(date +%Y%m%d%H%M%S) 2>/dev/null || true"
        )

        if is_server:
            self.logger.info(f"当前节点 [{self.ssh.host}] 为 NTP 服务器")
            content = (
                "# NTP server (auto-install)\n"
                "server ntp.aliyun.com iburst\n"
                "server ntp1.aliyun.com iburst\n"
                "server ntp2.aliyun.com iburst\n"
                "server ntp.ntsc.ac.cn iburst\n"
                "server cn.pool.ntp.org iburst\n"
                "allow all\n"
                "local stratum 10\n"
                "maxdistance 16.0\n"
                "driftfile /var/lib/chrony/drift\n"
                "makestep 1.0 3\n"
                "rtcsync\n"
                "logdir /var/log/chrony\n"
            )
        elif ntp_server_ip:
            self.logger.info(f"当前节点同步至 NTP 服务器 [{ntp_server_ip}]")
            content = (
                "# NTP client (auto-install)\n"
                f"server {ntp_server_ip} iburst prefer\n"
                "maxdistance 1800.0\n"
                "server ntp.aliyun.com iburst\n"
                "server ntp1.aliyun.com iburst\n"
                "driftfile /var/lib/chrony/drift\n"
                "makestep 1.0 3\n"
                "rtcsync\n"
                "logdir /var/log/chrony\n"
            )
        else:
            # 单机模式：直接同步公网 NTP
            self.logger.info("单机模式，直接同步公网 NTP")
            content = (
                "# NTP standalone (auto-install)\n"
                "server ntp.aliyun.com iburst\n"
                "server ntp1.aliyun.com iburst\n"
                "server ntp2.aliyun.com iburst\n"
                "server ntp.ntsc.ac.cn iburst\n"
                "server cn.pool.ntp.org iburst\n"
                "driftfile /var/lib/chrony/drift\n"
                "makestep 1.0 3\n"
                "rtcsync\n"
                "logdir /var/log/chrony\n"
            )

        cmd = f"cat > {chrony_conf} << 'EOF'\n{content}\nEOF"
        self.ssh.execute_sudo(cmd)

        self.ssh.execute_sudo("systemctl enable chronyd")
        self.ssh.execute_sudo("systemctl restart chronyd")

        stdout, _, code = self.ssh.execute("systemctl is-active chronyd")
        if code != 0 or "active" not in stdout:
            self.logger.warning("chronyd 服务启动失败")
        else:
            self.logger.info("chronyd 服务已启动")

        # v2.0.13：客户端等待时间收敛。大偏移（实测 4871s）时 chrony 需数个
        # 轮询周期（实测 ~4.5 分钟）才选中源并步进；不等就跑 gs_preinstall
        # 会在 A12 Time consistency 检查处 Abnormal（GAUSS-52400）。
        # 等待 Leap=Normal 且 Stratum>0，超时只告警不中止（由 gs_checkos 兜底）。
        if ntp_server_ip and not is_server:
            import time as _time
            self.logger.info("等待 NTP 时间收敛（每 15s 探测，最多 20 次）...")
            for attempt in range(1, 21):
                _time.sleep(15)
                out, _, _ = self.ssh.execute(
                    "chronyc tracking 2>/dev/null | "
                    "awk '/Leap status/{print $NF} /Stratum/{print $NF}'")
                # tracking 中 Stratum 行在前、Leap status 行在后，awk 输出
                # 顺序即 ["11", "Normal"]——按成员判断，勿按位置（字段序坑）
                fields = (out or "").split()
                if len(fields) >= 2 and "Normal" in fields \
                        and any(f != "0" for f in fields):
                    self.logger.info(
                        f"NTP 时间已收敛（第 {attempt} 次探测: {fields}）")
                    return True
            self.logger.warning(
                "NTP 时间收敛超时（5 分钟），继续安装；"
                "若 gs_preinstall 报 A12 Abnormal 请人工检查 chronyc sources")

        return True

    def check_locale(self) -> bool:
        """检查 en_US.UTF8 locale（gs_install --locale=en_US.UTF8 依赖）。
        缺失 → gs_initdb GAUSS-51615，中止安装（fail fast）。"""
        self.logger.info("检查 en_US.UTF8 locale ...")
        out, _, code = self.ssh.execute("locale -a 2>/dev/null | grep -i 'en_US\\.utf8'")
        if code != 0 or not out.strip():
            self.logger.error(
                "节点缺 en_US.UTF8 locale —— gs_install gs_initdb 会失败（GAUSS-51615）。"
                "请先在节点执行：localedef -i en_US -f UTF-8 en_US.UTF8"
                "（RHEL/CentOS 亦可 yum install glibc-langpack-en；"
                "Ubuntu/Debian 用 locale-gen en_US.UTF-8）。"
            )
            self.results['locale'] = False
            return False
        self.logger.info("en_US.UTF8 locale 正常: " + out.strip().split()[0])
        self.results['locale'] = True
        return True

    def run(self) -> bool:
        """
        执行所有装前配置
        
        Returns:
            bool: 所有配置都成功返回 True
        """
        self.logger.info("=" * 60)
        self.logger.info("开始执行装前系统配置")
        self.logger.info("=" * 60)

        # v3.0.1（B10）：失败残留标记消费 + 同机共存实例识别（只告警不阻断）
        try:
            from utils.residue import check_residual_state
            check_residual_state(self.ssh, self.config, self.logger)
        except Exception as e:
            self.logger.warning(f"残留/共存预检异常（忽略）: {e}")

        # 执行各个配置步骤
        if not self.patch_os_distribution():
            return False
        if not self.check_locale():
            return False
        self.install_dependencies()
        self.check_python3()
        self.disable_firewalld()
        self.configure_chrony()
        self.disable_selinux()
        self.disable_transparent_hugepage()
        self.configure_ipc()
        self.configure_limits()
        self.configure_sysctl()

        self.print_results()
        
        # 检查是否全部成功
        all_success = all(self.results.values())
        
        if all_success:
            self.logger.info("装前配置全部完成")
        else:
            self.logger.warning("部分装前配置失败，请检查日志")
        
        return all_success
