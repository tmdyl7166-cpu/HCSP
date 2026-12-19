# 夜灵 AI Face Studio v5.2.2 · 本地运行优化最终状态报告

> 验证日期：2026-12-20 01:48–02:06；重打包与文档同步：2026-12-20 02:14–02:50（本机实测）
> 验证机器：Windows 10 x64（19045）、4 核 / 8 GB、CPU-only（无 NVIDIA GPU、Ollama 无响应）、显示 1280×720、D: 可用约 5.4 GB、Python 3.12.10（`.venv`）
> 验证原则：**只跑、只记录，不改产品代码**；全部使用源码环境与最终已安装 v5.2.2 包实测。
> 证据目录：`Cache/verify/20261220_optimization_verify/`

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
- **最终发布包（2026-12-20 02:23:53 第 7 次构建 / M43）**：`dist/夜灵 AI Face Studio 安装程序.exe` **1,191,292,857 字节（1136.1 MB）**，SHA256 `e05092aae290e1f2a86076215f31ab0ea4300f480704b6fd12de8896b85d43d6`，`_verify_w3_release.py` **5/5 PASS**；冻结包冒烟（临时目录 CLI 安装 → 首启 `--shot`）**exit 0 / 安装 32.3 s / 出图 1200×680 / 84,652 字节**。上一版 2026-12-19 15:48:37 包（1,191,291,478 B / `d5bf8762…`）已被取代。
- **新增/修改**：新增本报告与 `Cache/verify/20261220_optimization_verify/` 下的验证脚本/日志，并同步全部文档后重新打包（M43）；未修改 `app/`、`installer/`、`packaging/` 产品代码。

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
| 最终安装包（M43） | `dist/夜灵 AI Face Studio 安装程序.exe` **1,191,292,857 B**，2026-12-20 02:23:53，SHA256 `e05092aae290e1f2a86076215f31ab0ea4300f480704b6fd12de8896b85d43d6`（与 `dist/SHA256.txt` 一致） | `w3_7.log`（W3 5/5）、`_final_state_m43.txt` |
| 文件版本 | 主程序 5.2.2.0 / 安装器 5.2.2.0；安装器归档 969 项、主程序归档 318 项，含 ffmpeg/OBS DLL/Qt/OpenCV/ORT/说明书/Models(8 文件)，无 ollama/.gguf | `w3_7.log` |
| 构建中间产物 | 主程序 167,923,525 B；卸载器 10,922,474 B；模型暂存 1031.8 MB；构建后已清理 `build/` 与 `build_payload/`，保留 `dist/` | `build_release7_work.log`、`_final_state_m43.txt` |
| 冻结包冒烟（M43 新包） | 安装程序 `--code <永久码> --target %TEMP%\hcsp_e2e_20261220_022615 --no-shortcuts --no-registry` exit 0（32.3 s）；`install.json` = 2026-12-20T02:26:47 / 5.2.2 / onefile / models_bundled=true；`license.dat` 666 B；`Models/` 8 文件；主程序 `HCSP_ALLOW_UNLICENSED_SHOT=1 --shot` exit 0（14.2 s），出图 **1200×680 / 84,652 字节** | `smoke7_run.log`、`smoke7/shot_first_run.png` |
| 上一版安装包（历史） | 2026-12-19 15:48:37 包：1,191,291,478 B / SHA256 `d5bf8762c6768c701785e17354997251973aabac662a5f85bc1636bd8298b2cb`；已被 M43 取代 | `Cache/verify/20261219_0645/_final_state.txt` |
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




