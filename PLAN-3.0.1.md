# 3.0.1 版本计划（2026-12-16 立项）

> 来源：用户六点计划（2026-12-16）。本文 = 侦查定案 + 待办清单 + 设计要点。
> 全部文档/代码证据均为 2026-12-16 实测（docx 提取文本存 `C:\Users\chenp\.claude\jobs\2057e42e\tmp\docx_extract\`）。

## 0. 版本基线

| 项 | 值 |
|---|---|
| 目录 | `Projects/auto-install-python-3.0`（git clone 自 2.0 main，历史连续；**远端=同仓库 GitHub，开发分支 `3.0`**——2026-12-16 用户裁决） |
| 版本号 | VERSION=3.0.1（whats_new.json 发版时维护） |
| packages | 2.0 的安装包资产 robocopy 同步（排除敏感 uploads/） |
| BACKLOG.md | 已随库复制，作为 R9/R10 修复清单一并执行（见 T1） |

---

## 一、P0 待办

### T1. BACKLOG 修复搬运（用户计划第 2 条：统计未做修复）

2026-12-16 全量盘点：

| 编号 | 级别 | 一句话 | 状态 |
|---|---|---|---|
| B1 | P0 | 参数复核探针写死三参数名，2215 族确定性误报 | 待修。修法=从渲染后 script_content 动态提取 2~3 个哨兵"名+值"对（值≠出厂默认，防名-only 假通过）；与 T2 联动 |
| B2 | P0 | osPatches 空选集=全部强制执行（真值闸门反了） | 待修（pre_install.py:480） |
| B9 | P0 | 装前全对全 CM/DB 端口 TCP 双向互测 | 待修（12-11 云安全组单向丢包案；refused/timeout 计时区分） |
| B3 | P1 | UOS 内核兼容检查形态误导（阻断项挂在补丁列表） | 待做 |
| B4 | P1 | chpasswd 失败日志不带 stderr | 待做 |
| B5 | P1 | 表单默认密码常量 × pwhistory 加固机重装必炸 | 待做 |
| B6 | P1 | 复核失败文案不区分两种病理 | 随 B1 顺带 |
| B10 | P1 | 安装失败残留清理指引 + 仲裁复用预检 | 待做 |
| B11 | P1 | `chown vastbase3:vastbase3` 组名硬编码（OS 组实为 vastbase） | 待修：组名从 `id -gn <user>` 动态取 |
| B7 | — | 2215 是否存在 password_effect_time GUC | **已由文档定案**（见 T2），随 T2 关闭 |
| B8 | — | Windows 端口双占 | 已闭环；遗留"web_app 启动自检"改进归 T7 |

### T2. 2215 族"补充参数"落地（用户计划第 3 条）★本次侦查定案

**文档实锤**（docx 提取）：
- 《2.2.15+Has3.2 集群部署方案 v2.2.10》§3.3.1 4)（doc.txt:992-995）：
  *"补充参数，这些参数不支持guc配置，因此使用gs_ssh批量编辑"*：
  `lower_case_table_names=1`、`password_effect_time=36500`、`enable_oranumber_type=off`
  → `gs_ssh -c 'echo -e "\n...\n" >> /data/vastdata/postgresql.conf'`；
  **"2.2.15 PSU10 及以上版本，补充"** `resource_limit=off`
- 《2215 2CM2DN v1.1.14》同款；《2215 单机 v1.1.16》§3) 同参数，"直接编辑配置文件"（单机无 gs_ssh）
- **范围修正**：2210 族三份文档（集群 v1.8.16 / 一主两备+两地 v1.2.14 / 2.2.5&2.2.10 单机 v1.4.13）与 2.2.5 集群 v1.6.11 **均无此段**（2210 的 password_effect_time=36500 走 guc，doc.txt:525）→ 本项范围 = **2215 族三变体**；2210 无需动作（标准团队另有说法再扩）

**工具现状**：`config/vb_guc_conf_2215_{cluster,2cm2dn,single}.sh` 四参数**全缺**（308/309 族有、走 guc）→ 确认未实现，列入 3.0.1。

**实现设计**：
- 位置：2215 三模板尾部追加一段 bash。模板由 dbuser 在**本节点**执行 → 每节点本地 append，语义等价文档的 gs_ssh 批量编辑（gs_ssh 只是"各节点都跑"的载体），且不依赖 gs_ssh hostfile。
- 路径用模板变量 `{{DATA_DIR}}/postgresql.conf`（对齐现行 archive_dest 的 {{BACKUP_DIR}} 约定；单机 -D 改写不受影响）。
- 幂等守卫：`grep -q "^$k=" || echo "$kv" >> ...`（防重装/重跑重复追加）。
- **PSU 条件化**（resource_limit 仅 PSU≥10）：**首选运行时探测**——`vsql -t -A -c "show resource_limit" >/dev/null 2>&1` 成功才追加（二进制不认识该 GUC 时 show 报错 → 跳过；自校准，免维护 build→PSU 映射表）。备选：包名 build 阈值（参照 guc_match.py 2219 做法，映射需现场校准）。
  ⚠ 低 PSU 追加未知参数有**实例拒启**风险（PG 系内核对未知 GUC 报 FATAL），条件化是硬要求。
- 生效：postmaster 级参数需重启——现有参数配置后本就有重启步（post_install.py ~:287），顺位即可。
- 复核联动：追加后 `grep ^password_effect_time` 可命中 → B1 静态探针在 2215 转绿，但 B1 根治仍是动态探针（T1）。
- B7 关闭口径：2215 官方文档把 password_effect_time 列为"不支持 guc"的补充参数——不走 guc 是文档钦定，非版本缺陷。

### T3. precheck → vcheck 替换（用户计划第 4 条）

**vcheck 0.12.8 要点**（`D:\项目\VB安装工具\vcheck\vcheck-0.12.8\用户手册_0.12.8.md`）：
- 载体 = 每平台一个静态二进制：win 23.2MB / linux_amd64 22.9MB / linux_arm64 / linux_loong64
- `-t PRECHECK` = 上线检查；`vcheck check` → `vcheck report <ID> -f html`（六格式）
- exit 0=通过 / 1=FATAL / 2=ERROR；SQL 检查经 SSH 调节点上的 vsql（自身无 DB 账号）；SSH 仅密码认证
- 数据落二进制旁 `data/vcheck.db`；Windows 版不能跑本机 shell 检查项（目标机是 Linux，无影响）

**"三个脚本都放进去"的理解与裁决**：三个 = 三个 Linux 架构二进制，**定案全放、走方案 A（2026-12-16 用户裁决）**（~69MB，发布包增量 <1%）：
- 国产化 ARM/龙芯场景真实存在，现场换包不现实；win 版不内置（控制器不跑巡检）
- **方案 A（推荐，与现行 run_precheck 同构）**：装后 `uname -m` 选型 → SFTP 上传 `/home/<user>/vcheck` → root `chmod +x`/`chown`（dbuser home 700 套路）→ dbuser 执行 `vcheck check -t PRECHECK` → `vcheck report <ID> -f html` → download 回 `logs/vcheck_<host>_<ts>.html`
  ⚠ 报告文件名必须带 host（多机并发互踩——VB Nexus T21 report.html 固定名同款雷）
- 方案 B（备选裁剪，**未采纳**）：仅内置 win/vcheck.exe 控制器远程巡检（`vcheck check -H <ip> -D <db> -U vastbase --root-pwd`），单二进制零上传、报告天然在控制器侧；代价 = 多一条独立 SSH 密码通道假设
- 判读：exit 1/2 不阻断安装（与现行 precheck 软失败一致），报告拉回供人工判读；INSPECTION（健康巡检）类型留可选按钮
- **移除面**：`packages/precheck20260112.sh` 删除；`run_precheck()`（post_install.py:1188-1269）重写为 `run_vcheck()`；`PACKAGE_PRECHECK`/`PRECHECK_FIO` 配置键处置；install_matrix_driver.py:183 precheckScriptName 字段
- fio 磁盘压测：vcheck 对应 db_disk_bench 项，无 fio 时 UNKNOWN——与现状"默认 nofio 跳过"语义一致

### T4. 标准化参数脚本上传接口（用户计划第 5 条）

- WebUI 参数配置区（gucConf 选择处）加上传控件；落盘 `config/uploads/<时间戳>_<原名>.sh`
  （在 config/ 下 → 现行 GUC_CONF 路径校验 `startswith('config/')`（post_install.py:110）天然放行）
- 优先级：**上传件 > guc_match auto 匹配 > 内置默认**
- 卫生闸门：.sh 白名单 + 大小上限 + `bash -n`（现行已有，post_install.py:152）+ 危险行黑名单快速 grep（rm -rf /、mkfs 等）
- 上传成功回显 sha256 + "已覆盖内置脚本（内置更新时间见提示）"

### T5. 内置脚本更新时间标注（用户计划第 6 条）

- 新增 `config/guc_builtin_meta.json`：family_variant → {file, sha256, synced_at, source}
- WebUI 参数配置区展示："内置 2215 系更新时间 2026-xx-xx；标准团队有新版请上传"
- 发版流程（构建前）校验 meta 与实际文件 sha256 一致，防漏更

---

## 二、P1 待办

### T6. 内置 309 基线刷新（对齐标准团队 2026-12-16 交付）

团队交付 5 份（`标准化安装文档\标准化参数脚本\`，2026-12-16 09:25）vs 内置 `config/vb_guc_conf_309_*.sh`：
- 参数名集合仅差 1：团队新增 `instr_unique_sql_max_mem=1024`
- **值级差异 3 处**：`password_effect_time 36500→0`（策略变化：永不过期；⚠ 与 2215 文档的 36500 是**两族两策**，勿"拉齐"——**2026-12-16 用户裁决：采纳团队值 0**）、`qrw_inlist2join_optmode` 团队带引号 `'disable'`（内置裸 disable）、`archive_dest` 团队硬编码（内置 `{{BACKUP_DIR}}` 模板——**移植必须保留模板化**）
- 行级 +70/−135 为结构/注释 churn
- 内置无 vector 两变体，团队交付含 `309_vector_cluster` / `309_vector_standalone` → 顺带新增（vector 专属 GUC 参照 MyOwnRAG 概念/vastbase-vector-db-deploy）

### T7. R10 遗留小项
- B8 的 web_app 启动自检（对自己 GET / 一次，非 200/超时即报"端口 5000 已被 PID xxx 占用"并退出）
- 2215 文档的 gs_ssh 环境变量段（doc.txt:814-816，LANG/PGUSER 写 .Vastbase/.bashrc）：工具装期已有等价实现，核对即可，不算缺口
- `datastorage_threshold_value_check=99` 已实现（CHANGELOG :187），无缺口

---

## 三、验收标准（DoD）

1. B1/B2/B9 修复 + 各自单测红→绿
2. 2215 三变体补充参数：幂等（重复执行不重复追加）+ resource_limit 探测条件化 + 真机冒烟（矩阵机）
3. vcheck 上线检查真机冒烟：报告成功拉回 logs/ 且文件名带 host
4. 上传接口 + meta 时间标注 + whats_new.json 3.0.1 条目
5. 全量 pytest 绿；**发版前耦合测试**（用户钦定规则）
6. 打包产物输出 release/ 目录（用户钦定）

## 四、侦查证据索引（2026-12-16）

- 2215 集群补充参数原文：`docx_extract\doc2215\doc.txt:992-995`（jobs/2057e42e/tmp）
- 2210 无该段：`docx_extract\doc2210\doc.txt:525`（password_effect_time 走 guc）
- 工具 2215 模板缺参：`config/vb_guc_conf_2215_*.sh` 全文无四参数（grep 实测）
- precheck 挂点：`stages/post_install.py:1188`（run_precheck 全流程 1188-1269）
- GUC_CONF 选择链：`web_app.py:317,415-425` + `utils/guc_match.py`（族/变体映射）
