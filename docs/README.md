# HCSP 文档索引（docs/README.md）

> 版本：v8.0 基线。产品版本以 `app/core/paths.py` 的 `APP_VERSION` 为准。
> 根目录权威文档：`README.md`、`PRODUCT_OVERVIEW.md`、`SYSTEM_ARCHITECTURE.md`、`发布说明.md`、`EULA.md`。
> 本目录只放按职责分类的子目录文档；新文档必须在此索引登记，未登记视为孤儿文档。
> 归档区（`archive/`）的链接不保证可用，以文件名为准；不为修归档链接改动历史内容。

---

## 一、根目录三份权威文档

| 文档 | 回答什么问题 |
|---|---|
| [`../README.md`](../README.md) | 这是什么、能干什么、怎么跑起来、东西在哪（项目总入口） |
| [`../PRODUCT_OVERVIEW.md`](../PRODUCT_OVERVIEW.md) | 最终产品目标、用户流程、六个入口、基础 vs 增强 AI、验收标准（需求权威来源） |
| [`../SYSTEM_ARCHITECTURE.md`](../SYSTEM_ARCHITECTURE.md) | 七大核心系统、模块职责、系统边界、数据流、接口契约、管理端与用户端隔离 |
| [`../发布说明.md`](../发布说明.md) | 当前版本的增量、构建与验证结果、升级兼容与已知边界 |
| [`../EULA.md`](../EULA.md) | 最终用户许可协议 |

## 二、产品（docs/product/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `product/PRODUCT_REQUIREMENTS.md` | 产品需求说明书（迁移自根 `最终落地声明.md`） | 已迁移 |
| `product/USER_EXPERIENCE.md` | 用户体验与六个入口 | 待建立 |
| `product/USER_WORKSPACE.md` | 用户工作台操作说明 | 已有 `docs/user/使用说明.md`，可迁移 |
| `product/ADMIN_CONSOLE.md` | 管理员配置与发布中心 | 待建立 |
| `product/FEATURE_MATRIX.md` | 功能特性矩阵 | 待建立 |
| `product/ACCEPTANCE_CRITERIA.md` | 最终产品验收标准 | 已有 `docs/ACCEPTANCE.md`，可迁移 |

## 三、架构（docs/architecture/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `architecture/SYSTEM_ARCHITECTURE.md` | 系统整体架构、七大系统职责 | 已有根 `SYSTEM_ARCHITECTURE.md`，可同步 |
| `architecture/MODULE_ARCHITECTURE.md` | 模块架构 | 已有 `docs/development/MODULE_REFACTORING_PLAN.md`，可迁移 |
| `architecture/DIRECTORY_STRUCTURE.md` | 目标目录结构与迁移映射 | **已建立**（阶段 D） |
| `architecture/DATA_FLOW.md` | 主要数据流 | 已含在 `SYSTEM_ARCHITECTURE.md` §4 |
| `architecture/DEPENDENCY_GRAPH.md` | 模块依赖图 | 待建立 |
| `architecture/ADMIN_USER_ISOLATION.md` | 管理端与用户端隔离 | 已含在 `SYSTEM_ARCHITECTURE.md` §3 |
| `architecture/DOCUMENT_INVENTORY.md` | 文档盘点表 | **已建立**（阶段 A） |
| `architecture/DOCUMENT_CONFLICTS.md` | 文档冲突清单 | **已建立**（阶段 A） |
| `architecture/ARCHITECTURE_DECISIONS.md` | 架构决策记录 | 待建立 |
| `architecture/HCSP_源码对照与执行方案.md` | 说明书目标 → 源码事实对照矩阵 | 历史，保留 |
| `architecture/界面布局优化.md` | 窗口/排版/设计令牌 | 历史，保留 |

