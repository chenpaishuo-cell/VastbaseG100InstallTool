# 标准化参数 Web 编辑器 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: 用 superpowers:subagent-driven-development(推荐)或 superpowers:executing-plans 按任务逐个实施。步骤用 `- [ ]` 复选框跟踪。

**Goal:** 让用户在 Web 上查看/编辑 vb_guc_conf.sh 的所有标准化参数,另存为新脚本,安装时从下拉选用——参数迭代无需发版。

**Architecture:** 新增 `utils/guc_parser.py`(纯函数 parse/render,往返一致),web 层加 `GET /api/guc-editor` + `POST /api/guc-editor/save` + `/guc-editor` 整页,主表单 gucConf 下拉旁加"编辑参数"按钮。安装侧零改动(复用现有 GUC_CONF 机制:configure_database_params 已读 config['GUC_CONF'])。

**Tech Stack:** Python 3、Flask、pytest、原生 JS、Jinja2、Tailwind CSS

**参考 spec:** `docs/specs/2026-07-03-guc-editor-design.md`

---

## File Structure

| 文件 | 责任 | 改动 |
|---|---|---|
| `utils/guc_parser.py` | vb_guc_conf.sh ↔ 结构化数据 双向转换(纯函数) | 新增 |
| `tests/test_guc_parser.py` | 解析器单元测试(parse/render/往返) | 新增 |
| `tests/test_guc_editor_api.py` | web 接口测试(Flask test_client) | 新增 |
| `web_app.py` | 加 `/api/guc-editor` GET + `/api/guc-editor/save` POST + `/guc-editor` 页面路由 | 改 |
| `templates/guc_editor.html` | 参数编辑整页(分组表格) | 新增 |
| `templates/index.html` | gucConf 下拉旁加"编辑参数"按钮 | 改(1处) |

**关键设计决策(来自 spec):**
- 解析器保留**原始前缀顺序**(`-I all -N all` 与 `-N all -I all` 都存在,必须都匹配)
- `vb_guc set -c "param=value"` → 拆 key + sep(`=` 或 ` = `) + value,往返保留 sep
- `gs_guc set -h "host all all ..."` → key="pg_hba",value=整条规则
- parse 保留所有非命令行(注释/函数定义/执行调用/空行)为 context,render 原样还原 → 往返一致

---

## Task 1: guc_parser.parse_guc_script

**Files:**
- Create: `utils/guc_parser.py`
- Test: `tests/test_guc_parser.py`

- [ ] **Step 1: 写失败测试**

创建 `tests/test_guc_parser.py`:
```python
# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from utils.guc_parser import parse_guc_script


def test_parse_vb_guc_command():
    text = 'function WAL(){\n    vb_guc set -I all -N all -c "wal_level=hot_standby"\n}'
    items = parse_guc_script(text)
    assert len(items) == 1
    it = items[0]
    assert it["group"] == "WAL"
    assert it["tool"] == "vb_guc"
    assert it["prefix"] == "-I all -N all"
    assert it["flag"] == "c"
    assert it["key"] == "wal_level"
    assert it["sep"] == "="
    assert it["value"] == "hot_standby"
    assert it["is_hba"] is False


def test_parse_reverse_prefix_order():
    # -N all -I all 顺序(WAL 的 archive_mode 等)
    text = '    vb_guc set -N all -I all -c "archive_mode=on"'
    it = parse_guc_script(text)[0]
    assert it["prefix"] == "-N all -I all"
    assert it["key"] == "archive_mode"


def test_parse_sep_with_spaces():
    # "listen_addresses = '*'" 等号两边有空格
    text = '    vb_guc set -I all -N all -c "listen_addresses = \'*\'"'
    it = parse_guc_script(text)[0]
    assert it["key"] == "listen_addresses"
    assert it["sep"] == " = "
    assert it["value"] == "'*'"


def test_parse_pg_hba():
    text = '    gs_guc set -I all -N all -h "host all all 0.0.0.0/0 sha256"'
    it = parse_guc_script(text)[0]
    assert it["tool"] == "gs_guc"
    assert it["flag"] == "h"
    assert it["is_hba"] is True
    assert it["key"] == "pg_hba"
    assert it["value"] == "host all all 0.0.0.0/0 sha256"


def test_parse_groups_items_by_function():
    text = (
        "function SecureAccess(){\n"
        '    vb_guc set -I all -N all -c "session_timeout=0"\n'
        "}\n"
        "function WAL(){\n"
        '    vb_guc set -I all -N all -c "wal_level=hot_standby"\n'
        "}"
    )
    items = parse_guc_script(text)
    assert [i["group"] for i in items] == ["SecureAccess", "WAL"]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_guc_parser.py -v`
