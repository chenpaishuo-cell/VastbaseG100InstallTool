#!/bin/bash
#===============================================================================
# vb_check.sh —— VastBase G100 节点健康检查
#   1) 运行状态 / 拓扑   集群 / 单机 1cm1dn / 单机 1dn(仅 dn)；集群概览取自主节点
#   2) 磁盘空间          各节点 df -h + 高水位(>=80%)（分组展示）
#   3) 备份状态          各节点 vb_probackup show + 保留策略（分组展示）
#   4) license 时间/状态  各节点 show license_path -> vb_licensetool --dump（分组展示）
#   集群自动 fan-out 到所有节点（主+备），按检查项分组；单节点只看本机。
#   数据库用户自动识别（从运行进程反查），非默认账号无需传参。
#
# 用法:
#   ./vb_check.sh               # 自动识别数据库用户；集群查所有节点（建议 root 运行）
#   ./vb_check.sh vb308         # 指定数据库用户
#   ./vb_check.sh --local       # 只看本节点（不 fan-out）
#   ./vb_check.sh -h            # 帮助
#===============================================================================

set -u

SELF="$0"
DBUSER=""
DO_FANOUT=1
CHECK_TYPE=""

for _a in "$@"; do
    case "$_a" in
        --disk)    CHECK_TYPE="disk" ;;
        --backup)  CHECK_TYPE="backup" ;;
        --license) CHECK_TYPE="license" ;;
        --local)   DO_FANOUT=0 ;;
        --all)     DO_FANOUT=1 ;;        # 向后兼容（现已默认 fan-out）
        -h|--help) sed -n '2,22p' "$SELF" | sed 's/^# \{0,1\}//'; exit 0 ;;
        -*) echo "[错误] 未知参数: $_a"; exit 2 ;;
        *) DBUSER="$_a" ;;
    esac
done

#--- 数据库用户自动识别 --------------------------------------------------------
# 无参数时：从正在运行的 VastBase 进程反查属主（vb_initdb/gs_install 形态均可）；
# 找不到则回退 vastbase；多实例共存时列出让用户显式指定。
if [ -z "$DBUSER" ]; then
    CANDIDATES=$(ps -eo user:32,cmd | grep -E '/vasthome[^ ]*/bin/(vastbase|has_server|om_monitor) ' \
        | grep -v grep | awk '$1 != "root" {print $1}' | sort -u)
    N=$(echo "$CANDIDATES" | grep -c .)
    if [ "$N" -gt 1 ]; then
        echo "[提示] 检测到多个 VastBase 实例用户，请显式指定其一:"
        for u in $CANDIDATES; do echo "    ./vb_check.sh $u"; done
        exit 2
    fi
    if [ "$N" -eq 1 ]; then
        DBUSER="$CANDIDATES"
    else
        DBUSER="vastbase"
    fi
fi

DBHOME="/home/$DBUSER"

#--- 环境自举 ----------------------------------------------------------------
if [ ! -f "$DBHOME/.Vastbase" ]; then
    echo "[错误] 找不到 $DBHOME/.Vastbase —— $DBUSER 可能不是 VastBase 用户"
    echo "       可用参数显式指定: ./vb_check.sh <数据库用户名>"
    exit 1
fi
GAUSSHOME=$(grep -E '^export GAUSSHOME=' "$DBHOME/.Vastbase" | head -1 | cut -d= -f2)
PGDATA=$(grep -E '^export PGDATA=' "$DBHOME/.Vastbase" | head -1 | cut -d= -f2)
PGPORT=$(grep -E '^export PGPORT=' "$DBHOME/.Vastbase" | head -1 | cut -d= -f2)

as_db() {
    local cmd="$1"
    if [ "$(id -un)" = "$DBUSER" ]; then
        bash -c "source '$DBHOME/.Vastbase' 2>/dev/null; $cmd" 2>&1
    else
        su - "$DBUSER" -c "source ~/.Vastbase 2>/dev/null; $cmd" 2>&1
    fi
}

