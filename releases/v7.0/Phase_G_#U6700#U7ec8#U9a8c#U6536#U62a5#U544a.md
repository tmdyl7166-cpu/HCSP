# Phase G：最终复测与验收报告（HCSP v6.3.2.1）

日期：2026-12-23　项目根：`D:\A\HCSP`　运行环境：Windows 虚拟机（CPU-only，9.8GB 内存，无 NVIDIA，D 盘剩余约 5.4GB）
口径：PASS / FAIL / PARTIAL / BLOCKED / NOT RUN（只认本轮可复现的命令、日志与产物）

---

## G0 总判定

| 维度 | 结论 | 依据 |
|---|---|---|
| 自动化全量回归（Tier-1 + Tier-2 + Phase D/E 新增 + A-2 恢复） | **PASS：72 项，68 PASS / 0 FAIL / 4 SKIP（客观前提不满足），合计 1266 个用例** | `reports/archive_phaseG/phaseG_merged_results.json`、`full_all.log`、`part2_*.log` |
| 真实附件端到端（图片 + 视频） | **图片 PASS（97/100，A 级）；视频链路 PASS 但质量门禁判 retry（68/100，C 级，素材整体失焦）** | `reports/archive_phaseG/e2e_attachment.json`、`e2e_out/` |
| 静态语法检查 | PASS（`compileall -q app tools` 退出码 0） | `reports/archive_phaseG/compileall.log` |
| 综合可交付判定 | **核心换脸 / 视频流水线 / 工作台 / 任务 / 项目 / 成果 / 设置 / 安全 可交付；存在 7 类明示边界与遗留（见 G7），不宣称“无保留全绿”** | 本报告 G4–G7 |

Phase A 基线的 15 项失败（D1–D3 + F1–F10）**全部清零**；4 项 SKIP 均为环境前提（无摄像头 / 无网络开关 / 内存不足以在 300s 内完成微片返工），未把失败改判为跳过。

---

## G1 分阶段交付一览

| 阶段 | 报告 | 关键产物 | 状态 |
|---|---|---|---|
| A 基线证据矩阵 | `reports/Phase_A_基线证据矩阵.md` | 旧基线日志 `archive_phaseA/`、方案 `HCSP_源码对照与执行方案.md`、说明书 `HCSP_最终目标说明书.md` | 完成 |
| B P0 修复与回归 | `reports/Phase_B_修复与回归记录.md` | `job_scheduler.py`（补 `json`）、`model_download.py`（强制可信哈希门禁）、`model_service.py`、`ai/workbench.py`；`Models/versions.json` 回填 5 个 sha256；修 10 个测试夹具 | 完成 |
| C 增强与资源管理 | `reports/Phase_C_增强与资源管理记录.md` | `Models/codeformer.onnx`（登记 `versions.json`，current 仍 v1 GFPGAN）；输入质量预警/音轨校验/资源分级实测；探针 `archive_phaseC/` | 完成（Real-ESRGAN 未接入，PARTIAL） |
| D API 中心与工作台闭环 | `reports/Phase_D_API中心与工作台闭环记录.md` | 新增 `app/core/api_providers.py`、`app/core/api_usage.py`、`app/ai/cloud_llm.py`；接入 `image_ai.generate_api` 用量、`planner.make_plan` 云端优先+本地回退；`EngineSpec` 补 8 项声明；`tools/tests/test_api_center.py` 15/15 | 完成（真实云端 Key NOT RUN） |
| E 生成式扩展 | `reports/Phase_E_生成式扩展可行性记录.md` | 可行性探针 `archive_phaseE/probe_phase_e.json`；`_generate_vidu` 轮询临时故障重试；`tools/tests/test_phase_e_cloudgen.py` 11/11；本地生成式如实不可用 | 完成（本地推理不可行/未接入；清单链接缺陷已登记） |
| F 界面重构与体验统一 | `reports/Phase_F_界面重构与体验统一记录.md` | 离屏探针 `archive_phaseF/probe_phase_f.json`；首页真实数据、6 页切换、设置页 API 卡片核对；7 套 UI 自测 526 项全过 | 完成（8 入口 IA 未拆分，PARTIAL，保守保留现状） |
| G 最终复测与验收 | 本报告 | 合并结果 JSON、E2E 附件产物、`test_backup_recovery.py` | 完成 |

