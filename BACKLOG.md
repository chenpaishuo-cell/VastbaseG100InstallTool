# R10 待办清单（Backlog）

> 来源：2026-12-09 客户现场（UOS 1070e ×3 + Vastbase 2215 PSU10 集群）R9 实装暴露问题 + 办公环境 WebUI 访问异常。
> 现场零代码改动，全部以临时脚本/绕过方案处置，修复统一进 R10。
>
> **勾稽状态（2026-12-16，v3.0.1）**：B1~B11 全部闭环——B1/B2/B3/B6/B9（commit d53ffac）、
> B4/B5/B10/B11（v3.0.1 第二批）、B7 经 T2 补参+B1 动态探针双兜底关闭、B8 经 T7 端口自检关闭。

## 必修（P0）

### B1. 标准化参数复核按模板族分派（复核探针写死三参数名）✅ 已修（v3.0.1 d53ffac）
- **现象**：2215 PSU10 集群装后 `configure_database_params()` 必失败——"参数复核失败：postgresql.conf 关键参数只命中 2 处（期望≥3）"。脚本本身 100+ 参数全部刷入成功（rc=0，全绿），用户 grep 证实 session_timeout='30min'、wal_level=hot_standby 都在。
- **根因**：`stages/post_install.py` 复核用 `grep -cE '^(session_timeout|password_effect_time|wal_level)'` 期望 ≥3，但 **2215 模板全族（cluster/single/2cm2dn）都没有 `password_effect_time`**（其余版本族都有 `password_effect_time=36500`）→ 上限就是 2/3，确定性失败。
- **修法**：复核探针从**渲染后的 script_content 运行时提取** 2~3 个 `name=value` 对做"名+值"双卡 grep，对模板族免疫。
- **注意**：不能只 grep 参数名——出厂 initdb conf 已含 active 的 `max_process_memory`/`shared_buffers`/`max_connections`，名-only 探针会假通过（正是该校验要防的静默失效场景）。推荐哨兵对：`autovacuum_naptime=20s`、`track_activity_query_size=4096`（值≠出厂默认）。

### B2. osPatches 空选集 = 全部强制执行（真值闸门 bug）✅ 已修（v3.0.1 d53ffac）
- **现象**：用户在 UI 取消勾选两个 UOS 补丁，装前准备仍强制跑 `UOSKernelCompatibilityCheck` 并阻断安装。
- **根因**：`stages/pre_install.py:480` `if selected and cls.__name__ not in selected` —— 空列表为 falsy → 不跳过任何补丁 → "全选"。与 UI 的 opt-in 契约（默认勾选、可取消）相反。
- **修法**：空选集应=全跳过（`osPatches` 键存在且为空 → skip all；键不存在 → 维持旧全跑兼容，或统一 opt-in）。
- **现场绕过**（已告知用户）：只勾选 ping 修复一项，使 `selected` 非空即可精确控制。

### B9. 装前预检必须做"全对全 CM/DB 端口 TCP 双向互测"（2026-12-11 客户集群案）✅ 已修（v3.0.1 d53ffac，`_check_mesh_connectivity`）
- **现象**：1主1备1仲裁集群（.103/.108/.107，CM 端口 18000/18001/18002）安装成功但集群永远起不来。根因=**云安全组只放行 22/ICMP，主节点出方向 CM/DB 高位端口（18000/18001/18002/8432）对两台对端全部被丢**（入方向与其余节点间双向均正常，/dev/tcp 计时实测定案）。装前预检 ping+SSH 全绿、iptables/firewalld 检查全绿——全部穿透，炸在装完之后，排障一整夜。
- **修法**：preinstall 阶段通过 SSH 在每节点对其余节点发 TCP 探测：`dataPortBase`、`cmServerPortBase`、`cmServerPortStandby`（agent/mes 端口），双向全矩阵（n 节点 n×(n-1)×端口数）全部通过才放行；失败输出具体 `host:port + 发起方向`。注意 refused(端口没听)与 timeout(SYN 被丢) 必须区分计时判定——前者可能是正常瞬态，后者才是安全组拦截指纹。
- **依据**：D:\tmp\安装问题_20261211\排障结论_20261211.md（到达矩阵+DCF 选票证据链）。主机防火墙检查覆盖不了云安全组，唯一手段是实测端口连通。

## 建议（P1）

### B3. UOS 内核不兼容检查形态误导 ✅ 已修（v3.0.1 d53ffac，"策略性阻断"独立文案+豁免指引）
纯阻断项（`function()` 无条件 raise）挂在"补丁"列表里，失败时报"补丁应用失败"，用户无法区分"执行失败"和"策略性拒绝"。建议改为 WARN + UI 显式风险豁免框，或从补丁列表移到独立预检项。

### B4. chpasswd 失败日志不带 stderr ✅ 已修（v3.0.1，`Installer._chpasswd()`：rc+stderr 必录，命中 already been used/密码已使用/pwhistory 追加根因提示与换密码指引）
`stages/install.py` 用户密码重置失败只打"用户密码重置失败: vastbase"，不含 stderr。本次真因是 UOS 等保加固 `pam_pwhistory enforce_for_root` 拒绝复用旧密码（"密码已使用"），stderr 本可秒定位，却绕了一大圈手测 chpasswd 才破案。顺带：`/etc/security/opasswd` 按**密码值**记历史，userdel 不清除 → 表单默认密码是常量 `Vbase@admin` 时，加固机重装**必炸**（B5）。

### B5. 表单默认密码常量的重装陷阱 ✅ 已修（v3.0.1：默认值保留防手输回归 + title 提示 + 表单警示行"重装请更换新密码"）
`templates/index.html` 数据库初始用户密码默认值 `Vbase@admin` 为常量。pwhistory 加固机型上，同密码重设（root chpasswd 也拦）确定性失败。建议：默认值留空强制手填，或 UI 提示"目标机开启密码历史校验时请换新密码"。

