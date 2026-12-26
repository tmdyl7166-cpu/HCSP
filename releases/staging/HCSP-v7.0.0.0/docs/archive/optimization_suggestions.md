# 夜灵 AI Face Studio v5.2.2 · 本地运行优化最终状态报告

> **v6.0.0 注（2026-12-20）**：本文写于 v5.x 时期，其中的 Ollama / 云端模型切换、7 个本机预设、AI 页人物勾选、AR 手动合成等描述已被 v6.0.0 取代；当前需求基线见 [v6/v6.0.0_final_state.md](v6/v6.0.0_final_state.md)，当前实现与验证见 [进度与差距评估.md](进度与差距评估.md) 与 [打包与发布.md](打包与发布.md) §六；v6.1.0 落地记录见 [v6/v6.1_optimization_record.md](v6/v6.1_optimization_record.md)。

> 验证日期：2026-12-20 01:48–02:06；重打包与文档同步：2026-12-20 02:14–02:50；M44 TOTP 调整与第 8 次构建：2026-12-20 03:43–03:58；M45 全功能复验、源码合并损坏修复与第 9 次构建：2026-12-20 06:12–06:42（本机实测）
> 验证机器：Windows 10 x64（19045）、4 核 / 8 GB、CPU-only（无 NVIDIA GPU、Ollama 无响应）、显示 1280×720、D: 可用约 5.4 GB、Python 3.12.10（`.venv`）
> 验证原则：优化复验阶段**只跑、只记录，不改产品代码**；M44 按修复计划修正版仅调整 TOTP 容差与失败时间提示（见 §11）；全部使用源码环境与最终包实测。
> 证据目录：`Cache/verify/20261220_optimization_verify/`、`Cache/verify/20261220_fixplan_review/`、`Cache/verify/20261220_final_verify/`

## 0. 关于原引用文件 `docs/optimization_suggestions.md`

开始验证时，本工作区**不存在** `docs/optimization_suggestions.md`（在 `docs/`、仓库根、`Cache/`、`C:/Users/Y/AppData/Local/Temp/` 及 `.git/index` 中均未找到同名文件）。为保证“最终状态报告”与“本地运行优化内容”都有可核对的口径，本报告以仓库中现有的两份优化记录 + 最终状态证据为基线：

| 基线 | 内容 | 位置 |
|---|---|---|
| M35 本地运行优化 | 14 项（P0×2、P1×3、P2×4、P3×5） | `docs/archive/v5.0.1_本地运行优化记录.md` |
| M36 启动授权与本地性能优化 | TOTP 倒计时、tile 并行、非阻塞预热、任务 ETA、磁盘压力清理 | `docs/archive/v5.1.0_启动授权与本地性能优化.md` |
| 最终状态证据 | 第 6 次构建、W3、冻结包冒烟、round18 复跑 | `Cache/verify/20261219_0645/_final_state.txt`、`docs/里程碑记录.md` M40–M42 |
| 当前状态与差距 | 发布/未完成清单 | `docs/进度与差距评估.md`、`README.md` |

本报告即本次核验后写入的“最终状态报告”。

## 1. 结论摘要

- **优化条目 22 项**（M35 14 项 + M36 8 项）：**21 项本机直接 PASS**；**1 项（安装器 150% DPI）** 受本机 1280×720 屏幕高度限制，100%/125% 实测 PASS，150% 按 `_fit_gate_window` 在 1080p 屏幕的 976px 高度模拟验证 PASS，并标注环境限制。
- **原有验证脚本**：多数直接通过；3 个旧脚本（`_verify_v501_fixes.py` FIX-7、`_verify_w1_layout.py` W1-1/W1-2、`_verify_v501_win.py` W4B-4）因未跟上 M39 新增的卸载安全校验出现**测试断言过期**，不是产品回归；对应行为已由本次专项脚本复验通过（见 §5、§6）。
- **最终发布包（2026-12-20 06:33:34 第 9 次构建 / M45）**：`dist/夜灵 AI Face Studio 安装程序.exe` **1,191,291,510 字节（1136.1 MB）**，SHA256 `6d42caeda4b03992719b6f6a1c77b1f498bb7bbd0f88746ad98348269ac35c7a`，`_verify_w3_release.py` **5/5 PASS**；冻结包冒烟：永久码安装 exit 0（46.8 s）→ 首启 `--shot` exit 0（32.1 s，1200×680 / 84,585 B）；TOTP 动态码安装 exit 0（22.9 s，`first_run.pass` 666 B）→ 首启消费后 `--shot` exit 0（13.5 s，1200×680 / 84,042 B）。上一版第 8 次构建（2026-12-20 03:49:11，1,191,293,750 B / `53f94888…`）与更早包均已被取代。
- **新增/修改**：新增本报告与 `Cache/verify/20261220_optimization_verify/`、`Cache/verify/20261220_fixplan_review/` 下的验证脚本/日志；M43 为文档同步与重打包（未改产品代码），M44 仅改 `app/core/licensing.py` 的 `TOTP_WINDOW=2`（±60 秒）与授权/安装器失败提示；`first_run.pass` 与 AI 按钮流转未改。 M45 从最后一次正常提交 `a73b53a` 恢复被 `gxx` 合并损坏的 11 个产品文件（保留 M44 TOTP 改动）并修复 `tools/selftest_chrome_vcam.py`，随后完成全功能实测与第 9 次构建（§12）。

---

## 2. M35 本地运行优化（14 项）逐项实测

