# 夜灵 AI Face Studio v6.3.2.1 发布说明

**发布日期**：2026-12-21  
**版本号**：v6.3.2.1（文件版本 6.3.2.1）  
**前序版本**：v6.3.0（本文件后半保留其发布说明）  
**升级依据**：v6.3.0 → v6.3.1 为**核心稳定性与 AI 工作台升级**版本：实时人脸跟踪恢复增强（参考帧身份再确认、运动预测、低置信度策略、结构化失败原因）、视频镜头级状态/质量/独立返工/断点校验/音画一致性、统一任务管理界面（暂停/恢复/优先级/耗时/历史记录）、AI 工作台多素材多镜头流程（`app/ai/workbench.py`）、安全与数据完整性加固、测试分级与报告一致性门禁；落地记录见 [../development/V6.3.1_CHANGELOG.md](../development/V6.3.1_CHANGELOG.md) 与 [../audit/FINAL_AUDIT_REPORT.md](../audit/FINAL_AUDIT_REPORT.md)。v6.3.0 的架构与可靠性升级保留在下方历史小节。

---

## 零、v6.3.1 增量（2026-12-21）

1. **实时人脸合成稳定性升级**（`app/core/tracking.py`、`app/core/realtime.py`）：
   - 跟踪状态机新增「运动预测」（按轨迹速度外推预测框做关联门限，支持快速移动/大幅动作）、
     「关键点归一化形状距离」（快速转头/侧脸时 IoU 很低也能确认恢复）、
     「低置信度帧只衰减置信度、不覆盖最后一次可信 box/landmark」、
     「连续低分超过 `low_conf_patience` 转入保持/重检」、
     「身份连续拒绝超过 `max_reidentify_rounds` 直接丢弃旧轨迹」；
   - 每条轨迹按 `track_id` 保存「最后一次可信观测的整帧 + 框」，`LiveSwapper` 身份再确认只与
     该参考帧比较，修复「保持多帧后拿丢失帧背景做相似度」的误判（v6.3.0 隐患）；
   - 外观相似度改为 `0.4×相关性映射 + 0.6×(1-Bhattacharyya)`，同脸≈1.0、异人≈0.2；
   - 轨迹超时/身份丢弃通过 `expired_ids` 通知调用方清理平滑器与参考帧；`cleanup()` 主动清理；
   - 结构化失败原因 `FailureReason`（`low_confidence / low_confidence_hold / identity_mismatch /
     identity_dropped / geometry_drift / track_timeout / scene_change / rapid_motion /
     redetect_required / recovered / new_track` 等）写入 `reasons` 与 `reason_counts`，预览新增
     `tracking_reasons / tracking_reason_counts / tracking_expired / frame_errors / adaptive_errors`；
   - `LiveSwapper.run()` 的单帧处理拆为 `_process_frame()`（可直接单元测试真实接入逻辑），
     单帧异常计入 `_error_count` 并保留上一帧，不再静默 `pass`。
2. **视频工作台**（`app/pipeline/video_task.py`、`app/pipeline/shot_plan.py`、`app/core/jobs.py`、`app/ai/assistant.py`）：
   - 镜头（分段）级状态、`quality`、`score`、`rework_count`、耗时与失败原因；失败段独立返工（最多重跑 1 次，只重跑该段）；
   - 续跑前校验输入素材指纹（大小 + 修改时间 + 首 1 MB 摘要）与关键参数，参数或素材变化则旧断点作废并清理旧分段；
   - 断点文件损坏（JSON 不可解析/结构不完整）给出明确中文错误，不再静默当新任务；
   - 输出校验增加音画时长一致性（`validate_audio_video`），成片与预期时长、原音轨与视频时长比较；
   - 成功后清理分段目录与断点（`cleanup_segments`），失败/取消保留分段与断点；失败原因写入 `task.errors`；
   - 任务结果与 AI 流水线报告新增 `shots` / `shot_stats`；`ShotPlan` 支持镜头独立需求/参数、返工历史、评分统计、`preserve_from` 保真、`split` 拆分；`_sync_shots` 不再丢失已有质量/返工记录，异常写入 `shots_error`。
3. **统一任务管理界面**（`app/ui/pages_extra.py::TasksPage`、`app/core/job_scheduler.py`、`app/core/task_state.py`、`app/core/jobs.py`）：
   - 任务列表：任务 / 类型 / 优先级 / 状态 / 进度 / 耗时 / 排队信息 / 错误详情 / 输出位置 / 开始时间；
   - 暂停排队、恢复排队、提高/降低优先级、取消、重试、打开输出、清空已完成；新增「历史记录」页签（终态任务，可按失败任务重试）；
   - **运行中的任务不支持抢占式暂停**：界面点击暂停会弹出明确提示（不显示虚假成功）；
   - 任务新增 `duration / started_ts / finished_ts / history` 并随任务持久化；`Job.kind_label` 补齐（修复 `to_row()` 潜在属性缺失）。
4. **AI 工作台**（新增 `app/ai/workbench.py`）：
   - 流程：素材导入 → 素材分析 → 需求解析 → 方案规划 → 用户确认 → 任务执行 → 质量检查 → 自动返工 → 结果交付；
   - 支持多张参考照片（含参考视频记录）、图片+视频混合素材、多镜头（按 `shot_seconds` 拆分）；
   - 每个镜头独立保存需求 / 参数 / 能力 / 质量 / 返工 / 失败原因；已完成镜头不重复执行；
   - 生成式能力与传统换脸严格区分：生成式不可用时镜头状态为 `blocked` 并写明原因，绝不回退到换脸、不伪造输出；
   - 支持失败后重新规划（`replan`，只改失败镜头并保留生成式能力边界）、项目保存/继续编辑/续跑（`save/load/resume`）与完整任务报告（素材/需求/镜头/质量/返工/重规划/生成式状态）。
5. **安全与数据完整性**（`app/core/model_download.py`、`app/core/model_service.py`、`app/core/secret_store.py`、`app/core/vcam.py`）：
   - 生成式本地模型校验支持严格模式（清单缺少 SHA256 记录判为未通过）；已有文件缺哈希时补算并写回清单；
   - 模型卸载继续保留「当前版本拒绝 + 仅限 Models 目录 + 先备份」边界，并补充越权路径测试；
   - 新增 `secret_store.redact_secrets()`，任务失败/历史消息在写入前脱敏（`sk-`、`AIza`、`Bearer`、`?key=` 等）；
   - `vcam.py` 非 Windows 导入不再崩（延迟加载 kernel32 桩），便于跨平台测试与 UI 导入；
   - 临时文件/用户素材边界测试：分段清理只删任务自己的 `*_segments` 目录。
