#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
日志模块
支持多级别日志、文件和控制台输出
"""

import logging
import os
import sys
from typing import Optional


class Logger:
    """日志记录器"""
    
    LEVELS = {
        'DEBUG': logging.DEBUG,
        'INFO': logging.INFO,
        'WARN': logging.WARNING,
        'ERROR': logging.ERROR
    }
    
    def __init__(self, name: str = "auto-install", 
                 level: str = "INFO",
                 log_file: Optional[str] = None,
                 log_dir: str = "/var/log/auto-install"):
        """
        初始化日志记录器
        
        Args:
            name: 日志记录器名称
            level: 日志级别 (DEBUG, INFO, WARN, ERROR)
            log_file: 日志文件路径，None 则自动生成
            log_dir: 日志目录
        """
        self.name = name
        self.logger = logging.getLogger(name)
        self.logger.setLevel(self.LEVELS.get(level, logging.INFO))
        
        # 清除已有的处理器
        self.logger.handlers.clear()
        
        # 日志格式：时间戳 - 级别 - 消息
        formatter = logging.Formatter(
            '%(asctime)s - %(levelname)s - %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        
        # 控制台处理器
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(self.LEVELS.get(level, logging.INFO))
        console_handler.setFormatter(formatter)
        self.logger.addHandler(console_handler)
        
        # 文件处理器（始终 DEBUG 级别，记录所有命令输出）
        self.log_file = None
        if log_file is None:
            log_file = self._default_log_path()
        try:
            os.makedirs(os.path.dirname(log_file), exist_ok=True)
            file_handler = logging.FileHandler(log_file, encoding='utf-8')
            file_handler.setLevel(logging.DEBUG)
            file_handler.setFormatter(formatter)
            self.logger.addHandler(file_handler)
            self.log_file = log_file
        except Exception:
            pass

    @staticmethod
    def _default_log_path() -> str:
        d = os.path.join(os.getcwd(), 'logs')
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, 'install.log')
    
    def debug(self, msg: str) -> None:
        """记录 DEBUG 级别日志"""
        self.logger.debug(msg)
    
    def info(self, msg: str) -> None:
        """记录 INFO 级别日志"""
        self.logger.info(msg)
    
    def warn(self, msg: str) -> None:
        """记录 WARN 级别日志"""
        self.logger.warning(msg)
    
    def warning(self, msg: str) -> None:
        """记录 WARN 级别日志（warn 的别名）"""
        self.warn(msg)
    
    def error(self, msg: str) -> None:
        """记录 ERROR 级别日志"""
        self.logger.error(msg)
    
    def set_level(self, level: str) -> None:
        """
        设置日志级别
        
        Args:
            level: 日志级别 (DEBUG, INFO, WARN, ERROR)
        """
        log_level = self.LEVELS.get(level, logging.INFO)
        self.logger.setLevel(log_level)
        for handler in self.logger.handlers:
            handler.setLevel(log_level)


# 全局日志实例
_logger: Optional[Logger] = None


def get_logger(name: str = "auto-install", level: str = "INFO", 
               log_file: Optional[str] = None) -> Logger:
    """
    获取日志记录器实例（单例模式）
    
    Args:
        name: 日志记录器名称
        level: 日志级别
        log_file: 日志文件路径
        
    Returns:
        Logger: 日志记录器实例
    """
    global _logger
    if _logger is None:
        _logger = Logger(name, level, log_file)
    return _logger
