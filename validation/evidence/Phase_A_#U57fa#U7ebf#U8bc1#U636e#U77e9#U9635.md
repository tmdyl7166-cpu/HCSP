# Phase A · 基线复测与证据矩阵（HCSP v6.3.2.1）

> 阶段目标：不改 `app/` 业务代码，先把现状跑成可引用证据，区分「真实运行时缺陷 / 测试夹具或口径漂移 / 待复核界面回归 / 环境阻塞」。
> 口径：单项结论 `PASS / FAIL / BLOCKED / NOT RUN / PARTIAL`；证据必须落到「代码位置 / 可执行命令 / 日志或产物」之一；复测不到的标 BLOCKED/NOT RUN，不写 PASS。
> 本文与 `reports/HCSP_源码对照与执行方案.md` §1 三分类矩阵配套；说明书副本 `reports/HCSP_最终目标说明书.md`（18 章）。

## 0. 元信息

| 项 | 值 | 证据 |
|---|---|---|
| 项目根 | `D:\A\HCSP` | — |
| 版本 | `APP_VERSION = "6.3.2.1"`（四段）；打包三件套 `packaging/version_app.txt / version_installer.txt / version_uninstaller.txt` 均 `(6,3,2,1)` | `app/core/paths.py`；`packaging/version_*.txt` |
| Python / 依赖 | Python 3.12.10（`.venv`）；PySide6 6.12.1、opencv 4.14.0.94、numpy 2.5.5、onnxruntime 1.32.0、imageio-ffmpeg 0.8.2、pygrabber 0.2、onnx 1.23.2 | 已 `import` 验通；`.venv` |
| 运行环境 | Windows 虚拟机（VirtualBox Graphics Adapter，无 NVIDIA），CPU-only；8GB 内存，测试时可用内存 2541 MB（llama-server 回收后实测 4807 MB） | 运行器 `_memory_ok()` 阈值 2500 MB；`Get-CimInstance Win32_OperatingSystem` |
| 授权 | `licensing.license_status()` → `(True, "本机已永久激活")`；启动日志「授权状态：本机已永久激活」 | `Logs/app.log` 2026-12-23 04:11:01 |
| 静态检查 | `compileall -q app tools` 退出码 0，无语法错误 | 本轮复跑，`COMPILE_EXIT=0` |
| 测试入口 | `tools/test_runner.py`（不依赖 pytest；`python -m unittest` 与 `python tools/xxx.py` 子进程，`QT_QPA_PLATFORM=offscreen`，清 `HCSP_HOME`） | `tools/test_runner.py` |
| 套件汇总 | Tier-1 37 项 27 PASS / 8 FAIL / 2 SKIP，844 用例，310.36s；Tier-2 32 项 23 PASS / 7 FAIL / 2 未执行（含 1 超时），342 用例，2316.04s | `reports/archive_phaseA/tier1_run.log`、`tier2_run.log` |
| 历史基线 | 2026-12-22 旧报告已备份 `reports/archive_phaseA/`（`test_results.json`、`test_summary.md`、`tier1_run.log`、`tier2_run.log`、`fail_*.log`） | `reports/archive_phaseA/` |

**前置开关（未开启时对应用例 SKIP/NOT RUN）**：`HCSP_TEST_NETWORK=1` 才跑网络/API 项；`HCSP_TEST_CAMERA=1` 才探测摄像头；`_models_present()` 需 yunet / inswapper_128 / inswapper_emap / arcface 四件齐备；演示素材由运行器调 `tools.make_demo.ensure_demo_assets()` 现造。

---

## 1. 自动化套件逐项结果

### 1.1 Tier-1（37 项，`tier1_run.log`）