Expected: FAIL（`ModuleNotFoundError: utils.guc_parser`）

- [ ] **Step 3: 写最小实现**

创建 `utils/guc_parser.py`:
```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GUC 脚本解析器：vb_guc_conf.sh <-> 结构化数据 双向转换。

parse 把脚本里的 vb_guc/gs_guc set 命令解析成 dict 列表（保留分组、前缀顺序、
等号 sep），非命令行（注释/函数定义/执行调用/空行）作为 context 保留，供 render 原样还原。
"""
import re
from typing import List, Dict

_FUNC_RE = re.compile(r"^function\s+(\w+)\s*\(\)\s*\{")
# 匹配 vb_guc/gs_guc set <prefix> -c/-h "value"
# prefix 用 .+? 非贪婪到 -(c|h)，保留原始前缀顺序
_CMD_RE = re.compile(
    r"^(\s*)(vb_guc|gs_guc)\s+set\s+(.+?)\s+-(c|h)\s+\"([^\"]*)\"\s*$"
)
# 把 -c 的 value("param=value")拆成 key/sep/value
_KV_RE = re.compile(r"^(\S+?)(\s*=\s*)(.*)$")


def parse_guc_script(text: str) -> List[Dict]:
    """解析 vb_guc_conf.sh 文本，返回命令行 dict 列表（不含 context 行）。

    每个 dict: {group, indent, tool, prefix, flag, key, sep, value, is_hba}
    """
    items: List[Dict] = []
    current_group = ""
    for raw in text.splitlines():
        stripped = raw.strip()

        fm = _FUNC_RE.match(stripped)
        if fm:
            current_group = fm.group(1)
            continue

        cm = _CMD_RE.match(raw)
        if cm:
            indent, tool, prefix, flag, value_full = cm.groups()
            if flag == "h":
                items.append({
                    "group": current_group, "indent": indent, "tool": tool,
                    "prefix": prefix.strip(), "flag": "h",
                    "key": "pg_hba", "sep": "", "value": value_full,
                    "is_hba": True,
                })
            else:
                kv = _KV_RE.match(value_full)
                if kv:
                    key, sep, value = kv.groups()
                else:
                    key, sep, value = value_full, "", ""
                items.append({
                    "group": current_group, "indent": indent, "tool": tool,
                    "prefix": prefix.strip(), "flag": "c",
                    "key": key, "sep": sep, "value": value,
                    "is_hba": False,
                })
    return items
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_guc_parser.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add utils/guc_parser.py tests/test_guc_parser.py
git commit -m "feat(guc-editor): add parse_guc_script for vb_guc_conf.sh"
```

---

## Task 2: guc_parser.render_guc_script

**Files:**
- Modify: `utils/guc_parser.py`
- Test: `tests/test_guc_parser.py`

- [ ] **Step 1: 写失败测试**

追加到 `tests/test_guc_parser.py`:
```python
from utils.guc_parser import render_guc_script


def test_render_single_cmd():
    items = [{
        "group": "WAL", "indent": "    ", "tool": "vb_guc",
        "prefix": "-I all -N all", "flag": "c",
        "key": "wal_level", "sep": "=", "value": "hot_standby",
        "is_hba": False,
    }]
    assert render_guc_script(items) == (
        '    vb_guc set -I all -N all -c "wal_level=hot_standby"'
    )


def test_render_pg_hba():
    items = [{
        "group": "SecureAccess", "indent": "    ", "tool": "gs_guc",
        "prefix": "-I all -N all", "flag": "h",
        "key": "pg_hba", "sep": "", "value": "host all all 0.0.0.0/0 sha256",
        "is_hba": True,
    }]
    assert render_guc_script(items) == (
        '    gs_guc set -I all -N all -h "host all all 0.0.0.0/0 sha256"'
    )
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_guc_parser.py::test_render_single_cmd -v`
Expected: FAIL（`ImportError: cannot import name 'render_guc_script'`）

- [ ] **Step 3: 写最小实现**

