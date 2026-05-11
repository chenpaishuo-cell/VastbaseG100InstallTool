# Vastbase 自动化安装工具

Vastbase G100 数据库自动化安装工具，支持单机和集群拓扑，提供 CLI 和 WebUI 两种操作方式。完全离线运行，不依赖外部网络。

## 支持的拓扑模式

| 模式 | 说明 | 节点数 |
|------|------|--------|
| `1dn` | 单机（无 CM） | 1 |
| `1cm1dn` | 1 节点，CM + DN 共存 | 1 |
| `2cm2dn` | 2 节点，各部署 CM + DN | 2 |
| `3cm2dn` | 3 节点，3 CM + 2 DN（其中 2 节点兼跑 DN） | 3 |
| `3cm3dn` | 3 节点，各部署 CM + DN | 3 |

## 目录结构

```
auto-install-python/
├── main.py              # CLI 入口
├── web_app.py           # WebUI 入口
├── VERSION              # 版本号源文件
├── install.sh           # 离线环境初始化脚本
├── release.sh           # 发布包打包脚本
├── download_deps.sh     # Python 离线依赖下载脚本
├── requirements.txt     # 依赖声明
├── config/
│   ├── install_config.json   # 安装配置模板
│   ├── vb_guc_conf.sh        # 数据库参数配置脚本模板（默认）
│   └── vb_guc_conf_*.sh      # 其他版本参数脚本（可选）
├── core/                # SSH 执行、命令运行、交互处理
├── stages/              # 安装各阶段模块
├── utils/               # XML 生成、文件传输、日志
├── templates/           # WebUI HTML 模板
├── static/              # WebUI 静态资源
├── packages/            # 安装包存放目录（需手动放入）
└── dependencies/        # Python 离线 wheel 包（按架构和版本分目录）
```

## 快速开始

### 前提条件

- 目标机器：CentOS 7/8、Kylin V10、openEuler、Rocky Linux、Ubuntu、Debian、UOS 等 Linux 发行版
- 已安装 `python3`（3.6 ~ 3.9）和 `tar`
- 拥有 root 权限
- 运行本工具的机器需要通过 SSH 连接到所有目标节点

### 客户环境初始化

**1. 解压离线发布包**

将离线包上传到客户环境并解压：

```bash
tar -xzf auto-install-python-release.tar.gz
cd auto-install-python-release
```

**2. 初始化 Python 环境**

```bash
bash install.sh
```

`install.sh` 会自动检测系统架构（x86_64 / aarch64）和 Python 版本，从 `dependencies/` 中匹配对应的 wheel 包，创建 venv 并离线安装所有依赖。

输出示例：

```
[INFO] System: x86_64 | Python: 3.6 | Deps: manylinux2014_x86_64_py36
[INFO] venv created at /path/to/venv
[INFO] 17 wheels installed
=========================================
  Done! Activate with:
    source /path/to/venv/bin/activate
=========================================
```

**3. 启动 WebUI**

离线环境使用 venv：

```bash
source venv/bin/activate
python web_app.py
```

有网络环境可直接安装依赖并启动：

```bash
pip install -r requirements.txt
python web_app.py
```

浏览器访问 `http://<本机IP>:5000`。

或使用 **CLI** 方式：

```bash
source venv/bin/activate
python main.py -c config/install_config.json -m 1dn \
    --host 192.168.1.100 --password 'your_root_password'
```

## 离线发布包构建

### 准备安装包

将以下文件放入 `packages/` 目录：

```
packages/
├── Vastbase-G100-<版本>-Linux-x86_64-no_mot-<日期>.tar.gz   # Vastbase 安装包
├── HAS-G100-<版本>-Linux-x86_64-<日期>.tar.gz                # HAS 安装包
├── oswbb840_v4.3.tar                                          # OSWatch 监控包（可选）
└── Vastbase_G100_license_<日期>                               # 许可证文件（可选）
```

> aarch64 环境需准备对应架构的安装包。

### 下载 Python 离线依赖

在有网络的开发机上执行：

