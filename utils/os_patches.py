#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OS 发行版兼容性补丁模块

每个补丁实现为一个继承 OSPatchManager 的类，通过 METADATA 声明元数据，
子类实现 _get_version / check_version_affected / function 三个方法。

补丁注册到 OS_PATCHES 字典（OS ID -> 补丁类列表），由 pre_install 调用。
"""

import os
import re
import tarfile
import hashlib
from io import BytesIO


class OSPatchManager:
    """OS 补丁基类"""
    METADATA = {}

    def __init__(self, ssh, logger, config=None):
        self.ssh = ssh
        self.logger = logger
        self.config = config or {}
        self.name = self.METADATA.get("name", "")
        self.description = self.METADATA.get("description", "")
        self.affected_versions = self.METADATA.get("affected_versions", [])
        self.os_version = self._get_version()

    def _get_version(self):
        raise NotImplementedError

    def check_version_affected(self):
        raise NotImplementedError

    def apply_patch(self):
        if not self.os_version and self.affected_versions != ["all"]:
            self.logger.info("无法获取系统版本，跳过补丁: {}".format(self.name))
            return True

        result = False
        self.logger.info("=================================")
        self.logger.info("操作系统补丁： {}".format(self.name))
        self.logger.info("受影响版本： {}".format(
            "all" if self.affected_versions == ["all"]
            else ", ".join(str(v) for v in self.affected_versions)
        ))
        self.logger.info("详情： {}".format(self.description))
        self.logger.info(" ")
        if self.affected_versions == ["all"] or self.check_version_affected():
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

    @staticmethod
    def _replace_in_tar(gz_bytes, replacements):
        tin = tarfile.open(fileobj=BytesIO(gz_bytes), mode="r:gz")
        try:
            buf = BytesIO()
            tout = tarfile.open(fileobj=buf, mode="w:gz")
            try:
                for m in tin.getmembers():
                    repl = None
                    for pat, data in replacements.items():
                        if os.path.basename(m.name) == pat or m.name == pat:
                            repl = data
                            break
                    if repl is not None and m.isfile():
                        ti = tarfile.TarInfo(name=m.name)
                        ti.size = len(repl)
                        for attr in ("mtime", "mode", "uid", "gid", "uname", "gname"):
                            setattr(ti, attr, getattr(m, attr))
                        tout.addfile(ti, BytesIO(repl))
                    elif m.isfile():
                        tout.addfile(m, tin.extractfile(m))
                    else:
                        tout.addfile(m)
            finally:
                tout.close()
        finally:
            tin.close()
        return buf.getvalue()

    def _patch_has_package(self, patch_fn, target_file="PreInstallUtility.py"):
        """打开 HAS 包，对指定文件应用 patch_fn，然后就地重新打包。

        patch_fn(raw_bytes) -> (new_bytes, changed_bool)
        """
        has_pkg = self.config.get("PACKAGE_HAS", "")
        project_root = self.config.get("_PROJECT_ROOT", "")
        if not has_pkg:
            self.logger.info("未配置 HAS 包，跳过补丁")
            return
        local_path = os.path.join(project_root, has_pkg) if project_root else has_pkg
        if not os.path.isfile(local_path):
            self.logger.info("HAS 包不存在: {}".format(local_path))
            return

        self.logger.info("正在修补 HAS 包: {}".format(local_path))
        with open(local_path, "rb") as f:
            outer = f.read()

        # Level 1: HAS-G100-*.tar.gz -> Vastbase-HAS-*.tar.gz + *.sha256
        t1 = tarfile.open(fileobj=BytesIO(outer), mode="r:gz")
        inner_name = inner_data = sha1_name = None
        for m in t1.getmembers():
            fobj = t1.extractfile(m)
            if fobj is None:
                continue
            raw = fobj.read()
            if m.name.endswith(".tar.gz") and "Vastbase-HAS" in m.name:
                inner_name, inner_data = m.name, raw
            elif m.name.endswith(".sha256"):
                sha1_name = m.name
        t1.close()
        if not inner_data or not inner_name or not sha1_name:
            raise RuntimeError("HAS 包内未找到 Vastbase-HAS-*.tar.gz 或 .sha256")

        # Level 2: Vastbase-HAS-*.tar.gz -> *-om.tar.gz + *-om.sha256
        t2 = tarfile.open(fileobj=BytesIO(inner_data), mode="r:gz")
        om_name = om_data = oms_name = None
        for m in t2.getmembers():
            fobj = t2.extractfile(m)
            if fobj is None:
                continue
            raw = fobj.read()
            if m.name.endswith("-om.tar.gz"):
                om_name, om_data = m.name, raw
            elif m.name.endswith("-om.sha256"):
                oms_name = m.name
        t2.close()
        if not om_data or not om_name or not oms_name:
            raise RuntimeError("HAS 包内未找到 *-om.tar.gz 或 *-om.sha256")

        # Level 3: om.tar.gz -> target_file
        t3 = tarfile.open(fileobj=BytesIO(om_data), mode="r:gz")
        py_data = None
        for m in t3.getmembers():
            if os.path.basename(m.name) == target_file:
                fobj = t3.extractfile(m)
                if fobj:
                    py_data = fobj.read()
                break
        t3.close()
        if not py_data:
            raise RuntimeError("om.tar.gz 内未找到 {}".format(target_file))

        new_py, changed = patch_fn(py_data)
        if not changed:
            return

        # Repack level 3
        new_om = self._replace_in_tar(om_data, {target_file: new_py})
        new_oms = (hashlib.sha256(new_om).hexdigest() + "\n").encode()

        # Repack level 2
        new_inner = self._replace_in_tar(
            inner_data,
            {os.path.basename(om_name): new_om, os.path.basename(oms_name or ""): new_oms},
        )
        new_sha1 = (hashlib.sha256(new_inner).hexdigest() + "\n").encode()

        # Repack level 1
        new_outer = self._replace_in_tar(
            outer,
            {os.path.basename(inner_name): new_inner, os.path.basename(sha1_name or ""): new_sha1},
        )

        with open(local_path, "wb") as f:
            f.write(new_outer)
        self.logger.info("HAS 包已就地修补完成")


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
        stdout, stderr, code = self.ssh.execute("cat /etc/os-version 2>/dev/null")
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
        stdout, stderr, code = self.ssh.execute("readlink -f $(which ping) 2>/dev/null")
        if code != 0 or not stdout.strip():
            raise RuntimeError("找不到 ping 二进制文件")
        ping_path = stdout.strip()

        stdout, stderr, code = self.ssh.execute("stat -c '%a' {}".format(ping_path))
        current = stdout.strip() if code == 0 else ""
        if current and int(current) >= 744:
            self.logger.info("ping 权限已为 {}，无需修复".format(current))
            return

        stdout, stderr, code = self.ssh.execute_sudo("chmod 755 {}".format(ping_path))

        stdout, stderr, code = self.ssh.execute("stat -c '%a' {}".format(ping_path))
        current = stdout.strip() if code == 0 else ""
        if not current or int(current) < 744:
            raise RuntimeError("chmod 后复查权限 {} < 744".format(current))
        self.logger.info("已修复 ping 权限: {} -> {}".format(ping_path, current))


class UOSKernelCompatibilityCheck(OSPatchManager):
    METADATA = {
        "name": "UOS 内核版本不兼容检查",
        "description": (
            "当前已知UOS部分内核版本与数据库集群存在兼容性问题，"
            "不建议在这些内核版本上安装数据库；"
            "如已知情评估风险，可取消勾选本项跳过检查"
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
        parts = []
        for segment in re.split(r'[.\-]', version_str):
            if segment.isdigit():
                parts.append(int(segment))
        return tuple(parts)

    def _get_version(self):
        stdout, stderr, code = self.ssh.execute("uname -r")
        if code == 0 and stdout.strip():
            return re.sub(r'\.(x86_64|aarch64|amd64)$', '', stdout.strip())
        return ""

    def _get_edition(self):
        stdout, stderr, code = self.ssh.execute("cat /etc/os-version 2>/dev/null")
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

    def apply_patch(self):
        """v3.0.1（B3）：策略性阻断与补丁执行失败分流。

        旧形态：命中不兼容区间 → function() raise → 基类统一报
        "补丁应用失败"，现场无法区分"补丁坏了"和"策略性拒绝安装"。
        改为独立文案点名病理 + 知情豁免指引（取消勾选本项即跳过——
        B2 修复后勾选语义已真实生效）。
        """
        if not self.os_version:
            self.logger.info("无法获取内核版本，跳过兼容性检查: {}".format(self.name))
            return True
        if not self.check_version_affected():
            self.logger.info(
                "UOS 内核兼容性检查通过（内核 {} 不在不兼容区间）".format(self.os_version)
            )
            return True
        self.logger.error(
            "内核兼容性预检不通过：内核 {} 与数据库集群存在已知兼容性问题"
            "（注意：这不是补丁执行失败，而是策略性阻断安装）".format(self.os_version)
        )
        self.logger.error(
            "受影响区间：E 版 {}; A 版 {}".format(self._E_RANGES, self._A_RANGES)
        )
        self.logger.error(
            "处理建议：更换/升级内核版本后重试；或已知情评估风险，"
            "在补丁列表取消勾选「{}」跳过本项".format(self.name)
        )
        return False


class UbuntuDefaultShellFix(OSPatchManager):
    METADATA = {
        "name": "Ubuntu 默认shell修复",
        "description": (
            "Ubuntu默认使用dash作为系统shell，在安装过程中涉及source系统命令会失败，"
            "此补丁将默认shell切换为bash以解决安装问题。"
        ),
        "affected_versions": ["all"],
    }

    def _get_version(self):
        stdout, stderr, code = self.ssh.execute(
            "cat /etc/os-release 2>/dev/null | grep '^VERSION_ID=' | head -1"
        )
        if code == 0 and stdout.strip():
            return stdout.strip().split('=', 1)[1].strip('"').strip("'")
        return ""

    def check_version_affected(self):
        return self.os_version in self.affected_versions

    def function(self):
        stdout, stderr, code = self.ssh.execute("readlink -f /bin/sh")

        if code == 0 and stdout.strip().endswith("/bash"):
            self.logger.info("默认 shell 已是 bash，无需修复")
            return

        # 现代 Ubuntu 上，dash 已不再支持通过 dpkg-reconfigure 切换到 bash
        stdout, stderr, code = self.ssh.execute_sudo(
            "ln -sfn /bin/bash /bin/sh"
        )

        stdout, stderr, code = self.ssh.execute("readlink -f /bin/sh")
        if code != 0 or not stdout.strip().endswith("/bash"):
            raise RuntimeError("/bin/sh 仍未指向 bash")
        self.logger.info("已将默认 shell 从 dash 切换为 bash")


class DebianOMCheckAIOFix(OSPatchManager):
    METADATA = {
        "name": "Debian 预安装lib库检查路径修复",
        "description": (
            "HAS3.2+ 在gs_preinstall时检查libaio库使用的路径与Debian系OS不一致，"
            "导致在非arm64系统安装数据库会误报依赖检查失败。"
        ),
        "affected_versions": ["x86_64"],
    }

    _ARCH_PATH = "/usr/lib/x86_64-linux-gnu"
    _LS_RE = re.compile(r'cmd = "ls (/[/\w.]+-linux-gnu/?)\s')
    _FN_START = re.compile(r'^\s{4}def checkaio\(self\):')
    _FN_END = re.compile(r'^\s{4}def \w+\(')

    def _get_version(self):
        stdout, stderr, code = self.ssh.execute("uname -m")
        return stdout.strip() if code == 0 else ""

    def check_version_affected(self):
        return self.os_version in self.affected_versions

    def _patch_checkaio(self, data):
        text = data.decode("utf-8")
        lines = text.split("\n")
        inside = changed = False
        for i, ln in enumerate(lines):
            if self._FN_START.match(ln):
                inside = True
                continue
            if inside and self._FN_END.match(ln):
                break
            if not inside:
                continue
            m = self._LS_RE.search(ln)
            if m and m.group(1) != self._ARCH_PATH:
                lines[i] = ln.replace(m.group(1), self._ARCH_PATH, 1)
                changed = True
        if changed:
            return "\n".join(lines).encode("utf-8"), True
        return data, False

    def function(self):
        def patch_fn(py_data):
            new_py, changed = self._patch_checkaio(py_data)
            if not changed:
                self.logger.info("checkaio() 路径已是 {}，无需修补".format(self._ARCH_PATH))
            else:
                self.logger.info("已修补 PreInstallUtility.py checkaio() -> {}".format(self._ARCH_PATH))
            return new_py, changed
        self._patch_has_package(patch_fn)


class DebianOMSshdFix(OSPatchManager):
    METADATA = {
        "name": "Debian 预安装ssh初始化操作修复",
        "description": (
            "HAS3.2+ 在gs_preinstall时配置用户sshd参数后会试图重启sshd服务，"
            "但Debian系发行版sshd的服务名为ssh，导致预安装失败。"
            "此补丁通过创建 sshd.service -> ssh.service 符号链接解决兼容问题。"
        ),
        "affected_versions": ["< 25.04"],
    }

    def _get_version(self):
        stdout, _, code = self.ssh.execute(
            "cat /etc/os-release 2>/dev/null | grep '^VERSION_ID=' | head -1"
        )
        if code == 0 and stdout.strip():
            return stdout.strip().split('=', 1)[1].strip('"').strip("'")
        return ""

    def check_version_affected(self):
        try:
            parts = tuple(int(x) for x in self.os_version.split('.'))
            return parts < (25, 4)
        except (ValueError, AttributeError):
            return False

    def _have_unit(self, name):
        stdout, _, code = self.ssh.execute_sudo(
            "systemctl list-unit-files --all --no-legend 2>/dev/null"
        )
        if code != 0:
            return False
        return any(line.split()[0] == name for line in stdout.strip().splitlines() if line.strip())

    def function(self):
        alias_path = "/etc/systemd/system/sshd.service"

        # Case 1: native sshd.service already exists
        if self._have_unit("sshd.service"):
            self.logger.info("原生 sshd.service 已存在，跳过别名创建")
            self.ssh.execute_sudo("systemctl daemon-reload")
            return

        # Case 2: Debian/Ubuntu standard ssh.service
        if not self._have_unit("ssh.service"):
            raise RuntimeError("未找到 ssh.service 或 sshd.service，请确认已安装 openssh-server")

        # Idempotent: check current alias target
        current = ""
        _, _, code = self.ssh.execute_sudo("test -L {}".format(alias_path))
        if code == 0:
            stdout, _, _ = self.ssh.execute_sudo("readlink {}".format(alias_path))
            current = stdout.strip()
        else:
            _, _, code = self.ssh.execute_sudo("test -e {}".format(alias_path))
            if code == 0:
                raise RuntimeError("{} 已存在但不是符号链接，拒绝覆盖".format(alias_path))

        if current != "ssh.service":
            self.ssh.execute_sudo("ln -sfn ssh.service {}".format(alias_path))
            self.logger.info("已创建别名: sshd.service -> ssh.service")
        else:
            self.logger.info("别名已存在且正确: sshd.service -> ssh.service")

        # Reload systemd metadata only — DO NOT restart/reload ssh
        self.ssh.execute_sudo("systemctl daemon-reload")

        # Validate
        _, _, code = self.ssh.execute_sudo("systemctl status sshd >/dev/null 2>&1")
        if code != 0:
            raise RuntimeError("systemctl 无法解析 sshd.service")
        self.logger.info("sshd.service 适配完成")


# ── 注册表：OS ID 子串 -> 补丁类列表 ─────────────────────

OS_PATCHES = {
    "uos": [UOS1070ePingPermissionFix, UOSKernelCompatibilityCheck],
    "debian": [DebianOMCheckAIOFix, DebianOMSshdFix],
    "ubuntu": [UbuntuDefaultShellFix, DebianOMCheckAIOFix, DebianOMSshdFix],
}
