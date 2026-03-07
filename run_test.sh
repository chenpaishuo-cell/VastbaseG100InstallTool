#!/bin/bash
# 模式3测试运行脚本

set -e

cd "$(dirname "$0")"

# 测试参数
export TEST_HOST="192.168.1.113"
export TEST_PORT="22"
export TEST_USER="root"
export TEST_PASSWORD="Vast@2026"

echo "========================================"
echo "Auto Install Python - 模式3测试"
echo "========================================"

# 1. 测试 SSH 连接
echo ""
echo "[1/3] 测试 SSH 连接..."
python3 tests/test_ssh_executor.py
if [ $? -ne 0 ]; then
    echo "❌ SSH 连接测试失败"
    exit 1
fi
echo "✅ SSH 连接测试通过"

# 2. 测试配置加载
echo ""
echo "[2/3] 测试配置加载..."
python3 -c "
import json
with open('config/install_config.json') as f:
    config = json.load(f)
print('配置加载成功:')
print(f'  CLUSTER_IP: {config.get(\"CLUSTER_IP\")}')
print(f'  DATA_DIR: {config.get(\"DATA_DIR\")}')
print(f'  USERNAME: {config.get(\"USERNAME\")}')
"
if [ $? -ne 0 ]; then
    echo "❌ 配置加载测试失败"
    exit 1
fi
echo "✅ 配置加载测试通过"

# 3. 运行模式3安装（跳过装前配置，只测试核心流程）
echo ""
echo "[3/3] 测试模式3安装（--skip-preinstall）..."
python3 main.py \
    --host 192.168.1.113 \
    --port 22 \
    --user root \
    --password "Vast@2026" \
    --mode 3 \
    --skip-preinstall \
    --skip-postinstall \
    --log-level DEBUG

echo ""
echo "========================================"
echo "测试完成"
echo "========================================"