在 `utils/guc_parser.py` 末尾追加:
```python
def render_guc_script(items: List[Dict]) -> str:
    """把结构化 dict 列表渲染回 vb_guc/gs_guc 命令行文本（多行）。"""
    lines = []
    for it in items:
        flag = it["flag"]
        if flag == "h":
            value_part = it["value"]
        else:
            value_part = "{key}{sep}{value}".format(
                key=it["key"], sep=it["sep"], value=it["value"]
            )
        lines.append('{indent}{tool} set {prefix} -{flag} "{value}"'.format(
            indent=it["indent"], tool=it["tool"], prefix=it["prefix"],
            flag=flag, value=value_part,
        ))
    return "\n".join(lines)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_guc_parser.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
git add utils/guc_parser.py tests/test_guc_parser.py
git commit -m "feat(guc-editor): add render_guc_script"
```

---

## Task 3: parse↔render 往返一致性（4 个真实脚本）

**Files:**
- Test: `tests/test_guc_parser.py`

说明：parse 当前丢弃 context（注释/函数定义/执行调用）。往返一致要求保留。本任务给 parse 加 context 保留 + 加一个"按 base 脚本 + 编辑后 items 重生成完整脚本"的 `render_full_script`，并对 4 个真实脚本做往返测试。

- [ ] **Step 1: 写失败测试**

追加到 `tests/test_guc_parser.py`:
```python
from utils.guc_parser import parse_script_full, render_full_script

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = [
    "config/vb_guc_conf.sh",
    "config/vb_guc_conf_2215.sh",
    "config/vb_guc_conf_308.sh",
    "config/vb_guc_conf_309.sh",
]


def test_roundtrip_all_scripts():
    for rel in SCRIPTS:
        path = os.path.join(PROJECT_ROOT, rel.replace("/", os.sep))
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            original = f.read()
        doc = parse_script_full(original)
        rebuilt = render_full_script(doc)
        assert rebuilt == original, "往返不一致: {}".format(rel)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_guc_parser.py::test_roundtrip_all_scripts -v`
Expected: FAIL（`ImportError: parse_script_full`）

- [ ] **Step 3: 写实现**

在 `utils/guc_parser.py` 追加（用"行流"模型：每行要么 context 要么 cmd，render 按序还原）:
```python
def parse_script_full(text: str) -> List[Dict]:
    """完整解析：返回有序行列表（context + cmd），保留所有原始行。

    context 行：{"type": "context", "text": raw_line}
    cmd 行：{"type": "cmd", ...parse_guc_script 的字段...}
    """
    doc: List[Dict] = []
    current_group = ""
    for raw in text.splitlines():
        fm = _FUNC_RE.match(raw.strip())
        if fm:
            current_group = fm.group(1)
            doc.append({"type": "context", "text": raw})
            continue
        cm = _CMD_RE.match(raw)
        if cm:
            indent, tool, prefix, flag, value_full = cm.groups()
            if flag == "h":
                doc.append({"type": "cmd", "group": current_group,
                            "indent": indent, "tool": tool,
                            "prefix": prefix.strip(), "flag": "h",
                            "key": "pg_hba", "sep": "", "value": value_full,
                            "is_hba": True})
            else:
                kv = _KV_RE.match(value_full)
                if kv:
                    key, sep, value = kv.groups()
                else:
                    key, sep, value = value_full, "", ""
                doc.append({"type": "cmd", "group": current_group,
                            "indent": indent, "tool": tool,
                            "prefix": prefix.strip(), "flag": "c",
                            "key": key, "sep": sep, "value": value,
                            "is_hba": False})
        else:
            doc.append({"type": "context", "text": raw})
    return doc


def render_full_script(doc: List[Dict]) -> str:
    """把 parse_script_full 的结果还原为完整脚本文本（含尾换行）。"""
    lines = []
    for ln in doc:
        if ln["type"] == "context":
            lines.append(ln["text"])
        else:
            if ln["flag"] == "h":
                value_part = ln["value"]
            else:
                value_part = "{key}{sep}{value}".format(
                    key=ln["key"], sep=ln["sep"], value=ln["value"])
            lines.append('{indent}{tool} set {prefix} -{flag} "{value}"'.format(
                indent=ln["indent"], tool=ln["tool"], prefix=ln["prefix"],
                flag=ln["flag"], value=value_part))
    return "\n".join(lines) + "\n"
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_guc_parser.py -v`
Expected: 8 passed（含 4 脚本往返一致）

- [ ] **Step 5: Commit**

