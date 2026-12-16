#!/bin/bash
#===============================================================================
# vb_install_check.sh —— VastBase G100 安装后验收检查（安装设计项落位核对）
#   与 vb_check.sh（运维健康检查）互补：本脚本回答「该装的都装了吗、装的都活吗」，
#   每项独立判 PASS/FAIL/WARN，供人工验收或安装工具 postcheck 阶段复用。
#
# 检查项（安装流程设计项全集）：
#   A. 运行状态   单机(vb_ctl+端口) / 集群(cm_ctl query+仲裁) 按实测形态自动分支
#   B. license    正式(license_path GUC→文件可读) 或 临时($GAUSSHOME/etc/.lic) 至少一种
#   C. 环境变量   .Vastbase 四件套 + .bashrc 引用块
#   D. 目录权限   顶目录 755（禁 700）/ 专用子目录 700，属主=dbuser，非递归语义
#   E. crontab    按设计项逐条核对（backup/logCleanup/coreguard/oswatch/awr/OM 自启），
#                 含反向检查：死路径行、重复行、cron 服务存活
#   F. AWR        awr show 状态与采样 crontab 行一致（enabled 但无采样行=故障）
#   G. OSWatcher  进程存活 + archive 近期有产出 + crontab 行
#   H. 备份       vb_probackup 实例存在 + 保留策略 + 目录权限 + crontab 行
#   I. 参数       vsql 本地连通 + 关键 GUC 在 postgresql.conf 有显式设置
#   J. stats tmpfs /stat_tmp 挂载 + 属主 + set_tmpfs_owner 单元
#   K. vb_tool    工具已部署可执行；vbadmin 角色（启用时）
#
# 用法:
#   ./vb_install_check.sh                # 自动识别数据库用户（root 运行最佳）
#   ./vb_install_check.sh vastbase       # 指定用户
#   ./vb_install_check.sh --flow backup,oswatch,awr   # 断言设计项清单（不传=自适应探测）
#   ./vb_install_check.sh --data-dir /data --backup-dir /backup   # 路径覆盖
#   ./vb_install_check.sh vastbase --peers 172.17.148.24,172.17.148.25  # 集群：主节点视角核对备节点统计目录
#   退出码: 0=无 FAIL；1=存在 FAIL（WARN 不影响）
#===============================================================================
set -u

DBUSER=""
OVERRIDE_FLOW=""
OVERRIDE_DATA="" ; OVERRIDE_BACKUP="" ; OVERRIDE_SOFT=""
PEERS=""          # 集群其它节点 IP（逗号分隔）：主节点视角核对备节点统计目录
PASS=0; FAIL=0; WARN=0; SKIP=0

while [ $# -gt 0 ]; do
    case "$1" in
        --flow)       OVERRIDE_FLOW="$2"; shift 2 ;;
        --data-dir)   OVERRIDE_DATA="$2"; shift 2 ;;
        --backup-dir) OVERRIDE_BACKUP="$2"; shift 2 ;;
        --soft-site)  OVERRIDE_SOFT="$2"; shift 2 ;;
        --peers)      PEERS="$2"; shift 2 ;;
        -h|--help)    sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        -*)           echo "[错误] 未知参数: $1"; exit 2 ;;
        *)            DBUSER="$1"; shift ;;
    esac
done

#--- 用户识别（同 vb_check.sh：进程反查） --------------------------------------
if [ -z "$DBUSER" ]; then
    CAND=$(ps -eo user:32,cmd | grep -E '/vasthome[^ ]*/bin/(vastbase|has_server|om_monitor) ' \
        | grep -v grep | awk '$1 != "root" {print $1}' | sort -u)
    N=$(echo "$CAND" | grep -c . || true)
    if [ "$N" -gt 1 ]; then
        echo "[提示] 多实例共存，请显式指定其一: $(echo $CAND | tr '\n' ' ')"
        exit 2
    fi
    DBUSER=$(echo "$CAND" | head -1); DBUSER="${DBUSER:-vastbase}"
fi
DBHOME="/home/$DBUSER"

vpass() { echo "  [PASS] $*"; PASS=$((PASS+1)); }
vfail() { echo "  [FAIL] $*"; FAIL=$((FAIL+1)); }
vwarn() { echo "  [WARN] $*"; WARN=$((WARN+1)); }
vskip() { echo "  [SKIP] $*"; SKIP=$((SKIP+1)); }
hdr()   { echo; echo "== $* =="; }