## 四、AI（docs/ai/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `ai/AI_SYSTEM_OVERVIEW.md` | AI 系统总览 | 待建立 |
| `ai/ANALYSIS_AI.md` | 分析 AI：素材理解、人物分析、计划制定、质量检查 | 待建立 |
| `ai/GENERATION_AI.md` | 生成 AI：内容生成任务 | 待建立 |
| `ai/AI_AGENT.md` | AI Agent | 已有 `app/ai/agent.py`，可建立 |
| `ai/TASK_PLANNER.md` | 任务规划器 | 已有 `app/ai/planner.py`，可建立 |
| `ai/TOOLCALL_SYSTEM.md` | 工具调用系统 | 已有 `app/ai/toolcall.py`，可建立 |
| `ai/MODEL_ROUTER.md` | 模型路由（分析 AI / 生成 AI） | 待建立 |
| `ai/TOOL_REGISTRY.md` | 工具注册表 | 已有 `docs/TOOL_REGISTRY.md`，可迁移 |
| `ai/AI_POLICY.md` | AI 策略（白名单、参数校验、返工策略） | 已有 `app/ai/policy.py`，可建立 |

## 五、引擎（docs/engines/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `engines/ENGINE_OVERVIEW.md` | 引擎总览 | 待建立 |
| `engines/IMAGE_ENGINE.md` | 图片处理引擎 | 待建立 |
| `engines/VIDEO_ENGINE.md` | 视频处理引擎 | 待建立 |
| `engines/AR_ENGINE.md` | AR 合成引擎 | 待建立 |
| `engines/FACE_PROCESSING.md` | 人脸处理 | 待建立 |
| `engines/SEGMENTATION_AND_OCCLUSION.md` | 分割与遮挡 | 待建立 |
| `engines/FUSION_AND_ILLUMINATION.md` | 融合与光照 | 待建立 |
| `engines/RESTORATION_AND_UPSCALING.md` | 细节恢复与超分 | 待建立 |
| `engines/TRACKING_AND_TEMPORAL_STABILITY.md` | 跟踪与时序稳定 | 待建立 |
| `engines/VIRTUAL_CAMERA.md` | 虚拟摄像头 | 待建立 |
| `engines/TOOL_REGISTRY.md` | 工具注册表（与 ai/TOOL_REGISTRY.md 对应） | 已有 `docs/TOOL_REGISTRY.md` |

## 六、模型（docs/models/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `models/MODEL_MANAGEMENT.md` | 模型管理 | 已有 `docs/MODEL_MANAGEMENT.md`，可迁移 |
| `models/MODEL_CATALOG.md` | 模型目录 | 待建立 |
| `models/LOCAL_MODEL_DEPLOYMENT.md` | 本地模型部署 | 已有 `docs/user/本地模型预设与安装.md`，可迁移 |
| `models/API_PROVIDER_CONFIGURATION.md` | API 提供商配置 | 已有 `docs/API_CONFIGURATION.md`，可迁移 |
| `models/MODEL_COMPATIBILITY.md` | 模型兼容性 | 待建立 |
| `models/MODEL_RESOURCE_POLICY.md` | 模型资源策略 | 待建立 |

## 七、运行时（docs/runtime/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `runtime/DEVICE_DETECTION.md` | 设备检测 | 已有 `app/core/envcheck.py`、`app/core/hardware.py`，可建立 |
| `runtime/ENVIRONMENT_INITIALIZATION.md` | 环境初始化 | 已有 `docs/deployment/FIRST_START_INITIALIZATION.md`，可迁移 |
| `runtime/CAPABILITY_DETECTION.md` | 能力检测 | 待建立 |
| `runtime/TASK_EXECUTION.md` | 任务执行 | 已有 `docs/EXECUTION_FLOW.md`，可迁移 |
| `runtime/TASK_RECOVERY.md` | 任务恢复 | 已有 `app/ai/replanner.py`，可建立 |
| `runtime/LOGGING_AND_MONITORING.md` | 日志与监控 | 已有 `docs/TROUBLESHOOTING.md`，可迁移 |
| `runtime/PROJECT_AND_OUTPUTS.md` | 项目与输出 | 已有 `app/core/project.py`、`app/application/artifact_service.py`，可建立 |