| # | 套件 | 结论 | 用例 | 耗时 | 根因归类（见 §2） |
|---|---|---|---|---|---|
| 1 | test_tracking_fsm | PASS | 23 | 2.68s | — |
| 2 | test_realtime_liveswapper | PASS | 11 | 1.94s | — |
| 3 | test_video_task | PASS | 22 | 17.6s | — |
| 4 | test_quality_loop | PASS | 9 | 1.36s | — |
| 5 | test_model_service | PASS | 9 | 0.83s | — |
| 6 | test_generative | PASS | 6 | 1.54s | — |
| 7 | test_shot_plan | PASS | 12 | 1.04s | — |
| 8 | test_task_manager | PASS | 13 | 1.88s | — |
| 9 | test_task_ui | PASS | 5 | 3.07s | — |
| 10 | test_ai_workbench | **FAIL** | 8 | 0.76s | F1（夹具口径漂移） |
| 11 | test_workbench_flow | **FAIL** | 31 | 54.49s | D1（2 例）+ F1（3 例） |
| 12 | test_workbench_ui | **FAIL** | 6 | 69.55s | D1（3 例）+ F1（1 例） |
| 13 | test_security | **FAIL** | 18 | 3.24s | D2（1 例） |
| 14 | test_camera_lifecycle | PASS | 12 | 5.23s | — |
| 15 | test_virtual_camera | PASS | 14 | 2.27s | — |
| 16 | selftest_scene_change | PASS | 6 | 0.54s | — |
| 17 | selftest_ai_presets | PASS | 15 | 0.38s | — |
| 18 | selftest_diagnose | PASS | 4 | 0.44s | — |
| 19 | selftest_hardware | PASS | 18 | 1.88s | — |
| 20 | selftest_identity | PASS | 7 | 0.52s | — |
| 21 | selftest_temporal | PASS | 7 | 0.90s | — |
| 22 | selftest_occlusion_gate | PASS | 9 | 0.96s | — |
| 23 | selftest_opt | PASS | 28 | 1.29s | — |
| 24 | selftest_performance_monitor | PASS | 8 | 5.93s | — |
| 25 | selftest_cancel | PASS | 10 | 1.68s | — |
| 26 | selftest_queue | PASS | 17 | 2.57s | — |
| 27 | selftest_serial_queue | PASS | 0 | 2.10s | 0 用例（无新断言） |
| 28 | selftest_ui_new | PASS | 72 | 42.38s | — |
| 29 | selftest_layout_fit | **FAIL** | 181 | 8.63s | F10（待 Phase F 复核） |
| 30 | selftest_no_scroll | **FAIL** | 142 | 25.98s | F10（待 Phase F 复核） |
| 31 | selftest_ui_layout_v2 | **FAIL** | 57 | 5.07s | F10（待 Phase F 复核） |
| 32 | selftest_v623 | **FAIL** | 24 | 3.99s | F9（断言口径漂移） |
| 33 | selftest_v625 | PASS | 40 | 28.04s | — |
| 34 | selftest_vcam | PASS | 0 | 6.32s | 0 用例（环境/夹具） |
| 35 | selftest_vcam_app | PASS | 0 | 3.28s | 0 用例（环境/夹具） |
| 36 | selftest_api_activation | SKIP | — | — | 需 `HCSP_TEST_NETWORK=1` |
| 37 | selftest_chrome_vcam | SKIP | — | — | 需 `HCSP_TEST_NETWORK=1` |

### 1.2 Tier-2（32 项，`tier2_run.log`）

| # | 套件 | 结论 | 用例 | 耗时 | 根因归类（见 §2） |
|---|---|---|---|---|---|
| 1 | selftest_policy | **FAIL** | 14 | 1.42s | F7（静态扫描误报） |
| 2 | selftest_report | PASS | 15 | 174.67s | — |
| 3 | selftest_quality | PASS | 5 | 65.89s | — |
| 4 | selftest_backend | PASS | 0 | 1.44s | 0 用例 |
| 5 | selftest_ai | PASS | 0 | 18.41s | 0 用例 |
| 6 | selftest_audio | PASS | 14 | 176.18s | 真实视频 + 音轨合并回读通过 |
| 7 | selftest_model_hotswap | PASS | 0 | 74.21s | 0 用例 |
| 8 | selftest_degradation | PASS | 12 | 4.66s | — |
| 9 | selftest_session_lifecycle | PASS | 6 | 60.13s | — |
| 10 | selftest_pipeline | **FAIL** | 0 | 0.94s | F2（演示素材路径口径漂移） |
| 11 | selftest_resume | PASS | 17 | 130.82s | 断点续跑持久化通过 |
| 12 | selftest_rework | PASS | 12 | 98.60s | 微片返工链路通过 |
| 13 | selftest_micro | BLOCKED | — | >300s（2 次尝试） | 环境超时；微片产物存疑（见 §3.5） |
| 14 | selftest_video_ai | PASS | 0 | 227.04s | 0 用例 |
| 15 | selftest_replan | PASS | 20 | 43.95s | — |
| 16 | selftest_retry_auto | PASS | 11 | 47.31s | — |
| 17 | selftest_fallback | PASS | 8 | 8.35s | — |
| 18 | selftest_ai_page | PASS | 19 | 53.09s | AI 页离屏端到端通过 |
| 19 | selftest_analysis | PASS | 17 | 15.21s | — |
| 20 | smoke_test | **FAIL** | 3 | 5.61s | F5（既有项目素材缺口 + 硬崩溃待复测） |
| 21 | verify_v601 | PASS | 29 | 6.29s | — |
| 22 | selftest_v61 | PASS | 17 | 30.13s | — |
| 23 | selftest_v621 | **FAIL** | 16 | 4.96s | F6（版本段数断言漂移） |
| 24 | verify_ai_workbench | PASS | 16 | 17.95s | 工作台内部流程通过（注意：未走调度器 `_on_done` 报告解析边界，见 §3.1 D1） |
| 25 | selftest_realtime | NOT RUN | — | — | 无可用摄像头，需真实环境 |
| 26 | selftest_realtime_tracking | PASS | 12 | 4.32s | — |
| 27 | selftest_ort_perf | PASS | 0 | 93.42s | 0 用例 |
| 28 | selftest_perf_p0 | **FAIL** | 38 | 15.77s | F8（vcam 夹具缺 `_run=True`，3 例） |
| 29 | selftest_vram | PASS | 27 | 5.01s | — |
| 30 | selftest_tracking | PASS | 14 | 11.88s | — |
| 31 | selftest_swap | **FAIL** | 0 | 0.56s | F3（sys.path 未注入） |
| 32 | selftest_person | **FAIL** | 0 | 1.17s | F4（缺 5 人素材） |

