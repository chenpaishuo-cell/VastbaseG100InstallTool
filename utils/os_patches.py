#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OS 发行版兼容性补丁模块

每个补丁实现为一个继承 OSPatchManager 的类，通过 METADATA 声明元数据，
子类实现 _get_version / check_version_affected / function 三个方法。

补丁注册到 OS_PATCHES 字典（OS ID -> 补丁类列表），由 pre_install 调用。
"""

import re


class OSPatchManager:
    """OS 补丁基类"""
    METADATA = {}

    def __init__(self, ssh, logger):
        self.ssh = ssh
        self.logger = logger
        self.name = self.METADATA.get("name", "")
        self.description = self.METADATA.get("description", "")
        self.affected_versions = self.METADATA.get("affected_versions", [])
        self.os_version = self._get_version()

    def _get_version(self):
        raise NotImplementedError

    def check_version_affected(self):
        raise NotImplementedError

    def apply_patch(self):
        if not self.os_version:
            self.logger.info("无法获取系统版本，跳过补丁: {}".format(self.name))
            return True

        result = False
        self.logger.info("=================================")
        self.logger.info("操作系统补丁： {}".format(self.name))
        self.logger.info("受影响版本： {}".format(", ".join(str(v) for v in self.affected_versions)))
        self.logger.info("详情： {}".format(self.description))
        self.logger.info(" ")
        if self.check_version_affected():
            self.logger.info("当前版本 {} 在受影响版本列表中，正在应用补丁...".format(self.os_version))
            try:
                self.function()
                self.logger.info("补丁应用成功！")
                result = True
            except Exception as e:
                self.logger.error("补丁应用失败: {}".format(str(e)))
        else:
            self.logger.info("当前版本 {} 不在受影响版本列表中，无需应用补丁。".format(self.os_version))
            result = True
        self.logger.info("=================================")
        return result

    def function(self):
        raise NotImplementedError


# ── 具体补丁实现 ──────────────────────────────────────────


class UOS1070ePingPermissionFix(OSPatchManager):
    METADATA = {
        "name": "UOS 1070e ping权限修复",
        "description": (
            "UOS 1070e版本默认禁止非root用户使用ping，"
            "导致HAS Server误判网络异常，使得数据库集群无法正常工作。"
        ),
        "affected_versions": ["1070e"],
    }

    def _get_version(self):
        stdout, _, code = self.ssh.execute("cat /etc/os-version 2>/dev/null")
        if code != 0 or not stdout.strip():
            return ""
        minor = edition = ""
        for line in stdout.strip().splitlines():
            line = line.strip()
            if line.startswith("MinorVersion="):
                minor = line.split('=', 1)[1].strip()
            elif line.startswith("EditionName="):
                edition = line.split('=', 1)[1].strip().lower()
        return minor + edition if minor and edition else ""

    def check_version_affected(self):
        return self.os_version in self.affected_versions

    def function(self):
        stdout, _, code = self.ssh.execute("readlink -f $(which ping) 2>/dev/null")
        if code != 0 or not stdout.strip():
            raise RuntimeError("找不到 ping 二进制文件")
        ping_path = stdout.strip()

        stdout, _, code = self.ssh.execute("stat -c '%a' {}".format(ping_path))
        current = stdout.strip() if code == 0 else ""
        if current and int(current) >= 744:
            self.logger.info("ping 权限已为 {}，无需修复".format(current))
            return

        self.ssh.execute_sudo("chmod 755 {}".format(ping_path))

        stdout, _, code = self.ssh.execute("stat -c '%a' {}".format(ping_path))
        current = stdout.strip() if code == 0 else ""
        if not current or int(current) < 744:
            raise RuntimeError("chmod 后复查权限 {} < 744".format(current))
        self.logger.info("已修复 ping 权限: {} -> {}".format(ping_path, current))


class UOSKernelCompatibilityCheck(OSPatchManager):
    METADATA = {
        "name": "UOS 内核版本不兼容检查",
        "description": (
            "当前已知UOS部分内核版本与数据库集群存在兼容性问题，"
            "不建议在这些内核版本上安装数据库"
        ),
        "affected_versions": [
            "e: 4.19.90-2304.5.0 ~ 4.19.90-2403.3.0.0270.104",
            "a: 4.19.0-91.146 ~ 4.19.0-91.179.13",
        ],
    }

    _E_RANGES = [
        ("4.19.90-2304.5.0", "4.19.90-2305.1.0.0199.94"),
        ("4.19.90-2304.5.0", "4.19.90-2403.3.0.0270.104"),
    ]
    _A_RANGES = [
        ("4.19.0-91.146", "4.19.0-91.152.32"),
        ("4.19.0-91.146", "4.19.0-91.179.13"),
    ]

    @staticmethod
    def _parse_version_tuple(version_str):
        """将版本字符串解析为可比较的整数元组

        "4.19.90-2305.1.0.0199.94" -> (4, 19, 90, 2305, 1, 0, 199, 94)
        """
        parts = []
        for segment in re.split(r'[.\-]', version_str):
            if segment.isdigit():
                parts.append(int(segment))
        return tuple(parts)

    def _get_version(self):
        stdout, _, code = self.ssh.execute("uname -r")
        if code == 0 and stdout.strip():
            return re.sub(r'\.(x86_64|aarch64|amd64)$', '', stdout.strip())
        return ""

    def _get_edition(self):
        stdout, _, code = self.ssh.execute("cat /etc/os-version 2>/dev/null")
        if code != 0 or not stdout.strip():
            return ""
        for line in stdout.strip().splitlines():
            line = line.strip()
            if line.startswith("EditionName="):
                edition = line.split('=', 1)[1].strip().lower()
                if edition in ('e', 'a'):
                    return edition
        return ""

    def check_version_affected(self):
        edition = self._get_edition()
        if edition == 'e':
            ranges = self._E_RANGES
        elif edition == 'a':
            ranges = self._A_RANGES
        else:
            return False

        v = self._parse_version_tuple(self.os_version)
        for start, end in ranges:
            if self._parse_version_tuple(start) <= v <= self._parse_version_tuple(end):
                return True
        return False

    def function(self):
        raise RuntimeError(
            "当前内核版本 {} 存在已知兼容性问题，不建议安装数据库".format(self.os_version)
        )


class UbuntuDefaultShellFix(OSPatchManager):
    METADATA = {
        "name": "Ubuntu 默认shell修复",
        "description": (
            "Ubuntu默认使用dash作为系统shell，在安装过程中涉及source系统命令会失败，"
            "此补丁将默认shell切换为bash以解决安装问题。"
        ),
        "affected_versions": ["20.04", "22.04", "24.04"],
    }

    def _get_version(self):
        stdout, _, code = self.ssh.execute(
            "cat /etc/os-release 2>/dev/null | grep '^VERSION_ID=' | head -1"
        )
        if code == 0 and stdout.strip():
            return stdout.strip().split('=', 1)[1].strip('"').strip("'")
        return ""

    def check_version_affected(self):
        return self.os_version in self.affected_versions

    def function(self):
        stdout, _, code = self.ssh.execute("readlink -f /bin/sh")
        if code == 0 and "bash" in stdout:
            self.logger.info("默认 shell 已是 bash，无需修复")
            return

        self.ssh.execute_sudo(
            "echo 'dash dash/sh boolean false' | debconf-set-selections"
        )
        self.ssh.execute_sudo("dpkg-reconfigure -fnoninteractive dash")

        stdout, _, code = self.ssh.execute("readlink -f /bin/sh")
        if code != 0 or "bash" not in stdout:
            raise RuntimeError("/bin/sh 仍指向 dash")
        self.logger.info("已将默认 shell 从 dash 切换为 bash")


# ── 注册表：OS ID 子串 -> 补丁类列表 ─────────────────────

OS_PATCHES = {
    "uos": [UOS1070ePingPermissionFix, UOSKernelCompatibilityCheck],
    "ubuntu": [UbuntuDefaultShellFix],
}
