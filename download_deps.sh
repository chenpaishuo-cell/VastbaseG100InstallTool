#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPS_DIR="${SCRIPT_DIR}/dependencies"

PLATFORMS="manylinux2014_x86_64 manylinux2014_aarch64"
PY_VERSIONS="36 37 38 39"

die() {
    echo "[ERROR] $*" >&2
    exit 1
}

need_cmd() {
    command -v "$1" >/dev/null 2>&1 || die "Missing required command: $1"
}

download_wheels() {
    local target_dir="$1"
    local py_ver="$2"
    shift 2

    python3 -m pip download \
        --dest "$target_dir" \
        --python-version "$py_ver" \
        --platform "$PLAT" \
        --implementation cp \
        --only-binary=:all: \
        "$@"
}

normalize_downloaded_wheel_names() {
    local target_dir="$1"

    while IFS= read -r -d '' file; do
        case "$file" in
            *.whl|*.metadata) ;;
            *)
                mv "$file" "${file}.whl"
                ;;
        esac
    done < <(find "$target_dir" -maxdepth 1 -type f ! -name '._*' -print0)
}

runtime_packages_for_python() {
    local py_ver="$1"

    case "$py_ver" in
        36)
            echo "Flask==2.0.3" \
                 "Werkzeug==2.0.3" \
                 "Jinja2==3.0.3" \
                 "MarkupSafe==2.0.1" \
                 "itsdangerous==2.0.1" \
                 "click==8.0.4" \
                 "dataclasses==0.8" \
                 "paramiko==3.5.1"
            ;;
        37)
            echo "Flask==2.2.5" \
                 "Werkzeug==2.2.3" \
                 "paramiko==3.5.1"
            ;;
        38)
            echo "Flask==3.0.3" \
                 "Werkzeug==3.0.6" \
                 "paramiko==3.5.1"
            ;;
        39)
            echo "Flask==3.1.3" \
                 "Werkzeug==3.1.8" \
                 "paramiko==4.0.0"
            ;;
        *)
            die "Unsupported Python version suffix: $py_ver"
            ;;
    esac
}

bootstrap_packages_for_python() {
    local py_ver="$1"

    case "$py_ver" in
        36)
            echo "pip==21.3.1" "setuptools==59.6.0" "wheel==0.37.1"
            ;;
        37)
            echo "pip==24.0" "setuptools==68.0.0" "wheel==0.42.0"
            ;;
        *)
            echo "pip" "setuptools" "wheel"
            ;;
    esac
}

need_cmd python3

mkdir -p "$DEPS_DIR"

for PLAT in $PLATFORMS; do
    for VER in $PY_VERSIONS; do
        target_dir="${DEPS_DIR}/${PLAT}_py${VER}"
        rm -rf "$target_dir"
        mkdir -p "$target_dir"

        echo ">>> Downloading for $PLAT - Python $VER"

        # Download a pip/setuptools/wheel set compatible with the target Python.
        # install.sh uses these wheels to upgrade old customer-machine pip before
        # installing manylinux2014 wheels offline.
        download_wheels "$target_dir" "$VER" $(bootstrap_packages_for_python "$VER")

        # Download runtime dependencies and all transitive dependencies. Versions
        # are pinned per Python generation so Python 3.6 does not receive modern
        # Flask/Werkzeug wheels that require newer stdlib modules.
        download_wheels "$target_dir" "$VER" $(runtime_packages_for_python "$VER")

        find "$target_dir" -name '._*' -type f -delete
        find "$target_dir" -name '.DS_Store' -type f -delete
        normalize_downloaded_wheel_names "$target_dir"

        count="$(find "$target_dir" -maxdepth 1 -name '*.whl' ! -name '._*' | wc -l)"
        echo ">>> Saved $count wheels to $target_dir"
    done
done
