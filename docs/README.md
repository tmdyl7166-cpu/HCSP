# 文档索引

**产品版本**：v7.0.0（源码版本 7.0.0.0 / 显示版本 v7.0.0）
**最后整理**：2026-12-24（目录重构 OP-0008）

> **内置化口径（v6.0.0 起）**：除 **基础分析 AI（Qwen3-VL-2B）与本地生成型大模型（本地 YL 模型 1/2/3）**外，人脸模型、静态 ffmpeg、OBS 虚拟摄像头 DLL、Qt/OpenCV/ONNX Runtime 等运行工具全部随安装包内置，运行时不下载。

## 一、根目录三份权威文档

三份文档分工固定，互不复制内容，只写指针：

| 文档 | 回答什么问题 |
|------|--------------|
| [../README.md](../README.md) | 这是什么、能干什么、怎么跑起来、东西在哪 |
| [../逻辑设计说明书.md](../逻辑设计说明书.md) | 系统怎么运行、工具如何被调用、一次任务完整走哪几步 |
| [../最终落地声明.md](../最终落地声明.md) | 最终产品长什么样、每一项怎么判定合格、现在到哪一步 |
| [../发布说明.md](../发布说明.md) | 当前版本的增量、构建与验证结果、升级兼容与已知边界 |

## 二、核心规范（本目录）

| 文档 | 用途 |
|------|------|
| [ARCHITECTURE.md](./ARCHITECTURE.md) | 系统整体架构、12 层职责、核心设计原则 |
| [TOOL_REGISTRY.md](./TOOL_REGISTRY.md) | 工具注册表、已注册内置工具、EngineSpec 能力描述 |
| [EXECUTION_FLOW.md](./EXECUTION_FLOW.md) | 统一任务执行流程、任务状态机、任务完成必要条件 |
| [API_CONFIGURATION.md](./API_CONFIGURATION.md) | API 提供商分类、配置字段、密钥管理、连接测试等级 |
| [MODEL_MANAGEMENT.md](./MODEL_MANAGEMENT.md) | 模型状态定义、基础模型清单、加载流程、模型目录结构 |
| [WINDOWS_DEPLOYMENT.md](./WINDOWS_DEPLOYMENT.md) | 运行平台、运行组件、运行等级、安装流程、启动脚本 |
| [TEST_PLAN.md](./TEST_PLAN.md) | 测试金字塔、必须执行的测试用例、结果分类 |
| [ACCEPTANCE.md](./ACCEPTANCE.md) | 功能最终交付标准、质量门槛、完成条件 |
| [TROUBLESHOOTING.md](./TROUBLESHOOTING.md) | 常见问题排查、日志位置、环境自检命令 |

## 三、用户与交付

| 文档 | 用途 |
|------|------|
| [user/使用说明.md](user/使用说明.md) | 普通用户操作：项目、AI 一键处理、实时摄像头、设置 |
| [user/安装与授权.md](user/安装与授权.md) | 主程序内嵌门禁：TOTP 动态码（会话级）、固定激活码（本机留存）、安装不校验、卸载重装 |
| [user/本地模型预设与安装.md](user/本地模型预设与安装.md) | llama.cpp + Qwen3-VL-2B、作图 AI 7 个选项（4 API + 3 本地） |
| [deployment/打包与发布.md](deployment/打包与发布.md) | 构建命令、两种打包形态、产物、兼容范围、验证记录 |
| [deployment/内置化与离线交付.md](deployment/内置化与离线交付.md) | 随包边界：模型、ffmpeg、虚拟摄像头、Runtime 的清单与哈希 |
| [deployment/CLEAN_MACHINE_ACCEPTANCE.md](deployment/CLEAN_MACHINE_ACCEPTANCE.md) | 干净机器验收须知与步骤 |
| [testing/手动验证清单.md](testing/手动验证清单.md) | 回归测试与手动验收步骤 |
| [testing/INSTALLER_GUI_ACCEPTANCE.md](testing/INSTALLER_GUI_ACCEPTANCE.md) | 安装器 GUI 全流程验证模板 |

## 四、架构、接口与性能

| 文档 | 用途 |
|------|------|
| [architecture/HCSP_源码对照与执行方案.md](architecture/HCSP_源码对照与执行方案.md) | 说明书目标 → 源码事实对照矩阵、差距分级、阶段 A–G 执行方案 |
| [architecture/界面布局优化.md](architecture/界面布局优化.md) | 窗口/排版/密度、设计令牌、断点与响应式布局当前实现 |
| [api/前后端接口文档.md](api/前后端接口文档.md) | 模块接口、数据结构、配置键与调用关系 |
| [performance/性能与画质基线.md](performance/性能与画质基线.md) | 性能监控、ORT 基准、后端矩阵、实时跟踪、GFPGAN 门禁与降级 |
| `performance/*.json` | 上述基线的机读结果（backend_matrix、baseline_ort、realtime_fps 等 12 份） |

## 五、开发与运维

