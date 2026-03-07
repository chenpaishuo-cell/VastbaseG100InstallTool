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
        '--log-level',
        choices=['DEBUG', 'INFO', 'WARN', 'ERROR'],
        default='INFO',
        help='日志级别 (默认: INFO)'
    )
    
    args = parser.parse_args()
    
    # 初始化日志
    logger = get_logger(level=args.log_level)
    
    # 加载配置
    logger.info(f"加载配置文件: {args.config}")
    config = load_config(args.config)
    
    # 命令行参数覆盖配置文件
    ssh_host = args.host or config.get('CLUSTER_IP', '127.0.0.1')
    ssh_password = args.password or config.get('ROOT_PASSWORD', '')
    
    logger.info("=" * 60)
    logger.info("配置加载成功")
    logger.info("=" * 60)
    logger.info(f"SSH 主机: {ssh_host}:{args.port}")
    logger.info(f"SSH 用户: {args.user}")
    logger.info(f"数据目录: {config.get('DATA_DIR', 'N/A')}")
    logger.info(f"数据库端口: {config.get('PGPORT', 'N/A')}")
    logger.info(f"数据库用户: {config.get('USERNAME', 'N/A')}")
    logger.info(f"兼容模式: {config.get('DB_COMPATIBILITY', 'N/A')}")
    logger.info(f"Home 目录: {config.get('HOME_SITE', 'N/A')}")
    logger.info(f"工具目录: {config.get('TOOL_SITE', 'N/A')}")
    logger.info("=" * 60)
    
    # 初始化 SSH 连接（仅测试连接，不执行操作）
    logger.info("初始化 SSH 连接...")
    try:
        with SSHExecutor(
            host=ssh_host,
            port=args.port,
            username=args.user,
            password=ssh_password
        ) as ssh:
            stdout, stderr, exit_code = ssh.execute("echo 'SSH 连接测试成功'")
            if exit_code == 0:
                logger.info(stdout.strip())
            else:
                logger.error(f"SSH 连接测试失败: {stderr}")
                sys.exit(1)
    except Exception as e:
        logger.error(f"SSH 连接失败: {e}")
        sys.exit(1)
    
    logger.info("初始化完成，等待后续操作...")


if __name__ == '__main__':
    main()