## 八、质量（docs/quality/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `quality/QUALITY_SYSTEM.md` | 质量系统总览 | 已有 `app/core/quality_assessment.py`、`app/pipeline/quality_loop.py`，可建立 |
| `quality/IMAGE_QUALITY.md` | 图片质量 | 待建立 |
| `quality/VIDEO_QUALITY.md` | 视频质量 | 待建立 |
| `quality/IDENTITY_CONSISTENCY.md` | 身份一致性 | 待建立 |
| `quality/TEMPORAL_QUALITY.md` | 时序质量 | 待建立 |
| `quality/QUALITY_RETRY_POLICY.md` | 返工策略 | 已有 `app/ai/replanner.py`，可建立 |
| `quality/ACCEPTANCE_TESTS.md` | 验收测试 | 已有 `docs/ACCEPTANCE.md`，可迁移 |

### 附、性能与画质专项（docs/performance/）

| 文档 | 用途 | 状态 |
|---|---|---|
| [`performance/画质专项执行清单.md`](performance/画质专项执行清单.md) | 画质专项总计划：A–H 任务卡、测量合同、批次依赖、第 13 章执行记录 | **现行**（批次 0 已执行，见 OP-0051） |
| [`performance/画质开关参数表.md`](performance/画质开关参数表.md) | 24 个 `qo_*` 开关的默认值/生效点/配置方法/回滚 | **现行** |
| `performance/*.json` | 历史性能与画质基线数据（`realtime_fps`、`gfpgan_gate`、`baseline_ort` 等） | 历史数据，勿当现行结论 |

## 九、管理端（docs/admin/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `admin/ADMIN_SYSTEM.md` | 管理端系统总览 | 待建立 |
| `admin/PRODUCT_PROFILES.md` | 产品配置文件 | 待建立 |
| `admin/TOOL_GROUP_CONFIGURATION.md` | 工具组配置 | 待建立 |
| `admin/LICENSE_MANAGEMENT.md` | 授权管理 | 已有 `docs/user/安装与授权.md`，可迁移 |
| `admin/RELEASE_CONFIGURATION.md` | 发布配置 | 已有 `docs/release/RELEASE_NOTES.md`，可迁移 |

## 十、部署（docs/deployment/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `deployment/WINDOWS_ENVIRONMENT.md` | Windows 环境 | 已有 `docs/WINDOWS_DEPLOYMENT.md`，可迁移 |
| `deployment/DEVELOPMENT_SETUP.md` | 开发环境搭建 | **已建立**（阶段 E） |
| `deployment/USER_INSTALLATION.md` | 用户安装 | **已建立**（阶段 E） |
| `deployment/FIRST_START_INITIALIZATION.md` | 首次启动初始化 | **已建立**（阶段 E） |
| `deployment/MODEL_INSTALLATION.md` | 模型安装 | 待建立 |
| `deployment/OFFLINE_DEPLOYMENT.md` | 离线部署 | 待建立 |
| `deployment/PACKAGING.md` | 打包 | 已有 `docs/deployment/打包与发布.md`，可迁移 |
| `deployment/RELEASE_VALIDATION.md` | 发布验证 | 已有 `docs/deployment/CLEAN_MACHINE_ACCEPTANCE.md`，可迁移 |

## 十一、测试（docs/testing/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `testing/TEST_STRATEGY.md` | 测试策略 | 已有 `docs/development/TESTING_STRATEGY.md`，可迁移 |
| `testing/UNIT_TESTS.md` | 单元测试 | 待建立 |
| `testing/INTEGRATION_TESTS.md` | 集成测试 | 待建立 |
| `testing/END_TO_END_TESTS.md` | 端到端测试 | 待建立 |
| `testing/VIDEO_FULL_FRAME_VALIDATION.md` | 视频全帧验证 | 待建立 |
| `testing/BUILD_VALIDATION.md` | 构建验证 | 待建立 |
| `testing/NEW_DEVICE_ACCEPTANCE.md` | 新设备验收 | 已有 `docs/deployment/CLEAN_MACHINE_ACCEPTANCE.md`，可迁移 |
| `testing/手动验证清单.md` | 手动验证清单 | 历史，保留 |
| `testing/INSTALLER_GUI_ACCEPTANCE.md` | 安装器 GUI 验证 | 历史，保留 |

## 十二、运维（docs/operations/）

