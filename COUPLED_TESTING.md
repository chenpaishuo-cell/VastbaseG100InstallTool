# 耦合测试指南（完整安装测试 + 装后验收）

> 本流程由 2026-12-08 三轮 6 场景矩阵实测固化。核心教训：**「安装作业 success」≠「装出来的东西可用」**——三轮矩阵共暴露 12 个真缺陷，其中最重的"集群假成功"（装出 DN 永久 Pending 的死集群照样报 success）只有装后独立校验才能抓到。

## 两个脚本的角色

| 脚本 | 位置 | 角色 |
|---|---|---|
| `scripts/install_matrix_driver.py` | 本机（Windows）跑 | **安装测试流程**：按场景提交真实安装（走 WebUI `/api/install`，与浏览器同链路）→ 轮询终态 → 自动跑验收 → 附加探针 → 统一报告 |
| `scripts/vb_install_check.sh` | 推到目标机跑 | **装后验收**：11 大项独立判 PASS/FAIL/WARN，FAIL 退出码 1 |

两者均为**开发侧资产**（只在代码仓库 `scripts/`，不进客户分发包——12-08 定案：scripts/ 整目录撤出双包）；`vb_install_check.sh` 需要时可单独拷到客户现场做装后验收。

## 标准流程（修代码 → 发版前）

```
1. 改代码 + 单测全绿（pytest -q）
2. 起源码版 WebUI（工具代码目录）：
   $env:WEBUI_PORT='5001'; python -u web_app.py     # 后台
3. 跑矩阵（全 6 场景或指定场景）：
   python scripts/install_matrix_driver.py                    # 全跑（含 prep）
   python scripts/install_matrix_driver.py --only=S2,S4       # 只跑指定场景
   python scripts/install_matrix_driver.py --skip-prep        # 复用已就绪环境
4. 读统一报告：logs/matrix_report.md
   - 每场景：作业状态 + 各节点 vb_install_check 计数 + FAIL/WARN 明细
   - FAIL=0 才算过；WARN 逐条判读（部分是场景预期，如无 license 的临时许可提醒）
5. 修复 → 只重跑失败场景（--only）→ 收敛到全绿
```

## 6 场景矩阵定义

| 场景 | 模式 | license | 用户 | 特殊项 | 验证点 |
|---|---|---|---|---|---|
| S1 | 1dn | 无 | 非默认（vastbase1）| 共存安装（不勾清理）| 跨实例保护、临时许可、CM 端口预检不误杀 |
| S2 | 1dn | 有 | 默认 | 覆盖安装 | license 全链、1dn 覆盖后 OM 残留行清理 |
| S3 | 1cm1dn | 无 | 默认 | 勾 WDR、覆盖 | 无 license 重装不继承旧授权、WDR 落位 |
| S4 | 1cm1dn | 有 | 默认 | 勾 AWR、覆盖 | 12-08 crontab 清空事故场景重放（awr 单引号行）|
| S5 | 3cm2dn | 无 | 默认 | 预置 /data/otherapp | **/data 其它应用目录零殃及**、集群拓扑、备份三节点 |
| S6 | 3cm2dn | 有 | 默认 | 勾 WDR、覆盖 S5 | 集群→集群覆盖、license 分发到所有 DN |

## 前置条件（prep 自动做，首次必读）

1. **机器可达 + root 密码**：驱动从 `config/config_23.json` 读 ROOT_PASSWORD（三台同密码）；不同密码改驱动的 `ssh_run` 凭据来源
2. **安装包只在主节点**：集群安装 gs_preinstall 自分发（12-03 实证），单机场景包须在目标机 `remoteDbPackage` 路径；驱动有幂等推包（场景开始前缺了自动补）
3. **端口规划**：集群场景 CM 端口必须与数据端口**相隔 ≥2**（VastBase 派生端口：DN HA=dataPort+1、CM HA=cmPort+1，相邻=装出死集群，工具已预检拦截）；多实例共存另避开盘上已占端口
4. **磁盘**：每 DN 节点 ~6G（GAUSSHOME 1.8G + installer 2.3G + vastdata ~1G + tool 1G）；CM-only 节点 ~3.5G
5. **共存场景用户/路径铁律**：homeSite/toolSite/hasSite/softSite/backupDir 全部放**自己** home 或独立目录，绝不指向其它实例的 700 私有目录

## vb_install_check.sh 用法（可单独用）

```bash
# 目标机上（root 最佳），自动识别单机/集群
bash vb_install_check.sh                       # 自动识别数据库用户
bash vb_install_check.sh vastbase4             # 指定用户（多实例必填）
bash vb_install_check.sh vastbase1 --data-dir /data1 --backup-dir /home/vastbase1/backup --soft-site /home/vastbase1/soft
```

**11 大项**：A 运行状态（CM 三通道判定）· B license（vsql `show license_path` + `vb_licensetool --dump` 权威链）· C 环境变量 · D 目录权限（顶 755 禁 700/子 700）· E crontab（设计项落位+死路径+重复行）· F AWR+WDR · G OSWatcher · H 备份 · I 参数 · J stats tmpfs · K vb_tool/vbadmin

**判读**：`FAIL=0` 过；WARN 逐条看（共存场景 /stat_tmp 属他实例=SKIP、无 license=临时许可提醒，均为预期）。

## 历史战果（三轮矩阵暴露的缺陷，均已修复）

1. 覆盖安装 crontab 被清空（echo 单引号注入）
2. /data /backup 顶目录 chmod 700 锁死其它应用
3. 集群路径 license GUC 缺（正式授权静默不生效）
4. 1dn 共存被 CM 端口预检误杀
5. **集群假成功三重软失败**（gs_install Abnormal/重启 601s/切换跳过全被 warning 吞）→ 终态 Normal 门禁
6. **CM/数据端口派生段碰撞**装出死集群 → 预检拦截
7. OSWatcher 共存三连（全局计数/全局 pkill/厂商全局探测）
8. 1dn 覆盖后 OM 自启残留死路径行
9. chown 组名误用用户名（组名≠用户名表单下 11 处静默失败，oswbb 整树 root）
10. 无 license 重装静默继承旧授权
11. license 未上传误报死路径（隐藏域记忆名）
12. 检查脚本自身误报三处（备份实例 grep 形态/stat_tmp 共存/备节点残留 license）