6. **测试与工程化**（`tools/test_runner.py`、`tools/static_check.py`、`tools/verify_reports.py`、`.github/workflows/ci.yml`）：
   - 测试运行器：测试分级（T1 轻量 / T2 重型，依赖模型/GPU 或超时 ≥420s 自动归 T2）、重型超时后更长超时重试一次、超时独立统计、`--tier` 过滤、测试项目标/输入/预期登记表；
   - 静态检查：任何 `except: pass` 都计入警告并按类别汇总（`warning_codes`），`# noqa: swallow` 可标注确认过的清理代码；硬编码盘符路径归零（`gpu/resources/realtime` 改用系统环境变量）；
   - 新增报告一致性门禁 `python -m tools.verify_reports`：审计报告事实区块与 `reports/static_check.json`、`reports/test_results.json` 自动比对，消除「静态检查报告与最终审计报告数量不一致」；
   - 新增 4 个测试文件（`tools/tests/test_realtime_liveswapper.py / test_task_ui.py / test_ai_workbench.py / test_security.py`），并扩充 `test_tracking_fsm / test_video_task / test_shot_plan / test_task_manager`，补充 Mock 集成测试覆盖新模块与旧模块的真实连接。
7. **版本号**：`APP_VERSION = "6.3.1"`、`packaging/version_*.txt` → `(6, 3, 1, 0)` / `'6.3.1.0'`；
   随包功能说明书同步到 v6.3.1。**本环境未重新构建安装包**，`dist/` 中的安装器仍为 v6.2.5 构建。

---

## 零（历史）、v6.3.0 增量（2026-12-21）

1. **实时人脸跟踪状态机**（`app/core/tracking.py`，§5.1）：显式状态机
   `DETECTING / TRACKING / TEMPORARILY_LOST / REDETECTING / REIDENTIFYING / RECOVERED / FAILED`；
   每张脸独立轨迹（多目标隔离）、置信度 EMA 与衰减、低置信度帧安全跳过、
   丢失超时重置、场景切换重置；丢失后重新出现的人脸必须先做**身份再确认**
   （注入相似度函数，缺失时退化为几何 IoU），确认失败时不复用过期身份/关键点，
   而是另起新轨迹；恢复后按 `recovered_smooth_frames` 做时域平滑收敛。
   接入 `app/core/realtime.py::LiveSwapper`，预览新增 `tracking_fsm` /
   `tracking_confidence` / `identity_rejected` / `low_confidence_skipped` 等字段，
   旧字段 `tracking_state` / `tracking_label` 保持兼容。
2. **视频流水线升级**（`app/pipeline/video_task.py`，§5.2）：导出任务按分段编码，
   每段落盘断点，取消时保留已完成分段（`JobOptions.resume=True` 可续跑），
   分段文件与成片分别做帧数/时长校验；任务台账记录输入、参数、模型版本、
   阶段、已完成/失败分段、输出路径、质量检查结果与返工记录；成片校验通过后
   清理分段与断点，失败/取消则保留以便恢复。
3. **质量评估与自动优化闭环**（`app/pipeline/quality_loop.py`，§5.5）：
   统一「分析 → 问题分类 → 修复策略 → 重新处理 → 质量复评 → 输出报告」，
   带最大轮次、耗时预算、改善阈值、连续无改善终止、连续失败终止与同缺陷去重；
   只有复评分数明确变好才采纳，否则回退。`app/ai/agent.py::optimize_image`
   改为复用该闭环，返回结构保持兼容并新增 `quality_loop` 过程报告。
4. **模型中心统一服务**（`app/core/model_service.py`，§5.4）：一张表覆盖核心模型与
   本地生成模型，字段包含 ID / 名称 / 类型 / 版本 / 路径 / SHA256 / 来源 / 依赖 /
   后端 / 输入输出规范 / 安装状态 / 可用状态 / 兼容性；提供 verify / download /
   register_local / upgrade / rollback / uninstall / check_dependencies / available；
   卸载当前版本被拒绝，非当前版本先备份到 `Backups/models/<时间戳>/`，
   且只允许操作 `Models/` 目录内文件。
5. **统一任务管理**（`app/core/task_status.py` + `job_scheduler`，§5.6）：
   状态取值（排队中 / 处理中 / 已暂停 / 重试中 / 已完成 / 失败 / 已取消 / 已中断）
   与旧任务状态文件完全兼容，新增英文别名归一化与 `is_active/is_terminal/...` 判定；
   任务队列支持优先级（数值越大越先，同优先级 FIFO，随任务持久化）、
   暂停/恢复排队任务、优先级调整；运行中的任务不做抢占式暂停（明确返回 False 与提示）。
6. **AI 创作工作台与生成式能力边界**（`app/ai/generative.py`、`app/pipeline/shot_plan.py`，§5.3）：
   生成式图片/视频必须由独立 `GenerativeService` 提供；云端 API 服务复用
   `core.image_ai` 的激活与调用，本地生成模型状态明确为“未接入本地推理后端”，
   未配置时返回不可用与中文原因，绝不把传统换脸包装成生成式能力；
   多镜头任务表记录镜头 ID / 起止 / 素材来源 / 目标要求 / 工具 / 状态 / 质量 / 返工次数，
   并与 AI 视频流水线的分段与返工事件同步到 `state["shots"]`。
7. **测试与工程化**（§8）：统一入口 `python -m tools.test_runner --suite all|unit|integration|pipeline|ai|regression`
   （子进程隔离、离屏 Qt、结果区分 通过/失败/错误/未执行、报告写入 `reports/test_results.json`
   与 `reports/test_summary.md`）；静态检查 `python -m tools.static_check`
   （语法、本地导入、重复定义、`shell=True`、明文密钥、硬编码盘符）；
   GitHub Actions CI（版本门禁、静态检查、单元/流水线/AI 测试、报告归档）。
