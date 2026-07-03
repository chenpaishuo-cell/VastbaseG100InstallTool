# 多网卡/多端口完整支持 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让工具支持多网卡/NAT 场景下"操作员 SSH（外网）"和"VastBase 节点间 SSH（内网）"用不同的 IP + 端口，修复 BUG-4 Bug-A~E。

**Architecture:** 方案 A（最小改动）。配置层加 SSH_PORTS 列表 + SSH_INTERNAL_PORT（默认=外部端口）；XML 层 sshIp1 改用内网 IP、sshPort 用内网端口且所有节点都设；连接层 _connect_node/connect_node 支持每节点端口。单网卡不受影响。

**Tech Stack:** Python 3 / Flask / 原生 JS / paramiko

**开发目录**：`D:\项目\VB安装工具\Projects\auto-install-python-2.0`

---

## File Structure

**修改**：
- `web_app.py` — SSH_PORTS 列表 + SSH_INTERNAL_PORT 配置
- `templates/index.html` — 多网卡区加"内部 SSH 端口"字段
- `static/webui.js` — 内部 SSH 端口字段交互（多网卡时显示）
- `utils/xml_generator.py` — sshIp1=内网IP + sshPort=内网端口 + 所有节点
- `stages/install.py` — _connect_node IP+端口 + configure_hostname 传端口
- `main.py` — connect_node 用端口列表

**新增**：
- `tests/test_multinic.py` — 多网卡/多端口单元测试

---

## Task 1: web_app.py 配置层 — SSH_PORTS 列表 + SSH_INTERNAL_PORT

**Files:**
- Modify: `web_app.py:246-248`（config.update 块）
- Modify: `web_app.py:347`（run_install_job 的 port 读取）
- Test: `tests/test_multinic.py`

- [ ] **Step 1: 写失败测试**

创建 `tests/test_multinic.py`：
```python
import sys, os, importlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_ssh_ports_list_in_config():
    """web_app build_runtime_config 产出 SSH_PORTS 列表"""
    import web_app
    importlib.reload(web_app)
    # 模拟表单提交（多网卡，两台不同端口）
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install", method="POST",
        data={
            "mode": "2cm2dn",
            "machines": json.dumps([
                {"ip": "10.0.0.1", "port": "42322", "rootPassword": "x", "hostname": "n1", "changeHostname": True, "multiNic": True, "serviceIp": "wan1", "internalIp": "10.0.0.1"},
                {"ip": "10.0.0.2", "port": "42422", "rootPassword": "x", "hostname": "n2", "changeHostname": True, "multiNic": True, "serviceIp": "wan2", "internalIp": "10.0.0.2"},
            ]),
            "username": "vastbase", "dbPassword": "P", "compatibility": "PostgreSQL",
            "dataDir": "/data", "internalSshPort": "4422",
        },
    ):
        config = web_app.build_runtime_config(save_uploads=False)
        assert config["SSH_PORTS"] == ["42322", "42422"], "SSH_PORTS 应为端口列表"
        assert config["SSH_INTERNAL_PORT"] == "4422", "SSH_INTERNAL_PORT 应读取表单"


def test_ssh_internal_port_defaults_to_external():
    """不填内部SSH端口时，默认=外部端口"""
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install", method="POST",
        data={
            "mode": "1dn",
            "machines": json.dumps([
                {"ip": "10.0.0.1", "port": "22", "rootPassword": "x", "hostname": "n1", "changeHostname": True, "multiNic": False},
            ]),
            "username": "vastbase", "dbPassword": "P", "compatibility": "PostgreSQL",
            "dataDir": "/data",
        },
    ):
        config = web_app.build_runtime_config(save_uploads=False)
        assert config["SSH_PORTS"] == ["22"], "SSH_PORTS 应为列表"
        assert config["SSH_INTERNAL_PORT"] == "22", "不填内部端口时默认=外部端口"


import json
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_multinic.py -v`
Expected: FAIL（`SSH_PORTS` 不存在 / KeyError）

- [ ] **Step 3: 改 web_app.py config.update 块**

