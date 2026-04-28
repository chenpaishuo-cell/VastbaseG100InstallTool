#!/bin/bash
# Author: 何俊庆
# 使用root或者root权限的用户执行本脚本，sh auto_install.sh

#set -euo pipefail  # 添加严格的错误处理

##数据安装配置文件的标志，用以sed删除旧配置，建议不要修改
ENV_START="# BEGIN Vastbase 配置"
ENV_END="# END Vastbase 配置"

MIP=""
ip_array=""
node_index=0
# 目标进程列表（需要清理的进程）
TARGET_PROCESSES=("om_monitor" "has_agent" "has_server")
PACKAGE_ALL=''         # 一体包路径 (配置此项将使用一体包部署,仅限测试)

# 获取脚本所在目录
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
# 引入同目录下的config.conf文件
source "${SCRIPT_DIR}/dbconfig.conf"


OS="unknown"
# 检查CPU架构
ARCH=$(uname -m)

# 颜色参数
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' 

# 定义打印结果的关联数组
declare -A exe_result_dict
declare -A exe_result_dict_chinese

exe_result_dict=(
    [r_firewalld]=999
    [r_selinux]=999
    [r_transpage]=999
    [r_ipc]=999
    [r_rlimit]=999
    [r_core_args]=999
    [r_dependencies]=999
#    [r_LOCAL_HOSTNAME]=999
    [r_check_py3]=999
)

exe_result_dict_chinese=(
    [r_firewalld]="防火墙"
    [r_selinux]="SELINUX"
    [r_transpage]="透明大页"
    [r_ipc]="IPC配置"
    [r_rlimit]="limits.conf资源限制"
    [r_core_args]="sysctl.conf内核参数"
    [r_dependencies]="数据库依赖包"
 #   [r_LOCAL_HOSTNAME]="hosts文件配置"
    [r_check_py3]="python3"
)

# 日志函数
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

# 判断函数
judge_result() {
    if [ "$1" -eq 0 ]; then
        exe_result_dict["$2"]=0
    fi
}

# 检查操作系统
check_os() {
    if [ -f /etc/os-release ]; then
        . /etc/os-release
        case "$ID" in
            centos)
                OS="centos"
                ;;
            kylin)
                OS="kylin"
                ;;
            openEuler)
                OS="openEuler"
                ;;
            *)
                OS="unknown"
                ;;
        esac
    elif [ -f /etc/redhat-release ]; then
        if grep -q "CentOS" /etc/redhat-release; then
            OS="centos"
        else
            OS="unknown"
        fi
    elif [ -f /etc/kylin-release ]; then
        OS="kylin"
    elif [ -f /etc/openEuler-release ]; then
        OS="openEuler"
    fi
    log "info" "检测到操作系统: $OS"
}

# 添加 IP 地址和主机名到 /etc/hosts
add_host_entry() {
    local ip=$1
    local hostname=$2
    
    # 检查是否已经存在条目，如果存在则删除旧的条目
    if grep -q "$hostname" /etc/hosts; then
        sudo sed -i.bak "/$hostname/d" /etc/hosts
        log "info" "已删除旧的hosts条目: $hostname"
    fi
    
    # 添加新的条目
    echo "$ip $hostname" | sudo tee -a /etc/hosts
    log "info" "已添加新的hosts条目: $ip $hostname"
}

print_title() {
    #echo "++++++++++++++ 开始 $1 配置 +++++++++++++++++"
    # 固定输出总长度（根据终端宽度自适应）
    local total_width=$(( ${COLUMNS:-80} - 2 ))  # 减2保证在窄终端也能完整显示
    
    # 构建标题内容
    local title_content="开始 $1 配置"
    local title_len=${#title_content}
    
    # 计算左右填充量
    local padding_len=$(( (total_width - title_len - 2) / 2 ))
    
    # 构建左右填充字符串
    local left_padding=""
    local right_padding=""
    
    # 计算左侧填充
    local left_plus=$(( padding_len / 2 + padding_len % 2 ))
    left_padding=$(printf '%*s' $left_plus | tr ' ' '+')
    
    # 计算右侧填充
    local right_plus=$(( padding_len / 2 ))
    right_padding=$(printf '%*s' $right_plus | tr ' ' '+')
    
    # 打印标题行
    echo "${left_padding} ${title_content} ${right_padding}"
}


##打印标题
print_result() {
    echo "|****************** 基础配置结果 ******************|"
    for key in "${!exe_result_dict[@]}"; do
        value=${exe_result_dict[$key]}
        chinese_meaning=${exe_result_dict_chinese[$key]}
        if [ "$value" -eq 0 ]; then
            echo -e "$chinese_meaning, 配置 - ${GREEN}成功${NC}"
        else
            echo -e "$chinese_meaning, 配置 - ${RED}失败${NC}"
        fi
    done
    echo "|**************************************************|"
}


# 创建透明大页
create_thp_service() {
    cat <<EOF > /etc/systemd/system/disable-thp.service
[Unit]
Description=Disable Transparent Huge Pages (THP)

[Service]
Type=simple
ExecStart=/bin/sh -c "echo 'never' > /sys/kernel/mm/transparent_hugepage/enabled && echo 'never' > /sys/kernel/mm/transparent_hugepage/defrag"

[Install]
WantedBy=multi-user.target
EOF
    log "info" "已创建透明大页禁用服务"
}

# 配置内核参数
exe_sysctl() {
    trap 'log "error" "配置内核参数时出错: $BASH_COMMAND"; return 1' ERR
    
    # 计算内存相关参数
    sem=$(cat /proc/sys/kernel/sem)
    total_mem_kb=$(grep MemTotal /proc/meminfo | awk '{print $2}')
    shmmax=$(awk -v mem="$total_mem_kb" 'BEGIN {printf "%d", mem * 1024 * 0.8}')
    shmall=$(awk -v mem="$total_mem_kb" -v page_size="$(getconf PAGE_SIZE)" 'BEGIN {printf "%d", mem * 1024 / page_size}')
    shmmni=$(cat /proc/sys/kernel/shmmni)
    
    # 删除旧配置
    sed -i '/##vastbase##/,/##vastbase##/d' /etc/sysctl.conf
    
    # 添加新配置
    cat <<EOF >> /etc/sysctl.conf
##vastbase##
fs.aio-max-nr=1048576
fs.file-max=76724600
kernel.sem = $sem
kernel.shmall = $shmall
kernel.shmmax = $shmmax
kernel.shmmni = $shmmni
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
kernel.core_pattern = $BACKUP_DIR/core_pattern/core-%e-%p-%t
##vastbase##
EOF
    
    # 应用配置
    sudo sysctl -p
    log "info" "内核参数配置完成"
    
    judge_result $? "r_core_args"
    trap - ERR
}

# 调整资源限制
exe_limit() {
    trap 'log "error" "调整资源限制时出错: $BASH_COMMAND"; return 1' ERR
    
    # 删除旧配置
    sed -i '/##vastbase##/,/##vastbase##/d' /etc/security/limits.conf
    
    # 添加新配置
    cat <<EOF >> /etc/security/limits.conf
##vastbase##
$USERNAME soft nproc unlimited
$USERNAME hard nproc unlimited
$USERNAME soft nofile 1024000
$USERNAME hard nofile 1024000
$USERNAME soft stack unlimited
$USERNAME hard stack unlimited
$USERNAME soft core unlimited
$USERNAME hard core unlimited
$USERNAME soft memlock unlimited
$USERNAME hard memlock unlimited
##vastbase##
EOF
    
    log "info" "资源限制配置完成"
    judge_result $? "r_rlimit"
    trap - ERR
}

# 关闭防火墙
exe_firewalld() {
    trap 'log "error" "关闭防火墙时出错: $BASH_COMMAND"; return 1' ERR
    
    if systemctl is-active --quiet firewalld; then
        sudo systemctl stop firewalld.service
        sudo systemctl disable firewalld.service
        log "info" "防火墙已停止并禁用"
    else
        log "info" "防火墙未运行，无需操作"
    fi
    
    judge_result $? "r_firewalld"
    trap - ERR
}

# 关闭 SELinux
exe_selinux() {
    trap 'log "error" "关闭SELinux时出错: $BASH_COMMAND"; return 1' ERR
    
    if [ "$(getenforce)" != "Disabled" ]; then
        setenforce 0
        log "info" "SELinux已临时禁用"
    fi
    
    if grep -q 'SELINUX=enforcing' /etc/selinux/config; then
        sed -ri 's/^SELINUX=.*/SELINUX=disabled/g' /etc/selinux/config
        log "info" "SELinux已永久禁用"
    else
        log "info" "SELinux已禁用，无需操作"
    fi
    
    judge_result $? "r_selinux"
    trap - ERR
}

# 关闭透明大页
exe_transpage() {
    trap 'log "error" "关闭透明大页时出错: $BASH_COMMAND"; return 1' ERR
    
    create_thp_service
    
    sudo systemctl daemon-reload
    sudo systemctl start disable-thp.service
    sudo systemctl enable disable-thp.service
    
    # 验证是否已禁用
    if grep -q '\[never\]' /sys/kernel/mm/transparent_hugepage/enabled; then
        log "info" "透明大页已禁用"
    else
        log "warn" "透明大页禁用失败"
        return 1
    fi
    
    judge_result $? "r_transpage"
    trap - ERR
}

# 关闭IPC服务
exe_ipc() {
    trap 'log "error" "配置IPC时出错: $BASH_COMMAND"; return 1' ERR
    
    if [ -f /usr/lib/systemd/system/systemd-logind.service ]; then
        if ! grep -q '^RemoveIPC=no' /usr/lib/systemd/system/systemd-logind.service; then
            echo 'RemoveIPC=no' >> /usr/lib/systemd/system/systemd-logind.service
            log "info" "已添加RemoveIPC=no配置"
        fi
        
        sudo systemctl daemon-reload
        sudo systemctl restart systemd-logind
        log "info" "systemd-logind服务已重启"
    else
        log "warn" "未找到systemd-logind.service文件"
        return 1
    fi
    
    judge_result $? "r_ipc"
    trap - ERR
}

# 定义要检查的依赖包
declare -a required_packages=(
    zlib-devel
    libaio
    libuuid
    krb5-libs
    libicu
    libxslt
    tcl
    perl
    openldap
    pam
    openssl-devel
    libxml2
    libaio-devel
    flex
    bison
    ncurses-devel
    glibc-devel
    patch
    readline-devel
    expect
    bzip2
    gcc
    libtool-ltdl
    net-tools
    tar
)

# 根据操作系统类型调整依赖包
modify_dependencies() {
    case "$OS" in
        centos)
            required_packages+=(redhat-lsb-core)
            ;;
        kylin)
            # Kylin 不需要额外的包
            ;;
        openEuler)
            if [ "$ARCH" == "x86_64" ]; then
                required_packages+=(libnsl)
            fi
            ;;
        *)
            log "warn" "不支持的操作系统: $OS"
            ;;
    esac
    log "info" "依赖包列表: ${required_packages[*]}"
}

# 安装依赖包
exe_yum_install() {
    trap 'log "error" "安装依赖包时出错: $BASH_COMMAND"; return 1' ERR
    
    # 检查 yum 是否安装
    if ! command -v yum &> /dev/null; then
        log "error" "yum 工具未安装"
        return 1
    fi
    
    # 检查 yum 配置
    if ! yum repolist > /dev/null 2>&1; then
        log "warn" "yum 配置可能存在问题"
    fi
    
    modify_dependencies
    
    # 安装依赖包
    local failed_count=0
    for package in "${required_packages[@]}"; do
        if sudo yum list installed "$package" &> /dev/null; then
            log "info" "依赖包 $package 已安装"
	    echo "依赖包 $package 已安装"
        else
            log "info" "正在安装依赖包: $package"
            if sudo yum install -y "$package"; then
                log "info" "依赖包 $package 安装成功"
		echo "依赖包 $package 安装成功"
            else
                log "error" "依赖包 $package 安装失败"
		echo "依赖包 $package 安装失败"
                failed_count=$((failed_count + 1))
            fi
        fi
    done
    
    if [ $failed_count -gt 0 ]; then
        log "warn" "有 $failed_count 个依赖包安装失败"
        return 1
    fi
    
    judge_result $? "r_dependencies"
    trap - ERR
}

# 检查python3环境
exe_check_py3() {
    trap 'log "error" "检查Python3时出错: $BASH_COMMAND"; return 1' ERR
    
    # 检查python3命令
    if ! command -v python3 &> /dev/null; then
        log "error" "Python 3未安装"
        return 1
    fi
    
    # 检查版本
    python_version=$(python3 -c "import sys; print(sys.version_info.major, sys.version_info.minor)")
    if [[ "$python_version" < "3.6" ]]; then
        log "warn" "Python 3版本过低 ($python_version)，建议升级到3.6+"
    fi
    
    # 检查共享库支持
    py_shared=$(python3 -c "import sysconfig; print(sysconfig.get_config_var('Py_ENABLE_SHARED'))" 2>/dev/null || echo "0")
    if [[ "$py_shared" != "1" ]]; then
        log "warn" "Python 3未启用共享库支持"
        return 1
    fi
    
    log "info" "Python 3环境检查通过 (版本 $python_version)"
    judge_result $? "r_check_py3"
    trap - ERR
}

# 配置本地hostname,单机部署
exe_local_hostname() {
    trap 'log "error" "配置hostname时出错: $BASH_COMMAND"; return 1' ERR
    
    current_hostname=$(hostname)
	#单机部署的hostname写死为vdb1
    LOCAL_HOSTNAME="vdb1"
    if [ "$current_hostname" != "$LOCAL_HOSTNAME" ]; then
        sudo hostnamectl set-hostname "$LOCAL_HOSTNAME"
        add_host_entry "127.0.0.1" "$LOCAL_HOSTNAME"
        log "info" "主机名已设置为: $LOCAL_HOSTNAME"
    else
        log "info" "主机名已正确设置: $LOCAL_HOSTNAME"
    fi
    
    judge_result $? "r_LOCAL_HOSTNAME"
    trap - ERR
}

# 添加sudoers规则
add_sudoers_rule() {
    local USERNAME=$1
    local SUDOERS_RULE="$USERNAME ALL=(ALL) NOPASSWD: ALL"
    
    if ! sudo grep -Fxq "$SUDOERS_RULE" /etc/sudoers; then
        echo "$SUDOERS_RULE" | sudo EDITOR='tee -a' visudo >/dev/null
        log "info" "已添加sudoers规则: $SUDOERS_RULE"
    else
        log "info" "sudoers规则已存在: $SUDOERS_RULE"
    fi
}

# 设置用户密码
set_user_password() {
    local username=$1
    local password=$2
    
    if echo "$username:$password" | sudo chpasswd; then
        log "info" "用户 $username 密码已设置"
        return 0
    else
        log "error" "用户 $username 密码设置失败"
        return 1
    fi
}

