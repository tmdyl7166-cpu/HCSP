# HCSP 文档盘点表（DOCUMENT_INVENTORY.md）

> 阶段 A 交付物。仅作只读审计记录，不修改业务代码。
> 盘点口径：文档落地状态以落盘文件为准；功能实现状态以 `app/` 源码与 `tests/`/`reports/`/`validation/` 证据为准，文档声明的"已完成"不作为独立证据。

## 根目录权威文档

| 文件路径 | 文档名称 | 文档类型 | 当前版本 | 对应代码模块 | 内容状态 | 处理建议 | 最终位置 |
|---|---|---|---|---|---|---|---|
| `README.md` | 根目录项目总说明 | 架构/入口 | v7.0.0.2 | `app/core/paths.py` (APP_VERSION) | 有效，但产品定位仍为"AI Face Studio"，未体现"开箱即用工作站"定位 | 重写为权威入口，合并产品定位 | `README.md`（保留） |
| `PROJECT_EXECUTION_TRACKER.md` | 项目执行台账 | 运维/状态 | 2026-12-28 | 全部 | 有效，权威台账，需与 v8.0 七大系统对齐 | 更新为 v8.0 台账口径 | `docs/operations/PROJECT_EXECUTION_TRACKER.md`（迁移） |
| `发布说明.md` | 版本发布说明 | 发布 | v7.0.0.2 | `packaging/` | 有效 | 保留 | `发布说明.md`（保留） |
| `最终落地声明.md` | 最终产品落地声明 | 产品需求 | v1.0 | 全部 | 有效，与新定位部分重合 | 作为产品需求基线保留，与 PRODUCT_OVERVIEW.md 对齐 | `docs/product/PRODUCT_REQUIREMENTS.md`（迁移） |
| `逻辑设计说明书.md` | 运行架构与工具调用体系 | 架构 | 现行 | `app/engines/`, `app/ai/`, `app/pipeline/` | 有效，12层架构 | 作为架构参考保留 | `docs/architecture/SYSTEM_ARCHITECTURE.md`（合并） |
| `EULA.md` | 最终用户许可协议 | 法律 | - | - | 有效 | 保留 | `EULA.md`（保留） |
| `AGENTS.md` / `CLAUDE.md` / `GEMINI.md` | AI 编码助手工作规则 | 规范 | - | - | 有效 | 保留 | 保留 |
| `START_HERE_CN.md` | 快速入门 | 操作 | - | - | 有效 | 保留 | `docs/operations/DEVELOPMENT_SETUP.md`（迁移） |

## docs/ 核心规范（根目录层）

| 文件路径 | 文档名称 | 文档类型 | 当前版本 | 对应代码模块 | 内容状态 | 处理建议 | 最终位置 |
|---|---|---|---|---|---|---|---|
| `docs/README.md` | 文档索引 | 索引 | v7.0.0 | 全部 | 有效，但子目录分类与新目标结构不一致 | 重构索引，按新目录体系登记 | `docs/README.md`（更新） |
| `docs/ARCHITECTURE.md` | 系统架构说明 | 架构 | v6.3.2.1 | `app/` 12 层 | 有效，12 层架构，与新 7 大系统需映射 | 更新为 7 大系统架构 | `docs/architecture/SYSTEM_ARCHITECTURE.md` |
| `docs/EXECUTION_FLOW.md` | 统一任务执行流程 | 架构 | v6.3.2.1 | `app/core/job_scheduler.py`, `app/pipeline/` | 有效 | 合并进架构/运行时文档 | `docs/runtime/TASK_EXECUTION.md` |
| `docs/TOOL_REGISTRY.md` | 工具注册表 | 架构 | - | `app/engines/registry.py` | 有效 | 保留，归入 engines | `docs/engines/TOOL_REGISTRY.md` |
| `docs/MODEL_MANAGEMENT.md` | 模型管理 | 模型 | - | `app/core/model_*.py` | 有效 | 保留，归入 models | `docs/models/MODEL_MANAGEMENT.md` |
| `docs/API_CONFIGURATION.md` | API 配置 | 模型/API | - | `app/core/api_providers.py` | 有效 | 保留，归入 models | `docs/models/API_PROVIDER_CONFIGURATION.md` |
| `docs/WINDOWS_DEPLOYMENT.md` | Windows 部署 | 部署 | - | `setup.bat`, `packaging/` | 有效 | 保留，归入 deployment | `docs/deployment/WINDOWS_ENVIRONMENT.md` |
| `docs/TEST_PLAN.md` | 测试计划 | 测试 | - | `tests/`, `tools/test_runner.py` | 有效 | 保留，归入 testing | `docs/testing/TEST_STRATEGY.md` |
| `docs/ACCEPTANCE.md` | 验收报告 | 测试 | - | `tests/`, `validation/` | 有效 | 保留，归入 testing | `docs/testing/ACCEPTANCE_TESTS.md` |
| `docs/TROUBLESHOOTING.md` | 故障排查 | 运维 | - | `app/core/` | 有效 | 保留，归入 runtime | `docs/runtime/LOGGING_AND_MONITORING.md` |

