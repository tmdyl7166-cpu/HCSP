# 统一任务执行流程 (EXECUTION_FLOW.md)

**版本**：v6.3.2.1  
**基线**：逻辑设计说明书.md §四、最终落地声明.md §十一

## 一、统一执行流程

图片、视频、摄像头、AI 工作台和生成式 AI 都必须遵循以下共同流程：

```
选择输入素材 → 配置处理参数 → 选择模型和处理方式 → 检查模型就绪 → 执行任务 →
观察真实进度 → 查看处理结果 → 质量检查 → 对结果进行调整 → 保存和导出
```

## 二、任务状态机

所有模块使用统一的状态定义：

| 状态 | 含义 |
|------|------|
| `created` | 任务刚建立 |
| `validating` | 正在验证输入 |
| `analyzing` | 素材分析 |
| `planning` | AI 规划 |
| `waiting_confirmation` | 等待用户确认 |
| `blocked` | 缺少依赖或配置 |
| `queued` | 已进入队列 |
| `preparing` | 正在准备模型和资源 |
| `running` | 正在执行 |
| `checkpointing` | 正在保存检查点 |
| `quality_checking` | 质量检查 |
| `reworking` | 定向返工 |
| `exporting` | 正在导出 |
| `succeeded` | 全部验收通过 |
| `failed` | 执行失败 |
| `cancelled` | 已取消 |
| `interrupted` | 程序中断 |
| `waiting_resource` | 资源不足，等待资源 |

## 三、任务完成的必要条件

只有全部条件满足，才能进入最终成功状态：

1. 所有必要处理步骤实际执行
2. 所使用的模型实际完成推理
3. 没有未解决的强制质量问题
4. 输出文件实际存在
5. 文件可以正常读取或解码
6. 文件格式、大小、分辨率符合要求
7. 视频需要检查帧率、时长和音轨
8. 项目和成果记录成功保存
9. 对应报告成功生成
10. 任务状态正确持久化

> **重要**：任务运行成功与最终交付成功不是同一件事。例如，视频逐帧处理可能全部完成，但音轨封装失败，最终文件无法正常播放。这种情况应标记为 `failed` 或待修复状态，而不能显示 `succeeded`。

## 四、调度架构

- `app/core/job_scheduler.py`：严格单任务串行队列，CPU-only 环境最多一个任务实际运行
- `app/application/service_container.py`：服务容器，统一管理所有业务服务生命周期
- `app/application/image_service.py`：图片处理服务
- `app/application/video_service.py`：视频处理服务
- `app/application/realtime_service.py`：实时处理服务

## 五、关联文档

- [ARCHITECTURE.md](./ARCHITECTURE.md)：系统架构概述
- [TOOL_REGISTRY.md](./TOOL_REGISTRY.md)：工具注册表说明
- [前后端接口文档.md](api/前后端接口文档.md)：接口详细定义
- [最终落地声明.md](../最终落地声明.md)：§十一 任务管理
