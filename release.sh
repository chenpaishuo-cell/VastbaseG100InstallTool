#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_NAME="auto-install-python"
RELEASE_NAME="${1:-${PROJECT_NAME}-release}"
DIST_DIR="${SCRIPT_DIR}/dist"
STAGING_DIR="${DIST_DIR}/${RELEASE_NAME}"
ARCHIVE_PATH="${DIST_DIR}/${RELEASE_NAME}.tar.gz"

REQUIRED_FILES=(
  "main.py"
  "web_app.py"
  "install.sh"
  "requirements.txt"
  "static/tailwind.css"
)

INCLUDE_PATHS=(
  "core"
  "utils"
  "stages"
  "config"
  "packages"
  "dependencies"
  "pyruntime"
  "static"
  "templates"
  "main.py"
  "web_app.py"
  "install.sh"
  "start.sh"
  "requirements.txt"
  "README.md"
  "README_RELEASE.md"
  "MAKE_YUM_OFFLINE_PACKAGE.md"
  "CHANGELOG"
)

EXCLUDE_NAMES=(
  "__pycache__"
  ".pytest_cache"
  ".webui_logs"
  "runtime"
  "uploads"
)

EXCLUDE_PATTERNS=(
  "*.pyc"
  "._*"
  ".DS_Store"
  "tailwind.input.css"
)

die() {
  echo "[ERROR] $*" >&2
  exit 1
}

info() {
  echo "[INFO] $*"
}

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "Missing required command: $1"
}

copy_path() {
  local src="$1"
  local dst="$2"

  if command -v rsync >/dev/null 2>&1; then
    rsync -a \
      --exclude='__pycache__/' \
      --exclude='.pytest_cache/' \
      --exclude='.webui_logs/' \
      --exclude='runtime/' \
      --exclude='uploads/' \
      --exclude='*.pyc' \
      --exclude='._*' \
      --exclude='.DS_Store' \
      --exclude='tailwind.input.css' \
      "$src" "$dst"
  else
    cp -a "$src" "$dst"
  fi
}

cleanup_staging() {
  for name in "${EXCLUDE_NAMES[@]}"; do
    find "$STAGING_DIR" -name "$name" -prune -exec rm -rf {} +
  done

  for pattern in "${EXCLUDE_PATTERNS[@]}"; do
    find "$STAGING_DIR" -name "$pattern" -type f -delete
  done

  # 打包卫生：config/ 下测试配置 json（test_*.json / config_*.json / vector_*.json）
  # 含明文测试密码，运行时用不到（只读 install_config.json + vb_guc_conf*.sh +
  # whats_new.json + guc_builtin_meta.json）。白名单保留上述四件，其余 .json 全删。
  # v3.0.1（T5）：guc_builtin_meta.json 必须随包（WebUI 更新时间标注读取）。
  find "$STAGING_DIR/config" -maxdepth 1 -type f -name '*.json' \
    ! -name 'install_config.json' ! -name 'whats_new.json' \
    ! -name 'guc_builtin_meta.json' -delete 2>/dev/null || true

  # v2.0.13 r9：scripts/ 整目录不进分发包——4 个文件（vb_check.sh/
  # vb_install_check.sh/install_matrix_driver.py/测试结果 txt）均为开发侧
  # 测试与校验资产，客户分发包只保留安装器本体（12-08 用户定案）。
}

need_cmd tar
need_cmd find

cd "$SCRIPT_DIR"

for file in "${REQUIRED_FILES[@]}"; do
  [ -f "$file" ] || die "Required runtime file not found: $file"
done

[ -d "dependencies" ] || die "Required runtime directory not found: dependencies"

# v3.0.1（T3）：内嵌 vcheck 三架构二进制必须随包（不进 git，此处硬校验防漏带）
for arch in linux_amd64 linux_arm64 linux_loong64; do
  [ -f "packages/vcheck/$arch/vcheck" ] || die "Embedded vcheck binary not found: packages/vcheck/$arch/vcheck"
done

# v3.0.1（T5）：内置参数脚本 meta 指纹一致性（改脚本未重新登记 = 漂移即拒打包）
PY_BIN="$(command -v python3 || command -v python || command -v py || true)"
if [ -n "$PY_BIN" ]; then
  "$PY_BIN" scripts/check_guc_meta.py || die "guc_builtin_meta.json 与实际脚本不一致（先重新登记再打包）"
else
  die "未找到 python 解释器，无法校验 guc_builtin_meta（T5 发版闸门）"
fi

info "Building release: ${RELEASE_NAME}"
rm -rf "$STAGING_DIR" "$ARCHIVE_PATH"
mkdir -p "$STAGING_DIR"

for path in "${INCLUDE_PATHS[@]}"; do
  if [ -e "$path" ]; then
    info "Include: $path"
    copy_path "$path" "$STAGING_DIR/"
  else
    info "Skip missing optional path: $path"
  fi
done

# packages 目录：排除现场上传的安装包（Vastbase主包/HAS/license/yum），
# 这些由用户现场上传，不该进发布包（同 build-windows.ps1 的排除逻辑）
PKG_STAGING="$STAGING_DIR/packages"
if [ -d "$PKG_STAGING" ]; then
  rm -f "$PKG_STAGING"/Vastbase-G100-* 2>/dev/null || true
  rm -f "$PKG_STAGING"/HAS-G100-* 2>/dev/null || true
  rm -f "$PKG_STAGING"/*license* 2>/dev/null || true
  rm -f "$PKG_STAGING"/*.rpm 2>/dev/null || true
  rm -f "$PKG_STAGING"/*yum* 2>/dev/null || true
fi

cleanup_staging
chmod +x "$STAGING_DIR/install.sh" 2>/dev/null || true
chmod +x "$STAGING_DIR/main.py" "$STAGING_DIR/web_app.py" 2>/dev/null || true

# Write .version with git short hash.
# VERSION_LABEL (可选环境变量) 覆盖 .version 文本，用于打"测试标识包"（不改 VERSION 源码、不改产物 tar.gz 包名）。
# 例: VERSION_LABEL="v1.0.8-test (7a63232)" bash release.sh
VERSION=$(cat "$SCRIPT_DIR/VERSION" | tr -d '[:space:]')
GIT_HASH=$(git rev-parse --short HEAD 2>/dev/null || echo "unknown")
if [ -n "${VERSION_LABEL:-}" ]; then
  VERSION_TEXT="Vastbase Auto Install Python by ChowDPa02K - ${VERSION_LABEL}"
else
  VERSION_TEXT="Vastbase Auto Install Python by ChowDPa02K - v${VERSION} - ${GIT_HASH}"
fi
echo "$VERSION_TEXT" > "$STAGING_DIR/.version"
info "Written .version: ${VERSION_TEXT}"

info "Creating archive: $ARCHIVE_PATH"
tar -C "$DIST_DIR" -czf "$ARCHIVE_PATH" "$RELEASE_NAME"

info "Release archive ready:"
ls -lh "$ARCHIVE_PATH"
