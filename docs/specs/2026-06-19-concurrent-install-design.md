# 2.0 多并发安装 — 设计文档

> **版本**：2.0（基于 1.0.8）
> **日期**：2026-06-19
> **核心特性**：多并发安装（点安装后配置页保留、可继续配新任务，进度在新标签页查看）

---

## 一、背景与目标

1.0.8 安装是"单任务串行"——点安装后整页跳转到日志页，盯着看到结束才能配下一个。
操作员要给多台机器装时，只能一台一台排队等，效率低。

**2.0 目标**：多并发安装——点安装后配置页保留，立刻能配下一台；多个安装任务同时跑，各自独立查看进度。

## 二、现状分析（重要前提）

**后端已具备多任务基础**（1.0.8 就有，可复用）：
- `jobs = {}` 全局字典 + `jobs_lock`（web_app.py）
- `/api/install` 每次创建独立 `job_id`，`run_install_job` 在独立线程跑
- 每个 job 有独立 queue/status/process，`/api/jobs/<id>/events` 提供 per-job SSE 日志流，`/logs/<job_id>` 独立日志页

**瓶颈在前端**：`webui.js` 用 `window.location.href = logUrl` 整页跳转，配置页被替换，所以只能"一次一个"。

**结论**：2.0 不是从零做并发，而是在现有 jobs 基础上加：并发闸门 + 任务列表 API + 前端不跳转。**方案 A（最小改动）**。

## 三、已确认需求

| # | 需求 | 决策 |
|---|---|---|
| 1 | 进度查看方式 | 配置页保留 + 每任务一个**新标签页**看进度 |
| 2 | 配置页 | 顶部加**任务列表区**（排队/进行/成功/失败 + 耗时），点任务切到进度 |
| 3 | 并发治理 | 可配上限（默认 3）+ 超限**排队** |
| 4 | 配置复用 | 提交后表单**保留上次配置**，改差异项即可 |

## 四、整体架构与数据流（方案 A）

核心：复用现有 jobs 字典 + 每任务一线程 + per-job SSE，新增三层——并发闸门、任务列表 API、前端不跳转。

**一次安装的完整流程**：
1. 用户配置页填好 → 点"开始安装"
2. 前端 POST `/api/install` → 后端生成 job_id，jobs 建条目（status=queued）→ 启动 run_install_job 线程（线程内先阻塞在信号量上）→ 返回 {jobId}
3. 前端收到 jobId → `window.open("/logs/<jobId>")` 开新标签看进度（原页面不动）→ 任务列表区立刻出现"排队中"
4. run_install_job 线程拿到信号量（有空位）→ status=running → subprocess 跑 main.py → stdout 边产出边塞进 job 的 queue
5. 信号量满时，新任务线程阻塞在 acquire()，status 停在 queued（前端显示"排队中，前面还有 N 个"）
6. 某任务完成 release() → 下一个 queued 任务唤醒 → running
7. 进度标签页 SSE 从 queue 实时拉日志；配置页任务列表区轮询 `/api/jobs` 刷新状态

**关键复用点**（均不动）：jobs 字典、jobs_lock、run_install_job 的 subprocess+queue、`/api/jobs/<id>/events` SSE、`/logs/<job_id>` 日志页、collect_failed_logs 失败归档。

## 五、详细设计

### 5.1 后端改动

**1) 并发闸门（信号量）**
- 模块级 `concurrency_semaphore = threading.BoundedSemaphore(N)`，N 从配置读（默认 3）
- run_install_job 开头：jobs[job_id]["status"]="queued" → `concurrency_semaphore.acquire()` → status="running" → ... → finally `release()`
- 配置项：`_INSTALL_FLOW.maxConcurrency`（默认 3）或界面"最大并发数"字段

**2) 任务列表 API**
- 新增 `GET /api/jobs` → 返回所有 job 摘要列表：[{jobId, status(queued/running/success/failed), mode, primaryIp, created_at, elapsed, logArchive?}]
- 任务摘要从 jobs 字典读（加锁），按 created_at 倒序

**3) jobs 字典字段补充**
- 每个 job 加：status（queued/running/success/failed）、mode、primaryIp、created_at、queuedBehind（排队中前面几个）
- 退出时保留条目（不删），供任务列表显示历史

**4) uploads 隔离**
- 多任务同时上传包到 packages/uploads，用 job_id 子目录隔离避免文件名冲突

### 5.2 前端改动

**1) 配置页不跳转**
- `webui.js`：提交安装成功后，`window.location.href` → `window.open(logUrl, "_blank")`（新标签），原页面保留
- 表单提交后**不重置**（保留上次配置），用户改差异项（IP/hostname）即可提交下一个

**2) 配置页任务列表区**
- 顶部/侧边加任务列表（轮询 `/api/jobs` 每 2-3 秒刷新）
- 每条显示：状态徽章（排队中 N/进行中/✓成功/✗失败）、模式、主 IP、耗时、"查看进度"按钮（window.open 该 job 的 /logs）
- 排队中的显示"前面还有 N 个"

**3) 进度页（/logs/<job_id>，小改）**
- 加"返回配置页"链接
- 排队中状态显示"等待中，前面 N 个任务"

### 5.3 数据流（并发场景示例）
操作员配 A 机 → 提交（job1 立刻 running）→ 配 B 机 → 提交（job2 立刻 running，达上限 3 前还有 1 空位）→ 配 C 机 → 提交（job3 running，达上限）→ 配 D 机 → 提交（job4 queued，前端显示"排队中"）→ job1 完成 release → job4 唤醒 running。

## 六、不在 2.0 范围（后续增强）

- 任务持久化到磁盘（web_app 重启恢复）—— 2.1
- 任务取消（杀 subprocess）/ 重试 —— 2.1
- 任务独立进程（web_app 重启不影响在跑任务）—— 远期

## 七、风险与缓解

| 风险 | 缓解 |
|---|---|
| 操作员机资源（带宽/内存） | 并发上限默认 3，可配；每个任务 uploads 子目录隔离 |
| 多任务 SSH 连接数 | 信号量限流天然控制并发 SSH 数 |
| 前端轮询 /api/jobs 压力 | 2-3 秒轮询，或后续改 SSE 推送任务列表 |
| web_app 重启丢任务 | 文档说明：任务在 web_app 进程内，重启会丢（2.1 持久化解决）|

## 八、测试要点

- 并发上限验证：提交 >N 个任务，确认前 N 个 running、其余 queued；完成一个后 queued 唤醒
- 配置页保留：提交后表单字段保留
- 任务列表：状态实时更新（queued→running→success/failed）
- 新标签进度：window.open 正确打开，SSE 日志实时
- uploads 隔离：两任务同时上传包不冲突
