# 工具注册表说明 (TOOL_REGISTRY.md)

**版本**：v6.3.2.1  
**基线**：逻辑设计说明书.md §二、§四

## 一、概述

工具注册中心（Tool Registry / Engine Registry）是 HCSP 所有能力的统一入口。每个能力作为一个插件注册，上层（UI、AI 工作台、应用服务）只通过 `describe()` 读取能力说明，不需要知道插件内部实现。

注册表入口：`app/engines/registry.py`  
基类定义：`app/engines/base.py`

## 二、已注册内置工具

| 工具 ID | 能力类型 | 名称 | 模型 | 硬件 | 可取消 | 可恢复 |
|---------|----------|------|------|------|--------|--------|
| `detect_faces` | detect | 人脸定位 | YuNet | cpu+gpu | 否 | 是 |
| `embed_identity` | embed | 人脸身份特征 | ArcFace | cpu+gpu | 否 | 是 |
| `swap_faces` | swap | 人脸合成 | inswapper_128 | cpu+gpu | 是 | 是 |
| `restore_faces` | restore | 人脸修复 | GFPGAN 1.4 | cpu+gpu | 是 | 是 |
| `blend_fusion` | blend | 画面融合 | 自研 | cpu | 否 | 是 |
| `replace_background` | background | 背景替换 | 自研 | cpu | 否 | 是 |
| `track_faces` | track | 视频追踪 | 自研 | cpu | 否 | 是 |
| `evaluate_quality` | evaluate | 质量评估 | ArcFace | cpu+gpu | 否 | 是 |

## 三、工具能力描述 (EngineSpec)

每个工具必须具备以下统一能力描述字段：

| 字段 | 说明 |
|------|------|
| `id` | 唯一标识，计划中直接使用 |
| `name` | 中文名称 |
| `capability` | 能力类型：detect/embed/swap/restore/blend/track/evaluate |
| `source` | 模型或算法来源（合规用） |
| `license_note` | 许可说明 |
| `inputs` | 输入列表 |
| `outputs` | 输出列表 |
| `requires_api_key` | 是否需要云端 API Key |
| `hardware` | 硬件要求：cpu / cpu+gpu |
| `memory_mb` | 预计常驻内存增量（MB） |
| `concurrency` | 同时可执行任务数上限 |
| `timeout_s` | 固定超时（秒）；0 表示按检查点协作式取消 |
| `cancellable` | 是否支持协作式取消 |
| `recoverable` | 失败后是否可单步重跑/恢复 |
| `available` | 当前是否可用（由程序实际检查产生） |
| `reason` | 不可用时的中文原因 |

## 四、外部插件

外部插件通过 `app/engines/external.py` 注册，配置位于 `Models/external/plugins.json`。默认关闭，必须显式启用并提供 `trusted_sha256` 哈希锁定。

## 五、关联文档

- [前后端接口文档.md](api/前后端接口文档.md)：接口详细定义
- [EXECUTION_FLOW.md](./EXECUTION_FLOW.md)：工具调用执行流程
- [MODEL_MANAGEMENT.md](./MODEL_MANAGEMENT.md)：模型生命周期管理
