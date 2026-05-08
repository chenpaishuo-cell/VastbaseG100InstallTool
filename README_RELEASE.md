# Vastbase G100 自动化安装工具

## 快速开始

### JSON 配置

编辑 `config/install_config.json`：

```json
{
  "CLUSTER_IP": ["192.168.1.10"],
  "ROOT_PASSWORD": "your_password",
  "USERNAME": "vastbase",
  "DB_PASSWORD": "your_db_password",
  "DB_COMPATIBILITY": "A",
  "PGPORT": "5432",
  "HOME_SITE": "/home/vastbase/vasthome",
  "TOOL_SITE": "/home/vastbase/tool",
  "SOFT_SITE": "/data/soft",
  "DATA_DIR": "/data",
  "PACKAGE_NORMAL": "packages/Vastbase-G100-xxx.tar.gz",
  "PACKAGE_HAS": "packages/HAS-G100-xxx.tar.gz",
  "LICENSE_FILE": "packages/license_file"
}
```

将数据库安装包放入 `packages/` 目录。

### 在线安装（已有 Python 3.6+）

```bash
pip install -r requirements.txt
python main.py --config config/install_config.json --mode 1dn --password your_password
```

### WebUI 模式

```bash
python web_app.py
# 浏览器访问 http://localhost:5000
```

环境变量 `WEBUI_PORT` 可指定端口（默认 5000）。

### 离线部署（无外网环境）

```bash
# 1. 准备离线依赖包（在有网机器执行）
bash download_deps.sh

# 2. 将整个 release 包上传到目标机器
scp release.tar.gz root@target:/opt/

# 3. 解压并安装离线依赖
tar xzf release.tar.gz
bash install.sh
source venv/bin/activate

# 4. 启动安装
python main.py --config config/install_config.json --mode 1dn --password your_password

# 或启动 WebUI
python web_app.py
```

### 安装模式

| 模式 | 说明 |
|------|------|
| `1dn` | 单机 |
| `1cm1dn` | 1 CM + 1 DN |
| `2cm2dn` | 2 CM + 2 DN |
| `3cm2dn` | 3 CM + 2 DN |
| `3cm3dn` | 3 CM + 3 DN |

### CLI 参数

```
--config, -c    配置文件路径 (默认: config/install_config.json)
--host, -H      SSH 主机地址
--port, -P      SSH 端口 (默认: 22)
--user, -u      SSH 用户名 (默认: root)
--password, -p  SSH 密码
--mode, -m      安装模式
--skip-preinstall    跳过装前配置
--skip-install       跳过核心安装
--skip-postinstall   跳过装后配置
--log-level          日志级别 (DEBUG/INFO/WARN/ERROR)
```
