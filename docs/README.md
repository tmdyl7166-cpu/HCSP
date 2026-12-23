# 文档索引

**产品版本**：v6.3.2.1（源码版本 6.3.2.1 / Windows 文件版本 6.3.2.1）

> **内置化口径（v6.0.0 起）**：除 **基础分析 AI（Qwen3-VL-2B）与本地生成型大模型（本地 YL 模型 1/2/3）**外，人脸模型、静态 ffmpeg、OBS 虚拟摄像头 DLL、Qt/OpenCV/ONNX Runtime 等运行工具全部随安装包内置，运行时不下载。

## 一、核心架构文档

| 文档 | 用途 |
|------|------|
| [ARCHITECTURE.md](./ARCHITECTURE.md) | 系统整体架构、分层职责、核心设计原则 |
| [TOOL_REGISTRY.md](./TOOL_REGISTRY.md) | 工具注册表说明、已注册内置工具、EngineSpec 能力描述 |
| [EXECUTION_FLOW.md](./EXECUTION_FLOW.md) | 统一任务执行流程、任务状态机、任务完成必要条件 |
| [API_CONFIGURATION.md](./API_CONFIGURATION.md) | API 提供商分类、配置字段、密钥管理、连接测试六等级 |
| [MODEL_MANAGEMENT.md](./MODEL_MANAGEMENT.md) | 模型状态定义、基础模型清单、加载流程、模型目录结构 |
| [WINDOWS_DEPLOYMENT.md](./WINDOWS_DEPLOYMENT.md) | 运行平台、运行组件、运行等级、安装流程、启动脚本 |
| [TEST_PLAN.md](./TEST_PLAN.md) | 测试金字塔、必须执行的测试用例、结果分类 |
| [ACCEPTANCE.md](./ACCEPTANCE.md) | 功能最终交付标准、质量门槛、五个完成条件 |
| [TROUBLESHOOTING.md](./TROUBLESHOOTING.md) | 常见问题排查、日志位置、环境自检命令 |

## 二、用户与运维文档

| 文档 | 用途 |
|------|------|
| [../README.md](../README.md) | 产品概览、能力边界、快速开始 |
| [使用说明.md](./使用说明.md) | 普通用户操作：项目、AI 一键处理、实时摄像头、设置 |
| [安装与授权.md](./安装与授权.md) | TOTP 安装门禁、固定激活码、永久授权、单次验证、失败锁定、卸载重装 |
| [打包与发布.md](./打包与发布.md) | 构建命令、两种打包形态、产物、兼容范围、验证记录 |
| [内置化与离线交付.md](./内置化与离线交付.md) | 随包边界：8 个模型、ffmpeg、虚拟摄像头、Runtime 的清单与哈希 |
| [本地模型预设与安装.md](./本地模型预设与安装.md) | llama.cpp + Qwen3-VL-2B、作图 AI 7 个选项（4 API + 3 本地） |
| [手动验证清单.md](./手动验证清单.md) | 回归测试与手动验收步骤 |
| [前后端接口文档.md](./前后端接口文档.md) | 模块接口、数据结构、配置键与调用关系 |
| [性能与画质基线.md](./性能与画质基线.md) | 性能监控、ORT 基准、后端矩阵、实时跟踪、GFPGAN 门禁与降级策略 |
| [界面布局优化.md](./界面布局优化.md) | 窗口/排版/密度、设计令牌、断点与响应式布局当前实现 |

## 三、版本与里程碑

| 文档 | 用途 |
|------|------|
| [里程碑记录.md](./里程碑记录.md) | M1–M51 版本流水 |
| [v6/v6.0.0_final_state.md](./v6/v6.0.0_final_state.md) | v6.0.0 需求基线 + 实现与验证状态 |
| [v6/v6.1_optimization_record.md](./v6/v6.1_optimization_record.md) | v6.1.0 优化提升落地记录 |
| [v6/v6.2.1_optimization_record.md](./v6/v6.2.1_optimization_record.md) | v6.2.1 优化提升落地记录 |
| [v6/v6.2.2_optimization_record.md](./v6/v6.2.2_optimization_record.md) | v6.2.2 增量记录 |
| [v6/v6.2.3_optimization_record.md](./v6/v6.2.3_optimization_record.md) | v6.2.3 增量记录 |
| [v6/v6.2.5_optimization_record.md](./v6/v6.2.5_optimization_record.md) | v6.2.5 优化记录 |
| [development/V6.3.0_CHANGELOG.md](./development/V6.3.0_CHANGELOG.md) | v6.3.0 变更记录 |
| [development/V6.3.1_CHANGELOG.md](./development/V6.3.1_CHANGELOG.md) | v6.3.1 变更记录 |
| [development/KNOWN_LIMITATIONS.md](./development/KNOWN_LIMITATIONS.md) | 当前版本已知限制 |
| [development/TESTING_STRATEGY.md](./development/TESTING_STRATEGY.md) | 测试金字塔、统一入口、分级/超时策略 |
| [audit/FINAL_AUDIT_REPORT.md](./audit/FINAL_AUDIT_REPORT.md) | 最终审计报告 |

## 四、发布与合规文档（根目录）

| 文档 | 用途 |
|------|------|
| [../最终落地声明.md](../最终落地声明.md) | 项目固定不变的最终落地声明（交付基线） |
| [../逻辑设计说明书.md](../逻辑设计说明书.md) | 最终产品级运行架构与完整执行逻辑设计 |
| [../发布说明.md](../发布说明.md) | 当前版本增量、构建/验证结果、升级兼容与已知边界 |
| [../安装器GUI全流程验证记录.md](../安装器GUI全流程验证记录.md) | 安装器 GUI 全流程验证模板 |
| [../代码签名说明.md](../代码签名说明.md) | 未签名状态说明与后续签名步骤 |
| [../回滚步骤.md](../回滚步骤.md) | 版本回滚步骤 |
| [../EULA.md](../EULA.md) | 最终用户授权协议（草稿，待法务审批） |
| [../隐私说明.md](../隐私说明.md) | 隐私说明（草稿，待法务审批） |
| [../第三方与模型声明.md](../第三方与模型声明.md) | 第三方组件与模型声明（草稿，待法务审批） |
| [../新机器验收说明.md](../新机器验收说明.md) | 新机器物理测试须知 |

## 五、历史归档

`archive/` 保存旧版本专项报告与逐版本流水，只用于追溯结论与证据，**不再更新**；其中的旧路径、旧测试计数不代表当前版本。

## 六、约定

- 项目内路径以项目根目录为基准，不写死盘符。
- 当前版本号以 `app/core/paths.py` 的 `APP_VERSION` 为准。
- 测试产生的临时日志、截图和探针脚本不随项目保留；需要复跑时按各文档命令重新生成。
- 文档只在版本收尾时合并一次：过期报告移入 `archive/`，当前目录只保留上表所列文档。
