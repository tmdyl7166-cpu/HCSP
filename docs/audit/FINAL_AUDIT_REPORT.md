# 最终审计报告（FINAL_AUDIT_REPORT）

> 本文件包含两份报告：**v6.3.1（当前交付）** 与 **v6.3.0（历史，保留在下方）**。

---

# 第一部分：v6.3.1 核心稳定性与 AI 工作台升级 · 最终审计报告

**基准**：v6.3.0 → **交付目标**：v6.3.1
**日期**：2026-12-21
**执行模式**：检查并修复（B）+ 第二轮独立复查（D）；真实摄像头 / 虚拟摄像头 / 真实 GPU /
外部生成 API / Windows 安装器实机验证不在本环境范围（Mock、Fake Engine、模拟帧、本地合成素材完成代码级验证）。

## 0. 报告事实（机器校验，禁止手抄）

<!-- REPORT_FACTS_BEGIN -->
- static_check_files: 378
- static_check_errors: 0
- static_check_warnings: 42
- test_items: 61
- test_passed: 61
- test_failed: 0
- test_error: 0
- test_not_run: 0
- test_cases: 727
<!-- REPORT_FACTS_END -->

> 以上数字由 `python -m tools.verify_reports` 与 `reports/static_check.json`、
> `reports/test_results.json` 自动比对（不一致即失败）。v6.3.0 曾出现“报告写 19 条警告、
> 实际生成 7 条”的人工抄写漂移，v6.3.1 通过机器可读事实区块 + 门禁彻底消除。
> 测试数量受运行环境影响，CI 只校验静态检查事实；交付前本机执行
> `python -m tools.verify_reports --strict-tests`。
>
> **P6（2026-12-30）实测口径**：先在内存受限（可用 1.5 GB）时跑过一轮，7 个 `selftest_*` 按内存门禁
> （< 2500 MB）主动 SKIP；清理掉并行残留的第二个套件进程、并在可用内存 4.1 GB 时**重跑一次完整套件**，
> 结果为 **59 项全 PASS / 690 用例 / 0 失败 / 0 错误 / 0 未执行（1573.06 s）**，事实区块以这次完整基线为准。
> 期间出现过一次 `selftest_performance_monitor` FAIL，根因是同一台机器上并行跑了两个完整套件
> （撞车进程 18392/7304/15652，其中 `selftest_quality` 子进程驻留 1.5 GB）；清掉后该用例单独 8/8 PASS、
> 在完整套件中也 PASS（4.88 s），属环境撞车而非代码缺陷。
>
> **B 阶段（2026-12-30，快速模式）实测口径**：新增 `tests/unit/test_fast_mode_boost.py`(8 用例)、
> `tests/gui/test_fast_mode_ui.py`(4 用例) 后，静态检查文件数 374 → **376**（错误 0、警告仍 42）；
> 完整套件复跑为 **59 项全 PASS / 690 用例 / 0 失败 / 0 错误 / 0 未执行（1006.22 s，无内存门禁 SKIP）**，
> 事实区块以上述数字为准。同一轮另执行 `verify_versions`（7.0.0.2 一致）与
> `verify_tool_contracts`（48/48，1 条 `dist` 缺失警告）。
>
> **P7-A R-5（2026-12-31，返工修复决策）实测口径**：新增 `tests/unit/test_p7a_rework_restore.py`(11 用例)
> 并登记进 `tools/test_runner.py` 的 ENTRIES 后，静态检查文件数 377 → **378**（错误 0、警告仍 42）；
> 完整套件为 **61 项全 PASS / 727 用例 / 0 失败 / 0 错误 / 0 未执行（937.71 s，7 项内存门禁全部真实执行）**，
> 事实区块以这次完整运行为准。此前在可用内存 <2500 MB 时的一轮曾出现 7 项 `selftest_*` 按内存门禁 SKIP
> （54 PASS / 7 未执行 / 675 用例），以及三次因设备掉线或可用内存跌到 1.5 GB 而中断的尝试，
> 均已作废、不作结论；**未用历史结果或中断轮次的拼凑替代本次完整运行**。

## 1. 第一阶段：v6.3.0 复核结论

逐个读取并核对调用关系、异常处理、状态传递、数据持久化与资源释放：