```bash
bash download_deps.sh
```

该脚本会下载所有平台和 Python 版本的 wheel 包到 `dependencies/` 目录。

支持的矩阵：

| 架构 | Python 版本 |
|------|-------------|
| x86_64 | 3.6, 3.7, 3.8, 3.9 |
| aarch64 | 3.6, 3.7, 3.8, 3.9 |

### 打包发布

```bash
bash release.sh [名称]
# 默认: auto-install-python-release
# 自定义: bash release.sh vastbase-install-v3.0
```

产物位于 `dist/<名称>.tar.gz`，包含所有必要文件（排除 `__pycache__`、`venv`、`logs` 等）。

## Python 离线依赖更新

### 场景：目标环境 Python 版本不在已有集合中

例如目标机器是 Python 3.10，当前 `dependencies/` 中没有对应 wheel。

**方法一：运行下载脚本（需要网络）**

编辑 `download_deps.sh` 中的 `PY_VERSIONS` 变量，添加新版本号，然后执行：

```bash
bash download_deps.sh
```

**方法二：手动下载单个 wheel**

如果只需补充特定版本，可手动下载到对应目录：

```bash
# 创建目标目录
mkdir -p dependencies/manylinux2014_x86_64_py310

# 下载 wheel
pip download \
    --dest dependencies/manylinux2014_x86_64_py310 \
    --python-version 310 \
    --platform manylinux2014_x86_64 \
    --only-binary=:all: \
    Flask paramiko
```

> 目录命名规则：`manylinux2014_{架构}_py{主版本}{次版本}`，如 `manylinux2014_x86_64_py310`。

### install.sh 匹配逻辑

`install.sh` 按 `架构 + Python版本` 自动匹配 `dependencies/` 下的子目录：

1. 检测 `uname -m` → x86_64 或 aarch64
2. 检测 `python3 --version` → 提取主版本号和次版本号
3. 拼接 `manylinux2014_{arch}_py{major}{minor}` 作为目录名
4. 若目录不存在则报错并列出可用目录

## 配置说明

编辑 `config/install_config.json`：

```json
{
  "CLUSTER_IP": ["192.168.1.100"],
  "NODE_NAMES": [],
  "VIP": "",
  "SSH_PORT": "",
  "SSH_IP_LIST": [],
  "DATA_LISTEN_IPS": [],
  "ROOT_PASSWORD": "Vast@2026",
  "USERNAME": "vastbase",
  "GROUPNAME": "vastbase",
  "OS_PASSWORD": "Vast@2026",
  "DB_PASSWORD": "Vast@2026",
  "VBADMIN_PASSWORD": "Vast@2026",
  "DB_COMPATIBILITY": "PG",
  "PGPORT": "5432",
  "HOME_SITE": "/home/vastbase/vasthome",
  "TOOL_SITE": "/home/vastbase/tool",
  "SOFT_SITE": "/data/soft",
  "HAS_SITE": "/home/vastbase/has",
  "DATA_DIR": "/data",
  "BACKUP_DIR": "/data/backup",
  "SERVICE_FILE": "/usr/lib/systemd/system/vastbase.service",
  "GUC_CONF": "config/vb_guc_conf.sh",
  "PACKAGE_NORMAL": "packages/Vastbase-G100-xxx.tar.gz",
  "PACKAGE_HAS": "packages/HAS-G100-xxx.tar.gz",
  "PACKAGE_OSWBB": "packages/oswbb840_v4.3.tar",
  "LICENSE_FILE": "packages/Vastbase_G100_license_xxx",
  "YUM_REPO": "",
  "PKG_ECOSYSTEM": "",
  "IF_CHROND": "0",
  "BACKUP": {
    "instance": "BACKUP",
    "logDir": "/home/vastbase/vbbackup",
    "parallel": "4",
    "retentionDays": "7",
    "fullCopies": "2",
    "archiveDays": "3",
    "compress": "zlib",
    "compressLevel": "5"
  }
}
```

### 关键字段说明

