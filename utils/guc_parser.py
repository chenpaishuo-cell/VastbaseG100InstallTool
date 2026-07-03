#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GUC 脚本解析器：vb_guc_conf.sh <-> 结构化数据 双向转换。

parse 把脚本里的 vb_guc/gs_guc set 命令解析成 dict 列表（保留分组、前缀顺序、
等号 sep），非命令行（注释/函数定义/执行调用/空行）作为 context 保留，供 render 原样还原。
"""
import re
from typing import List, Dict

_FUNC_RE = re.compile(r"^function\s+(\w+)\s*\(\)\s*\{")
# 匹配 vb_guc/gs_guc set <prefix> -c/-h "value"
# prefix 用 .+? 非贪婪到 -(c|h)，保留原始前缀顺序
_CMD_RE = re.compile(
    r"^(\s*)(vb_guc|gs_guc)\s+set\s+(.+?)\s+-(c|h)\s+\"([^\"]*)\"\s*$"
)
# 把 -c 的 value("param=value")拆成 key/sep/value
_KV_RE = re.compile(r"^(\S+?)(\s*=\s*)(.*)$")


def parse_guc_script(text: str) -> List[Dict]:
    """解析 vb_guc_conf.sh 文本，返回命令行 dict 列表（不含 context 行）。

    每个 dict: {group, indent, tool, prefix, flag, key, sep, value, is_hba}
    """
    items: List[Dict] = []
    current_group = ""
    for raw in text.splitlines():
        stripped = raw.strip()

        fm = _FUNC_RE.match(stripped)
        if fm:
            current_group = fm.group(1)
            continue

        cm = _CMD_RE.match(raw)
        if cm:
            indent, tool, prefix, flag, value_full = cm.groups()
            if flag == "h":
                items.append({
                    "group": current_group, "indent": indent, "tool": tool,
                    "prefix": prefix.strip(), "flag": "h",
                    "key": "pg_hba", "sep": "", "value": value_full,
                    "is_hba": True,
                })
            else:
                kv = _KV_RE.match(value_full)
                if kv:
                    key, sep, value = kv.groups()
                else:
                    key, sep, value = value_full, "", ""
                items.append({
                    "group": current_group, "indent": indent, "tool": tool,
                    "prefix": prefix.strip(), "flag": "c",
                    "key": key, "sep": sep, "value": value,
                    "is_hba": False,
                })
    return items


def render_guc_script(items: List[Dict]) -> str:
    """把结构化 dict 列表渲染回 vb_guc/gs_guc 命令行文本（多行）。"""
    lines = []
    for it in items:
        flag = it["flag"]
        if flag == "h":
            value_part = it["value"]
        else:
            value_part = "{key}{sep}{value}".format(
                key=it["key"], sep=it["sep"], value=it["value"]
            )
        lines.append('{indent}{tool} set {prefix} -{flag} "{value}"'.format(
            indent=it["indent"], tool=it["tool"], prefix=it["prefix"],
            flag=flag, value=value_part,
        ))
    return "\n".join(lines)


def parse_script_full(text: str) -> List[Dict]:
    """完整解析：返回有序行列表（context + cmd），保留所有原始行。

    context 行：{"type": "context", "text": raw_line}
    cmd 行：{"type": "cmd", ...parse_guc_script 的字段...}
    """
    doc: List[Dict] = []
    current_group = ""
    for raw in text.splitlines():
        fm = _FUNC_RE.match(raw.strip())
        if fm:
            current_group = fm.group(1)
            doc.append({"type": "context", "text": raw})
            continue
        cm = _CMD_RE.match(raw)
        if cm:
            indent, tool, prefix, flag, value_full = cm.groups()
            if flag == "h":
                doc.append({"type": "cmd", "group": current_group,
                            "indent": indent, "tool": tool,
                            "prefix": prefix.strip(), "flag": "h",
                            "key": "pg_hba", "sep": "", "value": value_full,
                            "is_hba": True})
            else:
                kv = _KV_RE.match(value_full)
                if kv:
                    key, sep, value = kv.groups()
                else:
                    key, sep, value = value_full, "", ""
                doc.append({"type": "cmd", "group": current_group,
                            "indent": indent, "tool": tool,
                            "prefix": prefix.strip(), "flag": "c",
                            "key": key, "sep": sep, "value": value,
                            "is_hba": False})
        else:
            doc.append({"type": "context", "text": raw})
    return doc


def render_full_script(doc: List[Dict]) -> str:
    """把 parse_script_full 的结果还原为完整脚本文本（含尾换行）。"""
    lines = []
    for ln in doc:
        if ln["type"] == "context":
            lines.append(ln["text"])
        else:
            if ln["flag"] == "h":
                value_part = ln["value"]
            else:
                value_part = "{key}{sep}{value}".format(
                    key=ln["key"], sep=ln["sep"], value=ln["value"])
            lines.append('{indent}{tool} set {prefix} -{flag} "{value}"'.format(
                indent=ln["indent"], tool=ln["tool"], prefix=ln["prefix"],
                flag=ln["flag"], value=value_part))
    return "\n".join(lines) + "\n"