> 0 用例套件说明：`serial_queue / backend / ai / model_hotswap / video_ai / ort_perf / vcam / vcam_app` 等 PASS 但 0 用例，多为探针型或环境未满足；其能力覆盖由同域其他套件佐证，不得据此宣称该模块已被独立测试。

---

## 2. 失败项根因分类

### 2.1 真实运行时缺陷（Phase B 必修）

| 编号 | 优先级 | 缺陷 | 源码定位 | 证据 | 影响 |
|---|---|---|---|---|---|
| **D1** | P0 | `job_scheduler.py` 缺 `import json`：`_on_done` 对 ai_workbench 任务调 `json.loads` 解析交付报告时抛 `NameError: name 'json' is not defined`，被边界防御捕获后判 `report_ok=False`，任务被拒绝标记 DONE、落到失败 | 导入区 `app/core/job_scheduler.py:14-16`（仅 `time/uuid/Path`，无 json）；调用点 `:557` `report = json.loads(...)` | `fail_test_workbench_flow.log`（2 例）、`fail_test_workbench_ui.log`（3 例）报错一致：`报告读取/解析失败：NameError: name 'json' is not defined`；`AssertionError: False is not true : 工作台任务拒绝标记完成：报告读取/解析失败：NameError: name 'json' is not defined` | **调度队列边界上，真实 ai_workbench 任务无法从「交付校验通过」落为 DONE**；工作台交付闭环被截断。复现例：flow `test_cancel_running_job_then_resume_skips_done`、`test_submit_runs_delivers_and_persists_linkage`；ui `test_cancel_and_resume_from_ui`、`test_project_save_open_restore_and_corrupt_error`、`test_full_flow_from_import_to_delivery` |
| **D2** | P0 | `model_download.verify()` 信任边界未强制：① 212 行 `bad.append(...只有下载后本地计算的哈希...)` 位于 211 行 `continue` 之后，为**不可达死代码**；② 未读取/拦截 `hash_source`，下载后本地计算（observed）哈希与清单匹配即放行，严格模式未把它当不可信发布哈希拒绝；③ 225–227 行只在返回文案标注 trust_note，未作为门禁条件 | `app/core/model_download.py:207-213`（校验分支）、`:225-227`（trust_note 仅标注） | `fail_test_security.log` 唯一失败 `test_verify_rejects_local_download_hash_as_trusted`：`assertFalse(ok, ...)` 实际 `ok=True`；17 例其余通过 | 本地计算的哈希可被当作可信发布哈希通过校验；损坏/被替换但与本地记录一致的模型文件不能被这道校验拦截 |
| **D3** | P0 | 随包模型哈希未回填，运行时完整性校验实际未生效：`Models/versions.json` 四个模型（yunet/arcface/inswapper/gfpgan）`sha256` 全为空串；`model_manager.verify_file` 在 `expected` 为空时直接返回路径、跳过哈希核对 | `Models/versions.json:9/24/39/54`；`app/core/model_manager.py:435-449`（`expected` 空 → `return path, ""`） | 磁盘现状：4 个字段 `""`；代码空期望分支不比对；历史文档曾称「4 个 sha256 已回填」，与当前磁盘现状不符，以现状为准 | 模型文件被替换/截断/损坏时，运行时哈希校验不报警；四态中的「完整性校验」环节悬空 |