把 `web_app.py` 第 246-248 行：
```python
            "SSH_PORT": first_non_empty(ports),
            "SSH_IP_LIST": ssh_ip_list,
            "DATA_LISTEN_IPS": data_listen_ips,
```
改为：
```python
            "SSH_PORT": first_non_empty(ports),
            "SSH_PORTS": ports,
            "SSH_INTERNAL_PORT": request.form.get("internalSshPort", "").strip() or first_non_empty(ports),
            "SSH_IP_LIST": ssh_ip_list,
            "DATA_LISTEN_IPS": data_listen_ips,
```

- [ ] **Step 4: 改 web_app.py run_install_job 端口读取**

把 `web_app.py` 第 347 行：
```python
        port = int(config.get("SSH_PORT") or 22)
```
改为：
```python
        port = int(config.get("SSH_PORT") or 22)
        ssh_ports = config.get("SSH_PORTS", [])
```

（`ssh_ports` 供后续传给 main.py，main.py 从 config.json 读，不需改 run_install_job 命令）

- [ ] **Step 5: 运行测试确认通过**

Run: `python -m pytest tests/test_multinic.py -v`
Expected: PASS（2 个测试）

- [ ] **Step 6: Commit**

```bash
cd "D:\项目\VB安装工具\Projects\auto-install-python-2.0"
git add web_app.py tests/test_multinic.py
git commit -m "feat(2.0): web_app配置层加SSH_PORTS列表+SSH_INTERNAL_PORT(默认=外部)"
```

---

## Task 2: xml_generator.py — sshIp1=内网IP + sshPort=内网端口 + 所有节点

**Files:**
- Modify: `utils/xml_generator.py:83`（ssh_port 来源）
- Modify: `utils/xml_generator.py:87-91`（多网卡 sshIp 来源）
- Modify: `utils/xml_generator.py:118-119`（primary sshIp1）
- Modify: `utils/xml_generator.py:122-124`（primary sshPort 移出 cm_count）
- Modify: `utils/xml_generator.py:158-162`（standby sshIp1 + sshPort）
- Test: `tests/test_multinic.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_multinic.py` 末尾追加：
```python
def test_xml_multinic_uses_internal_ip_and_port():
    """多网卡XML：sshIp1=内网IP（不是serviceIp外网）、sshPort=内网端口、所有节点都有sshPort"""
    import web_app
    importlib.reload(web_app)
    from utils.xml_generator import generate_xml
    config = {
        "CLUSTER_IP": ["wan1.example", "wan2.example"],
        "NODE_NAMES": ["n1", "n2"],
        "MODE": "2cm2dn",
        "DATA_DIR": "/data",
        "HOME_SITE": "/home/vastbase/vasthome",
        "TOOL_SITE": "/home/vastbase/tool",
        "BACKUP_DIR": "/backup",
        "HAS_SITE": "/home/vastbase/has",
        "SSH_IP_LIST": ["wan1.example", "wan2.example"],
        "DATA_LISTEN_IPS": ["10.0.0.1", "10.0.0.2"],
        "SSH_PORT": "42322",
        "SSH_INTERNAL_PORT": "4422",
    }
    xml = generate_xml(config, "2cm2dn")
    # sshIp1 应为内网IP（10.0.0.1），不是外网（wan1.example）
    assert "10.0.0.1" in xml, "sshIp1 应含内网IP"
    assert 'sshIp1" value="wan1' not in xml, "sshIp1 不应用外网映射地址"
    # sshPort 应为内网端口 4422，不是外网 42322
    assert 'sshPort" value="4422"' in xml, "sshPort 应为内网端口"
    assert 'sshPort" value="42322"' not in xml, "sshPort 不应用外网端口"
    # 所有节点都应有 sshPort（不只 CM）
    assert xml.count('sshPort') >= 2, "至少2个节点都应有sshPort"


def test_xml_single_nic_unchanged():
    """单网卡XML：不设sshIp1/sshPort（行为不变）"""
    from utils.xml_generator import generate_xml
    config = {
        "CLUSTER_IP": ["192.168.1.1"],
        "NODE_NAMES": ["n1"],
        "MODE": "1dn",
        "DATA_DIR": "/data",
        "HOME_SITE": "/home/vastbase/vasthome",
        "TOOL_SITE": "/home/vastbase/tool",
        "BACKUP_DIR": "/backup",
        "HAS_SITE": "/home/vastbase/has",
    }
    xml = generate_xml(config, "1dn")
    assert "sshIp1" not in xml, "单网卡不应有sshIp1"
    assert "sshPort" not in xml, "单网卡不应有sshPort（无CM节点时）"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_multinic.py::test_xml_multinic_uses_internal_ip_and_port -v`