# 创建用户组和目录
install_dir() {
    # 检查组是否存在
    if getent group "$GROUPNAME" > /dev/null; then
        log "info" "组 $GROUPNAME 已存在"
    else
        sudo groupadd "$GROUPNAME"
        log "info" "组 $GROUPNAME 已创建"
    fi

    # 检查用户是否存在
    if id "$USERNAME" > /dev/null; then
        log "info" "用户 $USERNAME 已存在"
        if [ ! -d "/home/$USERNAME" ]; then
            log "warn" "用户存在但是目录缺失: /home/$USERNAME"
         fi

    else
        sudo useradd -m -g "$GROUPNAME" "$USERNAME"
        log "info" "用户 $USERNAME 已创建"
    fi
    # 设置用户密码
    set_user_password "$USERNAME" "$OS_PASSWORD"

    # 设置密码策略
    sudo chage -m 0 -M 99999 -E -1 "$USERNAME"
    log "info" "用户 $USERNAME 的密码策略已设置"

    # 创建目录结构
    declare -a dirs=(
        "$DATA_DIR/soft"
        "$DATA_DIR/vastdata"
        "$DATA_DIR/vblogs"
        "$DATA_DIR/tmp"
        "$BACKUP_DIR/archive_wals"
        "$BACKUP_DIR/core_pattern"
    )
    
    for dir in "${dirs[@]}"; do
        if [ ! -d "$dir" ]; then
            sudo mkdir -p "$dir"
            sudo chmod 700 "$dir"
            log "info" "目录已创建: $dir"
        fi
    done

    # 设置所有权
    sudo chown -R "$USERNAME:$GROUPNAME" "$DATA_DIR" "$BACKUP_DIR" "/home/$USERNAME"
    log "info" "目录所有权已设置"

    # 添加sudoers规则
    add_sudoers_rule "$USERNAME"
}

# 解压安装包-for jikong
install_package_jikong() {
    trap 'log "error" "解压安装包时出错: $BASH_COMMAND"; exit 1' ERR
    
    # 创建软件目录
    sudo mkdir -p "$SOFT_SITE"
    sudo chown "$USERNAME:$GROUPNAME" "$SOFT_SITE"
    
    # 解压安装包
    sudo tar -zxvf "$PACKAGE_NORMAL" -C "$SOFT_SITE"
    
    # 创建家目录
    sudo mkdir -p "$HOME_SITE"
    sudo chown "$USERNAME:$GROUPNAME" "$HOME_SITE"
    
    # 查找并解压tar.bz2包
    local tar_file=$(find "$SOFT_SITE" -name '*.tar.bz2' -print -quit)
    if [ -n "$tar_file" ]; then
        sudo tar -jxf "$tar_file" -C "$HOME_SITE"
        log "info" "安装包已解压到: $HOME_SITE"
    else
        log "error" "未找到tar.bz2安装包"
        exit 1
    fi
    
    trap - ERR
}

install_package_normal() {
    trap 'log "error" "解压安装包时出错: $BASH_COMMAND"; exit 1' ERR

    # 创建软件目录
    sudo mkdir -p "$SOFT_SITE"
    sudo chown "$USERNAME:$GROUPNAME" "$SOFT_SITE"

    # 解压安装包
    sudo tar -zxvf "$PACKAGE_NORMAL" -C "$SOFT_SITE"

    # 创建家目录
    sudo mkdir -p "$HOME_SITE"
    sudo chown "$USERNAME:$GROUPNAME" "$HOME_SITE"


    # 解压数据库包二层
    local inner_package=$(find "$SOFT_SITE" -name 'Vastbase-G100-*.tar.gz' -print -quit)
    if [ -n "$inner_package" ]; then
        sudo tar -zxf "$inner_package" -C "$SOFT_SITE"
        log "info" "内部安装包已解压"
    else
        log "error" "未找到内部安装包"
        exit 1
    fi

    # 查找并解压tar.bz2包
    local tar_file=$(find "$SOFT_SITE" -name '*.tar.bz2' -print -quit)
    if [ -n "$tar_file" ]; then
        sudo tar -jxf "$tar_file" -C "$HOME_SITE"
        log "info" "安装包已解压到: $HOME_SITE"
    else
        log "error" "未找到tar.bz2安装包"
        exit 1
    fi

    trap - ERR

}

# 环境变量配置
install_env() {
    local BASHRC="/home/$USERNAME/.bashrc"
    
    # 环境变量内容
    local ENV_CONTENT=$(cat <<EOF
$ENV_START
export PGPORT=$PGPORT
export PGUSER=$USERNAME
export PGDATA=$DATA_DIR/vastdata
export LD_LIBRARY_PATH=$HOME_SITE/lib:\$LD_LIBRARY_PATH
export GAUSSHOME=$HOME_SITE
export PATH=$HOME_SITE/bin:\$PATH
export OM_GAUSSLOG=$DATA_DIR/vblogs
$ENV_END
EOF
    )

    # 删除旧配置
    if grep -q "$ENV_START" "$BASHRC"; then
        sudo sed -i "/$ENV_START/,/$ENV_END/d" "$BASHRC"
        log "info" "已删除旧的环境变量配置"
    fi

    # 添加新配置
    echo "$ENV_CONTENT" | sudo tee -a "$BASHRC" > /dev/null
    sudo chown "$USERNAME:$USERNAME" "$BASHRC"
    log "info" "环境变量已添加到 $BASHRC"
}

# 数据库初始化
install_init() {
    trap 'log "error" "数据库初始化时出错: $BASH_COMMAND"; exit 1' ERR
    
    log "info" "开始数据库初始化"
    sudo -i -u "$USERNAME" bash << EOF
        source ~/.bashrc
        vb_initdb -D "$DATA_DIR/vastdata" --nodename vastbase  --dbcompatibility=$DB_COMPATIBILITY
EOF
    
    log "info" "数据库初始化完成"
    trap - ERR
}

# 数据库配置文件
install_db_conf() {
    trap 'log "error" "配置数据库时出错: $BASH_COMMAND"; exit 1' ERR
    
    local PG_CONF="$DATA_DIR/vastdata/postgresql.conf"
    local PG_HBA_FILE="$DATA_DIR/vastdata/pg_hba.conf"
    
    # 计算内存参数
    local total_mem_kb=$(grep MemTotal /proc/meminfo | awk '{print $2}')
    local shared_buffers_mb=$((total_mem_kb / 1024 / 4))
    local effective_cache_size_mb=$((total_mem_kb * 3 / 4 / 1024))
    local max_process_memory_mb=$((total_mem_kb * 4 / 3 / 1024))
    
    # 删除旧配置
    if grep -q "$ENV_START" "$PG_CONF"; then
        sudo sed -i "/$ENV_START/,/$ENV_END/d" "$PG_CONF"
        log "info" "已删除旧的postgresql配置"
    fi

    # 添加新配置
    cat <<EOF | sudo tee -a "$PG_CONF" > /dev/null
$ENV_START
listen_addresses = '*'
port = $PGPORT
max_connections = 1000
shared_buffers = ${shared_buffers_mb}MB
effective_cache_size = ${effective_cache_size_mb}MB
max_process_memory = 12GB
wal_level = hot_standby
archive_mode = on
archive_command = 'cp --remove-destination %p $BACKUP_DIR/archive_wals/%f'
log_directory = '$DATA_DIR/vblogs'
$ENV_END
EOF

    # 配置客户端认证
    if ! grep -q "host all all 0.0.0.0/0 md5" "$PG_HBA_FILE"; then
        echo "host all all 0.0.0.0/0 md5" | sudo tee -a "$PG_HBA_FILE" > /dev/null
        log "info" "已添加客户端认证规则"
    fi
    
    log "info" "数据库配置完成"
    trap - ERR
}

# 配置自启动服务
install_service() {
    trap 'log "error" "配置服务时出错: $BASH_COMMAND"; exit 1' ERR
    
    # 服务文件内容
    local SERVICE_CONTENT=$(cat <<EOF
[Unit]
Description=Vastbase G100 server
After=network.target

[Service]
User=$USERNAME
Group=$GROUPNAME
Environment="GAUSSHOME=$HOME_SITE"
Environment="LD_LIBRARY_PATH=$HOME_SITE/lib"
Type=forking
ExecStart=$HOME_SITE/bin/vb_ctl -D $DATA_DIR/vastdata start
ExecStop=$HOME_SITE/bin/vb_ctl -D $DATA_DIR/vastdata stop
Restart=on-failure
RestartSec=5
TimeoutSec=300
LimitNOFILE=1024000
OOMScoreAdjust=-1000

[Install]
WantedBy=multi-user.target
EOF
    )

    # 创建服务文件
    echo "$SERVICE_CONTENT" | sudo tee "$SERVICE_FILE" > /dev/null
    
    # 重新加载并启用服务
    sudo systemctl daemon-reload
    sudo systemctl enable vastbase
    
    # 启动服务
    if sudo systemctl start vastbase; then
        log "info" "数据库服务已启动"
        sudo systemctl status vastbase --no-pager
    else
        log "error" "数据库服务启动失败"
        exit 1
    fi
    
    log "info" "数据库安装完成"
    trap - ERR
}


