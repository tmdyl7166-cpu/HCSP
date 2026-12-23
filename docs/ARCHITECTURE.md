# HCSP 系统架构说明

**版本**：v6.3.2.1  
**适用**：HCSP 当前源码版本  
**基线**：最终落地声明.md、逻辑设计说明书.md

## 一、整体架构

HCSP 采用分层架构，每一层职责明确，层间通过统一接口通信：

| 层级 | 名称 | 职责 | 所在目录 |
|------|------|------|----------|
| L1 | 用户界面 UI | 收集用户操作、显示结果，不直接执行模型推理 | `app/ui/` |
| L2 | 应用业务服务层 | 管理功能入口和业务流程，封装 core/engines 能力 | `app/application/` |
| L3 | AI 规划与任务编排 | 需求理解、素材分析、工作流执行、任务调度 | `app/ai/`, `app/core/job_scheduler.py` |
| L4 | 统一工具注册与调用 | 工具注册、参数校验、能力检查、结果标准化 | `app/engines/` |
| L5 | 视觉 AI 引擎 | 检测、特征、交换、融合、增强、跟踪、质量检查 | `app/engines/`, `app/core/swap.py` |
| L6 | 生成式 AI 引擎 | LLM、图像生成、视频生成、多模态分析 | `app/ai/cloud_llm.py`, `app/ai/generative.py` |
| L7 | 媒体处理引擎 | FFmpeg、OpenCV、帧管理、编码、音轨封装 | `app/core/media.py`, `app/core/video_write.py` |
| L8 | 实时处理引擎 | 摄像头、实时检测、跟踪、合成、虚拟摄像头 | `app/core/realtime.py`, `app/core/vcam.py` |
| L9 | 模型运行与资源管理 | ONNX Runtime、模型生命周期、CPU/GPU、内存管理 | `app/core/model_manager.py`, `app/core/models.py` |
| L10 | 统一质量检测与成果验证 | 身份验证、视觉质量、视频连续性、文件完整性 | `app/core/quality_assessment.py`, `app/pipeline/quality_loop.py` |
| L11 | 项目、任务、素材和成果管理 | SQLite、项目文件、模型清单、任务记录 | `app/core/project.py`, `app/core/task_state.py` |
| L12 | 运行监控与系统管理 | 日志、故障诊断、配置、安全、性能、部署 | `app/core/settings.py`, `app/core/performance_monitor.py` |

## 二、核心设计原则

1. **AI 负责规划，引擎负责执行**：AI 只生成任务计划，不直接决定任务成功；实际执行由 HCSP 引擎完成，质量检查引擎验证成果。
2. **统一工具注册中心**：所有能力通过 `app/engines/registry.py` 注册，上层通过 `EngineSpec` 声明能力，避免重复实现。
3. **单任务串行调度**：CPU-only 环境下，任务按顺序执行，避免资源争抢；`app/core/job_scheduler.py` 实现严格单任务队列。
4. **模型按需加载**：启动时不加载大模型，任务结束后释放资源，避免内存无限增长。

## 三、关联文档

- [前后端接口文档.md](api/前后端接口文档.md)：模块接口、数据结构、配置键与调用关系
- [TOOL_REGISTRY.md](./TOOL_REGISTRY.md)：工具注册表详细说明
- [EXECUTION_FLOW.md](./EXECUTION_FLOW.md)：统一任务执行流程
- [性能与画质基线.md](performance/性能与画质基线.md)：性能监控、ORT 基准、后端矩阵