```bash
git add utils/guc_parser.py tests/test_guc_parser.py
git commit -m "feat(guc-editor): parse/render full script with roundtrip consistency"
```

---

## Task 4: web 后端 GET /api/guc-editor

**Files:**
- Modify: `web_app.py`（在 `/api/guc-scripts` 路由后加）
- Test: `tests/test_guc_editor_api.py`

- [ ] **Step 1: 写失败测试**

创建 `tests/test_guc_editor_api.py`:
```python
# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import web_app
from web_app import app


def test_get_guc_editor_returns_groups():
    client = app.test_client()
    resp = client.get("/api/guc-editor?script=config/vb_guc_conf.sh")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["base"] == "config/vb_guc_conf.sh"
    groups = data["groups"]
    names = [g["name"] for g in groups]
    assert "SecureAccess" in names and "WAL" in names
    # session_timeout 在 SecureAccess
    sa = next(g for g in groups if g["name"] == "SecureAccess")
    keys = [it["key"] for it in sa["items"]]
    assert "session_timeout" in keys


def test_get_guc_editor_rejects_path_traversal():
    client = app.test_client()
    resp = client.get("/api/guc-editor?script=../../etc/passwd")
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_guc_editor_api.py -v`
Expected: FAIL（404，路由不存在）

- [ ] **Step 3: 写实现**

在 `web_app.py` 的 `api_guc_scripts` 函数后追加:
```python
from utils.guc_parser import parse_script_full


@app.route("/api/guc-editor")
def api_guc_editor_get():
    script = request.args.get("script", "").strip()
    # 路径校验：必须 config/*.sh，防穿越
    if not script or ".." in script or not script.startswith("config/") or not script.endswith(".sh"):
        return jsonify({"ok": False, "message": "非法脚本路径"}), 400
    abs_path = BASE_DIR / script
    if not abs_path.exists():
        return jsonify({"ok": False, "message": "脚本不存在: {}".format(script)}), 404
    text = abs_path.read_text(encoding="utf-8")
    doc = parse_script_full(text)
    # 按 group 聚合 cmd 行
    groups_map = {}
    order = []
    for ln in doc:
        if ln["type"] != "cmd":
            continue
        g = ln["group"] or "未分组"
        if g not in groups_map:
            groups_map[g] = []
            order.append(g)
        groups_map[g].append({
            "key": ln["key"], "value": ln["value"], "is_hba": ln["is_hba"],
        })
    groups = [{"name": g, "items": groups_map[g]} for g in order]
    return jsonify({"ok": True, "base": script, "groups": groups})
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_guc_editor_api.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add web_app.py tests/test_guc_editor_api.py
git commit -m "feat(guc-editor): GET /api/guc-editor returns grouped params"
```

---

## Task 5: web 后端 POST /api/guc-editor/save

**Files:**
- Modify: `web_app.py`
- Test: `tests/test_guc_editor_api.py`

- [ ] **Step 1: 写失败测试**

追加到 `tests/test_guc_editor_api.py`:
```python
def test_save_new_script(tmp_path, monkeypatch):
    # 重定向 BASE_DIR 到临时目录，避免污染真 config/
    monkeypatch.setattr(web_app, "BASE_DIR", tmp_path)
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "vb_guc_conf.sh").write_text(
        'function SecureAccess(){\n'
        '    vb_guc set -I all -N all -c "session_timeout=0"\n'
        '}\n', encoding="utf-8")

    client = app.test_client()
    resp = client.post("/api/guc-editor/save", json={
        "base_script": "config/vb_guc_conf.sh",
        "new_name": "clientA",
        "items": [
            {"key": "session_timeout", "value": "60", "is_hba": False},
        ],
    })
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["script_path"] == "config/vb_guc_conf_clientA.sh"
    new_text = (tmp_path / "config" / "vb_guc_conf_clientA.sh").read_text("utf-8")
    assert 'session_timeout=60' in new_text
    assert 'session_timeout=0' not in new_text


def test_save_rejects_bad_name():
    client = app.test_client()
    resp = client.post("/api/guc-editor/save", json={
        "base_script": "config/vb_guc_conf.sh",
        "new_name": "../evil",
        "items": [],
    })
    assert resp.status_code == 400
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_guc_editor_api.py::test_save_new_script -v`
Expected: FAIL（404，路由不存在）

- [ ] **Step 3: 写实现**