### 2.2 测试夹具 / 口径漂移（非产品缺陷，修测试或夹具）

| 编号 | 归属套件 | 现象 | 根因 | 处置建议 |
|---|---|---|---|---|
| **F1** | test_ai_workbench（6）、test_workbench_flow（3）、test_workbench_ui（1） | 工作台输出校验把镜头置 failed | 产品侧 `workbench.verify_output_file` 已收紧：要求输出文件真实存在、非空、`media.probe` 可解码且类型匹配；测试 Fake/RecordingExecutor 返回 `/tmp/xxx.mp4|.png` 合成路径，Windows 上不存在 → 校验失败（报错「没有可交付的镜头结果：请先完成至少一个镜头并通过输出校验」）。产品行为符合说明书「不得无实测显示成功」 | 修夹具：在临时目录写真实可解码的图片/视频占位产物再返回；产品代码不改 |
| **F2** | selftest_pipeline | 启动即抛 `RuntimeError: 缺少演示素材，请先跑 python -m tools.make_demo` | 脚本 `_assets()` 找素材的目录与运行器现造目录不一致 | 对齐素材路径口径；或让脚本复用 `ensure_demo_assets()` |
| **F3** | selftest_swap | `ModuleNotFoundError: No module named 'app'` | 脚本头未把 ROOT 加入 `sys.path`，直接 `python tools/selftest_swap.py` 运行；脚本用法注释写的是 `-m tools.selftest_swap` | 补 `sys.path` 注入或统一以 `-m` 方式运行 |
| **F4** | selftest_person | `RuntimeError: 项目里没有含 5 人且带缩略图的图片目标` | 缺含 5 人且带缩略图的图片目标素材 | 补测试素材库 |
| **F5** | smoke_test | 既有项目 1 个 source、0 个 image target，`next(t for t in ...)` 抛 `StopIteration` | 夹具依赖既有项目素材，而该项目没有图片目标；日志另见退出码 `0xC0000409`（栈缓冲/FAST FAIL）疑为 OpenCV/Qt 析构阶段硬崩溃，尚未复现 | 用临时空项目构造夹具；单独复测析构阶段是否硬崩溃，留存内存日志 |
| **F6** | selftest_v621 | 版本断言失败：`AssertionError: 6.3.2.1` | 测试假定 `APP_VERSION` 三段（`len(parts)==3`，期望 `(a,b,c,0)`）；当前为四段 `6.3.2.1`。产品侧 `packaging/version_*.txt` 与之一致 | 更新测试口径为四段；产品不改 |
| **F7** | selftest_policy | 静态扫描报「AI 层全部文件没有命令执行入口」，命中 `llama_cpp_client.py` 的 subprocess/Popen | 已核实该文件用参数列表（`_server_cmd()` 返回 `list[str]`）、`Popen` 无 `shell=True`、`_hidden_process_kwargs` 隐藏窗口，是启动本地 llama-server 的合法子进程；扫描规则未做白名单区分 | 扫描规则加「合法本地服务子进程」白名单；产品代码不改 |
| **F8** | selftest_perf_p0（vcam 3 例） | 「同一帧不重复转换 NV12 / 缓存命中 Y 平面 / push 新帧后重新转换」全部 0 次转换 | 夹具新建 `ObsSharedCam` 后只塞 `_buf/_base`，未置 `_run=True`（`start()` 才置 True）；`_write` 开头 `if not self._run or self._buf is None or self._closed: return` 直接早退，转换计数 0 | 夹具补 `_run=True` 后复测 `_nv12_seq/_nv12` 复用、新帧重转、Y 平面内容；复测前不下「缓存逻辑有缺陷」结论 |
| **F9** | selftest_v623 | 旧断言 7 选项（4 API + 3 本地）/ 4 API 按钮 / 4 API 行；实际 5 个云端供应商 YL1–YL5 | 口径漂移：当前已新增 YL5=`alibaba_cloud`（阿里云百炼） | 更新断言为 5 API；产品不改 |
| **F10** | selftest_layout_fit / no_scroll / ui_layout_v2 | 见 §2.3 | 待 Phase F 对照当前界面 IA 复核：真实回归还是旧断言过时 | Phase F 归属判定，Phase B 前不改界面数值 |

### 2.3 待复核界面回归（Phase F 判定，当前 PARTIAL）