| 文档 | 用途 | 状态 |
|---|---|---|
| `operations/PROJECT_STATUS.md` | 项目状态快照 | 已有，与台账对齐 |
| `operations/PROJECT_EXECUTION_TRACKER.md` | 项目执行台账（唯一权威） | **已从根目录迁移至此，PRODUCT_OVERVIEW.md/SYSTEM_ARCHITECTURE.md/README.md 引用均可达** |
| `operations/OPERATION_LOG.md` | 追加式操作记录（OP 编号） | 已有，追加本阶段 OP |
| `operations/WINDOWS_VALIDATION_TRACKER.md` | 逐项能力验证台账 | 已有 |
| `operations/WINDOWS_VALIDATION_REPORT.md` | 真实 Windows 验收结果 | 已有 |
| `operations/KNOWN_ISSUES.md` | 已知问题 | 已有 `docs/development/KNOWN_LIMITATIONS.md`，可迁移 |
| `operations/ROLLBACK_GUIDE.md` | 版本回滚步骤 | 已有，历史版本 |
| `operations/RUNTIME_DATA_DIRS.md` | 运行数据目录 | 已有 |
| `docs/operations/P4_TOOLS_AUDIT.md` | P4 四项工具（金字塔融合/光流/跟踪/3DDFA）只读审计与分阶段实施计划 | 新增 2026-12-30（只读审计，业务代码零改动） |
| `docs/operations/P4_PYRAMID_EVIDENCE.md` | P4-A 金字塔融合接入证据（开关语义/回退/真实换脸 A/B 画质） | 新增 2026-12-30（真实链路 + 20/20 验收） |
| `docs/operations/P4_DIS_FLOW_EVIDENCE.md` | P4-B DIS 光流解析遮罩跨帧复用证据（失效条件/线程安全/遮罩保真/四类回退） | 新增 2026-12-30（真实引擎 A/B + 17/17 验收） |
| `docs/operations/P5_BYTETRACK_EVIDENCE.md` | P5 ByteTrack 稳定 track_id 证据（遮挡重现保号/接线范围/五类回退） | 新增 2026-12-30（真实合影 18/18 验收） |
| `docs/operations/P6_3DDFA_EVIDENCE.md` | P6 3DDFA 三维姿态证据（真实 ONNX+BFM 权重/顶点重建/调度接入/回退） | 新增 2026-12-30（真实换脸链路 27/27 验收） |
| `docs/operations/P7_VIDEO_QUALITY_AUDIT.md` | P7 视频合成效果证据审计（只读：逐帧 ID 稳定性/遮罩抖动/时序闪变/性能分布/质评口径问题） | 新增 2026-12-30（真实 150 帧 5 人素材单次换脸） |
| `docs/operations/P7_PERFORMANCE_AUDIT.md` | P7 视频性能瓶颈审计（只读：172 帧真实日志归因/换脸 tile 拆解/ORT 延迟/返工成本/优化候选） | 新增 2026-12-30（真帧单元实验 + 会话层延迟实测） |
| `docs/operations/P0_BOOST_AB_REPORT.md` | P0 boost=128 vs 256 真实 A/B（只读：耗时 2.52×/身份 −2.4%/锐度 −3.0%/边缘色差 +39%/视觉三联） | 新增 2026-12-30（同 15 帧 × 5 脸，两臂独立进程） |
| `docs/operations/C_PHASE_BOOST_AB_REPORT.md` | C 阶段 1 脸/2 脸素材 boost=128 vs 256 A/B（只读：1 脸 4.53×、2 脸 3.35×/身份 −2.7%·−1.1%/锐度 −9.3%·−4.8%/逐帧 15·15 pass/视觉三联） | 新增 2026-12-30（同 30–44 帧裁切素材，四臂独立进程） |
| `docs/operations/B_PHASE_FAST_MODE_REPORT.md` | B 阶段快速模式（boost=128 显式选项）接入证据（默认关/开启 128/关闭恢复 256、界面警示、跨进程持久化、1·2·5 脸真机 A/B、门禁不被绕过、全量回归） | 新增 2026-12-30（六臂真机 + 8+4 用例 + 59/59 套件） |
| `docs/operations/P7A_REWORK_AUDIT.md` | P7-A 返工策略只读审计（抽样 3/150 帧、间隔样帧当相邻帧被判"表情突变 0.73"、缺陷与落点错配、返工硬编码 restore、无采纳门禁；附 R-1–R-8 修复方案） | 新增 2026-12-30（只读审计，业务代码零改动） |
| `docs/operations/P7A_REWORK_FIX_EVIDENCE.md` | P7-A 返工策略修复证据（R-1 成本拆分 / R-2 相邻帧才判表情 / R-3 连续帧复核门禁 / D-3 抽样覆盖每分片，含三次套件尝试与未修项） | 新增 2026-12-30（真实 150 帧 + 硬切素材 A/B） |
| `docs/operations/P7A_R5_RESTORE_EVIDENCE.md` | R-5 返工修复决策证据（restore 只由缺陷类型决定：sharpness 才修、其余不修；PA-3 不对称已消除；V4/V4b 真机 + V5f sharpness 正向证据 + 阶段耗时 + 全量门禁记录） | 状态 **DONE**（V5f 正向证据成立 + 全量门禁 61/61 PASS / 727 用例 / 937.71 s，2026-12-31） |
| `docs/operations/P7A_TAIL_AUDIT.md` | P7A-TAIL-001 只读审计：复核"未复现"的真实根因是**窗口重新锁脸**（`_track_face` 首帧取最大脸），片尾截断事实存在但不是成因；含五口径对照、逐帧锁脸表与候选方案 A/B/C | 状态 **审计 DONE**（修复已按方案 A 实施，见下一条），2026-12-31 |
| `docs/operations/P7A_TAIL_FIX_EVIDENCE.md` | P7A-TAIL-001 修复证据（方案 A 锚点锁脸）：`evaluate_sequence` 可选 `track_box` + `focus_boxes`，复核沿用首轮锚点目标脸；含 10 条单测、V4/V3/V1b 三组真机复核与遗留项 | 状态 **修复 DONE**（V4/V3 `confirmed=true, bad=[22,23]`，V1b 保持 `false`），2026-12-31 |
| `operations/P2_MODNET_EVIDENCE.md` | P2 MODNet 分割接入证据 | 已有 |
| `operations/P3_REALESRGAN_NAFNET_EVIDENCE.md` | P3 超分/降噪接入证据 | 已有 |
| 操作记录各 Phase/Phase 记录 | 阶段修复与回归记录 | 历史，保留 |

