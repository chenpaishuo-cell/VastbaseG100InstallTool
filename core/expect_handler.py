#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Expect 交互处理器
纯 Python 实现，基于 paramiko channel 实时流式输出 + 自动应答
"""

from typing import Tuple, Optional


class ExpectHandler:
    """Expect 交互处理器"""

    def __init__(self, ssh_executor):
        self.ssh = ssh_executor

    def _maybe_sudo(self, cmd):
        """v2.0.11 非 root SSH（堡垒机禁 root）时把整条命令包 sudo -n bash -c。

        用 -n（非交互）：密码式 sudo 会吃 stdin，与 expect 的交互应答冲突；
        堡垒机运维账户按约定应配 NOPASSWD。root 登录原样返回。
        """
        if getattr(self.ssh, "username", "root") == "root":
            return cmd
        import shlex
        return "sudo -n bash -c {}".format(shlex.quote(cmd))

    def gs_preinstall_interact(
        self,
        script_dir,
        username,
        groupname,
        xml_path,
        log_path,
        env_file,
        root_password="",
        os_password="",
        is_cluster=False,
        skip_root_trust=False,
        skip_user_trust=False,
        timeout=600,
    ):
        # type: (str,str,str,str,str,str,str,str,bool,bool,bool,int) -> Tuple[str, str, int]
        """gs_preinstall 交互（纯 Python，实时输出）

        单机模式: 只需回答 create user + Password
        集群模式: 额外需要 root trust + vastbase trust 两轮密码
        """
        cmd = (
            "cd {d} && ./gs_preinstall"
            " -U {u} -G {g} -X {x}"
            " --sep-env-file={e} -l {l}"
        ).format(d=script_dir, u=username, g=groupname, x=xml_path, e=env_file, l=log_path)

        root_trust_answer = "no" if skip_root_trust else "yes"
        user_trust_answer = "no" if skip_user_trust else "yes"

        if is_cluster:
            def _password_selector(buf):
                # "Please enter password for current user[root]" → root
                # "Please enter password for current user[vastbase]" → os
                # fallback → root
                if "current user[" + username + "]" in buf:
                    return os_password or root_password
                return root_password

            prompts = [
                ("Are you sure you want to create trust for root", root_trust_answer),
                ("Are you sure you want to create the user", user_trust_answer),
                ("Password:", _password_selector),
            ]
        else:
            prompts = [
                ("Are you sure you want to create the user", "yes"),
                ("Password:", root_password),
                ("Please enter password", root_password),
            ]

        stdout, stderr, exit_code = self.ssh.execute_interactive(
            self._maybe_sudo(cmd), prompts, timeout=timeout, log_prefix="gs_preinstall"
        )

        if "Preinstallation succeeded" in stdout:
            return stdout, stderr, 0
        return stdout, stderr, exit_code

    def gs_install_interact(
        self,
        script_dir,
        xml_path,
        db_password,
        db_compatibility="A",
        encoding="UTF8",
        locale="en_US.UTF8",
        max_process_memory="12GB",
        timeout=1200,
        username="vastbase",
    ):
        # type: (str,str,str,str,str,str,str,int,str) -> Tuple[str, str, int]
        """gs_install 交互（纯 Python，实时输出）

        gs_install 必须以数据库用户（gs_preinstall 的 -U 指定，默认 vastbase）身份执行。
        username 用于 `su - <user>`，与 gs_preinstall 的 -U 保持一致。
        """
        inner_cmd = (
            'source ~/.Vastbase && cd {d} && ./gs_install'
            ' -X {x}'
            ' --gsinit-parameter=--encoding={e}'
            ' --gsinit-parameter=--locale={l}'
            ' --gsinit-parameter=--dbcompatibility={c}'
            ' --dn-guc=max_process_memory={m}'
        ).format(d=script_dir, x=xml_path, e=encoding, l=locale, c=db_compatibility, m=max_process_memory)

        cmd = 'su - {u} -c "{inner}"'.format(u=username, inner=inner_cmd)

        prompts = [
            ("Please enter password for database:", db_password),
            ("Please repeat for database:", db_password),
            ("Password:", db_password),
            ("continue", "yes"),
        ]

        stdout, stderr, exit_code = self.ssh.execute_interactive(
            self._maybe_sudo(cmd), prompts, timeout=timeout, log_prefix="gs_install"
        )

        if "Successfully installed application" in stdout:
            return stdout, stderr, 0
        return stdout, stderr, exit_code

    def run_command_as_user(self, username, command, timeout=300):
        # type: (str, str, int) -> Tuple[str, str, int]
        """以指定用户身份执行命令（v2.0.11：su 需根权限，统一走 execute_sudo）"""
        cmd = 'su - {u} -c "{c}"'.format(u=username, c=command)
        return self.ssh.execute_sudo(cmd, timeout=timeout)
