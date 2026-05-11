# 贡献指南

## 整体架构

```
main.py            CLI 入口，安装流程编排（Phase 0~4）
web_app.py         WebUI 入口（Flask），表单 → 配置 → 子进程调用 main.py
│
├── core/          底层执行能力
│   ├── ssh_executor.py   SSH 连接、命令执行、sudo、交互式输出
│   ├── command_runner.py  高层命令封装（mkdir/chown/tar/useradd...）
│   └── expect_handler.py  gs_preinstall / gs_install 交互式应答
│
├── stages/        安装各阶段业务逻辑
│   ├── pre_install.py       Phase 1: 装前系统配置
│   ├── install.py           Phase 2: 核心安装（解压/XML/预安装/安装）
│   ├── post_install.py      Phase 3: 装后配置（stats/oswatch/systemd/guc）
│   └── configure_backup.py  Phase 4: 备份配置（vb_probackup/crontab）
│
└── utils/         通用工具
    ├── xml_generator.py   拓扑解析 + 集群 XML 生成
    ├── file_transfer.py   SFTP 文件上传
    ├── os_patches.py      OS 发行版兼容性补丁（类注册表）
    └── logger.py          日志（控制台 + 文件，单例）
```

## 设计思路

### 双会话模型

每个 stage 类在 `__init__` 中建立两个 SSH 会话：

- `self.ssh` — root 会话，用于 `mkdir`、`chown`、`systemctl` 等特权操作
- `self.dbuser_ssh` — 数据库用户会话，用于 `vsql`、`vb_guc`、`vb_probackup` 等数据库操作

dbuser 会话通过 `connect_dbuser()` 建立（密码认证 + `faillock --reset`），用完后在 `finally` 块中调用 `close()` 释放。

```python
# 标准模式
post = PostInstall(node_ssh, config)
try:
    post.run_all_nodes()
finally:
    post.close()          # 释放 dbuser SSH 会话
```

### 节点范围

集群拓扑中 CM 和 DN 共存于同一物理节点：

- **所有节点**：`cluster_ips`（hostname、bashrc、装前配置）
- **DN 节点**：`dn_ips = cluster_ips[:dn_count]`（stats、oswatch、systemd、备份）

拓扑解析由 `parse_topology(mode)` 完成，返回 `(cm_count, dn_count)`。

### main.py 编排职责

`main.py` 只负责**流程编排和节点连接管理**，不做具体业务逻辑：

- `connect_node(ip)` / `release_node(node_ssh)` 管理临时 SSH 连接
- 每个 phase 循环 `cluster_ips` 或 `dn_ips`，按需创建 stage 实例
- 通过 `config` 字典向 stage 传递运行时参数（如 `_NTP_SERVER_IP`）

### WebUI 架构

`web_app.py` 是独立进程，通过 `subprocess.Popen` 调用 `main.py`，用 `Queue` + SSE 实现实时日志流。配置文件序列化为 JSON 写入 `config/runtime/`，由 CLI 加载。

### 若功能影响 WebUI，建议的开发模式

当新增功能会影响 WebUI 时，建议按“CLI 能力先落地，WebUI 只做编排和表单映射”的模式开发：

1. 先在 `main.py` / `stages/` / `utils/` 完成核心能力，确保脱离 WebUI 也能通过 CLI 和配置文件执行
2. 再在 `web_app.py` 中补齐表单字段到配置项的映射，必要时更新 `config/runtime/` 的序列化内容
3. 如涉及前端交互，再同步修改 `templates/index.html` 和 `static/webui.js`，保持表单项、动态显示逻辑、默认值一致
4. 若是安装流程开关或子步骤开关，确保 WebUI、`config['_INSTALL_FLOW']`、CLI `--skip-*` 语义一致，不要只改其中一侧
5. 提交前至少验证两条链路：WebUI 生成配置是否正确，CLI 直接加载该配置是否仍能执行

避免把业务逻辑直接堆进前端模板或浏览器脚本。WebUI 负责收集参数、展示状态和启动任务，安装规则、节点范围、补丁判断、备份行为等仍应收敛到 Python 代码中。

## 已实现的通用模块