| 字段 | 说明 | 默认值 |
|------|------|--------|
| `CLUSTER_IP` | 集群节点 IP 列表（单机填一个） | `["127.0.0.1"]` |
| `NODE_NAMES` | 各节点 hostname，空则自动获取 | `[]` |
| `VIP` | 集群浮动 IP，多 DN 架构可用 | `""` |
| `SSH_PORT` | 写入 XML 的节点 SSH 端口，WebUI 同时传递给 CLI `-P` | `""` |
| `SSH_IP_LIST` | 多网卡场景的 SSH/业务 IP 列表 | `[]` |
| `DATA_LISTEN_IPS` | 多网卡场景的内部通信 IP 列表 | `[]` |
| `ROOT_PASSWORD` | root SSH 密码（字符串或列表，见下文） | - |
| `USERNAME` / `GROUPNAME` | 数据库操作系统用户 | `vastbase` |
| `OS_PASSWORD` | 数据库用户 SSH 密码 | - |
| `DB_PASSWORD` | 数据库超级用户密码 | - |
| `VBADMIN_PASSWORD` | vbadmin 用户密码（空则跳过） | - |
| `DB_COMPATIBILITY` | 兼容模式：`A`(Oracle) / `B`(MySQL) / `PG` / `MSSQL` | `PG` |
| `PGPORT` | 数据库端口 | `5432` |
| `HAS_SITE` | HAS 安装目录 | `/home/vastbase/has` |
| `DATA_DIR` | 数据目录 | `/data` |
| `BACKUP_DIR` | 备份根目录 | `/data/backup` |
| `GUC_CONF` | 装后刷入的标准化参数脚本（`config/` 下的 `.sh` 文件） | `config/vb_guc_conf.sh` |
| `PACKAGE_NORMAL` | Vastbase 安装包路径（相对项目根目录） | - |
| `PACKAGE_HAS` | HAS 安装包路径 | - |
| `PACKAGE_OSWBB` | OSWatcher 安装包路径 | - |
| `LICENSE_FILE` | 许可证文件路径（空则使用临时许可证） | - |
| `YUM_REPO` | 离线镜像源包路径（tar.gz），结构见下方 | `""` |
| `PKG_ECOSYSTEM` | 包管理体系：`rpm`/`rhel`/`deb`，空则自动检测 | `""` |
| `IF_CHROND` | 是否使用本地时钟：`1`=是，`0`=否 | `0` |

### 多网卡配置

当节点同时存在业务网和内部通信网时，可开启多网卡模式：

- `CLUSTER_IP`：节点主连接 IP，仍用于工具侧连接和节点列表顺序
- `SSH_IP_LIST`：写入 XML 的 `sshIp1`，通常填写业务/管理 IP
- `DATA_LISTEN_IPS`：写入 XML 的 `backIp1`，通常填写内部通信 IP

要求：

- `SSH_IP_LIST`、`DATA_LISTEN_IPS` 长度应与当前拓扑的节点数一致
- WebUI 中任一节点勾选“多网卡架构”后，会同步到全部节点
- 多节点安装时，root 互信与 `/etc/hosts` 清理也会把 `DATA_LISTEN_IPS` 作为附加地址参与校验

### BACKUP 子配置

`BACKUP_DIR` 是备份根目录，自动备份实际会在其下创建 `backup/`、`wal/`、`core_pattern/` 等目录。更细的备份策略由 `BACKUP` 子对象控制：

| 字段 | 说明 | 默认值 |
|------|------|--------|
| `BACKUP.instance` | `vb_probackup` 实例名 | `BACKUP` |
| `BACKUP.logDir` | 备份脚本和日志目录 | `/home/vastbase/vbbackup` |
| `BACKUP.parallel` | 备份并发数 | `4` |
| `BACKUP.retentionDays` | 备份保留天数 | `7` |
| `BACKUP.fullCopies` | 全量备份保留份数 | `2` |
| `BACKUP.archiveDays` | WAL 保留深度/天数 | `3` |
| `BACKUP.compress` | 压缩算法：`zlib`/`pglz`/`lz4`/`zstd`/`none` | `zlib` |
| `BACKUP.compressLevel` | 压缩等级 | `5` |

