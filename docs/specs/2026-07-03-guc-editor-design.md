# 标准化参数 Web 编辑器 — 设计文档

- 日期: 2026-07-03
- 状态: 设计待审
- 关联: 装后处理子勾选项重构（同版本出包）

## Context（为什么做）

VB 安装工具的标准化参数（~40 个 GUC + 1 条 pg_hba）硬编码在 `config/vb_guc_conf.sh`（分 SecureAccess/WAL/replicationAndSlots/dbLog/VACUUM/perfStats/audit 7 组）。现状问题：

- 参数过时或需客户定制时，必须改脚本 + 重新发版，迭代笨重
- 不同客户/场景需要不同参数集，目前只能靠 `config/vb_guc_conf_{2215,308,309}.sh` 几个预置版本，不够灵活

**目标**：让用户在 Web 上查看所有标准化参数及其当前值，就地修改，另存为新脚本；之后安装时从下拉选用——参数迭代无需发版。

## 决策记录（已与用户确认）

| 决策点 | 选定 | 理由 |
|---|---|---|
| 保存机制 | **另存为新 .sh 脚本**（`config/vb_guc_conf_<name>.sh`） | 契合现有"脚本即配置"架构；复用 `/api/guc-scripts` glob 自动发现 + `gucConf` 下拉；可建多套（客户A/生产/测试） |
| UI 形式 | **独立整页**（`/guc-editor`） | 40+ 参数需整页分组表格，空间足，可加搜索/筛选 |
| 参数说明 | **只参数名 + 值**（首期不维护字典） | 用户是 DBA/运维，熟悉参数；降低首期工作量；后续可从 vb_tool 文档批量补说明列 |
| pg_hba | **一起可编辑** | `-h` 也是参数行，只是命令不同，纳入同一表格 |
| 值校验 | **依赖安装时 vb_guc 报错** | 值类型多样（字符串/数字/布尔/枚举），前端难全校验；vb_guc 失败时日志会显示具体参数 |
| 出包 | **与装后重构同版本** | 同一"装后配置灵活化"主题 |

## 架构（数据流）

```
config/vb_guc_conf.sh（用户选定的基础脚本）
   │  GET /api/guc-editor?script=config/vb_guc_conf.sh
   ▼
[解析器 guc_parser.parse] → 结构化参数列表 [{group, cmd_prefix, key, value, is_hba}]
   │
   ▼
/guc-editor 整页（分组折叠表格，值可编辑）
   │  POST /api/guc-editor/save {base_script, new_name, items}
   ▼
[解析器 guc_parser.render] → config/vb_guc_conf_<new_name>.sh
   │  /api/guc-scripts 的 glob 自动发现
   ▼
主表单 gucConf 下拉出现新选项 → 用户选中提交安装
   │  build_runtime_config: gucConf 表单值 → config['GUC_CONF']
   ▼
configure_database_params 执行选定脚本（现有逻辑，零改动）
```

**核心优势：安装侧零改动。** configure_database_params 已读 `config['GUC_CONF']`（post_install.py:104），web `build_runtime_config` 已读 `gucConf` 表单 → `GUC_CONF`（web_app.py:270）。用户选自定义脚本后 GUC_CONF 自动指向它，安装照常执行。所有改动集中在 web 层 + 解析器。

## 组件

### 1. 解析器 `utils/guc_parser.py`（新文件）

职责：vb_guc_conf.sh 与结构化数据之间的双向转换。

- `parse(script_path: str) -> list[dict]`：逐行解析，返回
  ```
  [{group: "SecureAccess", cmd_prefix: "vb_guc set -I all -N all -c",
    key: "session_timeout", value: "0", is_hba: False}, ...]
  ```
  - 识别 `function XX()` 分组，归到后续参数的 group
  - 解析 `vb_guc set -I all -N all -c "param=value"` → cmd_prefix + key + value（去掉外层引号）
  - 解析 `gs_guc set -I all -N all -h "host all all 0.0.0.0/0 sha256"` → is_hba=True，key="pg_hba"，value=整条规则
  - 跳过注释/空行（但 render 时按原样保留头部注释）
