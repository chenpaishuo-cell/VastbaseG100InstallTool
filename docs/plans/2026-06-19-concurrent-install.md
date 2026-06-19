# 2.0 多并发安装 — 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 1.0.8 基础上实现多并发安装——点安装后配置页保留、可继续配新任务，进度在新标签页查看，多个任务并发跑（可配上限默认 3，超限排队）。

**Architecture:** 方案 A（最小改动）。复用现有 jobs 字典 + 每任务一线程 + per-job SSE。后端加三层：并发信号量闸门、`/api/jobs` 任务列表 API、jobs 字段补充（mode/primaryIp/queued 状态）。前端改 `window.open` 不跳转 + 配置页任务列表区（轮询刷新）+ 表单保留。

**Tech Stack:** Python 3 / Flask / threading（BoundedSemaphore）/ 原生 JS / SSE

**开发目录**：`D:\项目\VB安装工具\Projects\auto-install-python-2.0`

---

## File Structure

**修改**：
- `web_app.py` — 信号量闸门、jobs 字段、run_install_job 排队、`/api/jobs` 列表 API、main.exe→main.py
- `static/webui.js` — window.open 不跳转、表单保留、任务列表渲染+轮询
- `templates/index.html` — 任务列表区 HTML、最大并发数显示
- `config/install_config.json` — 加 maxConcurrency 默认值

**新增**：
- `tests/test_concurrency.py` — 并发逻辑单元测试（信号量、/api/jobs、status 流转）

**不动**：`run_install_job` 的 subprocess+queue 机制、`/api/jobs/<id>/events` SSE、`/logs/<job_id>` 日志页、`collect_failed_logs`、`save_upload`（已用 uuid 子目录隔离）。

---

## Task 1: web_app.py 改回调用 main.py（开发模式可跑）

**背景**：1.0.8 复制过来的 web_app.py 直接调 `main.exe`（打包模式），2.0 开发时 `python web_app.py` 找不到 main.exe 跑不起来。改回 `sys.executable -u main.py`，打包时由 build-windows.ps1 的 patch 机制（已幂等）转成 main.exe。

**Files:**
- Modify: `web_app.py:322-334`（run_install_job 的 cmd 构造）

- [ ] **Step 1: 改 cmd 构造**

把 `web_app.py` 第 322-334 行的：
```python
    cmd = [
        str(BASE_DIR / "main.exe"),
        "--config",
```
改为：
```python
    cmd = [
        sys.executable,
        "-u",
        str(BASE_DIR / "main.py"),
        "--config",
```

- [ ] **Step 2: 验证开发模式可起**

Run: `python web_app.py`（在 2.0 目录）
Expected: Flask 正常启动，监听 5000，无 main.exe 相关报错。Ctrl+C 停止。

- [ ] **Step 3: Commit**

```bash
cd "D:\项目\VB安装工具\Projects\auto-install-python-2.0"
git add web_app.py
git commit -m "fix(2.0): web_app.py 改回 sys.executable -u main.py，恢复开发模式"
```

---

## Task 2: 并发信号量闸门 + maxConcurrency 配置

**Files:**
- Modify: `web_app.py`（顶部全局区，jobs 字典附近，约第 32-34 行）
- Modify: `config/install_config.json`（加 maxConcurrency）
- Create: `tests/test_concurrency.py`

- [ ] **Step 1: 写信号量的失败测试**

创建 `tests/test_concurrency.py`：
```python
import sys, os, importlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_semaphore_default_capacity():
    """并发信号量默认容量 3"""
    import web_app
    importlib.reload(web_app)
    assert web_app._max_concurrency == 3
    # 信号量允许连续 acquire 3 次，第 4 次不阻塞（用非阻塞 try）
    ok = [web_app.concurrency_semaphore.acquire() for _ in range(3)]
    assert all(ok)
    blocked = web_app.concurrency_semaphore.acquire(blocking=False)
    assert blocked is False, "第4个应阻塞（容量已满）"
    # 释放回去
    for _ in range(3):
        web_app.concurrency_semaphore.release()


def test_semaphore_from_config():
    """maxConcurrency 从 install_config.json 读"""
    import web_app
    assert hasattr(web_app, "_load_max_concurrency")
    n = web_app._load_max_concurrency()
    assert isinstance(n, int) and n >= 1
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_concurrency.py -v`
Expected: FAIL（`web_app` 无 `_max_concurrency` / `concurrency_semaphore` / `_load_max_concurrency`）

