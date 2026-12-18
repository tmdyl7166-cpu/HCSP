# 第二轮独立审计报告（v5.0.1）

> 审计日期：2026-12-12　｜　对象：`D:\HC\HCSP` 当前工作树与 `dist/` 发布包　｜　方式：不引用第一轮修改记录，直接重读关键文件 + 真实执行验证。
> 结论先行：**代码层可发布；本轮发现 1 个 P2 功能缺陷、3 个 P3 问题，均已修复并复验。剩余项全部是外部条件限制（Windows 真机 / NVIDIA / 干净虚拟机 / 签名证书），标记 BLOCKED，不是代码缺陷。**

## 1. 审计范围与方法

独立重读并交叉核对以下链路，未以第一轮报告作为事实依据：

| 链路 | 文件 |
| --- | --- |
| 打包形态与安装载荷闭环 | `packaging/build_release.py`、`packaging/app.spec`、`packaging/app_onedir.spec`、`packaging/installer.spec` |
| 安装/卸载真实文件操作 | `installer/app_installer.py`、`installer/uninstaller.py` |
| 启动/退出清理与生命周期 | `app/main.py`、`app/core/cache.py`、`app/core/job_scheduler.py`、`app/ui/pages_extra.py` |
| 续跑台账真实位置 | `app/ai/assistant.py`（`_state_path` / `find_resumable`） |
| 授权与密钥边界 | `app/core/licensing.py`、`app/core/auth_config.py`、`app/core/secret_store.py` |
| 版本与文档口径 | `app/core/paths.py`、`packaging/version_*.txt`、`docs/*.md`、`README.md` |

真实执行：`compileall`、`tools/verification/_verify_v501.py`、`tools/verification/_verify_v501_win.py`、`tools/verification/_verify_w1_layout.py`、`tools/verification/_verify_w3_release.py`、`tools.selftest_policy`、`tools.selftest_perf_p0`、`tools.selftest_performance_monitor`、`tools.selftest_ui_new`，以及 2000 文件规模的 `clean_artifacts` 耗时基准。

## 2. 新发现问题（按 P0–P3 分类）

### P0：0 项

未发现会导致数据丢失、授权绕过、启动即崩溃或安装不可用的缺陷。

### P1：0 项（新增）

未发现新的 P1。既有安全边界限制见 §5，不属于本轮引入。

### P2：1 项（已修复）

**P2-01 `clean_artifacts()` 找错续跑台账目录，已完成任务的 `resume_*.json` 永远不会被清理。**

- 事实依据：`app/ai/assistant.py:1147` 的 `_state_path(out_dir, stamp)` 返回 `os.path.join(out_dir, f"resume_{stamp}.json")`，而 `run_video` 的 `out_dir` 是任务输出目录（`Outputs/`）。原 `app/core/cache.py` 第 2 步却遍历 `SETTINGS_DIR`，因此真实台账从未被扫到。
- 为什么第一轮没发现：`tools/verification/_verify_v501.py` 的沙箱把 `resume_done.json` / `resume_pending.json` 造在 `Settings/`，测试与实现“错得一致”，形成假 PASS。
- 修复：`clean_artifacts()` 同时扫描 `OUTPUTS_DIR`（真实位置）与 `SETTINGS_DIR`（历史遗留兼容），仅删除 `status=done`，保留未完成任务。
- 复验：`tools/verification/_verify_v501.py` 沙箱改为在 `Outputs/` 放假台账、`Settings/` 放遗留台账，断言两者都被删、`pending` 与 `result_*` 保留；**7/7 PASS**（dry_run 统计 4 个，实删 4 个）。

### P3：3 项（已修复）

**P3-01 启动 5s/8s 清理在 GUI 线程同步跑，窗口会二次卡顿。**

- 实测：2000 个中间产物文件时 `clean_artifacts` dry_run **3.43 s**、实删 **1.26 s**（本机 NVMe/Windows 11）。`auto_clean()` 还要全盘遍历 `Cache/`。
- 修复：`app/main.py` 的 `_stage_cache_clean()` 与 `_stage_artifacts_clean()` 改为 daemon 后台线程，Qt 主线程只负责定时触发；`--shot` 仍跳过。
- 复验：`compileall` EXIT 0；`_verify_v501.py` 调用点检查仍 PASS；`selftest_ui_new` **76/76 PASS**。