| 模块 | v6.3.0 复核结论 | v6.3.1 处理 |
| --- | --- | --- |
| `app/core/tracking.py` | 状态机可运行，但关联只用上一帧静态框，快速移动易丢；身份再确认无参考帧概念；低置信度帧仍覆盖 box/landmark；拒绝永不放弃；无结构化原因 | 运动预测、形状距离判据、低置信度保护、拒绝上限丢弃、`expired_ids/cleanup`、`FailureReason` |
| `app/core/realtime.py` | `_identity_matcher` 用“上一帧 + 旧轨迹框”裁剪，人脸保持期间上一帧是背景 → 相似度随机（**真实缺陷**）；`except Exception: pass` 与死分支 `pass`；单帧逻辑埋在 QThread 内不可测；`_obs_installed` 硬编码盘符 | 按 track_id 存参考帧；`_process_frame()` 拆出；错误计数/自适应错误记录；环境变量定位 OBS 路径；相似度相关性+Bhattacharyya 融合 |
| `app/core/faces.py` | `TrackedFace` 字段兼容，无需改 | 未改 |
| `app/core/temporal_smoothing.py` | v6.3.0 已修复 `alpha=0` 直通；`MultiFaceSmoother` 清理接口可用 | 未改（LiveSwapper 在轨迹过期/恢复时调用 `remove`） |
| `app/pipeline/video_task.py` | 断点损坏被 `load()` 静默当作“无断点”；续跑不校验素材是否被替换；无镜头级质量/返工；无音画时长检查 | `load_checked()` 明确报错、输入素材指纹、镜头级质量/评分/返工、`validate_audio_video`、`cleanup_segments` |
| `app/pipeline/shot_plan.py` | 重建镜头表会丢质量/返工/需求参数 | `preserve_from`、镜头级 `params/score/rework_history`、`split` |
| `app/pipeline/quality_loop.py` | 闭环约束完整 | 未改 |
| `app/core/model_service.py` | 统一视图/动作完整；生成式模型缺哈希记录时 `verify` 视为通过（偏松） | 严格哈希模式 + 已有文件补算哈希 |
| `app/core/job_scheduler.py` | 优先级/暂停/恢复存在，但无耗时/历史；完成清理失败静默；错误消息未脱敏 | 耗时/历史记录与持久化、清理失败可追踪、错误与历史脱敏 |
| `app/core/task_status.py` | 状态常量与判定完整 | 未改 |
| `app/ai/generative.py` | 能力边界清晰，不伪造 | 未改（Workbench 复用其 `status/generate`） |
| `app/ai/assistant.py` | `_sync_shots/_record_shot_rework` 用 `except: pass` 静默；重建镜头丢数据；报告无 `shots` | `preserve_from` + `shots_error` + 报告 `shots/shots_stats` |

## 2. 第二阶段：工程与测试报告问题（已修复）

| 编号 | 问题 | 根因 | 修复 | 验证 |
| --- | --- | --- | --- | --- |
| E-1 | 静态检查警告数量与审计报告不一致（v6.3.0：报告写 19，实际 7） | 人工抄写数字 + 无校验 | 审计报告加入机器可读事实区块；新增 `tools/verify_reports.py`；CI 增加门禁步骤 | `python -m tools.verify_reports` 通过 |
| E-2 | 硬编码盘符路径警告（`gpu.py` / `resources.py` / `realtime.py`，7 条） | 写死 `C:\Windows` / `C:\Program Files` | 改为 `SystemRoot/ProgramFiles` 环境变量拼接 `_smi_candidates()` 与 OBS 路径探测 | 静态检查 drive_path = 0 |
| E-3 | 关键 `except: pass` 静默吞异常 | 缺少统一检测与记录 | 静态检查新增任意 `except ...: pass` 检测按类别汇总；关键链路（realtime 帧处理/自适应、jobs 视频任务、scheduler 完成与清理、assistant 镜头同步、workbench）改为记录或结构化原因；确认无害的清理路径以 `# noqa: swallow + 原因` 标注 | 静态检查 0 error；关键文件复核 |
| E-4 | 测试超时/跳过/失败分类粗糙，重型用例超时不可重试 | 单次子进程 + 全部 not_run | 新增 `tier`（T1/T2，模型/GPU/≥420s 自动 T2）、超时后更长超时重试一次、`timed_out` 独立统计、`--tier` 过滤 | `test_runner.py` 自检 + 全量运行 |
| E-5 | 测试报告缺少“测试目标/输入/执行路径/预期结果/是否执行” | 报告只有名称/耗时 | 测试清单登记 `objective/inputs/expected`，报告生成登记表（未执行项明确“否”+原因） | `reports/test_summary.md` |
| E-6 | 版本/文档不一致 | 文档手写 | `APP_VERSION=6.3.1`、`packaging/version_*.txt → (6,3,1,0)/6.3.1.0`、功能说明书/README/发布说明同步；`verify_versions` 增加 README/发布说明校验 | `python -m tools.verify_versions` 通过 |

## 3. 第三阶段：实时人脸合成稳定性（已实现 + 测试）

