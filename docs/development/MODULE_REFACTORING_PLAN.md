# 模块整理与重构计划（MODULE_REFACTORING_PLAN）

本文件记录**已经做的整理**与**刻意没做的重构**，避免“为了目录整齐而大搬迁”。

## 一、本版已做的整理（低风险、可回滚）

| # | 整理 | 目的 | 风险控制 |
| --- | --- | --- | --- |
| 1 | 返工循环统一进 `pipeline/quality_loop.py` | 去掉 `agent.py` 内联循环与 assistant 返工逻辑的风格分裂 | `agent.optimize_image` 返回键不变；新增键只追加 |
| 2 | 任务状态统一到 `core/task_status.py` | 消除 5 处状态字符串各自维护 | 规范取值与旧中文串完全一致 |
| 3 | 模型对外入口统一到 `core/model_service.py` | 提供统一字段与标准动作，避免各模块各自拼状态 | 旧入口（`models/model_manager/model_download/model_install`）全部保留 |
| 4 | 视频导出状态统一到 `pipeline/video_task.py` | 与 AI 流水线的 ledger/state 对齐，支持续跑 | `JobOptions.resume` 默认 False，旧行为等价 |
| 5 | 实时跟踪状态统一到 `core/tracking.py` | 明确状态机与身份再确认，避免过期身份 | `TrackedDetector` 仍负责检测/光流，旧预览字段保留 |
| 6 | 删除 `installer/uninstaller.py` 重复的死代码函数 | 消除“两个同名函数、旧的无条件删注册表项”的隐患 | 运行时生效的一直是安全版本，删除后行为不变 |

## 二、刻意未做的重构（及原因）

| 候选 | 决定 | 原因 |
| --- | --- | --- |
| 拆分 `app/ai/assistant.py`（≈2.8k 行） | 未做 | 图片/视频两条链路 + 报告 + 对比图共享大量状态字典；拆分需同步改 UI 调用、selftest 引用与文档，回归面过大 |
| 拆分 `app/ui/pages_extra.py`、`ai_page.py`、`main_window.py` | 未做 | UI 自测大量依赖控件属性名（`prev_source_box`、`right_body`、`rail_tabs` 等），拆分即破坏断言 |
| 拆分 `app/engines/registry.py`（869 行） | 未做 | 插件注册与实现函数耦合在同一命名空间，拆分需引入多层导入，收益有限 |
| 合并 `assistant._concat_segments` 与 `jobs._concat_segments` | 未做 | 上下文不同（前者返回 `(ok, note)` 且写 alt_path，后者在任务线程内）；合并会扩大改动面 |
| 把 UI 任务状态迁移到 `task_status` 常量 | 部分未做 | UI 只做展示，`JobScheduler` 已统一；改 UI 文案引用没有行为收益 |
| 统一 `except: pass` 为显式日志 | 未做 | 19 处均为“清理/降级不影响主流程”，批量改写会改变行为与性能特征；已用静态检查持续标记 |

## 三、后续建议顺序（供下一版参考，非本版承诺）

1. 把 `assistant.py` 按“图片链路 / 视频链路 / 报告与对比图”拆成 3 个模块，
   先加 façade 保持旧函数名，再逐个迁移测试；
2. 把 `engines/registry.py` 的 8 个引擎实现移到 `engines/builtin/*.py`，
   `registry.py` 只保留注册表；
3. UI 增加暂停/恢复/优先级入口并补 UI 自测；
4. 接入本地生成模型推理后端（`ai/generative.py::LocalGenerativeService`），
   接入前保持“不可用”状态；
5. 为真实设备相关脚本建立“可选 CI job”（带 self-hosted runner 或手动触发）。

## 四、分层边界（整理后的目标形态）

```
UI           app/ui/*                         （只做展示与交互，不碰模型会话）
Application  app/ai/assistant.py, core/job_scheduler.py, core/model_service.py
AI           app/ai/{planner,replanner,policy,toolcall,agent,generative}.py
Pipeline     app/pipeline/{ledger,video_task,quality_loop,shot_plan}.py
Engine       app/engines/{base,registry,external}.py
Model        app/core/{models,model_manager,model_specs,model_download,model_install}.py
Infra        app/core/{paths,settings,cache,atomic,support,health,resources,gpu,hardware,
             net_ssl,secret_store,subprocess_win,task_state,task_status}.py
```
依赖方向：UI → Application → {AI, Pipeline} → Engine → Model → Infra；
新代码不反向依赖 UI，AI/Pipeline 不绕过 `policy` 直接调用引擎。