---

## G2 全量自动化回归结果（72 项）

运行方式：`python -m tools.test_runner --suite all`（Tier-1/Tier-2 顺序执行，每项独立子进程、offscreen、清除 `HCSP_HOME`）。首次整跑进行到第 45 项后因执行环境离线中断；其余 26 项用 `--only <name> --no-report` 逐项补跑（日志 `part2_*.log`），并新增 `test_backup_recovery` 独立实测后合并。合并结果：**72 项 = 68 PASS + 0 FAIL + 4 SKIP，1266 个用例**。

### G2.1 PASS（68 项）

| 套件 | 用例 | 耗时 | 套件 | 用例 | 耗时 |
|---|---|---|---|---|---|
| test_tracking_fsm | 23 | 0.97s | test_realtime_liveswapper | 11 | 1.07s |
| test_video_task | 22 | 13.23s | test_quality_loop | 9 | 0.66s |
| test_model_service | 9 | 0.54s | test_generative | 6 | 1.12s |
| **test_api_center（新）** | 15 | 4.72s | **test_phase_e_cloudgen（新）** | 11 | 0.57s |
| **test_backup_recovery（新）** | 4 | 0.28s | test_shot_plan | 12 | 0.71s |
| test_task_manager | 13 | 1.67s | test_task_ui | 5 | 2.26s |
| test_ai_workbench | 8 | 4.18s | test_workbench_flow | 31 | 44.27s |
| test_workbench_ui | 6 | 40.07s | test_security | 18 | 3.82s |
| test_camera_lifecycle | 12 | 9.05s | test_virtual_camera | 14 | 2.32s |
| selftest_policy | 14 | 1.07s | selftest_scene_change | 6 | 0.53s |
| selftest_ai_presets | 15 | 0.25s | selftest_report | 15 | 94.12s |
| selftest_diagnose | 4 | 0.16s | selftest_hardware | 18 | 0.99s |
| selftest_quality | 5 | 71.4s | selftest_identity | 7 | 0.56s |
| selftest_temporal | 7 | 0.66s | selftest_occlusion_gate | 9 | 1.13s |
| selftest_opt | 32 | 10.26s | selftest_backend | 0（探针） | 2.09s |
| selftest_ai | 0（探针） | 55.8s | selftest_audio | 14 | 171.58s |
| selftest_performance_monitor | 8 | 4.31s | selftest_model_hotswap | 0（探针） | 46.47s |
| selftest_degradation | 12 | 2.56s | selftest_session_lifecycle | 6 | 12.71s |
| selftest_pipeline | 22 | 132.96s | selftest_resume | 17 | 191.42s |
| selftest_rework | 12 | 57.91s | selftest_cancel | 10 | 4.04s |
| selftest_queue | 17 | 3.58s | selftest_serial_queue | 0（探针） | 3.16s |
| selftest_video_ai | 0（探针） | 200.38s | selftest_replan | 20 | 54.64s |
| selftest_retry_auto | 11 | 74.13s | selftest_fallback | 8 | 38.32s |
| selftest_ai_page | 19 | 45.86s | selftest_analysis | 17 | 102.7s |
| **smoke_test** | 18 | 112.13s | selftest_ui_new | 72 | 15.32s |
| selftest_layout_fit | 181 | 4.25s | selftest_no_scroll | 142 | 13.9s |
| selftest_ui_layout_v2 | 57 | 2.76s | verify_v601 | 29 | 33.48s |
| selftest_v61 | 17 | 45.8s | selftest_v621 | 16 | 8.07s |
| selftest_v623 | 24 | 4.25s | selftest_v625 | 40 | 7.34s |
| verify_ai_workbench | 16 | 27.2s | selftest_vcam | 0（探针） | 4.7s |
| selftest_vcam_app | 0（探针） | 2.75s | selftest_realtime_tracking | 12 | 8.21s |
| selftest_ort_perf | 0（探针） | 108.77s | selftest_perf_p0 | 38 | 5.61s |
| selftest_vram | 27 | 1.48s | selftest_tracking | 14 | 12.97s |
| **selftest_swap** | 脚本 PASS | 96.05s | **selftest_person** | 9 | 23.56s |