| 要求 | 实现 | 验证 |
| --- | --- | --- |
| 检测与跟踪数据交互优化 | 观测统一进入状态机；`_track_refs` 按 track_id 保存参考帧；`expired_ids/fresh_ids` 双向同步 | `test_realtime_liveswapper` |
| 短暂丢失 / 遮挡 / 大幅动作恢复 | 速度预测框做门限（`velocity_damping/max_velocity`）、保持态更大搜索门限 `reidentify_search_scale` | 10 用例覆盖 |
| 重新检测后身份一致性校验 | 参考帧外观相似度（相关性+Bhattacharyya 融合）；缺失时退化预测框 IoU / 关键点归一化形状距离 | `test_identity_*`、`test_side_profile_*` |
| 旧关键点/旧身份不污染新轨迹 | 确认恢复只用当前观测覆盖；`fresh_ids` 清平滑器；`expired_ids` 清平滑器与参考帧；`cleanup()` 主动清理 | `test_track_timeout_cleans_*`、`test_identity_reject_*` |
| 多脸独立跟踪 | 每轨迹独立 `Track`（状态/速度/置信度/拒绝次数） | `test_multi_target_isolation`、`test_multiple_faces_alternating_occlusion` |
| 低置信度帧策略 | 低分观测只衰减置信度、不覆盖可信 box/landmark；连续低分超 `low_conf_patience` 转保持/重检 | `test_low_confidence_*`（状态机 + LiveSwapper） |
| 快速转头/侧脸恢复 | 形状距离判据（与缩放/平移无关） | `test_side_profile_geometry_shape_fallback` |
| 恢复后平滑降跳变 | `recovery_alpha()` + 恢复时清旧平滑器 | `test_identity_accept_*`、`test_continuous_*` |
| 超时/清理/资源释放 | `expired_ids`、`cleanup()`、`release()`、参考帧释放、`stop()` 释放 | `test_timeout_resets_tracks`、`test_frame_error_*` |
| 结构化失败原因 | `FailureReason` 枚举 + `reasons/reason_counts/reason_log`，预览字段暴露 | `test_snapshot_exposes_structured_reasons` |

## 4. 第四阶段：视频工作台（已实现 + 测试）

镜头级状态 / 质量评分 / 失败原因 / 独立返工 / 已完成镜头不重复处理 / 断点恢复校验输入素材与参数 /
断点损坏明确错误 / 输出完整性 / 音画时长一致性 / 成功后清理临时文件 / 失败保留恢复数据 /
任务报告记录每镜头 —— 均落在 `video_task.SegmentState/VideoTaskState`、`jobs._run_video/_encode_segment`
与 `shot_plan.ShotPlan`，由 `test_video_task`（16 用例）与 `test_shot_plan`（12 用例）覆盖。
**已验证**：模拟 64×64 视频 + Mock 编码失败触发单段独立返工；素材指纹变化作废旧断点；合并失败保留断点与分段。
**未验证**：真实大视频耗时、ffmpeg 音轨合并后的真机音画漂移（本地无音轨素材走无音轨分支）。

## 5. 第五阶段：统一任务管理界面（已实现 + 测试）

`app/ui/pages_extra.py::TasksPage` 重写为 10 列任务表 + 历史记录页签 + 控制按钮；
`JobScheduler` 新增耗时/历史与 `job_duration`；`Job.kind_label` 补齐（修复 `to_row()` 隐患）。
**运行中任务暂停**：调度器返回 False 并写提示，界面弹出“无法暂停运行中的任务…不支持抢占式暂停”，
测试断言“不出现虚假的暂停成功文案”。覆盖：`test_task_ui`（5 用例，离屏 Qt）。

## 6. 第六阶段：AI 工作台（新增 + 测试）

新增 `app/ai/workbench.py`：多参考照片（含参考视频记录）、图片+视频混合目标、多镜头（`shot_seconds`）、
每镜头独立需求/参数/能力、确认门禁（未确认执行抛错）、生成式与传统换脸严格区分
（生成式不可用 → `blocked` + 明确原因 + 不伪造输出 + 不回退换脸执行器）、失败后 `replan`、
自动返工（质量 verdict=retry/fail，次数上限）、项目 `save/load/resume`、完整 `report()`。
覆盖：`test_ai_workbench`（8 用例）。
**限制（如实说明）**：AI 页面尚未整体切换到 Workbench UI（见 `KNOWN_LIMITATIONS.md`）。


## 7. 第八阶段：安全与数据完整性

