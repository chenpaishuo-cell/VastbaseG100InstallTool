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
