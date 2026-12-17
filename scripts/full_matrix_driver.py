#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.0.1 完整安装测试矩阵驱动（14 场景 × 两段制，2026-12-16 设计制备）。

派生自 v2.0.13 的 install_matrix_driver.py（multipart 提交→轮询终态→逐节点
验收→统一报告的骨架原样保留），按《测试计划_完整安装测试.md》扩展：

  场景 F01~F12 + F07a/F07b + H1/H2：
    - 4 版本（2215/2219/308/309）× 3 模式（1dn/1cm1dn/3cm2dn）全覆盖
    - 每场景两段：净机全新安装 + 检查 → 覆盖安装（不清场）+ 检查
    - license/WDR/AWR/上传参数脚本 四开关均匀铺开
    - F01/H1 用 group≠user（B11 组名动态探测真路径）
    - H1 = 308×HAS3.6_7182 匹配 BUG 端到端复测；H2 = 308×3.6.2 附加配对
    - 308/309 主配 HAS 3.6.3（12-16 用户钦定）；2219 配 3.6.2；2215 配 3.2.2

  探针（每段安装 success 后自动跑）：
    A. vcheck 报告核验（logs/vcheck_<host>_<ts>.html 在且新）
    B. vb_install_check.sh 逐节点（集群两 DN 都跑）
    C. 密码三验（OS paramiko 正/错 + DB vsql 正/错 + vbadmin）
    D. 分族参数独立复核（不信任产品自检，独立解析 conf 末行生效值）
    E. WDR 与表单双向对齐
    F. 上传件落盘 LF 归一（上传场景）

用法:
  python full_matrix_driver.py --probe=phase0            # 离线复验（不碰机器）
  python full_matrix_driver.py --probe=clean             # 轮首三机全清+基准快照
  python full_matrix_driver.py --probe=upload-negative   # 上传闸门负向四连（不装机）
  python full_matrix_driver.py --round=R1                # 全矩阵（先起 web_app:5001）
  python full_matrix_driver.py --round=R1 --only=F01,F04 # 断点续跑
  python full_matrix_driver.py --round=R1 --skip-interclean  # 调试：场景间不清场