8. **审计与问题修复**（§3、§4、§5）：新增 `docs/audit/` 与 `docs/development/` 文档；
   修复 `installer/uninstaller.py` 中重复定义且会无条件删除 CLSID 的
   `_remove_vcam_registration()`（死代码，安全版本一直生效）；
   修订 `tools/verification/_verify_v601.py` 中 5 项断言漂移（仍为 29 项检查且全部通过）。
9. **版本号**：`APP_VERSION = "6.3.0"`、`packaging/version_*.txt` → `(6, 3, 0, 0)` / `'6.3.0.0'`；
   随包功能说明书同步到 v6.3.0。**本环境未重新构建安装包**，`dist/` 中的安装器仍为 v6.2.5 构建。

---

## 零（历史）、v6.2.5 增量（2026-12-21）

1. **界面与交互**：统一层级色板与 12px 以上可读字号，去掉全局无差别点击弹窗改为显式操作提示；顶栏/侧栏切换真实图标，侧栏 6 个入口使用随包单色 SVG（`app/resources/icons/*.svg` + `theme.nav_icon()`，缺失或缺少 QtSvg 时回退 Unicode 字形）；AI 页 API 按钮显示厂商名（Vidu / Gemini / GPT / 阿里 MaaS）与内联错误；成果内容页改为「缩略图 + 明细」双视图；系统设置拆分为 5 个分类页签（运行与健康 / 模型与 AI / 画质与性能 / 电脑与显示 / 文件与支持），页签挂在同一滚动容器内，切换不重建控件。
2. **拖拽上传（AI / AR）**：新增 `app/ui/common.py::DropCard`（整张卡片可拖入、按扩展名过滤、`dragActive` 虚线高亮）；`FrameCanvas` 拖入时显示「松开即可导入」落点提示；AI 页参考照片卡 / 目标素材卡、来源与目标缩略图、舞台「输入素材」画框都能拖入（非法文件只提示、不改当前值）；AR 页两张卡也支持整卡拖入（画布拖入保留）。
3. **Before / After 滑动对比**：`BeforeAfterCanvas` 按比例适配原图与结果（尺寸不一致不拉伸）、分割线可左右拖动；AI 舞台页签由 4 个增至 5 个（新增「滑动对比」），生成/优化后自动写入原图与结果；AR 滑动对比同时支持图片与视频（取各自首帧，标签自动改为「目标首帧 / 合成首帧」），默认优化增强应用新结果后同步刷新。
4. **安装器与授权**：安装器升级为双栏向导（左侧品牌栏 + 右侧步骤页），移除过期 Ollama 文案，明确「基础分析 AI（Qwen3-VL-2B）与本地生成型大模型按需下载，不随包」；授权窗新增一键粘贴（固定码/动态码）、固定激活码 4 位自动分节（`XXXX-XXXX-XXXX-XXXX-XXXX`）、动态码 30 秒细进度条与剩余秒数。
5. **画质与流畅度（P0/P1）**：修复保护遮罩改用原目标脸图并复用到修复贴回；ArcFace 身份校验统一原始余弦口径（默认阈值 `0.35`）；遮挡分析 ROI 化并去重（1080p 约 **26.2×** 加速）；光照匹配默认皮肤区域统计；新增轻量确定性高频颗粒匹配；修复后 0.35 强度 LAB 颜色回对齐；随包内置 Amazon Root CA 1 根证书。
6. **版本号**：`APP_VERSION = "6.2.5"`、`APP_BUILD_DATE = "2026-12-21"`，`packaging/version_*.txt` → `(6, 2, 5, 0)` / `'6.2.5.0'`；随包功能说明书同步到 v6.2.5。
7. **打包规格**：`packaging/app.spec` / `app_onedir.spec` 的 `hiddenimports` 显式加入 `PySide6.QtSvg`，两份 spec 均收集 `app/resources/icons`；`packaging/build_release.py` 预检必查资源新增 `app/resources/icons/overview.svg`；`tools/verify_bundled_assets` 由 33 项增至 **43** 项。
8. **验证**：新增 `tools/selftest_v625` **40/40**；`tools.selftest_ui_new` 72/72、`selftest_no_scroll` 142/142、`selftest_layout_fit` 181/181、`selftest_ui_layout_v2` 57/57、`_verify_v600` **80/80**、`selftest_v623` 24/24、`selftest_v621` 16/16、`selftest_v61` 17/17、`selftest_api_activation` 31/31、`selftest_cancel` 10/10、`selftest_serial_queue` 通过、`selftest_ai_page` **19/19**、`_verify_ar_manual` **11/11**、`_verify_ai_workbench` **16/16**、`verify_bundled_assets` **43/43**；`_verify_v601` 24/29（5 项既有断言漂移，与本版无关）；`_verify_w3_release` 与冻结主程序冒烟见下方「三、安装包与构建」。
9. **其余不变**：`settings_schema` 仍为 621；随包模型（`Models/` 8 文件）与 v6.2.3 一致；未新增第三方依赖。

---

## 零、v6.2.3 增量（2026-12-21）

1. **新增 YL4API（alibaba / Alibaba MaaS）**：默认 Base URL `https://maas-api.antdigital.com/v1`、鉴权 `Authorization: Bearer <API_KEY>`、验证 `GET {Base}/models`（只读不扣费；404/405 回退 `POST /chat/completions`）、默认模型 `qwen-image`、生成 `POST {Base}/images/generations`；密钥字段 `image_ai_y4_api_key`（DPAPI 密文）。
2. **“API 密钥填进去以后无法激活”根因与修复**：此前只有 YL1API(vidu) / YL2API(gemini) / YL3API(GPT) 三类，Alibaba MaaS 密钥点任一「激活」都会 401/403 → `invalid_key`。现在新增 YL4API，并在 `invalid_key` 等失败提示里固定附带 `KEY_MATCH_HINT`：`YL1API=vidu / YL2API=gemini / YL3API=GPT / YL4API=Alibaba MaaS`（模型中心密钥框下方常驻同一对照表）；同时修掉“密钥验证通过但保存失败时仍显示验证通过”的误读。
3. **7 个选项**：作图 AI 选择列表 6 → 7 个（4 API + 3 本地）；AI 页 4 个 API 按钮改为 2×2 网格（按钮高 24、垂直间距 2），就绪状态标签移入网格第 3 列——卡片最小宽 144px、高 196px（原 214px），1024×640 左栏纵向滚动仍为 0。
4. **旧配置自动补齐**：`migrate_api_type_defaults()` 只补 YL4API 相关条目，不动用户已存的 YL1/YL2/YL3 端点/模型/标记，幂等。
5. **版本号**：`APP_VERSION = "6.2.3"`、`APP_BUILD_DATE = "2026-12-21"`，`packaging/version_*.txt` → `(6, 2, 3, 0)` / `'6.2.3.0'`；随包功能说明书同步到 v6.2.3。
6. **验证**：`tools.selftest_v623` 24/24、`selftest_api_activation` 31/31、`selftest_ui_new` 71/71、`selftest_no_scroll` 142/142、`selftest_layout_fit` 181/181、`selftest_v621` 16/16、`selftest_v61` 17/17、`_verify_v600` 79/80（唯一 FAIL 为既有离屏时序项）、`_verify_w3_release` 5/5（文件版本 6.2.3.0）、冻结主程序 `--shot` exit 0。
7. **其余不变**：`settings_schema` 仍为 621；随包模型（`Models/` 8 文件）与 v6.2.2 一致；未新增第三方依赖。已按 v6.2.3 完成干净重打包（见下方「三、安装包与构建」）。