三条布局套件失败项，旧报告曾通过，本轮为回归或断言过时尚不能定性：

- **selftest_layout_fit**（181 用例，FAIL）：overview 1024×680 两条状态标签 `117x11 need_h=26` 文字裁切；settings 页横向滚动 `hscroll=33`。证据 `fail_selftest_layout_fit.log`。
- **selftest_no_scroll**（142 用例，FAIL）：ai/ar/camera 1024×640 出现纵向滚动（如 ai 页 `[291]`）；三页主画框高度低于阈值。证据 `fail_selftest_no_scroll.log`。
- **selftest_ui_layout_v2**（57 用例，FAIL）：ai/ar/camera 左栏宽度期望 ≈272、实得 820；canvas 高度不足（87×130 / 152×228 / 178×267）。证据 `fail_selftest_ui_layout_v2.log`。

> 处置：Phase F 先对照当前导航/页面结构复核断言基准，再决定修布局还是修断言；Phase B 不据这些数字调界面。

---

## 3. 专项实测证据

### 3.1 启动冒烟（离屏 `--shot`）— PASS

- 命令（offscreen + 开发截图旁路）：
  ```
  set QT_QPA_PLATFORM=offscreen
  set HCSP_ALLOW_UNLICENSED_SHOT=1
  .\.venv\Scripts\python.exe -m app.main --shot reports\archive_phaseA\shot_overview.png --size 1280x800
  ```
- 结果：退出码 0，`screenshot saved`；截图 `reports/archive_phaseA/shot_overview.png`（19824 B，1280×800）。
- 窗口结构：左侧 6 项一级导航（overview/ai/ar/outputs/camera/settings），顶部状态卡，主舞台，右侧面板，底部状态栏与绿色状态芯片。
- 观察项（不下缺陷结论）：offscreen 渲染中中文显示为方块（tofu），疑为离屏平台字体回退缺失；真实 Windows 窗口渲染需 GUI 冒烟复核。`--shot` 旁路不参与授权门禁，打包版需 `SHOT_ENV=HCSP_ALLOW_UNLICENSED_SHOT=1`。
- 未覆盖：单实例二次唤醒、6 页切换点击、退出回收与线程/句柄释放，待 GUI 真机冒烟。

### 3.2 授权与启动门禁 — PASS（源码 + 日志）

- `app/main.py:155` 非 `--shot` 先 `_acquire_single_instance()`；`:184-190` 未走 `shot_mode` 时 `ensure_licensed()` 门禁；未通过则释放单实例管道并退出。
- 日志：`Logs/app.log` 04:11:01「授权状态：本机已永久激活」；02:45 两次启动均记录「内置虚拟摄像头已就绪」「基础分析 AI 安装 100%」。
- 退出回收：`main.py:350-370` `finally` 释放单实例、`llama_cpp_client.shutdown()`、退出缓存清理、`settings.shutdown()`。

### 3.3 本地 LLM 四态探针 — PASS（真实推理实测）

探针脚本：`reports/archive_phaseA/_probe_llm_status.py`（临时证据脚本，保留备查）。流程：`ensure_installed()` 启动本地 llama.cpp 服务并跑真实文字 + 视觉探针，结束 `shutdown()` 回收。

| 四态 | 结果 | 证据 |
|---|---|---|
| 运行时文件 | ✅ `runtime_installed=true`，b13597，路径 `Models/llama/runtime/b13597` | `get_status(verify_hash=True,...)` |
| 主模型 | ✅ 存在且完整性 `model_integrity=true`，`Qwen3VL-2B-Instruct-Q4_K_M.gguf`（1107409952 B） | 同上 |
| 视觉投影 | ✅ 存在且完整性 `mmproj_integrity=true`，`mmproj-...Q8_0.gguf`（445053216 B） | 同上 |
| 服务 + 真实推理 | ✅ `server_running=true`，`http://127.0.0.1:11434`；`text_inference_ready=true`、`vision_inference_ready=true`，`last_error=""`，`probed=true` | 探针实测输出 |

- 回收确认：探针结束后无 `llama-server` 进程残留，11434 端口无监听。
- 口径注意：`get_status(probe_inference=True)` **不会自动拉起服务**；服务未运行时探针跳过，`text/vision_ready=false`（`llama_cpp_client.py:1287-1298`）。真实推理就绪以 `ensure_installed`/`test_local` 探针结果为准，不能用「文件存在 + 服务未起」推断推理可用。
- 规划链路：`ai/planner.py` 仅调本地 llama.cpp（127.0.0.1:11434，Qwen3-VL-2B），超时回退规则计划；文件内无任何云端 LLM/HTTP 客户端调用。