**P3-02 onedir → onefile 覆盖安装会残留约 400 MB 的 `_internal/`。**

- 事实依据：`install()` 只在 onedir 载荷时复制 `_internal`，onefile 分支不做清理；用户从 onedir 包换回默认 onefile 包时旧依赖目录一直留在安装目录。
- 修复：onefile 分支检测并 `shutil.rmtree(target / "_internal")`；onedir 升级仍采用覆盖合并，避免安装中断导致旧版本不可用。
- 复验：`tools/verification/_verify_w1_layout.py` 新增 **W1-3 onedir→onefile 覆盖安装清理**；**3/3 PASS**（覆盖后 `_internal` 不存在，`install.json` 更新为 `onefile`）。

**P3-03 验证脚本的卸载用例会清掉本机 HKCU 虚拟摄像头注册，污染后续 UI 自测。**

- 现象：先跑 `_verify_v501_win.py`（W4B-4 调 `uninstall(purge=True)`）或 `_verify_w1_layout.py`（W1-1/W1-2 同样调卸载），再跑 `tools.selftest_ui_new`，会出现 1 项 FAIL：`可见性检查能识别虚拟摄像头 · 桌面应用暂时看不到 "OBS Virtual Camera"`。
- 根因：`uninstaller.uninstall()` 按产品语义无条件清理 `HKCU\Software\Classes\CLSID\{A3FCE0F5-…}`；测试卸载临时目录时也触发了该清理。**不是 UI 回归，也不是产品缺陷**。
- 修复：两个验证脚本在 `finally` 中调用 `vcam.ensure_registered()` 恢复本机注册；随后 `selftest_ui_new` **76/76 PASS**，`vcam.registered()` 为 True。
- 说明：产品侧仍建议真机验收时按“安装→卸载→重装”顺序执行，避免把测试副作用误判为功能故障。

## 3. 第一轮关注点的独立结论

| 关注点 | 独立结论 | 证据 |
| --- | --- | --- |
| `installer.spec` 的 `payload/_internal` 是否与 `build_release.py --layout` 闭环 | **闭环成立**。`--layout onedir` → `app_onedir.spec`（`exclude_binaries=True` + `COLLECT`）→ `_flatten_onedir()` 把 exe 与 `_internal/` 平铺到 `build_payload/` → `installer.spec` 条件打包 `payload/_internal` → `install()` 按 `payload/_internal` 是否存在判定 `layout` 并复制。onefile 构建时 `build_payload` 被整目录清空，不会误带旧 `_internal`。 | 源码链路核对 + W1 3/3 PASS |
| `clean_artifacts()` 在 `--shot` / 异常退出时是否阻塞 | **`--shot` 已跳过**（启动 8s 与退出两处均有 `"--shot" not in sys.argv` / `in sys.argv` 判断）；**异常退出不会执行 `finally`**，不存在“异常时反而清理”的问题。正常退出仍是同步清理，实测 2000 文件约 1.26 s，属于可接受量级；本轮未改为异步，避免退出阶段线程被强杀导致半清理。 | `app/main.py:257`、耗时基准 |
| onedir 主程序构建成功是否等于安装流程端到端跑通 | **不等于**。本轮只验证到源码级 `install()` 对 onedir 占位载荷的复制/进度/`install.json`/卸载；**完整 onedir 安装器（约 1.4 GB）未构建、未真实安装**，标记 NOT RUN。默认交付仍是 onefile，不影响当前发布。 | W1 源码级 PASS；构建项 NOT RUN |
| `install.json` 新增 `layout` 字段的旧版本兼容性 | **无兼容风险**。全仓检索确认：`install.json` 只由 `installer/app_installer.py` 写入、由 `installer/uninstaller.py` 删除，**没有任何运行时/升级逻辑读取它**；旧版本不会解析该文件，新增字段不会破坏旧包。 | 全仓 `install.json` 引用均为测试或写入/删除 |
| 性能是否退化 | **启动路径无退化**：本轮把两次磁盘清理移出 GUI 线程，只会减少卡顿；`bench_startup` / `bench_realtime` 本轮未复跑，引用 M32 已发布基线（源码/onefile/onedir 中位 11.41 / 17.29 / 7.84 s；CPU 480/720/1080 = 0.571 / 0.643 / 0.200 fps）。**onedir 安装器完整安装耗时未测**（无完整 onedir 安装器）。 | `docs/performance/*.json`、本轮实测 |

