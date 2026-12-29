# HCSP 全局系统架构说明（SYSTEM_ARCHITECTURE.md）

> 阶段 C 交付物。HCSP 系统总体架构权威说明。
> 版本：v8.0 基线。适用平台：Windows 10 / 11 x64，CPU-only 优先。
> 本文定义七大核心系统、模块职责、系统边界、数据流与接口契约。不修改业务代码；实现状态以 `docs/operations/PROJECT_EXECUTION_TRACKER.md` 台账与源码/测试/运行证据为准。

---

## 1. 三个产品层次（一套产品的三个层次）

HCSP 由三个层次组成，三者不是三个独立产品，而是一套产品的三个层次，通过明确接口协作：

```
┌─────────────────────────────────────┐
│   A. 管理员配置与发布中心            │  ← 独立产品，不入用户安装包
│   (admin_console/)                  │
└──────────────┬──────────────────────┘
               │ 配置 / 构建 / 发布
┌──────────────▼──────────────────────┐
│   B. 用户智能合成工作站               │  ← 最终用户，入用户安装包
│   (app/)                            │
│   入口：AR 合成、AI 生成、虚拟摄像头、   │
│   项目与成果、运行监控、设置           │
└──────────────┬──────────────────────┘
               │ 调用
┌──────────────▼──────────────────────┐
│   C. 智能处理引擎                     │  ← 共享内核，入用户安装包
│   (app/ 核心子系统)                  │
│   设备检测 / 任务规划 / 工具调度 /     │
│   合成执行 / 质量评估 / 自动返工 /     │
│   成果输出                            │
└─────────────────────────────────────┘
```

- 管理员负责配置和构建产品；用户负责使用产品；智能处理引擎把用户操作自动转化为实际处理结果。
- 管理员功能不得进入普通用户安装包；用户端 `app/` 能在不启动 `admin_console/` 的情况下独立运行。

## 2. 七大核心系统与职责

| 系统 | 核心职责 | 主要代码位置（现有，待迁移） |
|---|---|---|
| ① 用户交互系统 | AR 合成、AI 生成、虚拟摄像头、设置、监控；六个用户主入口；页面关系、任务操作流程、错误提示、任务状态展示、成果预览 | `app/ui/`, `app/application/` |
| ② 设备初始化系统 | 检测环境、准备依赖、安装基础模型和工具；系统环境/CPU/GPU/内存/显存检测；基础依赖安装、基础模型准备、模型文件完整性检查、工具加载测试、基础合成链路自检、初始化失败处理、离线安装策略 | `app/core/envcheck.py`, `app/core/hardware.py`, `app/core/model_download.py`, `app/core/model_install.py`, `setup.bat` |
| ③ 模型与 API 管理系统 | 管理本地模型、API、能力状态；三种能力：基础合成模型与工具、分析 AI、生成 AI（分析与生成独立配置）；本地模式/API 模式/未配置/可用/加载失败；版本管理、配置验证 | `app/core/model_service.py`, `app/core/model_manager.py`, `app/core/api_providers.py`, `app/core/secret_store.py`, `app/ai/cloud_llm.py`, `app/ai/generative.py` |
| ④ 智能任务调度系统 | 理解任务、规划、调度、自动返工；任务输入、素材分析、设备/模型/工具能力读取、处理计划生成、工具调用、任务状态、异常处理、返工策略；AI 只能调用已注册、已授权、有明确输入输出协议的工具 | `app/ai/agent.py`, `app/ai/planner.py`, `app/ai/toolcall.py`, `app/ai/policy.py`, `app/ai/replanner.py`, `app/core/job_scheduler.py`, `app/core/processing_planner.py` |
| ⑤ 合成执行系统 | 图片、视频、AR、融合、恢复和输出；区分图片合成、视频合成、AR 合成、虚拟摄像头实时处理 | `app/engines/`, `app/core/swap.py`, `app/core/fusion.py`（含 illumination/segmentation/restoration/tracking），`app/core/realtime.py`, `app/core/vcam.py`, `app/core/media.py`, `app/core/video_write.py`, `app/pipeline/video_task.py` |
| ⑥ 质量评估系统 | 检测真实效果、报告问题、验收输出；统一质量标准，身份一致性/五官结构/边缘融合/肤色/光照/清晰度/时序稳定/文件完整性等；把失败原因反馈给任务调度系统 | `app/core/quality_assessment.py`, `app/core/quality_expression.py`, `app/pipeline/quality_loop.py` |
| ⑦ 管理员配置与构建系统 | 管理配置、授权和用户 EXE 发布；产品配置文件、用户版功能配置、模型资源清单、工具组清单、API 配置模板、用户版打包、依赖收集、版本信息、发布校验、管理员代码隔离验证 | `admin_console/`, `packaging/`, `installer/` |

### 系统间协作要求（非孤岛）

