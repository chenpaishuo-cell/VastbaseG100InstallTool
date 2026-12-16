# Vastbase G100 自动化安装工具

## JSON 配置项

编辑 `config/install_config.json`：

```json
{
  "CLUSTER_IP": ["192.168.1.10"],
  "ROOT_PASSWORD": "your_password",
  "USERNAME": "vastbase",
  "GROUPNAME": "vastbase",
  "DB_PASSWORD": "your_db_password",
  "VBADMIN_PASSWORD": "your_vbadmin_password",
  "DB_COMPATIBILITY": "A",
  "SUDOERS_FULL_RANGE": true,
  "PGPORT": "5432",
  "NODE_NAMES": [],
  "VIP": "",
  "SSH_PORT": "",
  "SSH_IP_LIST": [],
  "DATA_LISTEN_IPS": [],
  "HOME_SITE": "/home/vastbase/vasthome",
  "TOOL_SITE": "/home/vastbase/tool",
  "SOFT_SITE": "/data/soft",
  "HAS_SITE": "/home/vastbase/has",
  "DATA_DIR": "/data",
  "BACKUP_DIR": "/backup",
  "GUC_CONF": "config/vb_guc_conf.sh",
  "PKG_ECOSYSTEM": "",
  "IF_CHROND": "0",
  "PACKAGE_NORMAL": "packages/Vastbase-G100-xxx.tar.gz",
  "PACKAGE_HAS": "packages/HAS-G100-xxx.tar.gz",
  "LICENSE_FILE": "packages/license_file"
}
```

| 键 | 必选 | 默认值 | 说明 |
|---|---|---|---|
| `CLUSTER_IP` | 是 | — | 集群节点 IP 列表，`["192.168.1.10"]` 单机 |
| `ROOT_PASSWORD` | 是 | — | root 密码。字符串=所有节点相同；列表=按节点分别指定（异步模式），数量须与 `CLUSTER_IP` 一致 |
| `USERNAME` | 否 | `vastbase` | 数据库操作系统用户名 |
| `GROUPNAME` | 否 | `vastbase` | 数据库操作系统组名 |
| `DB_PASSWORD` | 否 | — | 数据库用户密码 |
| `OS_PASSWORD` | 否 | — | Linux 用户的操作系统密码 |
| `VBADMIN_PASSWORD` | 否 | — | vbadmin 管理员密码 |
| `DB_COMPATIBILITY` | 否 | `A` | 兼容模式：`A`=Oracle, `B`=MySQL, `PG`=PostgreSQL, `MSSQL`=SQL Server |
| `SUDOERS_FULL_RANGE` | 否 | `true` | 是否给 dbuser 配置完整 sudo 权限。`true`= `ALL=(ALL) NOPASSWD: ALL`；`false`= `ALL=(ALL:ALL) NOPASSWD:/usr/sbin/ifconfig,/bin/fio` |
| `PGPORT` | 否 | `5432` | 数据库端口 |
| `CM_SERVER_PORT` | 否 | `15000` | CM 服务端口 |
| `NODE_NAMES` | 否 | `[]` | 各节点 hostname 列表，数量须与 `CLUSTER_IP` 一致，为空时自动获取 |
| `VIP` | 否 | — | 虚拟 IP（HA 模式） |
| `SSH_PORT` | 否 | `22` | SSH 端口，同时写入 XML 和 CLI `-P` |
| `SSH_IP_LIST` | 否 | `[]` | 服务 IP 列表（多网卡场景），数量须与 `CLUSTER_IP` 一致 |
| `DATA_LISTEN_IPS` | 否 | `[]` | 内部通信 IP 列表（多网卡场景），数量须与 `CLUSTER_IP` 一致 |
| `HOME_SITE` | 否 | `/home/vastbase/vasthome` | 数据库 Home 目录 |
| `TOOL_SITE` | 否 | `/home/vastbase/tool` | 工具目录 |
| `SOFT_SITE` | 否 | `/data/soft` | 软件包目录 |
| `HAS_SITE` | 否 | `/home/vastbase/has` | HAS 目录 |
| `DATA_DIR` | 否 | `/data` | 数据目录 |
| `BACKUP_DIR` | 否 | `/backup` | 备份目录 |
| `GUC_CONF` | 否 | `config/vb_guc_conf.sh` | 装后刷入的标准化参数脚本路径。优先级：WebUI 上传件 > 按版本/模式自动匹配 > 默认模板（v3.0.1） |
| `PKG_ECOSYSTEM` | 否 | `""` | 包管理体系：`rpm`/`rhel`/`deb`，空则自动检测 |
| `IF_CHROND` | 否 | `0` | 是否启用时间同步：`1`=启用, `0`=禁用 |
| `PACKAGE_NORMAL` | 是 | — | 数据库主包路径（相对 `packages/`） |
| `PACKAGE_HAS` | 否 | — | HAS 包路径 |
| `PACKAGE_OSWBB` | 否 | — | OSWatcher 包路径 |
| `LICENSE_FILE` | 否 | — | License 文件路径 |
| `YUM_REPO` | 否 | — | 离线镜像源包路径（tar.gz），结构见下方 |