if [ ! -f "$DBHOME/.Vastbase" ]; then
    echo "[错误] 找不到 $DBHOME/.Vastbase —— $DBUSER 可能不是 VastBase 用户"
    exit 1
fi
gauss() { grep -E "^export $1=" "$DBHOME/.Vastbase" | head -1 | cut -d= -f2; }
GAUSSHOME=$(gauss GAUSSHOME); PGDATA=$(gauss PGDATA); PGPORT=$(gauss PGPORT)
export PGPORT PGUSER="$DBUSER" PGDATABASE=postgres

as_root() { bash -c "$1" 2>&1; }
as_db()   { su - "$DBUSER" -c "source ~/.Vastbase 2>/dev/null; $1" 2>&1; }
mode_of() { stat -Lc '%a' "$1" 2>/dev/null; }
owner_of(){ stat -Lc '%U' "$1" 2>/dev/null; }

DATA_TOP="${OVERRIDE_DATA:-$(dirname "$PGDATA")}"
BACKUP_ROOT="${OVERRIDE_BACKUP:-/backup}"
TOOL_SITE="$DBHOME/tool"; SOFT_SITE="${OVERRIDE_SOFT:-$DATA_TOP/soft}"

# flow：显式指定优先；否则自适应（现场装了什么=期望什么）
FLOW="$OVERRIDE_FLOW"
auto_flow() { case ",$FLOW," in *",$1,"*) return 0;; *) return 1;; esac; }
flow_on()  {
    local k="$1" detect="$2"
    if [ -n "$OVERRIDE_FLOW" ]; then auto_flow "$k" && return 0 || return 1; fi
    [ -n "$detect" ] && return 0 || return 1
}

echo "vb_install_check: user=$DBUSER GAUSSHOME=$GAUSSHOME PGDATA=$PGDATA port=$PGPORT"
[ -n "$FLOW" ] && echo "flow 断言: $FLOW"

#--- A. 运行状态 ---------------------------------------------------------------
hdr "A. 数据库运行状态"
# CM 形态三通道判定（2026-12-08 .23 实测教训）：
#   此代 HAS（3.6_7410）CM 服务进程名是 has_server——vasthome/bin/cm_server 只是
#   has_server 的符号链接，进程 comm/args 都显示 has_server，按 cm_server 进程名
#   判会漏判。改用三通道：① has_server 进程 ② has/cm_server/cm_server.pid 在场
#   ③ CM 端口 15000 监听。命中≥2 判集群；cm_ctl query 全程带 timeout（CM 半死
#   时 query 会无限挂起，12-08 实测）。
CM_PORT=15000
CM_SIG=0
pgrep -u "$DBUSER" -f "bin/has_server" >/dev/null 2>&1 && CM_SIG=$((CM_SIG+1))
[ -f "$DBHOME/has/cm_server/cm_server.pid" ] && CM_SIG=$((CM_SIG+1))
as_root "ss -lnt 2>/dev/null | grep -q \":$CM_PORT \"" && CM_SIG=$((CM_SIG+1))
IS_CLUSTER=0
[ "$CM_SIG" -ge 2 ] && IS_CLUSTER=1
if [ "$IS_CLUSTER" -eq 1 ]; then
    echo "  形态: 集群/1cm1dn（CM 三通道命中 $CM_SIG/3）"
    Q=$(as_db "timeout 15 cm_ctl query -Cvd" </dev/null)
    echo "$Q" | grep -q "cluster_state" || { vfail "cm_ctl query 无 cluster_state 输出"; }
    CL=$(echo "$Q" | awk -F': *' '/cluster_state/{print $2}' | head -1)
    case "$CL" in
        Normal)   vpass "集群状态 Normal" ;;
        Degraded) vwarn "集群状态 Degraded（有节点降级）" ;;
        *)        vfail "集群状态异常: ${CL:-未知}" ;;
    esac
    DN=$(echo "$Q" | grep -cE "^[0-9]+ +.* (Primary|Standby)")
    [ "$DN" -ge 1 ] && vpass "DN 节点 $DN 个（含 Primary/Standby）" || vfail "未发现 DN 节点"
    for p in has_server has_agent om_monitor; do
        pgrep -u "$DBUSER" -f "bin/$p" >/dev/null && vpass "进程 $p 存活" || vfail "进程 $p 未运行"
    done
    if as_root "ss -lnt 2>/dev/null | grep -q \":$PGPORT \""; then
        vpass "数据库端口 $PGPORT 监听中"
    else
        vfail "数据库端口 $PGPORT 未监听"
    fi