#--- vsql 连接加固：默认 → localhost → 127.0.0.1 ------------------------------
# .Vastbase 的 PGHOST 可能指向不存在/不监听的 socket 目录（如 /data/tmp），
# 依次降级重试；全部失败返回空（调用方走免登录兜底）。
vsql_q() {
    local q="$1" out
    out=$(as_db "vsql -d postgres -At -c \"$q\" 2>/dev/null" | tr -d '\r' | grep -v '^$' | head -1)
    if [ -z "$out" ]; then
        out=$(as_db "vsql -h 127.0.0.1 -d postgres -At -c \"$q\" 2>/dev/null" | tr -d '\r' | grep -v '^$' | head -1)
    fi
    echo "$out"
}

#--- 单项检查 ----------------------------------------------------------------
check_disk() {
    echo "  ---- 磁盘 (df -h) ----"
    df -h
    echo "  ---- 高水位(>=80%) ----"
    HIGH=$(df -h | awk 'NR>1 && $5+0 >= 80 {print "    "$1" ("$6") 使用率 "$5}')
    if [ -n "$HIGH" ]; then echo "$HIGH"; else echo "    无"; fi
}

check_backup() {
    echo "  ---- 备份 ----"
    BACKUP_SCRIPT="$DBHOME/vbbackup/vb_backup.sh"
    if [ -f "$BACKUP_SCRIPT" ]; then
        bp=$(grep -E '^backup_path=' "$BACKUP_SCRIPT" | head -1 | sed -E 's/^backup_path=//; s/"//g')
        inst=$(grep -E '^instance_name=' "$BACKUP_SCRIPT" | head -1 | sed -E 's/^instance_name=//; s/"//g')
        bp=${bp:-'(空)'}
        inst=${inst:-BACKUP}
        echo "    备份脚本: $BACKUP_SCRIPT"
        echo "    备份目录: $bp    实例: $inst"
        as_db "vb_probackup show -B '$bp' --instance '$inst'" | sed 's/^/    /'
        echo "    ---- 保留策略 (show-config) ----"
        as_db "vb_probackup show-config -B '$bp' --instance '$inst'" \
            | grep -E 'retention-redundancy|retention-window|compress-algorithm|compress-level|wal-depth' \
            | sed 's/^/    /'
    else
        echo "    (未找到 $BACKUP_SCRIPT，本节点无自动备份)"
    fi
}

check_license() {
    echo "  ---- License ----"
    # 1) SQL 路径（最权威）；2) 失败时免登录兜底：直接读 postgresql.conf
    LIC_PATH=$(vsql_q "show license_path")
    LIC_SRC="(SQL)"
    if [ -z "$LIC_PATH" ]; then
        if [ -n "$PGDATA" ] && [ -f "$PGDATA/postgresql.conf" ]; then
            _c=$(grep -E '^[[:space:]]*license_path' "$PGDATA/postgresql.conf" \
                | tail -1 | sed -E "s/^[[:space:]]*license_path[[:space:]]*=[[:space:]]*//; s/^'//; s/'.*//; s/^[\"']//; s/[\"']$//")
            if [ -n "$_c" ]; then LIC_PATH="$_c"; LIC_SRC="(conf 兜底)"; fi
        fi
    fi
    case "$LIC_PATH" in
      /*)
        echo "    license_path = $LIC_PATH $LIC_SRC"
        if [ -f "$LIC_PATH" ]; then
            as_db "vb_licensetool --dump=$LIC_PATH" | sed 's/^/    /'
        else
            echo "    (license 文件不存在：未安装正式 license 或仅有临时 license)"
        fi
        ;;
      *)
        echo "    (无法获取 license_path：vsql 连接失败且 conf 兜底未命中 ——"
        echo "     非 DN 节点、数据库未启动，或 PGHOST socket 目录异常)"
        ;;
    esac
}

#--- 拓扑探测（设置全局 CM_OUT/NODES/STATE/NODE_NAMES/PRIMARY/TOPO_IS_CLUSTER/HAS_CM_BINARY）---
detect_topology() {
    TOPO_IS_CLUSTER=0
    NODE_NAMES=""
    PRIMARY=""
    NODES=0
    STATE=""
    HAS_CM_BINARY=0
    [ -x "$GAUSSHOME/bin/cm_ctl" ] && HAS_CM_BINARY=1
    CM_OUT=$(as_db 'cm_ctl query -Cvd')
    if echo "$CM_OUT" | grep -q 'cluster_state'; then
        NODES=$(echo "$CM_OUT" | sed -n '/CMServer State/,/Cluster State/p' | grep -c 'cm_server')
        STATE=$(echo "$CM_OUT" | grep 'cluster_state' | head -1 | sed 's/.*:[[:space:]]*//')
        NODE_NAMES=$(echo "$CM_OUT" | sed -n '/CMServer State/,/Cluster State/p' | grep 'cm_server' | awk '{print $2}')
        PRIMARY=$(echo "$CM_OUT" | sed -n '/CMServer State/,/Cluster State/p' | grep 'cm_server' | grep -i 'Primary' | awk '{print $2}' | head -1)
        if [ "$NODES" -ge 2 ]; then
            TOPO_IS_CLUSTER=1
        fi
    fi
}