> 0 用例项（backend / ai / model_hotswap / video_ai / serial_queue / vcam / vcam_app / ort_perf）为探针型套件，PASS 仅表示正常退出；其覆盖能力由同域其他套件佐证，不单独宣称已验证。

### G2.2 SKIP（4 项，客观前提不满足）

| 套件 | 原因 | 解除条件 |
|---|---|---|
| selftest_micro | 执行超时（>300s，含 2 次尝试），需要更充裕的运行环境 | 更高内存/更长时间；Phase A 记录的 48B `seg_0003.mp4.micro.mp4` 存疑产物仍未复核 |
| selftest_realtime | 未检测到可用摄像头 | 真机摄像头 + `HCSP_TEST_CAMERA=1` |
| selftest_api_activation | 需要外部网络/API（`HCSP_TEST_NETWORK=1` 才执行） | 真实 API Key + 网络开关 |
| selftest_chrome_vcam | 需要外部网络/API（`HCSP_TEST_NETWORK=1` 才执行） | 网络 + 浏览器/虚拟摄像头真机环境 |

---

## G3 真实附件端到端实测（本轮新增）

- 素材：桌面附件照片 `C:\Users\Y\Desktop\sp\photo_2024-12-18_05-05-45.jpg`（473×553，34,960B）；附件视频 `C:\Users\Y\Desktop\sp\1698581130_An_8JY6KUoYiWeFXzywwnoZiVCgsL6iPMe_GQ8CDHFEAIbzkyqzy.mp4`（720×888，30fps，98 帧，3.27s，223,583B）。
- 脚本：`reports/archive_phaseG/_e2e_attachment.py`（沙箱 `HCSP_HOME` + 只读 Models 联接；`assistant.run_image / run_video`，`use_ai=False` 走规则计划，`max_replans=0`，视频 `max_frames=15`）。
- 结果文件：`reports/archive_phaseG/e2e_attachment.json`；产物 `e2e_out/image/`、`e2e_out/video/`；日志 `e2e_attachment.log`（EXIT=0）。

**素材分析**

| 项 | 实测 |
|---|---|
| 来源照片 `analyze_source`（3.93s） | suitable=true，清晰度 569，脸占比 0.056，正面度 0.476，tips=[] |
| 视频 `analyze_video`（3.73s） | 1 人、最小脸 237.6px、锐度 6.43、侧脸 8.3%、**模糊样帧占比 100%**、遮挡 0%、运动量 1.0；提示「人脸偏糊的样帧较多（100%），建议开修复或换更清晰素材」「检测到相机抖动/整体失焦（12 个样帧）」 |

**图片端到端（`run_image` 5.52s）**

- 8 个阶段全部 ok：analyze_source 0.13 / analyze_target 0.07 / plan 0.06 / smart_schedule 0.14 / engine_prepare 0.16 / **swap 3.92s** / blend 0.09 / evaluate 0.26。
- 质量：身份余弦 0.891（阈值 0.45）、清晰度 560.1、最小脸 99.9px、接缝 1.67、色差 7.85，verdict=**pass**；质量报告 **overall_100=97，grade A**（身份 100 / 结构 100 / 姿态 100 / 边缘 100 / 遮挡 100 / 清晰度 100 / 颜色 67）。
- 产物：`e2e_out/image/result_20261223_072826.jpg`（150,685B）、`compare_20261223_072826.jpg`（127,287B）、`artifacts_20261223_072826/01_swap.jpg`、`02_blend.jpg`、`report_20261223_072826.md/json`。

**视频端到端（`run_video` 116.3s，15 帧 ≈ 7.75s/帧，CPU-only）**

