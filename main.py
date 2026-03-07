#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
auto-install-python 主入口
"""

import argparse
import json
import sys
from pathlib import Path

from core.ssh_executor import SSHExecutor
from core.expect_handler import ExpectHandler
from stages.pre_install import PreInstall
from stages.install import Installer
from stages.post_install import PostInstall
from utils.logger import get_logger


def load_config(config_path: str) -> dict:
    """
    加载 JSON 配置文件
    
    Args:
        config_path: 配置文件路径
        
    Returns:
        dict: 配置字典
    """
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            config = json.load(f)
        return config
    except FileNotFoundError:
        print(f"错误: 配置文件不存在 - {config_path}")
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"错误: 配置文件格式错误 - {e}")
        sys.exit(1)


def main():
    """主函数"""
    parser = argparse.ArgumentParser(
        description='Vastbase 自动化安装工具',
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    
    parser.add_argument(
        '--config', '-c',
        default='config/install_config.json',
        help='配置文件路径 (默认: config/install_config.json)'
    )
    parser.add_argument(
        '--host', '-H',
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
        help='SSH 密码'
    )
    parser.add_argument(
        '--mode', '-m',
        type=int,
        choices=[1, 2, 3, 4, 5],
        default=3,
        help='安装模式: 1=极控模式, 2=普通模式, 3=HAS单机模式, 4=HAS集群模式, 5=卸载 (默认: 3)'
    )
    parser.add_argument(
        '--skip-preinstall',
        action='store_true',
        help='跳过装前配置'
    )
    parser.add_argument(
        '--skip-install',
        action='store_true',
        help='跳过核心安装'
    )
    parser.add_argument(
        '--skip-postinstall',
        action='store_true',
        help='跳过装后配置'
    )
    parser.add_argument(
        '--log-level',
        choices=['DEBUG', 'INFO', 'WARN', 'ERROR'],
        default='INFO',
        help='日志级别 (默认: INFO)'
    )
    
    args = parser.parse_args()
    
    # 初始化日志
    logger = get_logger(level=args.log_level)
    
    # 确定项目根目录（用于定位本地 packages）
    project_root = str(Path(__file__).parent.resolve())
    
    # 加载配置
    logger.info(f"加载配置文件: {args.config}")
    config = load_config(args.config)
    
    # 命令行参数覆盖配置文件
    ssh_host = args.host or config.get('CLUSTER_IP', '127.0.0.1')
    ssh_password = args.password or config.get('ROOT_PASSWORD', '')
    
    logger.info("=" * 60)
    logger.info("配置加载成功")
    logger.info("=" * 60)
    logger.info(f"项目根目录: {project_root}")
    logger.info(f"SSH 主机: {ssh_host}:{args.port}")
    logger.info(f"SSH 用户: {args.user}")
    logger.info(f"安装模式: {args.mode}")
    logger.info(f"数据目录: {config.get('DATA_DIR', 'N/A')}")
    logger.info(f"数据库端口: {config.get('PGPORT', 'N/A')}")
    logger.info(f"数据库用户: {config.get('USERNAME', 'N/A')}")
    logger.info(f"兼容模式: {config.get('DB_COMPATIBILITY', 'N/A')}")
    logger.info(f"Home 目录: {config.get('HOME_SITE', 'N/A')}")
    logger.info(f"工具目录: {config.get('TOOL_SITE', 'N/A')}")
    logger.info("=" * 60)
    
    # 初始化 SSH 连接
    logger.info("初始化 SSH 连接...")
    
    try:
        ssh = SSHExecutor(
            host=ssh_host,
            port=args.port,
            username=args.user,
            password=ssh_password
        )
        
        # 测试连接
        if not ssh.connect():
            logger.error("SSH 连接失败")
            sys.exit(1)
        
        stdout, stderr, exit_code = ssh.execute("echo 'SSH 连接测试成功'")
        if exit_code == 0:
            logger.info(stdout.strip())
        else:
            logger.error(f"SSH 连接测试失败: {stderr}")
            sys.exit(1)
        
        # 根据模式执行
        if args.mode == 3:
            # HAS 单机模式
            logger.info("=" * 60)
            logger.info("开始 HAS 单机模式安装")
            logger.info("=" * 60)
            
            # 装前配置
            if not args.skip_preinstall:
                logger.info("\n阶段 1: 装前系统配置")
                pre = PreInstall(ssh, config)
                if not pre.run():
                    logger.error("装前配置失败")
                    sys.exit(1)
            else:
                logger.info("跳过装前配置")
            
            # 核心安装
            if not args.skip_install:
                logger.info("\n阶段 2: 核心安装流程")
                installer = Installer(ssh, config, project_root=project_root)
                if not installer.run():
                    logger.error("核心安装失败")
                    sys.exit(1)
            else:
                logger.info("跳过核心安装")
            
            # 装后配置
            if not args.skip_postinstall:
                logger.info("\n阶段 3: 装后配置")
                post = PostInstall(ssh, config)
                if not post.run():
                    logger.warning("装后配置部分失败，但安装已完成")
            else:
                logger.info("跳过装后配置")
            
            logger.info("=" * 60)
            logger.info("HAS 单机模式安装完成")
            logger.info("=" * 60)
        
        elif args.mode == 5:
            # 卸载模式
            logger.info("=" * 60)
            logger.info("开始卸载")
            logger.info("=" * 60)
            
            installer = Installer(ssh, config, project_root=project_root)
            if not installer.cleanup_old_installation():
                logger.error("卸载失败")
                sys.exit(1)
            
            logger.info("卸载完成")
        
        else:
            logger.error(f"模式 {args.mode} 尚未实现")
            sys.exit(1)
        
        # 关闭连接
        ssh.disconnect()
        
    except Exception as e:
        logger.error(f"执行失败: {e}")
        sys.exit(1)


if __name__ == '__main__':
    main()
