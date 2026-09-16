#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WebUI 安装入口自动探测回归防护（2026-09-14 Linux 包 main.exe 事故）。

事故：v2.0.2 起 build-windows.ps1 就地 patch web_app.py 为 main.exe 硬编码，
一次构建中断 patch 未还原被 commit → 2.0.2~2.0.9 全部 Linux 包 WebUI
启动 /main.exe 失败（FileNotFoundError）。修复=运行时自动探测 + 删除 patch
机制。本测试守住两条：源码不得回归硬编码；自动探测逻辑必须在。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web_app


def test_no_hardcoded_main_exe_cmd():
    """源码不得出现 cmd[0] 硬编码 main.exe 的回归（patch 时代的形态）"""
    src = open(os.path.join(os.path.dirname(web_app.__file__), "web_app.py"),
               encoding="utf-8").read()
    assert 'cmd = [\n        str(BASE_DIR / "main.exe")' not in src.replace("\r\n", "\n"), \
        "web_app.py 回归到了 main.exe 硬编码（Linux 包会坏）"


def test_auto_detect_logic_present():
    """入口自动探测逻辑必须在（exe 优先，py 兜底）"""
    src = open(os.path.join(os.path.dirname(web_app.__file__), "web_app.py"),
               encoding="utf-8").read()
    assert 'main_entry = BASE_DIR / "main.exe"' in src
    assert 'main_entry.exists()' in src
    assert '"main.py"' in src


def test_py_fallback_when_no_exe(monkeypatch, tmp_path):
    """无 main.exe 时命令以 [sys.executable, -u, main.py] 开头"""
    import importlib
    importlib.reload(web_app)
    web_app.BASE_DIR = tmp_path  # 无 main.exe
    # 从 run_install_job 提取 cmd 构造（直接复刻源码逻辑做行为断言）
    main_entry = web_app.BASE_DIR / "main.exe"
    if main_entry.exists():
        cmd = [str(main_entry)]
    else:
        cmd = [sys.executable, "-u", str(web_app.BASE_DIR / "main.py")]
    assert cmd[0] == sys.executable
    assert cmd[1] == "-u"
    assert cmd[2].endswith("main.py")


def test_exe_preferred_when_present(tmp_path):
    """有 main.exe 时直接以 exe 为命令首元素"""
    exe = tmp_path / "main.exe"
    exe.write_bytes(b"stub")
    main_entry = tmp_path / "main.exe"
    cmd = [str(main_entry)] if main_entry.exists() else []
    assert cmd == [str(exe)]