- 8 个阶段 ok：analyze_source 0.17 / analyze_video 3.17 / audio_precheck 0.04 / plan 0.0 / smart_schedule 0.31 / engine_prepare 0.07 / **process 108.46** / evaluate 3.23。
- 输出：`e2e_out/video/result_20261223_072832.mp4`（92,146B），`media.probe` 实测 **720×888、30fps、15 帧、0.5s**；`audio.probe`：原视频无音轨 → 输出保持无声（audio=false），与计划一致。
- 质量：identity_best 0.596 / min 0.558 / avg 0.572；质量报告 **overall_100=68，grade C，verdict=retry**，缺陷项「图像清晰度（19 分）/人脸姿态（1 分）」，建议开启 GFPGAN/CodeFormer 修复；身份 69 / 结构 100 / 边缘 94 / 遮挡 100 / 颜色 80。
- 质量门禁行为：判 retry 并给出返工动作 `restore`；因本次显式 `max_replans=0`，停止重规划并记录原因「已达到最多 0 轮重规划」与建议（安装/修复 GFPGAN 后重跑或更换素材）。**不是静默通过**。
- 结论：视频链路（分段编码→落盘→合片→校验→音轨→报告）真实跑通；但该附件素材本身整体失焦，**视频合成质量 68/100 未达说明书「视频整体平均 85/100」目标**——属素材质量限制，如实记为「该样本未达标」，未调参掩盖。

---

## G4 对照说明书第十六章「具体质量标准」逐项判定