### core/ssh_executor.py

| API | 用途 |
|-----|------|
| `SSHExecutor(host, port, ...)` | 建立 SSH 连接 |
| `.execute(cmd, timeout)` | 执行命令，返回 `(stdout, stderr, exit_code)` |
| `.execute_sudo(cmd, timeout)` | sudo 执行，自动输入密码 |
| `.execute_interactive(cmd, prompts, timeout)` | 交互式执行，`prompts` 为 `[(pattern, response), ...]` |
| `.upload_file(local, remote)` | SFTP 上传 |
| `.download_file(remote, local)` | SFTP 下载 |
| `connect_dbuser(ssh, username, config, logger)` | 建立 dbuser SSH 会话（faillock 重置 + 密码认证） |

### core/command_runner.py

封装常用文件系统操作，所有方法接受 `sudo=True/False`：

- `mkdir(path, mode)` / `chown(path, user, group)` / `chmod(path, mode)`
- `file_exists(path)` / `directory_exists(path)`
- `extract_tar(archive, dest, gzip)` / `cp` / `mv` / `rm`
- `create_user(username, password)` / `create_group(groupname)`

### utils/file_transfer.py

- `check_local_file(relative_path)` — 相对项目根目录检查本地文件
- `upload(local_path, remote_path)` — SFTP 上传，自动创建远程目录，校验文件大小

### utils/xml_generator.py

- `parse_topology(mode) → (cm_count, dn_count)` — 解析拓扑字符串
- `generate_xml(config, mode) → str` — 生成集群 XML 配置

## 预留的扩展接口

### OS 发行版补丁

`utils/os_patches.py` 实现基于类的补丁系统，每个补丁继承 `OSPatchManager`，实现三个方法：

| 方法 | 职责 |
|------|------|
| `_get_version()` | 通过 SSH 获取当前系统版本号 |
| `check_version_affected()` | 判断当前版本是否在受影响列表中 |
| `function()` | 具体补丁逻辑，失败时 raise |

基类 `apply_patch()` 统一处理日志、版本判断、异常捕获，返回 `True`（成功或无需补丁）/ `False`（失败）。

```python
# utils/os_patches.py

class OSPatchManager:
    METADATA = {}  # name, description, affected_versions

    def __init__(self, ssh, logger, config=None): ...  # config 为安装配置字典
    def apply_patch(self): ...   # 统一流程，子类不需重写
    def _get_version(self): ...  # 子类实现
    def check_version_affected(self): ...  # 子类实现
    def function(self): ...      # 子类实现，失败时 raise

class UOS1070ePingPermissionFix(OSPatchManager):
    METADATA = {
        "name": "UOS 1070e ping权限修复",
        "affected_versions": ["1070e"],
    }
    ...

class UOSKernelCompatibilityCheck(OSPatchManager):
    METADATA = { ... }
    _E_RANGES = [...]  # e 版不兼容内核范围 (start, end)
    _A_RANGES = [...]  # a 版不兼容内核范围 (start, end)
    ...

class UbuntuDefaultShellFix(OSPatchManager):
    METADATA = {
        "affected_versions": ["20.04", "22.04", "24.04"],
    }
    ...

# 注册表：OS ID 子串 -> 补丁类列表
OS_PATCHES = {
    "uos": [UOS1070ePingPermissionFix, UOSKernelCompatibilityCheck],
    "debian": [DebianOMCheckAIOFix],
    "ubuntu": [UbuntuDefaultShellFix, DebianOMCheckAIOFix],
}
```

`stages/pre_install.py` 中 `patch_os_distribution()` 检测 `/etc/os-release` 的 `ID` 字段，匹配 `OS_PATCHES` 键名，逐个实例化补丁类并传入 `(ssh, logger, config)` 调用 `apply_patch()`。任何补丁失败（返回 `False`）则中止安装。

#### 新增 OS 补丁

1. 在 `utils/os_patches.py` 中新建类，继承 `OSPatchManager`，填写 `METADATA`，实现三个方法
2. 将类注册到 `OS_PATCHES` 字典（键为 `/etc/os-release` 中 `ID` 的子串）
3. 补丁可通过 `self.config` 访问安装配置（如 `PACKAGE_HAS` 路径等）

