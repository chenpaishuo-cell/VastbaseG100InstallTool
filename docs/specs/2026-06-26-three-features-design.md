# 三个 Backlog 需求 — 设计文档

> **版本**：1.0.8 + 2.0
> **日期**：2026-06-26
> **三个独立小需求，各 10-20 行改动，无架构变动**

---

## 需求1：预建 vastbase 密码检查+提示

**场景**：客户机器预建了 vastbase 用户，密码与 OS_PASSWORD 不一致 → gs_preinstall 建互信失败（GAUSS-50306）→ 超时。

**设计**：`Installer._check_vastbase_password`（install.py，在 `_check_existing_db_safe` 后调用）

- 用 `su - <username> -c "echo OK"` 验证密码（root 身份 su，不需要 dbuser SSH）
- 不一致则 `logger.warning`（不中止安装，只提示用户统一/删除预建用户）
- 一致则 `logger.info` 确认通过

**调用点**：`create_user_and_directories` 中 `else:`（用户已存在）分支，`_check_existing_db_safe()` 之后。

**不中止安装**：只是 warning 提示。用户可能知道密码不对但想继续（比如跳过 preinstall 场景）。

## 需求2：安装日志始终拉本地

**场景**：当前 `collect_failed_logs` 只在安装**失败时**（except 块）调用。成功时用户想看完整安装日志需手动 SSH。

**设计**：`main.py` 行 543（`安装完成` 日志后）加一次 `collect_failed_logs` 调用：

```python
# 成功路径也收集日志
if ssh and args.mode != 'uninstall':
    try:
        collect_failed_logs(ssh, config, project_root, config_path=args.config)
    except Exception as e:
        logger.warning(f"安装日志收集失败: {e}")
```

- 成功时日志更大（vblogs 含完整运行日志），collect_failed_logs 已有超时保护
- 卸载模式（uninstall）不收集
- 收集失败只 warning 不中止（安装已成功，日志收集是辅助功能）

## 需求3：装后配置失败项汇总

**场景**：PostInstall 各步骤失败时只 warning，工程师需翻日志找哪个失败。PreInstall 已有汇总表（"装前配置结果: 防火墙: 成功 / SELinux: 成功 / ..."），PostInstall 需同样模式。

**设计**：

1. `PostInstall.__init__` 加 `self.results = {}`
2. `run_all_nodes` 循环中记录各步骤结果（成功/失败/异常）
3. 循环后输出汇总表（仿 PreInstall 格式）
4. main.py Phase 3 的 `configure_database_params` 和 `configure_vbadmin_password` 也记录结果

**输出格式**（示例）：
```
==================================================
装后配置结果:
  配置统计数据目录: 成功
  配置 OSWatch 监控: 成功
  配置 vb_tool: 成功
  配置数据库参数: 成功
  配置 vbadmin 密码: 失败
==================================================
```

**影响**：main.py Phase 3 的 `post.configure_database_params()` 和 `post.configure_vbadmin_password()` 当前只 warning，改为记录到 logger 的汇总输出。

---

## 影响范围

| 需求 | 文件 | 改动量 |
|---|---|---|
| 1 密码检查 | install.py（_check_vastbase_password + 调用点） | ~15 行 |
| 2 日志拉本地 | main.py（成功路径加 collect_failed_logs） | ~5 行 |
| 3 失败项汇总 | post_install.py（results 字典 + 汇总输出）+ main.py（Phase 3 汇总） | ~25 行 |

**兼容性**：三个需求都不改变现有流程的执行逻辑，只增加检查/收集/汇总。

## 测试要点

- 需求1：预建用户密码正确 → info 通过；密码不对 → warning 提示
- 需求2：安装成功后 logs/ 下有 install_logs_*.tar.gz
- 需求3：装后配置输出汇总表，含各步骤成功/失败