else
    echo "  形态: 单机（CM 三通道命中 $CM_SIG/3）"
    ST=$(as_db "vb_ctl -D '$PGDATA' status" </dev/null)
    echo "$ST" | grep -q "server is running" && vpass "vb_ctl: server is running" || vfail "vb_ctl status: ${ST:-无输出}"
    as_root "ss -lnt 2>/dev/null | grep -q \":$PGPORT \"" && vpass "数据库端口 $PGPORT 监听中" || vfail "数据库端口 $PGPORT 未监听"
    # 半装识别：has_agent 在场但 has_server 缺位（agent 没有可连的仲裁服务端）
    if pgrep -u "$DBUSER" -f "bin/has_agent" >/dev/null 2>&1 \
       && ! pgrep -u "$DBUSER" -f "bin/has_server" >/dev/null 2>&1; then
        vfail "疑似集群半装：has_agent 在跑但 has_server 未运行（无仲裁/无故障切换）"
    fi
fi

#--- B. license ----------------------------------------------------------------
hdr "B. license"
# 权威判据 = 数据库实际生效值（show license_path），而非只看 conf 文件——
# 12-08 .23 实测：conf 无 GUC 时 show 返回 boot_val /etc/vastbase/.license，
# vb_licensetool --dump 报 No such file → 正式授权从未生效。
LP=$(as_db "vsql -p $PGPORT -Atc 'show license_path;'" </dev/null | tail -1)
[ -z "$LP" ] && LP=$(grep -E "^[[:space:]]*license_path[[:space:]]*=" "$PGDATA/postgresql.conf" 2>/dev/null \
     | tail -1 | sed "s/.*=[[:space:]]*['\"]\{0,1\}\([^'\"]*\).*/\1/")
DEFAULT_LP="/etc/vastbase/.license"
if [ -n "$LP" ] && [ "$LP" != "$DEFAULT_LP" ]; then
    # 正式授权路径：vb_licensetool --dump 实测可读性 + 内容
    DUMP=$(as_db "vb_licensetool --dump='$LP'" </dev/null 2>&1)
    if echo "$DUMP" | grep -q "license path: $LP" && ! echo "$DUMP" | grep -qi "failed\|error"; then
        vpass "正式 license 生效: $LP（--dump 可读）"
        EXP=$(echo "$DUMP" | grep -oE "过期时间[：:][0-9-]+" | head -1)
        [ -n "$EXP" ] && echo "    $EXP"
    else
        vfail "license_path=$LP 但 --dump 失败: $(echo "$DUMP" | head -1)"
    fi
    # 与 $HOME/.license 一致性（gs_install 装到这里；GUC 指别处则点破）
    if [ -f "$DBHOME/.license" ] && [ "$LP" != "$DBHOME/.license" ]; then
        vwarn "GUC 指向 $LP 而 $DBHOME/.license 也在场（两处不一致，确认哪个是正式授权）"
    fi
elif [ -n "$LP" ]; then
    # show 返回默认 boot_val → GUC 实际未配置
    if [ -f "$DBHOME/.license" ]; then
        # 12-08 矩阵 .24 场景修正：无 license 覆盖安装时，主节点旧授权会被
        # 备份改名，但【备节点】上轮 gs_install 分发的 .license 无人回收——
        # GUC 未配置它就不会被读，运行走临时许可，无碍；残留文件降 WARN 提示
        # 可清理（不是安装缺陷）。
        vwarn "$DBHOME/.license 为上轮安装残留（本轮 GUC 未配置，不生效；可清理）"
    fi
    if as_db "test -f '$GAUSSHOME/etc/.lic'"; then
        if as_db "vb_licensetool --view-temporary" </dev/null | grep -q "License 类型"; then
            vpass "临时许可: \$GAUSSHOME/etc/.lic（vb_licensetool 可读）"
            vwarn "未配置正式 license（临时许可约 3 个月，到期库将无法启动）"
        else
            vfail "etc/.lic 存在但 vb_licensetool 解析失败"
        fi
    else
        vfail "无任何有效 license（GUC=默认且 etc/.lic 不存在）"
    fi