### 离线镜像源包

`YUM_REPO` 指向一个 `.tar` 或 `.tar.gz` 格式的离线镜像源包，装前阶段会自动解压到目标机器并配置本地 yum 源。该包需提前在同架构、同系统版本的联网环境中构建，确保包含 Vastbase 安装所需的全部 RPM 依赖。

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

> `repodata/` 由 `createrepo` 命令生成，包含仓库元数据。

详细构建方法参考：[MAKE_YUM_OFFLINE_PACKAGE.md](MAKE_YUM_OFFLINE_PACKAGE.md)（WebUI 中也可通过 `/docs/make-yum-offline-package` 查看）

## CLI 使用方法

```bash
python main.py [选项]
```

### 选项

| 选项 | 说明 | 默认值 |
|------|------|--------|
| `-c, --config` | 配置文件路径 | `config/install_config.json` |
| `-H, --host` | SSH 主机地址（覆盖配置文件） | 取 CLUSTER_IP[0] |
| `-P, --port` | SSH 端口 | `22` |
| `-u, --user` | SSH 用户名 | `root` |
| `-p, --password` | SSH 密码（覆盖配置文件） | 取 ROOT_PASSWORD |
| `-m, --mode` | 安装模式 | `1dn` |
| `--skip-preinstall` | 跳过装前系统配置 | - |
| `--skip-install` | 跳过核心安装 | - |
| `--skip-postinstall` | 跳过装后配置 | - |
| `--log-level` | 日志级别：DEBUG/INFO/WARN/ERROR | `INFO` |

### 示例

**单机安装：**

```bash
python main.py -c config/install_config.json -m 1dn \
    --host 192.168.1.100 -p 'root_password'
```

**集群安装（3cm2dn）：**

```bash
python main.py -c config/install_config.json -m 3cm2dn \
    --host 192.168.1.100 -p 'root_password'
```

> 集群模式下 `CLUSTER_IP` 需按拓扑顺序填写所有节点 IP。

**仅执行装后配置：**

```bash
python main.py -c config/install_config.json -m 1dn \
    --skip-preinstall --skip-install \
    --host 192.168.1.100 -p 'root_password'
```

**卸载：**

```bash
python main.py -c config/install_config.json -m uninstall \
    --host 192.168.1.100 -p 'root_password'
```

## WebUI 使用指南

### 启动

离线环境（已运行 `install.sh`）：

```bash
source venv/bin/activate
python web_app.py
```

有网络环境：

```bash
pip install -r requirements.txt
python web_app.py
```

自定义端口：

```bash
WEBUI_PORT=8080 python web_app.py
```

### 操作流程

1. **选择安装架构** — 在顶部选择拓扑模式（1dn / 1cm1dn / 2cm2dn / 3cm2dn / 3cm3dn）
2. **填写机器信息** — 为每台节点输入 IP、SSH 端口、root 密码；勾选「异步密码」可为每台节点设置不同密码
3. **连通性检查** — 点击「测试连接」，自动回填 hostname、操作系统、内核版本、CPU/内存/磁盘信息；集群模式下会校验各节点 OS 一致性
4. **配置数据库参数** — 填写数据库端口、兼容模式、用户密码、目录路径等；用户名变化会自动联动默认安装目录
5. **上传安装包** — 上传 Vastbase 包、HAS 包、许可证文件、OSWatcher，以及按需上传离线 YUM 源
6. **选择安装流程** — 勾选需要执行的阶段（装前配置/核心安装/装后配置/备份配置等）；已识别 OS 时会动态显示可用 OS Patch
7. **执行安装** — 点击「执行安装」，页面跳转到实时日志页面，支持 SSE 流式输出
8. **查看结果** — 安装成功或失败后，失败时可下载远程日志归档

### 异步 root 密码

`ROOT_PASSWORD` 支持两种类型：

- **字符串**：所有节点共用同一密码（默认）
  ```json
  "ROOT_PASSWORD": "Vast@2026"
  ```
