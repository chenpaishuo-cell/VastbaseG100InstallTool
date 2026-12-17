#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
装后配置模块
参考 auto_install.sh 中的 post_install_config() 函数
"""

import os
import re
import shlex
from core.command_runner import CommandRunner
from core.ssh_executor import connect_dbuser
from utils.file_transfer import FileTransfer
from utils.logger import get_logger


# ---------- v3.0.1 B1：参数复核动态哨兵 ----------

# 哨兵优选名单：全模板无条件写入的关键参数（顺序即优先级）。
# 2215 族的 password_effect_time/enable_oranumber_type/lower_case_table_names
# 走直编追加（T2），由 echo 追加形态一并提取。
_GUC_SENTINEL_PREFERRED = [
    "session_timeout", "password_effect_time", "wal_level",
    "enable_oranumber_type", "lower_case_table_names", "instr_unique_sql_max_mem",
]

# 排除名单：内存分档参数在模板里同名多值（if/else 按档位取不同值），
# 静态提取拿不到本机实际写入值；且出厂 postgresql.conf 本就带这些名，
# 名-only 复核必被出厂值假绿——双重理由排除。
_GUC_SENTINEL_SKIP = {
    "max_process_memory", "shared_buffers", "max_connections",
    "work_mem", "maintenance_work_mem", "cstore_buffers",
}

# vb_guc/gs_guc set 的 -c "name=value"（含单机改写后 -D <pgdata> -c 形态）
_GUC_SET_RE = re.compile(
    r'(?:vb_guc|gs_guc)\s+set[^\n]*?-c\s+"([A-Za-z_][A-Za-z0-9_]*)=([^"\n]+)"'
)
# 2215 补充参数直编追加形态：echo "name=value" >> postgresql.conf
_GUC_APPEND_RE = re.compile(
    r'echo\s+"([A-Za-z_][A-Za-z0-9_]*)=([^"\n]+)"\s*>>'
)
# 2215 补充参数脚本内调用形态：supp_append name value（仅匹配"函数名+实参"
# 的调用行；"supp_append() {" 定义行因紧跟 ( 不匹配）。R2-D2：这些参数在
# 脚本里是节点本地追加（vb_guc -N all 管不到），集群形态由工具层镜像到备 DN。
_SUPP_APPEND_CALL_RE = re.compile(
    r'^[ \t]*supp_append[ \t]+([A-Za-z_][A-Za-z0-9_]*)[ \t]+([^\s#]+)[ \t]*$',
    re.M,
)


def _extract_supp_append_params(script_content):
    """提取渲染后脚本中 supp_append 调用行的 (name, value) 有序对。

    2215 族补充参数（lower_case_table_names 等）的写入形态是函数调用而非
    echo 直写（函数体内的 echo "${1}=${2}" 提不到实参），_GUC_SET_RE/
    _GUC_APPEND_RE 对此失明。无该约定的模板（3.x 族）返回空列表。
    同名重复取首个（与 _extract_guc_sentinels 同语义）。
    """
    pairs, seen = [], set()
    for m in _SUPP_APPEND_CALL_RE.finditer(script_content or ""):
        name, value = m.group(1), m.group(2)
        if name in seen:
            continue
        pairs.append((name, value))
        seen.add(name)
    return pairs


def _strip_guc_comment(raw):
    """剥离值尾 # 注释（postgresql.conf 语义：引号外的 # 即注释起点）。

    R1-D1（2026-12-16 真机实锤）：2.2.15 引擎的 vb_guc **原地改写**参数行并
    保留出厂注释（3.x 系是追加干净新行到文件尾），复核取到的"实际值"形如
    '30min'\\t\\t\\t# allowed duration...——不切注释则与模板期望假 mismatch，
    F10/F11/F12 六段全被门禁误杀（参数实际已写入成功）。
    """
    out, quote = [], None
    for ch in raw or "":
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
        elif ch == "#":
            break
        else:
            out.append(ch)
    return "".join(out)


def _norm_guc_value(value):
    """归一化参数值：剥引号外 # 注释 → 去首尾空白与成对外层引号，供对拍。"""
    v = _strip_guc_comment(value).strip()
    while len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        v = v[1:-1].strip()
    return v