else
    vfail "无法获取 license_path（vsql 不通且 conf 无该 GUC）"
fi

#--- C. 环境变量 ---------------------------------------------------------------
hdr "C. 环境变量"
for k in PGPORT PGDATA GAUSSHOME PATH; do
    [ -n "$(gauss $k)" ] && vpass ".Vastbase 含 $k" || vfail ".Vastbase 缺 $k"
done
grep -q "source.*\.Vastbase" "$DBHOME/.bashrc" 2>/dev/null \
    && vpass ".bashrc 引用 .Vastbase" || vfail ".bashrc 未引用 .Vastbase（登录 shell 无环境）"

#--- D. 目录权限（顶 755 / 子 700） ---------------------------------------------
hdr "D. 目录权限（顶目录 755 禁 700；专用子目录 700；属主 $DBUSER）"
check_dir() { # <path> <期望模式> <标签>
    local d="$1" want="$2" tag="$3"
    [ -d "$d" ] || { vskip "$tag: $d 不存在"; return; }
    local m o; m=$(mode_of "$d"); o=$(owner_of "$d")
    if [ "$m" = "$want" ]; then
        if [ "$o" = "$DBUSER" ]; then vpass "$tag: $d ($m, $o)"
        else vfail "$tag: $d 属主=$o（期望 $DBUSER）"; fi
    elif [ "$want" = "755" ] && [ "$m" = "700" ]; then
        vfail "$tag: $d 权限 $m（700 顶目录会锁死同机其它应用，期望 755）"
    else
        vfail "$tag: $d 权限 $m（期望 $want）"
    fi
}
check_dir "$DATA_TOP"    755 "数据顶目录"
check_dir "$BACKUP_ROOT" 755 "备份顶目录"
check_dir "$PGDATA"           700 "数据目录"
check_dir "$SOFT_SITE"        700 "软件目录"
# vblogs 合法形态双轨：gs_install 建成 750（组只读遍历）/ 单机路径建成 700，
# 均合法；只禁 group+w 与 other+w。tmp 须 700。
m_vb=$(mode_of "$DATA_TOP/vblogs"); o_vb=$(owner_of "$DATA_TOP/vblogs")
if [ -d "$DATA_TOP/vblogs" ]; then
    case "$m_vb" in
        700|750) [ "$o_vb" = "$DBUSER" ] && vpass "数据子目录/vblogs: $DATA_TOP/vblogs ($m_vb, $o_vb)" \
                  || vfail "数据子目录/vblogs 属主=$o_vb（期望 $DBUSER）" ;;
        *) vfail "数据子目录/vblogs: 权限 $m_vb（期望 700 或 750）" ;;
    esac
else
    vskip "数据子目录/vblogs: $DATA_TOP/vblogs 不存在"
fi
check_dir "$DATA_TOP/tmp" 700 "数据子目录/tmp"
for d in backup archive_wals core_pattern; do check_dir "$BACKUP_ROOT/$d" 700 "备份子目录/$d"; done
# tool/has 目录：home 下不涉共享，集群(gs_preinstall 755)/单机(700)两种形态
# 均为既有设计，只验属主与"禁 777/禁 group+w"
for d in "$TOOL_SITE" "$DBHOME/has"; do
    [ -d "$d" ] || { vskip "目录不存在: $d"; continue; }
    m=$(mode_of "$d"); o=$(owner_of "$d")
    if [ "$o" != "$DBUSER" ]; then vfail "目录 $d 属主=$o（期望 $DBUSER）"
    elif [ "${m: -1}" = "7" ] || [ "${m: -2:1}" -ge 7 ] 2>/dev/null; then
        case "$m" in 700|750|755) vpass "目录 $d ($m, $o)";; *) vfail "目录 $d 权限异常: $m";; esac
    else
        vpass "目录 $d ($m, $o)"
    fi
done

#--- E. crontab -----------------------------------------------------------------
hdr "E. crontab（安装设计项落位）"
CRON=$(crontab -l -u "$DBUSER" 2>/dev/null || true)
if [ -z "$CRON" ]; then vfail "crontab 为空（自启/备份/看护全丢）"; fi
cron_has() { echo "$CRON" | grep -qF "$1"; }
systemctl is-active crond >/dev/null 2>&1 || systemctl is-active cron >/dev/null 2>&1 \
    || vwarn "crond/cron 服务未运行（所有定时任务不会触发）"
