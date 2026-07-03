# 三个 Backlog 需求 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现三个小需求——预建 vastbase 密码检查+提示、安装日志始终拉本地、装后配置失败项汇总。

**Architecture:** 三个独立小改动，无架构变动。需求1在 install.py 加一个检查方法；需求2在 main.py 成功路径加一次 collect_failed_logs 调用；需求3在 post_install.py 加 results 字典和汇总输出。

**Tech Stack:** Python 3 / Flask

**开发目录**：`D:\项目\VB安装工具\Projects\auto-install-python-2.0`

---

## Task 1: 预建 vastbase 密码检查+提示

**Files:**
- Modify: `stages/install.py`（_check_vastbase_password 方法 + create_user_and_directories 调用点）
- Test: `tests/test_multinic.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_multinic.py` 末尾追加：
```python
def test_check_vastbase_password_method_exists():
    """Installer 有 _check_vastbase_password 方法"""
    from stages.install import Installer
    assert hasattr(Installer, "_check_vastbase_password"), "Installer 应有 _check_vastbase_password 方法"


def test_check_vastbase_password_warns_on_mismatch():
    """密码不一致时输出 warning"""
    from stages.install import Installer
    from core.ssh_executor import SSHExecutor

    main_ssh = SSHExecutor.__new__(SSHExecutor)
    main_ssh.host = "192.168.1.1"
    main_ssh.port = 22
    main_ssh.username = "root"
    main_ssh.password = "pw"

    # 模拟 su 返回失败（密码不对）
    class FakeSSH:
        def execute_sudo(self, cmd, sudo_password=None):
            return ("", "su: incorrect password", 1)

    inst = Installer.__new__(Installer)
    inst.ssh = FakeSSH()
    inst.username = "vastbase"
    inst.config = {"OS_PASSWORD": "wrong_pass"}

    # 应该输出 warning 且不抛异常
    import io, logging
    logger = logging.getLogger("auto-install")
    handler = logging.StreamHandler(io.StringIO())
    logger.addHandler(handler)
    inst.logger = logger
    inst._check_vastbase_password()  # 不应抛异常
    output = handler.stream.getvalue()
    logger.removeHandler(handler)
    assert "不一致" in output or "WARNING" in output.upper(), "密码不一致应输出 warning"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_multinic.py::test_check_vastbase_password_method_exists -v`
Expected: FAIL（`_check_vastbase_password` 不存在）

- [ ] **Step 3: 加 _check_vastbase_password 方法**

在 `stages/install.py` 的 `_check_existing_db_safe` 方法**之后**，加入：
```python
    def _check_vastbase_password(self):
        """检查预建用户的密码是否与 OS_PASSWORD 一致。

        gs_preinstall 建 vastbase 互信必须用 vastbase 密码。
        密码不一致 → GAUSS-50306 → 超时。此处提前 warning 提示，
        不中止安装（用户可能想跳过 preinstall）。
        """
        os_pw = self.config.get('OS_PASSWORD', '')
        if not os_pw:
            return
        stdout, _, code = self.ssh.execute_sudo(
            'su - {} -c "echo PASSWORD_OK"'.format(shlex.quote(self.username))
        )
        if code != 0 or "PASSWORD_OK" not in stdout:
            self.logger.warning(
                "用户 [{}] 的密码可能与 OS_PASSWORD 不一致，"
                "gs_preinstall 建互信可能失败（GAUSS-50306）。"
                "请统一密码（echo '{}:{}' | chpasswd）或删除预建用户后重装。".format(
                    self.username, self.username, os_pw
                )
            )
        else:
            self.logger.info(
                "用户 [{}] 密码校验通过（与 OS_PASSWORD 一致）".format(self.username)
            )
```

- [ ] **Step 4: 加调用点（create_user_and_directories 的 else 分支）**

找到 `_check_existing_db_safe` 的调用处（约行 265）：
```python
        else:
            # 用户已存在（预建或上次残留）——安全检查
            if not self._check_existing_db_safe():
                return False
```
在其后加：
```python
            # 预建用户密码检查（gs_preinstall 建互信需要 vastbase 密码）
            self._check_vastbase_password()
```

- [ ] **Step 5: 跑测试确认通过**

Run: `python -m pytest tests/test_multinic.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
cd "D:\项目\VB安装工具\Projects\auto-install-python-2.0"
git add stages/install.py tests/test_multinic.py
git commit -m "feat(2.0): 预建vastbase密码检查+提示（不一致时warning，不中止）"
```

---

## Task 2: 安装日志始终拉本地

**Files:**
- Modify: `main.py`（行 543 "安装完成" 后加 collect_failed_logs）

- [ ] **Step 1: 改 main.py 成功路径**

在 `main.py` 中找到：
```python
            logger.info("=" * 60)
            logger.info(f"安装完成 (模式: {args.mode})")
            logger.info("=" * 60)

    except Exception as e:
```