def _extract_guc_sentinels(script_content, max_count=3):
    """从渲染后的参数脚本提取"名+值"复核哨兵（v3.0.1 B1）。

    覆盖两种写入形态：vb_guc/gs_guc set 的 -c "name=value"、
    2215 补充参数的 echo "name=value" >> 追加。
    优选名单排序优先，不足 max_count 时按模板出现顺序回填；
    分档参数/重名取首个。返回 [(name, value), ...]。
    """
    pairs = []
    seen = set()
    for pattern in (_GUC_SET_RE, _GUC_APPEND_RE):
        for m in pattern.finditer(script_content or ""):
            name, value = m.group(1), m.group(2).strip()
            if name in _GUC_SENTINEL_SKIP or name in seen or not value:
                continue
            pairs.append((name, value))
            seen.add(name)

    selected = [nv for nv in pairs if nv[0] in _GUC_SENTINEL_PREFERRED]
    selected.sort(key=lambda nv: _GUC_SENTINEL_PREFERRED.index(nv[0]))
    for nv in pairs:
        if len(selected) >= max_count:
            break
        if nv not in selected:
            selected.append(nv)
    return selected[:max_count]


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
        # v2.0.13（12-08 用户 vastbase4+groupname=vastbase 实锤）：chown 的组
        # 必须用 GROUPNAME——用户名当组名在「组名≠用户名」表单下是 invalid
        # group 静默失败（oswbb 整树 root:root，看护脚本 Permission denied 三连）
        self.groupname = config.get('GROUPNAME', self.username)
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
        for candidate in (vastdata_sub, base):
            # v2.0.11 改提权：vastdata 目录 dbuser 700，非 root 登录用户 test 不了
            # （此前探测失败回退默认路径，导致后续参数配置连锁异常）
            _, _, code = self.ssh.execute_sudo('test -f "{}/postgresql.conf"'.format(candidate))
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

    def _detect_pgdata_on(self, ssh_exec):
        """在指定节点探测实际 PGDATA（与 _detect_pgdata 同判据；R2-D2 供备节点
        镜像复用）。静默版：不产 warning 日志（备节点探测失败沿用主节点结构，
        追加失败会由其后的哨兵复核兜底报错，不在此抢话）。
        """
        base = self.data_dir.rstrip("/")
        vastdata_sub = base + "/vastdata"
        for candidate in (vastdata_sub, base):
            _, _, code = ssh_exec.execute_sudo(
                'test -f "{}/postgresql.conf"'.format(candidate))
            if code == 0:
                return candidate
        return self.pgdata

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

    @staticmethod
    def _check_sentinels_on(ssh_exec, conf, sentinels):
        """在指定节点/ conf 上核对哨兵，返回 (missing, mismatched)。

        R2-D2：从 _verify_guc_written 抽出的核对主体（逻辑原样），供主节点
        门禁与备节点镜像复核共用——同一把尺子量所有 DN。
        """
        missing, mismatched = [], []
        for name, value in sentinels:
            stdout, _, _ = ssh_exec.execute_sudo(
                "grep -E '^[[:space:]]*{}[[:space:]]*=' {}".format(name, conf)
            )
            lines = [l for l in (stdout or "").strip().splitlines() if "=" in l]
            if not lines:
                missing.append(name)
                continue
            effective = _norm_guc_value(lines[-1].split("=", 1)[1])
            if effective != _norm_guc_value(value):
                mismatched.append(
                    "{}（期望 {}，实际 {}）".format(name, value, effective)
                )
        return missing, mismatched

    def _verify_guc_written(self, sentinels, guc_conf):
        """v3.0.1 B1：动态哨兵复核 postgresql.conf（名+值双卡）。

        每个哨兵 grep 命中且末位值与模板一致才通过（PG 语义同名后行
        覆盖前行，取最后一条为生效值）。失败文案区分两种病理（B6）：
        名未命中=脚本未真正写入；值不一致=被覆盖或渲染异常。
        """
        conf = f"{self.pgdata}/postgresql.conf"
        missing, mismatched = self._check_sentinels_on(self.ssh, conf, sentinels)
        if missing:
            self.logger.error(
                "参数复核失败：{} 未写入 postgresql.conf——参数脚本可能"
                "未真正写入（半途而废/写错文件），请检查 [vb_guc_conf] 日志；"
                "模板 {}".format(missing, guc_conf)
            )
        if mismatched:
            self.logger.error(
                "参数复核失败：{}——写入值与模板期望不一致，可能被后续命令"
                "覆盖或模板渲染异常；模板 {}".format(mismatched, guc_conf)
            )
        return not (missing or mismatched)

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
        # v3.0.1（T2）：2215 补充参数块的 vsql 探测端口（resource_limit PSU 探测）
        script_content = script_content.replace(
            '{{PGPORT}}', str(self.config.get('PGPORT', '5432'))
        )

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
        self.ssh.execute_sudo(f"chown {self.username}:{self.groupname} {script_path}")

        # 语法门禁：bash -n 预检。2026-09-17 客户事故：308/309_single 模板
        # 缺 fi → 脚本 "unexpected end of file" 暴毙 → 40+ 参数一条没写、
        # pg_hba 也没放行，且安装仍显示成功（静默漏配）。此后语法错直接中止。
        # v2.0.11 改提权：脚本在 dbuser 的 700 home 下，非 root 登录用户读不了
        # （此前误报 Permission denied 当语法错，实测 25 机 ops 账户）。
        stdout, stderr, code = self.ssh.execute_sudo(f"bash -n {script_path} 2>&1")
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

        # 效果复核（v3.0.1 B1 动态哨兵）：从渲染后脚本提取"名+值"对逐个验证。
        # 旧静态探针写死 session_timeout|password_effect_time|wal_level 三名计数≥3：
        # ① 2215 族模板无 password_effect_time（补充参数走直编追加）→ 确定性误报；
        # ② 名-only 计数会被出厂同名参数假绿。改为名+值双卡，模板自适配。
        # v2.0.11 改提权：conf 在 dbuser 700 目录下，非 root 登录用户 grep 不了
        sentinels = _extract_guc_sentinels(script_content)
        if len(sentinels) < 2:
            self.logger.error(
                "参数复核异常：模板 {} 中可提取的参数哨兵不足 2 个（{}），"
                "模板可能损坏，请检查".format(guc_conf, sentinels)
            )
            return False
        # R2-D2：supp_append 补充参数并入哨兵集——原提取只认 vb_guc -c 与
        # echo 直写形态，2215 的函数调用形态提不到，主节点门禁此前对
        # password_effect_time 等三项失明（只有测试驱动探针在看）。
        _seen = {n for n, _ in sentinels}
        sentinels = sentinels + [
            nv for nv in _extract_supp_append_params(script_content)
            if nv[0] not in _seen
        ]
        if not self._verify_guc_written(sentinels, guc_conf):
            return False

        self.logger.info(
            "数据库参数配置完成（动态哨兵复核通过：{}）".format(
                ", ".join("{}={}".format(n, v) for n, v in sentinels)
            )
        )

        # v2.0.11 兜底：确保主库可写。2.2 系安装包（实测 2.2_31338）的 gs_install
        # 对 1cm1dn 单 DN 会在初始配置段写 default_transaction_read_only=on，
        # 装完库只读无法写入（create/insert 报 read-only transaction；3.0_28146
        # 包无此行为）。标准化文档预期主库可写，统一强制 off（对正常包幂等无害）。
        if self.dn_count <= 1:
            ro_cmd = ("source ~/.Vastbase && vb_guc set -D {} "
                      "-c default_transaction_read_only=off").format(self.pgdata)
        else:
            ro_cmd = ("source ~/.Vastbase && vb_guc set -N all -I all "
                      "-c default_transaction_read_only=off")
        out, err, rc = self.dbuser_ssh.execute(ro_cmd, timeout=120)
        if rc == 0:
            self.logger.info("已确保 default_transaction_read_only=off（主库可写兜底）")
        else:
            self.logger.warning("default_transaction_read_only=off 兜底失败(rc={}): {}".format(
                rc, (err or out or "").strip()[:200]))

        # v2.0.12：WDR 性能快照选项——标准化脚本基线 enable_wdr_snapshot=off
        # （官方文档[高危]提示 WDR 磁盘膨胀/内存耗尽，日常建议 vb_tool awr），
        # 但验收需要快照开启：WebUI 主页默认勾选，此处按选项在脚本之后叠加 on。
        # CLI 缺省（无 WDR_SNAPSHOT 键）= 保持标准化基线 off。
        wdr_on = str(self.config.get('WDR_SNAPSHOT', '0')).strip().lower() in ('1', 'true', 'on', 'yes')
        if wdr_on:
            _guc_bin = 'gs_guc' if '2210' in os.path.basename(guc_conf) else 'vb_guc'
            if self.dn_count <= 1:
                wdr_cmd = ("source ~/.Vastbase && {} set -D {} "
                           "-c enable_wdr_snapshot=on").format(_guc_bin, self.pgdata)
            else:
                wdr_cmd = ("source ~/.Vastbase && {} set -N all -I all "
                           "-c enable_wdr_snapshot=on").format(_guc_bin)
            out, err, rc = self.dbuser_ssh.execute(wdr_cmd, timeout=120)
            if rc == 0:
                self.logger.info("已启用 enable_wdr_snapshot=on（WDR 验收选项）")
            else:
                self.logger.warning("enable_wdr_snapshot=on 叠加失败(rc={}): {}".format(
                    rc, (err or out or "").strip()[:200]))
        else:
            self.logger.info("WDR 快照保持标准化基线 off（未勾选/未配置）")

        # v2.0.13（2026-12-08）：license GUC 幂等补写——必须在下面重启之前，
        # 一次重启同时应用参数与 license 路径。
        if not self._ensure_license_guc():
            # 失败不阻断装后流程（license 有临时许可兜底），但记录失败原因
            self.logger.warning("license GUC 补写未完成（详见上方日志）")

        # 集群模式：分发 pg_hba 0.0.0.0/0 到备 DN 节点（2026-09-18 修复）
        # 根因：gs_guc set -h 只写主节点本地 pg_hba，备节点只有 OM 管理的逐 IP
        # 条目（集群内部通信 OK），外部客户端直连备节点缺全放行条目。
        # 此处在主节点参数配置完成后、重启前，SSH 到各备 DN 追加（幂等）。
        if self.dn_count > 1:
            self._distribute_pg_hba_to_standby()
            # R2-D2（F12 实锤）：supp_append 直编参数是节点本地行为，须镜像
            # 到各备 DN；同时哨兵复核扩到全部 DN（原门禁只看主节点）。失败=
            # 致死（与主节点哨兵门禁同 severity）：主备参数不一致是 failover
            # 后语义漂移的正确性隐患，静默通过只会产出 D2 式假成功。
            if not self._distribute_supp_params_to_standby(
                    script_content, sentinels):
                return False

        # 重启数据库以应用参数。
        # v2.0.11 修正：不再按 dn_count 分支——1cm1dn 的 dn_count 虽为 1 但有
        # CM（has）：vb_ctl restart 绕过 CM，CM 持有旧角色认知会把重启后的 DN
        # 压成 ReadOnly（实测 2.2 包 1cm1dn：conf 已 read_only=off 但运行时
        # 只读，必须 cm_ctl 全栈重启让 CM 重新确认角色）。
        self.logger.info("重启数据库以应用参数...")
        # 2026-10-22 修正：是否走 cm_ctl 以【cm_ctl query 可用】为准，不能只看
        # mode 的 cm_count，也不能看 cm_server 进程名——
        #   a) HAS 版本门槛未过时 1cm1dn 的 XML 只有 cmDir，gs_install 不拉 CM，
        #      cm_ctl stop 空等 600s 超时（abnormal node），数据库根本没重启；
        #   b) 这代 HAS（3.6_7182）CM 服务进程名是 has_server 非 cm_server，
        #      按进程名判会漏判，故取语义判据而非进程名。
        # 另注：装完只读未必是重启方式问题——CM StorageDetect 有磁盘保护，
        # dataDisk ≥ read_only_threshold(默认99%) 会主动 set read only，降回
        # 阈值下自动解除（2026-10-22 实测 27G 盘装完+备份即 99% 被压只读，
        # 清理后 91% 自动 ReadOnlyActSetReadOnlyOff 恢复可写）。小盘环境排查
        # 只读先 df，再怀疑重启方式。
        # 语义判据：cm_ctl query 通（rc=0 且输出含 cluster_state）= CM 接管。
        cm_q, _, cm_rc = self.dbuser_ssh.execute(
            "source ~/.Vastbase && cm_ctl query", timeout=30
        )
        cm_managing = cm_rc == 0 and "cluster_state" in (cm_q or "")
        if not cm_managing:
            # 无 CM 栈接管（1dn / 老 HAS 的 1cm1dn / 部署失败）才用 vb_ctl
            if self.cm_count > 0:
                self.logger.warning(
                    "cm_count={} 但 cm_ctl query 不可用（老 HAS 无单机 CM 豁免或部署异常），"
                    "改用 vb_ctl 重启".format(self.cm_count)
                )
            restart_cmd = "source ~/.Vastbase && vb_ctl -D {} restart".format(self.pgdata)
        else:
            # CM 管理形态（1cm1dn/集群）用 cm_ctl stop/start（cm_ctl 无 restart
            # 子命令，拆两步；&& 保证 stop 成功后再 start，单 & 是后台符会冲突）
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
            # v2.0.13（12-08 矩阵 S5/S6 实锤）：就绪失败从 warning 升级为判败——
            # 死库（如 DN 卡 Pending 拒连）继续装只会产出"假成功"（vbadmin/备份
            # /precheck 全软失败，作业照样 success）
            self.logger.error("数据库重启后 60 秒仍未就绪——判安装失败")
            return False
        self.logger.info("数据库重启完成")

        # v2.0.13（12-08 矩阵 S5/S6 实锤）：CM 形态终态门禁——重启后
        # cluster_state 必须 Normal，否则判安装失败。此前 gs_install Abnormal、
        # cm_ctl start 601s 超时、主备切换"无法确定原主跳过"三重死亡信号全被
        # warning 吞掉，装出 DN 永久 Pending 的死集群还报 success（端口撞车
        # 实锤：cmPort=16201 撞 DN HA 端口=dataPort+1，cm_server 抢绑定后
        # cm_agent 的 HA 协议包打进 CM——日志特征 invalid frontend message
        # type 0 → CM 永远拿不到 DN 状态 → 仲裁失败）。
        if cm_managing:
            q, _, qrc = self.dbuser_ssh.execute(
                "source ~/.Vastbase && timeout 30 cm_ctl query", timeout=60
            )
            state = ""
            for ln in (q or "").splitlines():
                if "cluster_state" in ln:
                    state = ln.split(":", 1)[-1].strip()
                    break
            if qrc != 0 or state != "Normal":
                self.logger.error(
                    "[终态门禁] cluster_state={0}（期望 Normal）——集群不可用，"
                    "判安装失败。排查：cm_ctl view 核对端口/拓扑（CM 端口须与"
                    "数据端口相隔≥2，DN HA=数据端口+1）；CM 日志在 "
                    "$DATA_DIR/vblogs/vastbase/cm/cm_server/".format(state or "未知")
                )
                return False
            self.logger.info("[终态门禁] cluster_state: Normal")

        # 集群模式查询各节点状态
        if self.dn_count > 1:
            stdout, stderr, _ = self.dbuser_ssh.execute(
                "source ~/.Vastbase && cm_ctl query", timeout=60
            )
            for line in stdout.strip().splitlines():
                self.logger.info("[query] {}".format(line))

        return True

    def _ensure_license_guc(self) -> bool:
        """装后幂等补写 license_path GUC（2026-12-08 .23 集群路径实测缺口）。

        【事故形态】12-08 用户 .23 装 1cm1dn：WebUI 传过 license 但 file input
        为空（浏览器不回填）→ LICENSE_FILE 落到 packages/<名字>（文件从未保存）
        → upload_license 本地检查失败跳过 → soft 无 license → gs_install "license
        file does not exist, no need to copy" → $HOME/.license 未装、GUC 未写。
        集群路径此前【没有任何代码写 license_path GUC】——即便 license 上传成功
        （gs_install 拷到 $HOME/.license），conf 仍是 boot_val
        /etc/vastbase/.license（该路径不存在）→ 正式授权实际不生效，库一直跑在
        3 个月临时许可上，到期即无法启动。实测（show license_path = /etc/vastbase/
        .license + vb_licensetool --dump 报 No such file or directory）。

        【修法】重启前幂等补写（重启在其后一并应用）：
          - $HOME/.license 存在且 conf 无 license_path → vb_guc 写
            "license_path='<home>/.license'"（单机 -D pgdata / 集群 -N all -I all，
            与标准化参数同款形态）+ grep 复核。
          - $HOME/.license 存在且 conf 已有 → 跳过（幂等）。
          - $HOME/.license 不存在 → 不写（写了指向缺失文件的 GUC，下次重启
            直接 "license reload failed → shutdown"，比不写更糟）；
            若 conf 残留指向缺失文件的 license_path → 醒目警告
            （install 侧单机路径 _install_single_license 同款语义，两边对齐）。
        """
        home_license = f"/home/{self.username}/.license"
        conf = f"{self.pgdata}/postgresql.conf"
        out, _, rc = self.ssh.execute_sudo(f"test -f {home_license}")
        if rc != 0:
            # 正式 license 不在场：确认没有会炸重启的残留 GUC
            chk, _, _ = self.ssh.execute_sudo(
                f"grep -E '^[[:space:]]*license_path[[:space:]]*=' {conf} 2>/dev/null"
            )
            if (chk or "").strip():
                self.logger.warning(
                    "[license] 正式 license 不在 {0}，但 postgresql.conf 残留 GUC：{1} "
                    "——该行指向的文件不存在，下次重启将 \"license reload failed → "
                    "shutdown\"！请删除该行或补装 license 后重启".format(
                        conf, chk.strip())
                )
            else:
                self.logger.info(
                    "[license] 无正式 license（{0} 不存在）：继续使用 vb_initdb "
                    "自动生成的临时许可（$GAUSSHOME/etc/.lic，3 个月）".format(home_license)
                )
            return True

        # 正式 license 在场 → 幂等写 GUC
        chk, _, _ = self.ssh.execute_sudo(
            f"grep -cE '^[[:space:]]*license_path[[:space:]]*=' {conf} 2>/dev/null"
        )
        if (chk.strip() or "0") != "0":
            self.logger.info("[license] license_path GUC 已在位（{0}），跳过".format(conf))
            return True
        if self.dn_count <= 1:
            lic_cmd = ("source ~/.Vastbase && vb_guc set -D {} "
                       "-c \"license_path='{}'\"").format(self.pgdata, home_license)
        else:
            lic_cmd = ("source ~/.Vastbase && vb_guc set -N all -I all "
                       "-c \"license_path='{}'\"").format(home_license)
        out, err, rc = self.dbuser_ssh.execute(lic_cmd, timeout=120)
        if rc != 0:
            self.logger.error(
                "[license] license_path GUC 写入失败(rc={}): {}".format(
                    rc, (err or out or "").strip()[:200])
            )
            return False
        # grep 复核（防"命令成功但没写进 conf"——vb_guc 兼容性差异的已知坑族）
        chk2, _, _ = self.ssh.execute_sudo(
            f"grep -cE '^[[:space:]]*license_path[[:space:]]*=' {conf} 2>/dev/null"
        )
        if (chk2.strip() or "0") == "0":
            # vb_guc 可能写进 postgresql.conf.auto 而非 postgresql.conf：
            # 直接追加兜底（单机路径 _install_single_license 同款写法）
            self.logger.warning(
                "[license] vb_guc 后 conf 仍无 license_path，改直接追加兜底"
            )
            self.ssh.execute_sudo(
                f"grep -qE \"^[[:space:]]*license_path[[:space:]]*=\" {conf} || "
                f"printf \"license_path = '{home_license}'\\n\" >> {conf}"
            )
            chk3, _, _ = self.ssh.execute_sudo(
                f"grep -cE '^[[:space:]]*license_path[[:space:]]*=' {conf} 2>/dev/null"
            )
            if (chk3.strip() or "0") == "0":
                self.logger.error("[license] 直接追加仍未落位，请人工核查 conf")
                return False
        self.logger.info(
            "[license] license_path GUC 已写入 → {0}（重启后正式授权生效）".format(home_license)
        )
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
        # v2.0.12：2210 族老文档 pg_hba 用 md5（password_encryption_type=0
        # = md5 存储年代），sha256 行会导致远程登录失败；按所选脚本族切换
        guc_conf = str(self.config.get('GUC_CONF', ''))
        if '2210' in os.path.basename(guc_conf):
            pg_hba_line = "host all all 0.0.0.0/0 md5"
        pgdata = self.pgdata  # 集群各节点 PGDATA 结构一致（同一 XML 生成）

        # v2.0.11：凭据与工具主连接一致（此前硬编码 root，非 root 登录[堡垒机
        # 禁 root]时连不上备节点，pg_hba 分发静默跳过）
        # v2.0.12：异步密码（每机不同 root 密码）下按节点 IP 索引取凭据，
        # 禁止直用主连接密码——密码不一致的集群上分发会静默失败（用户实报）
        from utils.node_access import resolve_node_creds
        distributed = 0
        for standby_ip in dn_ips[1:]:
            if standby_ip == primary_ip or standby_ip == self.ssh.host:
                continue
            ssh_user, ssh_pw, port = resolve_node_creds(self.config, self.ssh, standby_ip)
            standby_ssh = _SSH(host=standby_ip, port=port, username=ssh_user,
                               password=ssh_pw, timeout=30)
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
                    # 复核（pg_hba.conf 在 dbuser 700 目录，提权 grep）
                    stdout, _, rc = standby_ssh.execute_sudo(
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

    def _distribute_supp_params_to_standby(self, script_content, sentinels):
        """R2-D2（2026-12-17 F12 两段一致复现）：2215 补充参数镜像到备 DN
        + 全 DN 哨兵复核。

        【根因】参数脚本只在主节点执行一遍：vb_guc/gs_guc -N all 经 OM
        集群分发（session_timeout/wal_level 备节点实测有），但 supp_append
        直编追加是节点本地行为——password_effect_time/lower_case_table_names/
        enable_oranumber_type 只落主节点（R2-F12 备节点 .24 探针读 None）。
        lower_case_table_names 主备不一致 = failover 后大小写折叠语义漂移
        （正确性隐患，不阻断安装成功故此前一路假绿）。模板注释曾自称
        "按节点本地追加，语义等价于文档 gs_ssh 批量编辑"——多节点下该
        等价性为假，本方法在工具层补齐（与 _distribute_pg_hba_to_standby
        同款节点遍历/凭据解析模式）。

        【做两件事】每备节点一次 SSH 会话内完成：
          1. supp_append 参数镜像：以主节点脚本跑完后的 conf 为准——主节点
             grep 命中的参数才镜像（resource_limit PSU<10 被运行时探测跳过
             时主节点无此行；同版本二进制备节点同理不写，硬镜像会在低 PSU
             备节点写出未知 GUC 直接拒启，模板注释钦定的雷）；
          2. 全模板哨兵在备节点复核（_verify_guc_written 只看主节点，对备
             节点失明——本方法把门禁扩到全部 DN，3.x 族 vb_guc 分发也在
             守护范围内）。

        【失败语义】任何备节点 SSH 连不上/追加失败/复核不过 → False，
        上游 configure_database_params 判致命（与主节点哨兵门禁同
        severity：主备参数不一致静默通过只会产出 D2 式假成功）。
        """
        from core.ssh_executor import SSHExecutor as _SSH
        from utils.node_access import resolve_node_creds

        supp_params = _extract_supp_append_params(script_content)
        cluster_ips = self.config.get('CLUSTER_IP', [])
        if isinstance(cluster_ips, str):
            cluster_ips = [cluster_ips]
        dn_ips = cluster_ips[:max(self.dn_count, 1)]
        primary_ip = dn_ips[0] if dn_ips else ""
        standby_ips = [
            ip for ip in dn_ips[1:] if ip not in (primary_ip, self.ssh.host)
        ]
        if not standby_ips:
            # 1dn/1cm1dn 无备节点；standby 与主同 IP（NAT 形态）也无需镜像
            return True
        if not supp_params:
            self.logger.info(
                "模板无 supp_append 补充参数（3.x 族），备节点仅做哨兵复核"
            )

        # 以主节点跑完后的 conf 为准筛出要镜像的参数（脚本已执行、主节点
        # 哨兵门禁已过——到这里主节点 conf 即 ground truth）
        primary_conf = f"{self.pgdata}/postgresql.conf"
        mirror = []
        for name, value in supp_params:
            stdout, _, code = self.ssh.execute_sudo(
                "grep -E '^[[:space:]]*{}[[:space:]]*=' {}".format(
                    name, primary_conf)
            )
            if code == 0 and "=" in (stdout or ""):
                mirror.append((name, value))
            else:
                self.logger.info(
                    "主节点 conf 无 {}（条件参数被运行时探测跳过），"
                    "备节点同步跳过".format(name)
                )

        guc_conf = self.config.get('GUC_CONF', '')
        ok = True
        for standby_ip in standby_ips:
            # v2.0.12：异步密码（每机不同 root 密码）按节点 IP 索引取凭据，
            # 禁止直用主连接密码（密码不一致的集群上会静默连不上）
            ssh_user, ssh_pw, port = resolve_node_creds(
                self.config, self.ssh, standby_ip)
            standby_ssh = _SSH(host=standby_ip, port=port, username=ssh_user,
                               password=ssh_pw, timeout=30)
            if not standby_ssh.connect():
                self.logger.error(
                    "补充参数镜像：备节点 {} SSH 连接失败".format(standby_ip))
                ok = False
                continue
            try:
                # 集群同一 XML 生成，PGDATA 结构正常一致；防御手动安装异构路径
                spg = self._detect_pgdata_on(standby_ssh)
                conf = f"{spg}/postgresql.conf"
                for name, value in mirror:
                    # 与脚本内 supp_append 同款 grep 幂等语义：已有同名行不覆盖
                    cmd = (f'grep -q "^{name}=" {conf} 2>/dev/null || '
                           f'echo "{name}={value}" >> {conf}')
                    _, stderr, code = standby_ssh.execute_sudo(cmd)
                    if code != 0:
                        self.logger.error(
                            "补充参数 {} 镜像到 {} 失败: {}".format(
                                name, standby_ip, (stderr or '').strip()))
                        ok = False
                # 全 DN 哨兵复核：与主节点 _verify_guc_written 同一把尺子
                missing, mismatched = self._check_sentinels_on(
                    standby_ssh, conf, sentinels)
                if missing:
                    self.logger.error(
                        "备节点 {} 参数复核失败：{} 未写入 postgresql.conf"
                        "——镜像/集群分发未真正落盘；模板 {}".format(
                            standby_ip, missing, guc_conf))
                    ok = False
                if mismatched:
                    self.logger.error(
                        "备节点 {} 参数复核失败：{}——写入值与模板期望不一致；"
                        "模板 {}".format(standby_ip, mismatched, guc_conf))
                    ok = False
                if missing or mismatched:
                    continue
                self.logger.info(
                    "备节点 {} 补充参数镜像+哨兵复核通过（{}）".format(
                        standby_ip,
                        ", ".join("{}={}".format(n, v) for n, v in sentinels)))
            finally:
                standby_ssh.disconnect()
        return ok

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
        # v3.0.1（B11）：组名以 OS 实际为准动态探测——预建用户组名≠用户名时
        # （12-11 案：用户 vastbase3、OS 组 vastbase），写死 u:u 即 invalid group，
        # chown 与 systemd 单元两处 rc=1。探测失败回退 GROUPNAME 配置。
        u = self.username
        g = self.groupname
        grp_out, _, grp_code = self.ssh.execute(
            "id -gn {}".format(shlex.quote(u))
        )
        if grp_code == 0 and (grp_out or '').strip():
            g = grp_out.strip().splitlines()[0].strip()
            if g != self.groupname:
                self.logger.info(
                    "stats tmpfs 属组以 OS 实际为准: {}（配置 GROUPNAME={}）".format(g, self.groupname)
                )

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
        # v2.0.11：单元名按 username 命名（多实例共存时不再互相覆盖）
        svc = "set_tmpfs_owner_{}".format(self.username)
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

    @staticmethod
    def _oswatch_guard_script(oswbb_home: str) -> str:
        """生成工具托管版 OSWatcher 看护脚本（v2.0.13）。

        背景（2026-11-26 客户现场）：厂商 oswbb 包内 checkOSWatch.sh 存在批次
        差异——有的用 checkPath 变量（sed 可修），有的直接硬编码 `cd /backup/oswbb`
        （sed 修不到），现场报 cd/kill/mv/nohup 四连错。定案不再修补厂商脚本，
        整体重写为本工具托管版：部署路径烤入、cd 失败即退出、kill 空参防护
        （xargs -r）、archive 不存在不 mv、启动输出留痕。
        crontab 每 5 分钟调用本脚本，进程在则直接退出，不在则拉起。

        v2.0.13（2026-12-08 矩阵 S1/S5 实锤，共存三连修）：
        ① ps 计数/kill 全部按【本用户】过滤——全局计数会把同机其它实例的
          OSWatcher 当成自己的（vastbase1 永远起不来），全局 kill 会误杀
          其它实例的监控进程；
        ② 直接启动 ./OSWatcher.sh 绕过厂商 startOSWbb.sh——其入口的
          `ps -ef | grep OSWatcher` 是全局探测，任何用户的 OSWatcher 在跑
          都拒绝新启动（共存场景永久堵死 + 单机偶发竞态拒绝）；
          startOSWbb 的有效逻辑仅 LC_ALL=C + 后台拉起 OSWatcher.sh，此处
          等价复刻；
        ③ 启动带 3 次重试 + 失败留痕。
        """
        return (
            "#!/bin/sh\n"
            "# Vastbase Auto Install 工具托管版 OSWatcher 看护脚本 (v2.0.13)\n"
            "# 由安装工具生成，勿手工修改；厂商包内同名脚本已被本文件整体覆盖。\n"
            f"checkPath={oswbb_home}\n"
            "currentTime=`date \"+%F_%H%M%S\"`\n"
            "ops=`ps -u $(id -un) -f|grep OSWatcher|grep -v grep|wc -l`\n"
            "if [ \"$ops\" -ge 1 ]; then\n"
            "    echo 'OSWatcher is running'\n"
            "    exit 0\n"
            "fi\n"
            "cd \"$checkPath\" || exit 1\n"
            "ps -u $(id -un) -f|grep -i OSWatch|grep -v grep|grep -v 'checkOSWatch.sh'"
            "|awk '{print $2}'|xargs -r kill -9\n"
            "rm -rf locks\n"
            "[ -d archive ] && mv archive archive_bak.$currentTime\n"
            "LC_ALL=C\n"
            "export LC_ALL\n"
            "i=1\n"
            "while [ \"$i\" -le 3 ]; do\n"
            "    nohup ./OSWatcher.sh 10 720 gzip > startOSWbb.sh.out 2>&1 &\n"
            "    sleep 3\n"
            "    c=`ps -u $(id -un) -f|grep OSWatcher.sh|grep -v grep|wc -l`\n"
            "    [ \"$c\" -ge 1 ] && exit 0\n"
            "    echo \"OSWatcher start attempt $i failed; last: `tail -1 startOSWbb.sh.out 2>/dev/null`\"\n"
            "    ps -u $(id -un) -f|grep -i OSWatch|grep -v grep|grep -v 'checkOSWatch.sh'"
            "|awk '{print $2}'|xargs -r kill -9\n"
            "    rm -rf locks\n"
            "    i=`expr $i + 1`\n"
            "done\n"
            "exit 1\n"
        )

    def configure_oswatch(self) -> bool:
        """部署 OSWatch 并配置 crontab 自拉起"""
        self.logger.info("开始配置 OSWatch...")
        oswbb_pkg = self.config.get('PACKAGE_OSWBB', '')
        oswbb_home = f"{self.backup_dir}/oswbb"

        # 上传并解压 oswbb 包
        osw_deployed = False
        if oswbb_pkg:
            if self.file_transfer.check_local_file(oswbb_pkg):
                self.logger.info(f"上传 OSWatch 包: {oswbb_pkg}")
                success, msg = self.file_transfer.upload(oswbb_pkg, f'{oswbb_home}.tar')
                if not success:
                    self.logger.warning(f"OSWatch 包上传失败: {msg}")
                else:
                    osw_deployed = True
                    parent = self.backup_dir
                    # v2.0.13：删旧目录前先杀残留 OSWatcher 进程——旧进程 cwd
                    # 指向即将 rm 的目录（数据写进虚空），且其存在让 guard 的
                    # ps 计数误判"已运行"、新目录永远没有活进程
                    # （第七跑实测：进程在跑但 archive 0 文件）。
                    # v2.0.13（12-08 矩阵 S1 实锤）：pkill 加 -u 只杀【本实例
                    # 用户】的残留——全局 pkill 会把同机其它实例（共存部署）的
                    # OSWatcher 一起杀掉。
                    self.ssh.execute_sudo(
                        f"pkill -u {self.username} -f OSWatcher.sh 2>/dev/null; "
                        f"pkill -u {self.username} -f OSWatcherFM.sh 2>/dev/null; sleep 2; "
                        f"pkill -9 -u {self.username} -f OSWatcher.sh 2>/dev/null; "
                        f"pkill -9 -u {self.username} -f OSWatcherFM.sh 2>/dev/null; true"
                    )
                    self.ssh.execute_sudo(f"rm -rf {oswbb_home}")
                    self.ssh.execute_sudo(f"mkdir -p {parent} && tar xf {oswbb_home}.tar -C {parent}")
                    self.ssh.execute_sudo(f"rm -f {oswbb_home}.tar")
                    self.ssh.execute_sudo(f"chmod +x {oswbb_home}/scripts/checkOSWatch.sh {oswbb_home}/startOSWbb.sh")
                    # v2.0.13：整体重写 checkOSWatch.sh 为工具托管版（弃 sed 修补）。
                    # 厂商包存在硬编码 cd /backup/oswbb 的批次（2026-11-26 客户现场），
                    # sed 只替换 checkPath= 行修不到硬编码路径；重写后部署路径烤入。
                    guard = self._oswatch_guard_script(oswbb_home)
                    cmd = (
                        f"cat > {oswbb_home}/scripts/checkOSWatch.sh << 'VB_EOF'\n"
                        f"{guard}VB_EOF"
                    )
                    self.ssh.execute_sudo(cmd)
                    self.ssh.execute_sudo(f"chmod +x {oswbb_home}/scripts/checkOSWatch.sh")
                    self.ssh.execute_sudo(f"chown -R {self.username}:{self.groupname} {oswbb_home}")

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
                                f"chown {self.username}:{self.groupname} {oswbb_home}/private.net"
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

        # v2.0.13：部署即拉起一次（不等 crontab 的 5 分钟周期），并验证进程在跑。
        # 此前装完要等最长 5 分钟监控才启动，且脚本路径错误要到下个周期才暴露。
        # v2.0.13（12-08 矩阵）：验证计数按【本实例用户】过滤（ps -u）——全局
        # 计数在共存场景会把其它实例的 OSWatcher 当成本实例已就绪（假绿），
        # 反之亦然。阈值 ≥1（OSWatcher.sh 主进程）。
        if osw_deployed:
            self.logger.info("OSWatcher 首次拉起...")
            import time as _time
            out, err, _ = self.dbuser_ssh.execute(
                f"sh {oswbb_home}/scripts/checkOSWatch.sh", timeout=90
            )
            running = False
            for attempt in range(4):  # nohup 起进程有秒级延迟，轮询验证
                _time.sleep(5)
                ps_out, _, _ = self.ssh.execute(
                    "ps -u {} -f | grep OSWatcher | grep -v grep | wc -l".format(
                        self.username)
                )
                try:
                    if int((ps_out or "0").strip()) >= 1:
                        running = True
                        break
                except ValueError:
                    pass
                self.logger.info(
                    "OSWatcher 进程未就绪，5秒后重试({}/4)...".format(attempt + 1)
                )
            if running:
                self.logger.info(
                    "OSWatcher 已启动并通过进程验证（用户 {} ps 计数≥1）".format(
                        self.username))
            else:
                self.logger.warning(
                    "OSWatcher 进程验证未通过；现场排查："
                    "sh {0}/scripts/checkOSWatch.sh 与 {0}/startOSWbb.sh.out".format(oswbb_home)
                )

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
        self.ssh.execute_sudo(f"chown {self.username}:{self.groupname} {dest_path}")

        # v2.0.11：软链接到 /usr/local/bin（root 执行，幂等 -sf 覆盖旧链），
        # 任意用户任意目录可直接 vb_tool 调用（vb_tool 部署标准步骤）
        self.ssh.execute_sudo(
            f"ln -sf {dest_path} /usr/local/bin/vb_tool"
        )

        # 校验部署结果：可执行 + vb_tool list 首行输出（部署即验）
        stdout, _, code = self.dbuser_ssh.execute(f"test -x {dest_path} && echo OK")
        if code == 0 and "OK" in stdout:
            self.logger.info(f"vb_tool 配置完成: {dest_path}（软链 /usr/local/bin/vb_tool）")
        else:
            self.logger.warning(f"vb_tool 可执行权限校验失败: {dest_path}")
            return True
        # 部署验证：vb_tool list 能跑通（超时保护，输出首行进日志）
        out, err, rc = self.dbuser_ssh.execute(
            f"timeout 30 vb_tool list 2>&1 | head -3", timeout=45
        )
        if rc == 0 and out.strip():
            first = out.strip().splitlines()[0]
            self.logger.info(f"vb_tool 验证通过: {first[:120]}")
        else:
            self.logger.warning(
                "vb_tool list 验证未通过（rc={}）: {}".format(rc, (out or err or "").strip()[:200])
            )

        # v2.0.13：AWR 性能采样选项。WDR 标准化基线已改 off（磁盘膨胀防护），
        # 验收需要性能数据时由本选项启用 vb_tool awr 采样器（crontab 定时快照，
        # 默认保留 8 天/间隔 60 分钟）。配置键 VB_TOOL_AWR，CLI 缺省=不启用
        # （与 WDR_SNAPSHOT 同口径：WebUI 勾选默认传 1）。
        awr_on = str(self.config.get('VB_TOOL_AWR', '0')).strip().lower() in (
            '1', 'true', 'on', 'yes')
        if awr_on:
            self.logger.info("启用 vb_tool AWR 采样（保留 8 天/间隔 60 分钟）...")
            awr_out, awr_err, awr_rc = self.dbuser_ssh.execute(
                "timeout 60 vb_tool awr enable 2>&1 | tail -5", timeout=90
            )
            # 重装场景：上次启用的 crontab 采样仍在，enable 报 already ENABLED
            # ——这是目标状态已达成，转成友好提示（管道后 rc 是 tail 的，不作数）
            already = "already ENABLED" in (awr_out or awr_err or "")
            for line in (awr_out or "").strip().splitlines():
                if already and line.lstrip().startswith("Error:"):
                    self.logger.info("[awr] 已处于启用状态（沿用现有 crontab 采样）")
                    continue
                self.logger.info("[awr] {}".format(line))
            # 状态以 awr show 输出为准（enable 经管道后 rc 不可信）
            show_out, _, _ = self.dbuser_ssh.execute(
                "timeout 30 vb_tool awr show 2>&1 | head -8", timeout=45
            )
            show_txt = (show_out or "").strip()
            for line in show_txt.splitlines():
                self.logger.info("[awr-show] {}".format(line))
            if "ENABLED" in show_txt:
                self.logger.info("vb_tool AWR 采样已启用（vb_tool awr show 可查状态）")
            else:
                self.logger.warning(
                    "vb_tool awr 状态确认未通过（show 输出无 ENABLED）: {}".format(
                        show_txt[:200])
                )
        else:
            # v2.0.13（11-28 补）：未启用 AWR 时清理历史残留的 crontab 采样行。
            # 重装/改勾 WDR 场景下旧 vb_tool_awr_* 行不在 flowCleanup 范围，
            # 残留会导致 AWR 与 WDR 同开（互斥语义破口，三节点实测踩中）。
            out, _, _ = self.dbuser_ssh.execute(
                "crontab -l 2>/dev/null | grep -c 'vb_tool_awr_' || true", timeout=30
            )
            if (out or "").strip() not in ("", "0"):
                self.logger.info(
                    "检测到历史 vb_tool AWR crontab 采样残留（本轮未启用 AWR），清理..."
                )
                self.dbuser_ssh.execute(
                    "crontab -l 2>/dev/null | grep -v 'vb_tool_awr_' | crontab -",
                    timeout=30,
                )
                out2, _, _ = self.dbuser_ssh.execute(
                    "crontab -l 2>/dev/null | grep -c 'vb_tool_awr_' || true", timeout=30
                )
                if (out2 or "").strip() in ("", "0"):
                    self.logger.info("AWR 残留采样已清理（未启用即不留痕）")
                else:
                    self.logger.warning("AWR crontab 清理后仍残留，请人工核查")
        return True

    def cleanup_stale_crontabs(self) -> bool:
        """清理与当前 flow 选择不符的历史 crontab 残留（重装换选项场景）。

        flowCleanup 只清进程/目录，不覆盖 crontab：上轮启用、本轮关闭的
        功能行会残留继续跑（AWR 残留在 configure_vb_tool 内处理；
        此处覆盖 backup / logCleanup 两类，11-28 终轮实测踩中 backup）。
        """
        flow = self.config.get('_INSTALL_FLOW', {})
        stale_patterns = []
        if not flow.get('backup', True):
            stale_patterns.append('vb_backup.sh')
        if not flow.get('logCleanup', True):
            stale_patterns.append('postgresql*.log.gz')
        # v2.0.13（2026-12-08 矩阵 S2 实锤）：1dn 覆盖安装时上一轮 1cm1dn/集群
        # 留下的 OM 自启行（om_monitor / CheckSshAgent）是死路径行——1dn 的
        # vasthome 是纯数据库包（无 OM 组件），这两行每分钟报错。1dn（cm_count
        # ==0）时无条件清理；集群形态是 OM 正常自启行，不动。
        if getattr(self, "cm_count", None) == 0:
            stale_patterns.append('om_monitor')
            stale_patterns.append('CheckSshAgent.py')
        if not stale_patterns:
            return True
        for pat in stale_patterns:
            out, _, _ = self.dbuser_ssh.execute(
                "crontab -l 2>/dev/null | grep -c -F '{0}' || true".format(pat),
                timeout=30,
            )
            if (out or "").strip() in ("", "0"):
                continue
            self.logger.info(
                "检测到历史 crontab 残留（本轮未启用对应功能）：{0}，清理...".format(pat)
            )
            self.dbuser_ssh.execute(
                "crontab -l 2>/dev/null | grep -v -F '{0}' | crontab -".format(pat),
                timeout=30,
            )
            out2, _, _ = self.dbuser_ssh.execute(
                "crontab -l 2>/dev/null | grep -c -F '{0}' || true".format(pat),
                timeout=30,
            )
            if (out2 or "").strip() in ("", "0"):
                self.logger.info("crontab 残留已清理：{0}".format(pat))
            else:
                self.logger.warning("crontab 残留清理后仍存在：{0}，请人工核查".format(pat))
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
            f"chown {self.username}:{self.groupname} {backup_log_path}"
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

    @staticmethod
    def _parse_df_use_percent(df_output):
        """从 df -h 输出解析数据目录所在挂载的使用率（无匹配行返回 None）。

        输出形如：
            Filesystem      Size  Used Avail Use% Mounted on
            /dev/sdb1        27G   25G  499M  99% /data
        取最后一行的 Use% 列（df <路径> 只有一行数据）。
        """
        lines = [ln for ln in (df_output or "").strip().splitlines() if ln.strip()]
        if not lines:
            return None
        fields = lines[-1].split()
        for f in fields:
            if f.endswith('%'):
                try:
                    return int(f[:-1])
                except ValueError:
                    return None
        return None

    def check_disk_watermark(self) -> bool:
        """v2.0.12：装后检查数据盘水位并提示只读风险（backlog #1）。

        CM StorageDetect 磁盘保护：dataDisk ≥ read_only_threshold（默认 99%）
        会主动把实例压只读（ReadOnlyActRecordManuallySetReadOnly），水位降回
        阈值下自动解除。实测 27G 小盘：装完 + 初始全量备份（数据+备份同盘）
        即到 99% 被压只读——**装完库只读先 df 再怀疑别的**。
        ≥95% 告警提示风险；≥99% 强告警（大概率已被压只读）。
        """
        self.logger.info("检查数据盘水位...")
        import shlex
        out, _, _ = self.ssh.execute_sudo(f"df -h {shlex.quote(self.data_dir)}")
        for line in (out or "").strip().splitlines():
            self.logger.info(f"[df] {line}")
        use_pct = self._parse_df_use_percent(out)
        if use_pct is None:
            self.logger.warning("df 输出解析失败，跳过水位判断")
            return True
        if use_pct >= 99:
            self.logger.warning(
                f"⚠ 数据盘使用率 {use_pct}%（≥99%）：CM 磁盘保护（read_only_threshold "
                f"默认 99%）大概率已将实例压只读（ReadOnlyActRecordManuallySetReadOnly）。"
                f"请清理磁盘（旧备份/归档/core 文件）至水位降回阈值以下，实例会自动恢复读写"
                f"（ReadOnlyActSetReadOnlyOff），必要时可调 cm_ctl read_only_threshold。"
            )
        elif use_pct >= 95:
            self.logger.warning(
                f"⚠ 数据盘使用率 {use_pct}%（≥95%）：接近 CM 只读保护阈值"
                f"（read_only_threshold 默认 99%，dataDisk 达阈值实例会被压只读）。"
                f"小盘场景请注意初始全量备份与数据同盘的水位叠加，建议提前扩容或清理。"
            )
        else:
            self.logger.info(f"数据盘水位正常：{use_pct}%")
        return True

    @staticmethod
    def _core_guard_script(core_dir):
        """core 洪水防护脚本内容（独立纯函数便于单测）。"""
        return (
            "#!/bin/bash\n"
            "# v2.0.12 core dump 洪水防护（安装工具自动生成，勿手改）\n"
            "# DN crash-loop 时每次转储 100M+，3 分钟 90 个可塞满小盘（满→崩→dump→更满）。\n"
            "# 策略：删除 7 天前旧转储 + 只保留最新 10 个。\n"
            f"CORE_DIR='{core_dir}'\n"
            '[ -d "$CORE_DIR" ] || exit 0\n'
            'find "$CORE_DIR" -maxdepth 1 -name "core*" -mtime +7 -exec rm -f -- {} \\;\n'
            'ls -t "$CORE_DIR"/core* 2>/dev/null | tail -n +11 | xargs -r rm -f --\n'
        )

    def configure_core_protection(self) -> bool:
        """v2.0.12：core dump 洪水防护（backlog #2）。

        ①检查并记录 ulimit -c / core_pattern 现状，配置不合理（core_pattern
          无绝对路径=转储散落各进程 CWD）给告警——只提示不改动（sysctl 属
          客户环境基线）。
        ②core 目录部署清理脚本 + 每日 crontab（>7 天删除 + 数量上限 10），
          并立即执行一次（清掉既有洪水）。
        幂等：crontab 已含 vb_core_guard.sh 关键字则跳过 cron 安装。
        """
        self.logger.info("配置 core dump 洪水防护...")
        import shlex

        # --- 现状检查（只记录/告警，不改动） ---
        cp_out, _, _ = self.ssh.execute("cat /proc/sys/kernel/core_pattern")
        core_pattern = (cp_out or "").strip()
        ulimit_out, _, _ = self.ssh.execute_sudo(
            "su - {} -c 'ulimit -c 2>/dev/null'".format(shlex.quote(self.username)))
        self.logger.info(f"core_pattern={core_pattern or '(未读到)'}; "
                         f"{self.username} ulimit -c={ulimit_out.strip() or '?'}")
        if core_pattern and "/" not in core_pattern:
            self.logger.warning(
                f"core_pattern='{core_pattern}' 无绝对路径：core 转储会散落在各进程"
                f"工作目录，难以统一清理与配额。建议 sysctl 设置 "
                f"kernel.core_pattern=<专用目录>/core.%e.%p（并配 core 目录清理策略）"
            )

        # --- 定位 core 目录：优先 core_pattern 里的绝对路径，探测常见落点 ---
        core_dir = ""
        if core_pattern.startswith("/"):
            core_dir = core_pattern.rsplit("/", 1)[0]
        else:
            for cand in (f"{self.data_dir}/backup/core_pattern",
                         self.config.get('BACKUP_DIR', '/backup') + "/core_pattern",
                         "/data/backup/core_pattern"):
                out, _, rc = self.ssh.execute(f"test -d {cand} && echo yes")
                if rc == 0 and out.strip() == "yes":
                    core_dir = cand
                    break
        if not core_dir:
            self.logger.info(
                "未定位到 core 转储目录（core_pattern 无绝对路径且常见落点不存在），"
                "跳过 core 清理部署（仅完成现状检查）"
            )
            return True
        self.logger.info(f"core 转储目录: {core_dir}")

        # --- 部署清理脚本 + 立即执行一次 ---
        guard_path = f"/home/{self.username}/vb_core_guard.sh"
        script = self._core_guard_script(core_dir)
        deploy_cmd = (
            f"cat > {guard_path} <<'GUARD_EOF'\n{script}GUARD_EOF\n"
            f"chown {self.username}:{self.groupname} {guard_path} && chmod 700 {guard_path}"
        )
        _, err, rc = self.ssh.execute_sudo(deploy_cmd)
        if rc != 0:
            self.logger.warning(f"core 防护脚本部署失败: {err}")
            return False
        self.ssh.execute_sudo(
            "su - {} -c 'bash {}'".format(shlex.quote(self.username),
                                          shlex.quote(guard_path)))
        self.logger.info("core 防护脚本已部署并立即清理一次")

        # --- crontab（幂等） ---
        backup_log_path = self.config.get('BACKUP', {}).get(
            'logDir', f'/home/{self.username}/vbbackup')
        crontab_log = f"{backup_log_path}/crontab.log"
        u = self.username
        stdout, _, _ = self.ssh.execute(f"crontab -u {u} -l 2>/dev/null")
        if "vb_core_guard.sh" in stdout:
            self.logger.info("core 防护 crontab 已存在，跳过")
            return True
        cron_line = (
            f"30 1 * * * bash {guard_path} >> {crontab_log} 2>&1"
        )
        install_cmd = (
            f"(crontab -u {u} -l 2>/dev/null; cat <<'CRON_EOF'\n{cron_line}\nCRON_EOF\n) "
            f"| crontab -u {u} -"
        )
        self.ssh.execute(install_cmd)
        self.logger.info("core 防护 crontab 已添加（每日 01:30，>7天清除+保留最新10个）")
        return True

    # v3.0.1（T3）：vcheck 0.12.8 内嵌三架构（packages/vcheck/<arch>/vcheck，
    # 同 pyruntime 模式不进 git、release.sh 打包硬校验携带）
    VCHECK_ARCH_MAP = {
        'x86_64': 'linux_amd64',
        'aarch64': 'linux_arm64',
        'loongarch64': 'linux_loong64',
    }

    def run_vcheck(self) -> bool:
        """上传并运行 vcheck 上线检查（替换旧 precheck*.sh 脚本）。

        节点内本机巡检形态（root 运行）：uname -m 选架构 → SFTP 上传二进制到
        /tmp/vcheck_install/ → root 执行 `vcheck check -t PRECHECK -P <PGPORT>
        -U <安装用户>`（root 级检查项直接跑，SQL 项自动 su - 安装用户走本地
        免密，全程零密码依赖；比旧 precheck 的 dbuser 无 sudo 形态覆盖更全）→
        从输出解析巡检 ID → `vcheck report <ID> --format html` → 下载回本地
        logs/vcheck_<host>_<时间>.html（文件名带 host 防多机互踩）。

        软失败语义与旧 precheck 一致：退出码 1（FATAL）/2（ERROR）只告警不阻断
        安装，报告拉回供人工判读；4/6（连接/权限）与其他非零同样只告警。
        vcheck 的磁盘压测项（db_disk_bench）无 fio 时自动记 UNKNOWN 跳过，
        旧 PRECHECK_FIO 开关随之退役。
        """
        self.logger.info("开始运行 vcheck 上线检查...")
        # v2.0.12：先做数据盘水位检查（backlog #1——装完库只读先 df 再怀疑别的）
        try:
            self.check_disk_watermark()
        except Exception as e:
            self.logger.warning(f"磁盘水位检查异常（不影响后续）: {e}")

        # 架构选型
        stdout, _, _ = self.ssh.execute("uname -m")
        machine = (stdout or "").strip()
        arch_dir = self.VCHECK_ARCH_MAP.get(machine)
        if not arch_dir:
            self.logger.warning(
                f"无法识别的目标机架构 {machine!r}（支持 x86_64/aarch64/loongarch64），跳过 vcheck 上线检查"
            )
            return True

        # 本地二进制（发布包携带三架构；开发 clone 缺失时软跳过）
        project_root = self.config.get('_PROJECT_ROOT', os.getcwd())
        local_bin = os.path.join(project_root, 'packages', 'vcheck', arch_dir, 'vcheck')
        if not self.file_transfer.check_local_file(local_bin):
            self.logger.warning(
                f"内置 vcheck 二进制缺失: {local_bin}（发布包应携带 packages/vcheck 三架构），跳过上线检查"
            )
            return True

        # 上传（root 会话；/tmp 自清理，不污染 /home/<user>）
        remote_dir = '/tmp/vcheck_install'
        remote_bin = f'{remote_dir}/vcheck'
        self.ssh.execute(f"rm -rf {remote_dir} && mkdir -p {remote_dir}")
        self.logger.info(f"上传 vcheck 二进制 [{arch_dir}] -> {remote_bin}")
        success, msg = self.file_transfer.upload(local_bin, remote_bin)
        if not success:
            self.logger.warning(f"vcheck 二进制上传失败: {msg}")
            return True
        self.ssh.execute(f"chmod +x {remote_bin}")

        # vsql 路径预探测：root 环境 PATH 无 vsql，显式给 --client-path
        # 免赌 vcheck 自动发现的常见安装路径假设（探测失败留空走自动发现）
        vsql_out, _, _ = self.ssh.execute(
            f"su - {self.username} -c 'command -v vsql' 2>/dev/null"
        )
        vsql_path = (vsql_out or '').strip().splitlines()[0].strip() if (vsql_out or '').strip() else ''
        client_arg = f" --client-path {shlex.quote(vsql_path)}" if vsql_path else ''

        # 运行上线检查（-y 跳确认、--no-tui 逐行输出便于日志留痕）
        pgport = str(self.config.get('PGPORT', '5432'))
        run_cmd = (
            f"cd {remote_dir} && ./vcheck check -t PRECHECK -y --no-tui"
            f" -P {pgport} -U {self.username}{client_arg}"
        )
        self.logger.info(f"以 root 本机形态运行 vcheck（端口 {pgport}，安装用户 {self.username}）...")
        stdout, stderr, code = self.ssh.execute(run_cmd, timeout=1200)
        out_blob = (stdout or '') + '\n' + (stderr or '')
        for line in out_blob.strip().splitlines():
            if line.strip():
                self.logger.info(f"[vcheck] {line.strip()}")
        if code == 0:
            self.logger.info("vcheck 上线检查通过（无 FATAL/ERROR 项）")
        elif code == 1:
            self.logger.warning("vcheck 上线检查存在 FATAL 项——不阻断安装，请人工复核下载的报告")
        elif code == 2:
            self.logger.warning("vcheck 上线检查存在 ERROR 项——不阻断安装，请人工复核下载的报告")
        elif code in (4, 6):
            self.logger.warning(
                f"vcheck 未能在目标库执行(rc={code}，连接/权限层)：{out_blob.strip()[-300:]}"
            )
        else:
            self.logger.warning(f"vcheck 运行返回非零(rc={code}): {out_blob.strip()[-300:]}")

        # 解析巡检 ID（输出提示"报告已入库（巡检 ID …）"；兜底走 report list 首行）
        m = re.search(r'check_\d{8}_\d{6}_[0-9a-f]{4,}', out_blob)
        check_id = m.group(0) if m else ''
        if not check_id:
            list_out, _, _ = self.ssh.execute(f"cd {remote_dir} && ./vcheck report list")
            m2 = re.search(r'check_\d{8}_\d{6}_[0-9a-f]{4,}', list_out or '')
            check_id = m2.group(0) if m2 else ''
        if not check_id:
            self.logger.warning("未能获取 vcheck 巡检 ID（无报告可下载）")
            self.ssh.execute(f"rm -rf {remote_dir}")
            return True

        # 生成 html 报告并下载（下载成功才清理远端；失败留档供手工拉取）
        self.ssh.execute(
            f"cd {remote_dir} && ./vcheck report {check_id} --format html -o {remote_dir}/report"
        )
        find_out, _, _ = self.ssh.execute(
            f"find {remote_dir}/report -name '*.html' 2>/dev/null | head -1"
        )
        remote_html = (find_out or '').strip()
        if not remote_html:
            self.logger.warning(f"vcheck html 报告未找到（巡检 ID {check_id}），远端留档 {remote_dir}")
            return True

        import time
        local_dir = os.path.join(project_root, 'logs')
        os.makedirs(local_dir, exist_ok=True)
        local_html = os.path.join(local_dir, f"vcheck_{self.ssh.host}_{int(time.time())}.html")
        _, dl_err, dl_code = self.ssh.download_file(remote_html, local_html)
        if dl_code != 0:
            self.logger.warning(f"vcheck html 下载失败: {dl_err}（远端留档: {remote_html}）")
            return True
        self.logger.info(f"vcheck 上线检查报告已下载: {local_html}")
        self.ssh.execute(f"rm -rf {remote_dir}")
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
            """解析当前 Datanode Primary 的 (node_ip, node序号列表)。

            用 gs_om -t status --detail 的 Datanode State 段，输出形如：
                1  vdb1 172.17.148.23 6001 /data/vastdata P Primary Normal
                2  vdb2 172.17.148.24 6002 /data/vastdata S Standby Normal
            Primary 行含 'Primary'，取其 node_ip；同时收集全部 DN 的序号
            （v2.0.11：switchover -n 需要备库序号，不能硬编码 2——主可能
            已漂移到 node2，此时备是 node1）。
            返回 (primary_ip, primary_id, all_node_ids) 或 (None, None, [])。
            """
            stdout, _, code = self.dbuser_ssh.execute(
                "source ~/.Vastbase && gs_om -t status --detail", timeout=120
            )
            if code != 0:
                self.logger.warning(f"gs_om status 失败:\n{stdout[:300]}")
                return None, None, []
            in_datanode = False
            primary_ip = None
            primary_id = None
            node_ids = []
            for line in stdout.splitlines():
                if "Datanode State" in line:
                    in_datanode = True
                    continue
                if in_datanode:
                    if line.strip().startswith("[") or (line.strip() and "node" in line and "state" in line):
                        continue
                    if not line.strip():
                        continue
                    parts = line.split()
                    # parts: [1, vdb1, 172.17.148.23, 6001, /data/vastdata, P, Primary, Normal]
                    if parts and parts[0].isdigit() and self.data_dir in line:
                        node_ids.append(parts[0])
                        if "Primary" in line and primary_ip is None:
                            primary_id = parts[0]
                            for p in parts:
                                if all(c.isdigit() or c == "." for c in p) and "." in p:
                                    primary_ip = p
                                    break
            if primary_ip is None:
                self.logger.warning("未能从 gs_om status 解析出 Datanode Primary 节点")
            return primary_ip, primary_id, node_ids

        # 1. 查原主
        self.logger.info("查询当前主节点...")
        original_primary, original_primary_id, dn_node_ids = _query_primary()
        if not original_primary:
            self.logger.warning("无法确定原主节点，跳过主备切换测试")
            return True
        self.logger.info(
            f"当前主节点: {original_primary}（序号 {original_primary_id}，"
            f"DN 序号: {dn_node_ids}）")

        # 2. switchover 切到备库
        #    cm_ctl switchover -n <备库node序号> -D <主data_dir> 必须在【当前主库】执行。
        #    v2.0.11：主可能不在本机（CM 启动提升的节点与预期不同，实测 3cm2dn
        #    主落在 node2），此前在本机盲切报 "can not do switchover at current
        #    role" 直接跳过。改为：主在本机→本机执行；否则 SSH 到实际主节点执行。
        self.logger.info("执行 switchover 切换到备库...")

        def _exec_on_node(node_ip, cmd):
            """在指定节点上以 dbuser 身份执行命令（root/非 root 登录通用）。"""
            if node_ip == self.ssh.host:
                return self.dbuser_ssh.execute(cmd, timeout=300)
            from core.ssh_executor import SSHExecutor, DbUserExecutor
            # 凭据与工具主连接一致（root 登录=root 密码；堡垒机 ops 登录=ops 密码）；
            # v2.0.12：异步密码下按节点 IP 索引取每机密码，否则新主节点上的
            # switchover 切回会因主连接密码连不上而静默跳过（用户实报）
            from utils.node_access import resolve_node_creds
            _user, _pw, _port = resolve_node_creds(self.config, self.ssh, node_ip)
            _node_ssh = SSHExecutor(host=node_ip, port=_port,
                                    username=_user, password=_pw, timeout=30)
            if not _node_ssh.connect():
                self.logger.warning(f"无法连接节点 {node_ip} 执行命令")
                return "", f"connect {node_ip} failed", -1
            try:
                _dbu = DbUserExecutor(_node_ssh, self.username, self.logger)
                return _dbu.execute(cmd, timeout=300)
            finally:
                _node_ssh.disconnect()

        # 备库 node 序号：DN 序号里除主行外的第一个（主漂移到 node2 时备是 node1）
        standby_ids = [n for n in dn_node_ids if n != original_primary_id]
        if not standby_ids:
            self.logger.warning("未找到备 DN 节点序号，跳过主备切换测试")
            return True
        sw_cmd = (f'source ~/.Vastbase && cm_ctl switchover -n {standby_ids[0]} '
                  f'-D {dn_data}')
        stdout, stderr, code = _exec_on_node(original_primary, sw_cmd)
        for line in stdout.strip().splitlines():
            self.logger.info(f"[switchover] {line}")
        if code != 0:
            self.logger.warning(f"switchover 切换失败(rc={code}): {stderr.strip()[:500]}")
            return True

        # 3. 等待并确认主已变更
        self.logger.info("等待切换完成，重新查询主节点...")
        new_primary, _, _ = _query_primary()
        if new_primary and new_primary != original_primary:
            self.logger.info(f"主已切换: {original_primary} -> {new_primary}")
        else:
            self.logger.warning("切换后主节点未变更或无法确认，跳过切回")
            return True

        # 4. 切回原主 —— ⚠️ 关键：必须在【新主库】上执行 switchover，
        #    因为此时原主已变备库，在备库上 switchover 会报 "can not do switchover at current role"。
        #    v2.0.11：复用 _exec_on_node（凭据与主连接一致，非 root 登录通用）；
        #    -n 用原主的序号（不再硬编码 1）。
        self.logger.info(f"切回原主 {original_primary}（在新主 {new_primary} 上执行）...")
        try:
            sw_back_cmd = (f'source ~/.Vastbase && cm_ctl switchover '
                           f'-n {original_primary_id} -D {dn_data}')
            stdout, stderr, code = _exec_on_node(new_primary, sw_back_cmd)
            for line in stdout.strip().splitlines():
                self.logger.info(f"[switchover-back] {line}")
            if code != 0:
                self.logger.warning(f"切回主失败(rc={code}): {stderr.strip()[:500]}")
                return True
        except Exception as e:
            self.logger.warning(f"切回操作异常: {e}，请人工确认集群主备状态")
            return True

        # 5. 确认主已恢复
        restored, _, _ = _query_primary()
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
            ("配置 core 洪水防护", self.configure_core_protection, 'coreGuard'),
            # 换选残留清理无独立开关（幂等：无残留时零动作）
            ("清理换选残留 crontab", self.cleanup_stale_crontabs, 'staleCron'),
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