# 正向：装了对应资产 → 行必须在
cron_expect() { # <行内容片段> <说明> <探测条件(rc=0 期望存在)>
    if [ "$3" = "on" ]; then
        cron_has "$1" && vpass "$2: crontab 行在位" || vfail "$2: crontab 行缺失"
    else
        cron_has "$1" && vwarn "$2: 未部署但存在残留 crontab 行" || vpass "$2: 无（未部署，符合）"
    fi
}
[ -x "$DBHOME/vbbackup/vb_backup.sh" ]           && BK=on || BK=off
[ -x "$DBHOME/vb_core_guard.sh" ]                 && CG=on || CG=off
[ -d "/backup/oswbb" ] || [ -d "$BACKUP_ROOT/oswbb" ] && OSW=on || OSW=off
[ -x "$DBHOME/vb_tool" ]                          && VT=on || VT=off
cron_expect "vb_backup.sh"        "备份作业"     "$BK"
cron_expect "vb_core_guard.sh"    "core 防护"    "$CG"
OSW_DIR=$([ -d "/backup/oswbb" ] && echo "/backup/oswbb" || echo "$BACKUP_ROOT/oswbb")
cron_expect "checkOSWatch.sh"     "OSWatch 拉起" "$OSW"
cron_expect "postgresql*.log.gz"  "日志清理"     "$(grep -q "find.*postgresql\*.log.gz" <<<"$CRON" && echo on || echo off)"
if [ "$IS_CLUSTER" -eq 1 ]; then
    cron_expect "om_monitor"      "om_monitor 自启"  "on"
    cron_expect "CheckSshAgent"   "CheckSshAgent 自启" "on"
else
    cron_has "om_monitor" && vwarn "单机形态存在 om_monitor 行（残留？）" || vpass "单机无 OM 自启行，符合"