在 `web_app.py` 的 `api_guc_editor_get` 后追加（策略：读 base 脚本 parse_full，按 items 的 key 覆盖 value，render_full_script 写新文件）:
```python
import re

_NAME_RE = re.compile(r"^[a-zA-Z0-9_]+$")


@app.route("/api/guc-editor/save", methods=["POST"])
def api_guc_editor_save():
    payload = request.get_json(silent=True) or {}
    base_script = (payload.get("base_script") or "").strip()
    new_name = (payload.get("new_name") or "").strip()
    items = payload.get("items") or []

    if (not base_script or ".." in base_script
            or not base_script.startswith("config/")
            or not base_script.endswith(".sh")):
        return jsonify({"ok": False, "message": "非法基础脚本路径"}), 400
    if not _NAME_RE.match(new_name):
        return jsonify({"ok": False, "message": "新脚本名只能含字母数字下划线"}), 400

    base_abs = BASE_DIR / base_script
    if not base_abs.exists():
        return jsonify({"ok": False, "message": "基础脚本不存在"}), 404

    doc = parse_script_full(base_abs.read_text(encoding="utf-8"))
    # 用 items 覆盖（按 key 匹配；pg_hba 用 is_hba 标识）
    overrides = {}
    for it in items:
        if it.get("is_hba"):
            overrides[("__hba__", "pg_hba")] = it.get("value", "")
        else:
            overrides[("__kv__", it["key"])] = it.get("value", "")
    for ln in doc:
        if ln["type"] != "cmd":
            continue
        if ln["is_hba"]:
            new_val = overrides.get(("__hba__", "pg_hba"))
            if new_val is not None:
                ln["value"] = new_val
        else:
            new_val = overrides.get(("__kv__", ln["key"]))
            if new_val is not None:
                ln["value"] = new_val

    new_rel = "config/vb_guc_conf_{}.sh".format(new_name)
    new_abs = BASE_DIR / new_rel
    if new_abs.exists():
        return jsonify({"ok": False, "message": "脚本已存在: {}".format(new_rel)}), 409
    new_abs.write_text(render_full_script(doc), encoding="utf-8")
    return jsonify({"ok": True, "script_path": new_rel})
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_guc_editor_api.py -v`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add web_app.py tests/test_guc_editor_api.py
git commit -m "feat(guc-editor): POST /api/guc-editor/save generates new script"
```

---

## Task 6: /guc-editor 页面路由 + guc_editor.html

**Files:**
- Modify: `web_app.py`（加页面路由）
- Create: `templates/guc_editor.html`

- [ ] **Step 1: 写失败测试**

追加到 `tests/test_guc_editor_api.py`:
```python
def test_guc_editor_page_renders():
    client = app.test_client()
    resp = client.get("/guc-editor?script=config/vb_guc_conf.sh")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "标准化参数编辑" in html
    assert "guc-editor-app" in html  # 容器 hook
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_guc_editor_api.py::test_guc_editor_page_renders -v`
Expected: FAIL（404）

- [ ] **Step 3: 写路由**

在 `web_app.py` 加（参考 `/` index 路由模式）:
```python
@app.route("/guc-editor")
def guc_editor_page():
    script = request.args.get("script", "config/vb_guc_conf.sh").strip()
    return render_template("guc_editor.html", base_script=script)
```

- [ ] **Step 4: 写模板**

创建 `templates/guc_editor.html`（独立页面，参考 logs.html 结构，引用 tailwind.css + webui.css）:
```html
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>标准化参数编辑</title>
  <link rel="stylesheet" href="{{ url_for('static', filename='tailwind.css') }}">
  <link rel="stylesheet" href="{{ url_for('static', filename='webui.css') }}">