## 十三、归档（docs/archive/）

| 子目录 | 用途 |
|---|---|
| `archive/historical_design/` | 旧版本设计、里程碑记录、进度与差距评估、整体重构验收报告 |
| `archive/historical_audits/` | 历史审计报告、源码清单 |
| `archive/superseded_documents/` | 已失效的操作手册与被替代的设计文档 |

`archive/` 只用于追溯结论与证据，不再更新；其中的旧路径、旧测试计数、内部链接均不代表当前版本状态。

## 十四、运行产物与证据（不入版本库）

| 位置 | 说明 |
|---|---|
| `reports/` | 运行期生成的报告 |
| `validation/evidence/` | 验收证据（截图、模型哈希、项目清单、证据矩阵），按日期归档 |
| `workspace-map.json` | 目录落位映射，`workspace_scan.py --emit-map` 生成 |
| `Logs/`、`Cache/`、`Outputs/`、`Projects/`、`Backups/`、`Settings/` | 运行数据目录，由 `app/core/paths.py` 派生 |

## 十五、约定

1. 根目录只放权威入口文档 + 发布说明 + 许可 + 依赖清单 + 登记入口脚本；新文档一律进 `docs/` 并按职责入子目录。
2. 本目录只放按职责分类的子目录文档；专题文档进对应子目录，不再往 `docs/` 根加文件。
3. 新文档必须在本索引登记，未登记视为孤儿文档。
4. 归档区链接不保证可用，以文件名为准；不要为了修归档链接改动历史内容。
5. 项目内路径以项目根目录为基准，不写死盘符。
6. 当前版本号以 `app/core/paths.py` 的 `APP_VERSION` 为准。
7. 单份正文文档控制在 50 KB 以内，超限必须拆分或归档。
8. 禁止为了满足目录结构而创建大量只有标题、没有实际内容的空文档；必须先确认每份文档有真实、独立的维护价值。

---

**文档版本**：v8.0 基线  
**下一步**：阶段 G 文档一致性验收