### 3.4 人脸模型四态 — PARTIAL（哈希校验悬空，加载/推理由通过套件佐证）

| 模型 | 文件存在 | 哈希完整性 | 已加载 / 已推理 | 证据 |
|---|---|---|---|---|
| YuNet `face_detection_yunet_2023mar.onnx` | ✅ 232589 B | 🔴 空哈希，未比对（D3） | ✅ 由 vram/tracking/degradation/quality 套件覆盖 | `Models/`；`versions.json`；`selftest_vram` 27、`selftest_tracking` 14、`selftest_degradation` 12、`selftest_quality` 5 PASS |
| ArcFace `arcface_w600k_r50.onnx` | ✅ 174388474 B | 🔴 空哈希（D3） | ✅ 同上 | 同上 |
| Inswapper `inswapper_128.onnx` + `inswapper_emap.npy` | ✅ 555303150 B / 1048704 B | 🔴 空哈希（D3） | ✅ 同上 | 同上 |
| GFPGAN `gfpgan_1.4.onnx` | ✅ 340299087 B | 🔴 空哈希（D3） | ✅ 同上（修复族链路由 `selftest_rework/quality` 佐证） | 同上 |

- 待 Phase B：回填 4 模型 sha256（本地计算后经可信清单口径确认）；`verify_file` 空期望不得静默放行；四态界面独立展示。

### 3.5 既有项目与产物盘点（只读，未改动）

项目：`Projects/我的项目 001_20261222/`（`project.json` 1762 B + `project.json.bak` 1762 B）。

| 类别 | 产物 | 备注 |
|---|---|---|
| 来源素材 | `sources/src_c4412fc6/`：原图 + 2 张来源脸 + 2 张头肩图；缩略图 1 张 | 1 个 source |
| 预览脸 | `previews/ar_faces/face_01–05.jpg`（5 张，6.2–6.7 KB） | 5 张身份缩略 |
| 场景 | `scenes/scene_ff652c16.json` + `.bak`（1883 / 1466 B） | 双层备份 |
| 分段 | `segments/seg_0001–0010.mp4`（10 段，53–85 KB） | 物理分片 |
| 抽样帧 | `sample_1–3.jpg`、`sample_event_4–9.jpg`（9 张，46.8–50.7 KB） | 事件抽样 |
| 最终结果 | `result_20261222_223522.mp4`（695929 B）、`result_..._retry.mp4`（710124 B） | 含一次重试产物 |
| 断点状态 | `resume_20261222_223522.json`（22982 B）、`pipeline_...json`（17271 B） | 续跑台账 |
| **存疑** | `seg_0003.mp4.micro.mp4` 仅 **48 B** | 微片返工产物近乎空文件；`selftest_micro` 超时未覆盖，列入 Phase C/返工链路核查 |

- `Outputs/` 当前为空；既有项目无图片目标（`targets` 0 个 image），是 F5 的直接成因。

### 3.6 云端 API / 本地生成式现状（② 接口存在未接通 / ③ 未接入）

**云端作图（② 接口存在，未实测真实生成）**

- 供应商与默认配置（`Settings/app.json` `image_ai_api_*`）：
  - YL1=vidu `https://api.vidu.com/ent/v2` / `viduq1`；YL2=gemini `https://generativelanguage.googleapis.com/v1beta` / `gemini-2.5-flash-image`；YL3=gpt `https://api.openai.com/v1` / `gpt-image-1`；YL4=alibaba `https://maas-api.antdigital.com/v1` / `qwen-image`；YL5=alibaba_cloud `https://dashscope.aliyuncs.com/api/v1` / `qwen-image`。
- 5 个 Key 全空，`image_ai_api_activated` / `verified` 五个全 `false`；Key 走 DPAPI 加密、界面掩码、日志正则脱敏。
- 探针（`image_ai.probe_api`，537–592）仅 `GET /models`，OpenAI 兼容网关 404/405 回退 1-token `chat/completions` ping；区分 invalid_key/endpoint/network/ok，但**没有独立的「真实文字推理 / 真实图片理解」分级**，连接成功 ≠ 推理成功。
- 真实生成可用性、负向提示词/尺寸/数量/种子/进度/重试参数支持度：NOT RUN（无 Key、未开网络开关）。

**本地生成式（③ 未接入推理后端）**

