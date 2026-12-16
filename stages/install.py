#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
核心安装流程模块
参考 auto_install.sh 中的 has_db_install() 函数（模式3）
"""

import os
import re
import shlex
from typing import Dict, Optional
from core.ssh_executor import SSHExecutor, connect_dbuser
from core.command_runner import CommandRunner
from core.expect_handler import ExpectHandler
from utils.logger import get_logger
from utils.file_transfer import FileTransfer
from utils.xml_generator import generate_xml


def _first_root_pw(config):
    """取 ROOT_PASSWORD 的字符串值（list 时取第一个）"""
    pw = config.get('ROOT_PASSWORD', '')
    return pw[0] if isinstance(pw, list) else pw


def _to_bool(value, default=False):
    """将配置值转换为布尔值"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("1", "true", "yes", "on"):
            return True
        if normalized in ("0", "false", "no", "off"):
            return False
    return bool(value)


class Installer:
    """核心安装流程"""
    
    def __init__(self, ssh_executor, config: dict, project_root: str = None):
        """
        初始化安装器
        
        Args:
            ssh_executor: SSH 执行器实例
            config: 配置字典
            project_root: 项目根目录（用于定位本地 packages）
        """
        self.project_root = project_root or os.getcwd()
        self.ssh = ssh_executor
        self.config = config
        self.cmd = CommandRunner(ssh_executor)
        self.expect = ExpectHandler(ssh_executor)
        self.logger = get_logger()
        self.file_transfer = FileTransfer(ssh_executor, self.project_root)
        
        # 从配置中提取常用变量
        self.username = config.get('USERNAME', 'vastbase')
        self.groupname = config.get('GROUPNAME', 'vastbase')
        self.db_password = config.get('DB_PASSWORD', 'Vastbase@123')
        self.db_compatibility = config.get('DB_COMPATIBILITY', 'A')
        self.pgport = config.get('PGPORT', '5432')
        self.data_dir = config.get('DATA_DIR', '/data/vastbase')
        self.backup_dir = config.get('BACKUP_DIR', '/backup/vastbase')
        self.home_site = config.get('HOME_SITE', '/home/vastbase')
        self.soft_site = config.get('SOFT_SITE', '/soft/vastbase')
        self.tool_site = config.get('TOOL_SITE', '/tool/vastbase')
        self.has_site = config.get('HAS_SITE', '/data/has')
        self.cluster_ip = config.get('CLUSTER_IP', ['127.0.0.1'])
        self.package_normal = config.get('PACKAGE_NORMAL', '')
        self.package_has = config.get('PACKAGE_HAS', '')
        # 远端安装包模式（scp 慢场景）：路径指向目标机内已有文件，
        # 安装时跳过 SFTP 上传，改为远程 cp 到 soft 目录
        self.remote_packages = bool(config.get('REMOTE_PACKAGES'))
        self.remote_package_normal = config.get('REMOTE_PACKAGE_NORMAL', '')
        self.remote_package_has = config.get('REMOTE_PACKAGE_HAS', '')
        self.license_file = config.get('LICENSE_FILE', '')
        self.mode = config.get('MODE', '1dn')
        from utils.xml_generator import parse_topology
        self.cm_count, self.dn_count = parse_topology(self.mode)

    def _connect_node(self, ip: str, port=None):
        """获取到指定节点的 SSH 连接（复用主连接或创建临时连接）。

        支持同 IP 不同端口场景（NAT/端口映射）：IP+端口都匹配才复用主连接。
        """
        node_port = port if port is not None else self.ssh.port
        if ip == self.ssh.host and node_port == self.ssh.port:
            return self.ssh
        # ROOT_PASSWORD 为 list 时按 CLUSTER_IP 索引取对应密码
        password = self.ssh.password
        root_pw = self.config.get('ROOT_PASSWORD', '')
        if isinstance(root_pw, list):
            cluster_ips = self.config.get('CLUSTER_IP', [])
            try:
                idx = cluster_ips.index(ip)
                password = root_pw[idx]
            except (ValueError, IndexError):
                pass
        ssh = SSHExecutor(
            host=ip,
            port=node_port,
            username=self.ssh.username,
            password=password
        )
        if not ssh.connect():
            self.logger.error(f"SSH 连接失败: {ip}:{node_port}")
            return None
        return ssh

    def configure_hostname(self) -> bool:
        """获取或设置各节点 hostname

        NODE_NAMES 为空: SSH 到各节点执行 hostname 获取真实值
        NODE_NAMES 已填: 校验数量与 CLUSTER_IP 一致，然后 SSH 到各节点执行 hostnamectl set-hostname
        """
        self.logger.info("检查各节点 hostname...")

        cluster_ips = self.config.get('CLUSTER_IP', [])
        if isinstance(cluster_ips, str):
            cluster_ips = [cluster_ips]

        node_names = self.config.get('NODE_NAMES', [])
        if not node_names or node_names == ['']:
            node_names = []

        # 严格校验数量
        if node_names and len(node_names) != len(cluster_ips):
            self.logger.error(
                f"NODE_NAMES 数量({len(node_names)}) 与 "
                f"CLUSTER_IP 数量({len(cluster_ips)}) 不一致"
            )
            return False

        hostnames = []
        ssh_ports = self.config.get('SSH_PORTS', [])
        for i, ip in enumerate(cluster_ips):
            node_port = int(ssh_ports[i]) if i < len(ssh_ports) else None
            ssh = self._connect_node(ip, port=node_port)
            if not ssh:
                return False
            try:
                stdout, _, code = ssh.execute("hostname")
                current = stdout.strip() if code == 0 else ""
                target = node_names[i] if node_names else ""

                if target and current != target:
                    ssh.execute_sudo(f"hostnamectl set-hostname {target}")
                    self.logger.info(f"[{ip}] hostname: {current} -> {target}")
                    hostnames.append(target)
                else:
                    if not current:
                        self.logger.error(f"[{ip}] 无法获取 hostname")
                        return False
                    self.logger.info(f"[{ip}] hostname: {current}")
                    hostnames.append(current)
            finally:
                if ssh is not self.ssh:
                    ssh.disconnect()

        self.config['NODE_NAMES'] = hostnames
        return True
    
    def _own_instance_pattern(self):
        r"""本实例路径归属正则：HOME_SITE 或 PGDATA(DATA_DIR/vastdata) 出现且后随非 \w 字符。
        边界很重要：/home/vastbase 不能匹配 /home/vastbase1（'1' 是 \\w，被 (?!\w) 排除），
        避免把共存实例误判为本实例。DATA_DIR 用 /vastdata 子路径精确匹配
        （裸 /data 太宽：复用仲裁场景旧实例 PGDATA 常也挂在 /data 下）。
        注：与本次配置同 HOME_SITE 或同 PGDATA 的实例无法区分——共存部署本就
        要求换用户/目录/端口隔离（backlog 方案 A），不满足隔离原则的场景不保护。
        """
        pgdata = self.data_dir.rstrip("/") + "/vastdata"
        return re.compile(
            re.escape(self.home_site) + r"(?!\w)|" + re.escape(pgdata) + r"(?!\w)"
        )

    def _check_foreign_cluster_processes(self) -> bool:
        """v2.0.11 #3 跨集群保护：cleanup pkill 前检测异集群 VastBase/GaussDB 进程。

        场景：复用仲裁/多实例共存。cleanup 的 pkill 按进程名全局杀（om_monitor/
        has_agent/has_server/gaussdb/cm_agent/cm_server），不分用户不分实例——
        勾了清理 = 杀掉旧集群仲裁（脑裂风险）/ 杀掉同机另一套实例。
        判定：进程命令行不含本次 HOME_SITE/PGDATA（带边界）→ 异集群。

        分级处置（self._cleanup_scope = 'full' | 'user-only'）：
        - 无异集群进程 → full（原样全局清理）
        - 异集群进程均在其它 OS 用户下（用户隔离部署）→ user-only：降级为
          仅按 username pkill + fuser 定向杀端口，异实例不受影响，强警告后继续
        - 异集群进程与本次 username 同用户（同用户多实例，无法区分）→ 中止；
          _FORCE_CLEANUP=True 时豁免为 full（风险自负）
        """
        self._cleanup_scope = "full"
        out, _, _ = self.ssh.execute(
            "ps -eo user:32,args | grep -E '/bin/(vastbase|gaussdb|has_server|"
            "has_agent|cm_server|cm_agent|om_monitor)( |$)' | grep -v grep || true"
        )
        if not out.strip():
            return True
        own_pat = self._own_instance_pattern()
        foreign = [ln.strip() for ln in out.splitlines()
                   if ln.strip() and not own_pat.search(ln)]
        if not foreign:
            self.logger.info("跨集群保护：检测到的 VastBase 进程均属于本实例（可安全清理）")
            return True

        same_user = [ln for ln in foreign if ln.split(None, 1)[0].rstrip('+') == self.username]
        force = _to_bool(self.config.get("_FORCE_CLEANUP", False), default=False)

        if same_user:
            # 同用户异实例：按用户杀也会误杀，只能中止（或用户显式豁免）
            if force:
                self.logger.warning(
                    "[跨集群保护] 检测到与本实例同用户 [{}] 的 {} 条异实例进程，"
                    "已按 _FORCE_CLEANUP 豁免（将全局清理，误杀风险自负）：".format(
                        self.username, len(same_user))
                )
                for ln in same_user[:10]:
                    self.logger.warning("  " + ln[:160])
                return True
            self.logger.error(
                "跨集群保护：检测到 {} 条异集群 VastBase/GaussDB 进程（其中 {} 条与"
                "本实例同用户 [{}]，清理无法区分归属）。已中止清理。异集群进程：".format(
                    len(foreign), len(same_user), self.username)
            )
            for ln in foreign[:10]:
                self.logger.error("  " + ln[:160])
            self.logger.error(
                "处理建议：① 新集群整体换 用户/目录/端口 隔离后不勾清理；"
                "② 确认可杀时，CLI 加 --force-cleanup 或 config 加 "
                "\"_FORCE_CLEANUP\": true 重新执行。"
            )
            return False

        # 异集群进程全在其它用户下：降级为仅按用户清理，异实例安全
        self._cleanup_scope = "user-only"
        self.logger.warning(
            "[跨集群保护] 检测到 {} 条异集群 VastBase/GaussDB 进程（均属其它用户，"
            "与本实例用户隔离）。清理降级为仅按用户 [{}] 定向清理，全局 pkill 已跳过，"
            "异实例不受影响。异集群进程：".format(len(foreign), self.username)
        )
        for ln in foreign[:10]:
            self.logger.warning("  " + ln[:160])
        return True

    def _check_port_conflicts(self) -> bool:
        """v2.0.11 #4 复用仲裁前置校验：目标端口被占用时提前报错。

        PGPORT / CM_SERVER_PORT 被占用时（ss -lntp），取占用进程完整命令行
        判定归属：属于本实例（HOME_SITE/DATA_DIR 匹配）→ 放行（重装场景，
        后续 cleanup / _check_existing_db_safe 处理）；否则报错中止
        （异实例端口冲突，装到 gs_install 才炸太晚）。
        """
        ports = {}
        # getattr 兼容 Installer.__new__ 直造（单测）缺属性的构造方式
        pgport_val = str(getattr(self, "pgport", "") or self.config.get("PGPORT", "") or "")
        if pgport_val:
            ports[pgport_val] = "数据库端口(PGPORT)"
        # v2.0.13（2026-12-08 矩阵 S1 实锤）：1dn（cm_count==0）不检查 CM 端口。
        # 旧逻辑取 config 缺省 15000 一律入清单——共存场景（同机既有 1cm1dn 占
        # 15000，另装 1dn）被"CM 端口占用"误杀，而 1dn 根本不用 CM 端口。
        # getattr 兼容 Installer.__new__ 直造（单测）缺属性的构造方式。
        cm_port = str(self.config.get("CM_SERVER_PORT", "15000"))
        if getattr(self, "cm_count", 1) > 0 and cm_port:
            # v2.0.13（2026-12-08 矩阵 S5/S6 实锤）：CM/数据端口派生段碰撞校验。
            # VastBase CM 拓扑的 DN 主备 HA 端口 = dataPort+1、CM HA 端口 =
            # cmPort+1——用户填相同/相邻端口（如 dbPort=16200/cmPort=16201）会让
            # DN 的 HA 通道撞上 cm_server：cm_agent 的 HA 协议包打进 CM（日志
            # 特征 invalid frontend message type 0）→ CM 永远拿不到 DN 状态 →
            # 集群卡 Unavailable、DN 卡 Pending，装出死集群。CM 端口须与数据
            # 端口相隔 ≥2（标准组合 5432/15000 天然满足）。
            try:
                _cm_p, _db_p = int(cm_port), int(str(self.pgport))
                if _cm_p == _db_p or _cm_p in (_db_p + 1,) or (_cm_p + 1) in (_db_p, _db_p + 1):
                    self.logger.error(
                        "端口校验失败：CM 端口 {0} 与数据端口 {1} 的派生段相撞"
                        "（DN HA={2}、CM HA={3}）。CM 端口须与数据端口相隔 ≥2"
                        "（如 dbPort=5432/cmPort=15000）。".format(
                            _cm_p, _db_p, _db_p + 1, _cm_p + 1)
                    )
                    return False
            except ValueError:
                pass
        if getattr(self, "cm_count", 1) > 0 and cm_port and cm_port != str(self.pgport):
            ports[cm_port] = "CM 端口"
        own_pat = self._own_instance_pattern()
        for port, label in ports.items():
            if not port:
                continue
            # ss 可能不在登录用户 PATH（非 root 形态实测 /usr/sbin 缺失）——
            # 绝对路径 + 相对名 + netstat 三重回退
            out, _, _ = self.ssh.execute(
                "(/usr/sbin/ss -lntp 2>/dev/null || ss -lntp 2>/dev/null "
                "|| netstat -lntp 2>/dev/null) | grep -E ':{p} ' || true".format(p=port)
            )
            if not out.strip():
                continue
            pids = re.findall(r"pid=(\d+)", out)
            args_all = ""
            for pid in pids[:5]:
                a, _, _ = self.ssh.execute("ps -p {0} -o args= 2>/dev/null".format(pid))
                args_all += "\n" + (a or "")
            if own_pat.search(args_all):
                self.logger.info(
                    "{} {} 被本实例残留进程占用（后续 cleanup/安全检查处理）".format(label, port)
                )
                continue
            self.logger.error(
                "端口校验失败：{} {} 已被其它进程占用，继续安装会在核心安装阶段失败"
                "（GAUSS-50601/端口冲突）。占用详情：{}".format(label, port, out.strip()[:300])
            )
            if args_all.strip():
                self.logger.error("占用进程命令行：{}".format(args_all.strip()[:300]))
            self.logger.error(
                "处理建议：换端口（PGPORT/CM_SERVER_PORT），或停掉占用进程后重试。"
            )
            return False
        return True

    def _check_mesh_connectivity(self) -> bool:
        """v3.0.1 B9：装前全对全 CM/DB 端口 TCP 连通性预检。

        背景（2026-12-11 云安全组单向丢包案）：ping + SSH 预检全绿 ≠
        CM/DB 高位端口可达——云安全组只放行 22/ICMP 时，装完集群 CM
        凑不齐互联（DCF 选不出 leader）、数据库拉不起，现场极难定位。
        装前从本节点对所有对端逐端口 /dev/tcp 探测，按 rc+stderr 三分类
        （2026-12-16 真机实测：refused 与 Network is unreachable 都是
        rc=1 秒败，必须读输出判读，不能只看 rc）：
          rc=1 + "Connection refused"  = 网络可达、无人监听 = 装前正常形态 ✓
          rc=1 + unreachable/no route  = 路由不通（网段/网关错）→ 中止
          rc=0   端口有人听（对端有残留实例/复用，提示不中止；
                 本机侧占用由 _check_port_conflicts 判归属）
          rc=124 timeout 3s = SYN 被静默丢弃 = 安全组/防火墙拦截指纹 → 中止
        全对全由 Installer 逐节点执行天然合成（每节点各测其余对端）。
        端口集：PGPORT、PGPORT+1（DN HA）、CM、CM+1（CM HA）、CM+2
        （12-11 案实测 CM 用 base/+1/+2 三连段）。
        """
        # getattr 兼容 Installer.__new__ 直造（单测）缺属性的构造方式
        cluster_ip = getattr(self, "cluster_ip", None) or []
        peers = [ip for ip in cluster_ip if ip and ip != self.ssh.host]
        if len(cluster_ip) <= 1 or not peers:
            # 单机无对端，无互联需求
            return True

        try:
            db_p = int(str(self.pgport))
            ports = [(str(db_p), "数据端口"), (str(db_p + 1), "DN HA")]
        except (TypeError, ValueError):
            ports = []
        if getattr(self, "cm_count", 1) > 0:
            try:
                cm_p = int(str(self.config.get("CM_SERVER_PORT", "15000")))
                ports += [(str(cm_p + i), "CM 端口段") for i in (0, 1, 2)]
            except (TypeError, ValueError):
                pass
        if not ports:
            return True

        blocked, unreachable, listening = [], [], []
        for ip in peers:
            for port, label in ports:
                # stderr 兼 pty 合流形态并入 stdout 判读
                stdout, stderr, rc = self.ssh.execute(
                    'timeout 3 bash -c "echo > /dev/tcp/{0}/{1}"'.format(ip, port),
                    timeout=10,
                )
                blob = ((stdout or "") + (stderr or "")).strip()
                where = "{0}:{1}（{2}）".format(ip, port, label)
                if rc == 124:
                    blocked.append(where + " SYN 被静默丢弃")
                elif rc == 0:
                    listening.append(where)
                elif "refused" in blob.lower():
                    pass  # 秒败 refused = 可达无人听 = 装前正常形态
                else:
                    last = blob.splitlines()[-1] if blob else "rc={}".format(rc)
                    unreachable.append(where + " " + last[:80])
        if listening:
            self.logger.warning(
                "注意：对端端口装前已在监听 {}——对端可能有残留实例或端口被复用，"
                "若安装异常请先排查对端".format(", ".join(listening))
            )
        if blocked or unreachable:
            for line in blocked:
                self.logger.error(
                    "装前网络预检失败：本节点 [{0}] -> {1}，TCP 约 3 秒超时"
                    "（SYN 被静默丢弃 = 安全组/防火墙拦截指纹）".format(
                        self.ssh.host, line)
                )
            for line in unreachable:
                self.logger.error(
                    "装前网络预检失败：本节点 [{0}] -> {1}，网络不可达"
                    "（路由/网段不通，检查 IP 与路由）".format(self.ssh.host, line)
                )
            self.logger.error(
                "此形态下装完的集群 CM 无法互联（DCF 选主失败、数据库拉不起）。"
                "处理建议：云控制台/防火墙放行集群节点间 CM/DB 端口互访"
                "（建议内网全互通），放行后重试。"
            )
            return False
        self.logger.info(
            "全对全端口连通性预检通过（本节点 -> {} 对端，refused=正常装前形态）".format(
                ", ".join(peers))
        )
        return True

    def cleanup_old_installation(self) -> bool:
        """清理旧安装"""
        self.logger.info("开始清理旧安装...")
        # v2.0.11 #3：pkill 前跨集群保护（异集群进程存在即中止，防杀旧集群仲裁）
        if not self._check_foreign_cluster_processes():
            return False
        stdout, stderr, code = self.ssh.execute("systemctl is-active vastbase")
        if code == 0:
            self.ssh.execute_sudo("systemctl stop vastbase")
        stdout, stderr, code = self.ssh.execute("systemctl is-enabled vastbase")
        if code == 0:
            self.ssh.execute_sudo("systemctl disable vastbase")
        service_file = "/usr/lib/systemd/system/vastbase.service"
        stdout, stderr, code = self.ssh.execute(f"test -f {service_file}")
        if code == 0:
            self.ssh.execute_sudo(f"rm -f {service_file}")
            self.ssh.execute_sudo("systemctl daemon-reload")
        # 按 PGPORT 定向杀占用端口的进程（最可靠：无论进程属于哪个用户、叫什么名，
        # 只要占用 vastbase 端口就杀掉）。解决 gs_install GAUSS-50601 port occupied。
        # 覆盖非默认用户(vastbase1)/root 启动的残留进程——pkill -u 只杀指定用户有盲区。
        # （端口归属已由 _check_port_conflicts 预检：异实例占端口会提前中止，
        #  能走到这里的端口占用者只可能是本实例残留。）
        self.ssh.execute_sudo(f"fuser -k {self.pgport}/tcp 2>/dev/null || true")
        # 兜底1：杀 vastbase 用户所有进程（清理非端口监听的残留，如 om_monitor）
        if self.username:
            self.ssh.execute_sudo(f"pkill -9 -u {self.username} 2>/dev/null || true")
        # 兜底2：杀已知 vastbase 相关进程名（覆盖以 root 启动的 cm/om 进程）。
        # v2.0.11 跨集群保护降级（user-only）时跳过——全局 pkill 会误杀同机
        # 其它用户的异实例（复用仲裁/共存场景）
        if getattr(self, "_cleanup_scope", "full") == "full":
            for proc in ["om_monitor", "has_agent", "has_server", "gaussdb", "cm_agent", "cm_server"]:
                self.ssh.execute_sudo(f"pkill -9 {proc} 2>/dev/null || true")
        # 先 umount stats_temp 相关 tmpfs 挂载，否则 rm -rf 遇挂载点删不掉，
        # 残留 vastdata 空壳触发 _check_existing_db_safe 中止安装。
        # 覆盖：新方案 /stat_tmp + 旧方案 data_dir 下（PGDATA/stats_temp）。
        stats_root = self.config.get('STATS_TEMP_ROOT', '/stat_tmp')
        self.ssh.execute_sudo(
            f"umount {stats_root} 2>/dev/null; "
            f"mount -l -t tmpfs | awk '{{print $3}}' | grep -E '^{self.data_dir}(/|$)' "
            f"| xargs -r umount 2>/dev/null || true"
        )
        # v2.0.11 #2 收窄：只清本实例拥有的路径（不再 rm -rf DATA_DIR/* 与 /home/<u>/*）。
        # 原范围在共享目录场景是灾难：DATA_DIR=/data（默认）时 rm -rf /data/* 会删掉
        # 同机其它实例目录/客户文件/安装包源；rm -rf /home/<u>/* 会连 vbbackup 备份一起删。
        # 重装真正的依赖项（实测+历史事故核定）：
        #   - vastdata/vblogs/tmp：本实例数据/日志/socket 目录（vastdata 非空会撞
        #     _check_existing_db_safe；vblogs 残留旧 OM 状态）
        #   - soft/vastbase-installer：残留旧版 installer 会被 _packages_already_extracted
        #     幂等检查复用（版本混杂）；soft 根下的客户安装包（REMOTE_PACKAGES 源）保留
        #   - home_site/tool_site/has_site：本实例专属目录，整删由后续流程重建
        #   - /home/<u>/vasthome_<build>：gs_preinstall 另建的带版本后缀 OM 工具目录
        #     （GPHOME，含 script/pssh/gspylib），残留致 GAUSS-50202 must be empty
        #     （2026-10-15 真机实测发现）
        #   - .Vastbase：残留致 GAUSS-50219（历史事故实证）
        #   - /home/<u> 下工具产物（vb_guc_conf.sh/precheck 报告）；
        #     vbbackup（备份！）与用户其它文件保留；.bashrc 只 sed 删工具块
        precise_targets = [
            "{}/vastdata".format(self.data_dir),
            "{}/vblogs".format(self.data_dir),
            "{}/tmp".format(self.data_dir),
            "{}/vastbase-installer".format(self.soft_site),
            self.home_site,
            self.tool_site,
            self.has_site,
        ]
        for target in precise_targets:
            self.ssh.execute_sudo("rm -rf {}".format(shlex.quote(target)))
        if self.username:
            home = "/home/{}".format(self.username)
            # vasthome_<build> 版本后缀目录（glob 在 bash -c 提权 shell 内展开）
            self.ssh.execute_sudo(
                "rm -rf {h}/vasthome_* 2>/dev/null || true".format(h=shlex.quote(home))
            )
            self.ssh.execute_sudo(
                "rm -f {h}/.Vastbase {h}/vb_guc_conf.sh "
                "{h}/precheck.sh {h}/precheck_*.html 2>/dev/null || true".format(h=shlex.quote(home))
            )
            # .bashrc 里工具写的环境变量块用 sed 精准删除（保留用户其他配置）。
            self.ssh.execute_sudo(
                f"sed -i '/# BEGIN Vastbase 配置/,/# END Vastbase 配置/d' "
                f"/home/{self.username}/.bashrc 2>/dev/null || true"
            )
            # v2.0.11 stats tmpfs 单元按用户命名，一并停用清理
            svc = "set_tmpfs_owner_{}".format(self.username)
            self.ssh.execute_sudo(
                "systemctl disable {s} 2>/dev/null; systemctl stop {s} 2>/dev/null; "
                "rm -f /etc/systemd/system/{s}.service; systemctl daemon-reload || true".format(s=svc)
            )
        self.logger.info(
            "旧安装清理完成（收窄模式：仅清本实例路径 "
            "[{}/vastdata {}/vblogs {}/tmp installer/home/tool/has/.Vastbase]，"
            "DATA_DIR 与 /home/<用户>/ 下的其它内容（含备份 vbbackup）未动）".format(
                self.data_dir, self.data_dir, self.data_dir
            )
        )
        return True
    
    def _check_existing_db_safe(self) -> bool:
        """安全检查：确认用户名下没有正在运行的 vastbase 数据库。

        在用户已存在（预建/残留）时调用，避免误装破坏现有环境。
        检测信号：
          1. 该用户名下有活的 gaussdb 进程（真正在运行的库）
          2. DATA_DIR/vastdata 存在且非空（已装且未被 cleanup 清除，可能是别人的库）
        任一命中即中止安装。两者都没有则视为安全的空环境，允许继续。
        """
        username = self.username

        # 信号1：该用户名下有活的 gaussdb 进程
        stdout, _, code = self.ssh.execute(
            "ps -u {} -o comm= 2>/dev/null | grep -x gaussdb | head -1".format(
                shlex.quote(username)
            )
        )
        if code == 0 and stdout.strip():
            self.logger.error(
                "安全检查失败：用户 [{}] 名下有正在运行的 gaussdb 进程，"
                "疑似已存在运行的 Vastbase 数据库。为避免破坏现有环境，已中止安装。"
                "如确认要重装，请先停止该数据库或清理环境。".format(username)
            )
            return False

        # 信号2：数据目录 vastdata 存在且非空（已装且 cleanup 未覆盖）。
        # v2.0.11 改提权执行：vastdata 属 dbuser 700，非 root 登录用户 ls 不进去
        vastdata = "{}/vastdata".format(self.data_dir)
        stdout, _, code = self.ssh.execute_sudo(
            'test -d "{}" && ls -A "{}" 2>/dev/null | head -1'.format(vastdata, vastdata)
        )
        if code == 0 and stdout.strip():
            self.logger.error(
                "安全检查失败：数据目录 [{}] 已存在且非空，疑似已有 Vastbase 安装。"
                "cleanup 未将其清除（可能配置的 DATA_DIR 与现有库不同）。"
                "为避免破坏现有数据，已中止安装。如确认要重装，请先手动清理该目录。".format(vastdata)
            )
            return False

        self.logger.info(
            "用户 [{}] 已存在，安全检查通过（无运行中的数据库，无残留 vastdata）".format(username)
        )
        return True

    def _chpasswd(self) -> bool:
        """设置/重置安装用户 OS 密码（v3.0.1 B4：失败日志必须带 stderr）。

        12-09 UOS 客户实锤：等保加固机 pam_pwhistory enforce_for_root 拒绝复用
        旧密码（"密码已使用"），旧日志只打一行"用户密码重置失败"不含 stderr，
        现场绕一大圈手测 chpasswd 才破案。/etc/security/opasswd 按密码值记历史
        且 userdel 不清除 → 表单默认密码是常量时，加固机重装必炸（B5 联动）。
        """
        stdout, stderr, code = self.ssh.execute_sudo(
            "echo {} | chpasswd".format(
                shlex.quote("{}:{}".format(self.username, self.db_password))
            )
        )
        if code == 0:
            return True
        err_blob = (stderr or '').strip() or (stdout or '').strip()
        self.logger.error(
            "用户密码设置失败: {}（rc={}）stderr: {}".format(
                self.username, code, err_blob or '(空)'
            )
        )
        low = err_blob.lower()
        if 'already been used' in low or '密码已使用' in err_blob or 'pwhistory' in low:
            self.logger.error(
                "★根因疑似 pam_pwhistory 密码历史校验（等保加固常见，root 也拦）："
                "/etc/security/opasswd 按密码值记历史且 userdel 不清除。"
                "请更换一个未用过的密码后重试（表单默认密码是常量，重装必撞）。"
            )
        return False

    def create_user_and_directories(self) -> bool:
        """创建用户和目录"""
        self.logger.info("开始创建用户和目录...")
        # v2.0.11 #4：端口前置校验（cleanup 未勾选时也拦截异实例端口冲突）
        if not self._check_port_conflicts():
            return False
        # v3.0.1 B9：全对全 CM/DB 端口连通性预检（每节点测对端，逐节点合成全对全）
        if not self._check_mesh_connectivity():
            return False
        stdout, stderr, code = self.ssh.execute(
            "getent group {}".format(shlex.quote(self.groupname))
        )
        if code != 0:
            stdout, stderr, code = self.ssh.execute_sudo(
                "groupadd {}".format(shlex.quote(self.groupname))
            )
            if code != 0:
                self.logger.error("用户组创建失败: {}".format(self.groupname))
                return False

        stdout, stderr, code = self.ssh.execute(
            "id {}".format(shlex.quote(self.username))
        )
        if code != 0:
            stdout, stderr, code = self.ssh.execute_sudo(
                "useradd -m -g {} -s /bin/bash {}".format(
                    shlex.quote(self.groupname), shlex.quote(self.username)
                )
            )
            if code != 0:
                self.logger.error("用户创建失败: {}".format(self.username))
                return False

            if not self._chpasswd():
                return False
        else:
            # 用户已存在（预建或上次残留）——安全检查：确认该用户名下没有正在运行的
            # vastbase 数据库，避免误装破坏现有环境。cleanup 应已停旧服务，
            # 若此处仍检测到运行中的库，说明是别人的环境，必须中止。
            if not self._check_existing_db_safe():
                return False
            # 方案A：已存在用户（预建/上次残留）强制重置密码为当前配置值。
            # 残留 vastbase 用户保留的是上次安装的旧密码，而 gs_preinstall
            # createTrustForCommonUser 用本次配置密码建 vastbase 互信，旧密码
            # 不匹配 → GAUSS-51632。强制 chpasswd 刷掉，与新建分支写法一致。
            if not self._chpasswd():
                return False
            self.logger.info(
                "用户 [{}] 已存在，已强制重置密码为当前配置值".format(self.username)
            )
            # home 健康检查：已存在用户的 home 可能被手工清理整删（rm -rf /home/<user>）
            # 或属主漂移（root）。无 home 时 ssh 登录异常 → gs_preinstall 建 dbuser
            # 互信 SSH exception（GAUSS-51101）/ gs_preinstall GAUSS-50202（home 须空
            # 且可写）。此处在 Phase 1 自动修复，而不是装到一半才炸。
            if not self._ensure_user_home():
                return False

        # OS 密码永不过期（客户标准：数据库用户密码不过期）。Linux 默认 90 天过期，
        # 过期后 gs_preinstall 建互信/运维 su 登录会在 90 天后突然失败。
        # DB 层的 password_effect_time 由标准化参数脚本设置（SecureAccess）。
        stdout, stderr, code = self.ssh.execute_sudo(
            "chage -M -1 {}".format(shlex.quote(self.username))
        )
        if code != 0:
            self.logger.warning(
                "chage -M -1 失败（密码过期策略未改，可能 90 天后过期）: {}".format(
                    (stderr or stdout or "").strip()
                )
            )
        else:
            self.logger.info("用户 [{}] 密码已设为永不过期".format(self.username))

        # crontab 白名单：非默认用户名（如 vastbase1 共存/多实例）不在 /etc/cron.allow
        # 时，外部工具 vb_tool awr enable 内部用 crontab 写采样任务会报
        # "not allowed to use this program (crontab)"（2026-12-02 .16 单机 vastbase1
        # 实测实锤）。默认用户 vastbase 由厂商装机时放入 cron.allow 故从未暴露。
        # 工具自身装后 crontab（core_guard/logCleanup/backup）走 root 的 crontab -u
        # 不受此限，只有 vb_tool awr enable 这条外部链路受影响。幂等追加修复。
        self._allow_user_crontab()

        if not self.configure_dbuser_sudoers():
            return False

        # 残留属主预检必须在任何 mkdir/chown 变更之前执行：
        # 若 dataDir 落在别人的目录树上（如复用仲裁节点上旧集群的 vastbase 目录），
        # 先中止，避免下面的 chown {data_dir} 把旧集群的父目录属主抢走。
        if not self._check_residual_dirs_owner():
            return False

        if not self._create_instance_dirs():
            return False
        # dbuser 视角实测写入：root 建目录全成功不代表 dbuser 能穿越父目录
        # （复用仲裁节点 /data=旧集群用户 700 的场景），gs_preinstall 才会炸
        if not self._check_dbuser_path_traversal():
            return False
        self.logger.info("用户和目录创建完成")
        return True

    def _create_instance_dirs(self) -> bool:
        """创建本实例目录并授权（权限模型对齐用户装机标准）。

        v2.0.13（2026-12-08 R8 用户实测修正）：旧版把 DATA_DIR/BACKUP_DIR 顶目录
        （如 /data、/backup）也 chmod 700 + chown dbuser——顶目录常被多应用共享
        （/data/soft 与其它应用目录共存是常态），整目录 700 会把其它应用挡在门外。
        用户装机标准：
          mkdir -p /data/{soft,vastdata,vblogs};  chmod 700 /data/{soft,vastdata,vblogs}
          mkdir -p /backup/{backup,archive_wals,core_pattern}; chmod 700 同上
          chown vastbase /data /backup（顶目录属 dbuser、保持 755 可遍历；
          不做 -R 递归——递归会抢走同机其它应用目录的属主）
        - 顶目录：mkdir -p + 显式 chmod 755 + chown（非递归）。显式 chmod 是因为
          mkdir -p -m 对已存在目录不改权限——旧版装出的 700 顶目录必须改回来。
        - 专用子目录：mkdir -p -m 700 + chown（非递归）。
        """
        top_dirs = [self.data_dir, self.backup_dir]
        sub_dirs = [
            self.soft_site,                      # {DATA_DIR}/soft（安装包）
            f"{self.data_dir}/vastdata",         # 数据
            f"{self.data_dir}/vblogs",           # 日志（gs_preinstall/OM 需要）
            f"{self.data_dir}/tmp",              # 临时区（precheck 上传/staging）
            f"{self.backup_dir}/core_pattern",   # core dump 归集
            f"{self.backup_dir}/archive_wals",   # WAL 归档
            self.tool_site,                      # /home/<u>/tool
            self.has_site,                       # /home/<u>/has
        ]
        for d in top_dirs:
            self.cmd.mkdir(d, mode="755", sudo=True)
            # 修复旧版残留的 700 顶目录（mkdir -p -m 不作用于已存在目录）
            self.ssh.execute_sudo(f"chmod 755 {shlex.quote(d)}")
        for d in sub_dirs:
            stdout, stderr, code = self.cmd.mkdir(d, mode="700", sudo=True)
            if code != 0:
                self.logger.error(
                    "目录创建失败: {} ({})".format(d, (stderr or stdout or "").strip())
                )
                return False
        for d in top_dirs + sub_dirs:
            stdout, stderr, code = self.cmd.chown(
                d, self.username, self.groupname, sudo=True
            )
            if code != 0:
                self.logger.error(
                    "目录属主设置失败: {} ({})".format(d, (stderr or stdout or "").strip())
                )
                return False
        return True

    def _check_residual_dirs_owner(self) -> bool:
        """预检：安装将写入的深层路径若已存在，属主必须是 vastbase。

        gs_preinstall createDirs（PreInstallUtility prepareGivenPath）对已存在路径
        只查属主可写，不修复属主——残留的 root 属主子目录会在这里报
        GAUSS-50102 "not writable for vastbase"（如跳过清理旧安装重装时）。
        在 Phase 1 提前暴露并给出修复指引，而不是等上传解压完 8 分钟后才在
        gs_preinstall 炸。检查范围：XML 各节点路径的本地等价（vblogs/tmp/vastdata）。
        """
        subpaths = [
            f"{self.data_dir}/vblogs",
            f"{self.data_dir}/vblogs/vastbase",
            f"{self.data_dir}/tmp",
            f"{self.data_dir}/vastdata",
        ]
        bad = []
        for path in subpaths:
            stdout, stderr, code = self.ssh.execute(
                "if [ -d {p} ]; then stat -c '%U' {p}; fi".format(p=shlex.quote(path))
            )
            if code == 0 and stdout.strip() and stdout.strip() != self.username:
                bad.append((path, stdout.strip()))
        if bad:
            detail = "; ".join("{}={}".format(p, u) for p, u in bad)
            self.logger.error(
                "残留目录属主不是 {}：{}。gs_preinstall 会报 GAUSS-50102 "
                "(not writable)。请勾选「清理旧安装」重装，或手工修复："
                "chown -R {}:{} {}".format(
                    self.username, detail, self.username, self.groupname,
                    " ".join(shlex.quote(p) for p, _ in bad),
                )
            )
            return False
        return True

    def _check_dbuser_path_traversal(self) -> bool:
        """预检：dbuser 能否真实穿越父目录并写入 data_dir（dbuser 视角）。

        工具全程 root 执行（root 无视权限穿越，mkdir/chown 都会成功），但
        gs_preinstall createDirs 以 dbuser 身份 pssh 执行——Linux 访问深层路径
        需要逐层父目录的 x 权限。客户现场实例：/data 属主是另一套集群的
        vastbase2 且 700，复用仲裁节点上装新集群（vastbase3），工具 root 建
        /data/vastbase3 + chown 全部成功，但 vastbase3 在 /data 无 x 权限 →
        路径解析 EACCES → gs_preinstall GAUSS-50102 not writable（换用户/换
        子路径/换端口都无效，因为共享同一个父目录）。
        root 视角的 stat 检查发现不了这个问题，必须以 dbuser 实测 touch。
        修复指引：chmod 711 <父目录>（o+x 只授穿越权不授浏览权，Oracle 多
        实例共存的标准做法，不影响旧集群属主）。
        """
        probe = f"{self.data_dir}/.vb_install_probe"
        # runuser 比 su 轻（不启动 login shell，不踩 .bashrc/.Vastbase 污染）；
        # runuser 需根权限，v2.0.11 统一走 execute_sudo（非 root 提权兼容）
        cmd = (
            "runuser -u {u} -- sh -c 'touch {p} && rm -f {p}' 2>&1".format(
                u=shlex.quote(self.username), p=shlex.quote(probe)
            )
        )
        stdout, stderr, code = self.ssh.execute_sudo(cmd)
        output = (stdout + stderr).strip()
        if code != 0:
            # 定位第一个 vastbase 无 x 权限的祖先目录，给出精确修复命令。
            # 从 data_dir 的父目录开始向上探测：data_dir 自身刚被 chown 给
            # vastbase（cd 必然成功），挡路的一定在更上层。
            ancestor_cmd = (
                "p=$(dirname {d}); while [ \"$p\" != \"/\" ]; do "
                "runuser -u {u} -- sh -c \"cd '$p'\" 2>/dev/null || "
                "{{ echo \\\"$p\\\"; break; }}; "
                "p=$(dirname \"$p\"); done".format(
                    u=shlex.quote(self.username), d=shlex.quote(self.data_dir)
                )
            )
            a_out, _, _ = self.ssh.execute_sudo(ancestor_cmd)
            blocker = a_out.strip().splitlines()[-1].strip().strip('"') if a_out.strip() else ""
            fix = (
                "chmod 711 {}".format(shlex.quote(blocker))
                if blocker else
                "chmod 711 {} 及其各级父目录".format(shlex.quote(self.data_dir))
            )
            self.logger.error(
                "数据库用户 [{}] 无法写入 {}（{}）。gs_preinstall 会报 GAUSS-50102 "
                "(not writable)——通常是父目录属主是其他用户且无 o+x（如复用节点上 "
                "/data=旧集群用户 700）。修复：{}（o+x 只授穿越权，不影响原属主），"
                "或为集群换一个不冲突的根目录。".format(
                    self.username, self.data_dir, output or " Permission denied",
                    fix,
                )
            )
            return False
        return True

    def _ensure_user_home(self) -> bool:
        """已存在用户的 home 健康检查与自动修复。

        场景：用户名下无正在运行的库（安全检查已过），但 home 被整删
        （rm -rf /home/<user>，用户还在）、属主漂移（root）、或 home 内容被
        cleanup 清空后 .bashrc 缺失。后果：
        - 无 home → ssh 登录异常 → gs_preinstall 建 dbuser 互信
          SSH exception（GAUSS-51101）
        - home 属主 root/不可写 → gs_preinstall GAUSS-50202/50205
        - 无 .bashrc → gs_preinstall 注册 ssh-agent 时 sed .bashrc 报错
          GAUSS-51632 "Failed to update env file"（cleanup rm -rf home/* 会删掉）
        修复动作（保守，不清已有内容）：
        - home 不存在 → mkdir + 拷 /etc/skel 模板 + chown + 700
        - 属主错 → chown -R（不动内容）
        - .bashrc/.bash_profile 缺失 → 从 /etc/skel 补
        """
        home = f"/home/{self.username}"
        stdout, _, code = self.ssh.execute(f"test -d {home} && stat -c '%U' {home}")
        out = stdout.strip()
        if code != 0:
            # 不存在 → 重建（useradd -m 的等价动作：目录 + skel 模板）
            self.ssh.execute_sudo(
                f"mkdir -p {home} && cp -r /etc/skel/. {home}/ 2>/dev/null || true"
            )
            self.ssh.execute_sudo(
                f"chown -R {self.username}:{self.groupname} {home} && chmod 700 {home}"
            )
            self.logger.info(
                "用户 [{}] 的 home 不存在，已重建（含 skel 模板）: {}".format(
                    self.username, home
                )
            )
        elif out != self.username:
            # 存在但属主不对 → 修属主（不清内容）
            self.ssh.execute_sudo(
                f"chown -R {self.username}:{self.groupname} {home}"
            )
            self.logger.warning(
                "用户 [{}] 的 home 属主是 [{}]（应为本人），已修正属主".format(
                    self.username, out
                )
            )
        # .bashrc/.bash_profile 兜底：cleanup rm -rf home/* 会连 skel 文件一起删，
        # gs_preinstall 注册 ssh-agent 需要 sed /home/<u>/.bashrc（GAUSS-51632）。
        # 注意不用 for..do..done：经 sudo -S 包装后外层 bash 会在顶层解析到
        # 裸 do 关键字报语法错误（实测 23:29 24 节点），平铺命令最稳。
        self.ssh.execute_sudo(
            f"test -f {home}/.bashrc || cp /etc/skel/.bashrc {home}/.bashrc 2>/dev/null || true"
        )
        self.ssh.execute_sudo(
            f"test -f {home}/.bash_profile || cp /etc/skel/.bash_profile {home}/.bash_profile 2>/dev/null || true"
        )
        self.ssh.execute_sudo(
            f"chown {self.username}:{self.groupname} {home}/.bashrc {home}/.bash_profile 2>/dev/null || true"
        )
        # 复核（v2.0.11 改提权执行：home 是 700，非 root 登录用户无权 test -f）
        stdout, _, code = self.ssh.execute_sudo(
            f"test -d {home} && test \"$(stat -c '%U' {home})\" = {shlex.quote(self.username)} "
            f"&& test -f {home}/.bashrc && echo OK"
        )
        if code != 0 or "OK" not in stdout:
            self.logger.error("用户 [{}] home 修复失败: {}".format(self.username, home))
            return False
        return True

    def _allow_user_crontab(self) -> bool:
        """把 dbuser 幂等追加进 /etc/cron.allow（crontab 白名单）。

        外部工具 vb_tool awr enable 内部以当前用户执行 crontab 写采样任务；
        非默认用户名（vastbase1 等共存/多实例）不在 cron.allow 时直接报
        "not allowed to use this program (crontab)" → AWR 采样静默失败。
        默认用户 vastbase 由厂商装机放进 cron.allow，故此前从未暴露。
        注意：一旦存在 cron.allow，cron.deny 即失效，故只维护 allow 即可。
        """
        username = shlex.quote(self.username)
        # 文件不存在则创建（先 ensure 存在，再 grep 判断幂等）
        self.ssh.execute_sudo(
            "touch /etc/cron.allow; "
            "grep -qxF {u} /etc/cron.allow 2>/dev/null || echo {u} >> /etc/cron.allow"
            .format(u=username)
        )
        stdout, _, code = self.ssh.execute_sudo("grep -qxF {u} /etc/cron.allow".format(u=username))
        if code == 0:
            self.logger.info("用户 [{}] 已加入 crontab 白名单 (/etc/cron.allow)".format(self.username))
        else:
            self.logger.warning("用户 [{}] 加入 /etc/cron.allow 失败，vb_tool AWR 采样可能无法启用".format(self.username))
        return code == 0

    def configure_dbuser_sudoers(self) -> bool:
        """为 dbuser 配置免密 sudo 规则并校验"""
        self.logger.info("开始配置 dbuser sudoers...")

        sudoers_file = "/etc/sudoers"
        sudoers_dir = "/etc/sudoers.d"
        include_line = "#includedir /etc/sudoers.d"
        # v2.0.11：规则文件按 username 命名（多实例共存时不再互相覆盖）
        rule_file = "{}/{}".format(sudoers_dir, self.username)
        full_range = _to_bool(self.config.get("SUDOERS_FULL_RANGE", True), default=True)
        if full_range:
            rule_content = "{} ALL=(ALL) NOPASSWD: ALL".format(self.username)
        else:
            limited_commands = self._resolve_sudoers_limited_commands()
            if not limited_commands:
                self._warn_dbuser_sudoers_failed(
                    "{} ALL=(ALL:ALL) NOPASSWD:<ifconfig绝对路径>,<fio绝对路径>".format(
                        self.username
                    )
                )
                return True
            rule_content = "{} ALL=(ALL:ALL) NOPASSWD:{}".format(
                self.username, ",".join(limited_commands)
            )
        backup_sudoers = "/etc/sudoers.auto-install.bak"
        backup_rule = "{}/{}.auto-install.bak".format(sudoers_dir, self.username)

        stdout, stderr, code = self.ssh.execute(
            "grep -Eq {} {}".format(
                shlex.quote(r"^[[:space:]]*#includedir[[:space:]]+/etc/sudoers\.d([[:space:]]|$)"),
                shlex.quote(sudoers_file)
            )
        )
        include_exists = (code == 0)

        if not include_exists:
            stdout, stderr, code = self.ssh.execute_sudo(
                "cp -f {} {}".format(
                    shlex.quote(sudoers_file), shlex.quote(backup_sudoers)
                )
            )
            if code != 0:
                self.logger.error("备份 /etc/sudoers 失败")
                self._warn_dbuser_sudoers_failed(rule_content)
                return True

            stdout, stderr, code = self.ssh.execute_sudo(
                "printf '\\n%s\\n' {} >> {}".format(
                    shlex.quote(include_line), shlex.quote(sudoers_file)
                )
            )
            if code != 0:
                self.logger.error("写入 /etc/sudoers includedir 失败")
                self._warn_dbuser_sudoers_failed(rule_content)
                return True

        stdout, stderr, code = self.ssh.execute_sudo(
            "mkdir -p {}".format(shlex.quote(sudoers_dir))
        )
        if code != 0:
            self.logger.error("创建 sudoers.d 目录失败")
            self._warn_dbuser_sudoers_failed(rule_content)
            return True

        stdout, stderr, code = self.ssh.execute_sudo(
            "test -f {rule} && cp -f {rule} {backup} || true".format(
                rule=shlex.quote(rule_file),
                backup=shlex.quote(backup_rule)
            )
        )
        if code != 0:
            self.logger.error("备份 sudoers 规则文件失败")
            self._warn_dbuser_sudoers_failed(rule_content)
            return True

        stdout, stderr, code = self.ssh.execute_sudo(
            "printf '%s\\n' {} > {}".format(
                shlex.quote(rule_content), shlex.quote(rule_file)
            )
        )
        if code != 0:
            self.logger.error("写入 sudoers 规则失败")
            self._restore_dbuser_sudoers(include_exists, backup_sudoers, backup_rule, sudoers_file, rule_file)
            self._warn_dbuser_sudoers_failed(rule_content)
            return True

        stdout, stderr, code = self.ssh.execute_sudo(
            "chmod 0440 {}".format(shlex.quote(rule_file))
        )
        if code != 0:
            self.logger.error("设置 sudoers 规则权限失败")
            self._restore_dbuser_sudoers(include_exists, backup_sudoers, backup_rule, sudoers_file, rule_file)
            self._warn_dbuser_sudoers_failed(rule_content)
            return True

        # visudo -c -f 只校验工具写的 vastbase 规则文件，不受客户预存的其他 sudoers.d 文件
        # （如 fuda 等，可能权限不对）影响。visudo -c（无-f）检查全部文件，客户预存文件
        # 权限问题会导致整体失败，误判工具的规则有问题（实际规则 parsed OK）。
        stdout, stderr, code = self.ssh.execute_sudo("visudo -c -f {}".format(rule_file), timeout=30)
        if code != 0:
            self.logger.error("sudoers 配置校验失败: {}".format(stderr.strip()[:200]))
            self._restore_dbuser_sudoers(include_exists, backup_sudoers, backup_rule, sudoers_file, rule_file)
            self._warn_dbuser_sudoers_failed(rule_content)
            return True

        verify_cmd = (
            "su - {} -c {}".format(
                shlex.quote(self.username),
                shlex.quote("sudo -n /bin/sh -c 'id -u && whoami'")
            )
        )
        stdout, stderr, code = self.ssh.execute_sudo(verify_cmd, timeout=15)
        verify_lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        if code != 0 or len(verify_lines) < 2 or verify_lines[1] != "root":
            self.logger.error("dbuser 免密 sudo 校验失败")
            self._restore_dbuser_sudoers(include_exists, backup_sudoers, backup_rule, sudoers_file, rule_file)
            self._warn_dbuser_sudoers_failed(rule_content)
            return True

        self.ssh.execute_sudo(
            "rm -f {} {}".format(
                shlex.quote(backup_sudoers), shlex.quote(backup_rule)
            )
        )
        self.logger.info("dbuser sudoers 配置完成")
        return True

    def _warn_dbuser_sudoers_failed(self, rule_content: str) -> None:
        """记录 sudoers 配置失败告警，但不中止安装"""
        self.logger.warning("sudo权限配置失败，虚拟IP可能无法正常工作")
        self.logger.warning("请手工在每台节点的visudo添加以下规则：{}".format(rule_content))

    def _resolve_sudoers_limited_commands(self):
        """解析有限 sudo 权限所需命令的真实绝对路径"""
        commands = []
        for name in ("ifconfig", "fio"):
            stdout, stderr, code = self.ssh.execute(
                "readlink -f $(command -v {} 2>/dev/null) 2>/dev/null".format(
                    shlex.quote(name)
                )
            )
            path = stdout.strip() if code == 0 else ""
            if not path:
                if name == "fio":
                    commands.append("/bin/fio")
                    continue
                self.logger.error("无法解析 sudo 有限权限命令路径: {}".format(name))
                return []
            commands.append(path)
        return commands

    def _restore_dbuser_sudoers(self, include_exists: bool, backup_sudoers: str,
                                backup_rule: str, sudoers_file: str, rule_file: str) -> None:
        """sudoers 配置失败时恢复现场"""
        if not include_exists:
            self.ssh.execute_sudo(
                "test -f {backup} && cp -f {backup} {target} || true".format(
                    backup=shlex.quote(backup_sudoers),
                    target=shlex.quote(sudoers_file)
                )
            )
        self.ssh.execute_sudo(
            (
                "test -f {backup} "
                "&& cp -f {backup} {target} && chmod 0440 {target} "
                "|| rm -f {target}"
            ).format(
                backup=shlex.quote(backup_rule),
                target=shlex.quote(rule_file)
            )
        )
        self.ssh.execute_sudo(
            "rm -f {} {}".format(
                shlex.quote(backup_sudoers), shlex.quote(backup_rule)
            )
        )

    def _run_sudo_step(self, title: str, cmd: str, timeout: int = 120) -> bool:
        """执行安装步骤命令并检查真实退出码"""
        stdout, stderr, code = self.ssh.execute_sudo(cmd, timeout=timeout)
        if code != 0:
            self.logger.error(f"{title}失败，退出码: {code}")
            if stdout.strip():
                self.logger.error(f"stdout: {stdout.strip()}")
            if stderr.strip():
                self.logger.error(f"stderr: {stderr.strip()}")
            return False
        return True
    
    def _packages_already_extracted(self) -> bool:
        """检查远程是否已有完整解压的安装包

        判据：SOFT_SITE/vastbase-installer/script/gs_preinstall 存在且可执行。
        gs_preinstall 是 Phase 2 后续步骤（run_preinstall）的必需入口，
        其存在表明 extract_packages 的完整解压流程已跑过。

        局限：仅判断存在性，不校验版本或完整性。如更换安装包后想强制重传，
        需 SSH 到目标节点执行 `rm -rf $SOFT_SITE/vastbase-installer/`。
        """
        gs_preinstall_path = f"{self.soft_site}/vastbase-installer/script/gs_preinstall"
        _, _, code = self.ssh.execute(f"test -x {gs_preinstall_path}")
        return code == 0

    def _stage_remote_packages(self, need_has: bool) -> bool:
        """远端机内安装包模式：校验路径存在 → cp 到 soft 目录（免 SFTP 上传）。

        客户场景：网络慢 scp 上传 250MB 需数分钟，客户提前把安装包（含 HAS）
        直接拷贝到目标机器（如 /tmp/）。此模式下：
        - 逐包校验机内路径存在（root 可读），不存在立即报错给出路径
        - cp 到 soft 目录（cp 而非 mv——保留客户原始文件，soft 目录由工具管理）
        - 后续解压流程与上传模式完全一致（通配 *Vastbase-G100*.tar.gz）
        """
        packages = [("数据库安装包", self.remote_package_normal or self.package_normal)]
        if need_has:
            packages.append(("HAS 安装包", self.remote_package_has or self.package_has))

        for label, src in packages:
            if not src:
                self.logger.error(f"远端模式缺少{label}路径")
                return False
            # v2.0.11 改提权检查：包常在 root 放置的目录（如 /data 700 vastbase），
            # 非 root 登录用户（堡垒机禁 root）无穿越权限 → 裸 test -r 误报不存在
            stdout, stderr, code = self.ssh.execute_sudo(
                "test -r {p} && echo FOUND".format(p=shlex.quote(src))
            )
            if code != 0 or "FOUND" not in stdout:
                size_hint = ""
                stdout2, _, _ = self.ssh.execute_sudo(
                    "ls -lh {d}/*.tar.gz 2>/dev/null | head -5".format(
                        d=shlex.quote(os.path.dirname(src) or "/")
                    )
                )
                if stdout2.strip():
                    size_hint = "\n该目录下可读的 tar.gz：\n" + stdout2.strip()
                self.logger.error(
                    "机器内{}路径不存在或不可读: {}{}。"
                    "请检查路径拼写，或将安装包拷贝到目标机器后重试。".format(
                        label, src, size_hint
                    )
                )
                return False
            self.logger.info(f"机器内{label}就绪: {src}")

            dest = f"{self.soft_site}/{os.path.basename(src)}"
            if src.rstrip("/") == dest.rstrip("/"):
                # v2.0.11：包源本就在 SOFT_SITE 下（cp 同文件报错），跳过拷贝
                self.logger.info(f"{label}已在解压目录，无需拷贝: {dest}")
            else:
                stdout, stderr, code = self.ssh.execute_sudo(
                    "cp -f {s} {d}".format(s=shlex.quote(src), d=shlex.quote(dest)),
                    timeout=600,
                )
                if code != 0:
                    self.logger.error(
                        "{} 拷贝失败 {} -> {}: {}".format(
                            label, src, dest, (stderr or stdout or "").strip()
                        )
                    )
                    return False
                self.logger.info(f"{label}已拷贝到解压目录: {dest}")
        return True

    def extract_packages(self) -> bool:
        """
        解压安装包（HAS+普通包模式）
        本地发包架构：本地检查 -> SFTP上传 -> 远程解压

        1dn 模式（cm_count=0）无 CM，不需要 HAS 包，跳过 HAS 相关步骤。
        """
        self.logger.info("开始解压安装包...")

        # 1. 检查本地 packages 目录
        if not self.package_normal:
            self.logger.error("未配置主安装包路径")
            return False
        # HAS 包仅集群模式（cm_count>0）需要
        need_has = self.cm_count > 0
        if need_has and not self.package_has:
            self.logger.error("集群模式需要 HAS 包但未配置")
            return False
        if not need_has:
            self.logger.info("单机模式（1dn），跳过 HAS 包")

        # 幂等性检查：远程已完整解压则跳过上传与解压
        if self._packages_already_extracted():
            self.logger.info(
                "检测到远程已存在完整解压的安装包，跳过上传与解压"
            )
            return True

        # 2/3/4. 包获取：远端机内路径模式（免上传）或 本地检查+SFTP 上传
        if self.remote_packages:
            # 远端模式：先建目录清残留，再校验机内路径并 cp 到 soft。
            # v2.0.11 修自噬：包源可能与 SOFT_SITE 同目录（如默认 /data/soft 放包），
            # 预清理的 *Vastbase-G100*.tar.gz 会把源包删掉 → test -r 源失败
            # （此前被"已有解压残留→幂等跳过"掩盖，清残留后暴露）。预清理排除源文件。
            self.cmd.mkdir(self.soft_site, sudo=True)
            # 排除名单始终含配置的 HAS 源——2026-11-24 实测：1dn（need_has=False）
            # 时旧逻辑不排除 HAS 源，find 把机内所有 HAS 包全删了（含操作员留存、
            # 后续 1cm1dn 要用的包）。1dn 本就不解压 HAS，排除它不影响 glob 正确性。
            _remote_srcs = [
                self.remote_package_normal or self.package_normal or "",
                self.remote_package_has or self.package_has or "",
            ]
            _excl = "".join(
                "! -name {} ".format(shlex.quote(os.path.basename(s)))
                for s in _remote_srcs if s
            )
            self.ssh.execute_sudo(
                "rm -rf {soft}/vastbase-installer; "
                "find {soft} -maxdepth 1 \\( -name '*Vastbase-G100*.tar.gz' "
                "-o -name '*HAS-G100*.tar.gz' \\) {excl}-exec rm -f {{}} + "
                "2>/dev/null || true".format(soft=shlex.quote(self.soft_site), excl=_excl)
            )
            if not self._stage_remote_packages(need_has):
                return False
        else:
            # 检查本地文件是否存在
            self.logger.info(f"检查本地安装包: {self.package_normal}")
            if not self.file_transfer.check_local_file(self.package_normal):
                self.logger.error(f"本地安装包不存在: {self.package_normal}")
                return False

            if need_has:
                self.logger.info(f"检查本地安装包: {self.package_has}")
                if not self.file_transfer.check_local_file(self.package_has):
                    self.logger.error(f"本地安装包不存在: {self.package_has}")
                    return False

            # 创建远程目标目录
            self.cmd.mkdir(self.soft_site, sudo=True)
            self.ssh.execute_sudo(
                f"rm -rf {self.soft_site}/vastbase-installer "
                f"{self.soft_site}/*Vastbase-G100*.tar.gz "
                f"{self.soft_site}/*HAS-G100*.tar.gz"
            )

            # SFTP上传安装包
            self.logger.info("上传安装包到目标机器...")

            normal_filename = os.path.basename(self.package_normal)

            # 上传 HAS 包（仅集群模式）
            if need_has:
                has_filename = os.path.basename(self.package_has)
                self.logger.info(f"上传 HAS 包: {self.package_has}")
                success, message = self.file_transfer.upload(self.package_has, f"{self.soft_site}/{has_filename}")
                if not success:
                    self.logger.error(f"HAS 包上传失败: {message}")
                    return False

            # 上传普通包
            self.logger.info(f"上传普通包: {self.package_normal}")
            success, message = self.file_transfer.upload(self.package_normal, f"{self.soft_site}/{normal_filename}")
            if not success:
                self.logger.error(f"普通包上传失败: {message}")
                return False

        # 5. 远程解压
        self.logger.info("解压外层安装包...")
        if not self._run_sudo_step(
            "解压外层安装包",
            f"bash -c 'cd {self.soft_site} && tar -zxf *Vastbase-G100*.tar.gz'",
            timeout=120,
        ):
            return False

        self.logger.info("解压内层 Vastbase 包...")
        if not self._run_sudo_step(
            "解压内层 Vastbase 包",
            f"bash -c 'cd {self.soft_site} && tar -zxf ./vastbase-installer/Vastbase-G100*.tar.gz -C vastbase-installer/'",
            timeout=120,
        ):
            return False

        # 解压 HAS 包（仅集群模式）
        if need_has:
            self.logger.info("解压 HAS 包...")
            if not self._run_sudo_step(
                "解压 HAS 包",
                f"bash -c 'cd {self.soft_site} && tar -zxf ./*HAS-G100*.tar.gz -C vastbase-installer/'",
                timeout=60,
            ):
                return False

            self.logger.info("解压内层 HAS 包...")
            if not self._run_sudo_step(
                "解压内层 HAS 包",
                f"bash -c 'cd {self.soft_site} && tar -zxf ./vastbase-installer/Vastbase-HAS*.tar.gz -C vastbase-installer/'",
                timeout=60,
            ):
                return False

            # 清理重复文件
            self.ssh.execute_sudo(f"rm -f {self.soft_site}/vastbase-installer/Vastbase-HAS*64bit.*")
        
        # 集群（cm_count>0）：重命名 HAS + 解压 OM（gs_preinstall 需要 script/）
        # 1dn（cm_count==0）：走 vb_initdb 路径，不需 OM/script，只验证 .tar.bz2 存在
        # v2.0.11 改提权：soft 目录 dbuser 700，非 root 登录用户 ls 不进去
        stdout, stderr, code = self.ssh.execute_sudo(
            f"ls {self.soft_site}/vastbase-installer/*.tar.bz2 2>/dev/null || echo 'NOT_FOUND'"
        )
        if "NOT_FOUND" in stdout or code != 0:
            self.logger.error(f"未找到 .tar.bz2 文件")
            return False
        bz2_file = stdout.strip().split('\n')[0]
        ref_prefix = bz2_file.replace('.tar.bz2', '').split('/')[-1]
        self.logger.info(f"找到包: {ref_prefix}")

        if self.cm_count == 0:
            self.logger.info("1dn 单机模式：跳过 OM/rename（走 vb_initdb 路径），.tar.bz2 就绪")
        else:
            # 重命名 HAS 文件(cm/om)，供 gs_preinstall 使用
            rename_script = f'''
cd {self.soft_site}/vastbase-installer
REF_PREFIX="{ref_prefix}"
[ -f Symbols-Vastbase-HAS-*-cm.tar.gz ] && mv Symbols-Vastbase-HAS-*-cm.tar.gz "${{REF_PREFIX}}-cm-symbol.tar.gz"
[ -f Vastbase-HAS-*-cm.tar.gz ] && mv Vastbase-HAS-*-cm.tar.gz "${{REF_PREFIX}}-cm.tar.gz"
[ -f Vastbase-HAS-*-om.sha256 ] && mv Vastbase-HAS-*-om.sha256 "${{REF_PREFIX}}-om.sha256"
[ -f Vastbase-HAS-*-om.tar.gz ] && mv Vastbase-HAS-*-om.tar.gz "${{REF_PREFIX}}-om.tar.gz"
exit 0
'''
            if not self._run_sudo_step(
                "重命名安装文件",
                f"bash -c '{rename_script}'",
                timeout=60,
            ):
                return False

            om_tar_name = f"{ref_prefix}-om.tar.gz"
            self.logger.info(f"解压 OM 包: {om_tar_name}")

            extract_cmd = f'bash -c \'cd "{self.soft_site}/vastbase-installer" && tar -zxf "{om_tar_name}"\''
            if not self._run_sudo_step("解压 OM 包", extract_cmd, timeout=120):
                return False

            # 验证 script 目录
            stdout, stderr, code = self.ssh.execute_sudo(f"test -d {self.soft_site}/vastbase-installer/script")
            if code != 0:
                self.logger.error(f"解压后未找到 script 目录")
                return False
        
        self.logger.info("安装包解压完成")
        return True
    
    def generate_xml_config(self) -> bool:
        """根据拓扑模式生成 XML 配置文件"""
        self.logger.info(f"生成 XML 配置文件 (模式: {self.mode})...")
        xml_path = f"{self.soft_site}/vastbase-installer/cluster_config.xml"

        try:
            xml_content = generate_xml(self.config, self.mode)
        except ValueError as e:
            self.logger.error(f"XML 生成失败: {e}")
            return False

        self.cmd.mkdir(os.path.dirname(xml_path), sudo=True)
        self.cmd.chown(os.path.dirname(xml_path), self.username, self.groupname, sudo=True)
        cmd = f"cat > {xml_path} << 'EOF'\n{xml_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        self.cmd.chown(xml_path, self.username, self.groupname, sudo=True)
        self.logger.info(f"XML 配置文件已生成: {xml_path}")
        return True
    
    def upload_license(self) -> bool:
        """上传许可证（本地 -> SFTP -> 远程）
        
        注意：license是文件名，不是目录。gs_preinstall和gs_install会自动识别并安装。
        """
        self.logger.info("开始上传许可证...")

        # v2.0.13（2026-12-08 前移）：无论本轮是否带 license，先把上一轮残留的
        # 正式授权改名备份。旧逻辑此块在下面的早退之后——"无 license 重装"时
        # 上一轮的 .license 原样存活，_ensure_license_guc 会把它重新激活：
        # 本轮明明没传 license，装完却带正式授权，"无 license 安装"语义被破坏。
        # 备份块必须在任何 return 之前。同时保留 12-03 的语义：改名备份，绝不
        # rm（正式授权不可逆丢失）。
        home_license = f"/home/{self.username}/.license"
        self.ssh.execute_sudo(
            f"if [ -f {home_license} ]; then "
            f"mv -f {home_license} {home_license}.bak.$(date +%Y%m%d%H%M%S); fi; true"
        )

        if not self.license_file:
            self.logger.warning("未配置许可证文件，将使用临时许可证")
            return True

        if not self.file_transfer.check_local_file(self.license_file):
            self.logger.warning(f"本地许可证文件不存在: {self.license_file}")
            return True

        # 目标路径：$SOFT_SITE/vastbase-installer/license (文件名，不是目录)
        license_path = f"{self.soft_site}/vastbase-installer/license"

        # 直接上传license文件（不创建目录）
        success, msg = self.file_transfer.upload(self.license_file, license_path)
        if not success:
            self.logger.error("许可证上传失败")
            return False

        # 设置文件所有者
        self.cmd.chown(license_path, self.username, self.groupname, sudo=True)
        # 设置文件权限为 644
        self.ssh.execute_sudo(f"chmod 644 {license_path}")

        self.logger.info("许可证文件已部署")
        return True
    
    def run_preinstall(self) -> bool:
        """执行 gs_preinstall"""
        self.logger.info("开始执行预安装...")
        script_dir = f"{self.soft_site}/vastbase-installer/script"
        xml_path = f"{self.soft_site}/vastbase-installer/cluster_config.xml"
        log_path = f"{self.soft_site}/install.log"
        env_file = f"/home/{self.username}/.Vastbase"

        stdout, stderr, code = self.ssh.execute_sudo(f"test -d {script_dir}")
        if code != 0:
            self.logger.error(f"未找到预安装脚本目录: {script_dir}")
            return False
        
        _, stderr, code = self.expect.gs_preinstall_interact(
            script_dir=script_dir,
            username=self.username,
            groupname=self.groupname,
            xml_path=xml_path,
            log_path=log_path,
            env_file=env_file,
            root_password=_first_root_pw(self.config),
            os_password=self.config.get('OS_PASSWORD', ''),
            is_cluster=(self.dn_count > 1),
            skip_root_trust=(
                isinstance(self.config.get('ROOT_PASSWORD', ''), list)
                or self.config.get('PKG_ECOSYSTEM') == 'deb'
            ),
            skip_user_trust=self.config.get('PKG_ECOSYSTEM') == 'deb',
            timeout=1800
        )

        if code != 0:
            self.logger.error("预安装失败: {}".format(stderr))
            return False

        self.logger.info("预安装完成")
        return True
    
    def run_install(self) -> bool:
        """执行 gs_install"""
        self.logger.info("开始执行数据库安装...")
        script_dir = f"{self.soft_site}/vastbase-installer/script"
        xml_path = f"{self.soft_site}/vastbase-installer/cluster_config.xml"
        
        _, _, code = self.ssh.execute_sudo(f"test -d {script_dir}")
        if code != 0:
            self.logger.error(f"未找到安装脚本目录: {script_dir}")
            return False
        
        _, stderr, code = self.expect.gs_install_interact(
            script_dir=script_dir,
            xml_path=xml_path,
            db_password=self.db_password,
            db_compatibility=self.db_compatibility,
            encoding="UTF8",
            locale="en_US.UTF8",
            max_process_memory="12GB",
            timeout=1200,
            username=self.username,
        )

        if code != 0:
            self.logger.error("数据库安装失败: {}".format(stderr))
            return False
        
        import time
        time.sleep(10)
        
        _, _, code = self.ssh.execute_sudo(f"test -d {self.data_dir}/vastdata/base")
        if code != 0:
            self.logger.error("数据库数据目录未正确生成")
            return False
        
        self.logger.info("数据库安装完成")
        return True
    
    def add_bashrc(self) -> bool:
        """添加环境变量到 bashrc"""
        self.logger.info("开始配置环境变量...")
        bashrc = f"/home/{self.username}/.bashrc"
        vastbase_rc = f"/home/{self.username}/.Vastbase"
        
        env_start = "# BEGIN Vastbase 配置"
        env_end = "# END Vastbase 配置"
        
        self.ssh.execute_sudo(f"sed -i '/{env_start}/,/{env_end}/d' {bashrc}")
        self.ssh.execute_sudo(f"sed -i '/{env_start}/,/{env_end}/d' {vastbase_rc}")
        
        bashrc_content = f'''{env_start}
source {vastbase_rc}
{env_end}
'''
        cmd = f"cat >> {bashrc} << 'EOF'\n{bashrc_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        self.ssh.execute_sudo(f"chown {self.username}:{self.groupname} {bashrc}")
        
        vastbase_content = f'''{env_start}
export LANG=en_US.UTF-8
export PGUSER={self.username}
{env_end}
'''
        cmd = f"cat >> {vastbase_rc} << 'EOF'\n{vastbase_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        self.ssh.execute_sudo(f"chown {self.username}:{self.groupname} {vastbase_rc}")
        
        self.logger.info("环境变量配置完成")
        return True
    
    def run(self, skip_preinstall=False, skip_install=False) -> bool:
        """执行核心安装流程（仅主节点）

        节点准备（hostname/cleanup/create_user/bashrc）和装前系统配置由 main.py
        在所有节点上循环执行。本方法只包含必须在主节点执行的步骤。

        Args:
            skip_preinstall: 跳过 gs_preinstall（预安装）。解压/XML/license 仍执行（gs_install 依赖）。
            skip_install: 跳过 gs_install（数据库安装）。
        """
        self.logger.info("=" * 60)
        self.logger.info("开始执行核心安装流程（主节点）")
        self.logger.info("=" * 60)

        # 1dn 单机（cm_count==0）：走 vb_initdb 路径，不走 gs_preinstall/gs_install
        if self.cm_count == 0:
            return self._run_single_node_install()

        # 解压/XML/license 是 gs_preinstall 和 gs_install 的公共前置，始终执行。
        # gs_preinstall（预安装）和 gs_install（数据库安装）可独立跳过。
        steps = [
            ("解压安装包", self.extract_packages, False),
            ("生成 XML 配置", self.generate_xml_config, False),
            ("上传许可证", self.upload_license, False),
            ("执行预安装", self.run_preinstall, skip_preinstall),
            ("执行数据库安装", self.run_install, skip_install),
        ]

        for step_name, step_func, skip in steps:
            if skip:
                self.logger.info(f"========== {step_name}（跳过）==========")
                continue
            self.logger.info(f"========== {step_name} ==========")
            if not step_func():
                self.logger.error(f"{step_name} 失败")
                return False

        self.logger.info("=" * 60)
        self.logger.info("核心安装流程完成（主节点）")
        self.logger.info("=" * 60)
        return True

    def _run_single_node_install(self) -> bool:
        """1dn 单机安装：vb_initdb 路径（参考旧脚本 auto_install.sh db_install）。

        不走 gs_preinstall/gs_install（需 om.tar.gz，单机包无）。改为：
        解压 .tar.bz2 到 HOME_SITE → 配 .Vastbase 环境变量 → vb_initdb → vb_ctl start。
        装后 PostInstall 靠 .Vastbase（GAUSSHOME/PGDATA/PATH）找 vb_guc/vsql/vb_ctl。
        """
        self.logger.info("=" * 60)
        self.logger.info("1dn 单机安装（vb_initdb 路径，不走 gs_preinstall）")
        self.logger.info("=" * 60)

        # 1. 解压安装包（extract_packages 内 1dn 分支已跳过 OM/rename，只解压外层/内层）
        self.logger.info("========== 解压安装包 ==========")
        if not self.extract_packages():
            self.logger.error("解压安装包失败")
            return False

        # 2. 解压 .tar.bz2（主 server bin/lib）到 HOME_SITE
        self.logger.info("========== 解压数据库二进制到 HOME_SITE ==========")
        self.cmd.mkdir(self.home_site, sudo=True)
        self.ssh.execute_sudo(f"chown {self.username}:{self.groupname} {self.home_site}")
        extract_bz2 = (
            f'bash -c \'cd "{self.soft_site}/vastbase-installer" && '
            f'tar -jxf *.tar.bz2 -C "{self.home_site}"\''
        )
        if not self._run_sudo_step("解压 .tar.bz2 到 HOME_SITE", extract_bz2, timeout=180):
            return False
        # .tar.bz2 内属主是构建机 vastbase（非目标用户），tar 默认保留属主。
        # 共存场景 dbuser 是 vastbase1 时，GAUSSHOME 子目录（bin/etc/lib…）仍属
        # vastbase，vastbase1 读不了 version.cfg(640)、写不进 etc/，启动报
        # "RSA_public_encrypt fopen:Permission denied"（license reload 失败）。
        # 必须递归收编属主（对齐集群 gs_install 后全目录属主 = dbuser 的成功形态）。
        self.ssh.execute_sudo(
            f"chown -R {self.username}:{self.groupname} {self.home_site}"
        )
        _, _, code = self.ssh.execute_sudo(f"test -x {self.home_site}/bin/vb_initdb")
        if code != 0:
            self.logger.error(f"解压后未找到 {self.home_site}/bin/vb_initdb")
            return False

        # 3. 配 .Vastbase（GAUSSHOME/PGDATA/PATH/LD_LIBRARY_PATH 等）+ .bashrc(source)
        self.logger.info("========== 配置环境变量 ==========")
        bashrc = f"/home/{self.username}/.bashrc"
        vastbase_rc = f"/home/{self.username}/.Vastbase"
        env_start, env_end = "# BEGIN Vastbase 配置", "# END Vastbase 配置"
        pgdata = f"{self.data_dir}/vastdata"
        self.ssh.execute_sudo(f"sed -i '/{env_start}/,/{env_end}/d' {bashrc}")
        self.ssh.execute_sudo(f"sed -i '/{env_start}/,/{env_end}/d' {vastbase_rc}")
        # .Vastbase 不用 BEGIN-END 标记：装后 add_bashrc 会 sed 删 "BEGIN Vastbase 配置" 块，
        # 若此处也用同标记会被删（丢 GAUSSHOME/PGDATA/PATH），导致 vb_guc/vb_ctl/vsql 找不到。
        vastbase_content = (
            f"export PGPORT={self.pgport}\n"
            f"export PGUSER={self.username}\n"
            f"export PGDATABASE=postgres\n"
            f"export PGDATA={pgdata}\n"
            f"export GAUSSHOME={self.home_site}\n"
            f"export PATH={self.home_site}/bin:$PATH\n"
            f"export LD_LIBRARY_PATH={self.home_site}/lib:$LD_LIBRARY_PATH\n"
            f"export OM_GAUSSLOG={self.data_dir}/vblogs\n"
            f"export LANG=en_US.UTF-8\n"
        )
        self.ssh.execute_sudo(f"cat > {vastbase_rc} << 'EOF'\n{vastbase_content}\nEOF")
        self.ssh.execute_sudo(f"chown {self.username}:{self.groupname} {vastbase_rc}")
        self.ssh.execute_sudo(
            f"cat >> {bashrc} << 'EOF'\n{env_start}\nsource {vastbase_rc}\n{env_end}\nEOF"
        )
        self.ssh.execute_sudo(f"chown {self.username}:{self.groupname} {bashrc}")

        # 4. mkdir PGDATA + chown（vb_initdb 要求 PGDATA 存在且空）
        self.cmd.mkdir(pgdata, sudo=True)
        self.ssh.execute_sudo(f"chown -R {self.username}:{self.groupname} {pgdata}")

        # 5. vb_initdb（dbuser 执行）
        self.logger.info("========== vb_initdb 初始化数据库 ==========")
        # -w 设 inituser(vastbase)密码：Vastbase 要求 inituser 必须有密码，否则 vsql/任何 SQL
        # 报 "password was not set with -w option"（即使 pg_hba trust 也阻止）。密码取自 DB_PASSWORD。
        initdb_cmd = (
            f"source {vastbase_rc} && vb_initdb -D {pgdata} "
            f"--nodename vastbase --dbcompatibility={self.db_compatibility} "
            f"-w {self.db_password}"
        )
        dbuser = connect_dbuser(self.ssh, self.username, self.config, self.logger)
        _, stderr, code = dbuser.execute(initdb_cmd, timeout=600)
        if code != 0:
            self.logger.error(f"vb_initdb 失败: {stderr}")
            return False
        self.logger.info("vb_initdb 完成")

        # 5.5 安装 license（单机路径必须：vb_initdb 不装 license，启动时按
        # $GAUSSHOME/etc/.lic 找不到会 "license reload failed → shutdown database"）。
        # 集群路径由 gs_preinstall/gs_install 自动装到 $GAUSSHOME/etc/.lic，
        # 单机需自己来：本地 LICENSE_FILE 上传到 soft → cp 到 $GAUSSHOME/etc/.lic。
        if not self._install_single_license(pgdata):
            return False

        # 6. vb_ctl start（dbuser）
        self.logger.info("========== 启动数据库 ==========")
        start_cmd = f"source {vastbase_rc} && vb_ctl -D {pgdata} start"
        _, stderr, code = dbuser.execute(start_cmd, timeout=300)
        if code != 0:
            self.logger.error(f"vb_ctl start 失败: {stderr}")
            return False
        self.logger.info("数据库已启动")

        self.logger.info("=" * 60)
        self.logger.info("1dn 单机安装完成（vb_initdb）")
        self.logger.info("=" * 60)
        return True

    def _install_single_license(self, pgdata: str) -> bool:
        """单机（vb_initdb 路径）license 安装。

        ★★ 2026-12-03 .23 真机六段实验实测出的完整机制（勿再凭推测改，
           每条都有真机证据，2026-12-03 现场客户故障即由此定位）：

        【三个 license 落点】
          1) $GAUSSHOME/etc/.lic —— **临时许可**位。vb_initdb **自动生成**
             （260B，颁发时间=initdb 时刻，类型=临时，有效期 3 个月）。
             gaussdb 启动时优先读它（二进制字面量 "/../etc/.lic" 相对 GAUSSHOME）。
          2) $HOME/.license —— **正式 license** 位。集群路径 gs_install 就装这里
             （.24/.25 现场实例实测：/home/vastbase/.license 与 etc/.lic 并存）。
          3) license_path GUC 指向的文件 —— 正式 license 的**权威读取路径**。
             两个 GUC 同源：license_path 与 vb_license_path（pg_settings 实测
             两者 setting 相同，boot_val 默认 /etc/vastbase/.license）。

        【实测矩阵（.23 隔离探针，逐 case 起停验证）】
          - 无 GUC + etc/.lic 存在（临时许可）        → ✅ 启动成功
          - 无 GUC + 正式 license 放 $HOME/.license   → ❌ license reload failed
          - 无 GUC + 正式 license 放 $GAUSSHOME/.license → ❌ 同上
          - 无 GUC + 正式 license 放 etc/.license     → ❌ 同上
          - 有 GUC + 正式 license 在 GUC 指向处        → ✅ 启动成功
          - 正式 license **覆盖** etc/.lic（临时许可位） → ❌ 炸库 shutdown
          - 正式 license + GUC + etc/.lic 三者并存     → ✅ 启动成功且临时许可仍在

        【两条硬结论】
          A. 正式 license 必须配 license_path GUC——光放文件不设 GUC 一律失败
             （gaussdb 默认 boot_val=/etc/vastbase/.license，该路径不存在）。
          B. **绝不能把正式 license 覆盖到 etc/.lic**——那是临时许可位，覆盖后
             gaussdb 解析失败直接 "license reload failed → shutdown database"。

        【2026-12-03 现场故障根因】
        客户用 v2.0.13 r7 装 1dn 报「未找到 license（soft=... 也不存在）」——
        不是 license 缺失装不上，而是**本函数在 license 缺失时直接 return False
        硬阻断**。实测：无正式 license 时 vb_initdb 自动生成临时许可，数据库
        完全能起来（server started + 端口监听 + status running）。所以 license
        缺失**不该阻断安装**，只告警。

        本函数行为：
          - 有正式 license → 装到 $HOME/.license（600 dbuser）+ 幂等写 license_path
            GUC；**不碰 etc/.lic**（临时许可位保持原样）
          - 无正式 license → 不阻断，记 warning，交给 initdb 生成的临时许可兜底
        """
        home_license = f"/home/{self.username}/.license"
        soft_license = f"{self.soft_site}/vastbase-installer/license"

        # 1. 本地 LICENSE_FILE 存在则上传到 soft（集群路径同款落点）
        if self.license_file and self.file_transfer.check_local_file(self.license_file):
            success, msg = self.file_transfer.upload(self.license_file, soft_license)
            if success:
                self.cmd.chown(soft_license, self.username, self.groupname, sudo=True)
                self.ssh.execute_sudo(f"chmod 644 {soft_license}")
                self.logger.info(f"license 已上传: {soft_license}")

        # 2. soft license 存在 → 装到 $HOME/.license（对齐 gs_install 集群形态）
        stdout, _, code = self.ssh.execute_sudo(f"test -f {soft_license}")
        if code != 0:
            # ★ 不阻断：initdb 会自动生成临时许可（etc/.lic，3 个月有效），
            #   数据库照样能起来（.23 实测 server started + 端口监听）。
            #   只告警提示可后补正式 license。
            self.logger.warning(
                f"未找到正式 license（soft={soft_license} 不存在）："
                "将使用 vb_initdb 自动生成的临时许可（$GAUSSHOME/etc/.lic，"
                "有效期 3 个月）继续安装。如需正式 license，请上传授权文件后重装"
            )
            return True

        self.ssh.execute_sudo(f"cp -f {soft_license} {home_license}")
        self.ssh.execute_sudo(
            f"chown {self.username}:{self.groupname} {home_license} "
            f"&& chmod 600 {home_license}"
        )
        self.logger.info(f"license 已安装: {home_license}")

        # 3. 幂等写 license_path GUC（正式 license 的权威读取路径）
        #    实测：没有这个 GUC，正式 license 放哪都起不来（gaussdb 默认
        #    boot_val=/etc/vastbase/.license，该路径不存在 → license reload failed）。
        #    官方 GUC 名就是 license_path（pg_settings 实测存在且被识别；
        #    vb_license_path 是它的同源别名，两者 setting 相同）。
        self.ssh.execute_sudo(
            f"grep -qE \"^[[:space:]]*license_path[[:space:]]*=\" {pgdata}/postgresql.conf || "
            f"printf \"license_path = '{home_license}'\\n\" >> {pgdata}/postgresql.conf"
        )
        self.logger.info(f"license_path 已配置: {home_license}")

        # ★ 绝不覆盖 $GAUSSHOME/etc/.lic —— 那是 vb_initdb 生成的临时许可位，
        #   覆盖会导致启动即 "license reload failed → shutdown database"（.23 实测）。
        return True