- `render(parsed: list[dict]) -> str`：按分组重组脚本文本，保留函数定义、命令前缀、引号格式
- **往返一致性**：`render(parse(file)) == file`（去除尾部空白后）—— 这是测试基线，保证不丢参数、不改格式

### 2. web 后端 `web_app.py`（新增 2 个接口）

- `GET /api/guc-editor?script=<path>` → `{base, groups:[{name, items:[{key, value, is_hba}]}]}`
  - script 路径校验：必须匹配 `config/*.sh`，防路径穿越
- `POST /api/guc-editor/save` ← `{base_script, new_name, items}` → `{ok, script_path}`
  - `new_name` 白名单校验：`^[a-zA-Z0-9_]+$`
  - 调 `render(items)` 生成内容，写入 `config/vb_guc_conf_<new_name>.sh`
  - 不覆盖已有文件（重名提示）

### 3. web 前端 `templates/guc_editor.html` + `/guc-editor` 路由（新页面）

- 整页，分组折叠表格（默认展开 SecureAccess/WAL，其余折叠）
- 列：**参数名（只读） | 值（可编辑 input/textarea）**
- 顶部工具栏：基础脚本（只读显示） + 新脚本名输入 + [恢复默认（重读 base）] + [保存]
- 入口：主表单 `index.html:110` 的 gucConf 下拉旁加"编辑参数"按钮 → `跳转 /guc-editor?script=<当前选定的脚本>`

### 4. 安装集成（零改动，无需新代码）

- 用户在 gucConf 下拉选自定义脚本 → 提交安装
- `build_runtime_config` 读 gucConf → `config['GUC_CONF'] = "config/vb_guc_conf_<name>.sh"`
- `configure_database_params` 上传并执行该脚本（post_install.py:104-135 现有逻辑）

## 安全 / 错误处理

- **路径穿越**：base 脚本必须 `config/*.sh`；new_name 字符白名单 `^[a-zA-Z0-9_]+$`
- **不污染原脚本**：只生成新文件，从不覆盖 `vb_guc_conf.sh` / `_*_{2215,308,309}.sh`
- **解析失败**：非标准格式脚本（无函数/非 vb_guc 命令）→ 接口返回错误"无法解析，请选标准脚本"
- **值不前端校验**：依赖安装时 vb_guc 报错；安装日志会显示失败的参数与原因
- **重名**：保存时若 `vb_guc_conf_<name>.sh` 已存在，提示用户改名或覆盖（首期提示改名）

## 测试

- **解析器往返**：`render(parse(vb_guc_conf.sh)) == 原文`；覆盖 4 个预置脚本（默认/2215/308/309）；覆盖各值类型（带引号 `wal_level='hot_standby'`、数字 `wal_keep_segments=128`、布尔 `audit_enabled=off`、pg_hba 行）
- **web api**：GET 返回正确分组结构；POST 生成脚本且内容可被 parse 往返；新脚本经 `/api/guc-scripts` 出现在下拉
- **安全**：script 路径穿越（`../../etc/passwd`）被拒；new_name 含 `/`、`..`、空格被拒
- **端到端**：改 `session_timeout=60` → 保存为 `vb_guc_conf_test.sh` → 下拉选 → 只跑装后（skip 前面）触发 `configure_database_params` → 安装日志显示 `session_timeout=60` 生效

## 文件清单

| 文件 | 改动 |
|---|---|
| `utils/guc_parser.py` | 新增（解析器 + render） |
| `web_app.py` | 新增 `/api/guc-editor` GET + `/api/guc-editor/save` POST + `/guc-editor` 页面路由 |
| `templates/guc_editor.html` | 新增（编辑页） |
| `templates/index.html` | gucConf 下拉旁加"编辑参数"按钮（1 处） |
| `stages/post_install.py` | **不改**（configure_database_params 已支持任意 GUC_CONF） |
| `tests/test_guc_parser.py` | 新增（解析器往返 + 各类型） |

## 非目标（YAGNI）

- 参数说明列（首期不做，后续可从 vb_tool 文档批量补）
- 参数值前端校验（依赖 vb_guc 报错）
- 在线 diff 新旧脚本（保存即覆盖，不保留历史版本管理）
- 多用户/权限（单机工具，无多用户场景）