---

## 零、v6.2.2 增量（2026-12-20）

1. **AR 左栏画布与窗口同宽**：`app/ui/media_view.py` 新增 `CanvasBox(fill=True)` 铺满模式与 `FrameCanvas.set_stage_fill(True)`；AR 自动合成的「身份源照片选择窗口」「目标图片/视频选择窗口」选图后画布放大到与窗口内容区同宽（1440×900 舒适密度下由 96×144 居中缩略图 → 314×237），两张卡平分左栏高度、左栏无滚动条；右侧「最终合成照片窗口」与 AI 自动合成 / 虚拟摄像头页保持原 2:3 舞台画框不变。
2. **版本号同步**：`app/core/paths.py::APP_VERSION = "6.2.2"`；`packaging/version_app.txt` / `version_installer.txt` / `version_uninstaller.txt` 全部更新为 `(6, 2, 2, 0)` / `'6.2.2.0'`；`tools/selftest_v621.py` 版本用例改为与 `APP_VERSION` 动态比对（不再写死版本号）。
3. **随包文档**：`app/resources/功能说明书.html` 版本事实行、新增「v6.2.2 界面微调」条目与页脚均已更新到 v6.2.2。
4. **其余不变**：功能、默认值、`settings_schema=621` 迁移标记、随包模型（`Models/` 固定 8 文件）与 v6.2.1 完全一致；未新增第三方依赖。
5. **回归与产物**：见下方「三、安装包与构建」与「四、本机实测」。

---

## 一、v6.2.1 增强内容（v6.2.2 沿用）

1. **默认值与一次性迁移**：`restore_auto_select=True`（清晰度 <35 且有 CodeFormer 时用 CodeFormer，否则 GFPGAN）、`identity_fallback_enabled=True`（身份疑似丢失默认回退原帧）；旧配置首次加载时迁移并写入 `settings_schema=621`，之后尊重用户手动关闭。
2. **调度器语义修正**：移除会把所有素材判给 CodeFormer 的旧条件；光照匹配按 ΔE 分段（<2 跳过 / 2–6 → 0.75 / 6–20 → 0.85 / ≥20 → 1.0），`illumination_match_strength` 作为全局上限；解析按眼镜/遮挡/边缘/发际线条件触发。
3. **视频流水线接入调度**：视频任务新增 `smart_schedule` 阶段与 `sched_args`，分片、微片返工与断点续跑复用同一调度结果；调度建议修复但方案未要求时自动补修复（不覆盖显式关闭）。
4. **实时链路条件触发**：每 4 帧或场景切换探测一次主脸；眼镜 ≥0.01 / 遮挡分 ≥0.30 / 发际线 ≥0.04 时启用解析，LAB 色差按 ΔE 决定光照强度；`TemporalFuser.scene_threshold` 跟随 `scene_change_threshold`（默认 28.0）。
5. **实时预览与状态栏**：`preview_text()` 新增身份相似度与遮挡跳过计数；主窗口状态栏新增 `live_preview_label`，虚拟摄像头页刷新时同步更新。
6. **修复模型按任务切换**：`ModelManager.run(..., version=)` 支持指定版本推理，`SwapEngine.set_restore_version()` 按任务覆盖 CodeFormer/GFPGAN，不改变 `versions.json` 全局 active；CodeFormer 可用性检查优先扫描模型管理器版本表。
7. **性能与资源**：ORT 自动线程按物理核数设置（上限 6，本机 4 核 → 4）；`JobScheduler._finish()` 在低内存（< max(1 GB, vram_reserve×2)）时自动 `release_sessions()`。
8. **设置页补齐**：自动选择修复模型、实时人脸解析、自动 AI 超分、优先 Real-ESRGAN、多块并行、设备自适应像素增强、光照强度上限、实时像素增强、实时最长边、AI 超分倍率、固定全图间隔、人像分割后端；Pixel Boost 提示明确“不是 AI 超分”。
9. **干净打包与版本门禁**：`build_release.py::verify_versions()` 构建前强制校验 `APP_VERSION` 与三个 Windows 版本资源；主程序只携带 `assets/demo/`，不把回归素材与文档截图打进安装包。
10. **AR 自动合成左栏画布一致化**（v6.2.1 补丁）：`CanvasBox` 新增 `fill=True` 铺满模式、`FrameCanvas` 新增 `set_stage_fill(True)`；「身份源照片选择窗口」「目标图片/视频选择窗口」选图后的画布放大到与窗口内容区同宽（1440×900 / comfort 下由 96×144 居中缩略图 → 314×237），两张卡平分左栏高度、左栏无滚动；右侧「最终合成照片窗口」与 AI / 摄像头页保持原 2:3 舞台画框不变。

## 二、关键改动模块