- `ai/generative.py` `LocalGenerativeService.available=False`，原因：本地推理后端尚未接入；`Models/generation/flux_klein_4b/manifest.json` 仅占位清单（`weights.bin` 标注 size 18），无真实权重；`image_ai_local_model_installed` 三个本地 YL 模型全 `false`。
- 结论：本版本不得宣称本地文生图 / 文生视频；FLUX/Wan 仅做目录与下载清单占位。

### 3.7 两条已知线索复核状态

| 编号 | 线索 | 复核结论 | 状态 |
|---|---|---|---|
| A-1 | `workbench_panel.py` 历史报 `QFileDialog` 未定义 NameError | 源码第 13 行导入列表已含 `QFileDialog`；使用点 485 / 495 / 501 行。源码层已修；运行时文件选择复现待 GUI 实测 | 🟡 源码闭环，运行时待复测 |
| A-2 | 场景文件损坏后从 `.bak` 恢复 | `core/project.py:226-247` 原子写（tmp→fsync→replace，写前 `copy2` 到 `.bak`）；`:294-356` 主文件与场景文件双层损坏时从 `.bak` 恢复，备份无效才抛 `ValueError`。既有项目 `.bak` 存在 | 🟡 代码路径已读，构造损坏样本恢复用例未跑 |

---

## 4. 说明书功能对照基线（① / ② / ③）

> 详述与代码位置见 `HCSP_源码对照与执行方案.md` §1；下表为 Phase A 复测后的档位结论，新增/修正以本轮证据为准。

| 能力域 | 档位 | Phase A 证据 |
|---|---|---|
| 人脸检测 / 特征 / 交换 / 增强 / 融合 / 跟踪 / 质评（引擎层） | ① 已接通 | tracking_fsm 23、realtime_liveswapper 11、video_task 22、identity 7、degradation 12、vram 27 等 PASS；极端姿态/遮挡终点行为待真机评分 |
| 图片合成链路（检测→特征→交换→融合→配色→增强→质检→预览保存） | ① 链路接通，全链样本评分待复测 | ai_page 19 PASS；附件照片/多角度/多人/复杂光线样本 NOT RUN |
| 视频合成链路（探测→分段→跟踪→时序平滑→音轨→编码→校验） | ① 链路接通，端到端评分待复测 | audio 14、resume 17、rework 12、replan 20、retry_auto 11 PASS；附件 mp4 实测 NOT RUN |
| 实时摄像头流水线 | ① 链路接通（离屏/夹具），真机 NOT RUN | realtime_liveswapper 11、realtime_tracking 12 PASS；无摄像头，`selftest_realtime` NOT RUN |
| 虚拟摄像头输出 | ① 共享内存链路接通，外部应用识别未复测 | virtual_camera 14 PASS；OBS/浏览器/其它应用读回 NOT RUN |
| AI 工作台（项目/镜头/状态/取消/续跑/输出校验） | ② 内部流程接通，调度交付边界被 D1 截断 | verify_ai_workbench 16、replan 20 PASS；D1 阻断队列边界 DONE 落库 |
| 模型中心与四态分离 | ② 清单/版本/校验/热更换存在，四态未独立、哈希悬空 | model_service 9、vram 27 PASS；D3 哈希未回填 |
| 云端作图 API | ② 供应商卡片/Key/探针存在，未接通真实生成 | 5 Key 空、全未激活；探针仅连接级 |
| 云端 LLM 规划 | ② 配置键存在，规划链路未调用 | `ai_cloud_base_url/ai_cloud_model/ai_api_key` 留键；planner 无云端调用；接入属 Phase D |
| 本地生成式（FLUX/Wan） | ③ 未接入推理后端 | `available=False`，无权重 |
| 本地 LLM 离线规划 | ① 已接通（实测文字+视觉推理通过） | §3.3 |
| 策略白名单 / 参数夹紧 / 未知字段拦截 | ① 已接通 | policy 13 项 PASS（F7 为扫描误报） |
| 工具注册中心元数据 | ② 基础字段存在，说明书要求项缺 | 缺 Key/CPU-GPU/内存并发/超时取消/错误格式/可恢复声明（方案 §1.10） |

---

## 5. 未测 / 阻塞清单（BLOCKED / NOT RUN）

