# -*- coding: utf-8 -*-
"""vb 安装工具 6 场景安装矩阵驱动（可复用，模拟实际 WebUI 安装）

用法:
  python matrix_driver.py                 # prep + S1..S6 全跑
  python matrix_driver.py --only S2,S4    # 只跑指定场景
  python matrix_driver.py --skip-prep     # 跳过准备（包已推过）

每场景: multipart 提交(真实 WebUI /api/install) → 轮询作业终态 →
        逐节点跑 vb_install_check.sh → 附加探针 → 追加到统一报告。
报告: <BASE>/logs/matrix_report.md
"""
import json
import os
import sys
import time
import uuid
import urllib.error
import urllib.request

import paramiko

BASE = r"D:\项目\VB安装工具\Projects\auto-install-python-2.0"
CFG = os.path.join(BASE, "config", "config_23.json")
CHECK_SH = os.path.join(BASE, "scripts", "vb_install_check.sh")
LICENSE_LOCAL = r"D:\脚本\Vastbase_G100_license"
PKG_30 = os.path.join(BASE, "release", "vastbase-auto-install-win64-2.0.13-r8",
                      "packages", "uploads", "1c3f90cf",
                      "Vastbase-G100-3.0_Build9_31338-Linux-x86_64-no_mot-202603311153.tar.gz")
PKG_HAS = os.path.join(BASE, "packages",
                       "HAS-G100-3.6.2_7410-Linux-x86_64-202606221059_release.tar.gz")
PKG30_NAME = os.path.basename(PKG_30)
HAS_NAME = os.path.basename(PKG_HAS)
REPORT = os.path.join(BASE, "logs", "matrix_report.md")
WEBPORT = 5001

with open(CFG, encoding="utf-8") as f:
    _cfg = json.load(f)
ROOT_PW = _cfg["ROOT_PASSWORD"]
DB_PW = _cfg.get("DB_PASSWORD", "Vbase@admin")
VBADMIN_PW = _cfg.get("VBADMIN_PASSWORD", "Password01!")