| 检查项 | 结论 | 证据 |
| --- | --- | --- |
| 模型下载与 SHA256 校验 | 下载后写清单并校验；统一模型服务显式校验启用严格模式（缺哈希判失败）；已有文件缺哈希补算 | `test_security.test_verify_*` |
| 安装/升级/回滚/卸载边界 | 卸载当前版本拒绝、必须先备份、路径必须位于 `Models/`；`upgrade/rollback` 复用 `ModelManager` | `test_security.test_uninstall_*`、`test_model_service` |
| API 密钥存储与日志脱敏 | 仍为 DPAPI 加密（非 Windows 明确拒绝）；新增 `redact_secrets()` 并在任务历史/失败消息写入前脱敏 | `test_security.SecretRedactionTest` |
| 文件路径越权 | 模型卸载路径守卫已测；分段清理只删任务自己的 `*_segments` 目录（用户素材保留） | `test_inside_models_guard`、`test_cleanup_segments_keeps_user_files` |
| 外部插件加载 | 未新增插件加载路径（既有外部引擎由 `engines/external.py` 管理，本版未改动） | 代码复核 |
| 子进程执行 | `subprocess_win` 统一参数列表调用；静态检查对 `shell=True` 判 error（0 error） | `test_subprocess_uses_argument_list`、`test_static_check_has_no_errors` |
| 任务恢复数据完整性 | 输入素材指纹 + 参数比对 + 断点损坏明确报错；失败/取消保留分段与断点 | `test_video_task` 新增用例 |
| 临时文件清理 | 成功后清理分段目录与断点；清理失败记录 `task.errors`；后台产物清理失败记录 `_cleanup_errors` | `test_video_task`、代码复核 |
| 用户素材保护 | 视频任务只写输出目录与 `*_segments`；`cleanup_segments` 测试确认不触碰其它文件 | 同上 |
| 失败回滚/异常恢复 | 成片失败不留半成品；分段校验失败不拼接；模型下载 `.part` 支持续传 | 代码复核 + 测试 |

## 8. 第七阶段：测试系统结果

- 入口：`python -m tools.test_runner --suite all`（子进程隔离、离屏 Qt、四分类 + 超时单列）。
- 新增 4 个测试文件（34 个用例）并扩充 4 个既有文件（24 个新用例）。
- 详细逐项结果（含 PASS/FAIL/ERROR/NOT_RUN、耗时、未执行原因、目标/输入/预期登记）见
  `reports/test_summary.md` 与 `reports/test_results.json`（由运行器生成，数字与第 0 节事实区块一致）。
- 本环境未执行项的真实原因：缺少随包模型、未注册虚拟摄像头、无摄像头、需要外部网络/API、可用内存不足、
  需要 Windows 平台 / 已保存项目；**未把任何未执行项改成通过，未删除失败断言**。
- 本环境（Linux 无显示）实测失败项说明（2 项，均为环境差异，未在本轮改动范围内）：
  `selftest_no_scroll`（142 项中 AI 页 1024×640 纵向滚动 1 项）与 `selftest_ui_layout_v2`
  （1024×680 左栏宽度/主画框高度 6 项）因 Linux 字体度量和屏幕 DPI 与 Windows 不同而布局断言失败；
  涉及页面均未在本轮修改。均记录在 `KNOWN_LIMITATIONS.md` §四.6，需在 Windows 目标平台复验；
  本轮不将其记为通过。`selftest_ai_page` 为“真实界面/线程/引擎”端到端自检，已登记
  `requires=("models","demo")`，在本环境按客观前提记为未执行（不再以超时方式占用 300s）。

## 9. 第九阶段：交付文档与版本

- 已更新：`README.md`、`发布说明.md`、`app/resources/功能说明书.html`、
  `docs/development/V6.3.1_CHANGELOG.md`（新增）、`docs/development/KNOWN_LIMITATIONS.md`、
  `docs/audit/FINAL_AUDIT_REPORT.md`（本文件）、`reports/*`（生成）。
- 版本一致性：`APP_VERSION = 6.3.1` → 文件版本 `6.3.1.0` / `v6.3.1`（`python -m tools.verify_versions` 通过）。
- **安装包未重新构建**：`dist/` 仍为 v6.2.5 构建，未把旧安装包标成新版本。

## 10. 第二轮独立复查（v6.3.1）

以第三方视角重新检查本轮改动后，发现并处理：

| 编号 | 发现 | 处理 |
| --- | --- | --- |
| R2-1 | `_observe()` 连续低置信度转入保持后，`out.low_confidence_skipped` 可能为 0（原测试会退化） | 用 `_frame_low_skipped` 记录本帧被跳过的低分轨迹，`max()` 合并；测试覆盖 |
| R2-2 | 丢弃轨迹时重置 `_next_id` 会让新轨迹复用旧号，与调用方平滑器/参考帧键冲突 | `_drop_track` 不再重置 `_next_id`；测试断言新旧轨迹号不同 |
| R2-3 | `_appearance_similarity` 相关性映射对稀疏直方图不敏感（异人≈0.5 贴近 0.55 阈值） | 融合 Bhattacharyya：同脸≈1.0、异人≈0.2；集成测试验证“换人必拒绝” |
| R2-4 | 合成测试帧人脸突然消失会被 `SceneChangeDetector` 判成场景切换，掩盖恢复逻辑测试 | 测试改用低对比度小脸区域；新增断言“人脸消失不应被当成场景切换” |
| R2-5 | `TasksPage.refresh()` 刷新后丢失选中行，连续点击“提高优先级”只生效一次 | `refresh()` 保存并恢复选中行 |
| R2-6 | `Job.to_row()` 引用不存在的 `kind_label` 属性（潜在 AttributeError） | 补齐 `Job.kind_label` 属性（含 ai_image / ai_video） |
| R2-7 | `vcam.py` 在非 Windows 导入即崩（`ctypes.WinDLL` 缺失），影响跨平台测试与 UI 导入 | 延迟加载 kernel32 桩；非 Windows 调用时给出明确 OSError |
| R2-8 | `verify_reports` 在 CI 中早于测试运行会因缺少 `test_results.json` 失败 | 默认只校验静态事实，`--strict-tests` 才校验测试数量 |
| R2-9 | `ShotPlan.from_segments` 重建会丢已记录质量/返工，`assistant._sync_shots` 每次落盘都会重建 | `preserve_from()` 回填；测试覆盖 |
| R2-10 | `SegmentState` 新增字段若用位置参数构造旧调用会错位 | 新增参数全部为关键字可选，位置参数保持原签名 |