#--- 远程执行单项检查（脚本自身 pipe 到远程；剥掉 SSH 登录 banner）-----------
run_remote_check() {
    local check="$1" node="$2" marker="$3"
    local ssh_cmd="ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=8 '$node' 'bash -s -- --$check' '$DBUSER'"
    {
        if [ "$(id -un)" = "$DBUSER" ]; then
            eval "$ssh_cmd" < "$SELF" 2>&1
        else
            su - "$DBUSER" -c "$ssh_cmd" < "$SELF" 2>&1
        fi
    } | sed -n "/$marker/,\$p"
}

run_one_check() {
    case "$1" in
        disk)    check_disk ;;
        backup)  check_backup ;;
        license) check_license ;;
    esac
}

# 遍历所有节点执行某项检查（本机直接跑，远程 SSH；按 NODE_NAMES 顺序）
all_nodes_check() {
    local check="$1" marker="$2"
    SELF_NAMES=" $(hostname) $(hostname -s) localhost "
    SELF_IPS=" $(hostname -I 2>/dev/null) "
    for node in $NODE_NAMES; do
        ip=$(getent ahostsv4 "$node" 2>/dev/null | awk '{print $1}' | head -1)
        self_tag=""
        case "$SELF_NAMES" in *" $node "*) self_tag=" [本机]" ;; esac
        case "$SELF_IPS" in *" $ip "*) self_tag=" [本机]" ;; esac
        echo "  ---- $node${ip:+ ($ip)}${self_tag} ----"
        if [ -n "$self_tag" ]; then
            run_one_check "$check"
        else
            run_remote_check "$check" "$node" "$marker"
        fi
    done
}

#===============================================================================
# 主流程
#===============================================================================

# 远程单项模式（fan-out 用）：只跑对应检查，避免递归
if [ -n "$CHECK_TYPE" ]; then
    run_one_check "$CHECK_TYPE"
    exit 0
fi

echo "================================================================"
echo " VastBase 健康检查  主机: $(hostname)  用户: $DBUSER"
echo " 时间: $(date '+%Y-%m-%d %H:%M:%S')"
echo "================================================================"
echo " GAUSSHOME=$GAUSSHOME"
echo " PGDATA=${PGDATA:-'(无，可能为 CM-only 节点)'}   PGPORT=${PGPORT:-'-'}"

#--- 1. 拓扑 ---
echo ""
echo "【1】运行状态 / 拓扑"
detect_topology