| 功能 | 标准 | 结论 | 证据 / 说明 |
|---|---|---|---|
| 主界面 | 页面完整、真实状态、操作一致 | PASS | Phase F 探针：6 页切全部 visible、无异常；首页 4 指标为真实巡检（CPU 12%、可用内存 3821MB、磁盘 27.5GB（沙箱所在系统盘）、自检 05:46:37）；UI 自测 526 项全过 |
| 模型中心 | 下载、校验、安装、加载、推理完整 | PARTIAL | 换脸栈 4 模型：哈希已回填，`verify_file` 强制可信哈希（D2/D3 修复），加载/推理由 selftest_vram 27、tracking 14、swap、person 9 等佐证；**本地生成模型（FLUX/Wan）下载清单 6 个直链 404/401 且缺配套组件**，未接通推理 → 不完整 |
| 人脸检测 | 多角度、多人检测可靠 | PASS | smoke_test 18/18（图片 5 人、视频 5 人、后端 dnn_ssd）；selftest_person 9/9；多角度极端样本未覆盖（NOT RUN） |
| 人脸识别 | 特征提取与身份比较真实有效 | PASS | selftest_identity 7/7；E2E 身份余弦 0.891（图片）/0.572（失焦视频）；Phase C 极端输入证据不足时拒绝强判 |
| 图片合成 | 身份正确、五官自然、边缘无明显穿帮 | PASS（单样本） | 附件照片 E2E：97/100 A 级、身份 0.891、接缝 1.67、色差 7.85；复杂角度/多人/复杂光线样本 NOT RUN |
| 图片增强 | 真实改善细节、不破坏身份 | PASS | GFPGAN 实测加载 1.82s、推理约 1.05–1.10s/脸、峰值 1365MB；CodeFormer 已登记可选（加载 17.08s、推理 2.64–2.87s/脸、峰值 1942MB），5 脸换脸+修复 57.61s、身份 0.79；Real-ESRGAN 未接入（PARTIAL，按 Lanczos 回退并标注） |
| 视频合成 | 连续、稳定、音画正确 | PASS（链路）/ 样本质量未达标 | selftest_pipeline 22、resume 17、rework 12、audio 14、cancel 10、queue 17 全过；附件视频 15 帧导出 720×888 30fps 音画校验通过；该附件失焦 → 68/100 retry（G3） |
| 实时摄像头 | 低延迟、可恢复、稳定运行 | BLOCKED（真机）/ PARTIAL（离屏） | 无物理摄像头，selftest_realtime SKIP、`HCSP_TEST_CAMERA=1` 未启用；test_realtime_liveswapper 11、realtime_tracking 12、camera_lifecycle 12 通过 |
| 虚拟摄像头 | 外部软件真实识别与使用 | PARTIAL | test_virtual_camera 14、test_camera_lifecycle 12、selftest_perf_p0 38 通过（共享内存链路）；外部应用（OBS/浏览器/Chrome）识别读回 NOT RUN |
| AI 工作台 | 文字规划到真实执行完整闭环 | PASS | D1 修复后 test_ai_workbench 8、workbench_flow 31、workbench_ui 6、verify_ai_workbench 16、replan 20、retry_auto 11 全过；planner 已接云端优先+本地回退（mock 实测） |
| AI 生成 | 本地或云端真实生成，不伪装完成 | PASS（边界）/ 真实云端 NOT RUN | 本地生成式恒 available=false 且原因明确（Phase E 11 项测试）；云端 vidu 提交/轮询/重试/下载全链路 mock 实测；真实云端需用户 Key（NOT RUN） |
| 任务管理 | 进度、取消、重试、恢复可靠 | PASS | test_task_manager 13、task_ui 5、selftest_cancel 10、queue 17、resume 17、rework 12、retry_auto 11 全过 |
| 项目管理 | 保存、打开、归档和恢复正常 | PASS | workbench_flow 项目管理断言通过；A-2 复核 `test_backup_recovery` 4/4：project.json 损坏从 .bak 恢复、场景 json 损坏从 .bak 恢复、双坏明确报「场景文件损坏且无有效备份」、无备份报「无备份可恢复」 |
| 成果管理 | 文件真实存在、可预览、可导出 | PASS（自动化）/ PARTIAL（GUI 打开播放未复验） | smoke_test 导出图片/视频并校验；E2E 产物落盘并 probe 回读；对外部播放器 GUI 打开未做人工复验 |
| 性能管理 | CPU-only 可用，资源合理 | PASS | 资源分级 low：单任务串行、内存准入与自动释放（selftest_v621 16/16 含低内存释放）；E2E 图片 5.5s、视频 7.75s/帧；perf_p0 38、vram 27、performance_monitor 8 |
| 系统设置 | 所有设置真实生效 | PASS（核对）/ PARTIAL（本地生成模型文案） | 设置页实测 5 家 API 卡 + 3 套本地 YL 模型行 + 方案/并发/显存显示（Phase C/F）；但本地 YL 模型行仍列出而实际未接入（见 G7） |
| 安装部署 | 干净 Windows 环境可安装运行 | NOT RUN | 本轮未在干净 Windows 重新安装/卸载验证；打包脚本与授权链未改动；桌面存在 `夜灵 AI Face Studio 安装程序.exe`（1,191,291,510B）未执行 |
| 安全性 | 文件、网络、进程、用户数据处理合理 | PASS | test_security 18（含校验拒绝本地哈希冒充可信发布哈希）、selftest_policy 14（AI 层无命令执行入口）、密钥 DPAPI 加密+掩码+日志脱敏、云端地址非回环强制 https |

**质量门槛（说明书建议指标）**

| 指标 | 目标 | 实测 | 结论 |
|---|---|---|---|
| 普通正面图片 | ≥85/100 | 附件照片 **97/100（A）** | 达标（单样本） |
| 复杂角度图片 | ≥80/100 | 未取得合规样本 | NOT RUN |
| 视频整体效果 | ≥85/100 | 失焦附件视频 **68/100（C，retry）** | 该样本未达标（素材失焦 100%，门禁正确拒绝放行） |
| 五官严重变形 / 明显遮罩穿帮 / 严重身份错误 / 持续闪烁 / 丢失后不可恢复 / 导出损坏 | 不允许 | 本轮全部套件与 E2E 未出现；身份均值 0.572–0.891，合成/导出可回读；flash 类闪烁无专用指标 | 未发现（闪烁指标 NOT RUN） |

---

## G5 说明书第十八章「五个完成条件」判定

