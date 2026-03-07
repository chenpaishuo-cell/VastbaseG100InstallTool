#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
简化版模式3测试脚本
只测试核心安装流程（不执行实际安装）
"""

import argparse
import sys
import os
from pathlib import Path

# 添加项目根目录到路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.ssh_executor import SSHExecutor
from utils.logger import get_logger


class Mode3SimpleTest:
    """简化版模式3测试器"""
    
    def __init__(self, host: str, port: int, user: str, password: str, dry_run: bool = True):
        """
        初始化测试器
        
        Args:
            host: SSH主机地址
            port: SSH端口
            user: SSH用户名
            password: SSH密码
            dry_run: 是否只打印命令不执行
        """
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.dry_run = dry_run
        
        self.logger = get_logger(level="DEBUG")
        self.ssh = None
        
        # 模拟配置
        self.config = {
            'USERNAME': 'vastbase',
            'GROUPNAME': 'vastbase',
            'DB_PASSWORD': 'Vastbase@123',
            'PGPORT': '5432',
            'DATA_DIR': '/data/vastbase',
            'BACKUP_DIR': '/backup/vastbase',
            'HOME_SITE': '/home/vastbase',
            'SOFT_SITE': '/soft/vastbase',
            'TOOL_SITE': '/tool/vastbase',
            'HAS_SITE': '/data/has',
            'CLUSTER_IP': host
        }
        
        # 命令列表（用于 dry-run）
        self.commands = []
    
    def add_command(self, description: str, command: str):
        """添加命令到列表"""
        self.commands.append({
            'description': description,
            'command': command
        })
        self.logger.info(f"[DRY-RUN] {description}")
        self.logger.debug(f"  命令: {command}")
    
    def test_ssh_connection(self) -> bool:
        """测试SSH连接"""
        self.logger.info("=" * 60)
        self.logger.info("测试 1: SSH 连接")
        self.logger.info("=" * 60)
        
        try:
            self.ssh = SSHExecutor(
                host=self.host,
                port=self.port,
                username=self.user,
                password=self.password
            )
            
            if not self.ssh.connect():
                self.logger.error("SSH 连接失败")
                return False
            
            self.logger.info(f"SSH 连接成功: {self.host}:{self.port}")
            
            # 测试执行命令
            stdout, stderr, exit_code = self.ssh.execute("echo 'SSH 连接测试成功'")
            if exit_code == 0:
                self.logger.info(f"命令执行成功: {stdout.strip()}")
            else:
                self.logger.error(f"命令执行失败: {stderr}")
                return False
            
            return True
            
        except Exception as e:
            self.logger.error(f"SSH 连接异常: {e}")
            return False
    
    def test_hostname_config(self) -> bool:
        """测试主机名配置"""
        self.logger.info("\n" + "=" * 60)
        self.logger.info("测试 2: 配置主机名")
        self.logger.info("=" * 60)
        
        hostname = "vdb1"
        
        if self.dry_run:
            # 只打印命令
            self.add_command(
                "获取当前主机名",
                "hostname"
            )
            self.add_command(
                f"设置主机名为 {hostname}",
                f"hostnamectl set-hostname {hostname}"
            )
            self.add_command(
                "添加 hosts 条目",
                f"echo '127.0.0.1 {hostname}' >> /etc/hosts"
            )
            return True
        else:
            # 实际执行
            stdout, stderr, code = self.ssh.execute("hostname")
            current_hostname = stdout.strip()
            
            if current_hostname == hostname:
                self.logger.info(f"主机名已正确设置: {hostname}")
                return True
            
            self.ssh.execute_sudo(f"hostnamectl set-hostname {hostname}")
            self.logger.info(f"主机名已设置为: {hostname}")
            return True
    
    def test_user_and_directories(self) -> bool:
        """测试用户和目录创建"""
        self.logger.info("\n" + "=" * 60)
        self.logger.info("测试 3: 创建用户和目录")
        self.logger.info("=" * 60)
        
        username = self.config['USERNAME']
        groupname = self.config['GROUPNAME']
        
        if self.dry_run:
            # 只打印命令
            self.add_command(
                f"检查组 {groupname} 是否存在",
                f"getent group {groupname}"
            )
            self.add_command(
                f"创建组 {groupname}",
                f"groupadd {groupname}"
            )
            self.add_command(
                f"检查用户 {username} 是否存在",
                f"id {username}"
            )
            self.add_command(
                f"创建用户 {username}",
                f"useradd -m -g {groupname} -s /bin/bash {username}"
            )
            self.add_command(
                f"设置用户 {username} 密码",
                f"echo '{username}:Vastbase@123' | chpasswd"
            )
            
            # 目录创建命令
            dirs = [
                self.config['DATA_DIR'],
                self.config['BACKUP_DIR'],
                self.config['HOME_SITE'],
                self.config['SOFT_SITE'],
                self.config['TOOL_SITE'],
                self.config['HAS_SITE'],
                f"{self.config['BACKUP_DIR']}/core_pattern",
                f"{self.config['BACKUP_DIR']}/archive_wals"
            ]
            
            for dir_path in dirs:
                self.add_command(
                    f"创建目录 {dir_path}",
                    f"mkdir -p {dir_path} && chmod 700 {dir_path} && chown {username}:{groupname} {dir_path}"
                )
            
            return True
        else:
            # 实际执行
            # 创建组
            stdout, stderr, code = self.ssh.execute(f"getent group {groupname}")
            if code != 0:
                self.ssh.execute_sudo(f"groupadd {groupname}")
                self.logger.info(f"组 {groupname} 已创建")
            
            # 创建用户
            stdout, stderr, code = self.ssh.execute(f"id {username}")
            if code != 0:
                self.ssh.execute_sudo(
                    f"useradd -m -g {groupname} -s /bin/bash {username}"
                )
                self.ssh.execute_sudo(f"echo '{username}:Vastbase@123' | chpasswd")
                self.logger.info(f"用户 {username} 已创建")
            
            # 创建目录
            dirs = [
                self.config['DATA_DIR'],
                self.config['BACKUP_DIR'],
                self.config['HOME_SITE'],
                self.config['SOFT_SITE'],
                self.config['TOOL_SITE'],
                self.config['HAS_SITE'],
                f"{self.config['BACKUP_DIR']}/core_pattern",
                f"{self.config['BACKUP_DIR']}/archive_wals"
            ]
            
            for dir_path in dirs:
                self.ssh.execute_sudo(f"mkdir -p {dir_path}")
                self.ssh.execute_sudo(f"chmod 700 {dir_path}")
                self.ssh.execute_sudo(f"chown {username}:{groupname} {dir_path}")
                self.logger.info(f"目录 {dir_path} 已创建")
            
            return True
    
    def test_xml_config_generation(self) -> bool:
        """测试XML配置文件生成"""
        self.logger.info("\n" + "=" * 60)
        self.logger.info("测试 4: 生成 XML 配置文件")
        self.logger.info("=" * 60)
        
        xml_path = f"{self.config['SOFT_SITE']}/vastbase-installer/single_node.xml"
        
        # 生成 XML 内容
        xml_content = f'''<?xml version="1.0" encoding="utf-8"?>
<ROOT>
  <CLUSTER>
    <PARAM name="clusterName" value="vastbase"/>
    <PARAM name="nodeNames" value="vdb1"/>
    <PARAM name="gaussdbAppPath" value="{self.config['HOME_SITE']}"/>
    <PARAM name="gaussdbLogPath" value="{self.config['DATA_DIR']}/vblogs"/>
    <PARAM name="tmpMppdbPath" value="{self.config['DATA_DIR']}/tmp"/>
    <PARAM name="gaussdbToolPath" value="{self.config['TOOL_SITE']}"/>
    <PARAM name="corePath" value="{self.config['BACKUP_DIR']}/core_pattern"/>
    <PARAM name="backIp1s" value="{self.config['CLUSTER_IP']}"/>
  </CLUSTER>
  <DEVICELIST>
    <DEVICE sn="vdb1">
      <PARAM name="name" value="vdb1"/>
      <PARAM name="azName" value="AZ1"/>
      <PARAM name="azPriority" value="1"/>
      <PARAM name="backIp1" value="{self.config['CLUSTER_IP']}"/>
      <PARAM name="dataNum" value="1"/>
      <PARAM name="dataPortBase" value="{self.config['PGPORT']}"/>
      <PARAM name="dataNode1" value="{self.config['DATA_DIR']}/vastdata"/>
    </DEVICE>
  </DEVICELIST>
</ROOT>
'''
        
        if self.dry_run:
            # 只打印命令和配置
            self.add_command(
                f"创建目录 {os.path.dirname(xml_path)}",
                f"mkdir -p {os.path.dirname(xml_path)}"
            )
            self.add_command(
                f"生成 XML 配置文件 {xml_path}",
                f"cat > {xml_path} << 'EOF'\n{xml_content}\nEOF"
            )
            
            self.logger.info("\n生成的 XML 配置内容:")
            self.logger.info("=" * 60)
            print(xml_content)
            self.logger.info("=" * 60)
            
            return True
        else:
            # 实际执行
            import os
            self.ssh.execute_sudo(f"mkdir -p {os.path.dirname(xml_path)}")
            
            cmd = f"cat > {xml_path} << 'EOF'\n{xml_content}\nEOF"
            self.ssh.execute_sudo(cmd)
            
            self.logger.info(f"XML 配置文件已生成: {xml_path}")
            return True
    
    def print_summary(self):
        """打印测试总结"""
        self.logger.info("\n" + "=" * 60)
        self.logger.info("测试总结")
        self.logger.info("=" * 60)
        
        if self.dry_run:
            self.logger.info(f"模式: DRY-RUN (仅打印命令，不执行)")
            self.logger.info(f"总计生成命令: {len(self.commands)} 条")
            self.logger.info("\n命令列表:")
            self.logger.info("-" * 60)
            
            for i, cmd_info in enumerate(self.commands, 1):
                print(f"\n{i}. {cmd_info['description']}")
                print(f"   {cmd_info['command']}")
        else:
            self.logger.info("模式: 实际执行")
            self.logger.info("所有测试步骤已完成")
        
        self.logger.info("\n" + "=" * 60)
    
    def run(self) -> bool:
        """
        运行所有测试
        
        Returns:
            bool: 所有测试成功返回 True
        """
        self.logger.info("=" * 60)
        self.logger.info("开始简化版模式3测试")
        self.logger.info("=" * 60)
        self.logger.info(f"目标主机: {self.host}:{self.port}")
        self.logger.info(f"SSH 用户: {self.user}")
        self.logger.info(f"DRY-RUN: {self.dry_run}")
        self.logger.info("=" * 60)
        
        # 执行测试步骤
        if not self.test_ssh_connection():
            self.logger.error("SSH 连接测试失败")
            return False
        
        if not self.test_hostname_config():
            self.logger.error("主机名配置测试失败")
            return False
        
        if not self.test_user_and_directories():
            self.logger.error("用户和目录创建测试失败")
            return False
        
        if not self.test_xml_config_generation():
            self.logger.error("XML 配置生成测试失败")
            return False
        
        # 打印总结
        self.print_summary()
        
        # 关闭连接
        if self.ssh:
            self.ssh.disconnect()
        
        return True


def main():
    """主函数"""
    parser = argparse.ArgumentParser(
        description='简化版模式3测试脚本 - 测试核心安装流程（不执行实际安装）'
    )
    
    parser.add_argument(
        '--host', '-H',
        required=True,
        help='SSH 主机地址'
    )
    parser.add_argument(
        '--port', '-P',
        type=int,
        default=22,
        help='SSH 端口 (默认: 22)'
    )
    parser.add_argument(
        '--user', '-u',
        default='root',
        help='SSH 用户名 (默认: root)'
    )
    parser.add_argument(
        '--password', '-p',
        required=True,
        help='SSH 密码'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='只打印命令不执行'
    )
    
    args = parser.parse_args()
    
    # 创建测试器
    tester = Mode3SimpleTest(
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        dry_run=args.dry_run
    )
    
    # 运行测试
    success = tester.run()
    
    if success:
        print("\n✅ 所有测试通过")
        sys.exit(0)
    else:
        print("\n❌ 测试失败")
        sys.exit(1)


if __name__ == '__main__':
    main()
