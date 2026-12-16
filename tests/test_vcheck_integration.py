#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.0.1（T3）：vcheck 0.12.8 上线检查集成回归。

装后检查由 precheck*.sh 脚本改为内嵌 vcheck 二进制（packages/vcheck 三架构，
同 pyruntime 模式不进 git、release.sh 硬校验）。本文件钉住：
- 架构选型映射（uname -m → linux_amd64/arm64/loong64），未知架构软跳过
- 命令形态：-t PRECHECK -y --no-tui -P <PGPORT> -U <安装用户> --client-path
- 软失败语义：rc=1(FATAL)/2(ERROR)/4(连接) 只告警不阻断，报告照样拉回
- 巡检 ID 双路解析（stdout 提示行 → report list 兜底）
- 下载失败保留远端留档（不 rm）；成功才清理
- 移除面静态钉：run_precheck/PACKAGE_PRECHECK/PRECHECK_FIO 不复存在
"""
import os
import re
from unittest.mock import MagicMock

PROJ_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHECK_ID = 'check_20261216_101500_ab12cd'


def _make_node(machine='x86_64', run_rc=0, run_out=None, list_out='',
               vsql='/opt/vastbase/bin/vsql', local_bin_exists=True,
               upload_ok=True, dl_code=0, conf=None):
    """构造跑 run_vcheck 的 PostInstall（__new__ 免连真机，全桩）。"""
    from stages.post_install import PostInstall

    inst = PostInstall.__new__(PostInstall)
    inst.logger = MagicMock()
    inst.username = 'vastbase'
    inst.groupname = 'dbgrp'
    inst.pgdata = '/data/vastdata'
    inst.config = conf if conf is not None else {
        '_PROJECT_ROOT': PROJ_ROOT, 'PGPORT': '5432',
    }
    inst.check_disk_watermark = MagicMock()

    inst.ssh = MagicMock()
    inst.ssh.host = '172.17.148.23'
    executed = []

    def ssh_exec(cmd, timeout=None):
        executed.append(cmd)
        if cmd == 'uname -m':
            return (machine, '', 0)
        if 'command -v vsql' in cmd:
            return (vsql + '\n', '', 0)
        if './vcheck check' in cmd:
            if run_out is None:
                out = f'巡检完成\n报告已入库（巡检 ID {CHECK_ID}）· 生成报告：vcheck report {CHECK_ID}\n'
            else:
                out = run_out
            return (out, '', run_rc)
        if './vcheck report list' in cmd:
            return (list_out, '', 0)
        if './vcheck report' in cmd:
            return ('', '', 0)
        if cmd.startswith('find /tmp/vcheck_install/report'):
            return (f'/tmp/vcheck_install/report/{CHECK_ID}/report.html\n', '', 0)
        return ('', '', 0)

    inst.ssh.execute.side_effect = ssh_exec
    inst.ssh.download_file = MagicMock(return_value=('', '', dl_code))
    inst._executed = executed

    inst.file_transfer = MagicMock()
    inst.file_transfer.check_local_file.return_value = local_bin_exists
    inst.file_transfer.upload.return_value = (
        (True, 'ok') if upload_ok else (False, 'SFTP boom')
    )
    return inst


def _warnings(inst):
    return [str(c.args[0]) for c in inst.logger.warning.call_args_list]


def test_vcheck_happy_path_command_shape():
    """rc=0：上传对应架构二进制，命令形态齐整，报告下载到 logs/vcheck_<host>_<ts>.html"""
    inst = _make_node(machine='x86_64')
    assert inst.run_vcheck() is True

    up_args = inst.file_transfer.upload.call_args[0]
    assert up_args[0].endswith(os.path.join('packages', 'vcheck', 'linux_amd64', 'vcheck'))
    assert up_args[1] == '/tmp/vcheck_install/vcheck'

    run_cmd = next(c for c in inst._executed if './vcheck check' in c)
    for token in ('-t PRECHECK', '-y', '--no-tui', '-P 5432', '-U vastbase',
                  '--client-path'):
        assert token in run_cmd, f"命令缺 {token}: {run_cmd}"
    assert 'nofio' not in run_cmd  # 旧 precheck 的 fio 开关已退役

    report_cmd = next(c for c in inst._executed if './vcheck report' in c and 'list' not in c)
    assert CHECK_ID in report_cmd and '--format html' in report_cmd

    dl_args = inst.ssh.download_file.call_args[0]
    assert dl_args[0] == '/tmp/vcheck_install/report/check_20261216_101500_ab12cd/report.html'
    assert re.search(r'vcheck_172\.17\.148\.23_\d+\.html$', dl_args[1].replace('\\', '/'))
    # 下载成功 → 远端清理
    assert 'rm -rf /tmp/vcheck_install' in inst._executed


def test_vcheck_arch_mapping_arm64_loong64():
    """aarch64/loongarch64 分别选 linux_arm64/linux_loong64 二进制"""
    for machine, arch_dir in (('aarch64', 'linux_arm64'),
                              ('loongarch64', 'linux_loong64')):
        inst = _make_node(machine=machine)
        assert inst.run_vcheck() is True
        up_path = inst.file_transfer.upload.call_args[0][0]
        assert up_path.endswith(os.path.join('packages', 'vcheck', arch_dir, 'vcheck')), \
            f"{machine} 应选 {arch_dir}"


def test_vcheck_unknown_arch_soft_skip():
    """未知架构（如 armv7l）：告警软跳过，不上传不执行"""
    inst = _make_node(machine='armv7l')
    assert inst.run_vcheck() is True
    inst.file_transfer.upload.assert_not_called()
    assert any('架构' in w for w in _warnings(inst))


def test_vcheck_missing_binary_soft_skip():
    """开发 clone 缺二进制（gitignore 不进 git）：告警软跳过"""
    inst = _make_node(local_bin_exists=False)
    assert inst.run_vcheck() is True
    inst.file_transfer.upload.assert_not_called()
    assert any('二进制缺失' in w for w in _warnings(inst))


def test_vcheck_upload_failure_soft_skip():
    """上传失败：告警软跳过，远端不执行 vcheck"""
    inst = _make_node(upload_ok=False)
    assert inst.run_vcheck() is True
    assert not any('./vcheck check' in c for c in inst._executed)


def test_vcheck_fatal_rc1_still_downloads_report():
    """rc=1（存在 FATAL）：只告警不阻断，报告照样生成下载"""
    inst = _make_node(run_rc=1)
    assert inst.run_vcheck() is True
    assert any('FATAL' in w for w in _warnings(inst))
    assert inst.ssh.download_file.called
    assert 'rm -rf /tmp/vcheck_install' in inst._executed  # 报告拉回后照常清理


def test_vcheck_error_rc2_warns():
    """rc=2（存在 ERROR 无 FATAL）：告警含 ERROR 字样"""
    inst = _make_node(run_rc=2)
    assert inst.run_vcheck() is True
    assert any('ERROR' in w for w in _warnings(inst))


def test_vcheck_conn_rc4_no_report_cleanup():
    """rc=4（连接层失败）：告警；无巡检 ID 且 report list 也空 → 清理远端软收场"""
    inst = _make_node(run_rc=4, run_out='✗ 客户端连接数据库失败\n', list_out='')
    assert inst.run_vcheck() is True
    assert any('rc=4' in w for w in _warnings(inst))
    assert any('巡检 ID' in w for w in _warnings(inst))
    assert 'rm -rf /tmp/vcheck_install' in inst._executed


def test_vcheck_id_fallback_report_list():
    """stdout 无 ID 时从 report list 兜底解析"""
    inst = _make_node(run_out='巡检完成（输出被截断）\n',
                      list_out=f'1  {CHECK_ID}  单库  127.0.0.1:5432\n')
    assert inst.run_vcheck() is True
    dl_args = inst.ssh.download_file.call_args[0]
    assert CHECK_ID in dl_args[0]
    assert inst.ssh.download_file.called


def test_vcheck_download_failure_keeps_remote_archive():
    """下载失败：远端留档不清理（供手工拉取），仍软成功"""
    inst = _make_node(dl_code=1)
    assert inst.run_vcheck() is True
    assert any('下载失败' in w and '远端留档' in w for w in _warnings(inst))
    # 仅剩开头那次 rm -rf && mkdir（准备目录），收尾清理不得执行
    standalone_cleanup = [c for c in inst._executed if c == 'rm -rf /tmp/vcheck_install']
    assert standalone_cleanup == []


def test_vcheck_no_client_path_when_probe_empty():
    """vsql 探测为空：命令不带 --client-path（回落 vcheck 自动发现）"""
    inst = _make_node(vsql='')
    assert inst.run_vcheck() is True
    run_cmd = next(c for c in inst._executed if './vcheck check' in c)
    assert '--client-path' not in run_cmd


# ---------- 移除面静态钉（run_precheck 时代键位/字段不复存在） ----------

def test_static_pins_removal_surface():
    """run_precheck→run_vcheck 改名与 PACKAGE_PRECHECK/PRECHECK_FIO 退役的源码级钉"""
    import inspect
    from stages import post_install
    src = inspect.getsource(post_install)
    assert 'def run_vcheck' in src
    assert 'run_precheck' not in src
    # 功能面钉：配置键的读取必须绝迹（docstring 里的退役说明允许提及）
    assert 'PACKAGE_PRECHECK' not in src
    assert "config.get('PRECHECK_FIO'" not in src and 'PRECHECK_FIO\'\n' not in src

    main_src = open(os.path.join(PROJ_ROOT, 'main.py'), encoding='utf-8').read()
    assert 'run_vcheck()' in main_src
    assert 'run_precheck' not in main_src

    web_src = open(os.path.join(PROJ_ROOT, 'web_app.py'), encoding='utf-8').read()
    assert 'PACKAGE_PRECHECK' not in web_src

    matrix_src = open(os.path.join(PROJ_ROOT, 'scripts', 'install_matrix_driver.py'),
                      encoding='utf-8').read()
    # 功能面钉：字段键形态绝迹（退役注释允许提及）
    assert '"precheckScriptName":' not in matrix_src

    # 旧脚本资产必须删除（防打包夹带双检查器）
    assert not os.path.exists(os.path.join(PROJ_ROOT, 'packages', 'precheck20260112.sh'))

    # release.sh 硬校验在场（gitignore 挡二进制进 git，打包侧防漏带）
    rel = open(os.path.join(PROJ_ROOT, 'release.sh'), encoding='utf-8').read()
    assert 'packages/vcheck/$arch/vcheck' in rel

    idx = open(os.path.join(PROJ_ROOT, 'templates', 'index.html'), encoding='utf-8').read()
    assert 'vcheck 上线检查' in idx
