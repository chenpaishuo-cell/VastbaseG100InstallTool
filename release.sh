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
  "scripts"
  "static"
  "templates"
  "main.py"
  "web_app.py"
  "install.sh"
  "start.sh"
  "requirements.txt"
  "README.md"
  "README_RELEASE.md"
  "MAKE_YUM_OFFLINE_PACKAGE.md",
  "COUPLED_TESTING.md"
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
  # whats_new.json）。白名单保留上述三件，其余 .json 全删。
  find "$STAGING_DIR/config" -maxdepth 1 -type f -name '*.json' \
    ! -name 'install_config.json' ! -name 'whats_new.json' -delete 2>/dev/null || true

  # v2.0.13 r9：scripts/ 打包卫生——测试结果 txt（含机器信息）与内部测试
  # 驱动 install_matrix_driver.py（引用测试机 IP）不进分发包；客户侧资产只
  # 保留 vb_check.sh（运维健康检查）+ vb_install_check.sh（装后验收）。
  find "$STAGING_DIR/scripts" -name '*测试结果*' -type f -delete 2>/dev/null || true
  rm -f "$STAGING_DIR/scripts/install_matrix_driver.py" 2>/dev/null || true
}

need_cmd tar
need_cmd find

cd "$SCRIPT_DIR"

for file in "${REQUIRED_FILES[@]}"; do
  [ -f "$file" ] || die "Required runtime file not found: $file"
done

[ -d "dependencies" ] || die "Required runtime directory not found: dependencies"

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