Expected: FAIL（当前 sshIp1=serviceIp 外网、sshPort=SSH_PORT 外网端口）

- [ ] **Step 3: 改 ssh_port 来源（行 83）**

把 `utils/xml_generator.py` 第 83 行：
```python
    ssh_port = config.get('SSH_PORT', '')
```
改为：
```python
    ssh_port = config.get('SSH_INTERNAL_PORT', '') or config.get('SSH_PORT', '')
```

- [ ] **Step 4: 改 ssh_ips 来源（行 87-91）**

把第 87-91 行：
```python
    # 多网卡：backIp 用 internalIp，sshIp 用 serviceIp
    # 单网卡：backIp 用 CLUSTER_IP，不设 sshIp
    multi_nic = bool(ssh_ip_list)
    back_ips = data_listen_ips[:node_count] if multi_nic else ips[:node_count]
    ssh_ips = ssh_ip_list[:node_count] if multi_nic else []
```
改为：
```python
    # 多网卡：backIp 和 sshIp 都用 internalIp（内网IP），节点间SSH走内网
    # 单网卡：backIp 用 CLUSTER_IP，不设 sshIp
    multi_nic = bool(ssh_ip_list)
    back_ips = data_listen_ips[:node_count] if multi_nic else ips[:node_count]
    ssh_ips = back_ips[:node_count] if multi_nic else []
```

（`ssh_ips` 从 `ssh_ip_list`（外网）改为 `back_ips`（内网）。`ssh_ip_list` 仍保留用于判断 `multi_nic`）

- [ ] **Step 5: 改 primary sshPort 移出 cm_count（行 118-124）**

把第 118-124 行：
```python
    if ssh_ips:
        _param(primary, 'sshIp1', ssh_ips[0])

    # CM 主
    if cm_count > 0:
        if ssh_port:
            _param(primary, 'sshPort', ssh_port)
```
改为：
```python
    if ssh_ips:
        _param(primary, 'sshIp1', ssh_ips[0])
        if ssh_port:
            _param(primary, 'sshPort', ssh_port)

    # CM 主
    if cm_count > 0:
```

（sshPort 移到 `if ssh_ips:` 块内，所有多网卡 primary 节点都设，不再只在 CM 块）

- [ ] **Step 6: 改 standby sshPort 移出 cm_count（行 158-162）**

把第 158-162 行：
```python
        if ssh_ips:
            _param(standby, 'sshIp1', ssh_ips[i])
        if i < cm_count:
            if ssh_port:
                _param(standby, 'sshPort', ssh_port)
```
改为：
```python
        if ssh_ips:
            _param(standby, 'sshIp1', ssh_ips[i])
            if ssh_port:
                _param(standby, 'sshPort', ssh_port)
        if i < cm_count:
```

（sshPort 移到 `if ssh_ips:` 块内，所有多网卡 standby 节点都设）

- [ ] **Step 7: 运行测试确认通过**

Run: `python -m pytest tests/test_multinic.py -v`
Expected: PASS（4 个测试全过）

- [ ] **Step 8: Commit**

```bash
git add utils/xml_generator.py tests/test_multinic.py
git commit -m "fix(2.0): XML多网卡修复——sshIp1=内网IP/sshPort=内网端口/所有节点都设"
```

---

## Task 3: install.py _connect_node — IP+端口判断 + 各节点端口