fi
# 反向：死路径行 / 重复行
# 死路径只查【将被执行】的 token：重定向目标（> / 1> / 2> / >>，> 后可带空格）
# 首跑时才创建，不算死路径——先剥掉重定向段再逐 token 检查（12-08 复盘：
# `1> /backup/...out` 带空格形态被误报过）。
DEAD=0
while IFS= read -r ln; do
    [ -z "$ln" ] && continue
    case "$ln" in \#*) continue;; esac
    exec_part=$(echo "$ln" | sed 's/[0-9]*>>[^ ]*//g; s/[0-9]*>[ ]*[^ ]*//g')
    for tok in $exec_part; do
        case "$tok" in
            /*.sh|/home/*/bin/*|/backup/*/scripts/*)
                if [ ! -e "$tok" ]; then
                    vfail "crontab 死路径行: $ln（$tok 不存在）"; DEAD=1
                fi ;;
        esac
    done
done <<<"$CRON"
[ "$DEAD" -eq 0 ] && vpass "无死路径 crontab 行"
DUP=$(echo "$CRON" | grep -v '^\s*#' | grep -v '^\s*$' | sort | uniq -d)
[ -n "$DUP" ] && vwarn "crontab 存在重复行：$(echo "$DUP" | head -2 | tr '\n' ';')" || vpass "无重复 crontab 行"

#--- F. AWR --------------------------------------------------------------------
hdr "F. AWR（vb_tool 采样）"
if [ "$VT" = "on" ]; then
    AW=$(as_db "'$DBHOME/vb_tool' awr show" </dev/null)
    if echo "$AW" | grep -qi "enabled"; then
        vpass "awr show: ENABLED"
        cron_has "vb_tool_awr" && vpass "awr 采样 crontab 行在位" \
            || vfail "awr 已启用但采样 crontab 行缺失（快照将 STALE）"
        AGE=$(echo "$AW" | grep -oE "last snap age *: *[0-9]+ *[a-z]+\(s*\)" | head -1)
        echo "$AW" | grep -q "STALE" && vwarn "最近快照 STALE（$AGE）—— 采样未落地" \
            || vpass "快照新鲜（$AGE）"
    elif echo "$AW" | grep -qi "disabled"; then
        vpass "awr show: DISABLED（未启用）"
        cron_has "vb_tool_awr" && vwarn "awr 未启用但存在采样残留行" || true
    else
        vwarn "awr show 输出无法解析: $(echo "$AW" | head -2)"
    fi
else
    vskip "vb_tool 未部署，跳过 AWR"
fi
# WDR 快照（状态自动判读，装与不装都对得上）
if grep -qE "^[[:space:]]*enable_wdr_snapshot[[:space:]]*=[[:space:]]*on" "$PGDATA/postgresql.conf" 2>/dev/null; then
    vpass "WDR 快照已启用（enable_wdr_snapshot=on）"
else
    vpass "WDR 快照未启用（标准化基线 off）"
fi

#--- G. OSWatcher ----------------------------------------------------------------
hdr "G. OSWatcher"
if [ "$OSW" = "on" ]; then
    P=$(pgrep -u "$DBUSER" -f "OSWatcher(\.sh|FM\.sh)" | wc -l)
    [ "$P" -ge 2 ] && vpass "OSWatcher 进程存活（$P 个）" || vfail "OSWatcher 进程未运行（$P 个）"
    RECENT=$(find "$OSW_DIR/archive" -type f -mmin -70 2>/dev/null | wc -l)
    [ "$RECENT" -gt 0 ] && vpass "archive 近 70 分钟有产出（$RECENT 个文件）" \
        || vwarn "archive 70 分钟内无新文件（可能刚部署/采样间隔未到）"
else
    vskip "oswbb 未部署，跳过"
fi

#--- H. 备份 ------------------------------------------------------------------------
hdr "H. 备份（vb_probackup）"
BBDIR="$BACKUP_ROOT/backup"
if [ "$BK" = "on" ]; then
    # v2.0.13（12-08 矩阵 .24 误报修正）：实例存在性以目录判定（backups/BACKUP）
    # ——`show --instance` 在空备份集时表头不含实例名字面量，grep 文本判不稳
    [ -d "$BBDIR/backups/BACKUP" ] && vpass "备份实例 BACKUP 存在（$BBDIR/backups/BACKUP）" \
        || vfail "备份实例缺失: $BBDIR/backups/BACKUP 不存在"
    CFG=$(as_db "vb_probackup show-config -B '$BBDIR' --instance BACKUP" </dev/null)
    RW=$(echo "$CFG" | awk -F'= *' '/^retention-window/{print $2}' | tr -d ' ')
    [ -n "$RW" ] && [ "$RW" -ge 1 ] 2>/dev/null && vpass "保留策略 retention-window=$RW 天" \
        || vwarn "retention-window 未设置（$CFG 首行: $(echo "$CFG" | head -1)）"
    check_dir "$BBDIR" 700 "备份实例目录"
else
    vskip "备份未部署（vb_backup.sh 不存在），跳过"
fi

#--- I. 参数 -------------------------------------------------------------------------
hdr "I. 参数（vsql 连通 + 关键 GUC 显式设置）"
VS=$(as_db "vsql -p $PGPORT -Atc 'select 1'" </dev/null)
[ "$(echo "$VS" | tail -1)" = "1" ] && vpass "vsql 本地连通" || vfail "vsql 连通失败: $(echo "$VS" | head -2)"
for g in shared_buffers max_connections work_mem; do
    V=$(as_db "vsql -p $PGPORT -Atc 'show $g'" </dev/null | tail -1)
    grep -Eq "^[[:space:]]*${g}[[:space:]]*=" "$PGDATA/postgresql.conf" 2>/dev/null \
        && vpass "$g = $V（conf 显式设置）" \
        || vwarn "$g = $V（conf 未显式设置，标准化参数未落位？）"
done

#--- J. stats tmpfs -------------------------------------------------------------------
hdr "J. stats tmpfs"
# v2.0.13（12-08 用户补）：同时校验【目录授权】与【参数指向】——目录属主正确
# 但 stats_temp_directory 参数没配/指向别处，运行期统计仍写不进（pgstat.tmp
# 报错族）。两轴独立判：目录挂载/属主/自启 + 参数生效值。
STATS_DIR_CONF=$(as_db "vsql -p $PGPORT -Atc 'show stats_temp_directory;'" </dev/null | tail -1)
STATS_DIR="${STATS_DIR_CONF:-/stat_tmp/pg_stat_tmp}"   # 未配置时引擎用默认
if [ -d /stat_tmp ]; then
    # 多实例共存：/stat_tmp 是全局唯一挂载点——属主是同机另一实例时（本实例
    # 未配置 statsDir），挂载/未挂载都归别人管，整体 SKIP 不背锅（12-08 矩阵
    # S1 共存场景误报修正）。只有属主=本实例时才校验挂载与自启。
    SO=$(owner_of /stat_tmp)
    if [ "$SO" != "$DBUSER" ]; then
        vskip "/stat_tmp 属 $SO（其它实例持有；本实例未配 stats 目录则正常）"
    else
        mountpoint -q /stat_tmp && vpass "/stat_tmp 已挂载 tmpfs" || vfail "/stat_tmp 目录存在但未挂载"
        vpass "/stat_tmp 属主 $DBUSER"
        systemctl is-enabled "set_tmpfs_owner_$DBUSER" >/dev/null 2>&1 \
            && vpass "set_tmpfs_owner_$DBUSER.service 开机自启" || vwarn "set_tmpfs_owner_$DBUSER.service 未启用"
    fi
else
    vskip "/stat_tmp 不存在（statsDir 未部署）"
fi
# 参数生效值 = show stats_temp_directory；目录授权以该路径的父目录链为准
if [ -n "$STATS_DIR_CONF" ]; then
    vpass "stats_temp_directory = $STATS_DIR_CONF（显式配置）"
else
    vwarn "stats_temp_directory 未显式配置（引擎默认 $STATS_DIR）——statsDir 流程装过则应已写 conf"
fi
STAT_PARENT=$(dirname "$STATS_DIR" 2>/dev/null)
if [ -n "$STAT_PARENT" ] && [ -d "$STAT_PARENT" ]; then
    PO=$(owner_of "$STAT_PARENT")
    if [ "$PO" = "$DBUSER" ]; then
        vpass "统计目录 $STAT_PARENT 属主 $DBUSER（授权正确）"
        # 统计目录本身（引擎自建 pg_stat_tmp 子目录）一并核
        if [ -d "$STATS_DIR" ]; then
            CO=$(owner_of "$STATS_DIR")
            if [ "$CO" = "$DBUSER" ]; then
                vpass "统计子目录 $STATS_DIR 属主 $DBUSER"
            else
                vfail "统计子目录 $STATS_DIR 属主=$CO（期望 $DBUSER）"
            fi
        else
            vwarn "统计子目录 $STATS_DIR 不存在（引擎首次写入时自建；属主依赖父目录 tmpfs 挂载属主）"
        fi
    else
        # 父目录不属本实例（共存形态：/stat_tmp 是全局唯一挂载点，由同机另一
        # 实例持有）——本实例的统计目录对它无效，整体 SKIP 不误判（12-09 矩阵
        # S1 共存实例实锤：vastbase1 的 /stat_tmp 属主是 vastbase，判 FAIL 是
        # 误报——本实例没配 stats 目录，用不着 /stat_tmp）
        if [ "$PO" = "root" ]; then
            vskip "统计目录 $STAT_PARENT 属主=root（非本实例持有；本实例未配 stats 目录则正常）"
        else
            vfail "统计目录 $STAT_PARENT 属主=$PO（期望 $DBUSER）——运行期 pgstat.tmp 将 Permission denied"
        fi
    fi
else
    vfail "统计目录父链 $STAT_PARENT 不存在——stats_temp_directory 指向了不存在的路径"
fi
# v2.0.13（12-09 用户补）：集群环境统计目录主备节点都要验——主节点单看自己
# 不够：备节点可能没配 stats_temp_directory 或 /stat_tmp 属主错，备库运行期
# 同样会 pgstat.tmp Permission denied。用 --peers "ip1,ip2" 从主节点免密探测
# 各备节点（ssh 不通只 WARN，不误判本机）。
if [ -n "$PEERS" ]; then
    for peer in $(echo "$PEERS" | tr ',' ' '); do
        [ "$peer" = "$(hostname -I 2>/dev/null | awk '{print $1}')" ] && continue
        # 先判该节点是否真有 DN 实例——CM-only 节点（3cm2dn 的第三个 CM）没有
        # 数据目录/统计目录，核对它必然误报（12-09 实测：CM-only 机无
        # /stat_tmp、非 stats_temp_directory 属正常形态）。
        # R1-T8 修正（12-16）：原写法两处失效——①`-u $(id -un)`=root 而 DN 进程
        # 属 DBUSER，本就匹配不到真进程；②pgrep -f 会自匹配远端 bash -c 包装
        # 进程（其命令行含模式串原文）→ 守卫永真。R1-F03/F06/F09 .25(CM-only
        # 被产品下发 /stat_tmp root 属主) 误 FAIL 实锤。改字符类 [ ] 阻断自匹配
        # + 去 -u 过滤（DN 进程属 DBUSER 而非 root）。
        P_DN=$(timeout 20 ssh -o BatchMode=yes -o StrictHostKeyChecking=no "$peer" \
            "pgrep -f 'bin/vastbase[ ].*-D' >/dev/null 2>&1 && echo HAS_DN || echo NO_DN" 2>&1 | tail -1)
        if [ "$P_DN" != "HAS_DN" ]; then
            vskip "节点 $peer 无 DN 实例（CM-only）——统计目录不适用"
            continue
        fi
        P_OUT=$(timeout 25 ssh -o BatchMode=yes -o StrictHostKeyChecking=no "$peer" \
            "stat -Lc '%U' $STAT_PARENT 2>/dev/null; stat -Lc '%U' $STATS_DIR 2>/dev/null; \
             grep -hE '^[[:space:]]*stats_temp_directory' \$(ls -d /data*/vastdata/postgresql.conf 2>/dev/null | head -1) 2>/dev/null" 2>&1)
        if ! echo "$P_OUT" | grep -q .; then
            vwarn "备节点 $peer 探测失败（ssh 不通/无权限）——其统计目录未核对"
            continue
        fi
        P_PARENT_OWNER=$(echo "$P_OUT" | sed -n 1p | grep -v 'Killed by signal' || true)
        P_SUB_OWNER=$(echo "$P_OUT" | sed -n 2p | grep -v 'Killed by signal' || true)
        P_CONF=$(echo "$P_OUT" | sed -n 3p | grep -v 'Killed by signal' || true)
        if [ -n "$P_PARENT_OWNER" ]; then
            [ "$P_PARENT_OWNER" = "$DBUSER" ] \
                && vpass "备节点 $peer 统计目录 $STAT_PARENT 属主 $DBUSER" \
                || vfail "备节点 $peer 统计目录 $STAT_PARENT 属主=$P_PARENT_OWNER（期望 $DBUSER）"
        fi
        if [ -n "$P_SUB_OWNER" ]; then
            [ "$P_SUB_OWNER" = "$DBUSER" ] \
                && vpass "备节点 $peer 统计子目录属主 $DBUSER" \
                || vfail "备节点 $peer 统计子目录属主=$P_SUB_OWNER（期望 $DBUSER）"
        fi
        if [ -n "$P_CONF" ]; then
            vpass "备节点 $peer 已配 stats_temp_directory（$(echo "$P_CONF" | sed 's/.*= *//')）"
        else
            vwarn "备节点 $peer 未见 stats_temp_directory 配置（未显式配=用引擎默认）"
        fi
    done
fi

#--- K. vb_tool / vbadmin ----------------------------------------------------------------
hdr "K. vb_tool / vbadmin"
if [ "$VT" = "on" ]; then vpass "vb_tool 已部署（$DBHOME/vb_tool 可执行）"; else vskip "vb_tool 未部署"; fi
ROLE=$(as_db "vsql -p $PGPORT -Atc \"select 1 from pg_roles where rolname='vbadmin'\"" </dev/null | tail -1)
[ "$ROLE" = "1" ] && vpass "vbadmin 角色存在" || vwarn "vbadmin 角色不存在（未启用 vbadmin 流程则正常）"

#--- 汇总 ------------------------------------------------------------------------------
echo
echo "=============================================="
echo "验收汇总: PASS=$PASS  FAIL=$FAIL  WARN=$WARN  SKIP=$SKIP"
if [ "$FAIL" -gt 0 ]; then
    echo "结论: ✗ 存在 $FAIL 项 FAIL —— 安装结果与设计不符，需修复后复验"
    exit 1
fi
[ "$WARN" -gt 0 ] && echo "结论: ✓ 核心项全部落位（含 $WARN 项 WARN，建议关注）" \
                  || echo "结论: ✓ 全部通过"
exit 0