前置: python web_app.py（源码形态，默认端口 5000）已启动。
报告: <BASE>/logs/full_matrix_report_<round>.md
"""
import glob
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

import paramiko

BASE = r"D:\项目\VB安装工具\Projects\auto-install-python-3.0"
PKG_DIR = r"D:\项目\VB安装工具\安装包"
CHECK_SH = os.path.join(BASE, "scripts", "vb_install_check.sh")
GUC_UPLOAD_DIR = os.path.join(BASE, "config", "uploads")
# R3 时用 VB_WEB_HOST 指向 Linux 跳板上的包形态 WebUI（源码轮默认本机:5000，
# 与 web_app.py 默认端口一致；服务端端口可用 WEBUI_PORT 环境变量改）
WEBHOST = os.environ.get("VB_WEB_HOST", "127.0.0.1")
WEBPORT = int(os.environ.get("VB_WEB_PORT", "5000"))

ROOT_PW = "ps19951229"
DB_PW = "Vbase@admin"
VBADMIN_PW = "Password01!"

N23, N24, N25 = "172.17.148.23", "172.17.148.24", "172.17.148.25"
ALL_NODES = [N23, N24, N25]
HOSTNAME = {N23: "vdb1", N24: "vdb2", N25: "vdb3"}

# ---------------------------------------------------------------- 包注册表
DB_PKGS = {
    "V15": "Vastbase-G100-2.2_Build15_31056-Linux-x86_64-no_mot-202603111521.tar.gz",
    "V19": "Vastbase-G100-2.2_Build19_31338-Linux-x86_64-no_mot-202603301932.tar.gz",
    "V19A": "Vastbase-G100-2.2_Build19_29407-Linux-x86_64-no_mot-202512081158.tar.gz",
    "V08": "Vastbase-G100-3.0_Build8_29407-Linux-x86_64-no_mot-202512072036.tar.gz",
    "V09": "Vastbase-G100-3.0_Build9_31338-Linux-x86_64-no_mot-202603311153.tar.gz",
}
HAS_PKGS = {
    "3.2.2": "HAS-G100-3.2.2_7228-Linux-x86_64-202603201035_release.tar.gz",
    "3.5.2": "HAS-G100-3.5.2_6866-Linux-x86_64-202510301856_release.tar.gz",
    "3.6": "HAS-G100-3.6_7182-Linux-x86_64-202601231001_release.tar.gz",
    "3.6.2": "HAS-G100-3.6.2_7410-Linux-x86_64-202606221059_release.tar.gz",
    "3.6.3": "HAS-G100-3.6.3_7582-Linux-x86_64-202609231951_release.tar.gz",
}
VBTOOL = "vb_tool_v2.5.27"
OSWATCH = "oswbb840_v4.3.tar"

LICENSE_LOCAL = next((p for p in (
    r"D:\脚本\Vastbase_G100_license",
    os.path.join(PKG_DIR, "license"),
    os.path.join(PKG_DIR, "license_20260120"),
    os.path.join(BASE, "packages", "vb_license.lic"),
) if os.path.isfile(p)), "")


def _remote_db(key):
    return "/data/soft/" + DB_PKGS[key]


def _remote_has(key):
    return "/data/soft/" + HAS_PKGS[key]


# ---------------------------------------------------------------- 分族参数期望
# D 探针：独立解析 postgresql.conf 末行生效值比对（不信任产品自检）。
# 值统一按 _norm 后比对：去引号/去空格。
FAMILY_EXPECT = {
    "309": {"password_effect_time": "0", "session_timeout": "30min"},
    "308": {"password_effect_time": "36500", "session_timeout": "30min"},
    "2215": {"password_effect_time": "36500", "session_timeout": "30min",
             "lower_case_table_names": "1", "enable_oranumber_type": "off"},
}
ALL_MODE_EXTRA = {"wal_level": "hot_standby"}  # single/cluster 变体均含（2026-12-16 实核）
UPLOAD_SENTINEL = ("session_timeout", "31min")  # 上传件哨兵：31min 标记优先级

# ---------------------------------------------------------------- 场景表
def _sc(name, title, ips, mode, user, family, pkg, port, data_dir,
        has=None, wdr="0", awr="0", license_on=False, upload=None,
        grp=None, stats="1", wait=900):
    cm = {"cmPort": "15000"} if mode == "1cm1dn" else (
        {"cmPort": "16300"} if mode == "3cm2dn" else {})
    return dict(
        name=name, title=title, ips=ips, mode=mode, user=user,
        group=grp or user, family=family, pkg=pkg, port=str(port),
        cm=cm, dataDir=data_dir,
        soft="/data/soft" if data_dir == "/data" else "/home/%s/soft" % user,
        backup="/backup" if data_dir == "/data" else "/home/%s/backup" % user,
        has=has, wdr=wdr, awr=awr,
        license=LICENSE_LOCAL if license_on else "",
        upload=upload, stats=stats, wait=wait,
        # 检查节点=DN 落位节点：1dn/1cm1dn 只有主节点有 DB（1cm1dn 的 CM-only
        # 节点不建安装用户、无 DB 组件——R1-F02 实锤）；3cm2dn = 前两台双 DN
        checks=[(ips[0], user)] if mode != "3cm2dn" else [(ip, user) for ip in ips[:2]],
    )


D1, D2, D3 = "/data1", "/data", "/data"
SCENARIOS = [
    _sc("F01", "V09 1dn | 无lic | 组≠用户(B11) | 无stats", [N23], "1dn",
        "v09", "309", "V09", 15432, D1, grp="vbgrp", stats="0", wait=900),
    _sc("F02", "V09 1cm1dn | 有lic | WDR | 上传309副本(31min) | HAS3.6.3",
        [N23, N24], "1cm1dn", "v09", "309", "V09", 5432, D2,
        has="3.6.3", wdr="1", license_on=True,
        upload="config/vb_guc_conf_309_cluster.sh", wait=1200),
    _sc("F03", "V09 3cm2dn | 无lic | AWR | HAS3.6.3", ALL_NODES, "3cm2dn",
        "v09", "309", "V09", 16200, D3, has="3.6.3", awr="1", wait=2400),
    _sc("F04", "V08 1dn | 有lic | AWR", [N23], "1dn",
        "v08", "308", "V08", 15432, D1, license_on=True, awr="1", wait=900),
    _sc("F05", "V08 1cm1dn | 无lic | WDR | HAS3.6.3", [N23, N24], "1cm1dn",
        "v08", "308", "V08", 5432, D2, has="3.6.3", wdr="1", wait=1200),
    _sc("F06", "V08 3cm2dn | 有lic | HAS3.6.3", ALL_NODES, "3cm2dn",
        "v08", "308", "V08", 16200, D3, has="3.6.3", license_on=True, wait=2400),
    _sc("F07a", "V19A 1dn | 2219_29407→308系参数 PSU映射a", [N23], "1dn",
        "v19a", "308", "V19A", 15432, D1, wait=900),
    _sc("F07b", "V19 1dn | 2219_31338→309系参数 PSU映射b", [N23], "1dn",
        "v19b", "309", "V19", 15432, D1, wait=900),
    _sc("F08", "V19 1cm1dn | 有lic | WDR | HAS3.6.2", [N23, N24], "1cm1dn",
        "v19", "309", "V19", 5432, D2, has="3.6.2", wdr="1",
        license_on=True, wait=1200),
    _sc("F09", "V19 3cm2dn | 无lic | AWR | HAS3.6.2", ALL_NODES, "3cm2dn",
        "v19", "309", "V19", 16200, D3, has="3.6.2", awr="1", wait=2400),
    _sc("F10", "V15 1dn | 有lic | 2215直编族", [N23], "1dn",
        "v15", "2215", "V15", 15432, D1, license_on=True, wait=900),
    _sc("F11", "V15 1cm1dn | 无lic | WDR | HAS3.2.2", [N23, N24], "1cm1dn",
        "v15", "2215", "V15", 5432, D2, has="3.2.2", wdr="1", wait=1200),
    _sc("F12", "V15 3cm2dn | 有lic | AWR | 上传2215副本(31min) | HAS3.2.2",
        ALL_NODES, "3cm2dn", "v15", "2215", "V15", 16200, D3,
        has="3.2.2", awr="1", license_on=True,
        upload="config/vb_guc_conf_2215_cluster.sh", wait=2400),
    _sc("H1", "V08 1cm1dn | HAS3.6_7182 两段式匹配BUG复测 | 组≠用户(B11)",
        [N23, N24], "1cm1dn", "vh1", "308", "V08", 5432, D2,
        has="3.6", grp="vbgrp", wait=1200),
    _sc("H2", "V08 1cm1dn | HAS3.6.2 附加配对", [N23, N24], "1cm1dn",
        "vh2", "308", "V08", 5432, D2, has="3.6.2", wait=1200),
]

# ---------------------------------------------------------------- 基础设施（承自旧驱动）
def log(msg):
    print(time.strftime("[%H:%M:%S] ") + str(msg), flush=True)


def ssh_run(ip, cmd, timeout=180):
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(ip, 22, "root", ROOT_PW, timeout=20)
    try:
        _, out, err = cli.exec_command(cmd, timeout=timeout)
        # T12（R2 实锤）：exec_command 的 timeout 只约束读，不管退出状态——
        # 远端命令不退出时 recv_exit_status 永久挂（R2-F10 曾挂 6.5h，
        # py-spy 栈=recv_exit_status←probe_db_password）。必须先 wait 退出事件。
        if not out.channel.status_event.wait(timeout):
            out.channel.close()
            raise TimeoutError("ssh_run %s 远端命令 %ds 未退出: %.100s"
                               % (ip, timeout, cmd))
        rc = out.channel.recv_exit_status()
        return rc, out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")
    finally:
        cli.close()


def ssh_put(ip, local, remote):
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(ip, 22, "root", ROOT_PW, timeout=20)
    try:
        sftp = cli.open_sftp()
        sftp.put(local, remote)
        return True
    finally:
        cli.close()


def http_json(path):
    with urllib.request.urlopen("http://%s:%d%s" % (WEBHOST, WEBPORT, path), timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def submit(fields, license_attach=None, guc_upload=None):
    """multipart 提交 /api/install。guc_upload=(filename, bytes) 走 T4 上传口。"""
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                      % (boundary, k, v)).encode())
    if license_attach:
        with open(license_attach, "rb") as fh:
            lic = fh.read()
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"licenseFile\"; "
                      "filename=\"license\"\r\nContent-Type: application/octet-stream\r\n\r\n"
                      % boundary).encode() + lic + b"\r\n")
    if guc_upload:
        fname, data = guc_upload
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"gucScriptUpload\"; "
                      "filename=\"%s\"\r\nContent-Type: application/x-sh\r\n\r\n"
                      % (boundary, fname)).encode() + data + b"\r\n")
    parts.append(("--%s--\r\n" % boundary).encode())
    body = b"".join(parts)
    req = urllib.request.Request(
        "http://%s:%d/api/install" % (WEBHOST, WEBPORT), data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
    try:
        r = urllib.request.urlopen(req, timeout=180)
        code, text = r.code, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        code, text = e.code, e.read().decode("utf-8", "replace")
    if code != 200:
        return None, "HTTP %s: %s" % (code, text[:300]), {}
    data = json.loads(text)
    return data.get("jobId"), None, data


def wait_job(job_id, limit):
    t0 = time.time()
    last = ""
    while time.time() - t0 < limit:
        try:
            jobs = http_json("/api/jobs")["jobs"]
        except Exception as e:
            log("  poll err: %s" % e)
            time.sleep(15)
            continue
        j = next((x for x in jobs if x["jobId"] == job_id), None)
        if j:
            st = j["status"]
            if st != last:
                log("  job %s (%.0fs)" % (st, time.time() - t0))
                last = st
            if st in ("success", "failed", "stopped", "error"):
                return j
        time.sleep(15)
    return {"status": "timeout", "exitCode": None}


def run_check(ip, user, extra=""):
    rc, out, err = ssh_run(
        ip, "bash /tmp/vb_install_check.sh %s %s 2>&1; echo RC=$?" % (user, extra), timeout=300)
    lines = out.splitlines()
    rc_line = [l for l in lines if l.startswith("RC=")]
    counts = {k: sum("[%s]" % k in l for l in lines) for k in ("PASS", "FAIL", "WARN", "SKIP")}
    issues = [l.strip() for l in lines if "[FAIL]" in l or "[WARN]" in l]
    return {"counts": counts, "issues": issues, "rc": rc_line[0] if rc_line else "",
            "raw": out}


def log_tail(n=50):
    p = os.path.join(BASE, "logs", "install.log")
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except OSError:
        return "(install.log 不可读)"


def machine_entries(sc):
    return json.dumps([
        {"ip": ip, "port": "22", "user": "root", "rootPassword": ROOT_PW,
         "hostname": HOSTNAME[ip], "changeHostname": 1 if len(sc["ips"]) > 1 else 0}
        for ip in sc["ips"]])


def base_fields(sc):
    f = {
        "mode": sc["mode"],
        "machines": machine_entries(sc),
        "username": sc["user"],
        "groupname": sc["group"],
        "dbPassword": DB_PW,
        "vbadminPassword": VBADMIN_PW,
        "compatibility": "PostgreSQL",
        "dbPort": sc["port"],
        **sc["cm"],
        "dataDir": sc["dataDir"],
        "homeSite": "/home/%s/vasthome" % sc["user"],
        "toolSite": "/home/%s/tool" % sc["user"],
        "softSite": sc["soft"],
        "hasSite": "/home/%s/has" % sc["user"],
        "backupDir": sc["backup"],
        "gucConf": "auto",
        "localClock": "1",
        "packagesOnTarget": "1",
        "remoteDbPackage": _remote_db(sc["pkg"]),
        "oswatchPackageName": OSWATCH,
        "vbToolPackageName": VBTOOL,
        "flowCleanup": "1",
        "flowPrepare": "1", "flowPreinstall": "1", "flowInstall": "1",
        "flowPostinstall": "1", "flowPostcheck": "1",
        "postStandardParams": "1",
        "postStatsDir": sc["stats"],
        "postOswatch": "1", "postVbtool": "1", "postVbadmin": "1",
        "postLogCleanup": "1", "postSystemd": "0",
        "flowBackup": "1",
    }
    if sc["has"]:
        f["remoteHasPackage"] = _remote_has(sc["has"])
    if sc["wdr"] == "1":
        f["wdrSnapshot"] = "1"
    if sc["awr"] == "1":
        f["vbToolAwr"] = "1"
    return f


def ensure_packages(sc):
    """幂等推包：DB/HAS 从安装包目录推到主节点 /data/soft（局域网秒级）。

    ★CM 场景 softSite=/data/soft 会被产品 flowCleanup 在覆盖段末尾整目录清掉
    （R1-F03 实锤）——推包前必须 mkdir -p 重建。
    """
    primary = sc["ips"][0]
    # chmod 700：净机上产品自建的 softSite 是 700；T1 事故后 mkdir -p 重建出 755，
    # 产品对已存在目录不做权限收敛 → check 全线误红（O6 噪声）。重建即归位。
    ssh_run(primary, "mkdir -p /data/soft && chmod 700 /data/soft")
    rc, out, _ = ssh_run(primary, "test -r '%s' && echo OK || echo MISS" % _remote_db(sc["pkg"]))
    if "MISS" in out:
        log("  [pkg] 主节点缺 DB 包，重推 %s" % DB_PKGS[sc["pkg"]])
        ssh_put(primary, os.path.join(PKG_DIR, DB_PKGS[sc["pkg"]]), _remote_db(sc["pkg"]))
    if sc["has"]:
        rc, out, _ = ssh_run(primary, "test -r '%s' && echo OK || echo MISS" % _remote_has(sc["has"]))
        if "MISS" in out:
            log("  [pkg] 主节点缺 HAS 包，重推 %s" % HAS_PKGS[sc["has"]])
            ssh_put(primary, os.path.join(PKG_DIR, HAS_PKGS[sc["has"]]), _remote_has(sc["has"]))


# ---------------------------------------------------------------- 探针 C/D/E/F
def probe_os_password(ip, user, expect_pw):
    """OS 密码双向：正密码须能登，错密码须被拒。"""
    def _try(pw):
        cli = paramiko.SSHClient()
        cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            cli.connect(ip, 22, user, pw, timeout=15,
                        allow_agent=False, look_for_keys=False)
            cli.close()
            return True
        except paramiko.AuthenticationException:
            return False
        except Exception:
            return None  # 网络等异常，不计
    ok_pos, ok_neg = _try(expect_pw), _try(expect_pw + "X9")
    return ok_pos is True and ok_neg is False, (
        "正密码=%s 错密码=%s" % (ok_pos, ok_neg))


def probe_db_password(ip, user, port, account, pw, old_vsql=False):
    """DB 密码双向：su 安装用户后 vsql 走**业务 IP**（127.0.0.1 命中 initdb 默认
    trust 行，不能作为密码验证通道）。
    T7（R1 实锤）：`echo $?` 写在 su -c 的双引号里会被外层 shell 提前展开成
    历史值恒 0——必须转义为 \\$? 让内层 login shell 在 vsql 之后展开真实 rc。
    T13（R2 实锤，.23 V15 现场三向验证）：2.2.15 老 vsql **不认 PGPASSWORD**
    （设了也弹 `Password for user ...:` 提示），且无 tty 时回落读 stdin——
    paramiko 通道不写不关 = 永久挂（R2-F10 挂 6.5h，wchan=pipe_wait 实锤）。
    老版正解 = `-W '<密码>'` 带参（实测正密码 RC=0/错密码 RC=2）；3.x 族
    vsql 认 PGPASSWORD 无提示，维持原通道。双保险：远端 timeout 20 包裹 +
    stdin </dev/null，再遇提示也 EOF 速败不挂。vsql 的 FATAL 原因落 stderr
    供报告归因（如初始用户禁远程）。"""
    vw = "vsql -W '{p}'" if old_vsql else "PGPASSWORD='{p}' vsql"
    cmd = ("timeout 20 su - {u} -c \"source ~/.Vastbase >/dev/null 2>&1; "
           "{vw} -h {ip} -p {port} -U {acct} -d postgres "
           "-tAc 'select 1' >/dev/null 2>/tmp/.pwprobe.err; "
           "RC=\\$?; tail -1 /tmp/.pwprobe.err 1>&2; echo \\$RC\" </dev/null").format(
               u=user, vw=vw, port=port, acct=account, ip=ip)

    def _rc0(pw_try):
        _, o, e = ssh_run(ip, cmd.format(p=pw_try), timeout=60)
        last = (o.strip().splitlines() or [""])[-1].strip()
        reason = (e.strip().splitlines() or [""])[-1].strip()
        return last == "0", reason
    pos, why = _rc0(pw)
    neg_acc, _ = _rc0(pw + "X9")   # neg_acc=错密码被接受（True 才是坏事）
    return pos and not neg_acc, "正=%s 错被拒=%s%s" % (
        pos, not neg_acc, "（%s）" % why if why else "")


def probe_passwords(sc, rep):
    """密码三验：OS + DB用户 + vbadmin（每检查节点各跑）。"""
    all_ok = True
    for ip, user in sc["checks"]:
        ok, d = probe_os_password(ip, user, DB_PW)
        all_ok &= ok
        rep.write("    - 密码OS[%s]: %s (%s)\n" % (ip, "PASS" if ok else "FAIL", d))
        ok, d = probe_db_password(ip, user, sc["port"], user, DB_PW,
                                  old_vsql=(sc["family"] == "2215"))
        all_ok &= ok
        rep.write("    - 密码DB[%s]: %s (%s)\n" % (ip, "PASS" if ok else "FAIL", d))
        ok, d = probe_db_password(ip, user, sc["port"], "vbadmin", VBADMIN_PW,
                                  old_vsql=(sc["family"] == "2215"))
        all_ok &= ok
        rep.write("    - 密码vbadmin[%s]: %s (%s)\n" % (ip, "PASS" if ok else "FAIL", d))
    return all_ok


_CONF_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+?)\s*(?:#.*)?$")


def _last_effective(conf_text, name):
    """PG 语义：同名多行后行覆盖前行，取最后一条非注释生效值。"""
    val = None
    for ln in conf_text.splitlines():
        m = _CONF_LINE.match(ln)
        if m and m.group(1) == name:
            val = m.group(2)
    if val is None:
        return None
    return val.strip().strip("'\"")


def probe_family_params(sc, rep, upload_active=False):
    """D 探针：独立解析两 DN 节点 postgresql.conf 末行生效值对分族期望表。

    upload_active 仅在本段真上传了哨兵脚本时为真（fresh+upload 场景）；
    覆盖段走 auto 匹配回内置默认 30min，哨兵期望随之撤销。
    """
    expects = dict(FAMILY_EXPECT[sc["family"]])
    expects.update(ALL_MODE_EXTRA)
    if upload_active:
        expects[UPLOAD_SENTINEL[0]] = UPLOAD_SENTINEL[1]
    all_ok = True
    for ip, user in sc["checks"]:
        conf_path = "%s/vastdata/postgresql.conf" % sc["dataDir"]
        rc, out, _ = ssh_run(ip, "cat '%s'" % conf_path, timeout=60)
        if rc != 0 or not out:
            rep.write("    - 参数[%s]: FAIL（%s 不可读）\n" % (ip, conf_path))
            all_ok = False
            continue
        for name, want in expects.items():
            got = _last_effective(out, name)
            ok = got == want
            all_ok &= ok
            rep.write("    - 参数[%s] %s=%r: %s（期望 %r）\n"
                      % (ip, name, got, "PASS" if ok else "FAIL", want))
    return all_ok


def probe_wdr(sc, rep):
    """E 探针：enable_wdr_snapshot 与表单双向对齐（选了没开=FAIL，没选开了=FAIL）。"""
    want_on = sc["wdr"] == "1"
    all_ok = True
    for ip, user in sc["checks"]:
        conf_path = "%s/vastdata/postgresql.conf" % sc["dataDir"]
        rc, out, _ = ssh_run(ip, "cat '%s'" % conf_path, timeout=60)
        got = _last_effective(out or "", "enable_wdr_snapshot")
        is_on = got == "on"
        ok = is_on == want_on
        all_ok &= ok
        rep.write("    - WDR[%s]: %s（conf=%r 表单选择=%s）\n"
                  % (ip, "PASS" if ok else "FAIL", got, "开" if want_on else "关"))
    return all_ok


def probe_vcheck(sc, t_submit, rep):
    """A 探针：vcheck 报告在本段提交后拉回且非空（文件名带 host 防互踩）。"""
    all_ok = True
    for ip, user in sc["checks"]:
        cands = [p for p in glob.glob(os.path.join(
            BASE, "logs", "vcheck_%s_*.html" % ip))
            if os.path.getmtime(p) >= t_submit - 5]
        if not cands:
            rep.write("    - vcheck[%s]: FAIL（本段无报告拉回）\n" % ip)
            all_ok = False
            continue
        p = max(cands, key=os.path.getmtime)
        size = os.path.getsize(p)
        html = open(p, encoding="utf-8", errors="replace").read()
        fails = len(re.findall(r"\bFAIL\b", html))
        ok = size > 10240
        all_ok &= ok
        rep.write("    - vcheck[%s]: %s（%s, %dKB, FAIL字样%d处——人工定性）\n"
                  % (ip, "PASS" if ok else "FAIL",
                     os.path.basename(p), size // 1024, fails))
    return all_ok


def probe_upload_lf(sc, t_submit, rep):
    """F 探针：上传件落盘 CRLF→LF 归一（节点端 bash -n 不炸的保证）。"""
    cands = [p for p in glob.glob(os.path.join(GUC_UPLOAD_DIR, "*.sh"))
             if os.path.getmtime(p) >= t_submit - 5]
    if not cands:
        rep.write("    - 上传落盘: FAIL（未找到本段上传件）\n")
        return False
    p = max(cands, key=os.path.getmtime)
    data = open(p, "rb").read()
    ok = b"\r" not in data
    rep.write("    - 上传落盘LF: %s（%s, %dB）\n"
              % ("PASS" if ok else "FAIL", os.path.basename(p), len(data)))
    return ok


def make_upload_script(sc):
    """按场景族取内置脚本副本做哨兵件：30min→31min（证明上传优先级真实生效）。

    故意以 CRLF 字节上传（Windows 制备真实形态）——服务端须归一为 LF 落盘，
    probe_upload_lf 在另一端核销。
    """
    src = os.path.join(BASE, sc["upload"])
    text = open(src, encoding="utf-8", newline="").read()
    new, n = re.subn(r"(session_timeout\s*=\s*)'30min'", r"\g<1>'31min'", text)
    if n == 0:
        new, n = re.subn(r"(session_timeout\s*=\s*)30min", r"\g<1>31min", text)
    if n == 0:
        return None, 0
    data = new.replace("\r\n", "\n").replace("\n", "\r\n").encode()  # 确定性 CRLF
    return ("matrix_sentinel_%s.sh" % sc["name"], data), n


# ---------------------------------------------------------------- 场景执行
def check_extra_args(sc, ip):
    e = []
    if sc["dataDir"] != "/data":
        e += ["--data-dir", sc["dataDir"], "--backup-dir", sc["backup"],
              "--soft-site", sc["soft"]]
    if sc["mode"] == "3cm2dn":
        e += ["--peers", ",".join(x for x in sc["ips"] if x != ip)]
    return " ".join(e)


def run_segment(sc, seg, guc_upload, rep):
    """一段安装 + 全套探针。seg ∈ {fresh, overwrite}。"""
    t_submit = time.time()
    fields = base_fields(sc)
    job_id, err, resp = submit(fields, sc["license"] or None, guc_upload)
    if guc_upload and resp.get("gucUploadInfo"):
        rep.write("    - 上传回显: %s\n" % resp["gucUploadInfo"])
    if not job_id:
        rep.write("    - %s 提交失败: %s\n" % (seg, err))
        rep.flush()
        return False
    log("  %s 已提交 jobId=%s" % (seg, job_id))
    job = wait_job(job_id, sc["wait"])
    dur = time.time() - t_submit
    rep.write("  ### %s 段: status=%s exit=%s 用时=%.0fs\n"
              % (seg, job["status"], job.get("exitCode"), dur))
    log("  %s 终态: %s exit=%s (%.0fs)" % (seg, job["status"], job.get("exitCode"), dur))

    if job["status"] != "success":
        rep.write("  ~~~\n%s~~~\n" % log_tail(60))
        # B10 残留清单自动产出核验（失败现场的第一手排障资产）
        cands = sorted(glob.glob(os.path.join(BASE, "logs", "residue_cleanup_*.md")),
                       key=os.path.getmtime)
        if cands and os.path.getmtime(cands[-1]) >= t_submit - 5:
            rep.write("  - B10 残留清单已自动产出: %s\n" % os.path.basename(cands[-1]))
        rep.flush()
        return False

    ok_all = True
    for ip, user in sc["checks"]:
        ck = run_check(ip, user, check_extra_args(sc, ip))
        c = ck["counts"]
        rep.write("    - vb_install_check [%s]: PASS=%d FAIL=%d WARN=%d SKIP=%d %s\n"
                  % (ip, c["PASS"], c["FAIL"], c["WARN"], c["SKIP"], ck["rc"]))
        ok_all &= c["FAIL"] == 0
        for iss in ck["issues"]:
            rep.write("        - %s\n" % iss.replace("  [", "["))
    ok_all &= probe_vcheck(sc, t_submit, rep)
    ok_all &= probe_passwords(sc, rep)
    ok_all &= probe_family_params(sc, rep, upload_active=bool(guc_upload))
    ok_all &= probe_wdr(sc, rep)
    if sc["upload"] and seg == "fresh":
        ok_all &= probe_upload_lf(sc, t_submit, rep)
    rep.write("    - %s 段判读: %s\n\n" % (seg, "✅ 全过" if ok_all else "❌ 有失败项（见上）"))
    rep.flush()
    return ok_all


def _wipe_user(ip, u):
    """杀进程→等→两连 userdel→复核；pkill 与 userdel 有竞速（R1-F02 后 v09 残留
    .23 实锤），必须 sleep+重试+复核。
    T10（R2 轮首实锤）：单元路径误写 {{u}} 被 .format 转成字面 {u}——rm 删的
    是不存在文件，孤儿单元从未被代码清掉（R1 轮中 8 个孤儿全由此来）。单元路径
    用单括号 {u} 才是替换位；{{ }} 仅用于 shell 花括号组。"""
    ssh_run(ip,
            "id {u} >/dev/null 2>&1 && {{ crontab -r -u {u} 2>/dev/null; "
            "pkill -9 -u {u} 2>/dev/null; sleep 2; "
            "userdel -r {u} 2>/dev/null; sleep 1; userdel -r {u} 2>/dev/null; }}; "
            "rm -f /etc/systemd/system/set_tmpfs_owner_{u}.service; true".format(u=u),
            timeout=120)
    rc, out, _ = ssh_run(ip, "id %s" % u)
    if rc == 0:
        log("  [clean] ⚠ 用户 %s 在 %s 残留未删净（下场景按既有用户路径走）" % (u, ip))


def clean_scenario(sc):
    """场景间清场：只动本场景用户名下（跨集群保护语义）。

    ★绝不 rm -rf dataDir 本体（CM 场景 dataDir=/data 是共享根，R1-F02 后误删
    整个 /data 连坐 12 场景全灭的元凶）——只删 DATA 四件套子路径 + HOME + /backup
    三件套；/data/soft 包缓存与 /data/otherapp 哨兵永不动。
    """
    u = sc["user"]
    d = sc["dataDir"]
    rm = ["%s/vastdata" % d, "%s/vblogs" % d, "%s/tmp" % d, "%s/vastbase" % d,
          "/home/%s" % u,
          "/backup/backup", "/backup/archive_wals", "/backup/core_pattern"]
    if d == "/data1":  # 1dn 专用根可整删
        rm.append(d)
    for ip in sc["ips"]:
        _wipe_user(ip, u)
        ssh_run(ip,
                "systemctl daemon-reload 2>/dev/null; "
                "umount /stat_tmp 2>/dev/null; "
                r"sed -i '\|/stat_tmp|d' /etc/fstab 2>/dev/null; "
                "rm -rf %s; true" % " ".join(rm))
        log("  [clean] %s 已清（用户 %s）" % (ip, u))


def run_scenario(sc, rep, inter_clean=True):
    rep.write("\n## %s: %s\n\n" % (sc["name"], sc["title"]))
    log("=" * 70)
    log("%s 开始: %s" % (sc["name"], sc["title"]))
    ensure_packages(sc)

    guc = None
    if sc["upload"]:
        guc, n = make_upload_script(sc)
        if not guc:
            rep.write("- 上传哨兵制备失败（%s 无 30min 可替换）\n" % sc["upload"])
            return False
        log("  [upload] 哨兵脚本制备: %d 处 30min→31min" % n)

    ok1 = run_segment(sc, "fresh", guc, rep)
    ok2 = run_segment(sc, "overwrite", None, rep)  # 覆盖段用 auto 匹配（不再上传）
    verdict = ok1 and ok2
    rep.write("- %s 总判: %s\n" % (sc["name"], "✅ 两段全过" if verdict else "❌"))
    rep.flush()
    if inter_clean:
        clean_scenario(sc)
    return verdict


# ---------------------------------------------------------------- prep（承自旧驱动）
def prep(rep):
    log("PREP: 推送 vb_install_check.sh 到 3 节点")
    for ip in ALL_NODES:
        ssh_put(ip, CHECK_SH, "/tmp/vb_install_check.sh")
        ssh_run(ip, "sed -i 's/\\r$//' /tmp/vb_install_check.sh && chmod +x /tmp/vb_install_check.sh")
    log("PREP: 三节点预置 /data/otherapp（其它应用目录哨兵，root:root 755）")
    for ip in ALL_NODES:
        ssh_run(ip, "mkdir -p /data/otherapp && chmod 755 /data/otherapp && "
                    "echo 'otherapp-marker-%s' > /data/otherapp/marker" % HOSTNAME[ip])
    log("PREP: 磁盘水位")
    for ip in ALL_NODES:
        rc, out, _ = ssh_run(ip, "df -h / /data 2>/dev/null | tail -2")
        rep.write("- PREP df[%s]: %s\n" % (ip, out.strip().replace("\n", " | ")))
    rep.flush()
    log("PREP: 完成")


# ---------------------------------------------------------------- probe: clean（轮首全清）
WIPE_USERS = ["vastbase", "vastbase1", "vastbase2", "vastbase3", "vastbase4",
              "v09", "v08", "v19", "v19a", "v19b", "v15", "vh1", "vh2"]
STD_DIRS = ["/data/vastdata", "/data/vblogs", "/data/tmp", "/data/vastbase",
            "/data1", "/backup/backup", "/backup/archive_wals", "/backup/core_pattern"]


def probe_clean(rep):
    """轮首三机全清 + 净机基准快照（五轴归零确认）。

    ★保留项：/data/soft（包缓存，重推 254MB×N 太浪费）与 /data/otherapp（哨兵）。
    """
    for ip in ALL_NODES:
        log("CLEAN %s ..." % ip)
        for u in WIPE_USERS:
            _wipe_user(ip, u)
        ssh_run(ip, "systemctl daemon-reload 2>/dev/null; "
                    "umount /stat_tmp 2>/dev/null; "
                    r"sed -i '\|/stat_tmp|d' /etc/fstab; "
                    "rm -rf %s; true" % " ".join(STD_DIRS))
        ssh_run(ip, "mkdir -p /data/otherapp && chmod 755 /data/otherapp && "
                    "echo 'otherapp-marker-%s' > /data/otherapp/marker" % HOSTNAME[ip])

    rep.write("\n## 轮首净机基准快照（五轴）\n\n")
    for ip in ALL_NODES:
        rc, ps_, _ = ssh_run(ip, "ps -eo user:32,comm= | grep -E 'gaussdb|has_server|cm_agent|om_monitor' || echo NONE")
        rc, svc, _ = ssh_run(ip, "ls /etc/systemd/system/set_tmpfs_owner_* 2>/dev/null || echo NONE")
        rc, fst, _ = ssh_run(ip, "grep stat_tmp /etc/fstab || echo NONE")
        rc, dirs, _ = ssh_run(ip, "ls -d %s 2>/dev/null || echo NONE" % " ".join(STD_DIRS))
        rc, cron, _ = ssh_run(ip, "for u in %s; do crontab -u $u -l >/dev/null 2>&1 && echo $u; done; true" % " ".join(WIPE_USERS))
        clean = all("NONE" in x or not x.strip() for x in (ps_, svc, fst, dirs, cron))
        rep.write("- %s: %s\n```\nps: %s\nsvc: %s\nfstab: %s\ndirs: %s\ncron: %s\n```\n"
                  % (ip, "✅ 归零" if clean else "⚠ 有残留（先处理再开跑）",
                     ps_.strip(), svc.strip(), fst.strip(), dirs.strip(),
                     cron.strip() or "(无)"))
    rep.flush()


# ---------------------------------------------------------------- probe: phase0（离线，零装机）
def probe_phase0(rep):
    """离线复验：包在位 / PSU 映射 / 雷配对扫描 / HAS XML 冒烟 / 上传哨兵可制备。"""
    sys.path.insert(0, BASE)
    ok_all = True

    rep.write("\n## Phase 0 包在位\n\n")
    for key, name in list(DB_PKGS.items()) + list(HAS_PKGS.items()):
        p = os.path.join(PKG_DIR, name)
        ok = os.path.isfile(p)
        ok_all &= ok
        rep.write("- %s %s: %s\n" % (key, name, "✅" if ok else "❌ 缺文件"))
    for extra in [os.path.join(BASE, "packages", VBTOOL),
                  os.path.join(BASE, "packages", OSWATCH), LICENSE_LOCAL]:
        ok = bool(extra) and os.path.exists(extra)
        ok_all &= ok
        rep.write("- 资产 %s: %s\n" % (extra or "(license 未定位)", "✅" if ok else "❌"))

    rep.write("\n## Phase 0 标准化参数自动匹配（match_guc_script 全场景扫）\n\n")
    from utils.guc_match import match_guc_script, describe_match
    for sc in SCENARIOS:
        pkg = DB_PKGS[sc["pkg"]]
        got = match_guc_script(pkg, sc["mode"])
        variant = "single" if sc["mode"] in ("1dn", "1cm1dn") else "cluster"
        want = "config/vb_guc_conf_%s_%s.sh" % (sc["family"], variant)
        ok = (got == want)
        ok_all &= ok
        rep.write("- %s: %s → %s %s\n" % (sc["name"], os.path.basename(pkg)[:44],
                                          got, "✅" if ok else "❌（期望 %s）" % want))
    rep.write("- 映射口径: %s\n" % describe_match(
        "Vastbase-G100-2.2_Build19_31338-x.tar.gz"))

    rep.write("\n## Phase 0 已知雷配对扫描（combo_warnings 全场景）\n\n")
    from utils.combo_warnings import combo_warnings
    for sc in SCENARIOS:
        if not sc["has"]:
            continue
        warns = combo_warnings(DB_PKGS[sc["pkg"]], HAS_PKGS[sc["has"]])
        ok = not warns
        ok_all &= ok
        rep.write("- %s × HAS%s: %s\n" % (sc["name"], sc["has"],
                                          "✅ 无雷" if ok else "❌ " + "; ".join(warns)))

    rep.write("\n## Phase 0 HAS 池 XML 冒烟（1cm1dn：两段式 3.6 修复真名复验）\n\n")
    from utils.xml_generator import generate_xml
    for key, name in sorted(HAS_PKGS.items()):
        remote = "/data/soft/" + name
        cfg = {"PACKAGE_HAS": remote, "CLUSTER_IP": ["192.168.100.1"],
               "NODE_NAMES": ["vdb1"], "CM_SERVER_PORT": "15000"}
        xml = generate_xml(cfg, "1cm1dn")
        seg = tuple(int(x) for x in key.split("."))
        want_cm = seg >= (3, 5, 2)
        got_cm = "cmsNum" in xml
        ok = got_cm == want_cm
        ok_all &= ok
        rep.write("- HAS %s（%s）: 1cm1dn %s %s\n" % (
            key, "两段式" if len(seg) == 2 else "三段式",
            "配 cm_server 全套" if got_cm else "只配 cmDir",
            "✅" if ok else "❌（期望 %s）" % ("全套" if want_cm else "只 cmDir")))

    rep.write("\n## Phase 0 上传哨兵制备演练\n\n")
    for sc in [s for s in SCENARIOS if s["upload"]]:
        guc, n = make_upload_script(sc)
        ok = guc is not None and n >= 1
        ok_all &= ok
        rep.write("- %s ← %s: %s（%d 处替换）\n"
                  % (sc["name"], sc["upload"], "✅" if ok else "❌", n))

    rep.write("\nPhase 0 总判: %s\n" % ("✅ 全过，可开轮" if ok_all else "❌ 有红项，先处理"))
    rep.flush()
    return ok_all


# ---------------------------------------------------------------- probe: upload-negative
def probe_upload_negative(rep):
    """上传闸门负向四连：全部 400 且不落盘（校验先于建作业，零副作用）。"""
    base_sc = next(s for s in SCENARIOS if s["name"] == "F01")
    fields = base_fields(base_sc)
    before = set(os.listdir(GUC_UPLOAD_DIR)) if os.path.isdir(GUC_UPLOAD_DIR) else set()
    cases = [
        ("bad.txt", b"# not a shell script\n", "非 .sh 后缀"),
        ("big.sh", b"#!/bin/bash\n" + b"echo x\n" * 200000, "超 1MB 上限"),
        ("evil.sh", b"#!/bin/bash\nvb_guc set -N all -I all -c \"wal_level=hot_standby\"\n"
                    b"rm -rf /\n", "危险行黑名单"),
        ("plain.sh", b"#!/bin/bash\necho hello world\n", "无内容特征"),
    ]
    ok_all = True
    for fname, data, why in cases:
        job_id, err, _ = submit(fields, None, (fname, data))
        rejected = job_id is None and err and err.startswith("HTTP 400")
        ok_all &= bool(rejected)
        rep.write("- %s（%s）: %s %s\n" % (fname, why,
                  "✅ 400 拒绝" if rejected else "❌ 未拒", err or ""))
    after = set(os.listdir(GUC_UPLOAD_DIR)) if os.path.isdir(GUC_UPLOAD_DIR) else set()
    leaked = after - before
    ok_all &= not leaked
    rep.write("- 落盘检查: %s%s\n" % ("✅ 零落盘" if not leaked else "❌ 泄漏 ",
                                     ", ".join(sorted(leaked))))
    # 若有作业意外被创建（防御），立即叫停
    try:
        for j in http_json("/api/jobs")["jobs"]:
            if j["status"] in ("running", "pending"):
                log("!! 意外作业 %s 需人工叫停" % j["jobId"])
    except Exception:
        pass
    rep.write("负向总判: %s\n" % ("✅ 四连全拒+零落盘" if ok_all else "❌"))
    rep.flush()
    return ok_all


# ---------------------------------------------------------------- main
def main():
    round_name, only, probe, skip_prep, inter_clean = "R1", None, None, False, True
    args = sys.argv[1:]
    for a in args:
        if a.startswith("--probe="):
            probe = a.split("=", 1)[1]
        elif a.startswith("--round="):
            round_name = a.split("=", 1)[1]
        elif a.startswith("--only="):
            only = set(a.split("=", 1)[1].split(","))
        elif a == "--skip-prep":
            skip_prep = True
        elif a == "--skip-interclean":
            inter_clean = False

    report = os.path.join(BASE, "logs", "full_matrix_report_%s.md" % round_name)

    if probe == "phase0":
        os.makedirs(os.path.dirname(report), exist_ok=True)
        with open(report, "w", encoding="utf-8") as rep:
            rep.write("# %s Phase 0 离线复验\n\n时间: %s\n"
                      % (round_name, time.strftime("%Y-%m-%d %H:%M")))
            ok = probe_phase0(rep)
        log("Phase 0 完成，报告: %s" % report)
        sys.exit(0 if ok else 1)

    # 其余 probe / 全矩阵都需要 WebUI 在线
    try:
        http_json("/api/jobs")
    except Exception as e:
        log("WebUI %d 不可达(%s)——先启动源码版 web_app" % (WEBPORT, e))
        sys.exit(2)

    os.makedirs(os.path.dirname(report), exist_ok=True)
    with open(report, "w", encoding="utf-8") as rep:
        rep.write("# %s 完整安装测试矩阵报告\n\n时间: %s\n工具: 源码版 WebUI(%d)\n"
                  "检查: vb_install_check.sh + 驱动探针(密码三验/分族参数/WDR/vcheck/上传)\n"
                  % (round_name, time.strftime("%Y-%m-%d %H:%M"), WEBPORT))
        rep.flush()

        if probe == "clean":
            probe_clean(rep)
            log("清场完成，报告: %s" % report)
            sys.exit(0)
        if probe == "upload-negative":
            rep.write("\n## 上传闸门负向四连\n\n")
            ok = probe_upload_negative(rep)
            sys.exit(0 if ok else 1)

        if not skip_prep:
            prep(rep)

        verdicts = {}
        for sc in SCENARIOS:
            if only and sc["name"] not in only:
                continue
            try:
                verdicts[sc["name"]] = run_scenario(sc, rep, inter_clean)
            except Exception as e:
                verdicts[sc["name"]] = False
                rep.write("- %s 驱动异常: %r\n" % (sc["name"], e))
                rep.flush()
                log("%s 驱动异常: %r" % (sc["name"], e))
                if inter_clean:
                    # T14b（R2 part2 实锤）：场景异常退出也必须清场——
                    # 崩溃不清场会留下活集群+共享路径，后场景 clean 的
                    # umount /stat_tmp、rm /backup 连坐打死前场景集群，
                    # 后续场景再撞产品"预建用户安全检查"15s 快败连环坑
                    try:
                        clean_scenario(sc)
                    except Exception as e2:
                        log("%s 异常补救清场失败: %r" % (sc["name"], e2))

        rep.write("\n\n# 汇总\n\n| 场景 | 判定 |\n|---|---|\n")
        for sc in SCENARIOS:
            if sc["name"] in verdicts:
                rep.write("| %s | %s |\n" % (sc["name"], "✅" if verdicts[sc["name"]] else "❌"))
        fails = [k for k, v in verdicts.items() if not v]
        rep.write("\n%s：%d/%d 场景全过%s\n" % (
            round_name, len(verdicts) - len(fails), len(verdicts),
            "" if not fails else "；失败: " + ",".join(fails)))
    log("矩阵完成，报告: %s" % report)


if __name__ == "__main__":
    main()
