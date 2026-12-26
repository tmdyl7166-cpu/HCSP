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
| 7 | 新增 `app/ai/workbench.py` 流程编排层 | 把“素材→需求→规划→确认→执行→质检→返工→交付”串成可持久化项目，复用 `assistant` / `generative` / `shot_plan`，不重复实现推理 | 只新增模块，不改 `assistant` 既有入口；执行器/分析器/生成式服务可注入 |
| 8 | 任务页（`ui/pages_extra.py::TasksPage`）补齐控制与历史 | 把已就绪的调度器能力（优先级/暂停/恢复/耗时/历史）暴露到界面 | 仅改 `TasksPage` 与 `Job` 新增字段（有默认值）；`JobScheduler` 旧 API 不变 |
| 9 | 实时单帧处理拆出 `LiveSwapper._process_frame()` | 让真实接入逻辑可被单元测试覆盖（原逻辑埋在 QThread 循环内） | 行为等价（`run()` 只做入队/异常计数/预览/存槽） |
| 10 | `vcam.py` 延迟加载 kernel32 | 非 Windows 平台可导入（跨平台测试/UI 导入不再崩） | Windows 行为不变；非 Windows 调用给出明确 `OSError` |

## 二、刻意未做的重构（及原因）

| 候选 | 决定 | 原因 |
| --- | --- | --- |
| 拆分 `app/ai/assistant.py`（≈3k 行） | 未做 | 图片/视频两条链路 + 报告 + 对比图共享大量状态字典；拆分需同步改 UI 调用、selftest 引用与文档，回归面过大 |
| 拆分 `app/ui/pages_extra.py`、`ai_page.py`、`main_window.py` | 未做 | UI 自测大量依赖控件属性名（`prev_source_box`、`right_body`、`rail_tabs` 等），拆分即破坏断言 |
| 拆分 `app/engines/registry.py`（869 行） | 未做 | 插件注册与实现函数耦合在同一命名空间，拆分需引入多层导入，收益有限 |
| 合并 `assistant._concat_segments` 与 `jobs._concat_segments` | 未做 | 上下文不同（前者返回 `(ok, note)` 且写 alt_path，后者在任务线程内）；合并会扩大改动面 |
| 把 UI 任务状态迁移到 `task_status` 常量 | 部分未做 | UI 只做展示，`JobScheduler` 已统一；改 UI 文案引用没有行为收益 |
| 统一 `except: pass` 为显式日志 | 部分做（v6.3.1） | 关键执行链路（realtime 帧处理、jobs 视频任务、scheduler 清理、assistant 镜头同步、workbench）已改为记录/结构化原因；确认无害的清理路径以 `# noqa: swallow + 原因` 标注；其余 193 条仍以静态检查警告持续标记（按类别汇总） |
| AI 页面整体切换到 `ai/workbench.py` | 未做（v6.3.1） | 页面结构（三栏/页签/自测断言）改动面大；Workbench 先以独立编排层交付并有完整自动化测试 |

## 三、后续建议顺序（供下一版参考，非本版承诺）

1. 把 `assistant.py` 按“图片链路 / 视频链路 / 报告与对比图”拆成 3 个模块，
   先加 façade 保持旧函数名，再逐个迁移测试；
2. 把 `engines/registry.py` 的 8 个引擎实现移到 `engines/builtin/*.py`，
   `registry.py` 只保留注册表；
3. ~~UI 增加暂停/恢复/优先级入口并补 UI 自测~~（v6.3.1 已完成：`TasksPage` + `test_task_ui`）；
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