- [ ] **Step 3: install_config.json 加 maxConcurrency**

`config/install_config.json` 顶层加一行（紧跟 PGPORT 后面即可）：
```json
  "maxConcurrency": 3,
```

- [ ] **Step 4: web_app.py 加信号量**

在 `web_app.py` 的 `jobs = {}` / `jobs_lock = threading.Lock()`（约第 32-33 行）之后，加入：
```python
DEFAULT_MAX_CONCURRENCY = 3


def _load_max_concurrency():
    """从 install_config.json 读 maxConcurrency，默认 3，至少 1。"""
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            n = int(cfg.get("maxConcurrency", DEFAULT_MAX_CONCURRENCY))
            return max(1, n)
        except (ValueError, TypeError, OSError):
            pass
    return DEFAULT_MAX_CONCURRENCY


_max_concurrency = _load_max_concurrency()
concurrency_semaphore = threading.BoundedSemaphore(_max_concurrency)
```

- [ ] **Step 5: 运行测试确认通过**

Run: `python -m pytest tests/test_concurrency.py -v`
Expected: PASS（2 个测试通过）

- [ ] **Step 6: Commit**

```bash
git add web_app.py config/install_config.json tests/test_concurrency.py
git commit -m "feat(2.0): 加并发信号量闸门（默认3，从maxConcurrency配置读）"
```

---

## Task 3: run_install_job 排队逻辑（acquire/release + status 流转）

**Files:**
- Modify: `web_app.py:312-382`（run_install_job 整体，加排队 + status=queued/running 流转）

- [ ] **Step 1: 写排队流转的失败测试**

在 `tests/test_concurrency.py` 追加：
```python
def test_run_install_job_queues_when_semaphore_full(monkeypatch):
    """信号量满时，新任务 status 停在 queued，不跑 subprocess"""
    import web_app
    importlib.reload(web_app)
    # 占满信号量（容量 3）
    for _ in range(3):
        web_app.concurrency_semaphore.acquire()

    called = {"subprocess": False}
    def fake_popen(*a, **kw):
        called["subprocess"] = True
        raise AssertionError("信号量满时不应启动 subprocess")

    monkeypatch.setattr(web_app.subprocess, "Popen", fake_popen)
    web_app.jobs = {}
    web_app.jobs_lock = __import__("threading").Lock()

    import threading, time
    t = threading.Thread(
        target=web_app.run_install_job,
        args=("job-x", {"MODE": "1dn", "CLUSTER_IP": ["1.2.3.4"]}, []),
        daemon=True,
    )
    t.start()
    time.sleep(0.5)  # 给排队逻辑时间
    assert web_app.jobs["job-x"]["status"] == "queued", "应停在 queued"
    assert not called["subprocess"], "不应启动 subprocess"

    # 清理：释放信号量 + 标记 done 让线程退出（避免泄漏）
    web_app.concurrency_semaphore.release()
    # 强制把 job 推向结束（测试用，绕过真实 subprocess）
    web_app.jobs["job-x"]["status"] = "failed"
    web_app.enqueue("job-x", "__JOB_DONE__")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_concurrency.py::test_run_install_job_queues_when_semaphore_full -v`
Expected: FAIL（run_install_job 当前不排队，直接跑 subprocess 触发 AssertionError）

- [ ] **Step 3: 改 run_install_job 加排队**

