#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SSH 通用执行框架
使用 paramiko 库实现 SSH 连接和命令执行
"""

import os
import time
import warnings

warnings.filterwarnings(
    "ignore",
    message="Python 3.6 is no longer supported by the Python core team.*",
)

import paramiko
from typing import Tuple, Optional


class SSHExecutor:
    """SSH 执行器，支持密码认证和 sudo 命令"""
    
    def __init__(self, host: str, port: int = 22, username: str = "root",
                 password: str = "", pkey=None, timeout: int = 30):
        """
        初始化 SSH 执行器

        Args:
            host: 主机地址（支持 localhost/127.0.0.1 用于本地执行）
            port: SSH 端口，默认 22
            username: SSH 用户名，默认 root
            password: SSH 密码
            pkey: paramiko PKey 对象，用于密钥认证
            timeout: 连接超时时间（秒），默认 30
        """
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.pkey = pkey
        self.timeout = timeout
        self.client: Optional[paramiko.SSHClient] = None
        self.sftp: Optional[paramiko.SFTPClient] = None
        
    def connect(self) -> bool:
        """
        建立 SSH 连接

        Returns:
            bool: 连接成功返回 True，否则返回 False

        失败时把 paramiko 的具体异常（认证失败/网络不通/超时/端口拒绝等）
        记入 tool.log，便于排查"连接失败"的确切原因（不再只报一句连接失败）。
        """
        try:
            self.client = paramiko.SSHClient()
            self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            self.client.connect(
                hostname=self.host,
                port=self.port,
                username=self.username,
                password=self.password if not self.pkey else None,
                pkey=self.pkey,
                timeout=self.timeout,
                allow_agent=False,
                look_for_keys=False
            )
            return True
        except Exception as e:
            import traceback
            # 延迟导入避免循环依赖（utils.logger 不依赖 core）
            try:
                from utils.logger import get_tool_logger
                # 诊断：cryptography 加载状态 + paramiko 支持的 host key 算法
                diag = []
                try:
                    import cryptography
                    diag.append("cryptography={} OK".format(getattr(cryptography, '__version__', '?')))
                except Exception as ce:
                    diag.append("cryptography IMPORT FAILED: {}".format(ce))
                try:
                    from paramiko.transport import Transport
                    factory = getattr(Transport, '_server_key_factory', None)
                    if factory:
                        diag.append("paramiko支持的host key: {}".format(list(factory.keys())))
                    else:
                        diag.append("paramiko _server_key_factory 为空（可能cryptography未加载导致所有key class import失败）")
                except Exception as te:
                    diag.append("paramiko transport检查失败: {}".format(te))
                # IncompatiblePeer 特诊：服务器 OpenSSH 太老（只支持 ssh-rsa/ssh-dss SHA-1），
                # paramiko 5.0 移除了 SHA-1 支持。建议服务器加 ECDSA host key。
                if type(e).__name__ == "IncompatiblePeer":
                    diag.append(
                        "★根因可能是服务器OpenSSH太老(<6.5,只提供ssh-rsa/ssh-dss SHA-1)，"
                        "paramiko 5.0不支持SHA-1。建议服务器执行: "
                        "ssh-keygen -t ecdsa -f /etc/ssh/ssh_host_ecdsa_key -N ''; "
                        "echo 'HostKey /etc/ssh/ssh_host_ecdsa_key' >> /etc/ssh/sshd_config; "
                        "service sshd restart"
                    )
                get_tool_logger().error(
                    f"SSH 连接失败（工具层）host={self.host}:{self.port} user={self.username} "
                    f"异常类型={type(e).__name__} 详情={e}\n诊断: {' | '.join(diag)}\n{traceback.format_exc()}"
                )
            except Exception:
                pass  # logger 自身不可用时回退到 print，绝不影响连接流程
            print(f"SSH 连接失败: {type(e).__name__}: {e}")
            return False
    
    def disconnect(self) -> None:
        """关闭 SSH 连接"""
        if self.sftp:
            self.sftp.close()
            self.sftp = None
        if self.client:
            self.client.close()
            self.client = None
    
    def _get_sftp(self) -> paramiko.SFTPClient:
        """
        获取 SFTP 客户端
        
        Returns:
            paramiko.SFTPClient: SFTP 客户端
        """
        if not self.sftp:
            if not self.client:
                self.connect()
            self.sftp = self.client.open_sftp()
        return self.sftp
    
    def upload_file(self, local_path: str, remote_path: str, 
                    timeout: int = 300) -> Tuple[str, str, int]:
        """
        上传文件到远程主机
        
        Args:
            local_path: 本地文件路径
            remote_path: 远程目标路径
            timeout: 超时时间（秒），默认 300
            
        Returns:
            Tuple[str, str, int]: (stdout, stderr, exit_code)
        """
        try:
            if not self.client:
                if not self.connect():
                    return "", "SSH 连接未建立", -1
            
            # 确保远程目录存在
            remote_dir = os.path.dirname(remote_path)
            if remote_dir:
                self.execute_sudo(f"mkdir -p {remote_dir}")
            
            # 获取文件大小用于进度显示
            file_size = os.path.getsize(local_path)
            transferred = [0]  # 使用列表便于回调修改
            
            def callback(transferred_bytes, total_bytes):
                transferred[0] = transferred_bytes
                if transferred_bytes % (100 * 1024 * 1024) == 0:  # 每 100MB 输出一次
                    percent = (transferred_bytes / total_bytes * 100) if total_bytes > 0 else 0
                    print(f"上传进度: {percent:.1f}% ({transferred_bytes / 1024 / 1024:.2f} MB / {total_bytes / 1024 / 1024:.2f} MB)")
            
            # 使用 SFTP 上传
            sftp = self._get_sftp()
            if self.username == "root":
                sftp.put(local_path, remote_path, callback=callback)
            else:
                # v2.0.11：非 root 登录（堡垒机禁 root）无权直写目标目录，
                # 先传 /tmp 中转再 sudo mv（mv 跨文件系统自动回退 cp+rm）
                tmp_path = "/tmp/.vb_upload_{}".format(
                    os.path.basename(remote_path).replace("/", "_")
                )
                sftp.put(local_path, tmp_path, callback=callback)
                out, err, rc = self.execute_sudo(f"mv -f {tmp_path} {remote_path}")
                if rc != 0:
                    self.execute_sudo(f"rm -f {tmp_path}")
                    return "", f"上传失败(sudo mv): {err or out}", -1

            # 设置文件权限
            self.execute_sudo(f"chmod 644 {remote_path}")
            
            return f"文件已上传: {remote_path}", "", 0
            
        except Exception as e:
            return "", f"上传失败: {str(e)}", -1

    def download_file(self, remote_path: str, local_path: str,
                      timeout: int = 300) -> Tuple[str, str, int]:
        """从远程主机下载文件"""
        try:
            if not self.client:
                if not self.connect():
                    return "", "SSH 连接未建立", -1
            local_dir = os.path.dirname(local_path)
            if local_dir:
                os.makedirs(local_dir, exist_ok=True)
            sftp = self._get_sftp()
            sftp.get(remote_path, local_path)
            return f"文件已下载: {local_path}", "", 0
        except Exception as e:
            return "", f"下载失败: {str(e)}", -1

    @staticmethod
    def _log_result(cmd: str, stdout_str: str, stderr_str: str, exit_code: int):
        from utils.logger import get_logger
        logger = get_logger()
        logger.debug("[command] cmd={} rc={}".format(cmd.strip(), exit_code))
        logger.debug("[command] stdout={}".format(stdout_str.strip()))
        logger.debug("[command] stderr={}".format(stderr_str.strip()))

    def execute(self, cmd: str, timeout: Optional[int] = None) -> Tuple[str, str, int]:
        """
        执行命令并返回结果
        """
        if not self.client:
            if not self.connect():
                return "", "SSH 连接未建立", -1

        try:
            exec_timeout = timeout if timeout else self.timeout
            stdin, stdout, stderr = self.client.exec_command(cmd, timeout=exec_timeout)

            stdout_str = stdout.read().decode('utf-8', errors='replace')
            stderr_str = stderr.read().decode('utf-8', errors='replace')
            exit_code = stdout.channel.recv_exit_status()

            self._log_result(cmd, stdout_str, stderr_str, exit_code)
            return stdout_str, stderr_str, exit_code
        except Exception as e:
            self._log_result(cmd, "", str(e), -1)
            return "", str(e), -1

    def execute_sudo(self, cmd: str, sudo_password: Optional[str] = None,
                     timeout: Optional[int] = None) -> Tuple[str, str, int]:
        """
        执行 sudo 命令，自动处理密码输入。

        v2.0.11：整条命令包 `sudo -S bash -c '<cmd>'`（shlex.quote 安全引用）。
        此前 `sudo -S A | B` 只提权管道左侧——root 登录无感，非 root 登录
        （堡垒机禁 root 场景）时 B 在登录用户 shell 里跑：无权限 + PATH 缺
        /usr/sbin（chpasswd/useradd 等 not found，实测 25 机 ops 账户复现）。
        bash -c 包装后管道/重定向/&&/here-doc 全部在提权 shell（sudo
        secure_path 含 sbin）中执行，两种登录形态行为一致。
        """
        import shlex
        password = sudo_password if sudo_password else self.password
        sudo_cmd = "sudo -S bash -c {}".format(shlex.quote(cmd))

        if not self.client:
            if not self.connect():
                return "", "SSH 连接未建立", -1

        try:
            exec_timeout = timeout if timeout else self.timeout
            stdin, stdout, stderr = self.client.exec_command(sudo_cmd, timeout=exec_timeout)

            if password:
                stdin.write(f"{password}\n")
                stdin.flush()

            stdout_str = stdout.read().decode('utf-8', errors='replace')
            stderr_str = stderr.read().decode('utf-8', errors='replace')
            exit_code = stdout.channel.recv_exit_status()

            self._log_result(cmd, stdout_str, stderr_str, exit_code)
            return stdout_str, stderr_str, exit_code
        except Exception as e:
            self._log_result(cmd, "", str(e), -1)
            return "", str(e), -1

    def execute_interactive(self, cmd, prompts, timeout=600, log_prefix=""):
        # type: (str, list, int, str) -> Tuple[str, str, int]
        """
        执行交互式命令，实时流式输出并自动应答。

        Args:
            cmd: 要执行的 shell 命令
            prompts: [(pattern, response), ...] 应答规则列表
            timeout: 总超时（秒）
            log_prefix: 每行日志前缀，空则不实时打印

        Returns:
            (full_stdout, stderr_str, exit_code)
        """
        if not self.client:
            if not self.connect():
                return "", "SSH 连接未建立", -1

        full_output = []
        exit_code = -1
        try:
            stdin, stdout, stderr = self.client.exec_command(
                cmd, timeout=timeout, get_pty=True
            )
            channel = stdout.channel
            channel.set_combine_stderr(True)

            buf = ""
            deadline = time.time() + timeout

            while True:
                if time.time() > deadline:
                    channel.close()
                    return "".join(full_output), "command timed out", -1

                if channel.recv_ready():
                    data = channel.recv(4096).decode("utf-8", errors="replace")
                    if not data:
                        break
                    buf += data
                    full_output.append(data)

                    if log_prefix:
                        from utils.logger import get_logger
                        _lg = get_logger()
                        for line in data.splitlines():
                            if line.strip():
                                _lg.info("[{}] {}".format(log_prefix, line))

                    for pattern, response in prompts:
                        if pattern in buf:
                            actual = response(buf) if callable(response) else response
                            stdin.write(actual + "\n")
                            stdin.flush()
                            idx = buf.index(pattern) + len(pattern)
                            buf = buf[idx:]
                            break

                elif channel.exit_status_ready():
                    while channel.recv_ready():
                        data = channel.recv(4096).decode("utf-8", errors="replace")
                        if data:
                            full_output.append(data)
                            if log_prefix:
                                from utils.logger import get_logger
                                _lg = get_logger()
                                for line in data.splitlines():
                                    if line.strip():
                                        _lg.info("[{}] {}".format(log_prefix, line))
                    exit_code = channel.recv_exit_status()
                    break
                else:
                    time.sleep(0.1)

        except Exception as e:
            return "".join(full_output) if full_output else "", str(e), -1

        return "".join(full_output), "", exit_code

    def __enter__(self):
        """上下文管理器入口"""
        self.connect()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口"""
        self.disconnect()
        return False


