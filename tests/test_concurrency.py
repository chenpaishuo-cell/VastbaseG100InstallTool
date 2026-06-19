import sys, os, importlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_semaphore_default_capacity():
    """并发信号量默认容量 3"""
    import web_app
    importlib.reload(web_app)
    assert web_app._max_concurrency == 3
    ok = [web_app.concurrency_semaphore.acquire() for _ in range(3)]
    assert all(ok)
    blocked = web_app.concurrency_semaphore.acquire(blocking=False)
    assert blocked is False, "第4个应阻塞（容量已满）"
    for _ in range(3):
        web_app.concurrency_semaphore.release()


def test_semaphore_from_config():
    """maxConcurrency 从 install_config.json 读"""
    import web_app
    assert hasattr(web_app, "_load_max_concurrency")
    n = web_app._load_max_concurrency()
    assert isinstance(n, int) and n >= 1


def test_run_install_job_queues_when_semaphore_full(monkeypatch):
    """信号量满时，新任务 status 停在 queued，不跑 subprocess"""
    import web_app
    importlib.reload(web_app)
    for _ in range(3):
        web_app.concurrency_semaphore.acquire()

    called = {"subprocess": False}
    def fake_popen(*a, **kw):
        called["subprocess"] = True
        raise AssertionError("信号量满时不应启动 subprocess")

    monkeypatch.setattr(web_app.subprocess, "Popen", fake_popen)
    import threading as _t
    web_app.jobs_lock = _t.Lock()
    web_app.jobs = {
        "job-x": {
            "queue": web_app.queue.Queue(),
            "status": "running",
            "exit_code": None,
            "process": None,
        }
    }

    import time
    t = _t.Thread(
        target=web_app.run_install_job,
        args=("job-x", {"MODE": "1dn", "CLUSTER_IP": ["1.2.3.4"]}, []),
        daemon=True,
    )
    t.start()
    time.sleep(0.5)
    assert web_app.jobs["job-x"]["status"] == "queued", "应停在 queued"
    assert not called["subprocess"], "不应启动 subprocess"

    # 清理：释放信号量让线程往下走，等线程完全结束（避免遗留 daemon 线程在后续测试
    # reload 后操作新 semaphore，触发 "released too many times"）
    web_app.concurrency_semaphore.release()
    web_app.jobs["job-x"]["status"] = "failed"
    t.join(timeout=5)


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


def test_api_install_creates_queued_job_with_metadata():
    """api_install 创建的 job 初始 status=queued，含 mode/primaryIp"""
    import web_app
    importlib.reload(web_app)
    web_app.jobs = {}
    web_app.run_install_job = lambda *a, **kw: None  # mock,避免真起线程
    client = web_app.app.test_client()
    resp = client.post("/api/install", data={
        "mode": "3cm2dn",
        "machines": '[{"ip":"10.0.0.5","port":"22","rootPassword":"x"}]',
        "username": "vastbase", "dbPassword": "Vast@123",
        "compatibility": "PostgreSQL", "dataDir": "/data",
        "dbPackageName": "", "hasPackageName": "",
        "groupname": "vastbase", "vip": "", "dbPort": "5432",
    })
    assert resp.status_code == 200
    jid = resp.get_json()["jobId"]
    job = web_app.jobs[jid]
    assert job["status"] == "queued", "新任务应初始 queued"
    assert job["mode"] == "3cm2dn"
    assert job["primaryIp"] == "10.0.0.5"


def test_stop_running_job():
    """停止 running 任务返回 ok，且不存在的任务返回 404"""
    import web_app
    importlib.reload(web_app)
    web_app.jobs = {
        "run1": {"status": "running", "process": None, "queue": web_app.queue.Queue()},
    }
    client = web_app.app.test_client()
    # 不存在的任务
    resp = client.post("/api/jobs/nope/stop")
    assert resp.status_code == 404
    # running 任务（process=None 模拟，进程已结束逻辑）
    resp = client.post("/api/jobs/run1/stop")
    # process=None → "进程已结束，无需停止" 400
    assert resp.status_code == 400


def test_delete_finished_job():
    """删除已完成任务 ok，运行中的拒绝"""
    import web_app
    importlib.reload(web_app)
    web_app.jobs = {
        "done1": {"status": "success", "queue": web_app.queue.Queue()},
        "run2": {"status": "running", "queue": web_app.queue.Queue()},
    }
    client = web_app.app.test_client()
    # 删除完成的
    resp = client.delete("/api/jobs/done1")
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True
    assert "done1" not in web_app.jobs
    # 删除运行中的 → 拒绝
    resp = client.delete("/api/jobs/run2")
    assert resp.status_code == 400
    assert "run2" in web_app.jobs
    # 删除不存在的
    resp = client.delete("/api/jobs/nope")
    assert resp.status_code == 404