**Files:**
- Modify: `stages/install.py:80-103`（_connect_node 方法）
- Modify: `stages/install.py:130-131`（configure_hostname 循环传端口）
- Test: `tests/test_multinic.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_multinic.py` 末尾追加：
```python
def test_connect_node_uses_per_node_port():
    """_connect_node 用各节点端口，同IP不同端口不误判为主连接"""
    import web_app
    importlib.reload(web_app)
    from stages.install import Installer
    from core.ssh_executor import SSHExecutor

    # 模拟主连接 host=wan.example port=42322
    main_ssh = SSHExecutor.__new__(SSHExecutor)
    main_ssh.host = "wan.example"
    main_ssh.port = 42322
    main_ssh.username = "root"
    main_ssh.password = "pw"

    inst = Installer.__new__(Installer)
    inst.ssh = main_ssh
    inst.config = {"ROOT_PASSWORD": "pw", "CLUSTER_IP": ["wan.example", "wan.example"]}

    # 同IP但不同端口 → 不应返回主连接（应创建新连接）
    result = inst._connect_node("wan.example", port=42422)
    # _connect_node 会尝试SSH连接42422，连不上返回None。关键是不能返回main_ssh
    assert result is not main_ssh, "同IP不同端口不应返回主连接"


def test_connect_node_same_ip_same_port_returns_main():
    """同IP同端口 → 返回主连接（复用）"""
    from stages.install import Installer
    from core.ssh_executor import SSHExecutor

    main_ssh = SSHExecutor.__new__(SSHExecutor)
    main_ssh.host = "192.168.1.1"
    main_ssh.port = 22
    main_ssh.username = "root"
    main_ssh.password = "pw"

    inst = Installer.__new__(Installer)
    inst.ssh = main_ssh
    inst.config = {"ROOT_PASSWORD": "pw"}

    result = inst._connect_node("192.168.1.1", port=22)
    assert result is main_ssh, "同IP同端口应返回主连接"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_multinic.py::test_connect_node_uses_per_node_port -v`
Expected: FAIL（当前 `_connect_node` 只判 IP，同IP返回主连接）

- [ ] **Step 3: 改 _connect_node（行 80-103）**

把 `stages/install.py` 第 80-103 行整个 `_connect_node` 方法替换为：
```python
    def _connect_node(self, ip, port=None):
        """获取到指定节点的 SSH 连接（复用主连接或创建临时连接）。

        支持同 IP 不同端口场景（NAT/端口映射）：IP+端口都匹配才复用主连接。
        """
        node_port = port if port is not None else self.ssh.port
        if ip == self.ssh.host and node_port == self.ssh.port:
            return self.ssh
        # ROOT_PASSWORD 为 list 时按 CLUSTER_IP 索引取对应密码
        password = self.ssh.password
        root_pw = self.config.get('ROOT_PASSWORD', '')
        if isinstance(root_pw, list):
            cluster_ips = self.config.get('CLUSTER_IP', [])
            try:
                idx = cluster_ips.index(ip)
                password = root_pw[idx]
            except (ValueError, IndexError):
                pass
        ssh = SSHExecutor(
            host=ip,
            port=node_port,
            username=self.ssh.username,
            password=password
        )
        if not ssh.connect():
            self.logger.error(f"SSH 连接失败: {ip}:{node_port}")
            return None
        return ssh
```

- [ ] **Step 4: 改 configure_hostname 循环传端口（行 129-131）**

把 `stages/install.py` 第 129-131 行：
```python
        hostnames = []
        for i, ip in enumerate(cluster_ips):
            ssh = self._connect_node(ip)
```
改为：
```python
        hostnames = []
        ssh_ports = self.config.get('SSH_PORTS', [])
        for i, ip in enumerate(cluster_ips):
            node_port = int(ssh_ports[i]) if i < len(ssh_ports) else None
            ssh = self._connect_node(ip, port=node_port)
```

- [ ] **Step 5: 运行测试确认通过**

Run: `python -m pytest tests/test_multinic.py -v`
Expected: PASS（6 个测试全过）

- [ ] **Step 6: Commit**

```bash
git add stages/install.py tests/test_multinic.py
git commit -m "fix(2.0): _connect_node支持IP+端口判断+各节点端口(configure_hostname传端口)"
```