- 设备初始化系统必须把设备能力交给任务调度系统。
- 任务调度系统必须读取模型与 API 管理系统提供的可用模型和工具。
- 质量评估系统必须能够把失败原因反馈给任务调度系统（用于自动返工）。
- 用户交互系统通过任务调度系统提交任务，接收进度与结果。
- 合成执行系统接受任务调度系统的工具调用指令，把实际结果交给质量评估系统。

## 3. 系统边界与隔离

### 3.1 管理员端与用户端完全隔离

- 管理员代码放在 `admin_console/`，独立于 `app/`。
- 用户 EXE 不得因为打包时收集 `app/` 子模块而意外包含管理员功能。
- `shared/` 只存放数据结构、接口协议、通用 Schema、不敏感的构建配置结构和必要的跨模块契约；不得放入管理员私钥、管理员账户逻辑、授权签发权限或管理后台实现。
- 打包收集规则仅收集 `app/`，不收集 `admin_console/`、`installer/`、`tools/`。

### 3.2 用户端独立运行

- `app/` 应当能够在不启动 `admin_console/` 的情况下独立运行。
- 用户端不能依赖管理员开发环境才能启动。

### 3.3 用户数据与程序代码分离

- `Models/`、`Projects/`、`Outputs/`、`Settings/`、`Logs/`、`Backups/`、`sp/` 等用户资源和运行数据必须有清晰的存储策略。
- 不能因为升级软件、重新打包或目录整理而删除这些数据。

### 3.4 基础能力与增强 AI 边界

| 维度 | 基础合成能力 | 分析 AI | 生成 AI |
|---|---|---|---|
| 部署时机 | 安装时自动准备 | 用户主动选择 | 用户主动选择 |
| 配置模式 | — | API 或本地模型 | API 或本地模型 |
| 缺失影响 | 基础 AR 合成不可用 | 不影响基础合成 | 不影响基础合成 |
| 两者关系 | — | 与生成 AI 独立，不绑定 | 与分析 AI 独立，不绑定 |

## 4. 主要数据流

```
用户操作（六个入口）
    ↓
用户交互系统（app/ui + app/application）
    ↓ 提交任务
智能任务调度系统（agent/planner/toolcall/job_scheduler）
    ├─ 读取 设备能力（来自设备初始化系统）
    ├─ 读取 可用模型与工具（来自模型与 API 管理系统）
    ├─ 生成处理计划
    ├─ 调用 工具（合成执行系统）
    └─ 接收 执行结果
    ↓
合成执行系统（engines/core/pipeline）
    ↓ 实际文件产出
质量评估系统（quality_assessment + quality_loop）
    ├─ 合格 → 成果输出（项目与成果管理）
    └─ 不合格 → 失败原因反馈 → 任务调度系统 自动返工
```

AI 负责调度，工具负责执行。AI 不能把任意系统命令执行权限当成工具调用能力；AI 的文字判断不等于真实合成结果，最终结果必须来自实际工具执行和实际文件产出。

## 5. 图片、视频、AR 处理链路（业务层）

AR 合成与 AI 生成共享同一任务执行和成果管理底座，区别主要在于任务类型和处理流程。

### 图片合成链路
来源素材分析 → 目标人脸检测 → 模型交换（ArcFace → Inswapper）→ 融合处理（遮罩、羽化、颜色/光照匹配）→ 可选增强（GFPGAN/CodeFormer）→ 最终效果验证 → 输出（不覆盖原图）

### 视频合成链路
视频输入 → 分析视频和音轨 → 提取帧 → 检测人脸 → 选择目标人物 → 建立跟踪 → 逐帧合成 → 帧间稳定 → 异常帧处理 → 恢复音轨 → 视频编码 → 完整性检查 → 导出

### AR 合成链路（实时）
摄像头设备 → 有界帧缓冲 → 人脸检测 → 目标身份识别 → 实时跟踪 → 人脸交换 → 遮罩融合 → 时序平滑 → 输出显示 → 虚拟摄像头

## 6. 接口契约（设计契约，部分对应现有代码）

下表列出各系统间的关键接口。标注「设计契约」者表示接口尚未以此形式实现，不得伪造已存在的代码实现。