# 检查并处理 PGPORT 占用的函数
check_and_clear_pgport() {
    local found_pids=()

    # 1. 检查端口占用情况
    # 使用 proc 文件系统避免外部依赖
    while IFS= read -r line; do
        # 检查端口是否在监听状态
        if [[ "$line" = *":$(printf "%X" "$PGPORT") "* ]]; then
            local inode=$(echo "$line" | awk '{print $10}')
            
            # 查找使用该 inode 的进程
            for pid in /proc/[0-9]*/; do
                pid="${pid%/}"
                pid="${pid##*/}"
                # 检查进程的 socket 描述符
                if ls -l "/proc/$pid/fd/" 2>/dev/null | grep -q "socket:\[$inode\]"; then
                    found_pids+=("$pid")
                fi
            done
        fi
    done < "/proc/net/tcp"

    # 2. 处理占用情况
    if [ ${#found_pids[@]} -gt 0 ]; then
        local unique_pids=($(echo "${found_pids[@]}" | tr ' ' '\n' | sort -u | tr '\n' ' '))
        
        # 获取进程详细信息
        for pid in "${unique_pids[@]}"; do
            local exe=$(readlink "/proc/$pid/exe" 2>/dev/null)
            local cmdline=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)
            
            echo -e "\033[31m警告:\033[0m 端口 $PGPORT 被以下进程占用:"
            echo "  PID: $pid"
            echo "  命令: ${cmdline%% *}"
            [ -n "$exe" ] && echo "  路径: $exe"
            
            # 终止进程
            echo -e "\033[33m尝试终止进程 $pid...\033[0m"
            kill -15 "$pid" 2>/dev/null
            # 等待进程结束
            sleep 0.5
            # 检查是否成功终止
            if kill -0 "$pid" 2>/dev/null; then
                echo -e "\033[31m无法终止进程 $pid，尝试强制终止...\033[0m"
                kill -9 "$pid" 2>/dev/null
                sleep 0.3
                if kill -0 "$pid" 2>/dev/null; then
                    echo -e "\033[31m错误: 无法终止进程 $pid\033[0m"
                    return 1
                else
                    echo -e "\033[32m已强制终止进程 $pid\033[0m"
                fi
            else
                echo -e "\033[32m已正常终止进程 $pid\033[0m"
            fi
        done
    else
        echo -e "\033[32m端口 $PGPORT 可用\033[0m"
    fi
    
    return 0
}

# 检测进程的函数
kill_vastbase_monitor_processes() {
    # 定义目标进程模式 (使用正则确保精确匹配)
    local target_pattern='om_monitor|has_agent|has_server'
    
    # 查找目标进程PID (确保精确匹配路径)
    local pids=$(pgrep -f "/home/vastbase/vasthome/bin/($target_pattern)")
    
    # 未找到进程处理
    if [[ -z "$pids" ]]; then
        [[ "$1" != "force" ]] && echo "[INFO] 未找到 Vastbase 监控进程"
    else
	 # 终止进程
	echo "[ACTION] 终止进程中: $pids"
	kill -9 $pids >/dev/null 2>&1
    fi
    
    # 交互确认 (除非强制模式)
    if [[ "$1" != "force" ]]; then
        echo "[WARNING] 将终止以下进程:"
        ps -p $pids -o pid,comm,cmd
        
        read -p "[CONFIRM] 确认终止? (y/n): " confirm
        [[ "$confirm" != "y" ]] && echo "[ABORT] 操作已取消" && return 1
    fi
   
    
    # 验证结果
    sleep 0.5
    local remaining=$(pgrep -f "/home/vastbase/vasthome/bin/($target_pattern)")
    if [[ -n "$remaining" ]]; then
        echo "[ERROR] 终止失败, 剩余 PID: $remaining"
    else
        echo "[SUCCESS] 所有进程已终止"
    fi
}



##检查和清理占用端口
check_and_clear_ports() {
    local ports_to_check=("$@")
    [ ${#ports_to_check[@]} -eq 0 ] && ports_to_check=("$PGPORT")
    
    # 显式声明所有关联数组
    declare -A pid_info
    declare -A ports_pid_map
    declare -A found_pids
    declare -A port_hex_map  

    # 1. 构建端口十六进制映射表
    for port in "${ports_to_check[@]}"; do
        local hex_val=$(printf "%04X" "$port" | tr '[:upper:]' '[:lower:]')
        port_hex_map["$hex_val"]=$port
    done

    # 2. 扫描TCP连接文件
    for tcp_file in /proc/net/tcp /proc/net/tcp6; do
        [ ! -f "$tcp_file" ] && continue
        
        while IFS= read -r line; do
            [[ "$line" = sl* ]] && continue
            
            # 正确提取本地端口
            local local_addr=$(echo "$line" | awk '{print $2}')
            local port_hex=${local_addr##*:}
            port_hex=${port_hex:0:4}
            port_hex=$(echo "$port_hex" | tr '[:upper:]' '[:lower:]')
            
            # 关键修复：检查键是否存在
            if [ -z "${port_hex_map[$port_hex]+x}" ]; then
                continue  # 跳过未定义的键
            fi
            
            # 获取端口值
            local port_dec=${port_hex_map[$port_hex]}
            [ -z "$port_dec" ] && continue
            
            local inode=$(echo "$line" | awk '{print $10}')
            
            # 3. 查找持有该socket的进程
            for pid_dir in /proc/[0-9]*; do
                [ ! -d "$pid_dir" ] && continue
                local pid="${pid_dir##*/}"
                [ ! -d "$pid_dir/fd" ] && continue
                
                for fd in "$pid_dir"/fd/*; do
                    [ ! -L "$fd" ] && continue
                    
                    local link_target=$(readlink "$fd")
                    if [[ "$link_target" == "socket:[$inode]" ]]; then
                        ports_pid_map["$port_dec"]=$pid
                        found_pids["$pid"]=1
                        
                        # 缓存进程信息
                        if [ -z "${pid_info[$pid]+x}" ]; then
                            local exe=$(readlink "$pid_dir/exe" 2>/dev/null)
                            local cmdline=$(tr '\0' ' ' < "$pid_dir/cmdline" 2>/dev/null)
                            pid_info[$pid]="${exe}|${cmdline}"
                        fi
                        break
                    fi
                done
            done
        done < "$tcp_file"
    done

    # 4. 显示端口占用情况
    for port in "${ports_to_check[@]}"; do
        if [ -n "${ports_pid_map[$port]+x}" ]; then
            local pid=${ports_pid_map[$port]}
            IFS='|' read -r exe cmdline <<< "${pid_info[$pid]}"
            
            echo -e "\033[31m警告:\033[0m 端口 $port 被以下进程占用:"
            echo "  PID: $pid"
            echo "  命令: ${cmdline%% *}"
            [ -n "$exe" ] && echo "  路径: $exe"
        else
            echo -e "\033[32m端口 $port 可用\033[0m"
        fi
    done

    # 5. 终止占用进程
    local kill_failed=0
    for pid in "${!found_pids[@]}"; do
        echo -e "\033[33m尝试终止进程 $pid...\033[0m"
        kill -15 "$pid" 2>/dev/null
        sleep 0.5
        
        if kill -0 "$pid" 2>/dev/null; then
            echo -e "\033[31m无法终止进程 $pid，尝试强制终止...\033[0m"
            kill -9 "$pid" 2>/dev/null
            sleep 0.3
            
            if kill -0 "$pid" 2>/dev/null; then
                echo -e "\033[31m错误: 无法终止进程 $pid\033[0m"
                kill_failed=1
            else
                echo -e "\033[32m已强制终止进程 $pid\033[0m"
            fi
        else
            echo -e "\033[32m已正常终止进程 $pid\033[0m"
        fi
    done

    return $kill_failed
}

# 清理数据库配置（单机模式）
clear_db() {
    log "info" "========== 开始清理单机数据库环境 =========="
    
    # 确认删除
    echo ""
    echo -e "\033[33m警告: 此操作将清理数据库配置、数据和进程\033[0m"
    read -p $'\e[33m是否继续清理? (y/n): \e[0m' confirm
    
    if [[ ! "$confirm" =~ ^[Yy]$ ]]; then
        log "info" "用户取消清理操作"
        return 0
    fi
    
    # 停止服务
    print_title "停止数据库服务"
    if systemctl is-active --quiet vastbase 2>/dev/null; then
        sudo systemctl stop vastbase 2>/dev/null || true
        log "info" "vastbase 服务已停止"
    fi
    
    # 禁用服务
    if systemctl is-enabled --quiet vastbase 2>/dev/null; then
        sudo systemctl disable vastbase 2>/dev/null || true
        log "info" "vastbase 服务已禁用"
    fi
    
    # 删除服务文件
    if [ -f "$SERVICE_FILE" ]; then
        sudo rm -f "$SERVICE_FILE"
        sudo systemctl daemon-reload
        log "info" "服务文件已删除: $SERVICE_FILE"
    fi
    
    # 清理进程
    print_title "清理数据库进程"
    cleanup_database_processes
    
    # 清理端口
    print_title "清理端口占用"
    check_and_clear_pgport 2>/dev/null || true
    
    # 清理数据目录
    print_title "清理数据目录"
    if [ -d "$DATA_DIR/vastdata" ]; then
        sudo rm -rf "$DATA_DIR/vastdata"
        log "info" "数据目录已删除: $DATA_DIR/vastdata"
    fi
    
    # 清理环境变量
    print_title "清理环境变量"
    cleanup_env_config
    
    log "info" "========== 单机数据库清理完成 =========="
}

# HAS安装目录创建
has_install_dir() {
    install_dir
    
    # 创建额外目录
    declare -a extra_dirs=(
        "$TOOL_SITE"
        "$SOFT_SITE"
    )
    
    for dir in "${extra_dirs[@]}"; do
        if [ ! -d "$dir" ]; then
            sudo mkdir -p "$dir"
            sudo chmod 700 "$dir"
            sudo chown "$USERNAME:$GROUPNAME" "$dir"
            log "info" "目录已创建: $dir"
        fi
    done
}

# 清理HAS数据库配置（单机HAS模式）
has_clear_db() {
    log "info" "========== 开始清理HAS单机数据库环境 =========="
    
    # 确认删除
    echo ""
    echo -e "\033[33m警告: 此操作将清理所有HAS数据库相关配置、数据和进程\033[0m"
    read -p $'\e[33m是否继续清理? (y/n): \e[0m' confirm
    
    if [[ ! "$confirm" =~ ^[Yy]$ ]]; then
        log "info" "用户取消清理操作"
        return 0
    fi
    
    # 停止服务
    print_title "停止数据库服务"
    if systemctl is-active --quiet vastbase 2>/dev/null; then
        sudo systemctl stop vastbase 2>/dev/null || true
        log "info" "vastbase 服务已停止"
    fi
    
    if systemctl is-enabled --quiet vastbase 2>/dev/null; then
        sudo systemctl disable vastbase 2>/dev/null || true
        log "info" "vastbase 服务已禁用"
    fi
    
    # 删除服务文件
    if [ -f "$SERVICE_FILE" ]; then
        sudo rm -f "$SERVICE_FILE"
        sudo systemctl daemon-reload
        log "info" "服务文件已删除: $SERVICE_FILE"
    fi
    
    # 尝试停止HAS集群（如果存在）
    print_title "停止HAS集群"
    if id "$USERNAME" &>/dev/null; then
        sudo -i -u "$USERNAME" bash <<EOF 2>/dev/null || true
        source ~/.Vastbase 2>/dev/null || true
        if command -v cm_ctl &>/dev/null; then
            cm_ctl stop 2>/dev/null || true
            sleep 2
        fi
        if command -v gs_om &>/dev/null; then
            gs_om -t stop 2>/dev/null || true
            sleep 2
        fi
EOF
    fi
    
    # 清理进程
    print_title "清理数据库进程"
    cleanup_database_processes
    
    # 清理端口
    print_title "清理端口占用"
    check_and_clear_ports $PGPORT 123 15000 15001 15002 2>/dev/null || true
    
    # 清理OSWatch
    print_title "清理OSWatch监控"
    cleanup_oswatch
    
    # 清理crontab
    print_title "清理定时任务"
    cleanup_crontab
    
    # 清理环境变量
    print_title "清理环境变量"
    cleanup_env_config
    
    # 清理目录
    print_title "清理目录和文件"
    [ -d "$DATA_DIR" ] && sudo rm -rf "$DATA_DIR"/* 2>/dev/null || true
    [ -d "$HOME_SITE" ] && sudo rm -rf "$HOME_SITE" 2>/dev/null || true
    [ -d "$SOFT_SITE" ] && sudo rm -rf "$SOFT_SITE"/* 2>/dev/null || true
    [ -d "$HAS_SITE" ] && sudo rm -rf "$HAS_SITE"/* 2>/dev/null || true
    [ -d "$TOOL_SITE" ] && sudo rm -rf "$TOOL_SITE"/* 2>/dev/null || true
    
    if id "$USERNAME" &>/dev/null; then
        sudo rm -rf "/home/$USERNAME"/* 2>/dev/null || true
    fi
    
    log "info" "========== HAS单机数据库清理完成 =========="
}

# 停止集群服务
stop_cluster_service() {
    log "info" "检查并停止集群服务"
    
    # 检查vastbase用户是否存在
    if id "$USERNAME" &>/dev/null; then
        # 尝试使用vastbase用户停止集群
        sudo -i -u "$USERNAME" bash <<EOF 2>/dev/null || true
        source ~/.Vastbase 2>/dev/null || true
        
        # 检查集群是否在运行
        if command -v cm_ctl &>/dev/null; then
            cluster_status=\$(cm_ctl query 2>/dev/null | grep -E "cluster_state.*Normal|cluster_state.*Degraded" || true)
            if [ -n "\$cluster_status" ]; then
                echo "[$(date +'%Y-%m-%d %H:%M:%S')] 检测到集群正在运行，正在停止..."
                cm_ctl stop 2>/dev/null || true
                sleep 3
                
                # 如果还在运行，强制停止
                cluster_status_after=\$(cm_ctl query 2>/dev/null | grep -E "cluster_state.*Normal|cluster_state.*Degraded" || true)
                if [ -n "\$cluster_status_after" ]; then
                    echo "[$(date +'%Y-%m-%d %H:%M:%S')] 警告: 集群停止异常，尝试强制停止"
                    cm_ctl stop -D $DATA_DIR/vastdata 2>/dev/null || true
                    sleep 2
                fi
            fi
        fi
        
        # 使用gs_om停止（备用方法）
        if command -v gs_om &>/dev/null; then
            echo "[$(date +'%Y-%m-%d %H:%M:%S')] 使用gs_om停止集群..."
            gs_om -t stop 2>/dev/null || true
            sleep 2
        fi
EOF
        log "info" "集群停止命令已执行"
    else
        log "info" "vastbase用户不存在，跳过集群停止"
    fi
    
    log "info" "集群服务停止检查完成"
}

# 清理所有数据库相关进程
cleanup_database_processes() {
    log "info" "清理所有数据库相关进程"
    
    # 清理监控进程
    kill_vastbase_monitor_processes "force" 2>/dev/null || true
    
    # 清理所有vastbase用户进程
    if id "$USERNAME" &>/dev/null; then
        local user_pids=$(pgrep -u "$USERNAME" 2>/dev/null || true)
        if [ -n "$user_pids" ]; then
            log "info" "发现vastbase用户进程，正在终止..."
            sudo pkill -9 -u "$USERNAME" 2>/dev/null || true
            sleep 2
        fi
    fi
    
    # 清理所有gaussdb相关进程
    local gaussdb_pids=$(pgrep -f "gaussdb|has_|om_monitor" 2>/dev/null || true)
    if [ -n "$gaussdb_pids" ]; then
        log "info" "发现残留数据库进程，正在强制终止..."
        sudo killall -9 gaussdb has_agent has_server om_monitor 2>/dev/null || true
        sleep 2
    fi
    
    log "info" "数据库进程清理完成"
}

# 清理crontab任务
cleanup_crontab() {
    log "info" "清理vastbase用户的crontab任务"
    
    if id "$USERNAME" &>/dev/null; then
        sudo -i -u "$USERNAME" bash <<EOF 2>/dev/null || true
        # 备份现有crontab
        crontab -l > /tmp/crontab_backup_\$(date +%Y%m%d_%H%M%S).txt 2>/dev/null || true
        
        # 清理OSWatch相关任务
        crontab -l 2>/dev/null | grep -v "checkOSWatch.sh\|oswbb" | crontab - 2>/dev/null || true
        
        # 清理备份相关任务
        crontab -l 2>/dev/null | grep -v "auto_backup.sh\|vbbackup" | crontab - 2>/dev/null || true
EOF
        log "info" "crontab任务清理完成"
    fi
}

# 清理OSWatch监控
cleanup_oswatch() {
    log "info" "清理OSWatch监控"
    
    local oswbb_dir="$BACKUP_DIR/oswbb"
    
    # 停止OSWatch进程
    if [ -d "$oswbb_dir" ]; then
        # 查找并终止OSWatch进程
        local osw_pids=$(pgrep -f "oswbb.sh|oswiostat.sh|oswvmstat.sh|oswnet.sh" 2>/dev/null || true)
        if [ -n "$osw_pids" ]; then
            log "info" "停止OSWatch监控进程"
            sudo killall -9 oswbb.sh oswiostat.sh oswvmstat.sh oswnet.sh 2>/dev/null || true
            sleep 1
        fi
        
        # 清理OSWatch目录（可选，保留数据）
        # sudo rm -rf "$oswbb_dir"  # 注释掉，保留历史数据
    fi
}

# 清理互信文件
cleanup_ssh_trust() {
    log "info" "清理SSH互信文件"
    
    # 清理root用户的互信（可选）
    # sudo rm -rf /root/.ssh/known_hosts
    # sudo rm -rf /root/.ssh/authorized_keys
    
    # 清理vastbase用户的互信
    if id "$USERNAME" &>/dev/null; then
        sudo rm -rf "/home/$USERNAME/.ssh/known_hosts" 2>/dev/null || true
        # 保留authorized_keys，因为可能包含其他配置
    fi
}

# 清理环境变量和配置文件
cleanup_env_config() {
    log "info" "清理环境变量配置"
    
    if id "$USERNAME" &>/dev/null; then
        local bashrc="/home/$USERNAME/.bashrc"
        local vastbase_rc="/home/$USERNAME/.Vastbase"
        
        # 备份配置文件
        [ -f "$bashrc" ] && sudo cp "$bashrc" "${bashrc}.bak.$(date +%Y%m%d_%H%M%S)" 2>/dev/null || true
        [ -f "$vastbase_rc" ] && sudo cp "$vastbase_rc" "${vastbase_rc}.bak.$(date +%Y%m%d_%H%M%S)" 2>/dev/null || true
        
        # 删除环境变量配置（保留备份）
        if [ -f "$bashrc" ]; then
            sudo sed -i "/$ENV_START/,/$ENV_END/d" "$bashrc" 2>/dev/null || true
        fi
        
        # 移动.Vastbase文件到临时目录
        if [ -f "$vastbase_rc" ]; then
            sudo mv "$vastbase_rc" "/tmp/.Vastbase_old_$(date +%Y%m%d_%H%M%S)" 2>/dev/null || true
        fi
    fi
}

# 清理日志文件
cleanup_logs() {
    log "info" "清理数据库日志文件"
    
    # 清理vastbase用户主目录下的日志
    if id "$USERNAME" &>/dev/null; then
        sudo find "/home/$USERNAME" -name "*.log" -type f -mtime +7 -delete 2>/dev/null || true
        sudo find "/home/$USERNAME" -name "*.out" -type f -mtime +7 -delete 2>/dev/null || true
    fi
    
    # 清理数据目录下的日志
    [ -d "$DATA_DIR/vblogs" ] && sudo find "$DATA_DIR/vblogs" -type f -mtime +7 -delete 2>/dev/null || true
}

# 完善的集群清理函数
cluster_clear_db() {
    log "info" "========== 开始全面清理HAS数据库环境 =========="
    
    # 确认删除
    echo ""
    echo -e "\033[33m警告: 此操作将清理所有数据库相关配置、数据和进程\033[0m"
    echo -e "\033[33m包括: 集群服务、数据目录、用户目录、配置文件、日志等\033[0m"
    read -p $'\e[33m是否继续清理? (y/n): \e[0m' confirm
    
    if [[ ! "$confirm" =~ ^[Yy]$ ]]; then
        log "info" "用户取消清理操作"
        return 0
    fi
    
    # 步骤1: 停止集群服务
    print_title "停止集群服务"
    stop_cluster_service
    
    # 步骤2: 停止systemd服务
    print_title "停止systemd服务"
    if systemctl is-active --quiet vastbase 2>/dev/null; then
        sudo systemctl stop vastbase 2>/dev/null || true
        log "info" "vastbase systemd服务已停止"
    fi
    
    if systemctl is-enabled --quiet vastbase 2>/dev/null; then
        sudo systemctl disable vastbase 2>/dev/null || true
        log "info" "vastbase systemd服务已禁用"
    fi
    
    # 删除服务文件
    if [ -f "$SERVICE_FILE" ]; then
        sudo rm -f "$SERVICE_FILE"
        sudo systemctl daemon-reload
        log "info" "服务文件已删除: $SERVICE_FILE"
    fi
    
    # 步骤3: 清理所有数据库进程
    print_title "清理数据库进程"
    cleanup_database_processes
    
    # 步骤4: 清理端口占用
    print_title "清理端口占用"
    log "info" "检查并清理数据库相关端口..."
    check_and_clear_ports $PGPORT 123 15000 15001 15002 5433 5436 5437 2>/dev/null || true
    
    # 步骤5: 清理OSWatch监控
    print_title "清理OSWatch监控"
    cleanup_oswatch
    
    # 步骤6: 清理crontab任务
    print_title "清理定时任务"
    cleanup_crontab
    
    # 步骤7: 清理环境变量配置
    print_title "清理环境变量配置"
    cleanup_env_config
    
    # 步骤8: 清理互信文件（可选）
    # print_title "清理SSH互信"
    # cleanup_ssh_trust
    
    # 步骤9: 清理目录和文件
    print_title "清理目录和文件"
    
    # 清理数据目录
    if [ -d "$DATA_DIR" ]; then
        log "info" "清理数据目录: $DATA_DIR"
        sudo rm -rf "$DATA_DIR"/* 2>/dev/null || true
        sudo rm -rf "$DATA_DIR"/.gs_init* 2>/dev/null || true
    fi
    
    # 清理备份目录下的临时文件（保留备份数据）
    [ -d "$BACKUP_DIR/archive_wals" ] && sudo rm -rf "$BACKUP_DIR/archive_wals"/* 2>/dev/null || true
    [ -d "$BACKUP_DIR/core_pattern" ] && sudo rm -rf "$BACKUP_DIR/core_pattern"/* 2>/dev/null || true
    
    # 清理软件安装目录
    if [ -d "$SOFT_SITE" ]; then
        log "info" "清理软件安装目录: $SOFT_SITE"
        sudo rm -rf "$SOFT_SITE"/* 2>/dev/null || true
        sudo rm -rf "$SOFT_SITE"/.gs_init* 2>/dev/null || true
    fi
    
    # 清理用户目录
    if id "$USERNAME" &>/dev/null; then
        log "info" "清理vastbase用户目录"
        sudo rm -rf "/home/$USERNAME"/* 2>/dev/null || true
    fi
    
    # 清理HAS目录
    [ -d "$HAS_SITE" ] && sudo rm -rf "$HAS_SITE"/* 2>/dev/null || true
    
    # 清理工具目录
    [ -d "$TOOL_SITE" ] && sudo rm -rf "$TOOL_SITE"/* 2>/dev/null || true
    
    # 清理日志文件
    print_title "清理日志文件"
    cleanup_logs
    
    # 步骤10: 清理用户（可选，建议保留用户）
    # print_title "清理用户"
    # if id "$USERNAME" &>/dev/null; then
    #     sudo pkill -9 -u "$USERNAME" 2>/dev/null || true
    #     sleep 2
    #     sudo userdel -r "$USERNAME" 2>/dev/null || true
    #     log "info" "用户$USERNAME已删除"
    # fi
    
    # 最终验证
    print_title "清理验证"
    log "info" "检查残留进程..."
    local remaining_pids=$(pgrep -f "gaussdb|has_|om_monitor" 2>/dev/null || true)
    if [ -n "$remaining_pids" ]; then
        log "warn" "仍有残留进程: $remaining_pids"
    else
        log "info" "未发现残留进程"
    fi
    
    log "info" "========== 数据库环境清理完成 =========="
    log "info" "提示: 用户$USERNAME已保留，如需删除用户请手动执行: userdel -r $USERNAME"
}


# 配置XML文件
has_xml() {
    local XML_PATH="$SOFT_SITE/vastbase-installer/single_node.xml"
    
    # 创建XML目录
    sudo mkdir -p "$(dirname "$XML_PATH")"
    sudo chown "$USERNAME:$GROUPNAME" "$(dirname "$XML_PATH")"
    
    # 生成XML内容
    cat <<EOF | sudo tee "$XML_PATH" > /dev/null
<?xml version="1.0" encoding="utf-8"?>
<ROOT>
  <CLUSTER>
    <PARAM name="clusterName" value="vastbase"/>
    <PARAM name="nodeNames" value="vdb1"/>
    <PARAM name="gaussdbAppPath" value="$HOME_SITE"/>
    <PARAM name="gaussdbLogPath" value="$DATA_DIR/vblogs"/>
    <PARAM name="tmpMppdbPath" value="$DATA_DIR/tmp"/>
    <PARAM name="gaussdbToolPath" value="$TOOL_SITE"/>
    <PARAM name="corePath" value="$BACKUP_DIR/core_pattern"/>
    <PARAM name="backIp1s" value="$CLUSTER_IP"/>
  </CLUSTER>
  <DEVICELIST>
    <DEVICE sn="vdb1">
      <PARAM name="name" value="vdb1"/>
      <PARAM name="azName" value="AZ1"/>
      <PARAM name="azPriority" value="1"/>
      <PARAM name="backIp1" value="$CLUSTER_IP"/>
      <PARAM name="dataNum" value="1"/>
      <PARAM name="dataPortBase" value="$PGPORT"/>
      <PARAM name="dataNode1" value="$DATA_DIR/vastdata"/>
    </DEVICE>
  </DEVICELIST>
</ROOT>
EOF
    
    log "info" "XML配置文件已生成: $XML_PATH"
    sudo chown "$USERNAME:$GROUPNAME" "$XML_PATH"
}


cluster_xml_2(){
    local XML_PATH="$SOFT_SITE/vastbase-installer/cluster_config.xml"

    # 创建XML目录
    sudo mkdir -p "$(dirname "$XML_PATH")"
    sudo chown "$USERNAME:$GROUPNAME" "$(dirname "$XML_PATH")"

    # 生成XML内容
    cat <<EOF | sudo tee "$XML_PATH" > /dev/null
<?xml version="1.0" encoding="utf-8"?>
<ROOT>
  <CLUSTER>
    <PARAM name="clusterName" value="vastbase" />
    <PARAM name="nodeNames" value="vdb1,vdb2,vdb3"/>
    <PARAM name="gaussdbAppPath" value="$HOME_SITE" />
    <PARAM name="gaussdbLogPath" value="$DATA_DIR/vblogs" />
    <PARAM name="tmpMppdbPath" value="$DATA_DIR/tmp"/>
    <PARAM name="gaussdbToolPath" value="$TOOL_SITE" />
    <PARAM name="corePath" value="$BACKUP_DIR/core_pattern"/>
    <PARAM name="backIp1s" value="$CLUSTER_IP"/>
    <PARAM name="floatIp1" value="$VIP"/>
  </CLUSTER>

  <DEVICELIST>
    <DEVICE sn="vdb1">
      <PARAM name="name" value="vdb1"/>
      <PARAM name="azName" value="AZ1"/>
      <PARAM name="azPriority" value="1"/>
      <PARAM name="backIp1" value="$MIP"/>
      <PARAM name="cmsNum" value="1"/>
      <PARAM name="cmServerPortBase" value="15000"/>
      <PARAM name="cmServerListenIp1" value="$CLUSTER_IP"/>
      <PARAM name="cmServerHaIp1" value="$CLUSTER_IP"/>
      <PARAM name="cmServerlevel" value="1"/>
      <PARAM name="cmServerRelation" value="vdb1,vdb2,vdb3"/>
      <PARAM name="cmDir" value="$HAS_SITE"/>
      <PARAM name="dataNum" value="1"/>
      <PARAM name="dataPortBase" value="$PGPORT"/>
      <PARAM name="dataNode1" value="$DATA_DIR/vastdata,vdb2,$DATA_DIR/vastdata"/>
      <PARAM name="dataListenIp1" value="$MIP,$IP_2"/>
      <PARAM name="dataNode1_syncNum" value="1"/>
      <PARAM name="floatIpMap1" value="floatIp1,floatIp1"/>
    </DEVICE>

    <DEVICE sn="vdb2">
      <PARAM name="name" value="vdb2"/>
      <PARAM name="azName" value="AZ1"/>
      <PARAM name="azPriority" value="1"/>
      <PARAM name="backIp1" value="$IP_2"/>
      <PARAM name="cmServerPortStandby" value="15000"/>
      <PARAM name="cmDir" value="$HAS_SITE"/>
    </DEVICE>

     <DEVICE sn="vdb3">
       <PARAM name="name" value="vdb3"/>
       <PARAM name="azName" value="AZ1"/>
       <PARAM name="azPriority" value="1"/>
       <PARAM name="backIp1" value="$IP_3"/>
       <PARAM name="cmServerPortStandby" value="15000"/>
       <PARAM name="cmDir" value="$HAS_SITE"/>
    </DEVICE>
  </DEVICELIST>
</ROOT>
EOF

    log "info" "集群XML配置文件已生成: $XML_PATH"
    sudo chown "$USERNAME:$GROUPNAME" "$XML_PATH"


}

cluster_xml_3(){
local XML_PATH="$SOFT_SITE/vastbase-installer/cluster_config.xml"

# 创建XML目录
sudo mkdir -p "$(dirname "$XML_PATH")"
sudo chown "$USERNAME:$GROUPNAME" "$(dirname "$XML_PATH")"

# 生成XML内容
cat <<EOF | sudo tee "$XML_PATH" > /dev/null
<?xml version="1.0" encoding="utf-8"?>
<ROOT>
<CLUSTER>
<PARAM name="clusterName" value="vastbase" />
<PARAM name="nodeNames" value="vdb1,vdb2,vdb3"/>
<PARAM name="gaussdbAppPath" value="$HOME_SITE" />
<PARAM name="gaussdbLogPath" value="$DATA_DIR/vblogs"/>
<PARAM name="tmpMppdbPath" value="$DATA_DIR/tmp"/>
<PARAM name="gaussdbToolPath" value="$TOOL_SITE" />
<PARAM name="corePath" value="$BACKUP_DIR/core_pattern"/>
<PARAM name="backIp1s" value="$CLUSTER_IP"/>
<PARAM name="floatIp1" value="$VIP"/>
</CLUSTER>

<DEVICELIST>
    <DEVICE sn="vdb1">
      <PARAM name="name" value="vdb1"/>
      <PARAM name="azName" value="AZ1"/>
      <PARAM name="azPriority" value="1"/>
      <PARAM name="backIp1" value="$MIP"/>
      <PARAM name="cmsNum" value="1"/>
      <PARAM name="cmServerPortBase" value="15000"/>
      <PARAM name="cmServerListenIp1" value="$CLUSTER_IP"/>
      <PARAM name="cmServerHaIp1" value="$CLUSTER_IP"/>
      <PARAM name="cmServerlevel" value="1"/>
      <PARAM name="cmServerRelation" value="vdb1,vdb2,vdb3"/>
      <PARAM name="cmDir" value="$HAS_SITE"/>
      <PARAM name="dataNum" value="1"/>
      <PARAM name="dataPortBase" value="$PGPORT"/>
      <PARAM name="dataNode1" value="$DATA_DIR/vastdata,vdb2,$DATA_DIR/vastdata,vdb3,$DATA_DIR/vastdata"/>
      <PARAM name="dataNode1_syncNum" value="1"/>
      <PARAM name="dataListenIp1" value="$CLUSTER_IP"/>
      <PARAM name="floatIpMap1" value="floatIp1,floatIp1,floatIp1"/>
    </DEVICE>
 
    <DEVICE sn="vdb2">
      <PARAM name="name" value="vdb2"/>
      <PARAM name="azName" value="AZ1"/>
      <PARAM name="azPriority" value="1"/>
      <PARAM name="backIp1" value="$IP_2"/>
      <PARAM name="cmServerPortStandby" value="15000"/>
      <PARAM name="cmDir" value="$HAS_SITE"/>
    </DEVICE>
 
    <DEVICE sn="vdb3">
      <PARAM name="name" value="vdb3"/>
      <PARAM name="azName" value="AZ1"/>
      <PARAM name="azPriority" value="1"/>
      <PARAM name="backIp1" value="$IP_3"/>
      <PARAM name="cmServerPortStandby" value="15000"/>
      <PARAM name="cmDir" value="$HAS_SITE"/>
    </DEVICE>
  </DEVICELIST>
</ROOT>
EOF

    log "info" "集群XML配置文件已生成: $XML_PATH"
    sudo chown "$USERNAME:$GROUPNAME" "$XML_PATH"


}

# 解压HAS安装包
has_install_packages() {
    log "info" "开始解压HAS安装包"
    
    # 模式1: 使用一体包
    if [ -n "$PACKAGE_ALL" ] && [ -f "$PACKAGE_ALL" ]; then
        log "info" "使用一体包模式: $PACKAGE_ALL"
        sudo mkdir -p "$SOFT_SITE"/vastbase-installer
        sudo tar -zxf "$PACKAGE_ALL" -C "$SOFT_SITE"/vastbase-installer
        
        # 查找并解压OM工具包
        local om_package=$(find "$SOFT_SITE" -name 'Vastbase-G100-*om.tar.gz' -print -quit)
        if [ -n "$om_package" ]; then
            sudo tar -zxf "$om_package" -C "$SOFT_SITE"/vastbase-installer
            log "info" "OM工具包已解压"
        else
            log "error" "未找到OM工具包"
            exit 1
        fi
        return 0
    fi
    
    # 模式2: 使用HAS+普通包
    if [ -n "$PACKAGE_NORMAL" ] && [ -f "$PACKAGE_NORMAL" ] && \
       [ -n "$PACKAGE_HAS" ] && [ -f "$PACKAGE_HAS" ]; then
        log "info" "使用HAS+普通包模式"
        sudo mkdir -p "$SOFT_SITE"
        sudo cp -f $PACKAGE_HAS $SOFT_SITE/
        sudo cp -f $PACKAGE_NORMAL $SOFT_SITE/
        cd $SOFT_SITE/
        sudo tar -zxf Vastbase-G100*.tar.gz
	sudo tar -zxf ./vastbase-installer/Vastbase-G100*.tar.gz -C vastbase-installer/
        sudo tar -zxf ./HAS-G100*.tar.gz -C vastbase-installer/
	sudo tar -zxf ./vastbase-installer/Vastbase-HAS*.tar.gz -C vastbase-installer/
	sudo rm -f ./vastbase-installer/Vastbase-HAS*64bit.*
        
        cd $SOFT_SITE/vastbase-installer/
        REF_PREFIX=$(ls Vastbase-G100-*.tar.bz2 | sed 's/\.tar\.bz2$//')
	mv Symbols-Vastbase-HAS-*-cm.tar.gz "${REF_PREFIX}-cm-symbol.tar.gz"
	mv Vastbase-HAS-*-cm.tar.gz "${REF_PREFIX}-cm.tar.gz"
	mv Vastbase-HAS-*-om.sha256 "${REF_PREFIX}-om.sha256"
	mv Vastbase-HAS-*-om.tar.gz "${REF_PREFIX}-om.tar.gz"
        
        tar -zxf "${REF_PREFIX}-om.tar.gz"      
	
        return 0
    fi
    
    log "error" "未配置有效的安装包"
    exit 1
}

# 上传许可证
has_upload_license() {
    if [ -n "$LICENSE_FILE" ] && [ -f "$LICENSE_FILE" ]; then
        #sudo mkdir -p "$SOFT_SITE/license"
        sudo cp "$LICENSE_FILE" "$SOFT_SITE/vastbase-installer/license"
	chown -R "$USERNAME":"$USERNAME" "$SOFT_SITE/vastbase-installer/license"
        log "info" "许可证文件已部署"
    else
        log "warn" "未找到许可证文件，将使用临时许可证"
    fi
}

# 预安装操作
has_preinstall() {
    log "info" "执行HAS预安装"
    
    local script_dir="$SOFT_SITE/vastbase-installer/script"
    if [ ! -d "$script_dir" ]; then
        log "error" "未找到预安装脚本目录"
        exit 1
    fi
    
    cd "$script_dir"
    
    # 使用expect自动应答
    expect <<EOF
    set timeout 600
    spawn ./gs_preinstall -U $USERNAME -G $GROUPNAME -X $SOFT_SITE/vastbase-installer/single_node.xml --sep-env-file=/home/$USERNAME/.Vastbase -l $SOFT_SITE/install.log
    
    expect {
        "Are you sure you want to create the user" {
            send "no\r"
            exp_continue
        }
        "Preinstallation succeeded" {
            puts "\n预安装成功"
            exit 0
        }
        "Installation environment contains some warning messages" {
            puts "\n检测到环境警告，继续执行"
            exp_continue
        }
        timeout {
            puts "\n错误: 预安装超时"
            exit 1
        }
        eof {
            puts "\n预安装完成"
        }
    }
EOF

    if [ $? -ne 0 ]; then
        log "error" "HAS预安装失败"
        exit 1
    fi
}

#集群预安装
cluster_preinstall(){
    log "info" "执行集群预安装"
    
    local script_dir="$SOFT_SITE/vastbase-installer/script"
    
    if [ ! -d "$script_dir" ]; then
        log "error" "未找到预安装脚本目录"
        exit 1
    fi

    cd "$script_dir" || exit 1

  # 导出变量到环境(确保expect可以访问)
    export USERNAME="${USERNAME}"
    export GROUPNAME="${GROUPNAME}"
    export ROOT_PASSWORD="${ROOT_PASSWORD}"
    export DB_PASSWORD="${DB_PASSWORD}"
    
    # 使用expect自动应答 (修复变量传递和特殊字符问题)
    expect <<EOF
set timeout 600

# 使用变量扩展替代直接引用
set user "${USERNAME}"
set group "${GROUPNAME}"
set root_pass "${ROOT_PASSWORD}"
set db_pass "${DB_PASSWORD}"

spawn ./gs_preinstall -U "\$user" -G "\$group" -X "$SOFT_SITE/vastbase-installer/cluster_config.xml" --sep-env-file=/home/\$user/.Vastbase -l $SOFT_SITE/install.log

expect {
    # 匹配所有形式的信任创建提示
    -re {.*create trust for root.*} {
        send "yes\r"
        exp_continue
    }
    
    # 匹配所有密码提示(使用正则匹配所有变体)
    -re {.*password.*} {
        if {[string match "*root*" \$expect_out(buffer)]} {
            send "\$root_pass\r"
        } elseif {[string match "*\$user*" \$expect_out(buffer)]} {
            send "\$db_pass\r"
        } else {
            send "\r" ; # 空输入作为后备
        }
        exp_continue
    }
    
    # 匹配简单的密码提示
    "Password:" {
        if {[string match "*root*" \$expect_out(buffer)]} {
            send "\$root_pass\r"
        } else {
            send "\$db_pass\r"
        }
        exp_continue
    }
    
    # 匹配用户创建提示
    -re {.*create the user.*} {
        send "yes\r"
        exp_continue
    }
    
    # 成功状态
    "Preinstallation succeeded" {
        puts "\n预安装成功"
        exit 0
    }
    
    # 警告处理
    "Installation environment contains some warning messages" {
        puts "\n检测到环境警告，继续执行"
        exp_continue
    }
    
    # 致命错误
    "Exception ignored in" {
        puts "\n检测到环境错误，退出"
        exit 1
    }
    
    # GAUSS系列错误
    "GAUSS-" {
        puts "\n检测到环境警告，继续执行"
        exp_continue
    }
    
    # 超时处理
    timeout {
        puts "\n预安装超时"
        exit 1
    }
}
EOF
}


# 数据库安装
has_install_database() {
    log "info" "开始HAS数据库安装"
    
    local script_dir="$SOFT_SITE/vastbase-installer/script"
    if [ ! -d "$script_dir" ]; then
        log "error" "未找到安装脚本目录"
        exit 1
    fi
    
    # 计算内存参数
    local total_mem_kb=$(grep MemTotal /proc/meminfo | awk '{print $2}')
    if [ $total_mem_kb -lt 16777216 ]; then  # 小于16GB
        mem_param="--dn-guc=max_process_memory=12GB"
        log "info" "内存小于16GB，设置max_process_memory=12GB"
    else
        mem_param=""  # 确保变量存在
    fi
    
    
    # 添加内存参数（如果设置）
    [ -n "$mem_param" ] && install_cmd+=("$mem_param")
    
    log "info" "切换到vastbase用户执行数据库安装"
    
    su - "$USERNAME" <<EOF
    set -e
    source ~/.Vastbase
    
    cd "$SOFT_SITE/vastbase-installer/script"
    
    # 自动化输入两次密码
    expect <<EOD
    set timeout 1200
    
    spawn ./gs_install -X $SOFT_SITE/vastbase-installer/single_node.xml \
        --gsinit-parameter=--encoding=UTF8 \
        --gsinit-parameter=--locale=en_US.UTF8 \
        --gsinit-parameter=--lc-collate=en_US.UTF8 \
        --gsinit-parameter=--lc-ctype=en_US.UTF8 \
        --gsinit-parameter=--lc-messages=en_US.UTF8 \
        --gsinit-parameter=--dbcompatibility=$DB_COMPATIBILITY \
        --dn-guc=max_process_memory=12GB
    
    expect {
        "Please enter password for database:" {
            send "$DB_PASSWORD\r"
            exp_continue
        }
        "Please repeat for database:" {
            send "$DB_PASSWORD\r"
            exp_continue
        }
        "Cluster installation is completed" {
            puts "\n数据库安装初步完成,正进行下一步操作检查\r"
        }
        timeout {
            puts "\n错误: 安装过程超时"
            exit 1
        }
        eof {
            puts "\n安装完成"
        }
    }
    
    set wait_result [wait]
    if {[lindex \$wait_result 3] != 0} {
        puts "\n: 安装进程已结束"
    }
EOD

    sleep 10  # 等待服务启动
    
    # 验证数据目录（解决空目录问题）
    if [ ! -d "$DATA_DIR/vastdata/base" ]; then
        echo "错误: 数据库数据目录未正确生成"
        gs_om -t status --detail
        exit 1
    fi
    
    # 双重验证数据库状态
    if gs_om -t status | grep -q "Unavailable"; then
        echo "尝试强制重启数据库服务..."
        gs_om -t restart
    fi
    
    #log "info" "数据库最终状态:"
    gs_om -t status --detail
EOF

    # 检查最终结果
    if [ $? -ne 0 ]; then
        log "error" "数据库安装失败"
        exit 1
    fi
    
    log "info" "HAS数据库安装完成"
}

#
# 数据库安装
cluster_install_database() {
    log "info" "开始集群安装"
    sudo chown -R $USERNAME:$GROUPNAME $SOFT_SITE
    local script_dir="$SOFT_SITE/vastbase-installer/script"
    if [ ! -d "$script_dir" ]; then
        log "error" "未找到安装脚本目录"
        exit 1
    fi
    
    # 计算内存参数
    local total_mem_kb=$(grep MemTotal /proc/meminfo | awk '{print $2}')
    if [ $total_mem_kb -lt 16777216 ]; then  # 小于16GB
        mem_param="--dn-guc=max_process_memory=12GB"
        log "info" "内存小于16GB，设置max_process_memory=12GB"
    else
        mem_param=""  # 确保变量存在
    fi
    
    # 添加内存参数（如果设置）
    [ -n "$mem_param" ] && install_cmd+=("$mem_param")
    
    log "info" "切换到vastbase用户执行数据库安装"
    
    su - "$USERNAME" <<EOF
    set -e
    source ~/.Vastbase
    
    cd "$SOFT_SITE/vastbase-installer/script"
    
    # 自动化输入两次密码
    expect <<EOD
    set timeout 1200
    
    spawn ./gs_install -X $SOFT_SITE/vastbase-installer/cluster_config.xml \
        --gsinit-parameter=--encoding=UTF8 \
        --gsinit-parameter=--locale=en_US.UTF8 \
        --gsinit-parameter=--lc-collate=en_US.UTF8 \
        --gsinit-parameter=--lc-ctype=en_US.UTF8 \
        --gsinit-parameter=--lc-messages=en_US.UTF8 \
        --gsinit-parameter=--dbcompatibility=$DB_COMPATIBILITY \
        --dn-guc=max_process_memory=12GB    

    expect {
        "Please enter password for database:" {
            send "$DB_PASSWORD\r"
            exp_continue
        }
        "Please repeat for database:" {
            send "$DB_PASSWORD\r"
            exp_continue
        }
        "Cluster installation is completed" {
            puts "\n数据库安装初步完成,正进行下一步操作检查\r"
        }
        timeout {
            puts "\n错误: 安装过程超时"
            exit 1
        }
        eof {
            puts "\n安装完成"
        }
    }
    
    set wait_result [wait]
    if {[lindex \$wait_result 3] != 0} {
        puts "\n 安装进程结束"
        #exit 1
    }
EOD

    ## 安装后强制重启服务（解决Unavailable状态）
    #echo "尝试启动数据库"
    #gs_om -t stop >/dev/null 2>&1
    #gs_om -t start
    sleep 5  # 等待服务启动
    
    # 验证数据目录（解决空目录问题）
    if [ ! -d "$DATA_DIR/vastdata/base" ]; then
        echo "错误: 数据库数据目录未正确生成"
        gs_om -t status --detail
        exit 1
    fi
    
    # 双重验证数据库状态
    if gs_om -t status | grep -q "Unavailable"; then
        echo "尝试强制重启数据库服务..."
        gs_om -t restart
    fi
    
    #log "info" "数据库最终状态:"
    gs_om -t status --detail
EOF

    # 检查最终结果
    if [ $? -ne 0 ]; then
        log "error" "数据库集群安装异常"
        exit 1
    fi
    
    log "info" "数据库集群安装完成"
}

#安装完成后，添加环境变量
add_bashrc(){
    local BASHRC="/home/$USERNAME/.bashrc"
    local Vastbase_rc="/home/$USERNAME/.Vastbase"
    # 环境变量内容
    local ENV_CONTENT=$(cat <<EOF
$ENV_START
source /home/$USERNAME/.Vastbase
$ENV_END
EOF
    )

    # 删除旧配置
    if grep -q "$ENV_START" "$BASHRC"; then
        sudo sed -i "/$ENV_START/,/$ENV_END/d" "$BASHRC"
        log "info" "已删除旧的环境变量配置"
    fi

    # 添加新配置
    echo "$ENV_CONTENT" | sudo tee -a "$BASHRC" > /dev/null
    sudo chown "$USERNAME:$USERNAME" "$BASHRC"
    log "info" "环境变量已添加到 $BASHRC"
    
    # 环境变量内容
    local ENV_CONTENT_Vastbase=$(cat <<EOF
$ENV_START
export LANG=en_US.UTF-8
$ENV_END
EOF
    )

    # 删除旧配置
    if grep -q "$ENV_START" "$Vastbase_rc"; then
        sudo sed -i "/$ENV_START/,/$ENV_END/d" "$Vastbase_rc"
        log "info" "已删除旧的环境变量配置"
    fi
    # 添加新配置
    echo "$ENV_CONTENT_Vastbase" | sudo tee -a "$Vastbase_rc" > /dev/null
    sudo chown "$USERNAME:$USERNAME" "$Vastbase_rc"
    log "info" "环境变量已添加到 $Vastbase_rc"



}

###集群安装
exe_local_hostname_cluster(){
    # 步骤1：解析集群IP配置变量
    # 使用tr将分隔符统一为逗号，然后转换为数组
    IFS=',' read -ra ip_array <<< "$(echo "$CLUSTER_IP" | tr ';' ',')"

    echo "===== 集群节点连通性检查 ========"
    echo "待检查的集群节点: ${ip_array[*]}"
    echo "---------------------------------"

    # 步骤2：连通性检查
    all_nodes_reachable=true
    for ip in "${ip_array[@]}"; do
        # 验证IP格式
    	if ! [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        	echo "错误: 无效的IP格式 ($ip)"
        	all_nodes_reachable=false
        	continue
    	fi
        echo -n "节点 $ip ... "  
    	# 执行ping测试
    	if ping -c 2 -W 1 "$ip" &> /dev/null; then
        	echo "✅ 可达"
    	else
        	echo "❌ 无法访问!"
        	echo "    详情: ping测试失败"
        	all_nodes_reachable=false
    	fi
	done

	# 如果存在无法访问的节点，退出脚本
	if ! $all_nodes_reachable; then
    	log "warn" "错误: 部分集群节点不可达，请检查网络连接后再运行"
    	exit 1
	fi

	# 设置主节点IP为数组第一个元素
	MIP="${ip_array[0]}"
	export IP_2="${ip_array[1]}"
	export IP_3="${ip_array[2]}"
	echo "============== 主节点配置 =============="
	echo "设置主节点IP(MIP): $MIP"

	
	# 步骤3：获取本机IP地址
	echo "============== 节点配置 ================"
	local_ip=$(ip -4 addr show | grep -oP '(?<=inet\s)\d+(\.\d+){3}' | grep -v '^127\.' | head -n 1)
	echo "检测到本机IP地址: $local_ip"

	# 步骤4：确定本机在集群中的位置
	node_index=0
	for i in "${!ip_array[@]}"; do
    	if [[ "${ip_array[$i]}" == "$local_ip" ]]; then
        	node_index=$((i+1))
        	break
    	fi
	done

	# 步骤5：设置主机名
	if [[ $node_index -eq 0 ]]; then
    		echo "警告：本机IP $local_ip 未在集群IP列表中"
    		exit 1
	else
    	# 设置主机名
    		hostname="vdb$node_index"
    		log "info" "设置主机名为: $hostname"
    
    		# 永久设置主机名
    		hostnamectl set-hostname "$hostname"
    
    		# 临时设置主机名（立即生效）
    		hostname "$hostname"
	fi

	# 步骤6：更新/etc/hosts文件
	echo "更新/etc/hosts文件..."

	# 创建临时文件
	temp_hosts=$(mktemp)

	# 添加本地解析
cat << EOF > "$temp_hosts"
127.0.0.1   localhost localhost.localdomain localhost4 localhost4.localdomain4
::1         localhost localhost.localdomain localhost6 localhost6.localdomain6

# ======== 集群节点配置 ========
EOF

	# 添加集群节点解析
	for i in "${!ip_array[@]}"; do
    	node_num=$((i+1))
    	echo "${ip_array[$i]}   vdb$node_num" >> "$temp_hosts"
	done

	# 替换现有/etc/hosts文件（先备份）
	cp /etc/hosts /etc/hosts.bak.$(date +%Y%m%d%H%M%S)
	cp "$temp_hosts" /etc/hosts
	rm "$temp_hosts"

	log "info" "主机和网络配置完成："
	echo "------------------------------"
	echo "主机名: $(hostname)"
	echo "集群节点配置:"
	grep -E 'vdb[0-9]' /etc/hosts || cat /etc/hosts

}

#检查VIP和MIP
check_cluster_network_config() {
    # 验证VIP和MIP变量是否设置
    if [[ -z "$VIP" ]]; then
        echo -e "\033[31m 错误: VIP环境变量必须配置\033[0m"
        return 1
    fi

    # 验证VIP是否符合IP格式
    if ! [[ $VIP =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo -e "\033[31m 错误: VIP格式无效（$VIP），必须为标准IPv4地址\033[0m"
        return 1
    fi

    # 检查VIP是否已被占用
    if ip addr | grep -q "$VIP"; then

        echo -e "\033[31m 错误: VIP（$VIP）已在本机配置\033[0m"
        return 1
    fi

    # 尝试验证VIP是否ping
    if ping -c 2 -W 1 "$VIP" &> /dev/null; then
        echo -e "\033[31m错误：VIP($VIP)已被占用（可ping通）\033[0m"
        return 1
    else
        echo -e "\033[32m VIP($VIP)可用（ping不通）\033[0m"
 
    fi

    # 所有检查通过
    echo "网络配置检查通过:"
    echo "  VIP: $VIP (可用且未被占用)"
    return 0
}


# 集群时间同步自动化配置函数（使用主节点MIP作为时间服务器）
configure_ntp_sync() {
    
    #  确保时区配置为Asia/Shanghai
    log "info" "步骤 1/6: 验证和配置时区"
    if [ -f /etc/localtime ] && ! sha1sum /etc/localtime | grep -q '/usr/share/zoneinfo/Asia/Shanghai'; then
        timedatectl set-timezone 'Asia/Shanghai' || {
            log "warn" "警告: 设置时区失败，但继续执行"
        }
        echo "时区已设置为Asia/Shanghai"
    else
        echo "时区已是Asia/Shanghai"
    fi
    
    # 4. 禁用和停止ntpd服务
    log "info" "步骤 2/6: 处理ntpd服务"
    if command -v ntpd &>/dev/null; then
        if systemctl is-enabled ntpd &>/dev/null; then
            systemctl disable ntpd
            echo "ntpd服务已禁用"
        fi
        
        if systemctl is-active ntpd &>/dev/null; then
            systemctl stop ntpd
            echo "ntpd服务已停止"
        fi
    fi
    
    # 5. 安装chronyd服务（带错误处理）
    log "info" "步骤 3/6: 安装chronyd"
    local chrony_installed=0
    if ! command -v chronyc &> /dev/null; then
        echo "安装chrony..."
        
        # 尝试不同的包管理工具
        for installer in "yum" "dnf" "apt-get" "zypper"; do
            if command -v $installer &> /dev/null; then
                $installer install -y chrony > /dev/null 2>&1 && {
                    chrony_installed=1
                    break
                }
            fi
        done
        
        # 检查安装结果
        if (( chrony_installed == 0 )); then
            log "warn" "错误: chrony安装失败!"
            log "warn" "请手动安装chrony后再继续执行"
            return 1
        fi
    else
        echo "chrony已安装"
    fi
    
    # 6. 配置chrony.conf
    local chrony_config="/etc/chrony.conf"
    log "info" "步骤 4/6: 配置chrony服务"
    
    # 备份原始配置
    cp "$chrony_config" "${chrony_config}.bak.$(date +%Y%m%d%H%M%S)"
    
    # 主节点特殊配置
    if [[ $(ip -4 addr show | grep -w "$MIP") ]]; then
        echo "当前节点是主节点(MIP $MIP)，配置为时间服务器"
        cat << EOF > "$chrony_config"
# ===== 主节点时间服务器配置 =====
# 公共NTP服务器作为上游源
server ntp.aliyun.com iburst
server ntp1.aliyun.com iburst
server ntp2.aliyun.com iburst
server ntp.ntsc.ac.cn iburst
server cn.pool.ntp.org iburst

# 允许所有客户端连接
allow all

# 在没有外部时间源时提供本地时间
local stratum 10

# 最大轮询间隔和偏移阈值
maxdistance 16.0

# 其他配置
driftfile /var/lib/chrony/drift
makestep 1.0 3
rtcsync
logdir /var/log/chrony
EOF
    else
        echo "配置连接到时间服务器(主节点 $MIP)"
        cat << EOF > "$chrony_config"
# ===== 从节点配置 =====
# 连接到主节点时间服务器
server $MIP iburst prefer
maxdistance 1800.0

# 公共NTP服务器作为备选源 (网络可达时使用)
server ntp.aliyun.com iburst
server ntp1.aliyun.com iburst

# 其他配置
driftfile /var/lib/chrony/drift
makestep 1.0 3
rtcsync
logdir /var/log/chrony
EOF
    fi
    
    # 7. 启用并启动chronyd服务
    log "info" "步骤 5/6: 启动chronyd服务"
    systemctl enable chronyd > /dev/null 2>&1
    systemctl restart chronyd
    
    # 8. 检查服务状态
    if ! systemctl is-active --quiet chronyd; then
        echo "警告: chronyd服务启动失败! 请检查日志"
    else
        echo "chronyd服务启动成功"
    fi
    
    # 9. 时间同步检查
    log "info" "步骤 6/6: 验证时间同步"
    echo "等待10秒使时间同步稳定..."
    sleep 10
    
    # 验证时间同步状态
    echo -e "\n------ 时间同步状态 ------"
    if chronyc tracking 2>/dev/null; then
        log "info" "时间同步状态正常"
    else
        log "warn" "无法获取时间同步状态"
    fi
    
    # 10. 同步硬件时钟
    hwclock -w && echo "系统时间已写入硬件时钟"
    
    # 11. 显示最终时间状态
    echo -e "\n====== 最终时间状态 ======"
    echo "系统时间: $(date)"
    echo "硬件时间: $(hwclock --show | awk '{print $1, $2, $3, $4, $7}')"
    echo "时区配置: $(ls -l /etc/localtime | awk -F'->' '{print $NF}')"
    echo -e "\n提示: 在所有节点上执行此脚本以完成集群时间同步"
    
    return 0
}


#集群时间同步
exe_chrond(){
    if configure_ntp_sync "$MIP"; then
        echo "时间同步配置成功完成"
    else
        echo "时间同步配置遇到问题，请解决后重试"
        # 在这里添加决策逻辑，决定是否继续执行后续步骤
        read  -p $'\e[33m是否继续执行后续步骤? (y/n) \e[0m' choice
        case "$choice" in
            y|Y) 
                echo "继续执行后续步骤..."
                # 添加后续步骤
                ;;
            *) 
                echo "中止执行"
                exit 1
                ;;
        esac
    fi
}

#预安装步骤
pre_install(){
    
    print_title "防火墙配置"
    exe_firewalld
    
    print_title "SELinux配置"
    exe_selinux
    
    print_title "透明大页配置"
    exe_transpage
    
    print_title "IPC配置"
    exe_ipc
    
    print_title "资源限制配置"
    exe_limit
    
    print_title "内核参数配置"
    exe_sysctl

    print_title "安装依赖"
    exe_yum_install

    print_title "Python3环境检查"
    exe_check_py3

    # 打印预安装结果
    print_result  

}

#集群需要额外配置的内容
pre_install_cluster(){

    print_title "集群hostname配置"
    exe_local_hostname_cluster

    print_title "卸载数据库相关残余"
    cluster_clear_db

    print_title "检查VIP和主库IP"
    # 执行检查
    if check_cluster_network_config; then
        echo "可以继续集群安装"
    else
        echo -e "\033[31m 请修正网络配置后再继续安装\033[0m"
	exit 1
    fi
    
    print_title "时间同步"
    if [ "$IF_CHROND" = "1" ]; then
        log "info" "正在执行时间同步配置..."
        exe_chrond
    else
        log "info" "跳过时间同步配置 (IF_CHROND=0)"
    fi

    #print_title "清理互信"
    ##rm -rf /root/.ssh


}


## 非has安装流程
db_install() {
    print_title "本地hostname配置"
    exe_local_hostname

    print_title "卸载数据库相关残余"
    clear_db
    
    print_title "创建用户与目录"
    install_dir
    

    print_title "解压安装包"
    case $install_mode in 
        1)
        install_package_jikong
        ;;
        2)
	install_package_normal
        ;;
    esac
    
    print_title "环境变量配置"
    install_env
    
    print_title "数据库初始化"
    install_init
    
    print_title "配置数据库配置文件"
    install_db_conf
    
    print_title "配置数据库自启动"
    install_service
}

# 后续配置步骤的交互式选择（通用函数，适用于单机和集群）
post_install_config() {
    echo ""
    echo -e "\033[32m数据库安装已完成（已完成添加bash参数步骤）\033[0m"
    echo -e "\033[33m以下步骤为可选配置，您可以选择是否执行：\033[0m"
    echo ""
    echo "1. 配置数据库参数（需要重启数据库/集群）"
    echo "2. 配置统计数据目录（tmpfs）"
    echo "3. 配置OSWatch监控"
    echo "4. 部署 check_packs 脚本到 vastbase 用户目录"
    echo "5. 执行所有后续步骤"
    echo "0. 跳过所有后续步骤（推荐：手动修改后单独执行）"
    echo ""
    echo -e "\033[33m提示: 可以输入多个选项，用逗号或空格分隔，例如: 1,3 或 1 3\033[0m"
    read -p $'\e[33m请选择要执行的步骤: \e[0m' post_choice
    
    # 处理输入：支持逗号、空格、或组合分隔
    local choices=$(echo "$post_choice" | tr ',' ' ' | tr -s ' ')
    
    # 如果输入为空，跳过
    if [ -z "$choices" ]; then
        log "warn" "未选择任何步骤，跳过所有后续步骤"
        return 0
    fi
    
    # 如果选择 0，直接跳过
    if echo "$choices" | grep -qE '\b0\b'; then
        log "info" "跳过所有后续步骤"
        log "info" "提示: 您可以稍后手动执行以下步骤："
        log "info" "  - 配置数据库参数: 运行 configure_database_params 函数"
        log "info" "  - 配置统计数据目录: 运行 configure_stats_directory 函数"
        log "info" "  - 配置OSWatch监控: 运行 configure_oswatch 函数"
        log "info" "  - 部署 check_packs 脚本: 运行 deploy_check_packs_scripts 函数"
        return 0
    fi
    
    # 如果选择 5，执行所有步骤
    if echo "$choices" | grep -qE '\b5\b'; then
        print_title "配置数据库参数"
        configure_database_params
        print_title "配置统计数据目录"
        configure_stats_directory
        print_title "配置OSWatch监控"
        configure_oswatch
        print_title "部署 check_packs 脚本"
        deploy_check_packs_scripts
        return 0
    fi
    
    # 处理多个选择
    for choice in $choices; do
        case $choice in
            1)
                print_title "配置数据库参数"
                configure_database_params
                ;;
            2)
                print_title "配置统计数据目录"
                configure_stats_directory
                ;;
            3)
                print_title "配置OSWatch监控"
                configure_oswatch
                ;;
            4)
                print_title "部署 check_packs 脚本"
                deploy_check_packs_scripts
                ;;
            *)
                log "warn" "无效的选择: $choice，跳过此步骤"
                ;;
        esac
    done
}

## HAS安装单机数据库
has_db_install() {
    print_title "本地hostname配置"
    exe_local_hostname

    print_title "卸载数据库相关残余"
    has_clear_db
    
    print_title "创建用户与目录"
    has_install_dir
    
    print_title "解压has包"
    has_install_packages
    
    print_title "配置xml文件"
    has_xml
    
    print_title "上传License"
    has_upload_license
    
    print_title "预安装"
    has_preinstall
    
    print_title "开始安装数据库"
    has_install_database

    print_title "添加bash参数"
    add_bashrc
    
    # 交互式选择后续步骤
    post_install_config

}

# 配置数据库参数（主节点）
configure_database_params() {
    log "info" "开始配置数据库参数"
    
    local vb_guc_script="/home/$USERNAME/vb_guc_conf.sh"
    
    # 计算内存大小（GB）
    local memory=$(free -g | awk '{print $2}' | sed -n 2p)
    
    # 创建vb_guc_conf.sh脚本
    # 注意：此处保留了您原始脚本中的转义符(\$)逻辑，确保生成的脚本语法正确
    cat <<EOF | sudo tee "$vb_guc_script" > /dev/null
#!/bin/bash
# 数据库参数配置脚本
# 自动生成于: $(date)

# 备份postgresql.conf
cp $DATA_DIR/vastdata/postgresql.conf $DATA_DIR/vastdata/postgresql.conf.\$(date +"%Y%m%d")

function SecureAccess(){
    vb_guc set -I all -N all -c "listen_addresses = '*'"
    vb_guc set -I all -N all -c "password_force_alter=off"
    vb_guc set -I all -N all -c "vastbase_login_info=false"
    vb_guc set -I all -N all -c "session_timeout='30min'"
}

function WAL(){
    vb_guc set -I all -N all -c "wal_level=hot_standby"
    vb_guc set -I all -N all -c "full_page_writes=off"
    vb_guc set -I all -N all -c "wal_log_hints=on"
    vb_guc set -I all -N all -c "xloginsert_locks=8"
    vb_guc set -I all -N all -c "advance_xlog_file_num=10"
    vb_guc set -N all -I all -c "archive_mode=on"
    vb_guc set -N all -I all -c "archive_dest='$BACKUP_DIR/archive_wals/'"
}

function replicationAndSlots(){
    vb_guc set -I all -N all -c "wal_keep_segments=128"
    vb_guc set -I all -N all -c "max_wal_senders=8"
    vb_guc set -I all -N all -c "most_available_sync=on"
    vb_guc set -I all -N all -c "catchup2normal_wait_time=0"
    vb_guc set -I all -N all -c "wal_receiver_timeout=60s"
    vb_guc set -I all -N all -c "sync_config_strategy=none_node"
    vb_guc set -I all -N all -c "wal_sender_timeout=10s"
    vb_guc set -I all -N all -c "synchronous_commit=on"
    vb_guc set -I all -N all -c "synchronous_standby_names = '*'"
    vb_guc set -N all -I all -c "enable_slot_log=on"
}

function dbLog(){
    vb_guc set -I all -N all -c "log_duration=on"
    vb_guc set -I all -N all -c "log_line_prefix='%m %r %d %u [%x] [%p]'"
    vb_guc set -I all -N all -c "log_checkpoints=on"
    vb_guc set -I all -N all -c "log_statement='ddl'"
    vb_guc set -I all -N all -c "log_lock_waits=on"
    vb_guc set -I all -N all -c "log_timezone= 'PRC'"
}

function VACUUM(){
    vb_guc set -I all -N all -c "autovacuum_mode=mix"
    vb_guc set -I all -N all -c "autovacuum_max_workers=5"
    vb_guc set -I all -N all -c "autovacuum_naptime=20s"
    vb_guc set -I all -N all -c "autovacuum_vacuum_cost_delay=10"
    vb_guc set -I all -N all -c "autovacuum_vacuum_scale_factor=0.05"
    vb_guc set -I all -N all -c "autovacuum_analyze_scale_factor=0.02"
    vb_guc set -I all -N all -c "autovacuum_vacuum_threshold=200"
    vb_guc set -I all -N all -c "autovacuum_analyze_threshold=200"
    vb_guc set -I all -N all -c "vacuum_cost_limit=10000"
}

function perfStats(){
    vb_guc set -I all -N all -c "enable_stmt_track=on"
    vb_guc set -I all -N all -c "enable_resource_track=on"
    vb_guc set -I all -N all -c "enable_wdr_snapshot=on"
    vb_guc set -I all -N all -c "enable_auto_clean_unique_sql=on"
    vb_guc set -I all -N all -c "instr_unique_sql_count=200000"
    vb_guc set -I all -N all -c "track_stmt_stat_level='off,L1'"
    vb_guc set -I all -N all -c "log_min_duration_statement=3s"
    vb_guc set -I all -N all -c "track_activities=on"
    vb_guc set -I all -N all -c "track_activity_query_size=4096"
    vb_guc set -N all -I all -c "track_sql_count=on"
    vb_guc set -I all -N all -c "enable_instr_rt_percentile=off"
    vb_guc set -I all -N all -c "enable_opfusion=off"
}

function audit(){
    vb_guc set -N all -I all -c "audit_enabled=off"
    vb_guc set -N all -I all -c "audit_login_logout=7"
    vb_guc set -N all -I all -c "audit_grant_revoke=1"
    vb_guc set -N all -I all -c "audit_database_process=0"
    vb_guc set -N all -I all -c "audit_user_locked=0"
    vb_guc set -N all -I all -c "audit_user_violation=0"
    vb_guc set -N all -I all -c "audit_system_object=0"
    vb_guc set -N all -I all -c "audit_set_parameter=0"
    vb_guc set -N all -I all -c "audit_xid_info=0"
    vb_guc set -N all -I all -c "audit_resource_policy=off"
    vb_guc set -N all -I all -c "audit_file_remain_time=7"
    vb_guc set -N all -I all -c "audit_space_limit=5GB"
}

function otherKeyParams(){
    vb_guc set -I all -N all -c "enable_cbm_tracking=on"
    vb_guc set -I all -N all -c "behavior_compat_options='display_leading_zero,skip_insert_gs_source'"
    vb_guc set -I all -N all -c "cstore_buffers=16MB"
    vb_guc set -I all -N all -c "standby_shared_buffers_fraction=1"
    vb_guc set -I all -N all -c "checkpoint_segments=128"
    vb_guc set -I all -N all -c "checkpoint_completion_target=0.9"
    vb_guc set -I all -N all -c "max_files_per_process=100000"
    vb_guc set -I all -N all -c "lc_messages='en_US.UTF-8'"
    vb_guc set -I all -N all -c "lc_monetary='en_US.UTF-8'"
    vb_guc set -I all -N all -c "lc_numeric='en_US.UTF-8'"
    vb_guc set -I all -N all -c "lc_time='en_US.UTF-8'"
    vb_guc set -I all -N all -c "timezone= 'PRC'"
    vb_guc set -N all -I all -c "enable_mergejoin=on"
    vb_guc set -N all -I all -c "enable_nestloop=off"
    vb_guc set -N all -I all -c "enable_pbe_optimization=on"
    vb_guc set -N all -I all -c "enable_asp=on"
    vb_guc set -N all -I all -c "recovery_max_workers=4"
    vb_guc set -N all -I all -c "enable_alarm=off"
    vb_guc set -N all -I all -c "enable_codegen=off"
    vb_guc set -N all -I all -c "update_lockwait_timeout=5min"
    vb_guc set -N all -I all -c "lockwait_timeout=5min"
    vb_guc set -N all -I all -c "max_size_for_xlog_prune='100GB'"
    vb_guc set -N all -I all -c "enable_ustore=off"
    vb_guc set -N all -I all -c "random_page_cost=1.1"
    vb_guc set -I all -N all -c "enable_thread_pool=off"
    vb_guc set -I all -N all -c "temp_file_limit=50GB"
    vb_guc set -I all -N all -c "use_workload_manager=off"
    vb_guc set -N all -I all -c "rewrite_rule='magicset,enable_any_sublink_pullup_enhanced'"
    vb_guc set -N all -I all -c "enable_bbox_dump=on"
    vb_guc set -N all -I all -c "max_compile_functions=2147483647"
}

# 根据内存大小配置参数
memory=$memory
if [ \$memory -le 6 ]; then
    vb_guc set -I all -N all -c "max_process_memory=8GB"
    vb_guc set -I all -N all -c "effective_cache_size=4GB"
    vb_guc set -I all -N all -c "shared_buffers=128MB"
    vb_guc set -I all -N all -c "max_connections=100"
    vb_guc set -I all -N all -c "work_mem=4MB"
    vb_guc set -I all -N all -c "maintenance_work_mem=64MB"
    vb_guc set -I all -N all -c "wal_buffers=16MB"
    vb_guc set -I all -N all -c "max_prepared_transactions=200"
elif [ \$memory -gt 6 ] && [ \$memory -le 14 ]; then
    vb_guc set -I all -N all -c "max_process_memory=\$((memory*9/10))GB"
    vb_guc set -I all -N all -c "effective_cache_size=\$((memory*9/10))GB"
    vb_guc set -I all -N all -c "shared_buffers=\$((memory*2/10))GB"
    vb_guc set -I all -N all -c "max_connections=500"
    vb_guc set -I all -N all -c "work_mem=4MB"
    vb_guc set -I all -N all -c "maintenance_work_mem=128MB"
    vb_guc set -I all -N all -c "wal_buffers=16MB"
    vb_guc set -I all -N all -c "max_prepared_transactions=500"
elif [ \$memory -gt 14 ] && [ \$memory -le 62 ]; then
    vb_guc set -I all -N all -c "max_process_memory=\$((memory*8/10))GB"
    vb_guc set -I all -N all -c "effective_cache_size=\$((memory*8/10))GB"
    vb_guc set -I all -N all -c "shared_buffers=\$((memory*2/10))GB"
    vb_guc set -I all -N all -c "max_connections=1000"
    vb_guc set -I all -N all -c "work_mem=8MB"
    vb_guc set -I all -N all -c "maintenance_work_mem=256MB"
    vb_guc set -I all -N all -c "wal_buffers=64MB"
    vb_guc set -I all -N all -c "max_prepared_transactions=1000"
elif [ \$memory -gt 62 ]; then
    vb_guc set -I all -N all -c "max_process_memory=\$((memory*8/10))GB"
    vb_guc set -I all -N all -c "effective_cache_size=\$((memory*8/10))GB"
    vb_guc set -I all -N all -c "shared_buffers=\$((memory*3/10))GB"
    vb_guc set -I all -N all -c "max_connections=2000"
    vb_guc set -I all -N all -c "work_mem=16MB"
    vb_guc set -I all -N all -c "maintenance_work_mem=512MB"
    vb_guc set -I all -N all -c "wal_buffers=128MB"
    vb_guc set -I all -N all -c "max_prepared_transactions=3000"
else
    echo "内存配置可能存在问题，请检查"
fi

# 执行配置函数
WAL
replicationAndSlots
dbLog
VACUUM
perfStats
otherKeyParams
audit
SecureAccess

# 补充参数（不支持guc配置）
echo -e "\nlower_case_table_names=1\npassword_effect_time=36500\nenable_oranumber_type=off" >> $DATA_DIR/vastdata/postgresql.conf

# 配置pg_hba.conf
gs_guc set -I all -N all -h "host all all 0.0.0.0/0 sha256"

echo "数据库参数配置完成"
EOF

    # 设置脚本权限
    sudo chmod +x "$vb_guc_script"
    sudo chown "$USERNAME:$USERNAME" "$vb_guc_script"
    
    # 以vastbase用户执行配置脚本
    log "info" "执行数据库参数配置脚本"
    sudo -i -u "$USERNAME" bash <<EOF
    source ~/.Vastbase
    bash $vb_guc_script >> /home/$USERNAME/vb_guc.log 2>&1
EOF

    if [ $? -eq 0 ]; then
        log "info" "数据库参数配置完成，日志文件: /home/$USERNAME/vb_guc.log"
        
        # 设置磁盘占用阈值
        log "info" "设置数据库只读模式的磁盘占用阈值"
        sudo -i -u "$USERNAME" bash <<EOF
        source ~/.Vastbase
        cm_ctl set --param --server -k "datastorage_threshold_value_check=95" 2>/dev/null || true
EOF
        
        # 询问用户是否重启集群
        echo ""
        echo -e "\033[33m提示: 数据库参数配置已完成，部分参数需要重启集群才能生效\033[0m"
        read -p $'\e[33m是否现在重启集群以使参数生效? (y/n): \e[0m' restart_confirm
        
        if [[ "$restart_confirm" =~ ^[Yy]$ ]]; then
            # ==========================================
            # 阶段一：停止集群 (STOP)
            # ==========================================
            log "info" "开始停止集群..."
            sudo -u "$USERNAME" bash <<'STOP_EOF'
            set +e
            source ~/.Vastbase 2>/dev/null || source ~/.bashrc 2>/dev/null || true
            
            # 关键修复: 添加 < /dev/null 防止命令吞噬 stdin
            if command -v cm_ctl &>/dev/null; then
                cm_ctl stop < /dev/null 2>&1
            elif command -v gs_om &>/dev/null; then
                gs_om -t stop < /dev/null 2>&1
            fi
STOP_EOF

            # ==========================================
            # 阶段二：清理残留进程 (ROOT CLEANUP)
            # ==========================================
            log "info" "等待集群完全停止..."
            sleep 5
            
            retry_count=0
            # 循环检查进程，最多等待25秒
            while pgrep -u "$USERNAME" -f "gaussdb|has_" >/dev/null 2>&1 && [ $retry_count -lt 5 ]; do
                log "info" "检测到仍有数据库进程运行，等待... ($((retry_count+1))/5)"
                sleep 5
                retry_count=$((retry_count+1))
            done

            # 强制清理
            if pgrep -u "$USERNAME" -f "gaussdb|has_" >/dev/null 2>&1; then
                log "warn" "仍有进程运行，执行强制终止..."
                pkill -9 -u "$USERNAME" -f "gaussdb|has_" 2>/dev/null || true
                sleep 3
            else
                log "info" "集群已停止，进程已清理。"
            fi

            # ==========================================
            # 阶段三：启动集群 (START)
            # ==========================================
            log "info" "开始启动集群..."
            sudo -u "$USERNAME" bash <<'START_EOF'
            set +e
            source ~/.Vastbase 2>/dev/null || source ~/.bashrc 2>/dev/null || true
            
            log_ts() { echo "[$(date +'%Y-%m-%d %H:%M:%S')] $*"; }

            start_success=0
            
            # 1. 尝试 cm_ctl start
            if command -v cm_ctl &>/dev/null; then
                log_ts "执行 cm_ctl start ..."
                # 关键修复: 添加 < /dev/null
                cm_ctl start < /dev/null 2>&1
                if [ $? -eq 0 ]; then
                    start_success=1
                    log_ts "✓ cm_ctl start 命令执行成功"
                fi
            fi

            # 2. 如果失败，尝试 gs_om start
            if [ $start_success -eq 0 ] && command -v gs_om &>/dev/null; then
                log_ts "执行 gs_om -t start ..."
                gs_om -t start < /dev/null 2>&1
                if [ $? -eq 0 ]; then
                    start_success=1
                    log_ts "✓ gs_om start 命令执行成功"
                fi
            fi

            if [ $start_success -eq 0 ]; then
                log_ts "✗ 启动命令执行失败，请手动检查日志"
                exit 1
            fi

            # 3. 检查启动状态
            log_ts "等待集群状态就绪..."
            sleep 10
            
            check_pass=0
            for i in {1..5}; do
                if command -v cm_ctl &>/dev/null; then
                    if cm_ctl query 2>/dev/null | grep -qE "Normal|Primary|Standby"; then
                        check_pass=1
                        break
                    fi
                fi
                log_ts "正在等待集群就绪... ($i/5)"
                sleep 5
            done

            if [ $check_pass -eq 1 ]; then
                log_ts "✓✓✓ 集群状态检查通过 ✓✓✓"
                exit 0
            else
                log_ts "⚠ 集群已启动但状态检查超时，请稍后手动执行 'cm_ctl query' 确认"
                exit 0
            fi
START_EOF
            
            if [ $? -eq 0 ]; then
                log "info" "集群重启流程执行完毕"
            else
                log "warn" "集群启动过程中可能有报错，请检查控制台输出"
            fi
            
        else
            log "info" "用户选择跳过集群重启，参数将在下次重启后生效"
            log "warn" "提示: 部分参数需要重启集群才能生效，请稍后手动执行 'cm_ctl start' 或 'gs_om -t restart'"
        fi
    else
        log "warn" "数据库参数配置可能存在问题，请检查日志: /home/$USERNAME/vb_guc.log"
    fi
}

# 部署 check_packs 目录下的脚本到 vastbase 用户目录
deploy_check_packs_scripts() {
    log "info" "开始部署 check_packs 目录下的脚本"
    
    local check_packs_dir="$SCRIPT_DIR/check_packs"
    local user_home="/home/$USERNAME"
    local target_dir="$user_home/scripts"
    
    # 检查 check_packs 目录是否存在
    if [ ! -d "$check_packs_dir" ]; then
        log "warn" "check_packs 目录不存在: $check_packs_dir"
        log "warn" "跳过脚本部署"
        return 0
    fi
    
    # 创建目标目录
    if [ ! -d "$target_dir" ]; then
        sudo mkdir -p "$target_dir"
        sudo chown "$USERNAME:$USERNAME" "$target_dir"
        log "info" "已创建目标目录: $target_dir"
    fi
    
    # 查找所有脚本和工具文件（排除压缩包）
    local script_count=0
    local deployed_scripts=()
    
    # 定义要排除的文件扩展名（压缩包等）
    local exclude_exts=("tar" "tar.gz" "tar.bz2" "zip" "gz" "bz2" "rpm" "deb")
    
    # 使用数组来收集脚本文件（兼容 sh 和 bash）
    local script_files=()
    local temp_file=$(mktemp)
    
    # 查找所有文件（包括 .sh 文件、可执行文件、工具文件等，排除压缩包）
    # 注意：这里查找所有文件，然后通过排除列表过滤压缩包
    find "$check_packs_dir" -maxdepth 1 -type f 2>/dev/null > "$temp_file"
    
    # 从临时文件读取
    while IFS= read -r script_file; do
        [ -z "$script_file" ] && continue
        local file_basename=$(basename "$script_file")
        local should_exclude=0
        
        # 检查是否应该排除（压缩包等）
        for ext in "${exclude_exts[@]}"; do
            case "$file_basename" in
                *".$ext")
                    should_exclude=1
                    break
                    ;;
            esac
        done
        
        # 如果不应排除，添加到数组
        if [ $should_exclude -eq 0 ]; then
            script_files+=("$script_file")
        fi
    done < "$temp_file"
    
    # 清理临时文件
    rm -f "$temp_file"
    
    # 部署找到的脚本
    for script_file in "${script_files[@]}"; do
        local script_name=$(basename "$script_file")
        local target_file="$target_dir/$script_name"
        
        # 复制文件
        sudo cp "$script_file" "$target_file"
        sudo chown "$USERNAME:$USERNAME" "$target_file"
        sudo chmod +x "$target_file"
        
        deployed_scripts+=("$script_name")
        script_count=$((script_count + 1))
        log "info" "已部署脚本: $script_name -> $target_file"
    done
    
    # 如果没有找到脚本文件，给出提示
    if [ $script_count -eq 0 ]; then
        log "warn" "在 check_packs 目录中未找到可部署的脚本文件"
        log "info" "支持的脚本类型: .sh 文件、可执行文件、工具文件（如 vb_tool_v1.3.4）等"
        log "info" "注意: 压缩包文件（.tar, .tar.gz, .tar.bz2, .zip 等）会被自动排除"
        return 0
    fi
    
    log "info" "共部署 $script_count 个脚本文件到: $target_dir"
    log "info" "已部署的脚本列表:"
    for script in "${deployed_scripts[@]}"; do
        log "info" "  - $script"
    done
    
    # 显示脚本路径提示
    log "info" "脚本已部署到 vastbase 用户目录，可以使用以下方式执行："
    log "info" "  sudo -u $USERNAME $target_dir/<脚本名>"
    log "info" "  或切换到 vastbase 用户后执行: cd ~/scripts && ./<脚本名>"
    
    return 0
}

# 配置统计数据目录（tmpfs）
configure_stats_directory() {
    log "info" "开始配置统计数据目录（tmpfs）"
    
    local tmpfs_dir="/stat_tmp/pg_stat_tmp"
    local service_file="/etc/systemd/system/set_tmpfs_owner.service"
    
    # 创建tmpfs目录
    sudo mkdir -p "$tmpfs_dir"
    
    # 检查/etc/fstab中是否已有配置
    if ! grep -q "$tmpfs_dir" /etc/fstab; then
        echo "tmpfs $tmpfs_dir tmpfs defaults,size=1G,noatime 1 1" | sudo tee -a /etc/fstab > /dev/null
        log "info" "已添加tmpfs配置到/etc/fstab"
    else
        log "info" "tmpfs配置已存在于/etc/fstab"
    fi
    
    # 挂载tmpfs
    if ! mountpoint -q "$tmpfs_dir"; then
        sudo mount -a
        if [ $? -eq 0 ]; then
            log "info" "tmpfs挂载成功"
        else
            log "warn" "tmpfs挂载失败，请检查配置"
        fi
    else
        log "info" "tmpfs已挂载"
    fi
    
    # 创建systemd服务文件用于开机自动授权
    cat <<EOF | sudo tee "$service_file" > /dev/null
[Unit]
Description=Set tmpfs mount point owner to Vastbase
After=local-fs.target
Requires=local-fs.target

[Service]
Type=oneshot
ExecStart=/bin/chown -R $USERNAME:$GROUPNAME /stat_tmp

[Install]
WantedBy=multi-user.target
EOF

    # 启用并启动服务
    sudo systemctl daemon-reload
    sudo systemctl enable set_tmpfs_owner > /dev/null 2>&1
    sudo systemctl start set_tmpfs_owner
    
    # 设置目录权限
    sudo chown -R "$USERNAME:$GROUPNAME" /stat_tmp
    
    # 配置数据库参数
    log "info" "配置数据库stats_temp_directory参数"
    sudo -i -u "$USERNAME" bash <<EOF
    source ~/.Vastbase
    gs_guc reload -N all -c "stats_temp_directory='/stat_tmp/pg_stat_tmp'"
EOF

    log "info" "统计数据目录配置完成"
}

# 安装OSWatch依赖包
exe_oswatch_dependencies() {
    log "info" "开始安装OSWatch依赖包"
    
    # 检查 yum 是否安装
    if ! command -v yum &> /dev/null; then
        log "error" "yum 工具未安装"
        return 1
    fi
    
    # 检查 yum 配置
    if ! yum repolist > /dev/null 2>&1; then
        log "warn" "yum 配置可能存在问题"
    fi
    
    # OSWatch 依赖包列表
    local osw_deps=("sysstat" "procps-ng" "net-tools" "iproute" "lsof" "dmidecode" "traceroute")
    log "info" "OSWatch依赖包列表: ${osw_deps[*]}"
    
    # 安装依赖包
    local failed_count=0
    for package in "${osw_deps[@]}"; do
        if sudo yum list installed "$package" &> /dev/null; then
            log "info" "依赖包 $package 已安装"
            echo "依赖包 $package 已安装"
        else
            log "info" "正在安装依赖包: $package"
            if sudo yum install -y "$package"; then
                log "info" "依赖包 $package 安装成功"
                echo "依赖包 $package 安装成功"
            else
                log "error" "依赖包 $package 安装失败"
                echo "依赖包 $package 安装失败"
                failed_count=$((failed_count + 1))
            fi
        fi
    done
    
    if [ $failed_count -gt 0 ]; then
        log "warn" "有 $failed_count 个依赖包安装失败"
        log "warn" "OSWatch 可能无法收集某些数据，但会继续安装"
    fi
    
    # 检查关键工具是否存在
    log "info" "检查关键工具是否存在"
    local required_tools=("sar" "iostat" "mpstat" "vmstat" "top" "netstat" "ss" "lsof" "free" "df" "dmidecode" "traceroute")
    local missing_tools=()
    
    for tool in "${required_tools[@]}"; do
        if command -v "$tool" &> /dev/null; then
            log "info" "工具 $tool 已找到: $(which $tool)"
        else
            log "warn" "工具 $tool 未找到"
            missing_tools+=("$tool")
        fi
    done
    
    if [ ${#missing_tools[@]} -gt 0 ]; then
        log "warn" "以下工具未找到: ${missing_tools[*]}"
        log "warn" "OSWatch 可能无法收集某些数据，但会继续安装"
    else
        log "info" "所有关键工具检查通过"
    fi
    
    # 检查 /proc/slabinfo（某些系统可能没有此文件，这是正常的）
    if [ ! -r /proc/slabinfo ]; then
        log "info" "注意: /proc/slabinfo 不可访问（某些系统可能没有此文件，这是正常的）"
    fi
    
    return 0
}

# 配置OSWatch监控
configure_oswatch() {
    log "info" "开始配置OSWatch监控"
    
    # 1. 安装依赖包
    print_title "安装OSWatch依赖包"
    exe_oswatch_dependencies
    
    # 2. 查找 OSWatch 安装包
    local oswbb_tar=""
    local check_packs_dir="$SCRIPT_DIR/check_packs"
    
    if [ -d "$check_packs_dir" ]; then
        oswbb_tar=$(find "$check_packs_dir" -maxdepth 1 -name "oswbb*.tar" -type f 2>/dev/null | head -1)
    fi
    [ -z "$oswbb_tar" ] && oswbb_tar=$(find "$SCRIPT_DIR" -maxdepth 1 -name "oswbb*.tar" -type f 2>/dev/null | head -1)

    if [ -z "$oswbb_tar" ] || [ ! -f "$oswbb_tar" ]; then
        log "warn" "未找到OSWatch安装包，跳过配置"
        return 0
    fi
    
    # 3. 解压配置
    local oswbb_dir="$BACKUP_DIR/oswbb"
    if [ -d "$oswbb_dir" ]; then
        log "warn" "OSWatch目录已存在"
        read -p "$(echo -e '\033[33m是否删除并重新解压? (y/n): \033[0m')" -n 1 -r
        echo
        [[ $REPLY =~ ^[Yy]$ ]] && sudo rm -rf "$oswbb_dir"
    fi
    
    if [ ! -d "$oswbb_dir" ]; then
        sudo tar -xf "$oswbb_tar" -C "$BACKUP_DIR"
        sudo chown -R "$USERNAME:$USERNAME" "$oswbb_dir"
    fi
    
    # 4. 配置私有网络追踪 (private.net)
    sudo [ -f "$oswbb_dir/DBprivate.net" ] && sudo mv "$oswbb_dir/DBprivate.net" "$oswbb_dir/private.net"
    echo "# Linux Network Trace" | sudo tee "$oswbb_dir/private.net" > /dev/null
    if command -v traceroute &>/dev/null; then
        IFS=',' read -ra ip_array <<< "$CLUSTER_IP"
        for i in "${!ip_array[@]}"; do
            echo "echo \"\$(date +'%Y-%m-%d %H:%M:%S') \$(traceroute -r -F vdb$((i+1)) 2>/dev/null | grep -v '^traceroute' | tr '\n' ' ')\"" | sudo tee -a "$oswbb_dir/private.net" > /dev/null
        done
    fi
    sudo chmod +x "$oswbb_dir/private.net"
    
    # 5. 创建 scripts 目录并配置 checkOSWatch.sh
    # 注意：此处将 pgrep 替换为 ps -ef | grep 组合
    sudo mkdir -p "$oswbb_dir/scripts"
    cat <<EOF | sudo tee "$oswbb_dir/scripts/checkOSWatch.sh" > /dev/null
#!/bin/bash
checkPath="$BACKUP_DIR/oswbb/scripts"
oswDir="$BACKUP_DIR/oswbb"
cd "\$oswDir" || exit 1

# 关键修复：改用 ps -ef | grep 检查进程，避开 pgrep Bug
if ! ps -ef | grep -E "oswbb.sh|oswiostat.sh|oswvmstat.sh" | grep -v grep > /dev/null; then
    if [ -f "./startOSWbb.sh" ]; then
        chmod +x ./startOSWbb.sh
        nohup ./startOSWbb.sh 10 720 gzip > startOSWbb.sh.out 2>&1 &
        sleep 3
        echo "\$(date +'%Y-%m-%d %H:%M:%S') OSWatch已尝试重新启动" >> "\$checkPath/checkOSWatch.sh.out"
    fi
else
    echo "\$(date +'%Y-%m-%d %H:%M:%S') OSWatch运行正常" >> "\$checkPath/checkOSWatch.sh.out"
fi
EOF
    sudo chmod +x "$oswbb_dir/scripts/checkOSWatch.sh"
    sudo chown -R "$USERNAME:$USERNAME" "$oswbb_dir"

    # 6. 配置定时任务
    sudo -i -u "$USERNAME" bash <<EOF
    (crontab -l 2>/dev/null | grep -v "checkOSWatch.sh"; echo "*/5 * * * * sh $oswbb_dir/scripts/checkOSWatch.sh 1> $oswbb_dir/scripts/checkOSWatch.sh.out 2>&1") | crontab -
EOF

    # 7. 启动 OSWatch
    log "info" "执行启动脚本..."
    sudo -i -u "$USERNAME" bash <<EOF
    cd "$oswbb_dir"
    # 启动前先检查，同样改用 ps 方式
    if ps -ef | grep -E "oswbb.sh|oswiostat.sh|oswvmstat.sh" | grep -v grep > /dev/null; then
        echo "OSWatch已在运行，跳过启动"
    else
        chmod +x ./startOSWbb.sh
        nohup ./startOSWbb.sh 10 720 gzip > startOSWbb.sh.out 2>&1 &
        sleep 5
        if ps -ef | grep -E "oswbb.sh|oswiostat.sh|oswvmstat.sh" | grep -v grep > /dev/null; then
            echo "OSWatch成功启动"
        else
            echo "OSWatch启动可能失败，请查看 startOSWbb.sh.out"
            exit 1
        fi
    fi
EOF

    if [ $? -eq 0 ]; then
        log "info" "OSWatch监控配置完成"
    else
        log "error" "OSWatch启动存在异常，请检查环境和文件 $checkPath/checkOSWatch.sh.out"
    fi
}


cluster_master_install(){
   print_title "解压has包"
   has_install_packages

   print_title "配置xml文件"
   case $install_mode in
       4)
        cluster_xml_2
        ;;
       5)
        cluster_xml_3
        ;;
    esac

   print_title "上传License"
   has_upload_license
   
   print_title "预安装"
   cluster_preinstall
   
   print_title "开始安装数据库"
   cluster_install_database

   print_title "添加bash参数"
   add_bashrc
   
   # 交互式选择后续步骤
   post_install_config
}

# 集群安装
cluster_install(){

    print_title "创建用户与目录"
    has_install_dir
    
    print_title "判断主备，主库安装集群"

    #判断主备
    if [[ $node_index -eq 1 ]]; then
        log "info" "本机是主库，开始安装集群"
        cluster_master_install
    else
        log "info" "本机是备库，不需要安装数据库"
    fi
    

}

## 主执行流程
main() {
    echo "++++++++ 开始安装数据库 ++++++++"

    # 检查操作系统
    check_os

    # 开始操作系统配置
    echo ""
    echo "操作系统预安装项如下:"
    echo "1.防火墙配置"
    echo "2.SELinux配置"
    echo "3.透明大页配置"
    echo "4.IPC配置"
    echo "5.资源限制limit配置"
    echo "6.内核参数配置"
    echo "7.安装yum依赖"
    echo "8.Python3环境检查"
    echo ""
    read -p $'\e[33m是否进行操作系统预安装 (y/n): \e[0m' continue_pre
    if [[ ! "$continue_pre" =~ ^[Yy]$ ]]; then  
    	log "info" "跳过操作系统预安装"
    else
        pre_install
    fi
    # 确认是否继续
    echo ""
    echo "请选择下一步操作:"
    echo "1. 继续安装数据库"
    echo "2. 跳过安装，直接进入后续配置步骤（适用于数据库已安装的情况）"
    echo "0. 退出脚本"
    read -p $'\e[33m请输入选项 (1/2/0): \e[0m' continue_choice
    
    case $continue_choice in
        1)
            # 继续安装数据库
            ;;
        2)
            # 跳过安装，直接进入后续配置步骤
            echo ""
            echo -e "\033[33m注意：此选项仅适用于HAS模式的数据库（已完成安装但需要配置后续步骤）\033[0m"
            log "info" "进入后续配置步骤"
            post_install_config
            log "info" "后续配置步骤完成"
            exit 0
            ;;
        0)
            log "info" "用户退出"
            exit 0
            ;;
        *)
            log "error" "无效的选项"
            exit 1
            ;;
    esac
    
    # 选择安装模式
    echo "请选择安装模式:"
    echo "************ 单机 **********"
    echo "1. 疾控包安装"
    echo "2. 普通包安装(不建议生产)"
    echo "3. HAS+普通包安装"
    #echo "X. 一体包安装（因生产要求暂不支持）"
    echo "************ 集群 **********"
    echo "4. 一主一备集群(3CM2DN)"
    echo "5. 一主两备集群(3CM3DN)"
    read  -p $'\e[33m请输入选项 (1/2/3/4/5): \e[0m' install_mode
    
    case $install_mode in
        1)
            db_install
            ;;
        2)	      
	    db_install
	    ;;
        3)
            has_db_install
            ;;
	4)  
            pre_install_cluster
            cluster_install
	    ;;
	5) 
            pre_install_cluster
	    cluster_install
     	    ;;
        *)
            log "error" "无效的安装模式"
            exit 1
            ;;
    esac
    
    log "info" "数据库安装完成"
}

# 执行主函数
main