把 `web_app.py` 的 `run_install_job`（第 312 行起）整体替换为：
```python
def run_install_job(job_id, config, skip_flags):
    # 排队等待并发槽位
    enqueue(job_id, "[WebUI] 排队等待中（前面可能有任务）...\n")
    with jobs_lock:
        jobs[job_id]["status"] = "queued"
    concurrency_semaphore.acquire()
    try:
        enqueue(job_id, "[WebUI] 获得并发槽位，开始执行...\n")
        with jobs_lock:
            jobs[job_id]["status"] = "running"

        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        config_file = RUNTIME_DIR / f"{job_id}.json"
        with open(config_file, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)

        port = int(config.get("SSH_PORT") or 22)
        host = config.get("CLUSTER_IP", [""])[0] if config.get("CLUSTER_IP") else ""
        root_pw = config.get("ROOT_PASSWORD", "")
        password = root_pw[0] if isinstance(root_pw, list) else root_pw
        cmd = [
            sys.executable,
            "-u",
            str(BASE_DIR / "main.py"),
            "--config",
            str(config_file),
            "--mode",
            config.get("MODE", "1dn"),
            "--port",
            str(port),
            "--user",
            "root",
            "--password",
            password,
        ]

        if host:
            cmd.extend(["--host", host])
        cmd.extend(skip_flags)

        enqueue(job_id, f"[WebUI] 已生成运行配置: {config_file}\n")

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"

        try:
            process = subprocess.Popen(
                cmd,
                cwd=str(BASE_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
            )
            with jobs_lock:
                jobs[job_id]["process"] = process

            for line in process.stdout:
                if line.startswith("__LOG_ARCHIVE__:"):
                    archive_path = line[len("__LOG_ARCHIVE__:"):].strip()
                    with jobs_lock:
                        jobs[job_id]["log_archive"] = archive_path
                    enqueue(job_id, "\n[WebUI] 安装日志已归档，失败时可下载\n")
                    continue
                enqueue(job_id, line)

            code = process.wait()
            with jobs_lock:
                jobs[job_id]["status"] = "success" if code == 0 else "failed"
                jobs[job_id]["exit_code"] = code
            enqueue(job_id, f"\n[WebUI] 任务结束，退出码: {code}\n")
        except Exception as exc:
            with jobs_lock:
                jobs[job_id]["status"] = "failed"
                jobs[job_id]["exit_code"] = -1
            enqueue(job_id, f"\n[WebUI] 任务异常: {exc}\n")
        finally:
            enqueue(job_id, "__JOB_DONE__")
    finally:
        concurrency_semaphore.release()
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/test_concurrency.py -v`
Expected: PASS（3 个测试通过）

- [ ] **Step 5: Commit**

```bash
git add web_app.py tests/test_concurrency.py
git commit -m "feat(2.0): run_install_job 排队逻辑（信号量acquire/release + queued/running流转）"
```

---

## Task 4: /api/jobs 任务列表 API

**Files:**
- Modify: `web_app.py`（新增路由，放在 `/api/install` 之后）
- Modify: `tests/test_concurrency.py`

- [ ] **Step 1: 写 /api/jobs 的失败测试**

在 `tests/test_concurrency.py` 追加：
```python
def test_api_list_jobs_returns_sorted():
    """/api/jobs 返回所有任务，按创建时间倒序，含 maxConcurrency"""
    import web_app
    importlib.reload(web_app)
    web_app.jobs = {
        "a": {"status": "success", "mode": "1dn", "primaryIp": "1.1.1.1",
              "created_at": 100, "exit_code": 0},
        "b": {"status": "running", "mode": "3cm2dn", "primaryIp": "2.2.2.2",
              "created_at": 200, "exit_code": None},
    }
    web_app.app.config["TESTING"] = True
    client = web_app.app.test_client()
    resp = client.get("/api/jobs")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["maxConcurrency"] == 3
    ids = [j["jobId"] for j in data["jobs"]]
    assert ids == ["b", "a"], "应按 created_at 倒序"
    assert data["jobs"][0]["status"] == "running"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_concurrency.py::test_api_list_jobs_returns_sorted -v`