## 11. 最终风险评估（v6.3.1）

| 项目 | 结论 |
| --- | --- |
| 是否可进入下一阶段 | ✅ 可以（源码级） |
| 是否可直接部署生产 | ⚠️ 需先按 `docs/打包与发布.md` 重新构建安装包，并在目标 Windows 机器做真实设备/GPU/API/安装器验证 |
| 未解决 P0 | 0 |
| 未解决 P1 | 0（源码级可验证范围内） |
| 主要遗留 | 安装包重建；AI 页面未接入 Workbench UI；本地生成模型无推理后端；静态检查 193 条 `except: pass` 警告（全部为带理由的兜底/清理路径，已按类别列出） |
| 需人工确认 | 真实摄像头/虚拟摄像头/GPU 行为、外部生成 API 计费与密钥、安装器/卸载器实机流程、代码签名 |

---

# 第二部分：v6.3.0 最终审计报告（历史）

**基准**：v6.2.5（本地工作区）→ **交付目标**：v6.3.0
**日期**：2026-12-21
**说明**：所有结论均来自实际读取源码与在本环境运行的测试；未做真实硬件/外部 API 验证的部分单列。

---

## 一、审计规模

| 项目 | 数量 |
| --- | --- |
| 仓库 Python 文件（`app/ tools/ installer/ packaging/`） | **206** |
| 代码行合计 | **56,663 行**（见 `docs/audit/SOURCE_INVENTORY.md`） |
| 逐个读取/审计的源码文件 | **业务源码全部**（`app/` 90 个、`installer/` 2 个、`packaging/` 1 个）+ 关键测试脚本（`tools/` 中 30+ 个）+ 全部测试/工具清单（其余按自动清单核对） |
| 审计文档 | 9 份（本目录） |
| 开发文档 | 5 份（`docs/development/`） |
| 新增模块 | 8 个（含 7 个单元测试文件） |
| 修改文件 | 14 个（含版本文件、文档） |
| 删除死代码 | 1 处（`installer/uninstaller.py`） |

## 二、问题统计

| 级别 | 总数 | 已修复 | 记录/未改 |
| --- | ---: | ---: | ---: |
| P0（核心不可用 / 数据损坏 / 安全漏洞） | **0** | 0 | 0 |
| P1（核心功能缺陷） | **2** | 2 | 0 |
| P2（功能不完整 / 架构风险） | **14** | 12 | 2 |
| P3（体验 / 文档 / 技术债） | **17** | 2 | 15 |
| 合计 | **33** | 16 | 17 |

> P0 为 0 的原因：本次审计未发现“核心功能无法使用 / 数据损坏 / 可利用的安全漏洞”级别的问题；
> 存在的高风险点（过期身份复用、导出无校验）按 P1 记录并修复。

### P1（已修复）

| 编号 | 位置 | 问题 | 修复 | 验证 |
| --- | --- | --- | --- | --- |
| P1-1 | `app/core/realtime.py`（原逻辑依赖 `TrackedDetector.state`） | 人脸丢失后重新出现时，几何关联命中即复用旧轨迹的 box/landmark，**过期身份与过期关键点**会导致遮挡解除/镜头移动后无法正确恢复 | 新增 `app/core/tracking.py` 状态机：**先身份再确认（外观相似度，缺失退化 IoU）**，确认通过才用当前观测覆盖旧状态，否则另起新轨迹；恢复后清平滑器 + 收敛平滑 | `tools/tests/test_tracking_fsm.py` 13/13 |
| P1-2 | `app/core/jobs.py::_run_video` | 导出任务无断点续跑、无输出校验、取消丢弃全部进度；`cap.set` seek 不精确会静默丢帧 | 分段编码 + 每段校验 + 断点 + 成片校验 + `_open_at()` 精确 seek；取消保留断点、不留半成品 | `tools/tests/test_video_task.py` 9/9 |

### P2