| 编号 | 项目 | 结果 | 本次本地运行证据 |
|---|---|---|---|
| P0-1 | 安装器固定 TOTP 密钥 | ✅ PASS | `auth_config.TOTP_SECRET_BASE32` 32 字符、Base32 解码 20 字节；`licensing.totp_secret_base32()` 与常量一致；FIX-8 固定时刻码 `554651` 校验通过；安装器默认只显示倒计时、不泄露动态码，`HCSP_SHOW_TOTP_PREVIEW=1` 才显示（`verify_optimizations.log`） |
| P0-2 | 固定激活码安装后授权原子落盘 | ✅ PASS | FIX-1：永久码安装后 `Settings/license.dat` 落盘、`license_status_at` 通过；无效码被拒绝且不写 license；W4B-2 一次性通行证单次消费通过（`verify_v501_fixes.log`、`verify_v501_win.log`） |
| P1-1 | CPU 换脸批量 tile 推理 + 会话预热 | ✅ PASS（按记录：批量推理不可行，仅预热 + tile 并行） | 预热线程 `prewarm(include_restore=False)` 后台执行并回传 `done(True)`；M36 tile 并行 4 块逐块 `array_equal`、串行 1 线程 / 并行 4 线程；`selftest_perf_p0` 断言全部通过；`selftest_session_lifecycle` 6/6（`verify_optimizations.log`、`selftest_perf_p0.log`、`selftest_session_lifecycle.log`） |
| P1-2 | GFPGAN 开关完整传递 | ✅ PASS | FIX-3：`apply_restore_constraint` 把 `restore` 并入计划、`restore_faces` 位于质评前、不重复插入、关闭时保持原值；`selftest_gfpgan_gate` 4/4；`selftest_degradation` 12/12（`verify_v501_fixes.log`、`selftest_gfpgan_gate.log`、`selftest_degradation.log`） |
| P1-3 | 中间产物与缓存清理 | ✅ PASS | FIX-2：`days=7` 保留新产物、`days=0` 清理 1 个文件且保留结果/续跑；`_probe_cache_clean` PASS（含 `protect_after`）；`_verify_v501` 3.3d dry_run/实删语义 PASS；`selftest_report` 15/15；自定义磁盘压力清理 PASS（`probe_cache_clean.log`、`selftest_report.log`） |
| P2-1 | 安装器布局与按钮可见性 | ✅ PASS（150% 见 §6 环境限制） | FIX-6 按钮完整可见（bottom=646 / window=660）；`_probe_installer_ui.py` 100%/125% 通过；150% 在 1280×720 屏幕被 `_fit_gate_window` 压到 660 高，改用 976px 高度（1080p 屏幕取值）模拟后输入框/按钮完整可见（`verify_optimizations.log`、`probe_installer_ui.log`） |
| P2-2 | 选文件后预览立即刷新 | ✅ PASS | 自定义 UI 探针：AI 页目标路径写入后 `_media_preview_timer` 立即启动（180 ms），500 ms 后首帧与中央舞台已刷新；使用中文路径图片（`verify_ui_optimizations.log`） |
| P2-3 | AR 页面视频预览循环播放 | ✅ PASS | 自定义 UI 探针：`Cache/demo/target_video.mp4` 循环采样 3 个不同帧摘要；`_stop_preview_loop` 后 `_ensure_preview_loop` 可重启定时器（`verify_ui_optimizations.log`） |
| P2-4 | Dock 标题栏可点击展开/收起 | ✅ PASS | 自定义 UI 探针：`dock_title` / `dock_hint` 光标为手型且绑定 `_on_dock_head_click`；左键切换展开、右键忽略、二次点击还原（`verify_ui_optimizations.log`） |
| P3-1 | `--shot` 发布包严格门禁 | ✅ PASS | FIX-4：`sys.frozen=True` 且未设 `HCSP_ALLOW_UNLICENSED_SHOT` 时 `shot_mode_enabled` 为 False，设置后为 True；已安装包带环境变量实跑 exit 0（`verify_v501_fixes.log`、`installed_shot.png`） |
| P3-2 | 单实例管道残留清理 | ✅ PASS | 自定义探针：监听→唤醒→释放→释放后不可连接→残留清理后重新获取→再次唤醒，全链路通过（`verify_optimizations.log`） |
| P3-3 | 核心路径静默异常 | ✅ PASS | 自定义探针：注入 `FFmpegWriter` 启动异常后回退 `CvWriter`，并写入“ffmpeg 写入器启动失败，已改用 OpenCV/mp4v”日志（`verify_ui_optimizations.log`） |
| P3-4 | 中文字符路径兼容 | ✅ PASS | 中文目录/文件名 `imwrite_unicode` → `imread_unicode` 往返成功，色差 0.67；AI 预览中文路径目标图正常刷新；代码扫描确认质量热图/外部插件/AI 预览使用 Unicode 读写（`verify_optimizations.log`、`verify_ui_optimizations.log`） |
| P3-5 | 自测环境隔离（`HCSP_HOME` 残留） | ✅ PASS | `tools/selftest_*.py` 共 **48/48** 含 `HCSP_HOME` 隔离；本次 `selftest_policy` / `opt` / `queue` / `report` / `ui_new` / `layout_fit` 等均在隔离后通过（`verify_optimizations.log`） |

---

## 3. M36 启动授权与本地性能优化（8 项）逐项实测

| 编号 | 项目 | 结果 | 本次本地运行证据 |
|---|---|---|---|
| P0-1 | 启动授权窗口实时 TOTP 倒计时 | ✅ PASS | `ActivationDialog._tick_totp()` 输出“动态码每 30 秒刷新：剩余 15 秒”；`_totp_timer` 激活、间隔 250 ms；文本不含当前 6 位码与 Base32 密钥；剩余 ≤5 秒时红色（代码路径已核） |
| P0-2 | 安装器不泄露 TOTP 密钥 | ✅ PASS | 安装器 `totp_countdown` 显示“距离下次刷新：30s”；默认 `gate_hint` 为“动态码每 30 秒更新（剩余 Ns）”且不含当前码；`HCSP_SHOW_TOTP_PREVIEW=1` 才显示当前码 |
| — | 门禁顺序不变 | ✅ PASS（代码路径 + 授权用例） | `main.py` / `activation_dialog.py` 保持“永久授权 → 一次性首次通行证 → 每次启动 TOTP/固定码”；FIX-1、FIX-8、W4B-2 通过；完整 GUI 手工点击流程仍按 `docs/手动验证清单.md` 留证 |
| P1-1 | CPU 换脸 tile 并行推理 | ✅ PASS | 4 块假模型并行：串行与并行逐块 `array_equal`；串行线程数=1，并行线程数=4；`perf_parallel_tiles=False` 回退串行路径 |
| P1-2 | 启动模型预热不阻塞 UI | ✅ PASS | `_PrewarmWorker` 在后台线程调用 `prewarm(include_restore=False)` 并回传 `done(True)`；offscreen/`--shot` 跳过预热的代码路径保持（`main_window.py` 条件判断）；本次 offscreen UI 自测未误触发预热 |
| P2-1 | 任务页显示预计完成时间 | ✅ PASS | 自定义 ETA：处理中 5 s、排队 1 位 5 s、排队 2 位 15 s、已结束 0 s；`selftest_queue` 17/17（含“排队等待估算随进度刷新”） |
| P3-1 | 磁盘不足时强制清理中间产物 | ✅ PASS | 模拟可用 100 MB（<2 GB）：`forced_clean=True`，中间产物被清理、最终结果保留；模拟可用 50 GB：`forced_clean=False`，新中间产物保留 |
| — | 版本号同步 | ✅ PASS | `_verify_v501` 3.3a：`APP_VERSION=5.2.2`，`version_app/installer/uninstaller.txt` 均为 `(5, 2, 2, 0)` / `'5.2.2.0'`；W3-3 主程序/安装器文件版本 5.2.2.0 |

---

## 4. 已执行验证套件与结果（2026-12-20）