| 文档 | 用途 |
|------|------|
| [development/DOCS_RESTRUCTURE_PLAN.md](development/DOCS_RESTRUCTURE_PLAN.md) | 文档与目录结构重构方案（含执行状态） |
| [development/MODULE_REFACTORING_PLAN.md](development/MODULE_REFACTORING_PLAN.md) | 模块重构计划 |
| [development/TESTING_STRATEGY.md](development/TESTING_STRATEGY.md) | 测试金字塔、统一入口、分级与超时策略 |
| [development/KNOWN_LIMITATIONS.md](development/KNOWN_LIMITATIONS.md) | 当前版本已知限制 |
| [development/V6.3.0_CHANGELOG.md](development/V6.3.0_CHANGELOG.md) | v6.3.0 变更记录 |
| [development/V6.3.1_CHANGELOG.md](development/V6.3.1_CHANGELOG.md) | v6.3.1 变更记录 |
| [operations/OPERATION_LOG.md](operations/OPERATION_LOG.md) | 追加式操作记录（OP 编号，含验证与回滚） |
| [operations/RUNTIME_DATA_DIRS.md](operations/RUNTIME_DATA_DIRS.md) | 运行数据目录统一说明（Projects/Outputs/Cache/Logs/Backups/Settings + 路径解析规则） |
| [operations/PROJECT_STATUS.md](operations/PROJECT_STATUS.md) | 项目执行状态卡（整体状态快照） |
| [operations/WINDOWS_VALIDATION_TRACKER.md](operations/WINDOWS_VALIDATION_TRACKER.md) | 逐项能力的代码状态与验证状态台账（IMPLEMENTED ≠ VERIFIED） |
| [operations/WINDOWS_VALIDATION_REPORT.md](operations/WINDOWS_VALIDATION_REPORT.md) | 真实 Windows 验收结果、证据与 BLOCKED/NOT RUN 项 |
| [operations/P1-08_STATE_SOURCE_INVENTORY.md](operations/P1-08_STATE_SOURCE_INVENTORY.md) | P1-08 各端状态来源对照清单（任务/模型/成果/项目/实时/健康，G-01～G-15） |
| [operations/AUTH_SECURITY_REVIEW.md](operations/AUTH_SECURITY_REVIEW.md) | 授权安全外部核查对照（TASK-LICENSE-001，13 项复核 + D1-D7 新发现 + 阶段 A–F 映射） |
| [operations/ROLLBACK_GUIDE.md](operations/ROLLBACK_GUIDE.md) | 版本回滚步骤 |
| [operations/Phase_B_修复与回归记录.md](operations/Phase_B_修复与回归记录.md) | Phase B 修复与回归结论 |
| [operations/Phase_D_API中心与工作台闭环记录.md](operations/Phase_D_API中心与工作台闭环记录.md) | Phase D API 中心与工作台闭环 |
| [operations/Phase_F_界面重构与体验统一记录.md](operations/Phase_F_界面重构与体验统一记录.md) | Phase F 界面重构与体验统一 |

## 六、审计、合规与发布

| 文档 | 用途 |
|------|------|
| [audit/FINAL_AUDIT_REPORT.md](audit/FINAL_AUDIT_REPORT.md) | 最终审计报告 |
| [audit/SOURCE_INVENTORY.md](audit/SOURCE_INVENTORY.md) | 源码清单 |
| `audit/` 其余 | 分模块审计：ARCHITECTURE / CORE / ENGINE / AI / PIPELINE / UI / TEST / SECURITY |
| [legal/PRIVACY.md](legal/PRIVACY.md) | 隐私说明（草稿，待法务审批） |
| [legal/THIRD_PARTY_AND_MODEL_NOTICES.md](legal/THIRD_PARTY_AND_MODEL_NOTICES.md) | 第三方组件与模型声明（草稿，待法务审批） |
| [legal/遗留缺陷跟踪清单.md](legal/遗留缺陷跟踪清单.md) | 遗留缺陷跟踪 |
| [release/RELEASE_NOTES.md](release/RELEASE_NOTES.md) | 发布说明全文与历次增量 |
| [release/CODE_SIGNING.md](release/CODE_SIGNING.md) | 未签名状态说明与后续签名步骤 |

## 七、版本与历史

| 文档 | 用途 |
|------|------|
| [history/里程碑记录.md](history/里程碑记录.md) | M1–M51 版本流水（200 KB，仅追溯用） |
| [history/进度与差距评估.md](history/进度与差距评估.md) | v6.2.5 口径的进度与差距评估 |
| [history/整体重构验收报告.md](history/整体重构验收报告.md) | 整体重构验收结论 |

`archive/` 保存旧版本专项报告、逐版本优化记录（`archive/v6/`）与原始粘贴稿，**只用于追溯结论与证据，不再更新**；其中的旧路径、旧测试计数、内部链接均不代表当前版本状态。

## 八、运行产物与证据

| 位置 | 说明 |
|------|------|
| `reports/` | 运行期生成的报告（`current/`、`audit/`、`full_audit/`、`static_check.*`），不入版本库 |
| `validation/evidence/` | 验收证据（截图、模型哈希、项目清单、证据矩阵），按日期归档 |
| `workspace-map.json` | 目录落位映射，`workspace_scan.py --emit-map` 生成，供 `placement_check.py` 裁决使用 |
| `Logs/`、`Cache/`、`Outputs/`、`Projects/`、`Backups/`、`Settings/` | 运行数据目录，由 `app/core/paths.py` 派生，不入版本库 |

## 九、约定

1. **根目录只放三份权威文档 + 发布说明 + 许可 + 依赖清单 + 3 个入口脚本**；新文档一律进 `docs/` 并按职责入子目录。
2. **本目录只放 9 份核心规范**；专题文档进对应子目录，不再往 `docs/` 根加文件。
3. 新文档必须在本索引登记，未登记视为孤儿文档。
4. 归档区（`archive/`）的链接不保证可用，以文件名为准；不要为了修归档链接改动历史内容。
5. 项目内路径以项目根目录为基准，不写死盘符。
6. 当前版本号以 `app/core/paths.py` 的 `APP_VERSION` 为准。
7. 单份正文文档控制在 50 KB 以内，超限必须拆分或归档。