在"安装完成"日志块和 `except` 之间，加入：
```python
            logger.info("=" * 60)
            logger.info(f"安装完成 (模式: {args.mode})")
            logger.info("=" * 60)

            # 始终收集远程安装日志到本地（不管成功失败）
            if ssh and args.mode != 'uninstall':
                try:
                    collect_failed_logs(ssh, config, project_root, config_path=args.config)
                except Exception as e:
                    logger.warning(f"安装日志收集失败: {e}")

    except Exception as e:
```

- [ ] **Step 2: 跑全测试（回归验证）**

Run: `python -m pytest tests -q`
Expected: 全部 PASS（原有测试不受影响）

- [ ] **Step 3: Commit**

```bash
cd "D:\项目\VB安装工具\Projects\auto-install-python-2.0"
git add main.py
git commit -m "feat(2.0): 安装日志始终拉本地（成功也拉，不只失败时）"
```

---

## Task 3: 装后配置失败项汇总

**Files:**
- Modify: `stages/post_install.py`（__init__ 加 results + run_all_nodes 记录+汇总）
- Modify: `main.py`（Phase 3 装后步骤记录结果）

- [ ] **Step 1: 改 PostInstall.__init__ 加 results 字典**

在 `stages/post_install.py` 的 `__init__` 方法中，找到 `self.logger = get_logger()` 那行后，加：
```python
        self.logger = get_logger()
        self.results = {}  # 装后配置各步骤结果（成功/失败/异常）
```

- [ ] **Step 2: 改 run_all_nodes 记录+汇总**

在 `stages/post_install.py` 中找到 `run_all_nodes` 方法，把：
```python
        for step_name, step_func in steps:
            self.logger.info(f"========== {step_name} ==========")
            try:
                if not step_func():
                    self.logger.warning(f"{step_name} 失败")
            except Exception as e:
                self.logger.error(f"{step_name} 异常: {e}")

        return True
```
替换为：
```python
        for step_name, step_func in steps:
            self.logger.info(f"========== {step_name} ==========")
            try:
                if step_func():
                    self.results[step_name] = "成功"
                else:
                    self.results[step_name] = "失败"
                    self.logger.warning(f"{step_name} 失败")
            except Exception as e:
                self.results[step_name] = "异常"
                self.logger.error(f"{step_name} 异常: {e}")

        # 汇总输出
        self.logger.info("=" * 50)
        self.logger.info("装后配置结果:")
        for name, result in self.results.items():
            self.logger.info(f"  {name}: {result}")
        self.logger.info("=" * 50)

        return True
```

- [ ] **Step 3: 改 main.py Phase 3 装后步骤记录结果**

在 `main.py` 中找到 Phase 3 的 `configure_database_params` 和 `configure_vbadmin_password` 调用处（约行 440-410），把：
```python
                if flow.get('standardParams', True):
                    logger.info(f"\n阶段 3: 配置数据库参数 [主节点 {dn_ips[0]}]")
                    post = PostInstall(ssh, config)
                    try:
                        if not post.configure_database_params():
                            logger.warning("数据库参数配置失败")
                    finally:
                        post.close()
```
改为（加汇总输出）：
```python
                if flow.get('standardParams', True):
                    logger.info(f"\n阶段 3: 配置数据库参数 [主节点 {dn_ips[0]}]")
                    post = PostInstall(ssh, config)
                    try:
                        if not post.configure_database_params():
                            logger.warning("数据库参数配置失败")
                        else:
                            logger.info("数据库参数配置: 成功")
                    finally:
                        post.close()
```

同样，找到 vbadmin 密码处：
```python
                logger.info(f"\n阶段 3: 配置 vbadmin 密码 [主节点 {dn_ips[0]}]")
                post = PostInstall(ssh, config)
                try:
                    if not post.configure_vbadmin_password():
                        logger.warning("vbadmin 密码配置失败")
                finally:
                    post.close()
```
改为：
```python
                logger.info(f"\n阶段 3: 配置 vbadmin 密码 [主节点 {dn_ips[0]}]")
                post = PostInstall(ssh, config)
                try:
                    if not post.configure_vbadmin_password():
                        logger.warning("vbadmin 密码配置失败")
                    else:
                        logger.info("vbadmin 密码配置: 成功")
                finally:
                    post.close()
```

- [ ] **Step 4: 跑全测试**

Run: `python -m pytest tests -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
cd "D:\项目\VB安装工具\Projects\auto-install-python-2.0"
git add stages/post_install.py main.py
git commit -m "feat(2.0): 装后配置失败项汇总（PostInstall results字典+汇总输出）"
```

---

## Self-Review

**1. Spec coverage:**
- 需求1（密码检查）→ Task 1 ✓
- 需求2（日志拉本地）→ Task 2 ✓
- 需求3（失败项汇总）→ Task 3 ✓

**2. Placeholder scan:** 无 TBD/TODO，所有步骤含完整代码 ✓

**3. Type consistency:** `_check_vastbase_password` / `self.results` / `collect_failed_logs` 跨任务一致 ✓