| 脚本/命令 | 退出码 | 结果 | 日志 |
|---|---:|---|---|
| `python -m compileall -q app installer tools packaging` | 0 | PASS | `compileall.log` |
| `python -m tools.env_check` | 0 | PASS（Windows 10 19045 / 8 GB / 4 核 / 磁盘 5.4 GB / 模型齐全，3 项建议为 CPU 环境提示） | `env_check.log` |
| `tools/verification/_verify_v501_fixes.py` | 1 | 7/8 PASS；**FIX-7 断言过期**（见 §6） | `verify_v501_fixes.log` |
| `tools/verification/_verify_v501.py` | 0 | **7/7 PASS**（版本/设置/调用点/清理/调度器/离屏设置页） | `verify_v501.log` |
| `tools/verification/_probe_cache_clean.py` | 0 | PASS（含 `protect_after`） | `probe_cache_clean.log` |
| `tools/verification/_probe_installer_ui.py` | 1 | 100%/125% PASS；**150% 受 720p 屏幕高度限制**（见 §6） | `probe_installer_ui.log` |
| `tools/verification/_verify_w1_layout.py` | 1 | 1/3 PASS（W1-3 onedir→onefile 清理 PASS；W1-1/W1-2 旧 purge 断言过期） | `verify_w1_layout.log` |
| `tools/verification/_verify_v501_win.py` | 1 | 3/4 PASS（DPAPI / 一次性通行证 / 虚拟摄像头注册 PASS；W4B-4 旧 purge 断言过期） | `verify_v501_win.log` |
| `tools/verification/_verify_w3_release.py` | 0 | **5/5 PASS**（最终包体积/SHA256/版本/归档 318 与 969 项） | `verify_w3_release.log` |
| `python -m tools.selftest_policy` | 0 | 全部 PASS（策略层自测全部通过） | `selftest_policy.log` |
| `python -m tools.selftest_opt` | 0 | **32/32 PASS**（83 s） | `selftest_opt.log` |
| `python -m tools.selftest_queue` | 0 | **17/17 PASS** | `selftest_queue.log` |
| `python -m tools.selftest_perf_p0` | 0 | 断言全部通过（21 s） | `selftest_perf_p0.log` |
| `python -m tools.selftest_report` | 0 | **15/15 PASS**（176 s） | `selftest_report.log` |
| `python -m tools.selftest_ui_new` | 0 | **76/76 PASS**（20 s） | `selftest_ui_new.log` |
| `python -m tools.selftest_layout_fit` | 0 | **181/181 PASS**（19 s） | `selftest_layout_fit.log` |
| `python -m tools.selftest_gfpgan_gate` | 0 | **4/4 PASS**（42 s） | `selftest_gfpgan_gate.log` |
| `python -m tools.selftest_degradation` | 0 | **12/12 PASS**（19 s） | `selftest_degradation.log` |
| `python -m tools.selftest_performance_monitor` | 0 | **8/8 PASS**，监控开销 0.17%（6 s） | `selftest_performance_monitor.log` |
| `python -m tools.selftest_session_lifecycle` | 0 | **6/6 PASS**（169 s） | `selftest_session_lifecycle.log` |
| `Cache/verify/20261220_optimization_verify/verify_optimizations.py` | 0 | **10/10 PASS**（专项探针，见 §5） | `verify_optimizations.log` |
| `Cache/verify/20261220_optimization_verify/verify_ui_optimizations.py` | 0 | **4/4 PASS**（专项探针，见 §5） | `verify_ui_optimizations.log` |
| 已安装 v5.2.2.0 主程序 `HCSP_ALLOW_UNLICENSED_SHOT=1 --shot` | 0 | **PASS**：24 s，出图 1200×680、87,881 字节 | `installed_shot.png` |

---

## 5. 本次新增专项探针（覆盖原脚本过期/未覆盖项）

### 5.1 `verify_optimizations.py`（10/10 PASS）

1. 安装器 TOTP 倒计时/预览开关/DPI：倒计时、默认不泄码、调试开关预览、100%/125% 可见、150% 在 976px 高度下输入框与按钮完整可见。
2. 启动授权窗口实时倒计时：Base32 32 字符/20 字节、250 ms 定时器、不泄露动态码。
3. tile 并行推理与串行等价：4 块逐块 `array_equal`，串行 1 线程 / 并行 4 线程。
4. 模型预热后台线程：`include_restore=False`，`done(True)` 回传。
5. 任务 ETA：5 / 5 / 15 / 0 s。
6. 磁盘压力强制清理：低磁盘 `forced_clean=True` 且保留最终结果；高磁盘 `forced_clean=False` 保留新产物。
7. 单实例管道残留清理：监听/唤醒/释放/清理/重新获取全链路。
8. 中文路径读写 / 自测隔离 / ffmpeg：色差 0.67，48/48 隔离，ffmpeg 随包解析成功。
9. 卸载器目标校验与作用域隔离：拒绝盘符根/仓库根/用户目录/无安装标记；临时目录卸载不误伤真实快捷方式与 HKCU；`purge` 未确认被拒绝。
10. 安装→卸载（purge + 二次确认）：安装 `version=5.2.2 / layout=onefile`，`uninstall(purge=True, confirmed=True)` 无残留。

### 5.2 `verify_ui_optimizations.py`（4/4 PASS）

1. P2-2 AI 工作台选文件后预览防抖刷新（中文路径，180 ms 防抖后首帧/舞台刷新）。
2. P2-3 AR 视频预览循环与恢复（3 个不同帧摘要；`_ensure_preview_loop` 重启定时器）。
3. P2-4 Dock 标题栏点击展开/收起（标题/提示绑定左键、右键忽略、状态可还原）。
4. P3-3 ffmpeg 写入器兜底日志（异常回退 `CvWriter` 并写日志）。

---

## 6. 发现与说明（非产品回归；均为测试脚本或环境限制）

### 6.1 旧验证脚本未跟上 M39 卸载安全加固（3 个脚本共 4 处 FAIL）

M39（v5.2.2）为卸载器增加了两项安全校验：`installer/uninstaller.py::validate_target()` 要求目标带 `install.json` 或主程序标记；`uninstall(purge=True)` 必须 `confirmed=True`（CLI `--yes` / 界面二次确认）。以下旧脚本仍按旧语义调用，因此断言失败：

| 脚本/项 | 失败原因 | 产品实际行为（本次已复核） |
|---|---|---|
| `_verify_v501_fixes.py` FIX-7 | 用无 `install.json`/主程序的临时目录调用 `uninstall(other)`，被 `validate_target` 拒绝 | 安全加固生效；自定义探针验证：盘符根/仓库根/用户目录/无标记目录均被拒绝；带标记的临时目录卸载不误删真实快捷方式与 HKCU；`uninstall(real)` 正常清理 |
| `_verify_w1_layout.py` W1-1、W1-2 | 安装后调用 `uninstall(target, purge=True)` 未传 `confirmed=True`，被二次确认拦截 | 未确认拒绝；自定义探针用 `uninstall(target, purge=True, confirmed=True)` 验证无残留；W1-3（onedir→onefile 清理）原样 PASS |
| `_verify_v501_win.py` W4B-4 | 同上，`purge=True` 未传 `confirmed=True` | 同上；其余 W4B-1/2/3（DPAPI、一次性通行证、虚拟摄像头注册）PASS |