Expected: FAIL（无 /api/jobs 路由，404）

- [ ] **Step 3: web_app.py 加 /api/jobs 路由**

在 `api_install` 函数（`return jsonify({"ok": True, "jobId": ...})` 那行）之后，加入：
```python
@app.route("/api/jobs")
def api_list_jobs():
    """列出所有任务（按创建时间倒序），供配置页任务列表区轮询。"""
    with jobs_lock:
        items = []
        for jid, j in jobs.items():
            items.append({
                "jobId": jid,
                "status": j.get("status", ""),
                "mode": j.get("mode", ""),
                "primaryIp": j.get("primaryIp", ""),
                "createdAt": j.get("created_at", 0),
                "exitCode": j.get("exit_code"),
            })
    items.sort(key=lambda x: x["createdAt"], reverse=True)
    return jsonify({"jobs": items, "maxConcurrency": _max_concurrency})
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/test_concurrency.py -v`
Expected: PASS（4 个测试通过）

- [ ] **Step 5: Commit**

```bash
git add web_app.py tests/test_concurrency.py
git commit -m "feat(2.0): 新增 /api/jobs 任务列表 API（倒序+maxConcurrency）"
```

---

## Task 5: api_install 补 mode/primaryIp 字段 + 初始 status=queued

**Files:**
- Modify: `web_app.py:480-488`（api_install 的 jobs[job_id] 构造）
- Modify: `tests/test_concurrency.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_concurrency.py` 追加：
```python
def test_api_install_creates_queued_job_with_metadata():
    """api_install 创建的 job 初始 status=queued，含 mode/primaryIp"""
    import web_app
    importlib.reload(web_app)
    web_app.jobs = {}
    # mock run_install_job 避免真起线程
    web_app.run_install_job = lambda *a, **kw: None
    web_app.threading = __import__("threading")
    client = web_app.app.test_client()
    resp = client.post("/api/install", data={
        "mode": "3cm2dn",
        "machines": '[{"ip":"10.0.0.5","port":"22","rootPassword":"x"}]',
        "username": "vastbase", "dbPassword": "Vast@123",
        "compatibility": "PostgreSQL", "dataDir": "/data",
        "dbPackageName": "", "hasPackageName": "",
    })
    assert resp.status_code == 200
    jid = resp.get_json()["jobId"]
    job = web_app.jobs[jid]
    assert job["status"] == "queued", "新任务应初始 queued"
    assert job["mode"] == "3cm2dn"
    assert job["primaryIp"] == "10.0.0.5"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_concurrency.py::test_api_install_creates_queued_job_with_metadata -v`
Expected: FAIL（当前 status 初始 "running"，无 mode/primaryIp）

- [ ] **Step 3: 改 api_install 的 jobs 构造**

把 `web_app.py` api_install 里的 `jobs[job_id] = {...}`（第 482-488 行）替换为：
```python
        jobs[job_id] = {
            "queue": queue.Queue(),
            "status": "queued",
            "exit_code": None,
            "process": None,
            "created_at": time.time(),
            "mode": config.get("MODE", "1dn"),
            "primaryIp": (config.get("CLUSTER_IP") or [""])[0],
        }
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest tests/test_concurrency.py -v`
Expected: PASS（5 个测试通过）

- [ ] **Step 5: Commit**

```bash
git add web_app.py tests/test_concurrency.py
git commit -m "feat(2.0): api_install 补 mode/primaryIp 字段，初始 status=queued"
```

---

## Task 6: 前端——window.open 不跳转 + 表单保留

**Files:**
- Modify: `static/webui.js`（提交安装成功的回调，约第 532-533 行）

- [ ] **Step 1: 改提交回调为 window.open**