## 4. 新发现但**未改代码**的观察项

| 项 | 结论 | 原因 |
| --- | --- | --- |
| `install.json` 非原子写入 | 风险极低 | 无消费者并发读取；写入发生在安装收尾，失败会走错误页；改为原子写收益小于改动风险 |
| onedir 同形态升级不清理 `_internal` 旧文件 | 可接受 | 覆盖复制保证新 DLL 生效；删除旧目录会让安装中断时旧版本不可用。仅在 onedir→onefile 切换时清理 |
| 设置页「立即清理中间产物」在 UI 线程执行 | 已知体验项（P3 级观察，未改） | 用户主动点击，1–3 s 停顿可感知但不影响数据；改异步需要跨线程回传 UI 状态，超出本轮最小修复范围 |
| 安装器永久码与 TOTP 同时填写时，TOTP 过期会整体失败 | 体验项 | 产品文案要求“任选其一”；同时填写属于边界操作，失败可重试，未改 |
| 卸载任意目录都会清 HKCU 虚拟摄像头注册 | 产品语义可接受 | 主程序下次启动 400 ms 会重新注册；测试脚本已做恢复。若未来支持多副本并存，再评估“按安装目录判定” |

## 5. 安全与授权边界（复核，不是新缺陷）

- 激活码只保存 SHA-256（`auth_config.ACTIVATION_HASHES`），不保存明文。
- 永久授权：DPAPI 加密 + HMAC-SHA256 签名 + 机器指纹（MachineGuid + 系统盘卷序列号）+ 原子写入。
- 一次性通行证：24 小时有效、单次消费、绑定本机。
- **限制（文档已声明，本轮再次确认）**：TOTP 密钥与 HMAC 密钥必须随离线程序分发；当前是拆分 + 异或混淆，能提高随手提取门槛，**不能宣称密码学意义上的不可提取**。具备逆向能力的攻击者理论上可提取并伪造授权。这是离线授权架构的固有边界，不是 v5.0.1 新增问题。

## 6. BLOCKED / NOT RUN 清单（需外部条件）

| 项 | 状态 | 所需条件 |
| --- | --- | --- |
| 新包安装器 GUI 全流程（TOTP 点击安装、首启、关闭重开、卸载重装） | NOT RUN | Windows 10/11 真机 + 当前 TOTP |
| 干净 Windows 虚拟机安装/卸载 | NOT RUN | 干净 Win10/11 VM |
| 物理摄像头实时链路 | NOT RUN | 带物理摄像头的 Windows 机器 |
| CUDA / TensorRT / DML 帧率 | BLOCKED / PENDING | NVIDIA 显卡 + 对应运行时 |
| 完整 onedir 安装器构建与安装 | NOT RUN | 额外约 1.5 GB 构建产物与构建时间（默认交付不需要） |
| 代码签名 / SmartScreen | NOT RUN | 代码签名证书 |
| 固定激活码安装 | NOT RUN | 固定 20 位激活码持有者 |

## 7. 最终判定

- 代码层：**PASS**（1 个 P2 + 3 个 P3 已修复，专项与回归全 PASS）。
- 发布包：**已按默认 onefile 形态重建**（1,191,277,146 字节 / 约 1136.1 MB，SHA256 `2ce1ff0cb639cf4bed22581b93edbd3074c7229449de4c6d77b84476836a16a1`），与 `dist/SHA256.txt` 一致，W3 5/5；最终 onefile 冻结主程序 `--shot` 出图并正常退出（onedir 为 M32 留档，未随 M34 重建）；最终包已按永久码安装至 `%LOCALAPPDATA%\NightSpiritAIFaceStudio` 并验证 `license.dat`、安装版 exe 与卸载器 UI。具体记录见 `docs/项目健康报告_v5.0.1.md` §H 与 `docs/打包与发布.md` §六。（M35 已于 2026-12-13 00:26:39 再次重建，SHA256 `f0946f8fc8b701fba8e9e83d68b2ecd2f40d08122745c4c84a5c295ebb9da76b`，以打包发布文档为准。）
- 上线建议：**可以进入真机验收**；在完成 §6 的安装器 GUI、干净虚拟机、物理摄像头与 CUDA 四项之前，不建议直接大规模推送生产环境；未签名包需接受 SmartScreen 提示。