**建议**（后续迭代，非本次修改）：更新这 3 个脚本：① 为临时安装目录补 `install.json`（或主程序标记）；② `purge=True` 时传 `confirmed=True`，并额外断言“未确认会被拒绝”；③ 保留恶意目标拒绝用例。本次未改测试脚本，避免扩大改动范围。

### 6.2 安装器 150% DPI 受 720p 屏幕高度限制

- 本机显示为 **1280×720**。`_fit_gate_window()` 将窗口高度限制为 `min(need_h, max(660, screen_h - 100))`，本机上限为 660；150% 缩放下内容 `reqheight=976`，因此输入框/按钮会被压出可视区——这是垂直空间不足，不是 DPI 逻辑错误。
- 100%/125% 在当前屏幕实测通过（输入框、按钮可见）。
- 用 `overrideredirect(True)` 绕过窗口管理器、给到 976px（1080p 屏幕下 `_fit_gate_window` 的实际取值）后，150% 输入框与按钮完整可见。建议在 ≥1080p 显示器上复跑 `_probe_installer_ui.py` 取得 150% 原生 PASS 证据，或让探针接受屏幕高度 clamp 并在模拟高度下验证。

### 6.3 与优化记录一致、未被夸大的部分

- `inswapper_128` 输入签名固定 `[1,3,128,128]` / `[1,512]`，**不支持 batch tile 推理**；本轮只复验了“会话预热 + tile 线程级并行”，未宣称固定倍速提速。
- `selftest_perf_p0` 的 ROI 贴回/编码器/NV12 缓存等价性断言全部通过；性能基线沿用 `docs/性能与画质基线.md`，本次未重做整片 A/B。
- CUDA / TensorRT / DML、Ollama 实网、干净虚拟机、代码签名、安装器 GUI 全流程人工点击：本机条件不具备，仍按 `docs/进度与差距评估.md` §6.5 与 `docs/手动验证清单.md` 记为待真机项。

---

## 7. 最终状态证据（2026-12-20 复核）

| 检查 | 结果 | 证据 |
|---|---|---|
| 最终安装包（M45） | `dist/夜灵 AI Face Studio 安装程序.exe` **1,191,291,510 B**，2026-12-20 06:33:34，SHA256 `6d42caeda4b03992719b6f6a1c77b1f498bb7bbd0f88746ad98348269ac35c7a`（与 `dist/SHA256.txt` 一致） | `w3_9.log`（W3 5/5）、`_final_state_m45.txt` |
| 文件版本 | 主程序 5.2.2.0 / 安装器 5.2.2.0；安装器归档 969 项、主程序归档 318 项，含 ffmpeg/OBS DLL/Qt/OpenCV/ORT/说明书/Models(8 文件)，无 ollama/.gguf | `w3_9.log` |
| 构建中间产物 | 主程序 167,923,451 B；卸载器 10,920,047 B；模型暂存 1031.8 MB；构建后已清理 `build/` 与 `build_payload/`，保留 `dist/` | `build_release9_work.log`、`_final_state_m45.txt` |
| 冻结包冒烟（M44 永久码，历史） | 安装程序 `--code <永久码> --target %TEMP%\hcsp_e2e_20261220_035556 --no-shortcuts --no-registry` exit 0（34.8 s）；`install.json` = 2026-12-20T03:56:30 / 5.2.2 / onefile / models_bundled=true；`license.dat` 666 B；`Models/` 8 文件；主程序 `HCSP_ALLOW_UNLICENSED_SHOT=1 --shot` exit 0（18.6 s），出图 **1200×680 / 84,169 B** | `smoke8_run.log`、`smoke8/shot_first_run.png` |
| 冻结包冒烟（M44 TOTP，历史） | `--code <当前 TOTP> --target %TEMP%\hcsp_totp_20261220_035659` exit 0（25.9 s）；`first_run.pass` 666 B 写入、`license.dat` 不存在；首启 `--shot` exit 0（14.9 s），出图 1200×680 / 84,654 B，首启后 `first_run.pass` 消失 | `smoke8_totp_run.log`、`smoke8_totp/shot_first_run.png` |
| 上一版安装包（M43，历史） | 2026-12-20 02:23:53 第 7 次构建：1,191,292,857 B / SHA256 `e05092aae290e1f2a86076215f31ab0ea4300f480704b6fd12de8896b85d43d6`；已被 M44 / M45 取代 | `Cache/verify/20261220_optimization_verify/_final_state_m43.txt` |
| 上一版安装包（2026-12-19，历史） | 2026-12-19 15:48:37 包：1,191,291,478 B / SHA256 `d5bf8762c6768c701785e17354997251973aabac662a5f85bc1636bd8298b2cb` | `Cache/verify/20261219_0645/_final_state.txt` |
| 本机已安装副本（历史） | `C:\Users\Y\AppData\Local\NightSpiritAIFaceStudio\夜灵 AI Face Studio.exe` 为 2026-12-19 22:40:38 安装的旧构建（167,923,752 B）；本次未覆盖用户安装，新包以临时目录安装冒烟验证 | `_installed_now.txt` |
| 工作区静态编译 | `compileall -q app installer tools packaging` exit 0 | `compileall.log` |

---

## 8. 复跑命令

```powershell
# 基础
& .venv\Scripts\python.exe -m compileall -q app installer tools packaging
& .venv\Scripts\python.exe -m tools.env_check

# 优化项专项（本次新增，覆盖 M35/M36 全部优化点）
& .venv\Scripts\python.exe Cache\verify\20261220_optimization_verify\verify_optimizations.py
& .venv\Scripts\python.exe Cache\verify\20261220_optimization_verify\verify_ui_optimizations.py

# 原验证脚本
& .venv\Scripts\python.exe tools\verification\_verify_v501.py
& .venv\Scripts\python.exe tools\verification\_verify_v501_fixes.py
& .venv\Scripts\python.exe tools\verification\_probe_cache_clean.py
& .venv\Scripts\python.exe tools\verification\_probe_installer_ui.py
& .venv\Scripts\python.exe tools\verification\_verify_w3_release.py

# 性能/界面回归
& .venv\Scripts\python.exe -m tools.selftest_perf_p0
& .venv\Scripts\python.exe -m tools.selftest_opt
& .venv\Scripts\python.exe -m tools.selftest_queue
& .venv\Scripts\python.exe -m tools.selftest_ui_new
& .venv\Scripts\python.exe -m tools.selftest_layout_fit
& .venv\Scripts\python.exe -m tools.selftest_gfpgan_gate
& .venv\Scripts\python.exe -m tools.selftest_degradation
& .venv\Scripts\python.exe -m tools.selftest_performance_monitor
& .venv\Scripts\python.exe -m tools.selftest_session_lifecycle
& .venv\Scripts\python.exe -m tools.selftest_report
```