# 集群概览优先从主节点取权威 cm_ctl（cm_ctl 连本机 cm_server，主节点视角最权威）
CM_SOURCE="本机"
if [ "$TOPO_IS_CLUSTER" = "1" ] && [ -n "$PRIMARY" ] \
   && [ "$PRIMARY" != "$(hostname)" ] && [ "$PRIMARY" != "$(hostname -s)" ]; then
    _pc=$(as_db "ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=8 '$PRIMARY' 'source ~/.Vastbase 2>/dev/null && cm_ctl query -Cvd'")
    if echo "$_pc" | grep -q 'cluster_state'; then
        CM_OUT=$(echo "$_pc" | sed -n '/CMServer State/,$p')
        STATE=$(echo "$_pc" | grep 'cluster_state' | head -1 | sed 's/.*:[[:space:]]*//')
        CM_SOURCE="主节点 $PRIMARY"
    fi
fi

# 本机 cm_ctl 也剥掉可能的前置登录 banner（UOS 等会打 motd）
CM_OUT=$(echo "$CM_OUT" | sed -n '/CMServer State/,$p')

# DN 主节点：datanode 当前角色为 Primary 的节点（failover 后可能与 CM 主不同）
if [ "$TOPO_IS_CLUSTER" = "1" ]; then
    DN_PRIMARY=$(echo "$CM_OUT" | sed -n '/Datanode State/,$p' \
        | grep -oE '[^ ]+ [0-9]+ [^ ]+ [PS] Primary' | awk '{print $1}' | head -1)
    [ -z "$DN_PRIMARY" ] && DN_PRIMARY="$PRIMARY"
fi

if [ "$TOPO_IS_CLUSTER" = "1" ]; then
    echo "  拓扑      : 集群（${NODES} 节点）"
    [ -n "$PRIMARY" ] && echo "  主节点(CM): $PRIMARY"
    [ -n "$DN_PRIMARY" ] && echo "  DN 主节点 : $DN_PRIMARY"
    echo "  集群状态  : $STATE"
    echo "  概览来源  : $CM_SOURCE"
    echo "  ---- cm_ctl query -Cvd ----"
    echo "$CM_OUT" | sed 's/^/    /'
elif echo "$CM_OUT" | grep -q 'cluster_state'; then
    echo "  拓扑    : 单机 1cm1dn（单节点含 CM）"
    echo "  集群状态: $STATE"
    echo "  ---- cm_ctl query -Cvd ----"
    echo "$CM_OUT" | sed 's/^/    /'
else
    if [ "$HAS_CM_BINARY" = "1" ]; then
        echo "  拓扑: CM 托管节点（集群/1cm1dn），cm_ctl 查询失败（CM 可能未启动）"
    else
        echo "  拓扑: 单机 1dn（无 CM，vb_initdb 部署）"
    fi
    as_db "vb_ctl status -D '$PGDATA'" | sed 's/^/    /'
    if [ "$HAS_CM_BINARY" = "0" ] && systemctl cat vastbase.service >/dev/null 2>&1; then
        echo "  ---- systemctl status vastbase ----"
        systemctl status vastbase --no-pager 2>&1 | sed 's/^/    /' | head -12
    fi
fi

#--- 2/3/4. 节点详情（集群按检查项分组 fan-out）---
if [ "$TOPO_IS_CLUSTER" = "1" ] && [ "$DO_FANOUT" = "1" ]; then
    echo ""
    echo "【2】磁盘空间（各节点）"
    all_nodes_check disk "磁盘 (df -h)"

    echo ""
    echo "【3】备份状态（各节点）"
    all_nodes_check backup "备份"

    echo ""
    echo "【4】License（各节点）"
    all_nodes_check license "License"
else
    echo ""
    echo "【2】磁盘空间"
    check_disk
    echo ""
    echo "【3】备份状态"
    check_backup
    echo ""
    echo "【4】License 时间 / 状态"
    check_license
fi

echo ""
echo "================================================================"
echo " 检查完成"
echo "================================================================"