| 项 | 状态 | 原因 / 解除条件 |
|---|---|---|
| 网络 / API 激活与外部浏览器 vcam | NOT RUN | 需 `HCSP_TEST_NETWORK=1` + 真实 Key |
| 物理摄像头实时链路（转头/低头/遮挡/离开再进入） | NOT RUN | 无可用摄像头，需真机环境 `HCSP_TEST_CAMERA=1` |
| `selftest_micro` 微片返工 | BLOCKED | >300s 超时（2 次尝试）；内存/CPU 环境偏紧；48 B 存疑产物待核查 |
| 附件桌面照片 `photo_2024-12-18_05-05-45.jpg`（473×553）图片端到端 | NOT RUN | 待 GUI/素材实测 |
| 附件桌面视频 `1698581130_...mp4` 探测/合成/导出/音轨 | NOT RUN | 待真机实测 |
| 图片评分（正面/复杂角度/多人/复杂光线） | NOT RUN | 素材覆盖不到的角度如实标 BLOCKED，不编造 |
| 虚拟摄像头外部应用识别与读回 | NOT RUN | 需 OBS/浏览器/第三方应用真机验证 |
| 析构阶段硬崩溃（`0xC0000409`）复现 | NOT RUN | smoke_test 未复现；需独立复测 |
| 图片输出 WEBP/BMP/TIFF 可写范围与回读校验 | NOT RUN | 方案线索 A-5，待逐格式写读 |
| 音轨多音轨/无音轨分支与音画同步校验 | NOT RUN | 方案线索 A-6，附件视频 + 构造样本实测 |

---

## 6. Phase B 输入：根因清单与验收门槛

### 6.1 必修缺陷（按优先级）

| 编号 | 优先级 | 修复要点 | 验收门槛 |
|---|---|---|---|
| D1 | P0 | `app/core/job_scheduler.py` 补 `import json`；复核 `_on_done` 报告解析异常分支不误判 | workbench_flow / workbench_ui 调度边界用例全 PASS；真实 ai_workbench 任务交付校验通过后可落 DONE；`verify_ai_workbench` 不回退 |
| D2 | P0 | `model_download.verify()` 强制 `hash_source == trusted_catalog` 才放行；删除/修活 212 行死代码；observed 哈希在严格模式判不可信 | `test_verify_rejects_local_download_hash_as_trusted` 通过；损坏/替换文件被拦截；trust_note 与门禁一致 |
| D3 | P0 | 回填 4 个随包模型 sha256；`verify_file` 空期望不得静默放行（标「未校验」而非通过） | 模型完整性校验可复现拦截损坏文件；模型中心四态展示完整性结果 |

### 6.2 夹具 / 测试侧待修（不占产品修复工时）

F1 真实临时产物夹具；F2 素材路径对齐；F3 sys.path 注入；F4 5 人素材；F5 临时项目夹具 + 析构崩溃复测；F6 四段版本断言；F7 扫描白名单；F8 vcam 夹具 `_run=True`；F9 五供应商断言。

### 6.3 复核归属

F10 布局失败项交 Phase F 对照当前 IA 判定；Phase B 回归基线用例为本轮 Tier-1/Tier-2 PASS 套件，修复后同批复跑，不回退现有真实可用功能。

### 6.4 资源与风险边界

- CPU-only 环境：不承诺固定 FPS；离线处理以稳定、正确、完成为准，实时必须公开真实 FPS 与延迟。
- 生成式未接通前，界面与报告不得显示本地文生图/文生视频可用；云端能力显式标记 Key/额度/网络依赖。
- 本轮未改动：授权链、打包脚本、既有 `Projects/Settings/Models/Outputs` 数据；未整体重构，核心算法与已跑通链路保持原样。

---

## 7. 证据文件索引

| 证据 | 路径 |
|---|---|
| Tier-1 汇总 | `reports/archive_phaseA/tier1_run.log` |
| Tier-2 汇总 | `reports/archive_phaseA/tier2_run.log` |
| 失败逐项日志 | `reports/archive_phaseA/fail_test_ai_workbench.log`、`fail_test_workbench_flow.log`、`fail_test_workbench_ui.log`、`fail_test_security.log`、`fail_selftest_layout_fit.log`、`fail_selftest_no_scroll.log`、`fail_selftest_ui_layout_v2.log`、`fail_selftest_v623.log`、`fail_selftest_policy.log`、`fail_selftest_pipeline.log`、`fail_selftest_swap.log`、`fail_selftest_person.log`、`fail_selftest_v621.log`、`fail_selftest_perf_p0.log`、`fail_smoke_test.log` |
| 启动冒烟截图 | `reports/archive_phaseA/shot_overview.png` |
| 本地 LLM 探针脚本 | `reports/archive_phaseA/_probe_llm_status.py` |
| 方案与说明书 | `reports/HCSP_源码对照与执行方案.md`、`reports/HCSP_最终目标说明书.md` |