N23, N24, N25 = "172.17.148.23", "172.17.148.24", "172.17.148.25"
ALL_NODES = [N23, N24, N25]
HOSTNAME = {N23: "vdb1", N24: "vdb2", N25: "vdb3"}


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def ssh_run(ip, cmd, timeout=180):
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(ip, 22, "root", ROOT_PW, timeout=20)
    try:
        _, out, err = cli.exec_command(cmd, timeout=timeout)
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
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (WEBPORT, path), timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def submit(fields, license_attach=None):
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                      % (boundary, k, v)).encode())
    if license_attach:
        with open(license_attach, "rb") as fh:
            lic = fh.read()
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"licenseFile\"; "
                      "filename=\"Vastbase_G100_license\"\r\n"
                      "Content-Type: application/octet-stream\r\n\r\n"
                      % boundary).encode() + lic + b"\r\n")
    parts.append(("--%s--\r\n" % boundary).encode())
    body = b"".join(parts)
    req = urllib.request.Request(
        "http://127.0.0.1:%d/api/install" % WEBPORT, data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
    try:
        r = urllib.request.urlopen(req, timeout=180)
        code, text = r.code, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        code, text = e.code, e.read().decode("utf-8", "replace")
    if code != 200:
        return None, "HTTP %s: %s" % (code, text[:300])
    return json.loads(text).get("jobId"), None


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


def log_tail(n=40):
    p = os.path.join(BASE, "logs", "install.log")
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except OSError:
        return "(install.log 不可读)"


# ---------------------------------------------------------------- 场景定义
def machine_entries(ips):
    return json.dumps([
        {"ip": ip, "port": "22", "user": "root", "rootPassword": ROOT_PW,
         "hostname": HOSTNAME[ip], "changeHostname": 1 if len(ips) > 1 else 0}
        for ip in ips])


def base_fields(sc):
    f = {
        "mode": sc["mode"],
        "machines": machine_entries(sc["ips"]),
        "username": sc["user"],
        "groupname": sc["user"],
        "dbPassword": DB_PW,
        "vbadminPassword": VBADMIN_PW,
        "compatibility": "PostgreSQL",
        "dbPort": sc["port"],
        # cmPort 仅 CM 形态传：1dn 传了会触发 CM 端口预检——共存场景
        # 15000 被其它实例占用会被误判中止（12-08 矩阵 S1 设计实测推演）
        **({"cmPort": sc["cmPort"]} if sc.get("cmPort") else {}),
        "dataDir": sc["dataDir"],
        "homeSite": "/home/%s/vasthome" % sc["user"],
        "toolSite": "/home/%s/tool" % sc["user"],
        "softSite": sc["soft"],
        "hasSite": "/home/%s/has" % sc["user"],
        "backupDir": sc["backup"],
        "gucConf": "auto",
        "localClock": "1",
        "packagesOnTarget": "1",
        "remoteDbPackage": sc["remoteDb"],
        "oswatchPackageName": "oswbb840_v4.3.tar",
        # v3.0.1（T3）：precheckScriptName 字段移除（装后检查改内嵌 vcheck 二进制）
        "vbToolPackageName": "vb_tool_v2.5.27",
        "flowCleanup": sc["cleanup"],
        "flowPrepare": "1", "flowPreinstall": "1", "flowInstall": "1",
        "flowPostinstall": "1", "flowPostcheck": "1",
        "postStandardParams": "1",
        "postStatsDir": sc["statsDir"],
        "postOswatch": "1", "postVbtool": "1", "postVbadmin": "1",
        "postLogCleanup": "1", "postSystemd": "0",
        "flowBackup": "1",
    }
    return f


DB30 = "/data/soft/" + PKG30_NAME
HASP = "/data/soft/" + HAS_NAME

SCENARIOS = [
    dict(name="S1", title="1dn | 无license | 非默认vastbase1账户 | 共存安装",
         ips=[N23], mode="1dn", user="vastbase1", port="15432",
         dataDir="/data1", soft="/home/vastbase1/soft", backup="/home/vastbase1/backup",
         remoteDb=DB30, license="", wdr="0", awr="0", cleanup="0", statsDir="0",
         wait=900,
         checks=[(N23, "vastbase1", "--data-dir /data1 --backup-dir /home/vastbase1/backup --soft-site /home/vastbase1/soft")],
         extra=None),
    dict(name="S2", title="1dn | 有license | 默认vastbase | 覆盖安装(1cm1dn→1dn)",
         ips=[N23], mode="1dn", user="vastbase", port="5432",
         dataDir="/data", soft="/data/soft", backup="/backup",
         remoteDb=DB30, license=LICENSE_LOCAL, wdr="0", awr="0", cleanup="1", statsDir="1",
         wait=900,
         checks=[(N23, "vastbase", "")],
         extra=None),
    dict(name="S3", title="1cm1dn | 无license | 启用WDR | 覆盖安装(1dn→1cm1dn)",
         ips=[N23], mode="1cm1dn", user="vastbase", port="5432", cmPort="15000",
         dataDir="/data", soft="/data/soft", backup="/backup",
         remoteDb=DB30, remoteHas=HASP, license="", wdr="1", awr="0", cleanup="1", statsDir="1",
         wait=1200,
         checks=[(N23, "vastbase", "")],
         extra=None),
    dict(name="S4", title="1cm1dn | 有license | 启用vb_tool AWR | 覆盖安装",
         ips=[N23], mode="1cm1dn", user="vastbase", port="5432", cmPort="15000",
         dataDir="/data", soft="/data/soft", backup="/backup",
         remoteDb=DB30, remoteHas=HASP, license=LICENSE_LOCAL, wdr="0", awr="1", cleanup="1", statsDir="1",
         wait=1200,
         checks=[(N23, "vastbase", "")],
         extra=None),
    dict(name="S5", title="3cm2dn | 无license | /data含其它应用目录 | 覆盖遗留",
         ips=[N23, N24, N25], mode="3cm2dn", user="vastbase", port="16200", cmPort="16300",
         dataDir="/data", soft="/data/soft", backup="/backup",
         remoteDb=DB30, remoteHas=HASP, license="", wdr="0", awr="0", cleanup="1", statsDir="1",
         wait=2400,
         checks=[(N23, "vastbase", ""), (N24, "vastbase", "")],
         extra="perm_probe"),
    dict(name="S6", title="3cm2dn | 有license | 启用WDR | 覆盖安装(S5集群)",
         ips=[N23, N24, N25], mode="3cm2dn", user="vastbase", port="16200", cmPort="16300",
         dataDir="/data", soft="/data/soft", backup="/backup",
         remoteDb=DB30, remoteHas=HASP, license=LICENSE_LOCAL, wdr="1", awr="0", cleanup="1", statsDir="1",
         wait=2400,
         checks=[(N23, "vastbase", ""), (N24, "vastbase", "")],
         extra="perm_probe"),
]


def prep():
    log("PREP: 推送 vb_install_check.sh 到 3 节点")
    for ip in ALL_NODES:
        ssh_put(ip, CHECK_SH, "/tmp/vb_install_check.sh")
        ssh_run(ip, "sed -i 's/\\r$//' /tmp/vb_install_check.sh && chmod +x /tmp/vb_install_check.sh")
    log("PREP: 清理 .23 上我方旧 vastbase1 测试残留（幂等）")
    ssh_run(N23,
            "id vastbase1 >/dev/null 2>&1 && { crontab -r -u vastbase1 2>/dev/null; "
            "pkill -9 -u vastbase1 2>/dev/null; userdel -r vastbase1 2>/dev/null; "
            "rm -f /etc/systemd/system/set_tmpfs_owner_vastbase1.service; "
            "systemctl daemon-reload 2>/dev/null; }; rm -rf /data1; true")
    log("PREP: 三节点预置 /data/otherapp（模拟其它应用目录，root:root 755）")
    for ip in ALL_NODES:
        ssh_run(ip, "mkdir -p /data/otherapp && chmod 755 /data/otherapp && "
                    "echo 'otherapp-marker-%s' > /data/otherapp/marker" % HOSTNAME[ip])
    log("PREP: 磁盘确认（安装包只在主节点需要，12-03 实证 gs_preinstall 自分发）")
    for ip in ALL_NODES:
        rc, out, _ = ssh_run(ip, "df -h / | tail -1")
        log("  %s: %s" % (ip, out.strip()))
    log("PREP: 完成")


def perm_probe(ip):
    rc, out, _ = ssh_run(ip, "stat -c '%a %U %n' /data /data/otherapp 2>&1; "
                             "cat /data/otherapp/marker 2>/dev/null")
    return out.strip()


def ensure_packages(sc):
    """幂等推包：每场景提交前确保主节点 DB/HAS 包在位。

    12-08 首轮矩阵教训：S2(1dn) 的清理把机上 HAS 包删了（排除名单只含本轮
    引用的包——工具的清理语义正确），S3~S6 集群场景全部断粮。驱动侧幂等
    重推（缺了才传，DB 254MB/HAS 107MB 局域网秒级）。
    """
    primary = sc["ips"][0]
    rc, out, _ = ssh_run(primary, "test -r '%s' && echo OK || echo MISS" % sc["remoteDb"])
    if "MISS" in out:
        log("  [pkg] 主节点缺 DB 包，重推 %s" % os.path.basename(sc["remoteDb"]))
        ssh_put(primary, PKG_30, sc["remoteDb"])
    if sc.get("remoteHas"):
        rc, out, _ = ssh_run(primary, "test -r '%s' && echo OK || echo MISS" % sc["remoteHas"])
        if "MISS" in out:
            log("  [pkg] 主节点缺 HAS 包，重推 %s" % os.path.basename(sc["remoteHas"]))
            ssh_put(primary, PKG_HAS, sc["remoteHas"])


def run_scenario(sc, rep):
    rep.write("\n## %s: %s\n\n" % (sc["name"], sc["title"]))
    log("=" * 70)
    log("%s 开始: %s" % (sc["name"], sc["title"]))

    ensure_packages(sc)

    fields = base_fields(sc)
    if sc.get("remoteHas"):
        fields["remoteHasPackage"] = sc["remoteHas"]
    if sc["wdr"] == "1":
        fields["wdrSnapshot"] = "1"
    if sc["awr"] == "1":
        fields["vbToolAwr"] = "1"

    job_id, err = submit(fields, sc["license"] or None)
    if not job_id:
        rep.write("- 提交失败: %s\n" % err)
        rep.flush()
        log("%s 提交失败: %s" % (sc["name"], err))
        return
    rep.write("- 提交: HTTP 200 jobId=%s\n" % job_id)
    log("%s 已提交 jobId=%s，等待终态(最长%ss)..." % (sc["name"], job_id, sc["wait"]))

    t0 = time.time()
    job = wait_job(job_id, sc["wait"])
    dur = time.time() - t0
    rep.write("- 作业: status=%s exit=%s 用时=%.0fs\n"
              % (job["status"], job.get("exitCode"), dur))
    log("%s 作业终态: %s exit=%s (%.0fs)" % (sc["name"], job["status"], job.get("exitCode"), dur))

    if job["status"] != "success":
        tail = log_tail(50)
        rep.write("### 安装日志尾部（失败定位）\n```\n%s\n```\n" % tail)
        rep.flush()
        return

    for ip, user, extra in sc["checks"]:
        ck = run_check(ip, user, extra)
        c = ck["counts"]
        rep.write("- vb_install_check [%s %s]: PASS=%d FAIL=%d WARN=%d SKIP=%d %s\n"
                  % (ip, user, c["PASS"], c["FAIL"], c["WARN"], c["SKIP"], ck["rc"]))
        for iss in ck["issues"]:
            rep.write("    - %s\n" % iss.replace("  [", "["))
        log("%s 检查[%s]: PASS=%d FAIL=%d WARN=%d SKIP=%d"
            % (sc["name"], ip, c["PASS"], c["FAIL"], c["WARN"], c["SKIP"]))

    if sc["extra"] == "perm_probe":
        rep.write("- 附加探针（/data 其它应用目录是否被殃及）:\n")
        for ip in ALL_NODES:
            p = perm_probe(ip)
            rep.write("    - %s:\n%s\n" % (ip, "\n".join("      " + l for l in p.splitlines())))
    rep.flush()


def main():
    only = None
    skip_prep = "--skip-prep" in sys.argv
    for a in sys.argv:
        if a.startswith("--only="):
            only = set(a.split("=")[1].split(","))
        elif a == "--only" and sys.argv.index(a) + 1 < len(sys.argv):
            only = set(sys.argv[sys.argv.index(a) + 1].split(","))

    try:
        http_json("/api/jobs")
    except Exception as e:
        log("WebUI 5001 不可达(%s)——先启动源码版 web_app" % e)
        sys.exit(2)

    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as rep:
        rep.write("# vb 安装工具 6 场景安装矩阵报告\n\n时间: %s\n"
                  "工具: 源码版 WebUI(5001, R9 修复代码)\n检查: scripts/vb_install_check.sh\n"
                  % time.strftime("%Y-%m-%d %H:%M"))
        rep.flush()

        if not skip_prep:
            prep()

        for sc in SCENARIOS:
            if only and sc["name"] not in only:
                continue
            try:
                run_scenario(sc, rep)
            except Exception as e:
                rep.write("- 驱动异常: %r\n" % e)
                rep.flush()
                log("%s 驱动异常: %r" % (sc["name"], e))

        rep.write("\n\n# 汇总\n\n| 场景 | 说明 | 结果 |\n|---|---|---|\n")
        for sc in SCENARIOS:
            if only and sc["name"] not in only:
                continue
            rep.write("| %s | %s | 见上 |\n" % (sc["name"], sc["title"]))
        rep.write("\n（详细数据见上方各节）\n")
    log("矩阵完成，报告: %s" % REPORT)


if __name__ == "__main__":
    main()