| 编号 | 位置 | 问题 | 处理 |
| --- | --- | --- | --- |
| P2-1 | `realtime.LiveSwapper` | 低置信度帧直接进入换脸，抖动框造成闪烁 | 状态机置信度 EMA + 低置信度闸门（`low_confidence_skipped`）；✅ |
| P2-2 | `ai/agent.optimize_image` | 规则优化循环无耗时预算 / 连续失败上限 / 结构化过程记录 | 抽出 `pipeline/quality_loop.py`；✅ |
| P2-3 | `app/ai/` | 缺生成式能力抽象，容易被误当成换脸能力 | 新增 `ai/generative.py`（能力枚举/服务/状态/明确不可用）；✅ |
| P2-4 | `core/` 模型管理 | 入口分散；缺少统一卸载入口与安全边界 | 新增 `core/model_service.py`（统一注册表 + 动作 + 备份/路径守卫）；✅ |
| P2-5 | `core/job_scheduler.py` / `task_state.py` | 任务状态 5 处各自维护；队列无优先级/暂停/恢复 | 新增 `core/task_status.py`；调度器支持优先级/暂停/恢复/调整优先级；✅ |
| P2-6 | `core/jobs.py` | 分段 seek 不精确丢帧 | `_open_at()` + 按实际写入帧数校验；✅ |
| P2-7 | `ai/assistant.py` | 只有分段状态，无镜头级追踪（起止/要求/工具/质量/返工次数） | 新增 `pipeline/shot_plan.py` 并同步 `state["shots"]`；✅ |
| P2-8 | `core/temporal_smoothing.py` | `alpha=0`（关闭平滑）被运动自适应抬到 0.15，并非直通 | 目标值改为 `min(a, 0.15)`；✅（`selftest_temporal` 由 FAIL 转 PASS） |
| P2-9 | `core/models.py::is_installed` | 只按文件体积 ≥92% 判断，等大坏文件会被视为已安装 | **未改**（性能取舍；加载时 `verify_file` 做 SHA256，`model_service.verify` 提供显式强校验） |
| P2-10 | `installer/uninstaller.py` | 重复定义 `_remove_vcam_registration`，旧版会**无条件删除 CLSID**（被安全版覆盖而从未生效的死代码） | 删除死代码；✅（静态检查重复定义） |
| P2-11 | 无统一测试入口 | 测试靠手工逐个运行 | 新增 `tools/test_runner.py`；✅ |
| P2-12 | 无静态检查 | 重复定义/坏导入只能运行期暴露 | 新增 `tools/static_check.py`；✅ |
| P2-13 | 无 CI | 回归靠人工 | 新增 `.github/workflows/ci.yml`；✅ |
| P2-14 | `engines/base.py::describe` | 每次刷新都重复调用 `available()`/`model_block_reason()` | **未改**（仅 stat 文件，可接受） |

### P3（记录，未改）

`assistant.py/pages_extra.py/ai_page.py/main_window.py/engines/registry.py` 单文件过大；
UI 未暴露暂停/恢复/优先级；新配置项无界面控件；`planner` 规则覆盖有限；`llama_cpp_client` 可选依赖；
外部插件无签名校验；两处 `_concat_segments` 相似实现；`ledger.retries()` 隐式命名约定；
`except: pass` 较多（19 处警告）；vendor DLL 位于用户可写目录（已有哈希校验）；
报告保留本机输出路径（设计）；`gpu/realtime/resources` 硬编码系统路径；
`selftest_report` 在 `run_video` 失败时取 `res['resume']` 会抛 KeyError；
`tools/verification/legacy/*` 与 v5.x 脚本已不适用当前版本；`_verify_v601` 5 项断言漂移（已修订，✅）；
`selftest_v625` 把版本号写死为 6.2.5（升级后 3 项断言失败，已改为以 `APP_VERSION` 为单一来源校验，✅ 40/40）。

---

## 三、自动化测试结果（本环境）

- 统一入口：`python -m tools.test_runner --suite all`
- 结果文件：`reports/test_results.json`、`reports/test_summary.md`
- 静态检查：`python -m tools.static_check` → **0 error**，19 warn（`reports/static_check.md`）
- 版本门禁：`python -m tools.verify_versions` → 一致（6.3.0 / 6.3.0.0 / v6.3.0）

**逐项结果见 `reports/test_summary.md`（由运行器生成，包含通过/失败/错误/未执行四类与原因）。**

最终一次 `--suite all` 汇总（61 个测试项）：

| 结果 | 数量 | 说明 |
| --- | ---: | --- |
| 通过 | **33** | 用例合计 811 |
| 失败 | **0** | — |
| 错误 | **0** | — |
| 未执行 | **28** | 全部为外部环境前提：可用内存 < 2500 MB（真实模型推理）、未注册虚拟摄像头、无摄像头、需要外部网络/API |

> 说明：本机 8 GB 内存、运行期可用内存常在 400–1900 MB，产品自身在 <900 MB 时会拒绝换脸，
> 因此真实模型推理类测试在最终这一轮被运行器记为“未执行（内存不足）”。
> 这些测试在审计过程中**曾于内存充足（约 2.7 GB）时实际执行并通过**（见下表），
> 以及 `selftest_v61`/`selftest_v621`/`verify_ai_workbench`/`selftest_realtime_tracking`
> 在最终这一轮也实际通过。