## docs/ 子目录专题文档（摘录关键项，完整见 docs/ 目录）

### docs/user/
| 文件 | 说明 | 状态 | 建议 |
|---|---|---|---|
| `docs/user/使用说明.md` | 普通用户操作说明 | 有效 | 迁移 `docs/product/USER_WORKSPACE.md` |
| `docs/user/安装与授权.md` | 安装与门禁 | 有效 | 迁移 `docs/deployment/FIRST_START_INITIALIZATION.md` |
| `docs/user/本地模型预设与安装.md` | 本地模型预设 | 有效 | 迁移 `docs/models/LOCAL_MODEL_DEPLOYMENT.md` |

### docs/deployment/
| 文件 | 说明 | 状态 | 建议 |
|---|---|---|---|
| `docs/deployment/打包与发布.md` | 打包命令与产物 | 有效 | 迁移 `docs/deployment/PACKAGING.md` |
| `docs/deployment/内置化与离线交付.md` | 随包边界与哈希 | 有效 | 迁移 `docs/deployment/MODEL_INSTALLATION.md` |
| `docs/deployment/CLEAN_MACHINE_ACCEPTANCE.md` | 干净机器验收 | 有效 | 迁移 `docs/deployment/RELEASE_VALIDATION.md` |

### docs/operations/
| 文件 | 说明 | 状态 | 建议 |
|---|---|---|---|
| `docs/operations/PROJECT_STATUS.md` | 项目状态快照 | 有效 | 与 PROJECT_EXECUTION_TRACKER 合并为单一台账 |
| `docs/operations/WINDOWS_VALIDATION_TRACKER.md` | 能力验证台账 | 有效 | 迁移 `docs/operations/PROJECT_EXECUTION_TRACKER.md` 子章节 |
| `docs/operations/WINDOWS_VALIDATION_REPORT.md` | 真实验收结果 | 有效 | 迁移 `docs/operations/` 保留 |
| `docs/operations/OPERATION_LOG.md` | 操作记录 | 有效 | 保留，追加本阶段 OP 记录 |
| `docs/operations/ROLLBACK_GUIDE.md` | 回滚步骤 | 有效（历史版本） | 归档 `docs/archive/` |

### docs/development/
| 文件 | 说明 | 状态 | 建议 |
|---|---|---|---|
| `docs/development/DOCS_RESTRUCTURE_PLAN.md` | 文档重构方案 | 有效 | 本阶段执行后可归档 |
| `docs/development/MODULE_REFACTORING_PLAN.md` | 模块重构计划 | 有效 | 迁移 `docs/architecture/MODULE_ARCHITECTURE.md` |
| `docs/development/TESTING_STRATEGY.md` | 测试策略 | 有效 | 迁移 `docs/testing/TEST_STRATEGY.md` |
| `docs/development/KNOWN_LIMITATIONS.md` | 已知限制 | 有效 | 迁移 `docs/operations/KNOWN_ISSUES.md` |
| `docs/development/V6.3.0_CHANGELOG.md` / `V6.3.1_CHANGELOG.md` | 变更记录 | 历史 | 归档 `docs/archive/historical_design/` |