</head>
<body class="bg-page text-ink antialiased">
  <main class="mx-auto w-[min(1280px,calc(100vw-40px))] py-6 pb-12">
    <header class="topbar mb-5 flex items-center gap-3">
      <h1 class="text-xl font-bold">标准化参数编辑</h1>
      <span class="text-muted text-sm">基础脚本: <code id="baseScript">{{ base_script }}</code></span>
      <a class="ghost link-button ml-auto" href="/">返回配置</a>
    </header>

    <section class="mb-4 flex items-center gap-2">
      <label class="text-sm">新脚本名:
        <input id="newName" placeholder="clientA" class="border px-2 py-1 rounded">
      </label>
      <button id="resetBtn" class="ghost link-button">恢复默认</button>
      <button id="saveBtn" class="primary button">保存</button>
      <span id="msg" class="text-sm text-muted"></span>
    </section>

    <section id="guc-editor-app" class="space-y-4">
      <p class="text-muted">加载中...</p>
    </section>
  </main>

  <script>
    const BASE = new URLSearchParams(location.search).get('script') || 'config/vb_guc_conf.sh';
    document.getElementById('baseScript').textContent = BASE;
    let original = null;

    async function load() {
      const r = await fetch('/api/guc-editor?script=' + encodeURIComponent(BASE));
      const data = await r.json();
      if (!data.ok) { document.querySelector('#guc-editor-app').textContent = '加载失败: ' + (data.message||''); return; }
      original = JSON.parse(JSON.stringify(data.groups));
      render(data.groups);
    }
    function render(groups) {
      const app = document.getElementById('guc-editor-app');
      app.innerHTML = '';
      for (const g of groups) {
        const card = document.createElement('div');
        card.className = 'rounded-lg border border-line bg-white p-4';
        const items = g.items.map((it, i) => `
          <label class="flex items-center gap-2 py-1 text-sm">
            <span class="w-72 font-mono">${it.key}${it.is_hba ? ' (pg_hba)' : ''}</span>
            <input class="border px-2 py-1 rounded flex-1 font-mono" data-g="${g.name}" data-i="${i}" value="${(it.value||'').replace(/"/g,'&quot;')}">
          </label>`).join('');
        card.innerHTML = `<h3 class="font-bold mb-2">${g.name} <span class="text-muted text-xs">(${g.items.length})</span></h3>${items}`;
        app.appendChild(card);
      }
    }
    function collect() {
      const inputs = document.querySelectorAll('#guc-editor-app input');
      // 重新对齐：从 original 取 is_hba，按 group/i 顺序覆盖 value
      const out = [];
      const byGroup = {};
      for (const g of original) byGroup[g.name] = g.items;
      for (const inp of inputs) {
        const g = inp.dataset.g, i = parseInt(inp.dataset.i);
        const it = byGroup[g][i];
        out.push({key: it.key, value: inp.value, is_hba: !!it.is_hba});
      }
      return out;
    }
    document.getElementById('saveBtn').onclick = async () => {
      const name = document.getElementById('newName').value.trim();
      if (!/^[a-zA-Z0-9_]+$/.test(name)) { document.getElementById('msg').textContent = '脚本名只能字母数字下划线'; return; }
      const r = await fetch('/api/guc-editor/save', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({base_script: BASE, new_name: name, items: collect()})
      });
      const data = await r.json();
      document.getElementById('msg').textContent = data.ok
        ? '已保存: ' + data.script_path + '（回到主页面下拉可选）'
        : '失败: ' + (data.message || '');
    };
    document.getElementById('resetBtn').onclick = () => { if (original) render(original); };
    load();
  </script>
</body>
</html>
```

- [ ] **Step 5: 跑测试确认通过**

Run: `pytest tests/test_guc_editor_api.py::test_guc_editor_page_renders -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add web_app.py templates/guc_editor.html tests/test_guc_editor_api.py
git commit -m "feat(guc-editor): /guc-editor page with grouped editable table"
```

---

## Task 7: index.html gucConf 下拉旁加"编辑参数"按钮

**Files:**
- Modify: `templates/index.html:109-111`（标准化参数脚本 label 区）

- [ ] **Step 1: 写失败测试**

追加到 `tests/test_webui_template.py`:
```python
def test_index_has_guc_editor_button():
    response = app.test_client().get("/")
    html = response.data.decode("utf-8")
    assert 'href="/guc-editor' in html or 'id="gucEditorBtn"' in html
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_webui_template.py::test_index_has_guc_editor_button -v`
Expected: FAIL（按钮不存在）

- [ ] **Step 3: 加按钮**

修改 `templates/index.html`（标准化参数脚本 label，约 109-115 行）。在 `<select name="gucConf">` 的 `</select>` 之后加一个"编辑参数"链接，指向 `/guc-editor?script=<当前选定的>`。示意：
```html
<label>标准化参数脚本
  <select name="gucConf" id="gucConf">
    <option value="{{ base_config.get('GUC_CONF', 'config/vb_guc_conf.sh') }}">{{ base_config.get('GUC_CONF', 'config/vb_guc_conf.sh').replace('config/', '', 1) }}</option>
    <!-- 其它选项由 webui.js 从 /api/guc-scripts 动态填充 -->
  </select>
