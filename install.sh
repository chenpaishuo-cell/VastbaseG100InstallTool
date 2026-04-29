#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DEPS_DIR="$SCRIPT_DIR/dependencies"
VENV_DIR="$SCRIPT_DIR/venv"

# --- detect arch ---
ARCH="$(uname -m)"
case "$ARCH" in
    x86_64|amd64)  ARCH_TAG="x86_64" ;;
    aarch64|arm64) ARCH_TAG="aarch64" ;;
    *) echo "[ERROR] Unsupported architecture: $ARCH" >&2; exit 1 ;;
esac

# --- detect python3 ---
if ! command -v python3 &>/dev/null; then
    echo "[ERROR] python3 not found" >&2
    exit 1
fi

PY_MAJOR="$(python3 -c 'import sys; print(sys.version_info.major)')"
PY_MINOR="$(python3 -c 'import sys; print(sys.version_info.minor)')"

if [ "$PY_MAJOR" -ne 3 ]; then
    echo "[ERROR] python3 is required (found $PY_MAJOR.$PY_MINOR)" >&2
    exit 1
fi

PY_TAG="py${PY_MAJOR}${PY_MINOR}"
DEP_SUBDIR="manylinux2014_${ARCH_TAG}_${PY_TAG}"

if [ ! -d "$DEPS_DIR/$DEP_SUBDIR" ]; then
    echo "[ERROR] No dependency set found for: $DEP_SUBDIR" >&2
    echo "       Available:" >&2
    ls -1 "$DEPS_DIR" | sed 's/^/         /' >&2
    exit 1
fi

echo "[INFO] System: $ARCH_TAG | Python: 3.$PY_MINOR | Deps: $DEP_SUBDIR"

# --- create venv ---
if [ -d "$VENV_DIR" ]; then
    echo "[INFO] venv already exists, removing old one..."
    rm -rf "$VENV_DIR"
fi

python3 -m venv "$VENV_DIR"
echo "[INFO] venv created at $VENV_DIR"

# --- upgrade pip from local wheels (needed for manylinux_2_17 tag support) ---
BOOTSTRAP_WHEELS=()
for name in setuptools wheel pip; do
    f="$(find "$DEPS_DIR/$DEP_SUBDIR" -maxdepth 1 -name "${name}-*.whl" ! -name '._*' -print -quit 2>/dev/null)"
    [ -n "$f" ] && BOOTSTRAP_WHEELS+=("$f")
done
if [ ${#BOOTSTRAP_WHEELS[@]} -gt 0 ]; then
    "$VENV_DIR/bin/pip" install --no-index --no-deps "${BOOTSTRAP_WHEELS[@]}"
else
    echo "[WARN] No pip/setuptools/wheel whl found, skipping pip upgrade"
fi

# --- install dependencies ---
WHEELS=()
while IFS= read -r -d '' f; do
    WHEELS+=("$f")
done < <(find "$DEPS_DIR/$DEP_SUBDIR" -maxdepth 1 -name '*.whl' ! -name '._*' -print0)

if [ ${#WHEELS[@]} -eq 0 ]; then
    echo "[ERROR] No .whl files found in $DEPS_DIR/$DEP_SUBDIR" >&2
    exit 1
fi

for required in Flask Werkzeug Jinja2 MarkupSafe itsdangerous click paramiko; do
    if ! printf '%s\n' "${WHEELS[@]}" | grep -qi "/${required}[-_].*\\.whl$"; then
        echo "[ERROR] Required wheel not found for $required in $DEPS_DIR/$DEP_SUBDIR" >&2
        exit 1
    fi
done

echo "[INFO] Installing ${#WHEELS[@]} wheels..."
"$VENV_DIR/bin/pip" install --no-index --no-deps "${WHEELS[@]}"

# verify
INSTALLED="$( "$VENV_DIR/bin/pip" list 2>/dev/null | tail -n +3 | wc -l )"
echo "[INFO] $INSTALLED packages installed"

python_imports="paramiko flask"
if [ "$PY_MINOR" -eq 6 ]; then
    python_imports="$python_imports dataclasses"
fi

echo "[INFO] Verifying Python imports: $python_imports"
"$VENV_DIR/bin/python" - "$python_imports" <<'PY'
import importlib
import sys
for name in sys.argv[1].split():
    importlib.import_module(name)
print("import check ok")
PY

echo ""
echo "========================================="
echo "  Done! Activate with:"
echo "    source $VENV_DIR/bin/activate"
echo "========================================="