### docs/audit/
| 文件 | 说明 | 状态 | 建议 |
|---|---|---|---|
| `docs/audit/FINAL_AUDIT_REPORT.md` | 最终审计报告 | 历史证据 | 归档 `docs/archive/historical_audits/` |
| `docs/audit/SOURCE_INVENTORY.md` | 源码清单 | 历史证据 | 归档 `docs/archive/historical_audits/` |

### docs/history/
| 文件 | 说明 | 状态 | 建议 |
|---|---|---|---|
| `docs/history/里程碑记录.md` | M1–M51 版本流水 | 历史 | 归档 `docs/archive/historical_design/` |
| `docs/history/进度与差距评估.md` | v6.2.5 口径评估 | 历史 | 归档 `docs/archive/historical_design/` |
| `docs/history/整体重构验收报告.md` | 重构验收结论 | 历史 | 归档 `docs/archive/historical_design/` |

### docs/release/
| 文件 | 说明 | 状态 | 建议 |
|---|---|---|---|
| `docs/release/RELEASE_NOTES.md` | 发布说明全文 | 有效 | 与根 `发布说明.md` 对齐，保留 |
| `docs/release/CODE_SIGNING.md` | 代码签名说明 | 有效 | 迁移 `docs/deployment/RELEASE_VALIDATION.md` 子章节 |

### docs/archive/
- 旧版本专项报告、逐版本优化记录（`archive/v6/`）与原始粘贴稿，只用于追溯，不再更新。

## 盘点结论

1. 现有文档数量多（约 136 个 md + 附件），覆盖产品、架构、部署、测试、运维、审计、历史。
2. 缺乏根目录权威的产品定义与系统架构入口（README.md 未体现 v8.0 工作站定位）。
3. 旧 12 层架构与新 7 大系统需建立映射，避免两套口径并行。
4. 历史文档分散于 docs/ 根、development、operations、history、audit，需按新目标结构归类，历史文件移入 archive。
5. 功能实现状态需以源码/测试/运行证据为准，文档不得虚构已实现功能。

---

## 文档冲突清单（DOCUMENT_CONFLICTS.md）

| 冲突项 | 冲突依据 | 权威采用 |
|---|---|---|
| 产品定位 | README/最终落地声明 定位为"AI Face Studio 桌面平台"；新需求定位为"开箱即用、自动化运行、AI 辅助调度的本地智能合成软件" | 新产品定位（PRODUCT_OVERVIEW.md）为权威，旧定位作为历史背景保留 |
| 版本号口径 | README 与发布说明为 v7.0.0.2；docs/README.md 声明 v7.0.0；PROJECT_STATUS 声明 APP_VERSION=7.0.0 | 以 `app/core/paths.py` APP_VERSION 为唯一版本源 |
| 用户端与管理端边界 | 现有 UI 将模型中心、API 配置置于用户主界面；新要求管理端代码不得入用户安装包 | 管理端（admin_console）与用户端（app）完全隔离，用户端仅保留六个入口 |
| 基础能力 vs 增强 AI | 现有部分文档将大模型/API 作为基础能力；新要求基础合成自动就绪，分析 AI/生成 AI 可选 | 基础合成引擎安装时自动准备，分析 AI/生成 AI 用户主动选择，两者独立 |
| AI 判断 vs 真实合成 | 部分文档可能把 AI 规划结果当作合成完成；新要求结果必须来自实际工具执行和实际文件产出 | AI 仅负责调度，工具负责执行，质量评估基于实际文件 |
| 安装方式 | setup.bat/PyInstaller 配置与部分文档描述不一致 | 以 packaging/ 实际配置与 setup.bat 行为为准 |
| 授权方式 | Ed25519 许可证 vs 本地 TOTP/固定码，两套描述并存 | 以 `app/core/login_auth.py` 本地授权 + `app/core/licensing.py` 兼容外壳为当前实现 |
| 已完成 vs 只有接口 | planner.py/quality_assessment.py 等文件存在被误读为功能完成 | 状态按 IMPLEMENTED/TESTED/RUNTIME_VERIFIED/PARTIAL/INTERFACE_ONLY/UI_ONLY/CONFIG_ONLY/PLANNED/BLOCKED/NOT_RUN 分类，不虚报 |
| 抽帧 vs 全帧 | 视频验证部分为抽帧，文档可能暗示全帧通过 | 明确标注，抽帧验证 ≠ 视频全帧验证 |