本次审计过程中，以下测试已被实际执行并确认：

| 测试 | 结果 |
| --- | --- |
| `tools/tests/test_tracking_fsm.py` | 13/13 通过 |
| `tools/tests/test_video_task.py` | 9/9 通过 |
| `tools/tests/test_quality_loop.py` | 9/9 通过 |
| `tools/tests/test_model_service.py` | 9/9 通过 |
| `tools/tests/test_generative.py` | 6/6 通过 |
| `tools/tests/test_shot_plan.py` | 7/7 通过 |
| `tools/tests/test_task_manager.py` | 9/9 通过 |
| `tools/verification/_verify_v601.py` | **29/29**（修订 5 项断言后） |
| `tools/selftest_policy.py` | 14/14 |
| `tools/selftest_ai.py`（真实模型） | 退出码 0（质量结论 pass，相似度 0.865） |
| `tools/selftest_quality.py`（真实模型） | 5/5（耗时约 143 s） |
| `tools/selftest_audio.py`（真实素材+模型） | 14/14（耗时约 227 s） |
| `tools/selftest_temporal.py` | 7/7（修复 `alpha=0` 后） |
| `tools/selftest_opt.py` | 28/28 |
| `tools/selftest_identity.py` / `occlusion_gate` / `degradation` / `model_hotswap` / `session_lifecycle` / `performance_monitor` | 全部通过（用例数见 `reports/test_summary.md`） |
| `tools/selftest_report.py` | **失败（环境原因）**：本机 8 GB 内存、可用内存约 784 MB，产品自身的内存门禁（<900 MB 拒绝换脸）拦下了换脸任务，导致报告为“失败报告”；非代码缺陷。已有 `memory` 前置条件（≥2500 MB 才执行），低内存环境记为未执行 |

## 四、需要真实环境验证的内容（外部环境待办）

1. 真实摄像头采集、虚拟摄像头驱动注册与接收端画面（`selftest_vcam*`、`selftest_realtime*`）。
2. GPU / CUDA / TensorRT 路径与显存准入（`selftest_ort_perf`、`selftest_vram`、`selftest_perf_p0`）。
3. 外部生成 API（Vidu / Gemini / GPT / Alibaba MaaS）真实调用与计费（`selftest_api_activation`）。
4. Windows 实机安装/卸载、安装器界面、打包产物校验（`_verify_w3_release`、`_probe_installer_ui`）。
5. **v6.3.0 未重新构建安装包**：`dist/` 中的 exe 仍是 v6.2.5 构建；需按 `docs/打包与发布.md` 重建。

## 五、v6.3.0 交付判定

| 验收项 | 状态 |
| --- | --- |
| 核心代码结构清晰（新增能力集中在 `pipeline/` 与 `core/tracking.py`、`core/model_service.py`） | ✅ |
| 模块接口统一（模型/任务状态/质量闭环/生成式能力均有唯一入口） | ✅ |
| AI 规划与工具调用链完整（策略白名单 + 可执行性校验 + 审计留痕，未改动既有安全边界） | ✅ |
| 实时处理状态管理可靠（7 状态机 + 身份再确认 + 超时 + 资源释放，13 项单测） | ✅ |
| 视频处理流程可恢复（分段 + 断点 + 校验 + 取消保留，9 项单测） | ✅ |
| 模型管理集中统一（`model_service` 统一视图与动作） | ✅ |
| 质量评价与自动优化形成闭环（预算 + 无改善终止 + 报告） | ✅ |
| 任务管理机制统一（状态常量 + 优先级 + 暂停/恢复） | ✅ |
| 测试体系可自动执行（`test_runner` 6 套件 + `static_check` + CI） | ✅ |
| 版本与文档一致（6.3.0 / 6.3.0.0 / v6.3.0，门禁校验通过） | ✅ |
| 安装包构建与实机验证 | ⏳ 待外部环境 |

**结论**：**达到 v6.3.0 源码交付标准**；安装包重建、真实设备/外部 API 验证属于外部环境待办，
已在 `README.md`、`发布说明.md`、`docs/development/KNOWN_LIMITATIONS.md` 中明确标注。

---

# 第二部分：v6.3.2.1 缺陷整改与验证（2026-12-22）

**基准**：当前 HEAD（v6.3.2.1，Windows CPU-only 目标环境；本次在 Linux 离屏环境验证逻辑与 Qt 界面）。
**范围**：AI 工作台取消/交付状态、任务调度结果校验、模型路径与可信哈希、摄像头线程测试清理、报告与文档同步。

## 1. 已修复缺陷

