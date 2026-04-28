#!/bin/bash
#功能：1、自动配置好备份 2、执行创建全量和增量 3、创建每日备份crontab任务
#注意事项：1）确保数据库用户（如 vastbase）有权限访问相关目录和命令：BACKUP_DIR 和BACKUP_LOG_PATH。
#          2）使用root或数据库用户(如vastbase)执行本脚本；多次执行本脚本，不会清理之前配置过的crontab的内容。
#          3）备份策略（如全备时间、保留天数等）可以根据需求调整变量值。
#          4）仅限还未上生产运行的环境，不然的话谨慎使用，因为有清理备份目录的操作。 
#AUthor：HJQ、ZGA
#使用方法：根据需要，使用root或vastbase用户执行脚本，一键完成备份部署，sh autobackup.sh
#如果是单机，直接执行1次，如果是集群，每个节点都配置备份的话，先在主库执行本脚本，再在备库执行

# 获取脚本所在目录
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
# 引入同目录下的config.conf文件
source "${SCRIPT_DIR}/dbconfig.conf"

# 颜色参数（需要在 log 函数之前定义）
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

# 日志函数（需要在 load_environment 之前定义）
log() {
    local level=$1
    local message=$2
    local timestamp=$(date +"%Y-%m-%d %H:%M:%S")

    case $level in
        error) echo -e "${RED}[ERROR] $timestamp - $message${NC}" ;;
        warn) echo -e "${YELLOW}[WARN] $timestamp - $message${NC}" ;;
        info) echo -e "${GREEN}[INFO] $timestamp - $message${NC}" ;;
        *) echo "[$level] $timestamp - $message" ;;
    esac
}