### dbuser sudo 权限

安装阶段创建 Linux 用户后，会尝试为 `USERNAME` 配置免密 sudo，以支持集群 VIP 相关命令执行：

- 默认使用 `SUDOERS_FULL_RANGE=true`，写入 `ALL=(ALL) NOPASSWD: ALL`
- 若设为 `false`，仅授予 `ifconfig` 和 `fio` 两个命令的免密 sudo
- 工具会自动执行 `visudo -c` 和免密 sudo 验证
- 若自动配置失败，安装不会中止，但日志会告警提示“虚拟IP可能无法正常工作”，并要求手工补齐 sudoers 规则

### 安装流程控制（`_INSTALL_FLOW`）

由 WebUI 表单自动生成，CLI 不直接使用。

| 键 | 默认值 | 说明 |
|---|---|---|
| `preinstall` | `true` | 是否执行装前系统配置 |
| `install` | `true` | 是否执行核心安装 |
| `postinstall` | `true` | 是否执行装后配置 |
| `standardParams` | `true` | 刷入标准化数据库参数 |
| `statsDir` | `true` | 配置统计数据目录 |
| `oswatch` | `true` | 部署 OSWatcher |
| `systemd` | `false` | 配置 systemd 服务 |
| `backup` | `false` | 配置自动备份 |
| `osPatches` | `[]` | 要运行的 OS 补丁类名列表；键存在时空列表=全不选（跳过所有补丁），键缺失才回落为运行所有匹配补丁（v3.0.1 B2） |

### 安装流程阶段

| 阶段 | 触发条件 | 说明 |
|---|---|---|
| Phase 0 | 始终 | 配置各节点 hostname |
| Phase 0.5 | 多节点 + 异步密码或 deb 生态 | 手动建立 root SSH 互信 |
| Phase 0.6 | 多节点 + 同步密码 | 清理 `/etc/hosts` 冲突条目 |
| Phase 1 | 始终 | 装前系统配置（防火墙、内核参数、依赖包、用户、OS Patch） |
| Phase 1.5 | 集群 + deb 生态 | 手动建立 dbuser SSH 互信（规避 `gs_sshexkey` 兼容问题） |
| Phase 2 | 始终 | 核心安装（解压、XML、gs_preinstall、gs_install） |
| Phase 3 | 始终 | 装后配置（环境变量、stats、OSWatch、systemd、数据库参数、vbadmin） |
| Phase 4 | `_INSTALL_FLOW.backup=true` | 备份配置（`vb_probackup`、crontab） |

### 备份参数（`BACKUP`）

| 键 | 默认值 | 说明 |
|---|---|---|
| `instance` | `BACKUP` | 备份实例名 |
| `logDir` | `/home/vastbase/vbbackup` | 备份日志目录 |
| `parallel` | `4` | 并行线程数 |
| `retentionDays` | `7` | 全量备份保留天数 |
| `fullCopies` | `2` | 全量备份保留份数 |
| `archiveDays` | `3` | 归档日志保留天数 |
| `compress` | `zlib` | 压缩算法：`zlib` / `lz4` / `zstd` / `none` |
| `compressLevel` | `5` | 压缩级别 |