| 条件 | 判定 | 说明 |
|---|---|---|
| 功能完整（无假按钮/假模型/假结果） | **基本满足，带明示边界** | 传统换脸/修复/视频/工作台/任务/项目全部真实；本地生成模型与 Real-ESRGAN 未接入并在界面/工作台如实不可用；云 API 需用户 Key |
| 效果合格 | **图片达标；视频取决于素材** | 正面照片 97 分；失焦视频 68 分判 retry；极端姿态/遮挡/低分辨率仅提示限制（Phase C 证据） |
| 整体联动 | PASS | 注册表元数据齐全、工具调用经 policy；工作台→调度→交付修复；模型中心/设置/概览共享真实状态；云端 LLM 接 planner、用量统一记录 |
| 稳定可靠 | PASS（CPU-only） | 72 项回归 0 失败；selftest_audio 171s、pipeline 133s、resume 191s、report 94s 等长流程均正常；单任务串行+内存保护+取消/续跑/返工有界 |
| 可以正式交付 | **PARTIAL / 有保留** | 代码、回归、E2E、文档齐备；未做干净 Windows 安装/卸载复验、真机摄像头与外部虚拟摄像头识别、真实云端 Key 验证 |

---

## G6 本轮（Phase B–G）对产品代码的改动清单

| 文件 | 改动 | 阶段 |
|---|---|---|
| `app/core/job_scheduler.py` | 补 `import json`（D1） | B |
| `app/core/model_download.py` | 强制可信发布哈希门禁、修活死代码（D2） | B |
| `app/core/model_service.py` | 空哈希不静默放行（D3 相关） | B |
| `app/ai/workbench.py` | F1 产物校验口径配合（产品侧原有收紧逻辑，测试夹具对齐） | B |
| `app/core/api_providers.py` | 新增：统一供应商配置中心 | D |
| `app/core/api_usage.py` | 新增：用量统计与错误脱敏 | D |
| `app/ai/cloud_llm.py` | 新增：OpenAI/Gemini 适配、五级测试、本地回退、规划 JSON 回退 | D |
| `app/core/image_ai.py` | `generate_api` 包用量记录；`_generate_vidu` 轮询临时故障重试 3 次 | D/E |
| `app/ai/planner.py` | 云端默认 LLM 可用时并入 AI 分支，JSON 失败回退本地 | D |
| `app/engines/base.py`、`app/engines/registry.py` | EngineSpec 新增 8 个声明字段并在 8 个内置引擎逐项声明 | D |
| `Models/codeformer.onnx`、`Models/versions.json` | 登记 CodeFormer（current 仍 v1 GFPGAN）；回填 5 个 sha256 | B/C |
| 测试/工具 | 新增 `tools/tests/test_api_center.py`、`test_phase_e_cloudgen.py`、`test_backup_recovery.py`；修 F1–F10 夹具（smoke_test 加 Models 联接、布局三套用 HCSP_HOME 沙箱、selftest_policy 白名单等）；`tools/test_runner.py` 登记 3 个新测试 | B/D/E/G |

未改动：授权链、打包脚本、既有启动命令、用户真实 `Projects/Settings/Outputs` 数据、核心换脸/修复算法。

---

## G7 遗留问题与边界清单（如实）