# 优化环境变量加载函数
load_environment() {
    local user_home="/home/$USERNAME"
    local vastbase_rc="$user_home/.Vastbase"
    local bashrc="$user_home/.bashrc"
    
    # 优先加载 .Vastbase（HAS模式）
    if [ -f "$vastbase_rc" ]; then
        log "info" "加载环境变量: $vastbase_rc"
        source "$vastbase_rc" 2>/dev/null || log "warn" "加载 $vastbase_rc 时出现警告"
    fi
    
    # 然后加载 .bashrc（单机模式或补充环境变量）
    if [ -f "$bashrc" ]; then
        log "info" "加载环境变量: $bashrc"
        source "$bashrc" 2>/dev/null || log "warn" "加载 $bashrc 时出现警告"
    fi
    
    # 验证关键环境变量和命令
    if [ -z "$GAUSSHOME" ] && [ -z "$HOME_SITE" ]; then
        log "warn" "未检测到 GAUSSHOME 或 HOME_SITE 环境变量，尝试从配置推断"
        if [ -n "$HOME_SITE" ]; then
            export GAUSSHOME="$HOME_SITE"
            export PATH="$HOME_SITE/bin:$PATH"
            export LD_LIBRARY_PATH="$HOME_SITE/lib:$LD_LIBRARY_PATH"
            log "info" "已设置 GAUSSHOME=$GAUSSHOME"
        fi
    fi
    
    # 验证关键命令是否可用
    local missing_commands=()
    if ! command -v vb_probackup &>/dev/null; then
        missing_commands+=("vb_probackup")
    fi
    
    if [ ${#missing_commands[@]} -gt 0 ]; then
        log "warn" "以下命令未找到: ${missing_commands[*]}"
        log "warn" "请确保环境变量已正确加载，或手动设置 PATH 和 LD_LIBRARY_PATH"
        log "info" "当前 PATH: $PATH"
        log "info" "当前 GAUSSHOME: ${GAUSSHOME:-未设置}"
        log "info" "当前 HOME_SITE: ${HOME_SITE:-未设置}"
    else
        log "info" "环境变量加载成功，关键命令已就绪"
    fi
}

# 加载环境变量
load_environment

BACKUP_DIR="$BACKUP_DIR/backup"

###开始执行配置备份工作
# 检查当前用户权限
check_user() {
  if [ "$(whoami)" == "root" ]; then
    log "info" "Running as root. Switching to database user: $USERNAME."

    # 如果用root用户，则切换到数据库目录下执行
    SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
    SCRIPT_NAME="$(basename "$0")"
    SCRIPT_PATH="$SCRIPT_DIR/$SCRIPT_NAME"

    # 最佳方案：移动到用户空间
    USER_HOME=$(getent passwd "$USERNAME" | cut -d: -f6)
    SAFE_DIR="$USER_HOME/db_scripts"


    mkdir -p "$SAFE_DIR"
    cp -a "$SCRIPT_PATH" "$SAFE_DIR/"
    cp -a "$SCRIPT_DIR/dbconfig.conf" "$SAFE_DIR/"

    chown -R $USERNAME:$USERNAME "$SAFE_DIR" "$BACKUP_DIR"  "$BACKUP_LOG_PATH"
    
    log "info" "已将脚本移动到安全目录: $SAFE_DIR"
    su - "$USERNAME" -c "cd \"$SAFE_DIR\" && ./\"$SCRIPT_NAME\""
    
    exit 0
  elif [ "$(whoami)" != "$USERNAME" ]; then
    log "error" "This script must be run as root or $USERNAME."
    exit 1
  fi
}


# 清理 backup 脚本添加的 crontab 任务（不影响其他定时任务）
cleanup_crontab() {
    log "info" "开始清理 backup 脚本添加的 crontab 任务"
    
    # 检查是否有 crontab
    if ! crontab -l 2>/dev/null >/dev/null; then
        log "info" "当前用户没有 crontab 任务，无需清理"
        return 0
    fi
    
    # 获取当前 crontab 内容
    local current_crontab=$(crontab -l 2>/dev/null)
    local backup_task_pattern="vb_backup.sh"
    
    # 检查是否包含 backup 脚本的任务（使用更精确的匹配）
    if echo "$current_crontab" | grep -q "$backup_task_pattern"; then
        log "info" "检测到 backup 脚本的 crontab 任务"
        
        # 统计要删除的任务数量
        local backup_task_count=$(echo "$current_crontab" | grep -c "$backup_task_pattern" || echo "0")
        log "info" "找到 $backup_task_count 个 backup 相关的 crontab 任务"
        
        # 过滤掉包含 vb_backup.sh 的行，保留其他任务
        # 同时保留注释行和空行（如果存在）
        local new_crontab=$(echo "$current_crontab" | grep -v "$backup_task_pattern")
        
        # 如果还有其他任务，更新 crontab；否则清空 crontab
        if [ -n "$new_crontab" ]; then
            # 使用临时文件来更新 crontab，更安全
            local temp_crontab=$(mktemp)
            echo "$new_crontab" > "$temp_crontab"
            crontab "$temp_crontab"
            local crontab_result=$?
            rm -f "$temp_crontab"
            
            if [ $crontab_result -eq 0 ]; then
                log "info" "已清理 $backup_task_count 个 backup 脚本的 crontab 任务，其他任务已保留"
                log "info" "当前剩余的 crontab 任务："
                crontab -l 2>/dev/null | grep -v "^#" | grep -v "^$" | while read line; do
                    log "info" "  $line"
                done
            else
                log "error" "清理 crontab 任务失败"
                return 1
            fi
        else
            # 如果没有其他任务，清空 crontab
            crontab -r 2>/dev/null
            if [ $? -eq 0 ]; then
                log "info" "已清理所有 crontab 任务（仅包含 backup 任务）"
            else
                log "warn" "清空 crontab 失败，可能 crontab 已为空"
            fi
        fi
    else
        log "info" "未检测到 backup 脚本的 crontab 任务，无需清理"
    fi
    
    return 0
}

# 清理旧状态
cleanup_old_state() {
    log "info" "开始清理旧状态"
    
    # 只有当BACKUP_DIR下同时存在backups和wal目录时才删除
    if [ -d "$BACKUP_DIR" ] && \
       [ -d "$BACKUP_DIR/backups" ] && \
       [ -d "$BACKUP_DIR/wal" ]; then
        log "warn" "检测到备份目录已存在: $BACKUP_DIR"
        log "warn" "目录包含 backups 和 wal 子目录"
        read -p "$(echo -e '\033[33m是否删除现有备份目录? (y/Y 确认): \033[0m')" -n 1 -r
        echo    # 换行
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            rm -rf "$BACKUP_DIR"
            rm -rf "$BACKUP_LOG_PATH"
            log "info" "已删除 $BACKUP_DIR 和 $BACKUP_LOG_PATH"
            
            # 删除备份目录时，同时清理 crontab 任务
            log "info" "同时清理 backup 脚本的 crontab 任务"
            cleanup_crontab
        else
            log "info" "跳过删除操作，保留现有备份目录"
        fi
    fi

    # 删除旧的备份实例（如果存在）
    if command -v vb_probackup &>/dev/null; then
        if [ -d "$BACKUP_DIR" ] && vb_probackup show -B "$BACKUP_DIR" --instance "$INSTANCE_NAME" >/dev/null 2>&1; then
            log "info" "检测到旧的备份实例，正在删除: $INSTANCE_NAME"
            vb_probackup del-instance -B "$BACKUP_DIR" --instance "$INSTANCE_NAME" || {
                log "warn" "删除旧备份实例失败，可能实例不存在"
            }
        fi
    else
        log "warn" "vb_probackup 命令未找到，跳过备份实例检查"
    fi
	
    log "info" "清理完成"
}

# 初始化备份目录和实例
init_backup() {
    log "info" "开始初始化备份环境"
    
    # 验证关键命令是否可用
    if ! command -v vb_probackup &>/dev/null; then
        log "error" "vb_probackup 命令未找到，请检查环境变量是否已正确加载"
        log "error" "当前 PATH: $PATH"
        log "error" "当前 GAUSSHOME: ${GAUSSHOME:-未设置}"
        exit 1
    fi
    
    mkdir -p "$BACKUP_DIR"
    mkdir -p "$BACKUP_LOG_PATH"
    
    # 验证数据目录是否存在
    if [ ! -d "$VASTDATA_PATH" ]; then
        log "error" "数据库数据目录不存在: $VASTDATA_PATH"
        exit 1
    fi
	
    vb_probackup init -B "$BACKUP_DIR" || { 
        log "error" "初始化备份目录失败: $BACKUP_DIR"
        exit 1
    }
    
    vb_probackup add-instance -B "$BACKUP_DIR" -D "$VASTDATA_PATH" --instance "$INSTANCE_NAME" || { 
        log "error" "添加备份实例失败: $INSTANCE_NAME"
        exit 1
    }
    
    log "info" "备份目录和实例初始化完成"
}

# 修改数据库参数
modify_db_params() {
    log "info" "开始修改数据库备份参数，检查和启动归档"
    
    # 检查vb_guc命令是否存在
    if command -v vb_guc >/dev/null 2>&1; then
        log "info" "使用 vb_guc 命令修改数据库参数"
        vb_guc set -N all -c "archive_mode = on" || { 
            log "error" "启用 archive_mode 失败"
            exit 1
        }
        vb_guc reload -N all -c "archive_dest = '$BACKUP_DIR/wal/$INSTANCE_NAME/'" || { 
            log "error" "设置 archive_dest 失败"
            exit 1
        }
        vb_guc reload -N all -c "enable_cbm_tracking = on" || { 
            log "error" "启用 enable_cbm_tracking 失败"
            exit 1
        }
        log "info" "数据库参数已通过 vb_guc 修改完成"
    elif command -v vsql >/dev/null 2>&1; then
        # 没有vb_guc命令，通过vsql检查并修改参数
        log "warn" "vb_guc 命令未找到，通过 vsql 检查并修改 postgresql.conf"
        
        # 验证 postgresql.conf 文件是否存在
        if [ ! -f "$VASTDATA_PATH/postgresql.conf" ]; then
            log "error" "postgresql.conf 文件不存在: $VASTDATA_PATH/postgresql.conf"
            exit 1
        fi
        
        # 检查archive_mode
        CURRENT_ARCHIVE_MODE=$(vsql -U $USERNAME -p $PGPORT -d vastbase -At -c "SHOW archive_mode;" 2>/dev/null)
        if [ "$CURRENT_ARCHIVE_MODE" != "on" ]; then
            log "info" "archive_mode 未启用，正在修改 postgresql.conf"
            sed -i "s/^#*archive_mode =.*/archive_mode = on/" "$VASTDATA_PATH/postgresql.conf"
            log "info" "archive_mode 已设置为 on"
        else
            log "info" "archive_mode 已启用"
        fi
        
        # 检查archive_dest
        DESIRED_ARCHIVE_DEST="$BACKUP_DIR/wal/$INSTANCE_NAME/"
        CURRENT_ARCHIVE_DEST=$(vsql -U $USERNAME -p $PGPORT -d vastbase -At -c "SHOW archive_dest;" 2>/dev/null)
        if [ "$CURRENT_ARCHIVE_DEST" != "$DESIRED_ARCHIVE_DEST" ]; then
            log "info" "archive_dest 配置不正确，正在修改 postgresql.conf"
            sed -i "s|^#*archive_dest =.*|archive_dest = '$DESIRED_ARCHIVE_DEST'|" "$VASTDATA_PATH/postgresql.conf"
            log "info" "archive_dest 已设置为: $DESIRED_ARCHIVE_DEST"
        else
            log "info" "archive_dest 配置正确"
        fi
        
        # 检查enable_cbm_tracking
        CURRENT_CBM_TRACKING=$(vsql -U $USERNAME -p $PGPORT -d vastbase -At -c "SHOW enable_cbm_tracking;" 2>/dev/null)
        if [ "$CURRENT_CBM_TRACKING" != "on" ]; then
            log "info" "enable_cbm_tracking 未启用，正在修改 postgresql.conf"
            sed -i "s/^#*enable_cbm_tracking =.*/enable_cbm_tracking = on/" "$VASTDATA_PATH/postgresql.conf"
            log "info" "enable_cbm_tracking 已设置为 on"
        else
            log "info" "enable_cbm_tracking 已启用"
        fi
        
        log "warn" "通过 postgresql.conf 修改的参数需要重启数据库才能生效"
        log "warn" "请手动重启数据库以使更改生效"
    else
        log "error" "未找到 vb_guc 或 vsql 命令，无法修改数据库参数"
        log "error" "请确保环境变量已正确加载"
        exit 1
    fi
}

# 验证备份功能
validate_backup() {
    log "info" "开始验证备份功能（全备和增备测试）"
    
    # 验证 vsql 命令是否可用
    if ! command -v vsql &>/dev/null; then
        log "warn" "vsql 命令未找到，跳过备份验证"
        return 0
    fi
    
    log "info" "执行全备测试"
    vb_probackup backup -B "$BACKUP_DIR" --instance "$INSTANCE_NAME" -d vastbase -p "$PGPORT" -b full -j "$JOB_NUM" || { 
        log "error" "全备验证失败"
        exit 1
    }
    
    log "info" "执行增量备份测试"
    vb_probackup backup -B "$BACKUP_DIR" --instance "$INSTANCE_NAME" -d vastbase -p "$PGPORT" -b ptrack -j "$JOB_NUM" || { 
        log "error" "增量备份验证失败"
        exit 1
    }
    
    log "info" "备份功能验证完成"
}


create_backup_script() {
    log "info" "创建备份shell脚本"
    cat <<'EOF' > "$BACKUP_LOG_PATH/vb_backup.sh"
#!/bin/bash

# 优化环境变量加载函数
load_backup_environment() {
    local user_home="$HOME"
    local vastbase_rc="$user_home/.Vastbase"
    local bashrc="$user_home/.bashrc"
    
    # 优先加载 .Vastbase（HAS模式）
    if [ -f "$vastbase_rc" ]; then
        source "$vastbase_rc" 2>/dev/null
    fi
    
    # 然后加载 .bashrc（单机模式或补充环境变量）
    if [ -f "$bashrc" ]; then
        source "$bashrc" 2>/dev/null
    fi
    
    # 如果环境变量仍未设置，尝试从常见路径推断
    if [ -z "$GAUSSHOME" ] && [ -z "$HOME_SITE" ]; then
        local possible_paths=(
            "/home/vastbase/vasthome"
            "/opt/vastbase"
            "$HOME/vasthome"
        )
        
        for path in "${possible_paths[@]}"; do
            if [ -d "$path/bin" ] && [ -f "$path/bin/vb_probackup" ]; then
                export GAUSSHOME="$path"
                export PATH="$path/bin:$PATH"
                export LD_LIBRARY_PATH="$path/lib:$LD_LIBRARY_PATH"
                break
            fi
        done
    fi
    
    # 验证关键命令
    if ! command -v vb_probackup &>/dev/null; then
        echo "错误: 未找到 vb_probackup 命令，请检查环境变量配置" >&2
        exit 1
    fi
}

# 加载环境变量
load_backup_environment

# 从主脚本继承的变量
backup_path="__BACKUP_DIR__"
instance_name="__INSTANCE_NAME__"
backup_log_path="__BACKUP_LOG_PATH__"
backup_log="__BACKUP_LOG__"
node_log="__BACKUP_LOG_PATH__/db_node.log"
job_num="__JOB_NUM__"
retention_window="__RETENTION_WINDOW__"
retention_redundancy="__RETENTION_REDUNDANCY__"
wal_depth="__WAL_DEPTH__"
compress_algorithm="__COMPRESS_ALGORITHM__"
compress_level="__COMPRESS_LEVEL__"

# 当前时间
cur_time=$(date +'%Y-%m-%d %H:%M:%S')
week_day=$(date +%w)
first_full_day=0  # 每周日全备

# 主备节点判断
primary_or_standby=$(vsql --pset=pager=off -q -A -t -c "select case when pg_is_in_recovery()='f' then 'primary' else 'standby' end;")

# 创建日志目录
if [ ! -d "$backup_log_path" ]; then
    mkdir -p "$backup_log_path"
fi

if [ ! -f "$node_log" ]; then
    touch "$node_log"
    echo "$cur_time,init_time,none" >> "$node_log"
fi

# 备份配置
backup_policy() {
    vb_probackup set-config -B "$backup_path" --instance "$instance_name" \
        --retention-window="$retention_window" \
        --retention-redundancy="$retention_redundancy" \
        --compress-algorithm "$compress_algorithm" \
        --compress-level "$compress_level" \
        --log-level-file=info \
        --log-directory="$backup_log_path" \
        --log-filename="full_backup-%Y%m%d.log"
}

# 全量备份
full_backup() {
    vb_probackup backup -B "$backup_path" --instance "$instance_name" \
        --stream -b full -j "$job_num"
}

# 增量备份
incre_backup() {
    vb_probackup backup -B "$backup_path" --instance "$instance_name" \
        --stream -b PTRACK -j "$job_num"
}

# 删除归档的wal文件，wal文件保留4天
delete_backup_wal() {
    vb_probackup delete -B "$backup_path" --instance "$instance_name" \
        --delete-expired \
        --delete-wal \
        --wal-depth "$wal_depth"
}

# 查看备份
show_backup() {
    vb_probackup show -B "$backup_path" --instance "$instance_name"
}

# 清理cbm信息
clean_cbm() {
    cbm_lsn=$(vb_probackup show -B "$backup_path" --instance "$instance_name" --format=json | \
              grep start-lsn | tail -1 | sed -e 's/"//g' -e 's/,//g' -e 's/ //g' | awk -F ":" '{print $2}')
    vsql vastbase --pset=pager=off -f "$backup_log" -q -A -t -c \
         "select clock_timestamp()::timestamp(0) ||',clean_cbm,'||pg_cbm_recycle_file('$cbm_lsn');"
}

yest_result=$(tail -1 "$node_log" | awk -F "," '{print $3}')

# 主库做备份,每周日做一次全备，其余为增量备份，切换后当晚做一次全备份
# 备库只做删除归档处理
backup_policy >> "$backup_log"

if [ "$primary_or_standby" == 'primary' ]; then
    if [ "$yest_result" != 'full_backup' ]; then
        week_day=$(date +%w)
        # 判断是否周日
        if [ "$week_day" == "$first_full_day" ]; then
            echo "$cur_time,Starting clean cbm info" >> "$backup_log"
            clean_cbm >> "$backup_log"
            echo "$cur_time,End clean cbm info" >> "$backup_log"
            echo "$cur_time,Starting Full Backup" >> "$backup_log"
            full_backup >> "$backup_log"
            echo "$cur_time,End Full Backup" >> "$backup_log"
            echo "$cur_time,$primary_or_standby,full_backup" >> "$node_log"
            sleep 1
            echo "$cur_time,Starting Delete Backup and Wal" >> "$backup_log"
            delete_backup_wal >> "$backup_log"
            echo "$cur_time,End Delete Backup and Wal" >> "$backup_log"
            sleep 1
            show_backup >> "$backup_log"
        else
            if [ "$yest_result" == 'incre_backup' ]; then
                echo "$cur_time,Starting clean cbm info" >> "$backup_log"
                clean_cbm >> "$backup_log"
                echo "$cur_time,End clean cbm info" >> "$backup_log"
                echo "$cur_time,Starting incremental page backup" >> "$backup_log"
                incre_backup >> "$backup_log"
                echo "$cur_time,End incremental page backup" >> "$backup_log"
                echo "$cur_time,$primary_or_standby,incre_backup" >> "$node_log"
                sleep 1
                echo "$cur_time,Starting Delete Backup and Wal " >> "$backup_log"
                delete_backup_wal >> "$backup_log"
                echo "$cur_time,End Delete Backup and Wal" >> "$backup_log"
                sleep 1
            else
                echo "$cur_time,Starting Full Backup" >> "$backup_log"
                full_backup >> "$backup_log"
                echo "$cur_time,End Full Backup" >> "$backup_log"
                echo "$cur_time,$primary_or_standby,full_backup" >> "$node_log"
                show_backup >> "$backup_log"
            fi
        fi
    else
        echo "$cur_time,Starting incremental page backup" >> "$backup_log"
        incre_backup >> "$backup_log"
        echo "$cur_time,End incremental page backup" >> "$backup_log"
        echo "$cur_time,$primary_or_standby,incre_backup" >> "$node_log"
        sleep 1
        echo "$cur_time,Starting Delete Backup and Wal" >> "$backup_log"
        delete_backup_wal >> "$backup_log"
        echo "$cur_time,End Delete Backup and Wal" >> "$backup_log"
        sleep 1
        show_backup >> "$backup_log"
    fi
else
    echo "$cur_time,Starting Delete Backup and Wal" >> "$backup_log"
    delete_backup_wal >> "$backup_log"
    echo "$cur_time,End Delete Backup and Wal" >> "$backup_log"
    echo "$cur_time,$primary_or_standby,delete_backup_wal" >> "$node_log"
    sleep 1
    show_backup >> "$backup_log"
fi
EOF

    # 替换变量占位符
    sed -i \
        -e "s|__BACKUP_DIR__|$BACKUP_DIR|g" \
        -e "s|__INSTANCE_NAME__|$INSTANCE_NAME|g" \
        -e "s|__BACKUP_LOG_PATH__|$BACKUP_LOG_PATH|g" \
        -e "s|__BACKUP_LOG__|$BACKUP_LOG|g" \
        -e "s|__JOB_NUM__|$JOB_NUM|g" \
        -e "s|__RETENTION_WINDOW__|$RETENTION_WINDOW|g" \
        -e "s|__RETENTION_REDUNDANCY__|$RETENTION_REDUNDANCY|g" \
        -e "s|__WAL_DEPTH__|$WAL_DEPTH|g" \
        -e "s|__COMPRESS_ALGORITHM__|$COMPRESS_ALGORITHM|g" \
        -e "s|__COMPRESS_LEVEL__|$COMPRESS_LEVEL|g" \
        "$BACKUP_LOG_PATH/vb_backup.sh"

    chmod +x "$BACKUP_LOG_PATH/vb_backup.sh"
    echo "Backup script created."
}




# 配置Crontab定时任务
setup_crontab() {
    log "info" "配置 crontab 定时任务"
    
    # 检查备份脚本是否存在
    if [ ! -f "$BACKUP_LOG_PATH/vb_backup.sh" ]; then
        log "error" "备份脚本不存在: $BACKUP_LOG_PATH/vb_backup.sh"
        exit 1
    fi
    
    # 检查是否已存在相同的定时任务
    if crontab -l 2>/dev/null | grep -q "$BACKUP_LOG_PATH/vb_backup.sh"; then
        log "warn" "检测到已存在相同的 crontab 任务，将添加新任务（不会删除旧任务）"
    fi
    
    # 添加定时任务
    (crontab -l 2>/dev/null; echo "0 1 * * * sh $BACKUP_LOG_PATH/vb_backup.sh >> $CRONTAB_LOG 2>&1") | crontab -
    
    if [ $? -eq 0 ]; then
        log "info" "crontab 定时任务配置成功"
    else
        log "error" "crontab 定时任务配置失败"
        exit 1
    fi
}

# 显示备份结果
show_backup_result() {
    log "info" "显示备份结果"
    
    if command -v vb_probackup &>/dev/null; then
        vb_probackup show -B "$BACKUP_DIR" --instance "$INSTANCE_NAME" || {
            log "warn" "显示备份信息时出现警告"
        }
    else
        log "warn" "vb_probackup 命令未找到，跳过备份信息显示"
    fi
    
    #log "warn" "注意：多次执行本脚本不会清理 crontab 内容，如需清理请手动执行"
    log "info" "当前 crontab 配置："
    crontab -l 2>/dev/null || log "warn" "无法读取 crontab 配置"
    
    if [ $? -eq 0 ]; then
        log "info" "备份配置完成"
        log "info" "备份脚本路径: $BACKUP_LOG_PATH/vb_backup.sh"
        log "info" "建议使用数据库用户执行以下命令检查备份脚本："
        log "info" "  sh $BACKUP_LOG_PATH/vb_backup.sh"
    else
        log "error" "显示备份结果失败"
        exit 1
    fi
}


# 主流程
main() {
    log "info" "========== 开始备份配置流程 =========="
    
    check_user
    cleanup_old_state
    init_backup
    modify_db_params
    validate_backup
    create_backup_script
    setup_crontab
    show_backup_result
    
    log "info" "========== 备份配置完成 =========="
    log "info" "备份配置已成功完成！"
}

# 如果脚本被调用时带 --cleanup-crontab 参数，只清理 crontab 任务
if [ "$1" == "--cleanup-crontab" ]; then
    log "info" "========== 清理 backup 脚本的 crontab 任务 =========="
    cleanup_crontab
    log "info" "========== 清理完成 =========="
    exit 0
fi

# 执行主流程
main