### 安装流程开关

`config['_INSTALL_FLOW']` 字典控制各子步骤开关：

```json
{
  "preinstall": true,
  "install": true,
  "postinstall": true,
  "standardParams": true,
  "statsDir": true,
  "oswatch": true,
  "systemd": true,
  "backup": false
}
```

WebUI 通过复选框控制，CLI 通过 `--skip-*` 参数控制。

### 备份配置参数

`config['BACKUP']` 字典控制备份行为：

```json
{
  "instance": "BACKUP",
  "parallel": "4",
  "retentionDays": "7",
  "fullCopies": "2",
  "compress": "zlib",
  "compressLevel": "5"
}
```

## 新增代码建议

### 新增装前检查项

在 `stages/pre_install.py` 中添加方法，然后在 `run()` 的步骤列表中调用：

```python
def configure_something(self) -> bool:
    self.logger.info("开始配置 xxx...")
    # 使用 self.ssh (root) 或 self.cmd (CommandRunner)
    ...
    self.results['something'] = True
    return True

def run(self) -> bool:
    ...
    self.disable_firewalld()
    self.configure_chrony()
    self.configure_something()    # 加在这里
    ...
```

### 新增装后配置项

在 `stages/post_install.py` 中添加方法，然后在 `main.py` Phase 3 的对应循环中调用：

```python
# post_install.py
def configure_xxx(self) -> bool:
    self.logger.info("配置 xxx...")
    # 使用 self.dbuser_ssh (dbuser) 执行数据库相关命令
    # 使用 self.ssh (root) 执行系统命令
    return True

# main.py Phase 3 — DN 节点循环内
post = PostInstall(node_ssh, config)
try:
    post.run_all_nodes()
    post.configure_xxx()    # 加在这里
```

### 新增拓扑模式

1. `utils/xml_generator.py` — `generate_xml()` 已通用化，新拓扑只需按命名规则 `XcmYdn` 即可自动解析
2. `main.py` — `argparse` 的 `--mode` choices 中添加新模式
3. `web_app.py` — `TOPOLOGY` 字典中添加新模式

### 新增 stage

1. 在 `stages/` 下新建文件，类接受 `(ssh_executor, config)` 参数
2. 如需 dbuser 会话，在 `__init__` 中调用 `connect_dbuser()`，在 `close()` 中释放
3. 在 `main.py` 对应 Phase 中实例化并调用

### 新增版本变更记录

1. 编辑根目录 `CHANGELOG` 文件，在文件头部（第一个 `## ` 之前）插入新版本块：

```
## X.Y.Z
date: YYYY-MM-DD

- feat: 面向用户的简要描述
- fix: 修复了什么问题
```

2. 条目按 `feat:` / `fix:` / `note:` 分类前缀，每类一条占一行，描述使用面向产品发布的语言（避免技术实现细节）
3. `web_app.py` 的 `parse_changelog()` 会自动解析该文件，`/changelog` 页面实时展示，无需改动 Python 代码

### 编码约定

- **Python 3.6 兼容**：目标环境为 CentOS 7，不使用 f-string 内表达式、walrus operator、dataclass 等高版本特性
- **返回值**：所有 step 方法返回 `bool`，`False` 表示失败
- **资源释放**：dbuser SSH 会话用 `try/finally close()` 包裹
- **日志**：使用 `get_logger()` 单例，`self.logger.info/warning/error`
- **命令执行**：优先用 `CommandRunner` 封装方法，其次用 `ssh.execute_sudo()`，避免裸字符串拼接 sudo
- **SSH 命令结果捕获与调试日志**：所有 `ssh.execute()` / `ssh.execute_sudo()` 调用必须完整接收 `(stdout, stderr, code)` 三个返回值，不得使用 `_` 丢弃。紧跟调用后使用 `self.logger.debug()` 完整记录命令标签、返回码、stdout 和 stderr，禁止截断。格式示例：`self.logger.debug("[标签] rc={} stdout={} stderr={}".format(code, stdout.strip(), stderr.strip()))`。此规则适用于全平台所有模块，不限于 os_patches