### B6. 复核失败文案不区分两种病理 ✅ 已修（v3.0.1 d53ffac，`_verify_guc_written` 名+值双卡、后行覆盖语义、缺差集显式报）
"只命中 N 处"无法区分"参数没刷进去"（真失败）和"校验项在该版本不存在"（校验器错）。B1 修法顺带解决，文案应报实际命中的参数名与期望清单差集。

## 待确认

### B7. 2215 PSU10 是否存在 password_effect_time GUC ✅ 已关闭（v3.0.1 T2：finish 脚本 grep 存在性守卫追加 36500 + B1 动态探针对形态免疫，两条兜底落地）
现场 finish 脚本对 2215 做了存在性探测（不存在则跳过补 36500）。待厂商/文档确认：若 2215 其实支持该参数，2215 模板族应补 `password_effect_time=36500` 一行；若不支持，维持现状（B1 动态探针已免疫）。

### B10. 安装失败/超时的残留清理指引 + 仲裁复用场景预检（2026-12-11 案）✅ 已修（v3.0.1，`utils/residue.py` 三件套：失败时按配置推导 14 轴路径逐项探测出 `logs/residue_cleanup_<ts>.md`（root 命令块只给人看不自动执行）+ 节点侧 `/tmp/vb_install_residual_<user>.json` 标记；预检 `check_residual_state()` 消费标记打印精确路径 + `ps -eo user:32,comm=` 识别同机共存实例（仲裁复用/多实例，Python 侧按用户精确隔离）；.24/.25 真机验证 12/12）
同一晚 7 次安装尝试撞了 GAUSS-50306(密码)/51808(备机 IP 错)/50202(`/u01/plm/tmp` 跨集群共享目录非空)/51806(已装残留)，其中**工具命令超时直接杀 gs_install 留下半装状态**是残留主要来源。建议：① 失败后自动生成"残留清理清单"（`$HOME/has`、数据目录、共享 tmp）供下轮预检消费；② 预检检测到 51806/50202 时给出精确清理路径而不是让用户猜；③ 仲裁复用场景（同机多集群）清理范围必须按用户隔离（只清 vastbaseN 的目录），并在预检里识别同机共存集群给出提示。

### B11. `chown vastbase3:vastbase3` 组名硬编码错误（2026-12-11 案）✅ 已修（v3.0.1，`configure_stats_directory` 以 `id -gn <user>` 实际组为准，探测失败回退 GROUPNAME 配置；chown 与 systemd 单元两处同源 u/g；真机 .24/.25 实测 id -gn 形态）
工具在 tmpfs 配置（`chown vastbase3:vastbase3 /stat_tmp`）与 systemd 单元 `set_tmpfs_owner_vastbase3.service` 中组名用 `vastbase3`，但 OS 组实际是 `vastbase`（仅用户名带 N），两处 rc=1。修法：组名从 `id -gn <user>` 动态取。

## 已定位（机制证实，占用者身份待 tasklist 回传）

### B8. Windows 端口双占：另一 Flask 应用先占 5000，web_app.exe 假横幅误导（192.168.8.241，win64 包）✅ 已修（v3.0.1 T7 端口自检：启动后对自己 GET /，非 200/超时即报占用并退出）
- **现象**：办公环境 Windows 机跑 win64 R9，横幅正常打印 `Running on http://192.168.8.241:5000`，但浏览器访问报 404，随后 ERR_INSUFFICIENT_RESOURCES。
- **实锤（用户 curl+netstat 回传）**：`curl -v http://127.0.0.1:5000/` → **404 NOT FOUND，响应头 `Server: Werkzeug/3.1.3 Python/3.12.10`**；`netstat -ano | findstr :5000` → **两个 PID 同时 LISTENING 0.0.0.0:5000（8756 低 PID=开机早期常驻 + 72400=本次 web_app.exe）**。
- **机制**：Windows 下 Python/Werkzeug 的 `SO_REUSEADDR` 允许第二个 socket 重复绑定同端口（Linux 会报 Address already in use，Windows 不报）→ web_app.exe 绑定"成功"打出横幅，但入站连接被**先占进程**（一个没有 `/` 路由的 Werkzeug/Flask 应用）接走 → 404。工具自身代码无缺陷（本地源码版 `/` 实测 200；单次 webbrowser.open；单轮询无风暴）。
- **占用者身份（已回传定案）**：PID 8756 = `C:\...\Python312\python.exe web_interface_improved.py`（用户机上另一 Flask 工具，先占）；PID 72400 = `D:\海量数据库\vastbase-auto-install-win64-2.0.13-r9\web_app.exe`（本工具，后绑定）。
- **处置**：tasklist 识别两 PID → taskkill 掉占用者（或本工具改 `WEBUI_PORT` 环境变量换端口启动）→ curl 复验 200。
- **R10 改进**：web_app 启动后**自检**（对自己 GET / 一次，非 200/超时即报"端口 5000 已被 PID xxx 占用"并退出），或绑定改 `SO_EXCLUSIVEADDRUSE` 独占——杜绝"横幅绿、流量被人吃"的假阳性。ERR_INSUFFICIENT_RESOURCES 为浏览器侧挂起连接堆积的伴生症状，端口干净后自愈。
- **教训**：Windows 上"服务启动横幅正常" ≠ "端口归我"，双 LISTENING 是 Windows 独有形态，排障第一步先 `netstat -ano` 数 LISTENING 行数。

---
*维护约定：修复进 R10 时逐项勾稽；每项修完在 CHANGELOG 对应条目回链本文件锚点。*
