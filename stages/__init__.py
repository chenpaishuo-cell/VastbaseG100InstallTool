#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
stages 模块
包含安装的各个阶段
"""

from stages.pre_install import PreInstall
from stages.install import Installer
from stages.post_install import PostInstall
from stages.configure_backup import ConfigureBackup

__all__ = ['PreInstall', 'Installer', 'PostInstall', 'ConfigureBackup']