> 注：`_verify_v501_fixes.py` / `_verify_w1_layout.py` / `_verify_v501_win.py` 的旧卸载断言失败见 §6.1；`_probe_installer_ui.py` 在 720p 屏幕的 150% 失败见 §6.2。

---

## 9. 最终判定

- **本地运行优化内容：全部有本机实跑证据**（M35 14 项 + M36 8 项；1 项 150% DPI 受屏幕高度限制已注明并模拟验证）。
- **未发现由这些优化引入的产品功能回归**；所有本次实际运行的产品路径（换脸性能、修复门禁、清理、TOTP/授权、并行 tile、预热、ETA、单实例、Unicode、Uninstaller 安全校验、虚拟摄像头、最终包 `--shot`）均通过。
- **遗留**：3 个旧验证脚本的断言需与 M39 卸载安全校验对齐（测试债务，不影响产品）；安装器 GUI 手工全流程、代码签名、CUDA/Ollama/干净虚拟机仍按既有文档为待真机/外部条件项。

---

## 10. M43 重新打包与文档同步记录（2026-12-20 02:14–02:50）

### 10.1 构建流程

- 预检：`tools.stamp_model_hashes --check` exit 0；`tools.verify_bundled_assets` 29/29；`packaging/build_release.py --preflight-only` exit 0（模型 8 个、ffmpeg、虚拟摄像头、内置文档）。
- 全量构建：`packaging/build_release.py`（onefile），02:15:38 启动 → 02:23:53 生成安装包；构建日志 `build_release7_stdout.log`、`build_release7_work.log`。
- 产物：主程序 167,923,525 B；卸载器 10,922,474 B；安装程序 **1,191,292,857 B**（SHA256 `e05092aae290e1f2a86076215f31ab0ea4300f480704b6fd12de8896b85d43d6`）；`dist/SHA256.txt` 一致。
- 校验：`_verify_w3_release.py` **5/5 PASS**（`w3_7.log`）；冻结包冒烟 `smoke7.ps1`：安装 exit 0（32.3 s），首启 `--shot` exit 0（14.2 s），出图 1200×680 / 84,652 B，`install.json` = 2026-12-20T02:26:47 / 5.2.2 / onefile / models_bundled=true，`license.dat` 666 B，`Models/` 8 文件。
- 构建后已清理 `build/`、`build_payload/` 与临时安装目录，仅保留 `dist/` 与验证日志。

### 10.2 同步文档

- `README.md`、`docs/README.md`：当前发布包哈希/体积/时间、M43 记录与文档索引。
- `发布说明.md`、`docs/打包与发布.md`：第 7 次构建、W3、冒烟与优化复验结果。
- `docs/进度与差距评估.md`、`docs/最终落地要求说明_v5.2.1.md`、`docs/发布落地操作手册_v5.2.1.md`：当前包状态与证据时点更新。
- `安装器GUI全流程验证记录.md`、`代码签名说明.md`、`回滚步骤.md`、`新机器验收说明.md`：包哈希、构建日期与未签名声明同步。
- `docs/内置化与离线交付.md`、`docs/安装与授权.md`、`docs/使用说明.md`：发布前清单、产品版本与界面基线同步。
- `docs/手动验证清单.md`：新增 §17（本地运行优化复验与第 7 次构建）。
- `docs/里程碑记录.md`：新增 M43，更新当前版本基线。





## 11. M44 TOTP 容差调整与第 8 次构建（2026-12-20 03:43–03:58）

### 11.1 修复计划核对结论

对用户提供的《Complete Fix Plan》逐项对照当前代码：

- **Issue 1（AI 合成执行流程）**：当前代码已实现双点击流程：`app/ui/ai_page.py::_start()` 第一次点击走 `_do_preview()`，第二次点击同一素材走 `_execute_preview()`；`_on_preview() → _handle_questions()` 在无问题时把 `btn_run` 置为“确认并执行”、启用按钮，并在 `_on_preview()` 末尾写入状态提示“方案已生成：可改下方阈值/羽化，确认后再执行”。实跑 `tools/selftest_ai_page.py` **19/19 PASS**（预览阶段未启动执行线程，改参后第二次点击采用 `threshold=0.42`）。`require_model_ready()` 仅检查 `engine.status.swap_ready`，而 `SwapEngine._probe()` 在必需模型文件齐全时即置真（当前实测 `swap_ready=True`、`model_block_reason` 为空）。`btn_execute` 隐藏是代码注释明确要求的“只保留底部操作条这一个主按钮”；计划中的 `_after_preview_setup()` 在 `_do_preview()` 启动后台线程后立即调用会提前启用按钮并造成同屏重复按钮。**因此不改 AI 页/模型就绪检查。**
- **Issue 2（TOTP 时序）**：`TOTP_WINDOW=1` 实测固定时刻 `-1/0/+1` 通过、`±2` 拒绝（约 ±30 秒时钟偏差）。按计划修正版将 `TOTP_WINDOW` 调为 **2**（±2 个 30 秒窗口，约 ±60 秒时钟偏差），满足时钟偏差容忍目标；但**不按原计划修改 `first_run.pass`**：`create_first_run_pass()` 无 `code` 参数，且通行证设计为 24 小时一次性有效，消费时重新 `verify_totp(stored_code)` 会让安装后超过 30 秒再首启的合法用户失败。`main.py` 的 Fix 5 无实质改动，保持现状。`_temporary()` 已有失败计数、锁定、清空输入；Google 验证码由手机端生成，程序只显示 250ms 自动倒计时，故不增加无意义的“刷新验证码”弹窗，仅在失败提示补充“请确认系统时间正确”。

### 11.2 实际代码改动（TOTP 容差 + 失败提示）

| 文件 | 改动 |
|---|---|
| `app/core/licensing.py` | `TOTP_WINDOW = 2`（原 1）；`verify_totp` 文档改为“允许前后各 60 秒时钟偏差” |
| `app/ui/activation_dialog.py` | `_temporary()` 失败提示补充“请确认系统时间正确（动态码每 30 秒刷新）” |
| `installer/app_installer.py` | GUI 两处“安装授权验证码错误或已过期”提示补充“请确认系统时间正确（动态码每 30 秒刷新）”；CLI `GATE_INVALID` 行未改 |

未改：`first_run.pass` 生成/消费语义、AI 页按钮流转、`require_model_ready`、`main.py` 启动门禁。

### 11.3 验证结果