</label>
<a id="gucEditorBtn" class="ghost link-button text-sm"
   href="/guc-editor?script=config/vb_guc_conf.sh">编辑参数</a>
```

并在 `static/webui.js` 的 gucConf 初始化处（让按钮 href 跟随下拉选择）：找到填充 gucConf 选项的逻辑（靠近 `/api/guc-scripts` 调用处），加：
```javascript
// 按钮跟随下拉选择
const gucConfSel = document.getElementById('gucConf');
const gucEditorBtn = document.getElementById('gucEditorBtn');
if (gucConfSel && gucEditorBtn) {
  const sync = () => { gucEditorBtn.href = '/guc-editor?script=' + encodeURIComponent(gucConfSel.value); };
  gucConfSel.addEventListener('change', sync); sync();
}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_webui_template.py::test_index_has_guc_editor_button -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add templates/index.html static/webui.js tests/test_webui_template.py
git commit -m "feat(guc-editor): add 编辑参数 button next to gucConf select"
```

---

## Task 8: 端到端验证

**Files:** 无新代码，手动 + 集成测试

- [ ] **Step 1: 全套测试**

Run: `pytest tests/ -v`
Expected: 全 pass（原有测试 + 新增 guc_parser/guc_editor_api/webui_template）

- [ ] **Step 2: 手动 web 验证**

启动 `py -3 web_app.py`，浏览器：
1. 打开主页 → gucConf 下拉旁点"编辑参数" → 跳到 /guc-editor，看到 7 组参数（当前值预填）
2. 改 `session_timeout=0` → `60`，新脚本名填 `testE2E` → 保存 → 提示"已保存 config/vb_guc_conf_testE2E.sh"
3. 回主页 → gucConf 下拉出现 `vb_guc_conf_testE2E.sh`（由 /api/guc-scripts glob 发现）→ 选中
4. 清理：删除 `config/vb_guc_conf_testE2E.sh`

- [ ] **Step 3: 安装集成验证（只跑装后）**

参考已验证的只跑装后方式（skip 前面阶段），用 `gucConf=config/vb_guc_conf_testE2E.sh` 触发 configure_database_params：
- 预期：安装日志 `[vb_guc_conf]` 输出含 `session_timeout=60`（新值生效）

- [ ] **Step 4: Commit（若有清理）**

```bash
git add -A
git commit -m "test(guc-editor): e2e verified"
```

---

## Self-Review（写完计划后自检）

**1. Spec 覆盖：**
- 另存为新脚本 → Task 5（POST save 生成新 .sh）✓
- 独立整页 /guc-editor → Task 6 ✓
- 只参数名+值 → Task 6 模板（key 只读 + value 可编辑）✓
- pg_hba 一起编辑 → Task 1/4（is_hba 标识，UI 显示 pg_hba 行）✓
- 值校验依赖安装时报错 → 无前端值校验，Task 8 Step3 验证 vb_guc 报错传导 ✓
- 安装侧零改动 → 未动 post_install.py/configure_database_params ✓
- 解析器往返一致 → Task 3（4 脚本往返测试）✓
- 安全（路径穿越/名称白名单）→ Task 4/5（校验）+ Task 5 测试 ✓

**2. 占位符扫描：** 无 TBD/TODO；每步含完整代码或确切命令 ✓

**3. 类型一致性：** `parse_guc_script` 返回扁平 list（仅 cmd），`parse_script_full` 返回行流（context+cmd）—— 两者职责不同，命名区分清晰；dict 字段（group/indent/tool/prefix/flag/key/sep/value/is_hba）在 Task1/2/3/5 一致；API 字段（base/groups/items/key/value/is_hba）在 Task4/5/6 一致 ✓

**4. 一处需实现时注意：** Task 7 的 webui.js 修改需先定位 gucConf 下拉填充逻辑的实际行号（探索未精确定位），实现时 grep `/api/guc-scripts` 在 webui.js 的调用处，就近加按钮同步代码。

---

## Execution Handoff

计划已保存到 `docs/plans/2026-07-03-guc-editor.md`。两种执行方式：

**1. Subagent-Driven（推荐）** — 每个 Task 派一个全新 subagent 实现，任务间我来 review，迭代快、质量高

**2. Inline Execution** — 在当前会话用 executing-plans 批量执行，带检查点 review

哪种？