| 模块 | 改动 |
|---|---|
| 新增记录/测试 | `tools/selftest_v621.py`、`tools/make_test_assets.py`、`assets/testset/`、`docs/v6/v6.2.1_optimization_record.md`、`docs/v6/v6.2.2_optimization_record.md`（v6.2.2 增量） |
| `app/core/settings.py` | v6.2.1 默认值、`settings_schema=621`、`migrate_v621_defaults()` |
| `app/core/hardware.py` / `model_manager.py` | 物理核数检测、ORT 线程上限 6、`ModelManager.run(version=)`、CodeFormer 版本表检测 |
| `app/core/scheduler.py` / `illumination_match.py` | 修复模型选择语义、ΔE 分段、解析条件、光照强度全局上限 |
| `app/core/swap.py` | `set_restore_version()`、`set_identity_guard(..., fallback=True)`、按任务版本覆盖 |
| `app/core/realtime.py` / `job_scheduler.py` | 实时条件触发、`scene_threshold`、预览文本、低内存会话释放 |
| `app/ai/assistant.py` | 视频调度、`sched_args`、按任务修复模型覆盖、CodeFormer 检测、图片重试参数 |
| `app/ui/pages_extra.py` / `main_window.py` / `camera_page.py` | 设置控件补齐、应用时同步实时参数、状态栏实时预览 |
| `app/ui/media_view.py` / `ar_page.py` | （v6.2.1 补丁）`CanvasBox(fill=True)` 铺满模式、`FrameCanvas.set_stage_fill()`；AR 左栏两个选择窗口画布与窗口同宽、两卡平分左栏高度，`apply_density` 改设画布最小高度 |
| `packaging/build_release.py` / `app.spec` / `app_onedir.spec` / `version_*.txt` | 版本门禁、打包范围收敛、6.2.1.0 版本资源 |
| 其他 | `app/core/paths.py`（6.2.1）、`app/core/image_ai.py`（User-Agent 跟随版本）、`Settings/app.json`、文档同步与旧文档归档 |

## 三、安装包与构建

