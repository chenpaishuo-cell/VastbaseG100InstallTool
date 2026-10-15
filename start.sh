#!/bin/bash
#===============================================================================
# start.sh —— v2.0.11 内网/无 Python 环境一键启动（WebUI）
#
# 优先使用内置便携 Python 运行时（pyruntime/python/），目标机无需安装任何
# Python/依赖；不存在时回退系统 python3 + install.sh 离线 wheel。
#
# 隔离保证：解释器/venv/依赖全部收在本目录内（pyruntime/ + venv/），
# 不 pip install 到系统、不修改系统 Python —— 对客户环境零侵入。
#
# 用法:
#   ./start.sh          # 启动 WebUI（http://<本机IP>:5000）
#   ./start.sh cli ...  # 以 CLI 模式运行（参数原样传给 main.py）
#===============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUNTIME_PY="$SCRIPT_DIR/pyruntime/python/bin/python3"
VENV_PY="$SCRIPT_DIR/venv/bin/python"

#--- 定位离线 wheel 目录（按架构；便携运行时固定 3.9 → py39 矩阵）---
ARCH="$(uname -m)"
case "$ARCH" in
    x86_64|amd64)  ARCH_TAG="x86_64" ;;
    aarch64|arm64) ARCH_TAG="aarch64" ;;
    *) echo "[ERROR] Unsupported architecture: $ARCH" >&2; exit 1 ;;
esac

ensure_venv_with() {
    # $1 = 解释器路径。用该解释器建 venv 并装离线 wheel（全部目录内隔离）
    local py="$1"
    echo "[INFO] 创建 venv（内置运行时，目录内隔离）..."
    rm -rf "$SCRIPT_DIR/venv"
    "$py" -m venv "$SCRIPT_DIR/venv"

    local dep_dir=""
    for d in "$SCRIPT_DIR/dependencies"/*; do
        case "$(basename "$d")" in
            manylinux2014_"${ARCH_TAG}"_py39) dep_dir="$d" ;;
        esac
    done
    if [ -n "$dep_dir" ] && [ -d "$dep_dir" ]; then
        echo "[INFO] 安装离线依赖（$dep_dir）..."
        "$SCRIPT_DIR/venv/bin/pip" install --no-index --no-deps "$dep_dir"/*.whl >/dev/null
    else
        echo "[WARN] 未找到 py${PY_VER:-39} wheel 目录，跳过依赖安装（venv 可能不完整）" >&2
    fi
}

if [ ! -x "$RUNTIME_PY" ] && [ -d "$SCRIPT_DIR/pyruntime" ]; then
    # 分发形态为原始 tar.gz（保留 symlink；在 Linux 侧解压）——首次自动展开。
    # glob 按架构名匹配任意命名的 cpython 包（官方全名或短名均可），只解压本架构
    for tgz in "$SCRIPT_DIR/pyruntime"/cpython-*"${ARCH_TAG}"*.tar.gz; do
        [ -f "$tgz" ] || continue
        echo "[INFO] 解压内置运行时: $(basename "$tgz")"
        tar -xzf "$tgz" -C "$SCRIPT_DIR/pyruntime"
        mv "$tgz" "$tgz.extracted" 2>/dev/null || true
        break
    done
fi

if [ -x "$RUNTIME_PY" ]; then
    echo "[INFO] 使用内置 Python 运行时: pyruntime/python"
    if [ ! -x "$VENV_PY" ] || [ ! -d "$SCRIPT_DIR/venv" ]; then
        ensure_venv_with "$RUNTIME_PY"
    fi
else
    echo "[INFO] 未发现内置运行时（pyruntime/python），回退系统 python3"
    if ! command -v python3 &>/dev/null; then
        cat >&2 <<EOF
[ERROR] 系统无 python3，且未发现内置运行时 pyruntime/python。

内网环境（无法安装 Python）请投放便携运行时后重试：
  1. 获取 manylinux2014 基线的 CPython（glibc>=2.17，覆盖 CentOS7/RHEL7+/
     Kylin V10/UOS20/openEuler），本工具按 3.9 构建：
     https://github.com/astral-sh/python-build-standalone/releases
     选 cpython-3.9.*-<arch>-unknown-linux-gnu-install_only.tar.gz
  2. 解压出的 python/ 目录整体放到 pyruntime/python/：
     pyruntime/python/bin/python3 应当存在且可执行
  3. 重新执行 ./start.sh
EOF
        exit 1
    fi
    if [ ! -x "$VENV_PY" ] || [ ! -d "$SCRIPT_DIR/venv" ]; then
        bash "$SCRIPT_DIR/install.sh"
    fi
fi

MODE="${1:-web}"
shift || true
if [ "$MODE" = "cli" ]; then
    exec "$VENV_PY" "$SCRIPT_DIR/main.py" "$@"
else
    exec "$VENV_PY" "$SCRIPT_DIR/web_app.py" "$@"
fi
