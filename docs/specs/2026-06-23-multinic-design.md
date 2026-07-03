# 多网卡/多端口完整支持 — 设计文档

> **版本**：1.0.8 + 2.0（修复 BUG-4 Bug-A~E）
> **日期**：2026-06-23
> **方案**：A（最小改动）

## 背景

多网卡/NAT 场景（如 gzgc.gaochang.win 外网映射），操作员 SSH 和 VastBase 节点间 SSH 用**不同的 IP + 端口**。当前工具不区分两者，导致 5 个 bug（Bug-A~E）。

## 两套 SSH 分离

| 场景 | IP | 端口 |
|---|---|---|
| **操作员 → 目标机** | CLUSTER_IP（外网映射，同 IP 不同端口） | SSH_PORTS（每台不同，如 42322/42422） |
| **VastBase 节点间** | internalIp（内网 IP） | SSH_INTERNAL_PORT（所有节点相同，如 4422，默认=外部端口） |

## 改动详情

### 1. 配置模型（web_app.py + WebUI）

**新增**：
- `SSH_PORTS`：外网端口列表（每台不同），替代 `SSH_PORT`（只取第一个）
- `SSH_INTERNAL_PORT`：内网 SSH 端口（单值），**不填时默认 = 外部端口**

**WebUI**：多网卡配置区加"内部 SSH 端口"字段（可选，不填用外部端口）

**不变**：SSH_IP_LIST（外网IP）、DATA_LISTEN_IPS（内网IP）

**兼容**：不勾多网卡 → SSH_PORTS = [SSH_PORT] 单元素 → 行为同当前

### 2. XML 生成修复（xml_generator.py）

| 参数 | 当前 | 改后 |
|---|---|---|
| `backIp1` | internalIp | internalIp（不变） |
| `sshIp1` | serviceIp（外网） | **internalIp（内网）** |
| `sshPort` | SSH_PORT（外网端口） | **SSH_INTERNAL_PORT（内网端口，默认=外部）** |
| `sshPort` 范围 | 只 CM 节点 | **所有**多网卡节点 |

代码改动：
1. 行 119：`sshIp1` 从 `ssh_ips[0]` → `back_ips[0]`
2. 行 83：`ssh_port` 从 `SSH_PORT` → `SSH_INTERNAL_PORT`（默认=SSH_PORT）
3. 行 123-124 + 161-162：sshPort 移出 `cm_count`，在所有多网卡节点设置

### 3. _connect_node + connect_node 端口支持（install.py + main.py）

**_connect_node**（install.py:80）：
- 新增 `port` 参数
- 判断 IP+端口（不只 IP）
- 用各节点端口创建 SSHExecutor

**configure_hostname**（install.py:130）：
- 循环读 `SSH_PORTS[i]`，传给 `_connect_node`

**main.py connect_node**（行 222）：
- 用 `SSH_PORTS[idx]` 替代 `args.port` 单值

**兼容**：SSH_PORTS 空 → 回退 SSH_PORT 单值

## 影响范围

| 文件 | 改动 |
|---|---|
| web_app.py | SSH_PORTS 列表 + SSH_INTERNAL_PORT |
| templates/index.html | 多网卡区加"内部SSH端口"字段 |
| static/webui.js | 内部SSH端口字段交互 |
| utils/xml_generator.py | sshIp1=内网IP + sshPort=内网端口 + 所有节点 |
| stages/install.py | _connect_node IP+端口 + configure_hostname 传端口 |
| main.py | connect_node 用端口列表 |

## 不在范围

- 单网卡场景完全不受影响（不勾多网卡 → 行为不变）
- 不重构 WebUI 多网卡配置布局（只加 1 个字段）
- 不自动探测内网 IP/端口（用户手填）

## 测试要点

- 多网卡 + 同 IP 不同端口：三台 gzgc.gaochang.win:42322/42422/42522 → _connect_node 连各台 → hostname 各异
- 多网卡 + 内外网端口不同：SSH_PORTS=[42322,42422] + SSH_INTERNAL_PORT=4422 → XML sshPort=4422
- 多网卡 + 内外网端口相同：不填 SSH_INTERNAL_PORT → sshPort 默认=外部端口
- 单网卡（不勾多网卡）：行为不变