---

## Task 4: main.py connect_node — 用端口列表

**Files:**
- Modify: `main.py:241-261`（connect_node 函数）
- Test: `tests/test_multinic.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_multinic.py` 末尾追加：
```python
def test_main_connect_node_reads_ssh_ports():
    """main.py connect_node 从 config SSH_PORTS 读各节点端口"""
    # 间接验证：config 含 SSH_PORTS 时，connect_node 用各端口
    # 直接测试 connect_node 闭包较难，改为验证 config 传递
    import web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    with web_app.app.test_request_context(
        "/api/install", method="POST",
        data={
            "mode": "2cm2dn",
            "machines": json.dumps([
                {"ip": "10.0.0.1", "port": "42322", "rootPassword": "x", "hostname": "n1", "changeHostname": True, "multiNic": True, "serviceIp": "wan1", "internalIp": "10.0.0.1"},
                {"ip": "10.0.0.2", "port": "42422", "rootPassword": "x", "hostname": "n2", "changeHostname": True, "multiNic": True, "serviceIp": "wan2", "internalIp": "10.0.0.2"},
            ]),
            "username": "vastbase", "dbPassword": "P", "compatibility": "PostgreSQL",
            "dataDir": "/data",
        },
    ):
        config = web_app.build_runtime_config(save_uploads=False)
        # config 传给 main.py（JSON），main.py 从 SSH_PORTS 读端口
        assert "SSH_PORTS" in config
        assert config["SSH_PORTS"] == ["42322", "42422"]
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/test_multinic.py::test_main_connect_node_reads_ssh_ports -v`
Expected: 可能 PASS（Task1 已加 SSH_PORTS）。如果是，跳到 Step 3。

- [ ] **Step 3: 改 main.py connect_node（行 241-261）**

把 `main.py` 第 241-261 行整个 `connect_node` 函数替换为：
```python
        def connect_node(ip):
            """创建到指定节点的 SSH 连接，复用主连接"""
            ssh_ports = config.get('SSH_PORTS', [])
            try:
                idx = cluster_ips.index(ip)
                node_port = int(ssh_ports[idx]) if idx < len(ssh_ports) else args.port
            except ValueError:
                node_port = args.port
            if ip == ssh.host and node_port == args.port:
                return ssh
            # ROOT_PASSWORD 为 list 时按 CLUSTER_IP 索引取对应密码
            node_password = ssh_password
            if isinstance(root_pw, list):
                try:
                    idx = cluster_ips.index(ip)
                    node_password = root_pw[idx]
                except (ValueError, IndexError):
                    pass
            node_ssh = SSHExecutor(
                host=ip, port=node_port,
                username=args.user, password=node_password
            )
            if not node_ssh.connect():
                logger.error(f"SSH 连接失败: {ip}:{node_port}")
                tool_logger.error(f"节点 SSH 连接失败（工具层）：{ip}:{node_port} user={args.user}")
                return None
            return node_ssh
```

- [ ] **Step 4: 运行全测试确认通过**

Run: `python -m pytest tests -v`
Expected: PASS（全部，含原有 30+ 新增 7）

- [ ] **Step 5: Commit**

```bash
git add main.py tests/test_multinic.py
git commit -m "fix(2.0): main.py connect_node支持每节点端口(SSH_PORTS列表)"
```

---

## Task 5: WebUI — 多网卡区加"内部SSH端口"字段

**Files:**
- Modify: `templates/index.html`（多网卡配置区加字段）
- Modify: `static/webui.js`（内部SSH端口字段，多网卡勾选时显示）

- [ ] **Step 1: index.html 加字段**

在 `templates/index.html` 中找到多网卡配置区（`multiNic` 相关），在每台机器的内部IP字段后加一个"内部SSH端口"输入框。如果是 per-machine 的字段，放在 `internalIp` 旁边。如果是全局单值，放在多网卡开关附近。

具体位置：找到含 `internalIp` 或 `multiNic` 的模板行，在合适位置加入：
```html
<label class="multi-nic-field hidden"><span>内部SSH端口</span><input type="text" name="internalSshPort" placeholder="不填用外部端口" class="w-20"></label>
```