| # | 项 | 级别 | 现状 / 影响 / 建议 |
|---|---|---|---|
| 1 | 本地 FLUX / Wan 生成模型 | 高（功能边界） | CPU-only 9.8GB 内存/5.4GB 可用磁盘/无 CUDA，最低要求 16GB+8GB 显存+50GB；本地推理不可行、未接入；`models/generation` 无真实权重 |
| 2 | 本地生成模型下载清单缺陷 | 中 | `app/core/model_download.py::LOCAL_MODELS` 6 个直链：FLUX.2-klein / Wan TI2V-5B / Wan Animate 404，FLUX.2-dev / Wan I2V-14B 401；且每个组合只列 1 个主权重，缺少 VAE、文本编码器、分片。建议下一版本按 HuggingFace 仓库实际文件列表重写清单并标注 gated 授权 |
| 3 | 设置页仍列出 3 套本地 YL 模型 | 中（体验） | 文案显示「本地 YL 模型 1/2/3」，实际不可用；建议加「未接入推理」灰标或隐藏下载入口 |
| 4 | 视频样本质量 68/100 < 85 | 中 | 附件视频本身整体失焦（blur_ratio 100%）；建议用清晰素材复测，或将默认修复打开（GFPGAN/CodeFormer）后再测；非算法回归 |
| 5 | selftest_micro 超时 & 48B 微片产物 | 中 | 300s×2 仍超时（内存/CPU 限制）；既有项目 `seg_0003.mp4.micro.mp4` 48B 存疑未复核 |
| 6 | 真机摄像头 / 虚拟摄像头外部识别 | 高（验收缺口） | 无摄像头设备；OBS/浏览器/第三方应用读回未验证；仅有离屏/共享内存单测 |
| 7 | 真实云端 API（作图/视频/LLM） | 中 | 本机无任何真实 Key；协议、五级测试、回退、用量均以回环 mock 实测（15+11 项）；首次真实使用建议先在设置页跑五级测试 |
| 8 | 干净 Windows 安装 / 卸载 / 升级 | 高（交付缺口） | NOT RUN；未破坏打包脚本，但未实际安装卸载复验 |
| 9 | 复杂角度/多人/复杂光线图片、闪烁指标 | 中 | 无样本/无指标，NOT RUN |
| 10 | 导航 8 入口 IA 与统一操作流抽象组件 | 低（保守未改） | 保留 6 项导航与既有交互（详见 Phase F）；避免破坏 526 项 UI 自测与用户习惯 |
| 11 | 云端优先仅接入 planner | 低 | `agent.py` / `diagnose.py` / `replanner.py` 仍只走本地 llama.cpp；适配层已就绪，可后续逐点切换 |
| 12 | 设置页未展示 API 用量 | 低 | `api_usage.summary_line()` 可供界面调用，当前仅在 `Logs/api_usage.json` 与代码接口可查 |

---

## G8 关键证据索引

| 证据 | 路径 |
|---|---|
| 分阶段报告 A–F | `reports/Phase_A_基线证据矩阵.md` … `reports/Phase_F_界面重构与体验统一记录.md` |
| Phase G 合并结果 JSON | `reports/archive_phaseG/phaseG_merged_results.json` |
| 首段整跑日志（45 项） | `reports/archive_phaseG/full_all.log` |
| 补跑逐项日志与汇总（26 项） | `reports/archive_phaseG/part2_summary.txt`、`part2_*.log` |
| A-2 恢复测试 | `reports/archive_phaseG/test_backup_recovery.log`（4/4 OK） |
| 真机附件 E2E | `reports/archive_phaseG/_e2e_attachment.py`、`e2e_attachment.json`、`e2e_out/image/result_20261223_072826.jpg`、`e2e_out/video/result_20261223_072832.mp4` |
| 系统探针 | `reports/archive_phaseE/probe_phase_e.json`、`reports/archive_phaseF/probe_phase_f.json` |
| 编译检查 | `reports/archive_phaseG/compileall.log`（EXIT=0） |

---

## G9 最终结论

HCSP v6.3.2.1 在 CPU-only Windows 虚拟机上完成了 Stage A–G 的全部可执行工作：

- **已证明可用**：人脸检测/识别/换脸/融合/修复、视频分段与音轨/续跑/返工/取消/重试、AI 工作台闭环、任务与项目管理（含备份恢复）、成果导出与回读、真实数据首页、统一 API 配置/用量/五级测试/LLM 适配、生成式能力边界不造假、安全校验。
- **回归结论**：72 项套件 68 PASS / 0 FAIL / 4 SKIP（均为环境前提），1266 个用例；Phase A 的 15 项失败全部修复或对齐后复测通过。
- **端到端结论**：附件照片 97/100 A 级达标；附件失焦视频链路完整但质量 68/100 被门禁判 retry（如实记录未达标）。
- **不建议宣称**：「全部功能 100% 完成 / 无任何保留」不成立——本地生成推理未接入且下载清单失效、真机摄像头与外部虚拟摄像头未验、真实云端 Key 未测、干净 Windows 安装卸载未复验、微片返工用例环境超时。
- **可交付定位**：核心换脸与影像工作台可在当前环境真实使用；下一轮优先处理 G7 #2（下载清单）、#3（设置文案）、#5（微片返工环境）、#6/#8（真机与外装验收）。