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

    def gs_preinstall_interact(
        self,
        script_dir,
        username,
        groupname,
        xml_path,
        log_path,
        env_file,
        user_password="Vastbase@123",
        timeout=600,
    ):
        # type: (str,str,str,str,str,str,str,int) -> Tuple[str, str, int]
        """gs_preinstall 交互（纯 Python，实时输出）"""
        cmd = (
            "cd {script_dir} && ./gs_preinstall"
            " -U {username} -G {groupname} -X {xml_path}"
            " --sep-env-file={env_file} -l {log_path}"
        ).format(
            script_dir=script_dir,
            username=username,
            groupname=groupname,
            xml_path=xml_path,
            env_file=env_file,
            log_path=log_path,
        )

        prompts = [
            ("Are you sure you want to create the user", "yes"),
            ("Password:", user_password),
            ("Please enter password", user_password),
        ]

        stdout, stderr, exit_code = self.ssh.execute_interactive(
            cmd, prompts, timeout=timeout, log_prefix="gs_preinstall"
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
    ):
        # type: (str,str,str,str,str,str,str,int) -> Tuple[str, str, int]
        """gs_install 交互（纯 Python，实时输出）"""
        inner_cmd = (
            'source ~/.Vastbase && cd {script_dir} && ./gs_install'
            ' -X {xml_path}'
            ' --gsinit-parameter=--encoding={encoding}'
            ' --gsinit-parameter=--locale={locale}'
            ' --gsinit-parameter=--dbcompatibility={compat}'
            ' --dn-guc=max_process_memory={mem}'
        ).format(
            script_dir=script_dir,
            xml_path=xml_path,
            encoding=encoding,
            locale=locale,
            compat=db_compatibility,
            mem=max_process_memory,
        )

        cmd = 'su - {username} -c "{inner}"'.format(
            username="vastbase", inner=inner_cmd
        )

        prompts = [
            ("Please enter password for database:", db_password),
            ("Please repeat for database:", db_password),
            ("Password:", db_password),
            ("continue", "yes"),
        ]

        stdout, stderr, exit_code = self.ssh.execute_interactive(
            cmd, prompts, timeout=timeout, log_prefix="gs_install"
        )

        if "Successfully installed application" in stdout:
            return stdout, stderr, 0
        return stdout, stderr, exit_code

    def run_command_as_user(self, username, command, timeout=300):
        # type: (str, str, int) -> Tuple[str, str, int]
        """以指定用户身份执行命令"""
        cmd = 'su - {username} -c "{command}"'.format(
            username=username, command=command
        )
        return self.ssh.execute(cmd, timeout=timeout)