| 项 | 值 |
|---|---|
| 安装包 | `dist/夜灵 AI Face Studio 安装程序.exe` |
| 构建时间 | 2026-12-21 06:01:55（v6.2.5 干净构建，05:53:19 起用时约 8m38s） |
| 体积 / SHA256 | **1,190,952,553 字节（1135.8 MB）** / `b716da7aa267191e9346993bd044c15c417af20f9179d108f5fc59b0806556f9`（与 `dist/SHA256.txt` 一致） |
| 构建命令 | `.venv\Scripts\python.exe packaging\build_release.py`（onefile，干净构建；构建前已清理 Cache/Outputs/Backups/*.bak/__pycache__） |
| 构建门禁 | `verify_versions()` 版本一致（6.2.5 / 6.2.5.0）；`verify_bundled_assets` **43/43**（含 `AmazonRootCA1.pem`、6 个导航 SVG、`PySide6.QtSvg` 与 spec 收集检查）；W3 **5/5 PASS**（主程序归档 **321** 项含 `AmazonRootCA1.pem` + `Qt6Svg` + 6 个导航 SVG / 安装器归档 969 项 / payload/Models 8 文件）；冻结主程序 `--shot` exit 0（12.1 s、800×736、19,463 B） |
| 主程序 / 卸载器 | 主程序 167,574,535 B / 卸载器 10,922,130 B（均 6.2.5.0） |
| 上一版 | v6.2.3（02:47:54 构建，1,190,864,906 B / `9a265a05…`）已被本包取代并备份在 `C:\HCSP_dist_backup_20261221_v623\`；更早的 v6.2.3 首版（`a9143299…`）、v6.2.2（`a5ddb4d0…`，`C:\HCSP_dist_backup_20261221_v622\`）、v6.2.1（`33a5dc13…`）与 v6.1.0（`0fd32809…`）同样已被取代 |

## 四、本机实测（Windows 10 x64 / 4 核 8 GB / CPU-only）

| 验证 | 结果 |
|---|---|
| `compileall -q app tools installer packaging` | exit 0 |
| `tools.selftest_v625`（新增） | **40/40**（版本与说明书、6 个 SVG 图标与 `theme.nav_icon`、安装器双栏与文案、授权窗粘贴/自动分节/30 秒进度条、设置页 5 页签、AI/AR 整卡与画框拖入、AI/AR 滑动对比） |
| `tools.selftest_ui_new` | **72/72** |
| `tools.selftest_no_scroll` / `selftest_layout_fit` / `selftest_ui_layout_v2` | **142/142** / **181/181** / **57/57** |
| `tools.verification._verify_v600` | **80/80**（v6.2.0 遗留的 `ai 不横向裁切（1120×720）` 随引擎胶囊可收缩修复） |
| `tools.verification._verify_v601` | 24/29（5 项为 v6.2.1/v6.2.2 之后的既有断言漂移，与本版无关） |
| `tools.selftest_v623` / `selftest_v621` / `selftest_v61` | 24/24 / 16/16 / 17/17 |
| `tools.selftest_api_activation` / `selftest_cancel` / `selftest_serial_queue` | 31/31 / 10/10 / 通过（`ok: true`，无并发重叠） |
| `tools.selftest_degradation` / `selftest_realtime_tracking` / `selftest_gfpgan_gate` / `selftest_identity` | 12/12 / 12/12 / 4/4 / 7/7 |
| `tools.selftest_ai_page` | **19/19**（真实图片流水线质量 `pass`，相似度 0.865） |
| `tools.verification._verify_ar_manual` | **11/11**（图片合成 + 默认优化增强 + 滑动对比） |
| `tools.verification._verify_ai_workbench` | **16/16**（空载复跑；结果摘要断言改读 `ElidedLabel.full_text()`） |
| `tools.verify_bundled_assets` | **43/43**（含 6 个导航 SVG、`PySide6.QtSvg` 与 app.spec / app_onedir.spec 收集检查） |
| `packaging/build_release.py --preflight-only` | 版本一致 6.2.5 / 6.2.5.0；模型 8 个、ffmpeg、虚拟摄像头、内置文档与导航图标均就绪 |
| `tools.verification._verify_w3_release` | **5/5 PASS**（6.2.5.0 / 主程序归档 **321** 项含 `Qt6Svg` 与 6 个导航 SVG / 安装器 969 项 / payload/Models 8 文件；无 ollama/.gguf/blobs） |
| 冻结主程序冒烟 | 从安装器归档提取 `payload/夜灵 AI Face Studio.exe`（167,574,535 B），隔离 `HCSP_HOME` 下 `HCSP_ALLOW_UNLICENSED_SHOT=1 --shot` exit 0（12.1 s），出图 800×736、19,463 B |
| 环境说明 | 本机 8 GB 内存同开 IDE 时可用 <1 GB：真实流水线套件需空载运行（`_verify_ai_workbench` / `_verify_ar_manual` / `selftest_ai_page` 空载均通过），不涉及代码降级 |

## 五、升级与兼容

1. 旧 `Settings/app.json` 首次加载自动迁移一次并写入 `settings_schema=621`；之后若手动关闭自动修复或身份回退，不会被再次覆盖；
2. 项目文件、历史输出、随包模型与 v6.1.0 / v6.0.x / v5.2.2 兼容；
3. 可选画质模型（MediaPipe / BiSeNet / SAM 2 / Real-ESRGAN / CodeFormer）仍**不随包、不自动下载**，缺失时按既有降级路径运行；
4. v6.2.1 不新增随包模型，安装包 payload/Models 仍为固定 8 文件；主程序不再携带 `assets/testset/` 与 `assets/screenshots/`；
5. v6.2.2 相对 v6.2.1 无配置键、项目文件或输出格式变化，可直接覆盖安装；`Settings/app.json` 仍为 `settings_schema=621`。
6. v6.2.3 只新增 `image_ai_y4_api_key` 与 4 个字典的 `YL4API` 条目（由 `migrate_api_type_defaults()` 在加载时幂等补齐，不覆盖用户已存值），项目文件、输出格式与随包模型不变，可直接覆盖安装。
7. v6.2.5 无新增配置键、无 `settings_schema` 变化（仍 621），项目文件、输出格式、随包模型（`Models/` 8 文件）与 v6.2.3 完全一致，可直接覆盖安装；主程序新增随包 `app/resources/icons/*.svg` 与 `PySide6.QtSvg`（约 +87.6 KB 安装包体积）。

## 六、已知边界

1. 本机无 CodeFormer / Real-ESRGAN / SAM 2 / MediaPipe / BiSeNet 权重，相关分支通过调度器/覆盖/回退路径验证，未做真实模型推理；
2. 本机无可用物理摄像头，实时链路仅验证条件触发、预览文本与 UI 同步；
3. `llama-cpp-python`、本地 YL 模型扩散推理、API 作图 AI 实网与 GPU 后端仍受外部条件限制；
4. 安装包未代码签名；干净虚拟机、安装器 GUI 全流程与法务审批待完成；
5. 8 GB 内存机器同开 IDE 时可用内存常低于 1 GB，真实图片/视频流水线套件需空载运行（否则会被资源准入拖慢或让质量判定落到 `retry`）；`_verify_v601` 的 5 项既有断言漂移（参考照盒子 120×180、AR source/target 画布 2:3、窄屏右栏并入左栏、三栏阈值 1020）本版未修。

---

# 历史版本：v6.1.0 发布说明

**发布日期**：2026-12-20  
**版本号**：v6.1.0（文件版本 6.1.0.0）  
**前序版本**：v6.0.1（本文件末尾保留其发布说明）  
**升级依据**：`docs/archive/v6.1_project_update_optimization_plan.md`；落地记录见 [../archive/v6/v6.1_optimization_record.md](../archive/v6/v6.1_optimization_record.md)

---

## 一、这个版本增强了什么

1. **人脸解析遮罩**（`app/core/face_parsing.py`）：BiSeNet 19 类解析 + 启发式分区兜底；离线换脸默认启用，保护头发/眼镜区域；保护占比 >55% 自动放弃保护避免整脸不融合。
2. **LAB 颜色与光照匹配**（`app/core/illumination_match.py`）：LAB 空间肤色/亮度匹配，阴影区与亮部分区连续加权协调，色度 90% 匹配；异常回退旧 RGB 匹配。
3. **关键点与姿态分析**（`app/core/landmarker.py`）：优先 MediaPipe（478 点三维关键点 + 52 表情系数），缺失时五点几何估计偏航/俯仰/滚转；侧脸会在质量报告中体现。
4. **多维度质量报告**（`app/core/quality_assessment.py`）：8 维评分（身份/结构/姿态/边缘/遮挡/清晰度/颜色/修复失真）+ A/B/C/D 等级 + pass/retry/fail + 缺陷与中文改进建议；五阶段报告（输入 → 人脸区域 → 合成引擎 → 自然融合 → 最终质检）。
5. **智能工具调度**（`app/core/scheduler.py`）：按素材条件触发解析/光照匹配/修复/超分/SAM 2/模型对比；实时模式只启用轻量模块；每项带原因、强度与回退说明；Pixel Boost 与 Real-ESRGAN 严格区分。
6. **可选超分与分割**：`app/core/upscaler.py`（Real-ESRGAN ONNX，缺失回退 Lanczos 并明确标注非 AI）、`app/core/sam2_segmenter.py`（SAM 2 ONNX，缺失回退 GrabCut/椭圆）。
7. **修复强度缺陷修复**：`restore=True` 且 `restore_strength=0` 时不再静默失效，按 `swap_restore_strength` 或 0.6 执行；调度器按清晰度给 0.45~0.75 适度强度并跳过已清晰素材。
8. **多脸边缘诊断修复**：`evaluate_quality` 按“改动最大的脸”计算边缘/接缝指标，硬贴任意一张脸都能识别。
9. **实时跟踪状态机**（`faces.py`）：`init/tracking/holding/lost/recovered`，短暂丢失保持（默认 6 帧，held 人脸不参与贴图）、画面无人脸时每 4 帧强制重检恢复。
10. **实时质量预览**（`realtime.py` + 摄像头页）：显示检测数/保持数/跟踪状态/质量分/姿态/当前模型/FPS/延迟。
11. **设置页新增开关**：人脸解析遮罩 / LAB 颜色与光照匹配 / 智能工具调度 / 多维度质量报告。

## 二、关键改动模块

| 模块 | 改动 |
|---|---|
| 新增 | `app/core/landmarker.py`、`face_parsing.py`、`illumination_match.py`、`quality_assessment.py`、`scheduler.py`、`upscaler.py`、`sam2_segmenter.py`、`tools/selftest_v61.py`、`../archive/v6/v6.1_optimization_record.md` |
| `app/core/swap.py` | 解析保护遮罩、LAB 光照匹配、姿态分析写入 `last_swap_info`、修复强度默认值修复、兼容旧 `_swap_one` 替身 |
| `app/engines/registry.py` | 多维质量报告字段、多脸边缘诊断、SAM 2 背景分割、LAB 融合 |
| `app/ai/assistant.py` | `smart_schedule` / `upscale` / `quality_report` 阶段；报告 JSON/Markdown 增加详细质量报告、调度计划、超分说明 |
| `app/pipeline/ledger.py` | `module / ok_with_quality / fallback / set_meta`；`fallback` 保持 `status=ok` + `degraded=True` |
| `app/core/faces.py` / `realtime.py` / `ui/camera_page.py` | 跟踪状态机、held 不贴图、实时质量预览 |
| `app/core/settings.py` | 新增 18 个 v6.1 配置键 |
| `app/core/paths.py` / `packaging/version_*.txt` | 6.1.0 / `(6, 1, 0, 0)` |
| `app/resources/功能说明书.html` | 更新为 v6.1.0 功能说明 |
| 文档 | README、发布说明、打包与发布、使用说明、前后端接口文档、进度与差距评估、里程碑 M48、性能与画质基线 §13、手动验证清单 §19、内置化与离线交付、本地模型预设与安装 §五、界面布局优化 §十一、回滚步骤、新机器验收、第三方与模型声明、隐私说明等 |

## 三、安装包与构建

| 项 | 值 |
|---|---|
| 安装包 | `dist/夜灵 AI Face Studio 安装程序.exe` |
| 构建时间 | 2026-12-20 17:49:34 |
| 体积 / SHA256 | 1,191,436,718 字节（1136.2 MB）/ `0fd328092b4eaa8a6d35d7e0319c5580b65952ab3d1b25e5d3dcdcb9c0c73781`（与 `dist/SHA256.txt` 一致） |
| 构建命令 | `.venv\Scripts\python.exe packaging\build_release.py`（onefile） |
| 构建日志 | `Cache/v61/build_v61.log` |

## 四、本机实测（Windows 10 x64 / 4 核 8 GB / CPU-only）

| 验证 | 结果 |
|---|---|
| `compileall -q app tools installer packaging` | exit 0 |
| `tools.selftest_v61` | **17/17**（关键点/解析/光照匹配/质量报告/调度/超分与分割降级/台账/换脸链路/修复强度/质评报告/跟踪状态机/实时预览） |
| `tools.selftest_perf_p0` | 通过（ROI 贴回等价等） |
| `tools.selftest_degradation` | **12/12** |
| `tools.selftest_quality` | **5/5** |
| `tools.selftest_realtime_tracking` | **12/12** |
| `tools.selftest_pipeline` | 通过（流水线/定向返工/硬贴识别/视频台账） |
| `tools.verification._verify_v601` | **28/28** |
| `tools.selftest_ui_new` / `selftest_policy` / `selftest_swap` / `selftest_gfpgan_gate` / `selftest_identity` / `selftest_occlusion_gate` | 通过 |
| `tools.selftest_api_activation` / `selftest_ai_presets` / `selftest_ai_page` / `selftest_layout_fit` / `_verify_ar_manual` / `_verify_v600` | 24/24、15/15、19/19、181/181、11/11、80/80 全部通过；布局自检发现并修复两处文字裁切（`PreviewArea.scene_label` / 设置页本地模型标签） |
| `tools.verification._verify_w3_release` | **5/5**（体积 1,191,436,718 B、SHA256 一致、文件版本 6.1.0.0、主程序归档 318 项、安装器归档 969 项、payload/Models 8 文件） |
| 冻结主程序冒烟 | 从安装器归档提取主程序，`HCSP_ALLOW_UNLICENSED_SHOT=1 --shot` 退出码 0，出图 101,314 B（`Cache/v61/frozen_shot.png`） |

## 五、升级与兼容

1. 项目文件、历史输出、随包模型与 v6.0.x / v5.2.2 兼容；
2. 新增设置键均有默认值，旧 `Settings/app.json` 可直接加载；
3. 实时模式默认关闭人脸解析、修复、超分、模型对比与 SAM 2，保证帧率；
4. 可选画质模型（MediaPipe / BiSeNet / SAM 2 / Real-ESRGAN / CodeFormer）**不随包、不自动下载**，缺失时使用明确降级路径；
5. 报告新增“详细质量报告”“智能调度”章节；原有报告字段保持兼容。

## 六、已知边界

1. 本机未安装 `mediapipe`、未放置 BiSeNet/SAM 2/Real-ESRGAN/CodeFormer 权重，相关 AI 路径未实机推理，仅验证了降级路径与接口契约；
2. 启发式眼镜保护只识别明显深色墨镜，普通细框眼镜需要 BiSeNet；
3. `llama-cpp-python` 本机未安装；本地 YL 模型扩散推理需外部运行时；API 作图 AI 实网需用户密钥；
4. CUDA / TensorRT / DML 仍 BLOCKED；安装包未代码签名；干净虚拟机与安装器 GUI 全流程待真机复验。

---

# 历史版本：v6.0.1 发布说明

**发布日期**：2026-12-20  
**版本号**：v6.0.1（文件版本 6.0.1.0）  
**前序版本**：v6.0.0（需求基线 [../archive/v6/v6.0.0_final_state.md](../archive/v6/v6.0.0_final_state.md)，v6.0.1 修订见同文件 §13）

---

## 一、这个版本修了什么（4 项实测反馈）

1. **AR 自动合成增加「确认合成」**：选好身份源照片与目标素材后只自动识别人物，**必须点击底部「确认合成」**才开始合成
   （不再选完就自动执行）；合成完成后仍默认执行优化增强；进度/耗时卡移到画面下方；
2. **预览窗口统一为 720×1080（2:3）画布**：所有“选图后显示照片”的控件本身即为 2:3 画布
   （AI 参考照片 / 目标首帧 / 最终效果、AR 源 / 目标 / 结果、摄像头、素材卡片、对比视图），图片完整显示不裁切；
3. **API 密钥必须真实验证通过才激活**：按三家官方部署文档校验真实密钥，失败不保存、不激活；后台线程验证不卡界面；
   支持自定义 Base URL / 模型 / 代理；失败给出 HTTP 码、服务端原因与中文建议；
4. **AI 页布局三栏化**：宽屏为「输入 | 2:3 画布 | 做图 AI + 方案反馈」，窄屏右栏并入左栏；卡片标题/副标题上下排、
   页边距收紧，长句不再把左栏撑宽。

## 二、关键改动

| 模块 | 改动 |
|---|---|
| `app/core/image_ai.py` | 官方端点与鉴权：Vidu `https://api.vidu.com/ent/v2` + `Authorization: Token` + `GET /subjects`；Gemini `x-goog-api-key` + `GET /models`；GPT `Bearer` + `GET /models`（404 回退 `/chat/completions`）；新增 `probe_api` / `save_verified_key` / `set_api_endpoint` / `reset_api_endpoint`；`activate_api` 先验证再保存；`is_api_activated` = 有密钥 + 已验证；`generate_api` 按 provider 分派（Vidu 异步任务 / Gemini generateContent / GPT images） |
| `app/ui/api_activation.py`（新增） | `ApiActivateWorker`（QThread）、`ApiActivateDialog`（进度/取消）、`run_api_activation()`、`ApiEndpointDialog`（Base URL / 模型 / 代理 / 恢复默认） |
| `app/ui/ai_page.py` | 三栏（`right_body` + `StudioShell(right=...)`）；`api_base_edit` / `api_model_edit` / `接口设置…`；`_activate_api_key` 后台验证；`_apply_three_col()` |
| `app/ui/ar_page.py` | 「确认合成」按钮 + `_update_run_state()` 状态机；删除 `_maybe_auto_run`；`set_source/set_target`；`out_card` 移入舞台 footer |
| `app/ui/media_view.py` | 新增 `CanvasBox`（2:3 画布容器）；PreviewArea 标签页统一包裹；CompareCanvas 两侧 2:3 |
| `app/ui/studio.py` | `StudioShell` 支持右栏（`right` / `right_scroll` / `right_lay` / `three_col`） |
| `app/ui/layout_tokens.py` | `STUDIO_RIGHT_W=330`、`STUDIO_RIGHT_MIN_W=300`、`STUDIO_THREE_COL_W=1020`；页边距 16/12 |
| `app/ui/common.py` | `Card` 标题/副标题上下排；`label(wrap=True)` 不参与最小宽度；卡片缩略图 120×180 / 84×126 |
| `app/core/settings.py` | 新增 `image_ai_api_verified`、`image_ai_api_base_url`、`image_ai_api_model`、`image_ai_proxy`、`image_ai_use_system_proxy` |
| `app/core/paths.py` / `packaging/version_*.txt` | 6.0.1 / `(6, 0, 1, 0)` |
| 测试 | 新增 `tools/selftest_api_activation.py`、`tools/verification/_verify_v601.py`；更新 `_verify_ar_manual.py`、`_verify_v600.py`、`selftest_ui_new.py` |
| 文档 | `功能说明书.html`、`../archive/v6/v6.0.0_final_state.md` §13、`docs/使用说明.md`、`docs/本地模型预设与安装.md`、`docs/前后端接口文档.md` §7.4、`docs/界面布局优化.md` §十、`隐私说明.md`、`第三方与模型声明.md`、README / 本文件 / 打包与发布 / 里程碑 M47 / 进度评估 §6.10 |

## 三、安装包与构建

| 项 | 值 |
|---|---|
| 安装包 | `dist/夜灵 AI Face Studio 安装程序.exe` |
| 构建时间 | 2026-12-20 15:12:01 |
| 体积 | 1,191,340,929 字节（1136.2 MB） |
| SHA256 | `05b96ebde973db34c1aadf3caab403b8feca2ff1d608b0e77365aabeed858449` |
| `dist/SHA256.txt` | `05b96ebde973db34c1aadf3caab403b8feca2ff1d608b0e77365aabeed858449  夜灵 AI Face Studio 安装程序.exe` |
| 构建命令 | `.venv\Scripts\python.exe packaging\build_release.py`（onefile） |
| 构建日志 | `Cache/v601/build_v601.log` |

## 四、本机实测（Windows 10 x64 / 4 核 8 GB / CPU-only）

| 验证 | 结果 |
|---|---|
| `compileall` | exit 0 |
| `tools/verification/_verify_v601.py` | **28/28**（AR 不自动合成 + 确认按钮可用、2:3 画布比例、三栏/窄屏切换、官方端点与鉴权、无密钥不算激活） |
| `tools/selftest_api_activation.py` | **24/24**（mock 三家接口：200/401/403/400-API_KEY_INVALID、GPT 404 回退 chat、模型名不存在、网络失败、端点校验、恢复默认、回环直连、失败不落盘、三家生成） |
| `tools/verification/_verify_v600.py` | **80/80** |
| `tools/selftest_ui_new.py` | **71/71** |
| `tools/verification/_verify_ar_manual.py` | **11/11**（选素材后不自动合成 → 点击确认 → 5/5 人脸 → 默认优化增强） |
| `tools/selftest_ai_page.py` | **19/19**（质量 pass，相似度 0.886） |
| `tools/selftest_ai_presets.py` | **15/15** |
| 截图 | `Cache/v601/shots/ai2.png`（三栏 + 2:3 画布）、`ar.png`（确认合成）、`settings.png` |

## 五、升级与兼容

1. 设置兼容 v6.0.0：新增字段有默认值；旧 `image_ai_api_activated` 仍被读取（v6.0.0 也是验证通过才置真），
   但**建议在 v6.0.1 中重新点一次「激活」**以获得 `image_ai_api_verified` 标记与可自定义端点；
2. API 默认端点与鉴权按官方文档修正（v6.0.0 的 Vidu 默认 `https://api.vidu.cn/v1` + Bearer + `/models` 是错的，
   这是“密钥正确却无法激活”的主因）；已有自定义设置的机器可在「接口设置 → 恢复官方默认」；
3. AR 行为变化：不再选完素材自动合成，需点「确认合成」；旧脚本调用 `run_manual()` 仍可用（等价 `run_auto()`）；
4. 项目文件、随包模型、输出目录兼容 v6.0.0 / v5.2.2。

## 六、已知边界

1. **API 实网**：本机无生产密钥；真实验证路径已用本地 mock 按官方响应结构覆盖（401/403/400-invalid/200/404 回退），
   真实密钥请以实际服务商响应为准；Vidu Base 国内可用 `https://api.vidu.cn/ent/v2`（可在「接口设置」修改）；
2. **llama-cpp-python** 本机未安装，基础分析 AI 仍走失败降级（规则方案）；
3. **本地 YL 模型扩散推理** 需外部运行时（未随包）；
4. CUDA / TensorRT / DML 仍 BLOCKED；安装包未代码签名。