- **列表**：各节点使用独立密码，长度须与 `CLUSTER_IP` 一致。工具会自动创建 root 用户互信，并在预安装环节跳过 `gs_preinstall` 内置的 root 互信创建。
  ```json
  "CLUSTER_IP": ["192.168.1.100", "192.168.1.101"],
  "ROOT_PASSWORD": ["密码A", "密码B"]
  ```

WebUI 中勾选「异步密码」会自动将 `ROOT_PASSWORD` 输出为列表格式。

### WebUI 额外行为

- WebUI 会把当前表单草稿保存在浏览器本地存储，刷新页面后可恢复
- 「生成配置」会导出与当前表单一致的 `install_config.json`
- 页面底部版本号来自 `.version` 文件；源码仓库中的 `VERSION` 会在发布流程中写入该文件
- 多节点场景下，如果已连接节点的操作系统或内核版本不一致，WebUI 会阻止提交安装任务

### OS Patch

装前阶段会根据目标 OS 自动发现并执行已注册的补丁，WebUI 默认勾选这些补丁项。当前内置补丁包括：

- UOS 1070e `ping` 权限修复，解决非 root 用户无法使用 `ping` 导致 HAS 误判的问题
- UOS 部分内核版本兼容性检查，命中已知问题范围时直接阻止继续安装
- Ubuntu 默认 `dash` shell 切换为 `bash`
- Debian/Ubuntu x86_64 下 HAS `checkaio()` 路径修复，解决 `gs_preinstall` libaio 检查失败

这些补丁实际由代码内注册表统一管理，README 只列出当前内置项；后续新增补丁会自动出现在 WebUI。

### 生成配置文件

点击「生成配置」可下载当前表单生成的 `install_config.json`，用于 CLI 执行或存档。

## 安装流程

| 阶段 | 说明 | 执行范围 |
|------|------|----------|
| Phase 0 | 配置各节点 hostname | 所有节点 |
| Phase 0.5 | 手动建立 root 互信，并补齐 host key / `/etc/hosts` | 多节点且 `ROOT_PASSWORD` 为列表，或 `PKG_ECOSYSTEM` 为 `deb` |
| Phase 0.6 | 清理各节点 `/etc/hosts` 中旧的 hostname 冲突条目 | 多节点且 `ROOT_PASSWORD` 为字符串 |
| Phase 1 | 装前系统配置（关闭防火墙、设置内核参数、安装依赖包、创建用户和目录、执行 OS Patch） | 所有节点 |
| Phase 1.5 | 手动建立 dbuser SSH 互信（规避 deb 生态 `gs_sshexkey` 兼容问题） | 集群且 `PKG_ECOSYSTEM` 为 `deb` |
| Phase 2 | 核心安装（上传解压安装包、生成 XML、gs_preinstall、gs_install） | 主节点 |
| Phase 3 | 装后配置（环境变量、stats tmpfs、OSWatch、systemd、数据库参数、vbadmin 密码） | 所有节点 + DN 节点 |
| Phase 4 | 备份配置（`vb_probackup` 初始化、验证、备份脚本、crontab） | 主 DN 节点，可选；其余 DN 节点同步部署脚本 |

## 日志

- CLI 模式：日志输出到控制台和 `logs/install.log`（DEBUG 级别记录所有命令输出）
- 安装失败时自动收集远程 `vblogs`、`install.log`、相关 `*.log`、`cluster_config.xml`，并把本次配置文件一并打包到本地 `logs/` 目录
- WebUI 模式：实时日志流式展示，失败时可下载日志归档

## 已测试通过OS

|操作系统|架构|
|-|-|
|CentOS 7.9.2009|x86_64|
|CentOS 8.5.2111|x86_64|
|Kylin V10SP3 2403|x86_64|
|Rocky Linux 9.7 Aliyun|x86_64|
|CentOS Stream 9 Aliyun|x86_64|
|Ubuntu 26.04|x86_64|
|UOS Server V20 1070e|x86_64|