| 接口名称 | 所属模块 | 输入字段 | 输出字段 | 调用方 | 被调用方 | 实现状态 | 对应代码路径 |
|---|---|---|---|---|---|---|---|
| 设备检测结果 | 设备初始化系统 | — | os、arch、cpu、memory、gpu、vram、disk、env | 任务调度系统 | 设备初始化系统 | PARTIAL（envcheck/hardware） | `app/core/envcheck.py`, `app/core/hardware.py` |
| 能力清单 | 模型与 API 管理系统 | — | 基础模型列表、分析 AI 状态、生成 AI 状态、工具可用性 | 任务调度系统 | 模型与 API 管理系统 | PARTIAL（model_service/registry） | `app/core/model_service.py`, `app/engines/registry.py` |
| 模型注册与查询 | 模型与 API 管理系统 | 模型 ID | 模型版本、路径、哈希、状态、后端、资源要求 | 任务调度系统 / 合成执行系统 | 模型与 API 管理系统 | PARTIAL | `app/core/model_manager.py` |
| 工具注册与查询 | 合成执行系统 | 工具 ID | 工具规格、输入输出、硬件要求、超时、可恢复 | 任务调度系统 | 合成执行系统 | PARTIAL（registry） | `app/engines/registry.py` |
| AI 任务规划 | 智能任务调度系统 | 任务输入、素材、设备/模型/工具能力 | 处理计划、步骤列表、质量门槛、返工策略 | 用户交互系统 | 任务调度系统 | PARTIAL（planner/agent） | `app/ai/planner.py`, `app/ai/agent.py` |
| 工具调用请求/响应 | 智能任务调度系统 | 工具 ID、参数、输入文件 | 执行结果、输出文件、状态、错误信息 | 任务调度系统 | 合成执行系统 | PARTIAL（toolcall） | `app/ai/toolcall.py` |
| 图片处理任务 | 合成执行系统 | 来源图、目标图、参数 | 合成图片、质量报告 | 任务调度系统 | 合成执行系统 | PARTIAL | `app/core/swap.py`, `app/pipeline/` |
| 视频处理任务 | 合成执行系统 | 视频文件、参数 | 输出视频、音轨、帧数、时长、完整性 | 任务调度系统 | 合成执行系统 | PARTIAL | `app/pipeline/video_task.py` |
| AR 合成任务 | 合成执行系统 | 摄像头/图片、参数 | 实时画面、虚拟摄像头帧 | 任务调度系统 | 合成执行系统 | PARTIAL | `app/core/realtime.py`, `app/core/vcam.py` |
| 质量评估结果 | 质量评估系统 | 原图、结果图/视频 | 各维度分数、verdict（pass/retry/fail）、失败原因 | 任务调度系统 | 质量评估系统 | PARTIAL | `app/core/quality_assessment.py`, `app/pipeline/quality_loop.py` |
| 自动返工 | 智能任务调度系统 | 失败原因、质量报告 | 调整后的处理计划、重新执行指令 | 质量评估系统 → 任务调度系统 | 任务调度系统 | 设计契约 | `app/ai/replanner.py` |
| 成果保存 | 用户交互系统 / 数据管理 | 成果文件、元数据 | 成果 ID、保存路径、记录 | 合成执行系统 | 用户交互系统 | PARTIAL | `app/application/artifact_service.py`, `app/core/project.py` |
| 管理员产品配置 | 管理员配置与构建系统 | 配置项 | 用户版功能清单、模型资源清单、工具组清单 | 管理员 | 管理员配置与构建系统 | 设计契约 | `admin_console/configuration/` |
| 用户版构建配置 | 管理员配置与构建系统 | 配置选项 | 独立用户 EXE 产物、版本信息、依赖清单 | 管理员 | 管理员配置与构建系统 | 设计契约 | `admin_console/build_manager/`, `packaging/build_release.py` |

## 7. 與旧 12 层架构的映射（兼容参考）

现有 `逻辑设计说明书.md` / `docs/ARCHITECTURE.md` 采用 12 层架构。v8.0 基线采用 7 大系统。映射如下：

| 旧层 | 对应 v8.0 系统 |
|---|---|
| L1 用户界面 UI | ① 用户交互系统 |
| L2 应用业务服务层 | ① 用户交互系统 |
| L3 AI 规划与任务编排 | ④ 智能任务调度系统 |
| L4 统一工具注册与调用 | ⑤ 合成执行系统（工具注册）+ ④ 智能任务调度系统（调度） |
| L5 视觉 AI 引擎 | ⑤ 合成执行系统 |
| L6 生成式 AI 引擎 | ③ 模型与 API 管理系统（生成 AI） |
| L7 媒体处理引擎 | ⑤ 合成执行系统 |
| L8 实时处理引擎 | ⑤ 合成执行系统（AR/虚拟摄像头） |
| L9 模型运行与资源管理 | ③ 模型与 API 管理系统 |
| L10 统一质量检测与成果验证 | ⑥ 质量评估系统 |
| L11 项目、任务、素材和成果管理 | ① 用户交互系统（项目与成果） |
| L12 运行监控与系统管理 | ① 用户交互系统（运行监控）+ ② 设备初始化系统 |

两套口径不再并行，新引用一律使用 7 大系统。

## 8. 当前实现状态摘要

各系统真实状态以 `docs/operations/PROJECT_EXECUTION_TRACKER.md` 为准。现有代码已具备部分基础（planner.py、agent.py、toolcall.py、engines/registry.py、quality_assessment.py、video_task.py 等），但规划与实际业务任务的完整连接、统一指标/阈值/失败原因/返工闭环、全帧视频处理、图片/视频/AR 统一编排与自动验收、首次启动自动初始化、管理员与用户端隔离等仍需在后续阶段补齐。不得把文件存在等同于功能已完成。

---

**文档版本**：v8.0 基线  
**阅读顺序**：PRODUCT_OVERVIEW.md → 本文 → DIRECTORY_STRUCTURE.md → 对应模块设计文档