| 检查 | 结果 | 日志 |
|---|---|---|
| TOTP 窗口探测 | `TOTP_WINDOW=2`：`-2..+2` 通过、`±3` 拒绝；当前时刻码通过 | `Cache/verify/20261220_fixplan_review/totp_window_probe.log` |
| 编译 | `compileall -q app installer tools packaging` exit 0 | `compileall_after_fix.log` |
| 优化专项回归 | `verify_optimizations.py` **10/10 PASS** | `verify_optimizations_after_fix.log` |
| 授权回归 | `_verify_v501_fixes.py` 7/8（FIX-7 旧脚本断言过期）；`_verify_v501_win.py` 3/4（W4B-4 同上） | `verify_v501_fixes_after_fix.log`、`verify_v501_win_after_fix.log` |
| AI 页流程 | `selftest_ai_page` **19/19 PASS** | `selftest_ai_page.log` |
| 最终包 W3 | **5/5 PASS**（1,191,293,750 B；SHA256 `53f94888…`；5.2.2.0；归档 318/969） | `w3_8.log` |
| 永久码冒烟 | 安装 exit 0（34.8 s）；首启 `--shot` exit 0（18.6 s，1200×680 / 84,169 B） | `smoke8_run.log` |
| TOTP 冒烟 | 安装 exit 0（25.9 s）；`first_run.pass` 666 B 写入、`license.dat` 不存在；首启 `--shot` exit 0（14.9 s，1200×680 / 84,654 B）；首启后 `first_run.pass` 消失 | `smoke8_totp_run.log` |

### 11.4 构建（第 8 次，onefile）

| 产物 | 体积 | 文件版本 |
|---|---|---|
| `build_payload/夜灵 AI Face Studio.exe` | 167,922,647 B | 5.2.2.0 |
| `build_payload/卸载.exe` | 10,922,347 B | 5.2.2.0 |
| `dist/夜灵 AI Face Studio 安装程序.exe` | **1,191,293,750 B（1136.1 MB），2026-12-20 03:49:11** | 5.2.2.0 |

- SHA256：`53f9488869c0b503253db6b3ddb1a23a7598d2f690e3b18e8cf240b001368bf5`（与 `dist/SHA256.txt`、`Get-FileHash` 一致）。
- 构建日志：`Cache/verify/20261220_fixplan_review/build_release8_stdout.log`、`build_release8_work.log`；最终状态：`_final_state_m44.txt`。
- 构建后清理 `build/`、`build_payload/` 与临时安装目录，保留 `dist/` 与验证日志。
- 上一版 M43 包（2026-12-20 02:23:53，1,191,292,857 B / `e05092aa…`）已被取代。


---

## 12. M45 全功能实测复验、源码合并损坏修复与第 9 次构建（2026-12-20）

### 12.1 结论

- **源码损坏已修复**：`gxx` 合并提交改写了 13 个产品文件，其中 11 个为损坏/未文档化改动（3 个语法错误、`realtime.py` 丢失 `LiveSwapper` 全部运行方法、`licensing.py` 错误导入、其余未文档化冗余）；已从最后一次正常提交 `a73b53a` 恢复，并保留 M44 的 TOTP 容差与失败提示。
- **全功能实测全部通过**：静态检查、40+ `selftest_*`、`verification/` 专项、`tools.smoke_test`、6 入口 `--shot` 截图、虚拟摄像头（含 Chrome）全部 PASS；3 个旧验证脚本各 1 处断言过期（非产品回归），安装器 150% DPI 受本机 720p 高度限制。
- **第 9 次构建**：`dist/夜灵 AI Face Studio 安装程序.exe` **1,191,291,510 字节（1136.1 MB）**，SHA256 `6d42caeda4b03992719b6f6a1c77b1f498bb7bbd0f88746ad98348269ac35c7a`，2026-12-20 06:33:34；W3 **5/5 PASS**；永久码与 TOTP 冻结包冒烟均通过。
- **上一版第 8 次构建**（2026-12-20 03:49:11，1,191,293,750 B / `53f94888…`）已被取代。

### 12.2 验证结果

| 检查 | 结果 | 日志 |
|---|---|---|
| `compileall -q app installer tools packaging` | exit 0 | `Cache/verify/20261220_final_verify/compileall.log` |
| `tools.env_check` | exit 0（3 项 CPU 建议） | `env_check.log` |
| `stamp_model_hashes --check` / `verify_bundled_assets` / 构建预检 | 通过 / 29/29 / 通过 | `stamp_model_hashes_check.log`、`verify_bundled_assets.log`、`preflight_build.log` |
| `selftest_micro` | **22/22**（449.67 s；微片 30.12 s vs 整片 430.56 s） | `selftest_micro.log` |
| 视频 / 续跑 / 返工 / 音轨 | `pipeline` PASS、`resume` 17/17、`rework` 12/12、`retry_auto` 11/11、`audio` 14/14、`video_ai` 9/9、`person` 9/9、`tracking` 14/14、`realtime_tracking` 12/12 | 各自 `.log` |
| AI / 规划 | `ai` 质量 pass（相似度 0.887）、`ai_page` 19/19、`replan` 20/20、`ai_presets` 22/22、`cloud_models` 30/30、`auto_provider` 11/11、`diagnose` PASS | 各自 `.log` |
| 画质 / 降级 / 核心 | `quality` 5/5、`swap` PASS、`degradation` 12/12、`fallback` 8/8、`gfpgan_gate` 4/4、`identity` 7/7、`occlusion_gate` PASS、`session_lifecycle` 6/6、`performance_monitor` 8/8、`opt` 32/32、`queue` 17/17、`report` 15/15、`policy` PASS、`analysis` 17/17、`hardware` 18/18、`cancel` 10/10、`vram` 27/27（1 项 GPU SKIP）、`backend` PASS、`ort_perf` PASS、`perf_p0` PASS | 各自 `.log` |
| UI / 真实操作 | `ui_new` 76/76、`ui_layout_v2` 56/56、`layout_fit` 181/181、`smoke_test` exit 0（133.6 s）、6 入口 `--shot` exit 0 | `results_gui.csv`、`smoke_test_run3.log`、`shot_*.png` |
| 真实流程专项 | `_verify_ai_workbench` 16/16、`_verify_ai_video` 5/5、`_verify_ar_manual` 5/5 | 各自 `.log` |
| 实时 / 虚拟摄像头 | `realtime` 10/10、`vcam` 1280×720 左红右蓝、`vcam_app` 色差 0.4、`chrome_vcam` 1280×720 左红右蓝（修复测试脚本后） | 各自 `.log` |
| 授权 / 安装器 | `_verify_v501` 7/7、`verify_optimizations` 10/10、`verify_ui_optimizations` 4/4、`probe_cache_clean` PASS；旧脚本 3 处断言过期；`probe_installer_ui` 150% 受屏幕限制 | 各自 `.log` |
| 最终包 W3 | **5/5 PASS**（1,191,291,510 B；SHA256 `6d42caed…`；5.2.2.0；归档 318/969） | `w3_9.log` |
| 永久码冒烟 | 安装 exit 0（46.8 s）；首启 `--shot` exit 0（32.1 s，1200×680 / 84,585 B） | `smoke9_run.log` |
| TOTP 冒烟 | 安装 exit 0（22.9 s）；`first_run.pass` 666 B；首启 `--shot` exit 0（13.5 s，1200×680 / 84,042 B），首启后 `first_run.pass` 消失 | `smoke9_totp_run.log` |

