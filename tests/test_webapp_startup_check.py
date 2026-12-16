#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.0.1（T7，B8 遗留）：web_app 启动端口自检回归。

- _port_occupant_pid：netstat 输出解析（IPv4/IPv6、只认 LISTENING 尾端口）
- _preflight_port_check：空闲端口放行；真实监听者判占用（附 GET / 与 PID 信息）
- 静态钉：__main__ 前置自检 + sys.exit(1) 中止形态
"""
import os
import socket
import subprocess
import threading
from unittest.mock import MagicMock

PROJ_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_port_occupant_pid_parses_netstat(monkeypatch):
    import web_app
    fake = subprocess.CompletedProcess(
        args=[], returncode=0,
        stdout=(
            "Proto  Local Address          Foreign Address        State           PID\n"
            "TCP    0.0.0.0:5000           0.0.0.0:0              LISTENING       4321\n"
            "TCP    [::]:5000              [::]:0                 LISTENING       4321\n"
            "TCP    0.0.0.0:15000          0.0.0.0:0              LISTENING       999\n"
            "TCP    127.0.0.1:5000         127.0.0.1:9            ESTABLISHED     77\n"
        ),
    )
    monkeypatch.setattr(web_app.subprocess, "run", MagicMock(return_value=fake))
    assert web_app._port_occupant_pid(5000) == "4321"      # LISTENING 命中（v4/v6 都算）
    assert web_app._port_occupant_pid(15000) == "999"
    assert web_app._port_occupant_pid(5432) is None          # 无监听
    # ESTABLISHED 行不算占用
    fake2 = subprocess.CompletedProcess(
        args=[], returncode=0,
        stdout="TCP    127.0.0.1:5000   127.0.0.1:9   ESTABLISHED   77\n")
    monkeypatch.setattr(web_app.subprocess, "run", MagicMock(return_value=fake2))
    assert web_app._port_occupant_pid(5000) is None


def test_port_occupant_pid_netstat_failure(monkeypatch):
    """netstat 跑不动（超时/不存在）→ None 不炸"""
    import web_app
    monkeypatch.setattr(
        web_app.subprocess, "run",
        MagicMock(side_effect=subprocess.TimeoutExpired(cmd="netstat", timeout=10)))
    assert web_app._port_occupant_pid(5000) is None


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_preflight_free_port_passes():
    import web_app
    port = _free_port()
    occupied, detail = web_app._preflight_port_check(port)
    assert occupied is False and detail == ""


def test_preflight_occupied_port_detected():
    """真起一个 HTTP 监听者 → 判占用，detail 含 GET / 返回与 PID 定位"""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class _H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), _H)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        import web_app
        occupied, detail = web_app._preflight_port_check(port)
        assert occupied is True
        assert "GET / 返回 200" in detail
        assert "PID" in detail or "未定位到" in detail
    finally:
        srv.shutdown()


def test_static_pin_main_block_gates_on_preflight():
    src = open(os.path.join(PROJ_ROOT, "web_app.py"), encoding="utf-8").read()
    assert "_preflight_port_check(port)" in src
    assert "sys.exit(1)" in src
    assert "WEBUI_PORT 换端口" in src