class DbUserExecutor:
    """基于 root SSH + su 切换的 dbuser 执行器。

    复用已连接的 root SSH 会话，通过 `su - <username> -c '<cmd>'` 执行命令，
    不再单独 SSH 登录 dbuser——彻底消除对 dbuser 密码（OS_PASSWORD）的依赖。
    避免预建用户密码不可知、gs_preinstall 设的密码与配置不一致、faillock 锁定等
    导致的 "dbuser SSH 连接失败: AuthenticationException"。

    接口与 SSHExecutor.execute/disconnect 兼容，可无缝替换原 dbuser_ssh。
    """

    def __init__(self, root_ssh, username, logger=None):
        self.root_ssh = root_ssh
        self.username = username
        self.logger = logger
        # 兼容字段：部分调用方读取 host/port（如 cluster_switchover_test）
        self.host = root_ssh.host
        self.port = root_ssh.port

    def execute(self, cmd, timeout=None):
        """以 dbuser 身份执行命令（提权 + su - <user> -c）。

        v2.0.11：改走 execute_sudo（sudo -S su - ...）。root 登录时 sudo 免密
        直接通过；非 root 登录（堡垒机禁 root 场景）时 sudo 提权后再 su，
        两种形态同一条链路。su 需要根权限，裸 execute 在非 root 下会卡密码。
        用 shlex.quote 安全包裹命令，处理含双引号/单引号/&&/here-doc 等特殊字符。
        返回 (stdout, stderr, exit_code)，与 SSHExecutor.execute 一致。
        """
        import shlex
        wrapped = "su - {} -c {}".format(shlex.quote(self.username), shlex.quote(cmd))
        return self.root_ssh.execute_sudo(wrapped, timeout=timeout)

    def disconnect(self):
        """复用 root 连接，无需单独断开（no-op）。"""
        pass


def connect_dbuser(ssh_executor, username, config, logger):
    """
    获取 dbuser 执行器（复用 root SSH + su 切换，不单独 SSH 登录 dbuser）。

    设计变更（2026-06-18）：不再单独 SSH 登录 vastbase 用户，而是复用已连接的
    root 会话，通过 `su - <username> -c` 执行命令。彻底消除对 dbuser 密码
    （OS_PASSWORD）的依赖——客户环境的 dbuser 密码不可知（预建/gs_preinstall
    设置），单独 SSH 必然 AuthenticationException。root 密码是用户输入的、已验证可用。

    Args:
        ssh_executor: root SSH 会话（已连接）
        username: dbuser 用户名
        config: 配置字典（保留参数兼容，不再使用 OS_PASSWORD）
        logger: 日志实例

    Returns:
        DbUserExecutor: 基于 root+su 的 dbuser 执行器
    """
    return DbUserExecutor(ssh_executor, username, logger)