### 12.3 构建（第 9 次，onefile）

| 产物 | 体积 | 文件版本 |
|---|---|---|
| `build_payload/夜灵 AI Face Studio.exe` | 167,923,451 B | 5.2.2.0 |
| `build_payload/卸载.exe` | 10,920,047 B | 5.2.2.0 |
| `dist/夜灵 AI Face Studio 安装程序.exe` | **1,191,291,510 B（1136.1 MB），2026-12-20 06:33:34** | 5.2.2.0 |

- SHA256：`6d42caeda4b03992719b6f6a1c77b1f498bb7bbd0f88746ad98348269ac35c7a`（与 `dist/SHA256.txt`、`Get-FileHash` 一致）。
- 构建日志：`Cache/verify/20261220_final_verify/build_release9.log`、`build_release9_work.log`；最终状态：`_final_state_m45.txt`。
- 构建后已清理 `build/`、`build_payload/` 与临时安装目录，保留 `dist/` 与验证日志。

### 12.4 复跑命令

```powershell
# 静态与预检
& .venv\Scripts\python.exe -m compileall -q app installer tools packaging
& .venv\Scripts\python.exe -m tools.env_check
& .venv\Scripts\python.exe packaging\build_release.py --preflight-only

# 全功能（按需分组串行执行）
& .venv\Scripts\python.exe -m tools.selftest_micro
& .venv\Scripts\python.exe -m tools.selftest_pipeline
& .venv\Scripts\python.exe -m tools.selftest_ai_page
& .venv\Scripts\python.exe -m tools.selftest_realtime
& .venv\Scripts\python.exe -m tools.selftest_chrome_vcam
& .venv\Scripts\python.exe -m tools.smoke_test

# 构建与产物校验
& .venv\Scripts\python.exe packaging\build_release.py
& .venv\Scripts\python.exe tools\verification\_verify_w3_release.py
```

> 以下为原始优化建议清单（合并时保留），供后续迭代参考；最终状态与实测结论以上文 §1–§12 为准。

## 附录 A：运行/处理/合成效果优化建议（原始清单，25 项）

> **目的**：在不破坏已有功能、不重写核心业务逻辑的前提下，通过延迟加载、缓存、自适应调度、线程/资源优化等方式提升启动速度、实时帧率、内存/显存使用率以及 UI 交互的流畅度。

### 1. 启动与首次就绪时间

| # | 建议 | 现状/依据 | 实施要点（不改功能） |
|---|------|-----------|----------------------|
| 1 | **把非必需的重工作作“后置”** | v5.2.2 已将 `ensure_vendor_assets()`, `vcam.ensure_registered()`, `cache.auto_clean()` 从 `win.show()` **之前** 移到 **之后**，分三个阶段（0 ms / 400 ms / 5 s）执行。 | • 对其它只在“首次使用时才需要”的模块（如某些体积较大的备用模型、日志清理、统计埋点）同样采用“延迟加载 + 进度提示”。<br>• 在主界面底部状态栏显示“正在后台预热…”，用户不感到卡顿。 |
| 2 | **模型热‑pre‑warm 只在需要时** | `LiveSwapper.set_source()`/`set_options()` 已经做一次一次性预热，但目前在 **每次启动摄像头页** 时都会运行。 | • 将预热改为 **懒加载**：只有当用户点击“开启实时换脸”才进行第一次预热，并在完成后把 `session` 缓存入 `ModelManager`。<br>• 若用户直接离线合成，则跳过预热，直接使用已缓存的会话。 |
| 3 | **启动时只加载“当前页面所需”的模型** | `ModelManager` 目前在 init 时会尝试加载清单中所有标记的模型。 | • 在 `ModelManager.__init__` 中把 `auto_load=False`，改为 **按需 `load_model("inswapper")` / `load_model("arcface")`**。<br>• 页面切换时再按需加载，并在卸载时调用 `release_sessions()` 释放内存。 |

### 2. 推理 / ONNX 运行时优化

| # | 建议 | 现状/依据 | 实施要点 |
|---|------|-----------|----------|
| 4 | **缓存 ORT `Input/Output` 名称** | `SwapEngine._session()` 已检测代数变化并清空 `_io_cache`（`swap.py` 402‑404），但每一帧仍会重新 `session().run()`。 | • 在 `SwapEngine` 内部保持一个 **每模型一次的 `input_name ↔ output_name` 映射**，后续帧直接用已缓存的名称传入数据，省去 `get_input_names` 的开销。 |
| 5 | **使用 pinned (page‑locked) 内存或 numpy 共享缓冲** | 目前帧在 OpenCV (BGR) ↔ ONNX (RGB) 之间通过 `cv2.cvtColor` 拷贝。 | • 在摄像头采集段使用 `cv2.VideoCapture.set(cv2.CAP_PROP_BUFFERSIZE, 1)`（已做）并尝试 `np.ascontiguousarray` 后直接传给 ORT，减少中间拷贝。 |
| 6 | **启用 ORT `intra_op_num_threads / inter_op_num_threads` 与硬件匹配** | `ModelManager._options()` 目前默认只使用 `CPUExecutionProvider`；未显式设置线程数。 | • 在 `settings` 中暴露 “推理线程数”开关（默认 = `os.cpu_count()`），并在 `ModelManager.__init__` 中传入 `providers=[("CPUExecutionProvider", {"intra_op_num_threads": N, "inter_op_num_threads": M})]`。 |
| 7 | **关闭不必要的后处理（如融合）时直接返回原帧** | `LiveSwapper` 默认 realtime 模式已经“丢最旧”，但在出现低帧率时仍会进行颜色匹配与羽化。 | • 在 `set_options` 中增加 `force_early_exit=True` 标志：当检测到单帧耗时 > 预设阈值（如 120 ms）时直接返回上一帧 `_latest`，避免多余运算。 |
| 8 | **批量处理离线任务** | 离线合成目前是“逐帧”跑 ORT。 | • 在 `JobScheduler` 离线模式下，将相邻帧打包成一个 batched ONNX `InferenceSession.run()`（ORT 支持一次性传入多个输入，形状 `(N, C, H, W)`）。<br>• 批次大小根据显存自适应（默认 4‑8），完成后再按原顺序写输出。 |

### 3. 記憶體 / 资源管理

