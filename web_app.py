#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Vastbase 自动安装 WebUI
"""

import json
import os
import platform
import queue
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from werkzeug.utils import secure_filename

from core.ssh_executor import SSHExecutor
from utils.os_patches import OS_PATCHES


BASE_DIR = Path(__file__).parent.resolve()
CONFIG_PATH = BASE_DIR / "config" / "install_config.json"
RUNTIME_DIR = BASE_DIR / "config" / "runtime"
UPLOAD_DIR = BASE_DIR / "packages" / "uploads"
# v3.0.1（T4）：标准化参数脚本上传落盘目录（config/ 下 → GUC_CONF 的
# startswith('config/') 校验天然放行；release.sh 的 uploads 排除规则同名覆盖）
GUC_UPLOAD_DIR = BASE_DIR / "config" / "uploads"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024 * 1024

jobs = {}
jobs_lock = threading.Lock()

DEFAULT_MAX_CONCURRENCY = 3


def _load_max_concurrency():
    """从 install_config.json 读 maxConcurrency，默认 3，至少 1。"""
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            n = int(cfg.get("maxConcurrency", DEFAULT_MAX_CONCURRENCY))
            return max(1, n)
        except (ValueError, TypeError, OSError):
            pass
    return DEFAULT_MAX_CONCURRENCY


_max_concurrency = _load_max_concurrency()
concurrency_semaphore = threading.BoundedSemaphore(_max_concurrency)


TOPOLOGY = {
    "1dn": {"cm": 0, "dn": 1},
    "1cm1dn": {"cm": 1, "dn": 1},
    "2cm2dn": {"cm": 2, "dn": 2},
    "3cm2dn": {"cm": 3, "dn": 2},
    "3cm3dn": {"cm": 3, "dn": 3},
}

COMPATIBILITY_MAP = {
    "Oracle": "A",
    "MySQL": "B",
    "PostgreSQL": "PG",
    "SQL Server": "MSSQL",
}


def load_base_config():
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def rel_path(path: Path) -> str:
    return str(path.relative_to(BASE_DIR)).replace("\\", "/")


def save_upload(field_name: str):
    file = request.files.get(field_name)
    if not file or not file.filename:
        return ""

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = secure_filename(file.filename)
    target_dir = UPLOAD_DIR / uuid.uuid4().hex[:8]
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / filename
    file.save(target)
    return rel_path(target)


def package_path_from_upload(field_name: str):
    file = request.files.get(field_name)
    if not file or not file.filename:
        return ""
    filename = secure_filename(file.filename)
    return f"packages/{filename}"


def package_path_from_saved_name(field_name: str):
    filename = request.form.get(f"{field_name}Name", "").strip()
    if not filename:
        return ""
    return f"packages/{secure_filename(filename)}"


def save_guc_upload():
    """v3.0.1（T4）：保存上传的标准化参数脚本到 config/uploads/<时间戳>_<原名>.sh。

    卫生闸门（utils/guc_upload.validate_guc_script）：.sh 白名单 / 1MB 上限 /
    CRLF→LF+BOM 归一 / 危险行黑名单 / 内容特征校验。节点端另有现行 bash -n
    语法门禁（post_install.configure_database_params）双保险。
    返回 (rel_path, err, sha256)：无上传文件时 ('', '', '')。
    """
    file = request.files.get("gucScriptUpload")
    if not file or not file.filename:
        return "", "", ""
    from utils.guc_upload import validate_guc_script
    data = file.read()
    ok, err, sha, content = validate_guc_script(data, file.filename)
    if not ok:
        return "", err, ""
    filename = secure_filename(file.filename) or "upload.sh"
    GUC_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    target = GUC_UPLOAD_DIR / f"{int(time.time())}_{filename}"
    target.write_bytes(content)
    return rel_path(target), "", sha


def bool_value(name: str) -> bool:
    return request.form.get(name) in {"1", "true", "on", "yes"}


def list_value(name: str):
    raw = request.form.get(name, "[]")
    try:
        value = json.loads(raw)
        return value if isinstance(value, list) else []
    except json.JSONDecodeError:
        return []


def form_list(name: str):
    return request.form.getlist(name)


def first_non_empty(values, default=""):
    for value in values:
        if value:
            return value
    return default


def normalized_hostname_list(machines):
    hostnames = []
    changed = False
    for machine in machines:
        hostname = machine.get("hostname", "").strip()
        if machine.get("changeHostname") and hostname:
            changed = True
            hostnames.append(hostname)
        else:
            hostnames.append("")
    return hostnames if changed else []


def normalized_multi_nic_list(machines, key):
    values = []
    any_multi = False
    for machine in machines:
        if machine.get("multiNic"):
            any_multi = True
            values.append(machine.get(key, "").strip())
        else:
            values.append("")
    return values if any_multi else []


def validate_multi_nic_ips(machines):
    """多网卡场景校验 serviceIp/internalIp 不重复（每台机器应各填各的）。

    NAT/端口映射批量复制粘贴时三张卡片易填成同一个值（如全是第一台的 IP），
    XML 的 sshIp1 会全部指向同一节点 → gs_sshexkey 互信只分发到该节点 →
    其余节点无互信 → gs_preinstall setHostIpEnv GAUSS-51400。
    返回错误消息列表（空=通过）。
    """
    errors = []
    for key, label in (("serviceIp", "机器业务 IP 地址"), ("internalIp", "机器内部 IP 地址")):
        values = [m.get(key, "").strip() for m in machines if m.get("multiNic")]
        filled = [v for v in values if v]
        # ≥2 台填了该字段但去重后数量变少 → 存在重复
        if len(filled) >= 2 and len(set(filled)) < len(filled):
            duplicates = sorted({v for v in filled if filled.count(v) > 1})
            errors.append(
                f"多台机器的「{label}」重复（{', '.join(duplicates)}）："
                f"每台机器应填写各自的{'业务' if key == 'serviceIp' else '内部'} IP，"
                "不能填同一个地址，否则节点间互信建立失败（GAUSS-51400）"
            )
    return errors


def parse_cpu_online(raw: str) -> int:
    """Parse Linux /sys/devices/system/cpu/online format, e.g. 0-3,8."""
    total = 0
    for part in (raw or "").strip().split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, end = part.split("-", 1)
            if start.isdigit() and end.isdigit():
                total += int(end) - int(start) + 1
        elif part.isdigit():
            total += 1
    return total


def parse_memory_gb(raw: str) -> int:
    """Parse MemTotal from /proc/meminfo and round to nearest GB."""
    for line in (raw or "").splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return max(1, round(int(parts[1]) / 1024 / 1024))
    return 0


def run_ssh_text(ssh: SSHExecutor, command: str, timeout: int = 8) -> str:
    stdout, _, code = ssh.execute(command, timeout=timeout)
    return stdout.strip() if code == 0 else ""


def get_host_resources(ssh: SSHExecutor) -> dict:
    online_raw = run_ssh_text(
        ssh,
        "cat /sys/devices/system/cpu/online 2>/dev/null || nproc 2>/dev/null || grep -c '^processor' /proc/cpuinfo",
    )
    cpu_cores = parse_cpu_online(online_raw)
    if cpu_cores == 0 and online_raw.isdigit():
        cpu_cores = int(online_raw)

    mem_gb = parse_memory_gb(run_ssh_text(ssh, "cat /proc/meminfo 2>/dev/null"))

    unmounted_json = run_ssh_text(
        ssh,
        "lsblk -b -J -o NAME,PATH,TYPE,SIZE,FSTYPE,MOUNTPOINT,MODEL,SERIAL 2>/dev/null",
    )
    unmounted_text = run_ssh_text(
        ssh,
        "lsblk -b -o NAME,PATH,TYPE,SIZE,FSTYPE,MOUNTPOINT,MODEL,SERIAL 2>/dev/null "
        "| awk 'NR==1 || ($3==\"disk\" && $6==\"\") || ($3==\"part\" && $6==\"\")'",
    )

    return {
        "cpuCores": cpu_cores,
        "memoryGb": mem_gb,
        "diskInfo": {
            "lsblkJson": unmounted_json,
            "unmountedText": unmounted_text,
        },
    }


def build_runtime_config(save_uploads: bool = True):
    base = load_base_config()
    mode = request.form.get("mode", "1dn")
    topology = TOPOLOGY.get(mode, TOPOLOGY["1dn"])
    node_count = max(topology["cm"], topology["dn"], 1)
    machines = list_value("machines")[:node_count]

    ips = [m.get("ip", "").strip() for m in machines if m.get("ip", "").strip()]
    ports = [m.get("port", "").strip() for m in machines if m.get("port", "").strip()]
    passwords = [m.get("rootPassword", "") for m in machines if m.get("rootPassword")]
    hostnames = normalized_hostname_list(machines)
    ssh_ip_list = normalized_multi_nic_list(machines, "serviceIp")
    data_listen_ips = normalized_multi_nic_list(machines, "internalIp")
    # 内部SSH端口：多网卡场景从 machines JSON 读第一个非空值，不填则默认=外部端口
    internal_ssh_ports = [m.get("internalSshPort", "").strip() for m in machines if m.get("internalSshPort", "").strip()]
    internal_ssh_port = internal_ssh_ports[0] if internal_ssh_ports else ""

    username = request.form.get("username", "vastbase").strip() or "vastbase"
    # rstrip 尾斜杠：用户填 "/data/vastbase3/" 时 XML 会生成
    # gaussdbLogPath=/data/vastbase3//vblogs（双斜杠），gs_preinstall 路径解析
    # 存在不确定性（客户现场 GAUSS-50102 排查时发现）。统一去掉尾部斜杠。
    data_dir = request.form.get("dataDir", "/data").strip().rstrip("/") or "/"

    config = dict(base)
    config.update(
        {
            "MODE": mode,
            "CLUSTER_IP": ips,
            "NODE_NAMES": hostnames,
            "VIP": request.form.get("vip", "").strip(),
            "SSH_PORT": first_non_empty(ports),
            "SSH_PORTS": ports,
            "SSH_INTERNAL_PORT": internal_ssh_port or first_non_empty(ports),
            "SSH_IP_LIST": ssh_ip_list,
            "DATA_LISTEN_IPS": data_listen_ips,
            # ROOT_PASSWORD 语义 = 节点 root 的真密码（gs_preinstall 集群互信应答用）。
            # v2.0.11 修正：SSH 登录用户非 root（堡垒机场景）时两套密码不同——
            # 机器卡片的「SSH 登录密码」随登录用户走（--password），此处优先取
            # 用户配置区的「节点 root 密码」（仅同步模式；异步模式保持机器密码
            # 列表语义，勿让全局值覆盖丢列表）；root 登录时两者一致（留空回退）。
            "ROOT_PASSWORD": (
                passwords if bool_value("asyncPassword")
                else (
                    request.form.get("sshRootPassword", "").strip()
                    or first_non_empty(passwords, request.form.get("rootPassword", ""))
                )
            ),
            "USERNAME": username,
            "GROUPNAME": request.form.get("groupname", "vastbase").strip() or "vastbase",
            # v2.0.11：SSH 登录用户（每台机器卡片填写，默认 root；堡垒机禁 root
            # 时填运维账户+sudo 提权）。工具按全局单用户连接（取第一台非空值）
            "SSH_USER": next((m.get("user") for m in machines if m.get("user")), "root"),
            # v2.0.11：SSH 登录密码（机器卡片「SSH 登录密码」，随登录用户名走；
            # 与 ROOT_PASSWORD[节点 root 真密码，gs_preinstall 集群互信用]分离）
            "SSH_LOGIN_PASSWORD": (
                passwords if bool_value("asyncPassword")
                else first_non_empty(passwords, request.form.get("rootPassword", ""))
            ),
            "OS_PASSWORD": request.form.get("dbPassword", ""),
            "DB_PASSWORD": request.form.get("dbPassword", ""),
            "DB_COMPATIBILITY": COMPATIBILITY_MAP.get(
                request.form.get("compatibility", "Oracle"), "A"
            ),
            "SUDOERS_FULL_RANGE": request.form.get("sudoersScope", "full") != "limited",
            "_DB_COMPATIBILITY_LABEL": request.form.get("compatibility", "PostgreSQL"),
            "PGPORT": request.form.get("dbPort", "5432").strip() or "5432",
            "CM_SERVER_PORT": request.form.get("cmPort", "15000").strip() or "15000",
            "HOME_SITE": request.form.get("homeSite", f"/home/{username}/vasthome").strip(),
            "TOOL_SITE": request.form.get("toolSite", f"/home/{username}/tool").strip(),
            "SOFT_SITE": request.form.get("softSite", f"{data_dir}/soft").strip(),
            "HAS_SITE": request.form.get("hasSite", f"/home/{username}/has").strip(),
            "GUC_CONF": request.form.get("gucConf", base.get("GUC_CONF", "config/vb_guc_conf.sh")).strip() or base.get("GUC_CONF", "config/vb_guc_conf.sh"),
            # v2.0.12：WDR 性能快照——标准化脚本基线 off（官方文档[高危]提示
            # 磁盘膨胀/内存耗尽）。v2.0.13：与 vb_tool AWR 二选一（前端互斥，
            # 两项默认均不勾选），装后在标准化参数之上叠加（post_install 读 WDR_SNAPSHOT）
            "WDR_SNAPSHOT": "1" if bool_value("wdrSnapshot") else "0",
            # v2.0.13：vb_tool AWR 采样（与 WDR 快照互斥，二选一，默认不勾选）
            "VB_TOOL_AWR": "1" if bool_value("vbToolAwr") else "0",
            "DATA_DIR": data_dir,
            "BACKUP_DIR": request.form.get("backupDir", "/backup").strip() or "/backup",
            "IF_CHROND": "1" if bool_value("localClock") else "0",
            "_WEB_NODES": machines,
            "VBADMIN_PASSWORD": request.form.get("vbadminPassword", ""),
            "BACKUP": {
                "instance": request.form.get("backupInstance", "BACKUP"),
                "logDir": request.form.get("backupLogDir", f"/home/{username}/vbbackup"),
                "parallel": request.form.get("backupParallel", "4"),
                "retentionDays": request.form.get("backupRetentionDays", "7"),
                "fullCopies": request.form.get("backupFullCopies", "2"),
                "archiveDays": request.form.get("archiveRetentionDays", "3"),
                "compress": request.form.get("backupCompress", "zlib"),
                "compressLevel": request.form.get("backupCompressLevel", "5"),
            },
            "_INSTALL_FLOW": {
                "cleanup": bool_value("flowCleanup"),
                "prepare": bool_value("flowPrepare"),
                "preinstall": bool_value("flowPreinstall"),
                "install": bool_value("flowInstall"),
                "postinstall": bool_value("flowPostinstall"),
                "postcheck": bool_value("flowPostcheck"),
                "standardParams": bool_value("postStandardParams"),
                "statsDir": bool_value("postStatsDir"),
                "oswatch": bool_value("postOswatch"),
                "vbtool": bool_value("postVbtool"),
                "logCleanup": bool_value("postLogCleanup"),
                "systemd": bool_value("postSystemd"),
                "vbadmin": bool_value("postVbadmin"),
                "backup": bool_value("flowBackup"),
                "osPatches": form_list("osPatches"),
                "strictDeps": bool_value("strictDeps"),
            },
        }
    )

    # Auto-derive PKG_ECOSYSTEM from connected machines
    ecosystems = [m.get("pkgEcosystem", "") for m in machines if m.get("pkgEcosystem")]
    if ecosystems:
        config["PKG_ECOSYSTEM"] = ecosystems[0]

    upload_map = {
        "dbPackage": "PACKAGE_NORMAL",
        "hasPackage": "PACKAGE_HAS",
        "licenseFile": "LICENSE_FILE",
        "yumRepo": "YUM_REPO",
        "oswatchPackage": "PACKAGE_OSWBB",
        "vbToolPackage": "PACKAGE_VB_TOOL",
        # v3.0.1（T3）：precheckScript 上传键移除——装后检查改内嵌 vcheck 二进制
    }
    for field, config_key in upload_map.items():
        if save_uploads:
            path = save_upload(field) or package_path_from_saved_name(field)
        else:
            path = package_path_from_upload(field) or package_path_from_saved_name(field)
        # v2.0.13（12-08 用户实锤）：license 的记忆名兜底必须文件真实在场才引用。
        # 隐藏域 licenseFileName 记着上次会话的选择（浏览器 file input 不回传
        # 已选文件，draft 只恢复名字）——本次没传文件时凭名字拼 packages/<名>
        # 是死路径，安装报"本地许可证文件不存在: packages/xxx"别扭且误导
        # （用户以为要失败，实际走临时许可）。安装包字段不做此收紧：其记忆名
        # 另有 GUC 自动匹配按文件名解析版本号的用途（解析名字不读文件）。
        if (path and config_key == "LICENSE_FILE"
                and not os.path.exists(os.path.join(BASE_DIR, path))):
            path = ""
        if path:
            config[config_key] = path

    # v3.0.1（T4）：标准化参数脚本上传——优先级 上传件 > guc_match auto > 内置默认。
    # 校验失败不落盘，经 _GUC_UPLOAD_ERROR 由 /api/install 拦截返回 400；
    # 成功则 GUC_CONF 指向 config/uploads/<ts>_<原名>.sh（节点端走既有 bash -n
    # 门禁 + B1 动态哨兵复核），并在配置留 sha256 指纹供追溯。
    if save_uploads:
        guc_up_path, guc_up_err, guc_up_sha = save_guc_upload()
        if guc_up_err:
            config["_GUC_UPLOAD_ERROR"] = guc_up_err
        elif guc_up_path:
            config["GUC_CONF"] = guc_up_path
            config["_GUC_UPLOAD_INFO"] = (
                f"已启用上传的标准化参数脚本 {guc_up_path}"
                f"（sha256: {guc_up_sha[:16]}…，覆盖自动匹配与内置脚本）"
            )

    # 安装包已在目标机器上（scp 慢场景免上传）：远端路径覆盖本地包配置，
    # 安装阶段跳过 SFTP，改为在目标机 cp + 解压
    if bool_value("packagesOnTarget"):
        remote_normal = request.form.get("remoteDbPackage", "").strip()
        remote_has = request.form.get("remoteHasPackage", "").strip()
        if remote_normal:
            config["REMOTE_PACKAGES"] = True
            config["REMOTE_PACKAGE_NORMAL"] = remote_normal
            config["PACKAGE_NORMAL"] = remote_normal
        if remote_has:
            config["REMOTE_PACKAGE_HAS"] = remote_has
            config["PACKAGE_HAS"] = remote_has

    # v2.0.12：数据库包 × HAS 包已知雷配对警示（backlog #3，2026-10-22 实测
    # 32736+7182 DN crash-loop）。存入配置，任务启动时推送醒目告警到任务日志。
    from utils.combo_warnings import combo_warnings
    _combo_warn = combo_warnings(
        config.get("PACKAGE_NORMAL", ""), config.get("PACKAGE_HAS", ""))
    if _combo_warn:
        config["_KNOWN_COMBO_WARNINGS"] = _combo_warn

    # 标准化脚本自动匹配（2026-09-17）：gucConf 为 auto/空 时按安装包版本+模式选。
    # 2.2.19 按 build 阈值（<=29407=PSU0~4=308 系，>29407=309 系）；
    # 2cm2dn 模式优先专属变体（2215/309）。见 utils/guc_match.py。
    guc_selected = str(config.get("GUC_CONF", "")).strip()
    if guc_selected in ("", "auto"):
        import os as _os
        from utils.guc_match import match_guc_script, describe_match
        pkg_name = _os.path.basename(str(config.get("PACKAGE_NORMAL", "") or ""))
        matched = match_guc_script(pkg_name, mode)
        if matched:
            config["GUC_CONF"] = matched
            config["_GUC_AUTO_MATCHED"] = describe_match(pkg_name)
        else:
            config["GUC_CONF"] = base.get("GUC_CONF", "config/vb_guc_conf.sh")

    return config


def enqueue(job_id, message):
    with jobs_lock:
        job = jobs.get(job_id)
    if job:
        job["queue"].put(message)


def run_install_job(job_id, config, skip_flags):
    # 排队等待并发槽位
    enqueue(job_id, "[WebUI] 排队等待中（前面可能有任务）...\n")
    with jobs_lock:
        jobs[job_id]["status"] = "queued"
    concurrency_semaphore.acquire()
    try:
        enqueue(job_id, "[WebUI] 获得并发槽位，开始执行...\n")
        with jobs_lock:
            jobs[job_id]["status"] = "running"

        # v2.0.12：已知雷配对醒目告警（32736+7182 crash-loop 等），置顶任务日志
        for _warn in config.get("_KNOWN_COMBO_WARNINGS", []) or []:
            enqueue(job_id, f"\n[WebUI] ⚠⚠⚠ 已知风险配对警示 ⚠⚠⚠\n{_warn}\n\n")

        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        config_file = RUNTIME_DIR / f"{job_id}.json"
        with open(config_file, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)

        port = int(config.get("SSH_PORT") or 22)
        ssh_ports = config.get("SSH_PORTS", [])
        host = config.get("CLUSTER_IP", [""])[0] if config.get("CLUSTER_IP") else ""
        # v2.0.11：--password 是 SSH 登录密码（随登录用户名走），不是节点 root
        # 密码（ROOT_PASSWORD 仅供 gs_preinstall 集群互信应答）
        login_pw = config.get("SSH_LOGIN_PASSWORD", "")
        password = login_pw[0] if isinstance(login_pw, list) else login_pw
        # 入口自动探测：Windows 编译包（exe 同目录有 main.exe）直接跑 exe；
        # 源码/Linux 包用解释器跑 main.py。此前 build-windows.ps1 会就地 patch
        # 本文件为 main.exe 硬编码（v2.0.2 一次构建中断 patch 未还原被 commit，
        # 导致 2.0.2~2.0.9 Linux 包 WebUI 全部启动 main.exe 失败）。
        main_entry = BASE_DIR / "main.exe"
        if main_entry.exists():
            cmd = [str(main_entry)]
        else:
            cmd = [sys.executable, "-u", str(BASE_DIR / "main.py")]
        cmd += [
            "--config",
            str(config_file),
            "--mode",
            config.get("MODE", "1dn"),
            "--port",
            str(port),
            "--user",
            config.get("SSH_USER", "root"),
            "--password",
            password,
        ]

        if host:
            cmd.extend(["--host", host])
        cmd.extend(skip_flags)

        enqueue(job_id, f"[WebUI] 已生成运行配置: {config_file}\n")

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"

        try:
            process = subprocess.Popen(
                cmd,
                cwd=str(BASE_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
            )
            with jobs_lock:
                jobs[job_id]["process"] = process

            for line in process.stdout:
                if line.startswith("__LOG_ARCHIVE__:"):
                    archive_path = line[len("__LOG_ARCHIVE__:"):].strip()
                    with jobs_lock:
                        jobs[job_id]["log_archive"] = archive_path
                    enqueue(job_id, "\n[WebUI] 安装日志已归档，失败时可下载\n")
                    continue
                if line.startswith("__INSTALL_REPORT__:"):
                    # v2.0.13：main 侧生成的 HTML 安装报告（成功/失败均生成）
                    report_path = line[len("__INSTALL_REPORT__:"):].strip()
                    with jobs_lock:
                        jobs[job_id]["install_report"] = report_path
                    enqueue(job_id, "\n[WebUI] 安装报告已生成，任务结束后可下载\n")
                    continue
                enqueue(job_id, line)

            code = process.wait()
            with jobs_lock:
                jobs[job_id]["status"] = "success" if code == 0 else "failed"
                jobs[job_id]["exit_code"] = code
            enqueue(job_id, f"\n[WebUI] 任务结束，退出码: {code}\n")
        except Exception as exc:
            with jobs_lock:
                jobs[job_id]["status"] = "failed"
                jobs[job_id]["exit_code"] = -1
            enqueue(job_id, f"\n[WebUI] 任务异常: {exc}\n")
        finally:
            enqueue(job_id, "__JOB_DONE__")
    finally:
        concurrency_semaphore.release()


@app.route("/")
def index():
    version_file = BASE_DIR / ".version"
    version_text = ""
    if version_file.exists():
        version_text = version_file.read_text(encoding="utf-8").strip()
    return render_template("index.html", base_config=load_base_config(), version_text=version_text)


@app.route("/api/connect", methods=["POST"])
def api_connect():
    data = request.get_json(force=True)
    ssh = SSHExecutor(
        host=data.get("ip", ""),
        port=int(data.get("port") or 22),
        username=data.get("user") or data.get("sshUser") or "root",
        password=data.get("rootPassword", ""),
        timeout=8,
    )

    if not ssh.connect():
        return jsonify({"ok": False, "message": "SSH 连接失败"}), 400

    try:
        hostname, _, _ = ssh.execute("hostname")
        os_info, _, _ = ssh.execute(
            "if [ -f /etc/os-release ]; then . /etc/os-release; echo \"$PRETTY_NAME\"; else uname -s; fi"
        )
        kernel, _, _ = ssh.execute("uname -r")
        pkg, _, _ = ssh.execute("command -v yum >/dev/null 2>&1 && echo yum || (command -v dnf >/dev/null 2>&1 && echo yum || echo other)")
        ecosystem, _, _ = ssh.execute(
            "command -v apt-get >/dev/null 2>&1 && echo deb "
            "|| (command -v yum >/dev/null 2>&1 && echo rpm "
            "|| (command -v dnf >/dev/null 2>&1 && echo rpm || echo other))"
        )
        resources = get_host_resources(ssh)
        return jsonify(
            {
                "ok": True,
                "hostname": hostname.strip(),
                "os": os_info.strip() or "Linux",
                "version": kernel.strip(),
                "packageManager": pkg.strip(),
                "pkgEcosystem": ecosystem.strip(),
                **resources,
            }
        )
    finally:
        ssh.disconnect()


@app.route("/api/os-patches", methods=["POST"])
def api_os_patches():
    data = request.get_json(force=True)
    os_name = data.get("os", "").lower()
    patches = []
    for key, classes in OS_PATCHES.items():
        if key in os_name:
            for cls in classes:
                patches.append({
                    "id": cls.__name__,
                    "name": cls.METADATA.get("name", ""),
                    "description": cls.METADATA.get("description", ""),
                })
    return jsonify({"ok": True, "patches": patches})


@app.route("/api/guc-scripts")
def api_guc_scripts():
    config_dir = BASE_DIR / "config"
    scripts = sorted(str(p.relative_to(BASE_DIR)).replace("\\", "/") for p in config_dir.glob("*.sh"))
    # v3.0.1（T4）：历史上传件也入列表（config/uploads/ 在 config/ 下，路径校验放行）
    uploads_dir = BASE_DIR / "config" / "uploads"
    if uploads_dir.is_dir():
        scripts += sorted(
            str(p.relative_to(BASE_DIR)).replace("\\", "/") for p in uploads_dir.glob("*.sh")
        )
    # v3.0.1（T5）：内置脚本更新时间标注（guc_builtin_meta.json；文件被改动
    # 而未更新 meta 时标注失效并提示，防止"新时间戳盖旧内容"误导用户）
    meta_view = {}
    meta_path = BASE_DIR / "config" / "guc_builtin_meta.json"
    if meta_path.exists():
        try:
            import hashlib
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            for key, entry in raw.items():
                abs_file = BASE_DIR / entry.get("file", "")
                current = ""
                if abs_file.is_file():
                    content = abs_file.read_bytes()
                    if content.startswith(b"\xef\xbb\xbf"):
                        content = content[3:]
                    current = hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest()
                meta_view[key] = {
                    "synced_at": entry.get("synced_at", ""),
                    "source": entry.get("source", ""),
                    "stale": bool(current) and current != entry.get("sha256"),
                }
        except (ValueError, OSError):
            meta_view = {}
    return jsonify({"ok": True, "scripts": scripts, "meta": meta_view})


from utils.guc_parser import parse_script_full, render_full_script


@app.route("/api/guc-editor")
def api_guc_editor_get():
    script = request.args.get("script", "").strip()
    # 路径校验：必须 config/*.sh，防穿越
    if not script or ".." in script or not script.startswith("config/") or not script.endswith(".sh"):
        return jsonify({"ok": False, "message": "非法脚本路径"}), 400
    abs_path = BASE_DIR / script
    if not abs_path.exists():
        return jsonify({"ok": False, "message": "脚本不存在: {}".format(script)}), 404
    text = abs_path.read_text(encoding="utf-8")
    doc = parse_script_full(text)
    # 按 group 聚合 cmd 行
    groups_map = {}
    order = []
    for ln in doc:
        if ln["type"] != "cmd":
            continue
        g = ln["group"] or "未分组"
        if g not in groups_map:
            groups_map[g] = []
            order.append(g)
        groups_map[g].append({
            "key": ln["key"], "value": ln["value"], "is_hba": ln["is_hba"],
        })
    groups = [{"name": g, "items": groups_map[g]} for g in order]
    return jsonify({"ok": True, "base": script, "groups": groups})


import re

_NAME_RE = re.compile(r"^[a-zA-Z0-9_]+$")


@app.route("/api/guc-editor/save", methods=["POST"])
def api_guc_editor_save():
    payload = request.get_json(silent=True) or {}
    base_script = (payload.get("base_script") or "").strip()
    new_name = (payload.get("new_name") or "").strip()
    items = payload.get("items") or []

    if (not base_script or ".." in base_script
            or not base_script.startswith("config/")
            or not base_script.endswith(".sh")):
        return jsonify({"ok": False, "message": "非法基础脚本路径"}), 400
    if not _NAME_RE.match(new_name):
        return jsonify({"ok": False, "message": "新脚本名只能含字母数字下划线"}), 400

    base_abs = BASE_DIR / base_script
    if not base_abs.exists():
        return jsonify({"ok": False, "message": "基础脚本不存在"}), 404

    doc = parse_script_full(base_abs.read_text(encoding="utf-8"))
    # v2.0.11：items 分两类——已有参数按 key 覆盖；is_new=1 的为新增参数，
    # 校验后按所属分组插入到该组最后一条命令之后。
    overrides = {}
    new_items = []
    for it in items:
        if it.get("is_new"):
            new_items.append(it)
        elif it.get("is_hba"):
            overrides[("__hba__", "pg_hba")] = it.get("value", "")
        else:
            overrides[("__kv__", it["key"])] = it.get("value", "")
    for ln in doc:
        if ln["type"] != "cmd":
            continue
        if ln["is_hba"]:
            new_val = overrides.get(("__hba__", "pg_hba"))
            if new_val is not None:
                ln["value"] = new_val
        else:
            new_val = overrides.get(("__kv__", ln["key"]))
            if new_val is not None:
                ln["value"] = new_val

    # 新增参数：校验 + 定位插入
    if new_items:
        _guc_name_re = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9_.]*$")
        for ni in new_items:
            key = (ni.get("key") or "").strip()
            value = (ni.get("value") or "").strip()
            if not key or not _guc_name_re.match(key):
                return jsonify({"ok": False, "message": "新增参数名非法: {!r}（仅字母数字下划线和点）".format(key)}), 400
            if '"' in value or "`" in value or "$(" in value:
                return jsonify({"ok": False, "message": "新增参数值含非法字符（引号/反引号/$()）: {}".format(key)}), 400
            dup = any(ln["type"] == "cmd" and not ln["is_hba"] and ln["key"] == key for ln in doc)
            if dup:
                return jsonify({"ok": False, "message": "参数已存在于基础脚本: {}（请直接修改原行）".format(key)}), 400

        # 逐个插入：每次现场查找该组最后一条 cmd（doc 已插入行会导致索引
        # 漂移，预计算的索引不可靠；doc 为小列表，现场扫描无性能顾虑）
        for ni in new_items:
            key = ni["key"].strip()
            value = ni["value"].strip()
            group = ni.get("group") or ""
            insert_after = None
            template = None
            for idx, ln in enumerate(doc):
                if ln["type"] == "cmd" and ln["group"] == group:
                    insert_after = idx
                    template = ln
            if template is None:
                # 组内无命令：模板取全脚本第一条 vb_guc -c 命令；位置=组函数头之后
                for ln in doc:
                    if ln["type"] == "cmd" and not ln["is_hba"]:
                        template = ln
                        break
                if insert_after is None:
                    for idx, ln in enumerate(doc):
                        if ln["type"] == "context":
                            fm = re.match(r"^function\s+(\w+)\s*\(\)\s*\{", ln["text"].strip())
                            if fm and fm.group(1) == group:
                                insert_after = idx
                                break
            if template is None:
                return jsonify({"ok": False, "message": "基础脚本无可参照的 vb_guc 命令行"}), 400
            if insert_after is None:
                # 找不到组信息：追加到最后一条命令后（或文档末尾）
                insert_after = max(
                    (idx for idx, ln in enumerate(doc) if ln["type"] == "cmd"),
                    default=len(doc) - 1,
                )
            doc.insert(insert_after + 1, {
                "type": "cmd", "group": group,
                "indent": template["indent"], "tool": template["tool"],
                "prefix": template["prefix"], "flag": "c",
                "key": key, "sep": "=", "value": value, "is_hba": False,
            })

    new_rel = "config/vb_guc_conf_{}.sh".format(new_name)
    new_abs = BASE_DIR / new_rel
    if new_abs.exists():
        return jsonify({"ok": False, "message": "脚本已存在: {}".format(new_rel)}), 409
    new_abs.write_text(render_full_script(doc), encoding="utf-8")
    return jsonify({"ok": True, "script_path": new_rel})


@app.route("/guc-editor")
def guc_editor_page():
    script = request.args.get("script", "config/vb_guc_conf.sh").strip()
    return render_template("guc_editor.html", base_script=script)


@app.route("/api/install", methods=["POST"])
def api_install():
    config = build_runtime_config()
    if not config.get("CLUSTER_IP"):
        return jsonify({"ok": False, "message": "请至少填写一台机器 IP"}), 400

    # v3.0.1（T4）：参数脚本上传校验失败 → 拒绝启动安装（文件未落盘）
    guc_upload_error = config.pop("_GUC_UPLOAD_ERROR", "")
    if guc_upload_error:
        return jsonify({"ok": False, "message": f"参数脚本上传被拒绝：{guc_upload_error}"}), 400
    guc_upload_info = config.get("_GUC_UPLOAD_INFO", "")

    # 多网卡 IP 重复校验（NAT 批量复制粘贴防呆，见 validate_multi_nic_ips 注释）
    multi_nic_errors = validate_multi_nic_ips(config.get("_WEB_NODES", []))
    if multi_nic_errors:
        return jsonify({"ok": False, "message": "；".join(multi_nic_errors)}), 400

    flow = config.get("_INSTALL_FLOW", {})
    skip_flags = []
    # v2.0.11：cleanup 默认不勾（防误删，与 WebUI checkbox 默认一致）
    if not flow.get("cleanup", False):
        skip_flags.append("--skip-cleanup")
    if not flow.get("prepare", True):
        skip_flags.append("--skip-prepare")
    if not flow.get("preinstall", True):
        skip_flags.append("--skip-preinstall")
    if not flow.get("install", True):
        skip_flags.append("--skip-install")
    if not flow.get("postinstall", True):
        skip_flags.append("--skip-postinstall")
    if not flow.get("postcheck", True):
        skip_flags.append("--skip-postcheck")

    job_id = uuid.uuid4().hex
    with jobs_lock:
        jobs[job_id] = {
            "queue": queue.Queue(),
            "status": "queued",
            "exit_code": None,
            "process": None,
            "created_at": time.time(),
            "mode": config.get("MODE", "1dn"),
            "primaryIp": (config.get("CLUSTER_IP") or [""])[0],
        }

    thread = threading.Thread(
        target=run_install_job,
        args=(job_id, config, skip_flags),
        daemon=True,
    )
    thread.start()
    resp = {"ok": True, "jobId": job_id, "logUrl": f"/logs/{job_id}"}
    if guc_upload_info:
        resp["gucUploadInfo"] = guc_upload_info
    return jsonify(resp)


@app.route("/api/jobs")
def api_list_jobs():
    """列出所有任务（按创建时间倒序），供配置页任务列表区轮询。"""
    with jobs_lock:
        items = []
        for jid, j in jobs.items():
            items.append({
                "jobId": jid,
                "status": j.get("status", ""),
                "mode": j.get("mode", ""),
                "primaryIp": j.get("primaryIp", ""),
                "createdAt": j.get("created_at", 0),
                "exitCode": j.get("exit_code"),
            })
    items.sort(key=lambda x: x["createdAt"], reverse=True)
    return jsonify({"jobs": items, "maxConcurrency": _max_concurrency})


@app.route("/api/jobs/<job_id>/stop", methods=["POST"])
def api_stop_job(job_id):
    """停止正在运行的安装任务（杀 subprocess）。

    run_install_job 的 process.wait() 会随 subprocess 被杀而返回，
    线程自然走到 finally release 信号量 + 标 failed，无需在此手动 release。
    queued 任务（阻塞在 acquire）无法停止，提示等待。
    """
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        return jsonify({"ok": False, "message": "任务不存在"}), 404
    status = job.get("status")
    if status == "queued":
        return jsonify({"ok": False, "message": "排队中的任务无法停止，请等待其开始"}), 400
    if status != "running":
        return jsonify({"ok": False, "message": "任务未在运行（当前状态: {}）".format(status)}), 400
    proc = job.get("process")
    if proc and proc.poll() is None:
        proc.kill()
        enqueue(job_id, "\n[WebUI] 任务已被用户停止\n")
        return jsonify({"ok": True, "message": "已发送停止信号"})
    return jsonify({"ok": False, "message": "进程已结束，无需停止"}), 400


@app.route("/api/jobs/<job_id>", methods=["DELETE"])
def api_delete_job(job_id):
    """删除已完成（success/failed）的任务，清理任务列表积累。

    运行中/排队中的任务不能删除（需先停止）。
    """
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify({"ok": False, "message": "任务不存在"}), 404
        if job.get("status") in ("running", "queued"):
            return jsonify({"ok": False, "message": "运行中的任务无法删除，请先停止"}), 400
        del jobs[job_id]
    return jsonify({"ok": True, "message": "已删除"})


@app.route("/api/config/download", methods=["POST"])
def api_config_download():
    config = build_runtime_config(save_uploads=False)
    content = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    return Response(
        content,
        mimetype="application/json; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename=install_config.json"
        },
    )


@app.route("/logs/<job_id>")
def logs(job_id):
    return render_template("logs.html", job_id=job_id)


@app.route("/api/jobs/<job_id>/events")
def job_events(job_id):
    @stream_with_context
    def generate():
        with jobs_lock:
            job = jobs.get(job_id)
        if not job:
            yield "event: error\ndata: 任务不存在\n\n"
            return

        while True:
            try:
                item = job["queue"].get(timeout=15)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue

            if item == "__JOB_DONE__":
                with jobs_lock:
                    status = jobs[job_id]["status"]
                    exit_code = jobs[job_id]["exit_code"]
                    log_archive = jobs[job_id].get("log_archive")
                    install_report = jobs[job_id].get("install_report")
                payload = {"status": status, "exitCode": exit_code}
                if log_archive:
                    payload["logArchive"] = f"/api/jobs/{job_id}/download-logs"
                if install_report:
                    payload["installReport"] = f"/api/jobs/{job_id}/download-report"
                yield f"event: done\ndata: {json.dumps(payload)}\n\n"
                break
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

    return Response(generate(), mimetype="text/event-stream")


@app.route("/api/jobs/<job_id>/download-logs")
def download_logs(job_id):
    from flask import send_file
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or not job.get("log_archive"):
        return "日志文件不存在", 404
    path = job["log_archive"]
    if not os.path.exists(path):
        return "日志文件已清理", 404
    try:
        return send_file(
            path,
            as_attachment=True,
            download_name=os.path.basename(path),
        )
    except TypeError:
        return send_file(
            path,
            as_attachment=True,
            attachment_filename=os.path.basename(path),
        )


@app.route("/api/jobs/<job_id>/download-report")
def download_report(job_id):
    """v2.0.13：下载本次任务的 HTML 安装报告（main 侧生成，__INSTALL_REPORT__ 协议回传路径）"""
    from flask import send_file
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or not job.get("install_report"):
        return "安装报告不存在", 404
    path = job["install_report"]
    if not os.path.exists(path):
        return "安装报告文件已清理", 404
    try:
        return send_file(
            path,
            as_attachment=True,
            download_name=os.path.basename(path),
        )
    except TypeError:
        return send_file(
            path,
            as_attachment=True,
            attachment_filename=os.path.basename(path),
        )


@app.route("/api/whats-new")
def whats_new():
    """v2.0.13：WebUI 更新公告。config/whats_new.json 由发版时维护，
    前端拉取后与 localStorage 记录的已读版本比对，版本更新则弹窗展示；
    用户勾选「下次不再显示」关闭时才写入已读标记。"""
    path = BASE_DIR / "config" / "whats_new.json"
    if not path.exists():
        return jsonify({"version": "", "date": "", "items": []})
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return jsonify({"version": "", "date": "", "items": []})
    if not isinstance(data, dict):
        return jsonify({"version": "", "date": "", "items": []})
    data.setdefault("version", "")
    data.setdefault("date", "")
    data.setdefault("items", [])
    return jsonify(data)


def parse_changelog():
    """解析项目根目录 CHANGELOG 文件，返回版本列表"""
    changelog_path = BASE_DIR / "CHANGELOG"
    if not changelog_path.exists():
        return []

    versions = []
    current = None
    with open(changelog_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("## "):
                current = {
                    "version": line[3:].strip(),
                    "date": "",
                    "items": [],
                }
                versions.append(current)
            elif current and line.startswith("date:"):
                current["date"] = line[len("date:"):].strip()
            elif current and line.startswith("- "):
                raw = line[2:]
                # parse "- type: desc"
                colon = raw.find(":")
                if colon > 0 and colon < 12:
                    item_type = raw[:colon].strip()
                    desc = raw[colon + 1:].strip()
                else:
                    item_type = "note"
                    desc = raw
                current["items"].append({"type": item_type, "desc": desc})
    return versions


@app.route("/docs/make-yum-offline-package")
def docs_make_yum_offline_package():
    md_path = BASE_DIR / "MAKE_YUM_OFFLINE_PACKAGE.md"
    content = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
    return render_template("doc.html", title="构建离线镜像源包", content=content)


@app.route("/docs/readme")
def docs_readme():
    md_path = BASE_DIR / "README.md"
    content = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
    return render_template("doc.html", title="使用说明", content=content)


@app.route("/changelog")
def changelog():
    return render_template("changelog.html")


@app.route("/api/changelog")
def api_changelog():
    return jsonify({"ok": True, "versions": parse_changelog()})


def _port_occupant_pid(port):
    """netstat 定位监听指定端口的 PID（找不到返回 None）。

    netstat -ano 在 Windows/Linux 都可用；只认 LISTENING 行的本地地址尾部
    端口（IPv4 0.0.0.0:5000 与 IPv6 [::]:5000 都匹配）。
    """
    try:
        out = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True, timeout=10
        ).stdout or ""
    except (OSError, subprocess.TimeoutExpired):
        return None
    tail = f":{port}"
    for line in out.splitlines():
        parts = line.split()
        if (len(parts) >= 5 and parts[0] in ("TCP", "TCP6")
                and parts[3].upper() == "LISTENING" and parts[1].endswith(tail)):
            return parts[4]
    return None


def _preflight_port_check(port):
    """v3.0.1（T7，B8 遗留）：启动前端口占用自检。

    先 socket 连 127.0.0.1:port——能连通=已有进程在听（无论是不是另一个
    WebUI）；再 GET / 识别占用者形态、netstat 定位 PID。返回
    (occupied, detail)：occupied=False 时 detail=""。
    """
    import socket as _socket
    probe = _socket.socket()
    probe.settimeout(1.0)
    try:
        probe.connect(("127.0.0.1", port))
    except OSError:
        return False, ""
    finally:
        probe.close()

    detail = ""
    try:
        from urllib.request import urlopen
        with urlopen(f"http://127.0.0.1:{port}/", timeout=2) as resp:
            detail = f"GET / 返回 {resp.status}"
    except Exception:
        detail = "GET / 无 HTTP 响应（非 Web 服务占用）"
    pid = _port_occupant_pid(port)
    pid_hint = f"PID {pid}" if pid else "netstat 未定位到 PID（可手动 netstat -ano | grep :%d）" % port
    return True, f"{detail}，占用者 {pid_hint}"


if __name__ == "__main__":
    port = int(os.environ.get("WEBUI_PORT", "5000"))
    # v3.0.1（T7，B8 遗留）：端口被占时给出"谁占的+怎么换"，取代 werkzeug
    # 裸 OSError（WinError 10048 用户无从下手）。
    occupied, occ_detail = _preflight_port_check(port)
    if occupied:
        print(f"[错误] 端口 {port} 已被占用（{occ_detail}），WebUI 启动中止。\n"
              f"       请结束占用进程，或设置环境变量 WEBUI_PORT 换端口后重启。",
              file=sys.stderr)
        sys.exit(1)
    # v2.0.11：Windows（web_app.exe 双击形态）启动后自动弹出浏览器；
    # Linux 端不触发（headless 服务器无浏览器可开）。运行时平台判断，
    # 不走 build 脚本 patch 源码的方式（v2.0.9 教训：就地 patch 中断会污染源码树）。
    if platform.system() == "Windows":
        import webbrowser as _webbrowser
        _url = f"http://127.0.0.1:{port}"
        threading.Timer(1.5, lambda: _webbrowser.open(_url)).start()
        print(f"[提示] 浏览器将自动打开 {_url}（未弹出可手动访问）")
    app.run(host="0.0.0.0", port=port, threaded=True)