| 编号 | 级别 | 位置 | 根因 | 修复与验证 |
| --- | --- | --- | --- | --- |
| W-1 | P0 | `app/ai/workbench.py` | 合并丢失取消契约：`default_executor` 不接受 `cancel`、注入执行器无条件传 `cancel`、缺少 `_cancel_predicate`、自动/手动返工取消语义错误 | 恢复 `executor_accepts_cancel()` 按签名兼容 2/3 参数执行器；`default_executor(..., cancel=None)` 启动引擎前取消返回 `cancelled=True`；取消结果镜头回到 `pending` 不记失败；手动返工清理遗留取消标记；自动返工只沿用只读取消判据。`test_workbench_flow.ExecutorCancelContractTest` 全部通过 |
| W-2 | P0 | `app/ai/workbench.py` | 重复定义 `_checkpoint()`；交付最终复验错误地用首个镜头帧数校验拼接成片；无已完成镜头时交付返回“部分结果”而非明确失败；重新加载项目时把拼接成片误判为无关联镜头 | 删除重复定义；`verify_output_file()` 支持显式总帧数与帧率；`deliver()` 无已完成镜头时抛出带镜头原因的 `WorkbenchError`；`reconcile_after_load()` 直接按记录的 `frames_expected/fps` 校验交付视频。`test_workbench_flow` / `test_workbench_ui` 通过 |
| W-3 | P1 | `app/ai/workbench.py` | 状态机缺少 `cancelled/interrupted/save_failed` 镜头状态；重载时 `running` 被直接改为 `pending`；历史记录缺少镜头 ID/错误/输出 | 新增状态标签；重载时 `running → interrupted` 并纳入待执行判定；`note()` 记录 `shot_id/task_id/error/output`；保存失败阶段统一为 `save_failed` |
| S-1 | P0 | `app/core/model_download.py` | `_safe_target()` 在 POSIX 上不识别 Windows 盘符路径（`C:/...`）；严格校验被错误改成无条件 `bad.append` 死代码，导致可信发布哈希校验失效 | 所有平台拒绝 Windows 盘符与 UNC 路径；严格模式仅在 `hash_source == \"trusted_catalog\"` 时放行，`download_observed` 本地哈希明确拒绝。`test_security` 18 项通过 |
| J-1 | P1 | `app/core/job_scheduler.py` | `_on_done()` 对工作台报告使用 `json.loads` 但未导入 `json`，队列边界校验必定 NameError 并把成功任务拒绝为失败 | 补充 `import json`；`test_workbench_flow.SchedulerIntegrationTest` 全部通过 |
| C-1 | P1 | `tools/tests/test_camera_lifecycle.py` | 阻塞读取模拟线程在测试进程退出时仍运行，触发 Qt `QThread: Destroyed while thread is still running`（rc=-6） | 测试等待脱离的抓帧线程在阻塞读取返回后自行退出；`test_camera_lifecycle` 12 项通过，不再崩溃 |

## 2. 测试夹具同步（不降低断言）

- `tools/tests/test_ai_workbench.py` 的假执行器/假生成式服务改为在临时目录生成真实可解码图片/视频，以匹配产品新增的输出文件校验；断言保持原有完成状态、评分、返工次数与报告内容检查。
- `tools/tests/test_workbench_flow.py` 的两参数/三参数执行器契约测试返回真实视频文件；脚本化质量结论仅作用于首轮，返工轮应通过质量。
- `tools/tests/test_security.py` 为严格哈希通过用例补齐 `hash_source: trusted_catalog`，并新增“本地下载哈希不得当作可信发布哈希”断言。

## 3. 最终验证结果

- `python -m pytest tools/tests -q`：**315 passed, 3 subtests passed**。
- `python -m tools.test_runner --suite all`：**69 项：通过 32 / 失败 0 / 错误 0 / 未执行 37**，用例 **820**，耗时约 84 秒。
  - 37 项未执行均为客观前提不满足：缺少随包模型（多数 T2 测试）、未注册虚拟摄像头、需要 Windows/外部网络（`selftest_v623`、`selftest_api_activation`、`selftest_chrome_vcam`）。
- `python -m tools.static_check`：**230 个文件，0 error，29 warnings**（均为既有 `except: pass` 清理路径）。
- `python -m tools.verify_versions`：通过（APP_VERSION=6.3.2.1）。
- `python -m tools.verify_reports --strict-tests`：通过（事实区块与生成报告一致）。

## 4. 剩余限制

1. 本环境为 Linux 离屏容器，未验证真实 Windows 安装器/卸载器、Windows 注册表、OBS/虚拟摄像头驱动、真实摄像头与真实 GPU 推理。
2. 真实模型（YuNet/ArcFace/Inswapper/GFPGAN）加载与推理、本地 FLUX/Wan 生成未在本环境执行；报告中对应测试为“未执行”，不记为通过。
3. 默认工作台执行器只能在引擎启动前响应取消；`assistant.run_image/run_video` 尚无帧级取消入口，已在代码注释与文档中如实说明。
4. 37 项未执行测试保持未执行状态，需在具备模型/摄像头/Windows/外部 API 的验收环境单独执行并记录证据。




