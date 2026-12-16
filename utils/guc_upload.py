#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v3.0.1（T4）：标准化参数脚本上传的卫生闸门。

WebUI 上传的 .sh 在落盘 config/uploads/ 前过五道闸：
1. 扩展名白名单（.sh）
2. 大小上限（1MB——内置模板 ~10KB，1MB 已宽裕）
3. 行尾归一 CRLF→LF + 去 BOM（vb_tool 铁律：Windows 编辑器出的 .sh 直接上机必炸，
   且 pytest 文本模式吞 \\r 不报警，必须在入口处归一）
4. 危险行黑名单（rm -rf /、mkfs、dd 裸盘写、fork 炸弹、管道执行远程脚本、
   关机重启类——防"参数脚本"夹带毁灭性命令）
5. 内容特征校验（须含 vb_guc/gs_guc set 或 postgresql.conf 直编追加——
   防传错文件；上传件走 post_install 既有 bash -n 节点端语法门禁，此处不重复）

返回 (ok, err, sha256, content)：content 为归一化后字节（落盘用这份，
sha256 也按归一化后算——保证"上传什么"与"上机什么"指纹一致）。
"""
import hashlib
import re

MAX_SIZE = 1024 * 1024  # 1MB

# 危险行黑名单（逐行匹配，命中即拒；大小写不敏感）
_DANGEROUS_PATTERNS = [
    (re.compile(r'rm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r)\s+/(\s|$)', re.I),
     'rm -rf / 类根删除'),
    (re.compile(r'\bmkfs(\.\w+)?\b', re.I), 'mkfs 格式化'),
    (re.compile(r'\bdd\b[^#]*\bof=/dev/(sd|vd|nvme|xvd|hd|mmcblk)', re.I),
     'dd 裸盘写入'),
    (re.compile(r'chmod\s+-R\s+777\s+/(\s|$)', re.I), 'chmod -R 777 /'),
    (re.compile(r':\(\)\s*\{.*\}\s*;', re.I), 'fork 炸弹'),
    (re.compile(r'\b(shutdown|reboot|poweroff|halt)\b', re.I), '关机/重启命令'),
    (re.compile(r'(curl|wget)[^|#]*\|\s*(ba)?sh(\s|$)', re.I),
     'curl/wget 管道直接执行（远程脚本注入面）'),
    (re.compile(r'>\s*/dev/(sd|vd|nvme|xvd|hd|mmcblk)', re.I), '重定向写裸设备'),
]

# 内容特征：GUC 配置脚本三选一（vb_guc set / gs_guc set / 直编 postgresql.conf）
_FEATURE_RES = [
    re.compile(r'(?:vb_guc|gs_guc)\s+set\b'),
    re.compile(r'>>\s*[^#]*postgresql\.conf'),
    re.compile(r'SUPP_CONF'),
]


def validate_guc_script(data: bytes, filename: str):
    """校验并归一化上传的标准化参数脚本。

    返回 (ok, err, sha256, content)。ok=False 时 err 给出面向用户的拒绝理由；
    content 始终返回（失败时为原样字节，调用方不应落盘）。
    """
    if not filename or not filename.lower().endswith('.sh'):
        return False, '仅支持 .sh 脚本（收到: {!r}）'.format(filename), '', data

    if len(data) > MAX_SIZE:
        return False, '脚本过大（{}KB，上限 1MB）'.format(len(data) // 1024), '', data

    # 归一化：去 BOM + CRLF→LF（落盘与上机内容必须一致，sha256 按归一化后计）
    if data.startswith(b'\xef\xbb\xbf'):
        data = data[3:]
    content = data.replace(b'\r\n', b'\n')

    try:
        text = content.decode('utf-8')
    except UnicodeDecodeError:
        return False, '脚本不是合法 UTF-8 文本', '', content

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        for pat, label in _DANGEROUS_PATTERNS:
            if pat.search(line):
                return False, '脚本含危险命令（{}）：{!r}'.format(
                    label, stripped[:80]), '', content

    if not any(r.search(text) for r in _FEATURE_RES):
        return False, ('未识别出参数配置命令（vb_guc/gs_guc set 或 postgresql.conf '
                       '直编追加），请确认上传的是标准化参数脚本'), '', content

    sha = hashlib.sha256(content).hexdigest()
    return True, '', sha, content