把 `static/webui.js` 中（约第 532-533 行）：
```js
    if (!response.ok || !payload.ok) throw new Error(payload.message || "创建任务失败");
    window.location.href = payload.logUrl;
```
改为：
```js
    if (!response.ok || !payload.ok) throw new Error(payload.message || "创建任务失败");
    // 2.0：新标签页看进度，配置页保留，可继续配下一个
    window.open(payload.logUrl, "_blank");
    // 提示+刷新任务列表（不重置表单，保留配置供下次微调）
    alert("安装任务已提交，进度已在新标签页打开。可继续配置下一台。");
    refreshTasks();
```

注：确认该回调函数末尾**没有** `form.reset()`（保留表单）。若有，删除 reset 调用。

- [ ] **Step 2: 手动验证**

Run: `python web_app.py`，浏览器开 http://127.0.0.1:5000
Expected:
- 填表点安装 → 弹出新标签页（日志页），原配置页保留不跳转
- 表单字段仍在（没清空）
- 出现"已提交"提示

- [ ] **Step 3: Commit**

```bash
git add static/webui.js
git commit -m "feat(2.0): 提交安装改 window.open 新标签页，配置页保留+表单保留"
```

---

## Task 7: 前端——配置页任务列表区（HTML + 渲染 + 轮询）

**Files:**
- Modify: `templates/index.html`（加任务列表区 HTML）
- Modify: `static/webui.js`（refreshTasks + renderTasks + 轮询定时器）

- [ ] **Step 1: index.html 加任务列表区**

在 `templates/index.html` 的 `<form>` 标签**之前**（页面顶部），插入：
```html
    <section class="mb-4">
      <div class="panel rounded-lg border border-line bg-white p-4">
        <div class="flex items-center justify-between mb-3">
          <h3 class="text-base font-bold">安装任务</h3>
          <span id="maxConcurrencyLabel" class="text-xs text-gray-500"></span>
        </div>
        <div id="tasksList" class="space-y-2 text-sm">
          <p class="text-gray-400">暂无任务</p>
        </div>
      </div>
    </section>
```

- [ ] **Step 2: webui.js 加任务列表渲染与轮询**

在 `static/webui.js` 末尾加入：
```js
// ===== 2.0 任务列表区 =====
const tasksListEl = document.querySelector("#tasksList");
const maxConcurrencyLabel = document.querySelector("#maxConcurrencyLabel");
let tasksTimer = null;

function statusBadge(status) {
  const map = {
    queued: '<span class="px-2 py-0.5 rounded bg-gray-200 text-gray-700">排队中</span>',
    running: '<span class="px-2 py-0.5 rounded bg-blue-100 text-blue-700">进行中</span>',
    success: '<span class="px-2 py-0.5 rounded bg-green-100 text-green-700">✓ 成功</span>',
    failed: '<span class="px-2 py-0.5 rounded bg-red-100 text-red-700">✗ 失败</span>',
  };
  return map[status] || status;
}

function elapsedText(createdAt) {
  if (!createdAt) return "";
  const sec = Math.floor(Date.now() / 1000 - createdAt);
  if (sec < 60) return sec + "秒";
  if (sec < 3600) return Math.floor(sec / 60) + "分";
  return Math.floor(sec / 3600) + "时";
}

function renderTasks(payload) {
  if (maxConcurrencyLabel) {
    maxConcurrencyLabel.textContent = "最大并发 " + payload.maxConcurrency;
  }
  const jobs = payload.jobs || [];
  if (!jobs.length) {
    tasksListEl.innerHTML = '<p class="text-gray-400">暂无任务</p>';
    return;
  }
  tasksListEl.innerHTML = jobs.map(function (j) {
    return '<div class="flex items-center justify-between border-b pb-1">'
      + '<div>' + statusBadge(j.status) + ' '
      + '<span class="font-mono">' + (j.primaryIp || "?") + '</span> '
      + '<span class="text-gray-500">' + (j.mode || "") + ' · ' + elapsedText(j.createdAt) + '</span>'
      + '</div>'
      + '<a href="/logs/' + j.jobId + '" target="_blank" class="text-blue-600 underline">查看进度</a>'
      + '</div>';
  }).join("");
}

async function refreshTasks() {
  try {
    const resp = await fetch("/api/jobs");
    if (resp.ok) renderTasks(await resp.json());
  } catch (e) { /* 忽略轮询错误 */ }
}

// 启动轮询（每 3 秒），页面加载后开始
if (tasksListEl) {
  refreshTasks();
  tasksTimer = setInterval(refreshTasks, 3000);
}
```