### WebUI 隐藏字段

以下由 WebUI 自动生成，不在 JSON 配置文件中：

| 键 | 说明 |
|---|---|
| `_WEB_NODES` | WebUI 表单中每台机器的完整信息（IP/密码/多网卡等） |
| `_DB_COMPATIBILITY_LABEL` | 兼容模式显示名（`Oracle` / `MySQL` / `PostgreSQL` / `SQL Server`） |
| `_NTP_SERVER_IP` | NTP 服务器 IP（多节点时取最后一个节点） |
| `_PROJECT_ROOT` | 项目根目录绝对路径 |

### 离线镜像源包

`YUM_REPO` 指向一个 `.tar` 或 `.tar.gz` 格式的离线镜像源包，装前阶段会自动解压到目标机器并配置本地 yum 源。

目录结构：

```
*.tar.gz（或 *.tar）
└── vastbase.repo/
    ├── packages/
    │   ├── zlib-devel-*.rpm
    │   ├── libaio-*.rpm
    │   └── ...
    └── repodata/
        ├── repomd.xml
        └── *.bz2
```

该包需提前在同架构、同系统版本的联网环境中构建，`repodata/` 由 `createrepo` 生成。

## CLI 参数

| 参数 | 必选 | 默认值 | 说明 |
|---|---|---|---|
| `--mode, -m` | 否 | `1dn` | 安装模式：`1dn` / `1cm1dn` / `2cm2dn` / `3cm2dn` / `3cm3dn` / `uninstall` |
| `--config, -c` | 否 | `config/install_config.json` | 配置文件路径 |
| `--host, -H` | 否* | 取配置首个 IP | SSH 主机地址 |
| `--port, -P` | 否 | `22` | SSH 端口 |
| `--user, -u` | 否 | `root` | SSH 用户名 |
| `--password, -p` | 否* | 取配置 ROOT_PASSWORD | SSH 密码 |
| `--skip-preinstall` | 否 | — | 跳过装前系统配置 |
| `--skip-install` | 否 | — | 跳过核心安装 |
| `--skip-postinstall` | 否 | — | 跳过装后配置 |
| `--skip-postcheck` | 否 | — | 跳过装后 vcheck 上线检查 |
| `--log-level` | 否 | `INFO` | 日志级别：`DEBUG` / `INFO` / `WARN` / `ERROR` |

\* `--host` 和 `--password` 在使用配置文件时可省略，CLI 独立运行时通常需要指定。

## 装后上线检查（vcheck）

v3.0.1 起装后检查使用内嵌的 vcheck 0.12.8 巡检工具（`packages/vcheck/` 三架构二进制，随发布包分发）：

- 安装完成后自动在 DN 节点以 root 本机形态执行 `vcheck check -t PRECHECK -P <PGPORT> -U <安装用户>`，全程零密码依赖
- 巡检报告 HTML 自动拉回到工具运行机的 `logs/vcheck_<主机IP>_<时间>.html`，多机文件名不互踩
- FATAL/ERROR 告警不阻断安装流程，报告交人工判读；`--skip-postcheck` 可跳过

## 启动方式

### Windows

下载 `vastbase-auto-install-win64.zip` 并解压。

**WebUI 模式：** 双击 `web_app.exe`，浏览器访问 `http://localhost:5000`。

**CLI 模式：** 编辑 `config/install_config.json` 后运行：

```cmd
main.exe -m 1dn
```

### 在线安装（已有 Python 3.6+）

```bash
pip install -r requirements.txt
python main.py --mode 1dn
```

### WebUI 模式

```bash
python web_app.py
# 浏览器访问 http://localhost:5000
```

环境变量 `WEBUI_PORT` 可指定端口（默认 5000）。

### 离线部署（无外网环境）

```bash
# 1. 上传 release 包到目标机器
scp auto-install-python-release.tar.gz root@target:/opt/

# 2. 解压并安装离线依赖
tar xzf auto-install-python-release.tar.gz
bash install.sh
source venv/bin/activate

# 3. 启动安装
python main.py --mode 3cm3dn

# 或启动 WebUI
python web_app.py
```