| # | 建议 | 现状/依据 | 实施要点 |
|---|------|-----------|----------|
| 9 | **会话生命周期的精确计数与自动回收** | `ModelManager._generation` 已递增以通知 `SwapEngine` 清空输入名缓存（`model_manager.py` 592‑593），但未在异常退出时保证释放。 | • 在 `SwapEngine.run()` 的异常分支（`except Exception`) 中统一调用 `release_sessions()`，并把 `_latest` 设为上一有效帧（与 v5.2.1 记录的“异常不写入失败帧”相呼应）。 |
| 10 | **中间产物的内存上限与自动清理** | `cache.py` 已有 `clean_artifacts(days=7)`，但任务进行时可能累积大量 `segments/` 与 `sample_*.jpg`。 | • 在 `LiveSwapper` 每 N 帧（如 30 帧）检查一次缓存大小，超出阈值（如 1 GB）时调用 `clean_artifacts(days=0)` 只保留最近 2 GB，防止磁盘爆满导致卡死。 |
| 11 | **虚拟摄像头输出缓存** | `VirtualCamera` 目前每帧都写入共享内存，但若消费端（OBS）暂时未读，会阻塞推理线程。 | • 在 `_tick()` 中（`camera_page.py` 1402）已有“后台无产出时重发 `_last_frame`”的逻辑，进一步优化为 **“仅在检测到消费端已就绪（通过 `vcam.is_active()`）时才写入新帧，否则只更新元数据**；避免因消费端慢而导致主线程等待。 |
| 12 | **显存使用的软上限** | `LiveSwapper.set_options(max_side=…)` 可控制输出分辨率，但内部 ORT 会分配固定显存。 | • 在 `ModelManager` 初始化时根据 `gpu.snapshot()` 返回的显存大小，自动调整每个模型的 `session_options.memory_limit`（如果 Ort 支持），防止显存不足时的 OOM。 |

### 4. UI 与线程响应

| # | 建议 | 现状/依据 | 实施要点 |
|---|------|-----------|----------|
| 13 | **按钮防重复（`button_guard`）的冷却时长根据任务粒度自适应** | 目前固定 `cooldown_ms=800‑1000`（`support.py` 297）。 | • 在 `button_guard` 中引入 `task_aware=True` 时，根据被装饰函数的 `estimated_ms()`（从 `performance_monitor` 里读最近均值）动态调整冷却时长，避免在轻量操作上过度卡顿。 |
| 14 | **进度对话框的非阻塞显示** | 目前的错误/提示框已加入 `_DIALOG_LOCK` 防重入（`support.py`）。 | • 对长耗时任务（如 GFPGAN 修复）使用 **`QProgressDialog`** 配合 `QThread`，并在 dialog 的 `canceled` 信号中通过 `button_guard` 的 “异常立即释放” 提前终止子任务。 |
| 15 | **实时帧率在状态栏实时显示** | `PerformanceMonitor` 已记录每帧耗时到 JSON，但 UI 层未实时展示。 | • 在主窗口状态栏每秒更新一次 `fps = 1000 / avg_total_ms`（从 monitor 读取最近 100 条），让用户直观感知性能变化。 |
| 16 | **页面懒初始化的进一步细粒度** | `refresh_all()` 只刷当前可见页（`realtime.md` 146），但某些子控件仍在 `showEvent` 中做全局扫描。 | • 在 `AiPage` / `CameraPage` 的 `showEvent` 中增加 `if not self._initialized: …` 门控，并把“模型清单扫描、GPU 探测”放入 `QTimer.singleShot(0, …)` 延迟执行，避免页面弹出瞬间卡顿。 |

### 5. 合成效果 / 画质‑性能平衡

| # | 建议 | 现状/依据 | 实施要点 |
|---|------|-----------|----------|
| 17 | **自适应 `swap_boost_auto` 根据实时显负载动态调整** | 已有 `swap_boost_auto`（默认开，上限 256 / 384 / 512）但固定。 | • 在 `LiveSwapper.run()` 中每 5 s 采样一次 CPU/GPU 负载，若检测到持续 > 80%，自动将 `boost` 下调至下一级（如从 512 → 256），并在状态栏提示“因负载自动降低增强级别”。 |
| 18 | **ROI ‑ 像素增强的缓存** | v4.6 已把“贴回改成 ROI 运算”，单脸贴回从 396 ms → 80 ms（`README.md` 122）。 | • 对相同（source‑face‑id、target‑frame）的 ROI 结果做 **LRU 缓存**（大小 20‑30），避免对已处理过的小块再次做 pixel‑unshuffle / shuﬄe。 |
| 19 | **GFPGAN 门禁的二次检测** | 已有遮挡分 >0.45 跳过修复（`README.md` 85），但在某些边缘情况（半遮挡）可能仍然触发不必要的 GFPGAN。 | • 在 `occlusion.analyze_face` 后再检测 “边缘梯度变化”。若边缘变化极小，直接标记为 “no‑repair needed”，省去 GFPGAN 的 86 s/张开销。 |
| 20 | **色彩匹配的自适应强度** | 目前色彩匹配是固定参数。 | • 在 `color_match()` 中根据 “源图与目标图的整体亮度差” 与 “饱和度差” 按比例缩放匹配系数，避免在色差小的场景下过度增强（这也间接降低了融合开销）。 |

### 6. 其它微小但易实现的改进

| # | 建议 | 简要说明 |
|---|------|----------|
| 21 | **日志/崩溃前的脱敏** | `support.py` 已有 `_sanitize()`，确保在 `write_crash()` 中自动屏蔽盘符路径、授权文件名与 64 位哈希，防止敏感信息外泄。 |
| 22 | **单实例命名管道的健全清理** | `main.py` 已有 `_release_single_instance()`（最多重试 3 次），但在异常终端（如强制 Kill）可能残留。<br>• 在进程 `atexit` 注册时额外调用 `_release_single_instance()`，确保退出时 toujours 清理。 |
| 23 | **配置持久化的原子写入与校验和** | `settings.py` / `project.py` 已有 “写前 `.bak` → `.tmp` → `fsync` → `replace`” 模式，保证文件损坏时可恢复。<br>• 在 `settings.save()` 中再加一层 **校验和**（SHA‑256）写入 `.tmp`，`load()` 读取后校验一致性，若不一致自动回 `.bak`。 |
| 24 | **多语言 / 字符串常量的集中管理** | 目前部分提示文案散落在 `.py` 文件中，易导致文字与逻辑耦合。<br>• 把所有 UI 字符串抽离至 `app/resources/strings_zh.json`（或已有的 i18n 结构），便于后期维护且不会改变运行逻辑。 |
| 25 | **依赖版本锁定的自检脚本** | `requirements.txt` 已固定 `opencv‑python==4.14.0.94`、`onnxruntime==1.32.0`。<br>• 在 `tools/selftest_policy` 中新增一条 “检查已安装版本是否匹配”，若不匹配则弹出警告（不阻止运行），帮助用户避免因依赖升级导致的性能退化。

---