注意：`internalSshPort` 是全局单值（所有节点相同），放在多网卡区域顶部（非 per-machine）。

- [ ] **Step 2: 验证 HTML 含新字段**

Run: `python web_app.py`（后台），`curl -s http://127.0.0.1:5000/ | findstr internalSshPort`
Expected: 能找到 `internalSshPort`。停止 web_app。

- [ ] **Step 3: webui.js 多网卡勾选时显示字段**

在 `static/webui.js` 中，找到多网卡勾选的处理逻辑（`multiNic` change 事件），确保勾选时显示 `internalSshPort` 字段（同 `serviceIp`/`internalIp` 字段的显隐逻辑）。

如果多网卡字段的显隐是通过 CSS class（如 `multi-nic-field`）统一控制，确保新字段有对应 class。

- [ ] **Step 4: 手动验证**

Run: `python web_app.py`，浏览器开 http://127.0.0.1:5000
Expected: 勾选"多网卡"→ 出现"内部SSH端口"输入框，不填时 placeholder 显示"不填用外部端口"

- [ ] **Step 5: Commit**

```bash
git add templates/index.html static/webui.js
git commit -m "feat(2.0): WebUI多网卡区加'内部SSH端口'字段(不填默认=外部端口)"
```

---

## Task 6: 全测试 + 手动验证

**Files:**
- 无新增，验证现有

- [ ] **Step 1: 全部单元测试通过**

Run: `python -m pytest tests -v`
Expected: 全部 PASS（含原 30 + 新增 7）

- [ ] **Step 2: 手动验证多网卡 XML（不需真实安装）**

用 Python 模拟生成 XML，验证多网卡场景：
```python
import sys; sys.path.insert(0, ".")
from utils.xml_generator import generate_xml
config = {
    "CLUSTER_IP": ["wan.example"], "NODE_NAMES": ["n1"], "MODE": "1dn",
    "DATA_DIR": "/data", "HOME_SITE": "/home/v", "TOOL_SITE": "/home/v/tool",
    "BACKUP_DIR": "/backup", "HAS_SITE": "/home/v/has",
    "SSH_IP_LIST": ["wan.example"], "DATA_LISTEN_IPS": ["10.0.0.1"],
    "SSH_INTERNAL_PORT": "4422",
}
xml = generate_xml(config, "1dn")
print(xml)
assert "10.0.0.1" in xml  # sshIp1=内网IP
assert "4422" in xml       # sshPort=内网端口
print("OK")
```

- [ ] **Step 3: 验证单网卡不受影响**

用 Python 生成单网卡 XML：
```python
config2 = {
    "CLUSTER_IP": ["192.168.1.1"], "NODE_NAMES": ["n1"], "MODE": "1dn",
    "DATA_DIR": "/data", "HOME_SITE": "/home/v", "TOOL_SITE": "/home/v/tool",
    "BACKUP_DIR": "/backup", "HAS_SITE": "/home/v/has",
}
xml2 = generate_xml(config2, "1dn")
assert "sshIp1" not in xml2  # 单网卡不设sshIp1
print("单网卡 OK")
```

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "test(2.0): 多网卡多端口全测试通过+手动验证"
```

---

## Self-Review

**1. Spec coverage:**
- 配置层 SSH_PORTS + SSH_INTERNAL_PORT → Task 1 ✓
- XML sshIp1=内网 + sshPort=内网端口 + 所有节点 → Task 2 ✓
- _connect_node IP+端口 + configure_hostname 传端口 → Task 3 ✓
- main.py connect_node 端口列表 → Task 4 ✓
- WebUI 内部SSH端口字段 → Task 5 ✓
- 兼容单网卡 → Task 2 (test_single_nic) + Task 6 ✓

**2. Placeholder scan:** 无 TBD/TODO，所有步骤含完整代码 ✓

**3. Type consistency:** `SSH_PORTS` / `SSH_INTERNAL_PORT` / `_connect_node(ip, port=None)` / `connect_node(ip)` 跨任务一致 ✓