- [ ] **Step 3: 手动验证**

Run: `python web_app.py`，浏览器开 http://127.0.0.1:5000
Expected:
- 顶部出现"安装任务"区，显示"最大并发 3"+"暂无任务"
- 提交一个安装任务 → 任务列表出现该条（排队中→进行中），点"查看进度"开新标签
- 每 3 秒状态自动刷新

- [ ] **Step 4: Commit**

```bash
git add templates/index.html static/webui.js
git commit -m "feat(2.0): 配置页加任务列表区（状态徽章+轮询刷新+查看进度链接）"
```

---

## Task 8: 端到端验证 + 回归测试

**Files:**
- 无新增，验证现有

- [ ] **Step 1: 全部单元测试通过**

Run: `python -m pytest tests -v`
Expected: 全部 PASS（含原 1.0.8 的 23 个 + 新增 5 个并发测试）

- [ ] **Step 2: 端到端并发验证（真实 SSH 环境）**

用测试机（172.17.148.23/24/25）或客户环境：
1. 起 `python web_app.py`
2. 配置 A 机 → 提交 → 新标签看进度（job1 running）
3. 配置 B 机（改 IP/hostname）→ 提交（job2 running）
4. 配置 C 机 → 提交（job3 running，达上限 3）
5. 配置 D 机 → 提交（job4 应显示"排队中"）
6. 等 job1 完成 → job4 自动变 running

Expected: 并发上限 3 生效，第 4 个排队，完成一个后唤醒；配置页全程保留可继续配。

- [ ] **Step 3: 更新 CHANGELOG**

`CHANGELOG` 顶部加：
```
## 2.0
date: 2026-06-19

- feat: 多并发安装（点安装后配置页保留，进度新标签页查看，可同时配多台）
- feat: 并发上限可配（默认3，超限排队），config maxConcurrency
- feat: 配置页任务列表区（排队/进行/成功/失败 + 耗时 + 查看进度）
- feat: 提交后表单保留上次配置，批量装多台改差异项即可
```

- [ ] **Step 4: Commit**

```bash
git add CHANGELOG
git commit -m "docs(2.0): CHANGELOG 加 2.0 多并发安装"
```

---

## Self-Review（已检查）

1. **Spec coverage**：
   - 进度新标签页 → Task 6（window.open）✓
   - 配置页任务列表区 → Task 7 ✓
   - 并发上限+排队 → Task 2/3（信号量）✓
   - 表单保留 → Task 6（不 reset）✓
   - /api/jobs 列表 → Task 4 ✓
   - uploads 隔离 → 设计阶段确认 1.0.8 已有（save_upload uuid 子目录），无需任务 ✓
2. **Placeholder scan**：无 TBD/TODO，所有步骤含完整代码 ✓
3. **Type consistency**：jobs 字段 status（queued/running/success/failed）、mode、primaryIp、createdAt 在 Task 3/4/5 一致；`_max_concurrency`/`concurrency_semaphore`/`_load_max_concurrency` 命名贯穿 ✓

## Execution Handoff

计划已保存到 `docs/plans/2026-06-19-concurrent-install.md`。两种执行方式：

**1. Subagent-Driven（推荐）** — 每个 Task 派一个新 subagent 实现，两阶段评审，快速迭代
**2. Inline Execution** — 在当前会话按 executing-plans 批量执行，带 checkpoint 评审

选哪种？
