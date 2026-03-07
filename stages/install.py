#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
核心安装流程模块
参考 auto_install.sh 中的 has_db_install() 函数（模式3）
"""

import os
from typing import Dict, Optional
from core.command_runner import CommandRunner
from core.expect_handler import ExpectHandler
from utils.logger import get_logger
from utils.file_transfer import FileTransfer


class Installer:
    """核心安装流程"""
    
    def __init__(self, ssh_executor, config: dict, project_root: str = None):
        """
        初始化安装器
        
        Args:
            ssh_executor: SSH 执行器实例
            config: 配置字典
            project_root: 项目根目录（用于定位本地 packages）
        """
        self.ssh = ssh_executor
        self.config = config
        self.cmd = CommandRunner(ssh_executor)
        self.expect = ExpectHandler(ssh_executor)
        self.logger = get_logger()
        self.file_transfer = FileTransfer(ssh_executor, project_root)
        
        # 从配置中提取常用变量
        self.username = config.get('USERNAME', 'vastbase')
        self.groupname = config.get('GROUPNAME', 'vastbase')
        self.db_password = config.get('DB_PASSWORD', 'Vastbase@123')
        self.db_compatibility = config.get('DB_COMPATIBILITY', 'A')
        self.pgport = config.get('PGPORT', '5432')
        self.data_dir = config.get('DATA_DIR', '/data/vastbase')
        self.backup_dir = config.get('BACKUP_DIR', '/backup/vastbase')
        self.home_site = config.get('HOME_SITE', '/home/vastbase')
        self.soft_site = config.get('SOFT_SITE', '/soft/vastbase')
        self.tool_site = config.get('TOOL_SITE', '/tool/vastbase')
        self.has_site = config.get('HAS_SITE', '/data/has')
        self.cluster_ip = config.get('CLUSTER_IP', '127.0.0.1')
        self.package_normal = config.get('PACKAGE_NORMAL', '')
        self.package_has = config.get('PACKAGE_HAS', '')
        self.license_file = config.get('LICENSE_FILE', '')
    
    def configure_hostname(self, hostname: str = "vdb1") -> bool:
        """
        配置主机名
        
        Args:
            hostname: 主机名
            
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始配置主机名...")
        
        # 获取当前主机名
        stdout, stderr, code = self.ssh.execute("hostname")
        current_hostname = stdout.strip()
        
        if current_hostname == hostname:
            self.logger.info(f"主机名已正确设置: {hostname}")
            return True
        
        # 设置主机名
        self.ssh.execute_sudo(f"hostnamectl set-hostname {hostname}")
        
        # 添加 hosts 条目
        stdout, stderr, code = self.ssh.execute(f"grep '{hostname}' /etc/hosts")
        if code != 0:
            self.ssh.execute_sudo(f"echo '127.0.0.1 {hostname}' >> /etc/hosts")
        
        self.logger.info(f"主机名已设置为: {hostname}")
        return True
    
    def cleanup_old_installation(self) -> bool:
        """
        清理旧安装（调用 has_clear_db 逻辑）
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始清理旧安装...")
        
        # 壜止服务
        stdout, stderr, code = self.ssh.execute("systemctl is-active vastbase")
        if code == 0:
            self.ssh.execute_sudo("systemctl stop vastbase")
            self.logger.info("vastbase 服务已停止")
        
        stdout, stderr, code = self.ssh.execute("systemctl is-enabled vastbase")
        if code == 0:
            self.ssh.execute_sudo("systemctl disable vastbase")
            self.logger.info("vastbase 服务已禁用")
        
        # 删除服务文件
        service_file = "/usr/lib/systemd/system/vastbase.service"
        stdout, stderr, code = self.ssh.execute(f"test -f {service_file}")
        if code == 0:
            self.ssh.execute_sudo(f"rm -f {service_file}")
            self.ssh.execute_sudo("systemctl daemon-reload")
            self.logger.info("服务文件已删除")
        
        # 清理进程
        processes = ["om_monitor", "has_agent", "has_server", "gaussdb"]
        for proc in processes:
            self.ssh.execute_sudo(f"pkill -9 {proc}")
        
        # 清理目录
        dirs_to_clean = [
            self.data_dir,
            self.home_site,  # 符号链接，gs_preinstall 要求删除
            self.soft_site,
            self.has_site,
            self.tool_site
        ]
        
        for dir_path in dirs_to_clean:
            stdout, stderr, code = self.ssh.execute(f"test -d {dir_path}")
            if code == 0:
                self.ssh.execute_sudo(f"rm -rf {dir_path}/*")
                self.logger.info(f"已清理目录: {dir_path}")
        
        # 清理用户目录
        if self.username:
            self.ssh.execute_sudo(f"rm -rf /home/{self.username}/*")
        
        self.logger.info("旧安装清理完成")
        return True
    
    def create_user_and_directories(self) -> bool:
        """
        创建用户和目录
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始创建用户和目录...")
        
        # 创建组
        stdout, stderr, code = self.ssh.execute(f"getent group {self.groupname}")
        if code != 0:
            self.ssh.execute_sudo(f"groupadd {self.groupname}")
            self.logger.info(f"组 {self.groupname} 已创建")
        
        # 创建用户
        stdout, stderr, code = self.ssh.execute(f"id {self.username}")
        if code != 0:
            self.ssh.execute_sudo(
                f"useradd -m -g {self.groupname} -s /bin/bash {self.username}"
            )
            self.logger.info(f"用户 {self.username} 已创建")
            
            # 设置密码
            self.ssh.execute_sudo(f"echo '{self.username}:{self.db_password}' | chpasswd")
            self.logger.info(f"用户 {self.username} 密码已设置")
        
        # 创建目录（注意：home_site 由 gs_preinstall 创建为符号链接，不要预先创建）
        dirs_to_create = [
            (self.data_dir, "700"),
            (self.backup_dir, "700"),
            # (self.home_site, "700"),  # 由 gs_preinstall 创建，跳过
            (self.soft_site, "700"),
            (self.tool_site, "700"),
            (self.has_site, "700"),
            f"{self.backup_dir}/core_pattern",
            f"{self.backup_dir}/archive_wals"
        ]
        
        for dir_info in dirs_to_create:
            if isinstance(dir_info, tuple):
                dir_path, mode = dir_info
            else:
                dir_path = dir_info
                mode = "700"
            
            self.cmd.mkdir(dir_path, mode=mode, sudo=True)
            self.cmd.chown(dir_path, self.username, self.groupname, sudo=True)
            self.logger.info(f"目录 {dir_path} 已创建")
        
        self.logger.info("用户和目录创建完成")
        return True
    
    def extract_packages(self) -> bool:
        """
        解压安装包（HAS+普通包模式）
        
        改造：本地 packages → SFTP 上传 → 远程解压
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始解压安装包...")
        
        # 检查本地安装包
        if not self.package_normal or not self.package_has:
            self.logger.error("未配置安装包路径")
            return False
        
        # 检查本地文件是否存在
        if not self.file_transfer.check_local_file(self.package_normal):
            self.logger.error(f"本地安装包不存在: {self.package_normal}")
            return False
        
        if not self.file_transfer.check_local_file(self.package_has):
            self.logger.error(f"本地安装包不存在: {self.package_has}")
            return False
        
        # 创建远程目标目录
        self.cmd.mkdir(self.soft_site, sudo=True)
        
        # 上传安装包到目标机器
        self.logger.info("上传安装包到目标机器...")
        if not self.file_transfer.upload_package(self.package_has, self.soft_site):
            self.logger.error("HAS 包上传失败")
            return False
        
        
        if not self.file_transfer.upload_package(self.package_normal, self.soft_site):
            self.logger.error("Vastbase 包上传失败")
            return False
        
        # 解压外层 Vastbase-G100 包
        self.logger.info("解压外层安装包...")
        stdout, stderr, code = self.ssh.execute_sudo(f"bash -c 'cd {self.soft_site} && tar -zxf Vastbase-G100*.tar.gz'", timeout=120)
        if code != 0:
            self.logger.error(f"解压外层安装包失败: {stderr}")
            return False
        
        
        # 解压内层 Vastbase-G100 包（在 vastbase-installer 目录里）
        self.logger.info("解压内层 Vastbase 包...")
        stdout, stderr, code = self.ssh.execute_sudo(
            f"bash -c 'cd {self.soft_site} && tar -zxf ./vastbase-installer/Vastbase-G100*.tar.gz -C vastbase-installer/'",
            timeout=120
        )
        if code != 0:
            self.logger.error(f"解压内层 Vastbase 包失败: {stderr}")
            return False
        
        
        # 解压 HAS 包
        self.logger.info("解压 HAS 包...")
        stdout, stderr, code = self.ssh.execute_sudo(
            f"bash -c 'cd {self.soft_site} && tar -zxf ./HAS-G100*.tar.gz -C vastbase-installer/'",
            timeout=60
        )
        if code != 0:
            self.logger.error(f"解压 HAS 包失败: {stderr}")
            return False
        
        
        # 解压内层 Vastbase-HAS 包
        self.logger.info("解压内层 HAS 包...")
        stdout, stderr, code = self.ssh.execute_sudo(
            f"bash -c 'cd {self.soft_site} && tar -zxf ./vastbase-installer/Vastbase-HAS*.tar.gz -C vastbase-installer/'",
            timeout=60
        )
        if code != 0:
            self.logger.error(f"解压内层 HAS 包失败: {stderr}")
            return False
        
        # 清理重复文件
        self.ssh.execute_sudo(f"rm -f {self.soft_site}/vastbase-installer/Vastbase-HAS*64bit.*")
        
        # 重命名文件并解压 OM 包（包含 script 目录）
        self.logger.info("重命名安装文件并解压 OM 包...")
        
        # 分步执行，便于调试
        # 1. 查找 .tar.bz2 文件
        stdout, stderr, code = self.ssh.execute(
            f"ls {self.soft_site}/vastbase-installer/*.tar.bz2 2>/dev/null || echo 'NOT_FOUND'"
        )
        if "NOT_FOUND" in stdout or code != 0:
            self.logger.error(f"未找到 .tar.bz2 文件")
            self.logger.error(f"目录内容: {stdout}")
            return False
        
        
        bz2_file = stdout.strip().split('\n')[0]
        ref_prefix = bz2_file.replace('.tar.bz2', '').split('/')[-1]
        self.logger.info(f"找到包: {ref_prefix}")
        
        # 2. 重命名文件（使用双引号括起文件名，避免括号问题）
        # 注意：glob 模式需要在 bash -c 中正确展开
        rename_script = f'''
cd {self.soft_site}/vastbase-installer
REF_PREFIX=$(ls Vastbase-G100-*.tar.bz2 | sed "s/\.tar\.bz2$//")
if [ -f Symbols-Vastbase-HAS-*-cm.tar.gz ]; then
    mv Symbols-Vastbase-HAS-*-cm.tar.gz "${{REF_PREFIX}}-cm-symbol.tar.gz"
fi
if [ -f Vastbase-HAS-*-cm.tar.gz ]; then
    mv Vastbase-HAS-*-cm.tar.gz "${{REF_PREFIX}}-cm.tar.gz"
fi
if [ -f Vastbase-HAS-*-om.sha256 ]; then
    mv Vastbase-HAS-*-om.sha256 "${{REF_PREFIX}}-om.sha256"
fi
if [ -f Vastbase-HAS-*-om.tar.gz ]; then
    mv Vastbase-HAS-*-om.tar.gz "${{REF_PREFIX}}-om.tar.gz"
fi
echo "重命名完成"
'''
        stdout, stderr, code = self.ssh.execute_sudo(f"bash -c '{rename_script}'", timeout=60)
        if code != 0:
            self.logger.warning(f"重命名脚本执行有警告: {stderr}")
        
        # 3. 解压 OM 包（使用 bash -c 包装，避免引号问题）
        om_tar_name = f"{ref_prefix}-om.tar.gz"
        self.logger.info(f"解压 OM 包: {om_tar_name}")
        
        # 检查文件是否存在（使用引号处理特殊字符）
        check_cmd = f'bash -c \'test -f "{self.soft_site}/vastbase-installer/{om_tar_name}" && echo EXISTS || echo NOT_FOUND\''
        stdout, stderr, code = self.ssh.execute(check_cmd)
        if "NOT_FOUND" in stdout:
            self.logger.error(f"OM 包不存在: {om_tar_name}")
            # 列出目录内容便于调试
            stdout, stderr, _ = self.ssh.execute(f"ls -la {self.soft_site}/vastbase-installer/ | grep om")
            self.logger.error(f"目录中 OM 相关文件: {stdout}")
            return False
        
        
        # 使用 bash -c 包装解压命令，用单引号处理特殊字符
        extract_cmd = f'bash -c \'cd "{self.soft_site}/vastbase-installer" && tar -zxf "{om_tar_name}"\''
        self.logger.debug(f"执行命令: {extract_cmd}")
        stdout, stderr, code = self.ssh.execute_sudo(extract_cmd, timeout=120)
        
        if code != 0:
            self.logger.error(f"解压 OM 包失败: {stderr}")
            self.logger.error(f"命令输出: {stdout}")
            return False
        
        
        # 验证 script 目录是否存在
        stdout, stderr, code = self.ssh.execute(f"test -d {self.soft_site}/vastbase-installer/script")
        if code != 0:
            self.logger.error(f"解压后未找到 script 目录")
            # 列出解压后的文件结构以便调试
            stdout, stderr, _ = self.ssh.execute(f"ls -la {self.soft_site}/vastbase-installer/")
            self.logger.error(f"目录内容: {stdout}")
            return False
        
        
        self.logger.info("安装包解压完成")
        return True
    
    def generate_xml_config(self) -> bool:
        """
        生成 XML 配置文件
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始生成 XML 配置文件...")
        
        xml_path = f"{self.soft_site}/vastbase-installer/single_node.xml"
        
        # 生成 XML 内容
        xml_content = f'''<?xml version="1.0" encoding="utf-8"?>
<ROOT>
  <CLUSTER>
    <PARAM name="clusterName" value="vastbase"/>
    <PARAM name="nodeNames" value="vdb1"/>
    <PARAM name="gaussdbAppPath" value="{self.home_site}"/>
    <PARAM name="gaussdbLogPath" value="{self.data_dir}/vblogs"/>
    <PARAM name="tmpMppdbPath" value="{self.data_dir}/tmp"/>
    <PARAM name="gaussdbToolPath" value="{self.tool_site}"/>
    <PARAM name="corePath" value="{self.backup_dir}/core_pattern"/>
    <PARAM name="backIp1s" value="{self.cluster_ip}"/>
  </CLUSTER>
  <DEVICELIST>
    <DEVICE sn="vdb1">
      <PARAM name="name" value="vdb1"/>
      <PARAM name="azName" value="AZ1"/>
      <PARAM name="azPriority" value="1"/>
      <PARAM name="backIp1" value="{self.cluster_ip}"/>
      <PARAM name="dataNum" value="1"/>
      <PARAM name="dataPortBase" value="{self.pgport}"/>
      <PARAM name="dataNode1" value="{self.data_dir}/vastdata"/>
    </DEVICE>
  </DEVICELIST>
</ROOT>
'''
        
        # 创建目录
        self.cmd.mkdir(os.path.dirname(xml_path), sudo=True)
        self.cmd.chown(os.path.dirname(xml_path), self.username, self.groupname, sudo=True)
        
        # 写入文件
        cmd = f"cat > {xml_path} << 'EOF'\n{xml_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        
        # 设置权限
        self.cmd.chown(xml_path, self.username, self.groupname, sudo=True)
        
        self.logger.info(f"XML 配置文件已生成: {xml_path}")
        return True
    
    def upload_license(self) -> bool:
        """
        上传许可证（从本地 packages 上传）
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始上传许可证...")
        
        if not self.license_file:
            self.logger.warning("未配置许可证文件，将使用临时许可证")
            return True
        
        # 检查本地许可证文件
        if not self.file_transfer.check_local_file(self.license_file):
            self.logger.warning(f"本地许可证文件不存在: {self.license_file}")
            return True
        
        # 创建许可证目录
        license_dir = f"{self.soft_site}/vastbase-installer/license"
        self.cmd.mkdir(license_dir, sudo=True)
        
        # 上传许可证
        if not self.file_transfer.upload_package(self.license_file, license_dir):
            self.logger.error("许可证上传失败")
            return False
        
        
        # 关键：修复许可证目录权限，确保 gs_install 可以复制
        self.ssh.execute_sudo(f"chmod 755 {license_dir}")
        self.ssh.execute_sudo(f"chmod 644 {license_dir}/*")
        self.cmd.chown(license_dir, self.username, self.groupname, recursive=True, sudo=True)
        
        # 删除目标 .license（如果存在），避免复制冲突
        self.ssh.execute_sudo(f"rm -rf /home/{self.username}/.license")
        
        self.logger.info("许可证文件已部署")
        return True
    
    def run_preinstall(self) -> bool:
        """
        执行 gs_preinstall (expect 交互)
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始执行预安装...")
        
        script_dir = f"{self.soft_site}/vastbase-installer/script"
        xml_path = f"{self.soft_site}/vastbase-installer/single_node.xml"
        log_path = f"{self.soft_site}/install.log"
        env_file = f"/home/{self.username}/.Vastbase"
        
        # 检查脚本目录
        stdout, stderr, code = self.ssh.execute(f"test -d {script_dir}")
        if code != 0:
            self.logger.error(f"未找到预安装脚本目录: {script_dir}")
            return False
        
        
        # 切换到脚本目录并执行预安装
        preinstall_cmd = f"cd {script_dir} && ./gs_preinstall -U {self.username} -G {self.groupname} -X {xml_path} --sep-env-file={env_file} -l {log_path}"
        
        # 使用 expect 处理交互
        stdout, stderr, code = self.expect.gs_preinstall_interact(
            script_dir=script_dir,
            username=self.username,
            groupname=self.groupname,
            xml_path=xml_path,
            log_path=log_path,
            env_file=env_file,
            user_password=self.db_password,
            timeout=600
        )
        
        if code != 0:
            self.logger.error(f"预安装失败: {stderr}")
            return False
        
        
        self.logger.info("预安装完成")
        return True
    
    def run_install(self) -> bool:
        """
        执行 gs_install (expect 交互)
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始执行数据库安装...")
        
        script_dir = f"{self.soft_site}/vastbase-installer/script"
        xml_path = f"{self.soft_site}/vastbase-installer/single_node.xml"
        
        # 检查脚本目录
        stdout, stderr, code = self.ssh.execute(f"test -d {script_dir}")
        if code != 0:
            self.logger.error(f"未找到安装脚本目录: {script_dir}")
            return False
        
        
        # 使用 expect 处理交互
        stdout, stderr, code = self.expect.gs_install_interact(
            script_dir=script_dir,
            xml_path=xml_path,
            db_password=self.db_password,
            db_compatibility=self.db_compatibility
            encoding="UTF8"
            locale="en_US.UTF8"
            max_process_memory="12GB"
            timeout=1200
        )
        
        if code != 0:
            self.logger.error(f"数据库安装失败: {stderr}")
            return False
        
        # 等待服务启动
        self.logger.info("等待数据库服务启动...")
        import time
        time.sleep(10)
        
        # 验证数据目录
        stdout, stderr, code = self.ssh.execute(f"test -d {self.data_dir}/vastdata/base")
        if code != 0:
            self.logger.error("数据库数据目录未正确生成")
            return False
        
        # 检查数据库状态
        stdout, stderr, code = self.expect.run_command_as_user(
            self.username,
            "source ~/.Vastbase && gs_om -t status --detail"
        )
        
        if "Unavailable" in stdout:
            self.logger.warning("数据库状态异常，尝试重启...")
            self.expect.run_command_as_user(self.username, "source ~/.Vastbase && gs_om -t restart")
        
        self.logger.info("数据库安装完成")
        return True
    
    def add_bashrc(self) -> bool:
        """
        添加环境变量到 bashrc
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("开始配置环境变量...")
        
        bashrc = f"/home/{self.username}/.bashrc"
        vastbase_rc = f"/home/{self.username}/.Vastbase"
        
        env_start = "# BEGIN Vastbase 配置"
        env_end = "# END Vastbase 配置"
        
        # 删除旧配置
        self.ssh.execute_sudo(f"sed -i '/{env_start}/,/{env_end}/d' {bashrc}")
        self.ssh.execute_sudo(f"sed -i '/{env_start}/,/{env_end}/d' {vastbase_rc}")
        
        # 添加新配置到 .bashrc
        bashrc_content = f'''{env_start}
source {vastbase_rc}
{env_end}
'''
        cmd = f"cat >> {bashrc} << 'EOF'\n{bashrc_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        self.ssh.execute_sudo(f"chown {self.username}:{self.username} {bashrc}")
        
        # 添加新配置到 .Vastbase
        vastbase_content = f'''{env_start}
export LANG=en_US.UTF-8
{env_end}
'''
        cmd = f"cat >> {vastbase_rc} << 'EOF'\n{vastbase_content}\nEOF"
        self.ssh.execute_sudo(cmd)
        self.ssh.execute_sudo(f"chown {self.username}:{self.username} {vastbase_rc}")
        
        self.logger.info("环境变量配置完成")
        return True
    
    def run(self) -> bool:
        """
        执行完整安装流程
        
        Returns:
            bool: 成功返回 True
        """
        self.logger.info("=" * 60)
        self.logger.info("开始执行核心安装流程")
        self.logger.info("=" * 60)
        
        steps = [
            ("配置主机名", self.configure_hostname),
            ("清理旧安装", self.cleanup_old_installation)
            ("创建用户和目录", self.create_user_and_directories)
            ("解压安装包", self.extract_packages)
            ("生成 XML 配置", self.generate_xml_config)
            ("上传许可证", self.upload_license),
            ("执行预安装", self.run_preinstall),
            ("执行数据库安装", self.run_install),
            ("配置环境变量", self.add_bashrc)
        ]
        
        for step_name, step_func in steps:
            self.logger.info(f"========== {step_name} ==========")
            if not step_func():
                self.logger.error(f"{step_name} 失败")
                return False
        
        self.logger.info("=" * 60)
        self.logger.info("核心安装流程完成")
        self.logger.info("=" * 60)
        
        return True
EOF
