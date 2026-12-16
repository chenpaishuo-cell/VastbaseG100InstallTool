#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.0.1（T5）：内置参数脚本 meta 指纹一致性校验（发版构建前跑）。

双向对账 config/guc_builtin_meta.json ↔ config/vb_guc_conf*.sh：
- meta 里每条的 sha256 必须与实际文件一致（改了脚本没重新登记 = 漂移）
- 实际存在的每套脚本必须在 meta 里有条目（新增脚本没登记 = 盲区）
口径与 guc_upload/gen 一致：去 BOM + CRLF→LF 后计 sha256。
退出码 0=一致，1=不一致（release.sh 据此 die）。
"""
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
META_PATH = os.path.join(ROOT, "config", "guc_builtin_meta.json")
CONF_DIR = os.path.join(ROOT, "config")


def sha256_normalized(path):
    with open(path, "rb") as fh:
        content = fh.read()
    if content.startswith(b"\xef\xbb\xbf"):
        content = content[3:]
    return hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest()


def main():
    if not os.path.exists(META_PATH):
        print("[T5] 缺 config/guc_builtin_meta.json", file=sys.stderr)
        return 1
    with open(META_PATH, encoding="utf-8") as fh:
        meta = json.load(fh)

    errors = []
    for key, entry in sorted(meta.items()):
        rel = entry.get("file", "")
        abs_path = os.path.join(ROOT, rel)
        if not os.path.isfile(abs_path):
            errors.append(f"{key}: meta 指向的文件不存在 {rel}")
            continue
        actual = sha256_normalized(abs_path)
        if actual != entry.get("sha256"):
            errors.append(
                f"{key}: sha256 漂移（meta {entry.get('sha256', '')[:12]}… "
                f"vs 实际 {actual[:12]}…）——脚本改动后须重新登记 meta"
            )
        for field in ("synced_at", "source"):
            if not entry.get(field):
                errors.append(f"{key}: meta 缺 {field} 字段")

    actual_files = {
        "generic" if fn == "vb_guc_conf.sh" else fn[len("vb_guc_conf_"):-len(".sh")]
        for fn in os.listdir(CONF_DIR)
        if fn.startswith("vb_guc_conf") and fn.endswith(".sh")
    }
    for key in sorted(actual_files - set(meta)):
        errors.append(f"{key}: 新脚本未登记进 guc_builtin_meta.json")
    for key in sorted(set(meta) - actual_files):
        errors.append(f"{key}: meta 有条目但文件已不存在")

    if errors:
        for e in errors:
            print(f"[T5] {e}", file=sys.stderr)
        return 1
    print(f"[T5] guc_builtin_meta 一致（{len(meta)} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
