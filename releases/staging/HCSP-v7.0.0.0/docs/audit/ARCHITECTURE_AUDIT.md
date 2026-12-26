# 架构审计（ARCHITECTURE_AUDIT）

**审计基准**：v6.2.5 源码（本地工作区 `d:\A\HCSP`），目标版本 v6.3.0
**审计方式**：逐个读取源码文件（非仅文件名/注释/文档），结合 `tools.static_check`
与 `tools.test_runner` 的结果。未做真实硬件/外部 API 验证的部分在文末单独列出。

---

## 一、现状分层（源码事实）

| 逻辑层 | 实际位置 | 说明 |
| --- | --- | --- |
| UI 层 | `app/ui/*`（16 个文件，约 9.9k 行） | PySide6 页面、画布、主题、导航；`main_window.MainWindow` 组装 11 个页面 + 2 个 Hub |
| Application 层 | `app/ai/assistant.py`（约 2.8k 行）、`app/core/job_scheduler.py` | AI 一键处理编排、任务队列（严格串行） |
| AI 层 | `app/ai/{planner,replanner,policy,toolcall,agent,diagnose,llama_cpp_client,generative}.py` | 规则优先 + 可选本地大模型；工具调用全部过 `policy` |
| Pipeline 层 | `app/pipeline/{ledger,video_task,quality_loop,shot_plan}.py` + `app/ai/assistant.py` 内部分段/返工函数 | 台账、视频分段续跑、质量闭环、镜头表 |
| Engine 层 | `app/engines/{base,registry,external}.py` | 8 个内置插件（检测/特征/换脸/修复/融合/背景/追踪/质评）+ 外部插件目录 |
| Model 层 | `app/core/{models,model_manager,model_specs,model_download,model_install,model_service}.py` | 清单/许可、版本与热更换、规格、生成模型下载、本地导入、统一服务门面 |
| Infrastructure | `app/core/{paths,settings,cache,atomic,support,health,resources,gpu,hardware,net_ssl,secret_store,subprocess_win,task_state,task_status}.py` | 路径、配置、缓存、日志、原子写、资源探测、密钥存储、任务状态 |

**结论**：项目本身已经具备清晰的分层雏形，问题不在“没有分层”，而在
**同一职责存在多个入口**（模型管理 3 处、任务状态 5 处、返工循环 2 处）以及
**关键状态机缺位**（实时跟踪、视频任务）。

---

## 二、逐项检查结果

### 1. 循环依赖
- `app.core` 不反向依赖 `app.ui` / `app.ai`（`core/model_service.py` 只依赖 core 内部）。
- `app.core.jobs` 在 v6.3.0 新增 `from ..pipeline.video_task import ...`；
  `pipeline.video_task` 只在函数内部 `from ..core import audio`，不存在导入环。
- `app.ai.generative` 在方法内延迟导入 `core.image_ai`，避免模块级耦合。
- `app.core.realtime` → `app.core.tracking` → `app.core.faces`，单向。
- **未发现导入环**（`tools/static_check.py` 的本地导入解析检查 0 error）。

### 2. 重复业务逻辑
| 重复点 | 位置 | 处理 |
| --- | --- | --- |
| 返工/优化循环 | `ai/agent.optimize_image` 内联循环 与 `assistant` 的返工 | v6.3.0 抽出 `pipeline/quality_loop.py`，agent 改为调用它（assistant 的“分片/微片返工”语义不同，保留） |
| 任务状态字符串 | `task_state.py`、`job_scheduler.py`、`jobs.py`、UI | 新增 `core/task_status.py` 作为唯一来源，旧字符串取值不变 |
| 模型清单/状态 | `models.py`、`model_manager.py`、`model_download.py`、`model_install.py` | 各自职责不重叠（清单/版本/下载/导入），新增 `core/model_service.py` 统一对外视图与动作 |
| 视频分段拼接 | `assistant._concat_segments` 与 `jobs._concat_segments` | 语义一致但依赖不同上下文，暂不合并（记录为 P3 技术债） |
| 人脸外观相似度 | `faces._descriptor/_hist_sim`（聚类）与 `realtime._appearance_similarity`（再确认） | 输入与用途不同（聚类 vs 单帧再确认），保留两份并注释说明 |

### 3. 过大的模块（可维护性风险）
- `app/ai/assistant.py`（≈2.8k 行）：单文件承载图片/视频两条流水线、分段、返工、报告、对比图。
  **本次不拆分**（拆分需同步修改 UI/测试/文档，风险高）；已在文档与 v6.3.0 计划中登记，
  新增能力一律放到 `app/pipeline/*`，避免文件继续膨胀。
- `app/ui/pages_extra.py`（≈2.1k 行）、`app/ui/ai_page.py`（≈2.0k 行）、`app/ui/main_window.py`（≈1.8k 行）。
  同理保留，UI 层只做了布局断言修订，不做重写。

### 4. 过度耦合 / 接口不一致
- `LiveSwapper` 之前直接读 `TrackedDetector.state`，导致“检测器状态”与“换脸可用性”耦合；
  v6.3.0 改为由 `TrackingStateMachine` 决定 `active/held`，`TrackedDetector` 只负责检测与光流。
- `JobOptions` 新增 `resume` / `segment_frames` 字段（默认值保持旧行为），
  `task_state.options_from_dict` 按字段名过滤，旧任务状态文件可正常读取。
- `Job` 新增 `priority` 字段；`job_to_record/job_from_record` 已兼容缺省。

### 5. 错误处理不一致
- 既有代码大量 `except Exception: pass`（静态检查 19 条 warn）。这些位置多为
  “清理/降级不影响主流程”，**本次不批量改写**（改写会改变行为面），
  新增模块统一使用“记录原因 + 返回不可用”，不再新增裸吞异常。
- `tools/static_check.py` 已把 `except: pass` 列为警告，便于后续收敛。

### 6. 配置管理
- 单一入口 `core/settings.py::settings`（JSON + 原子写 + 退出冲刷）。
- 新增设置项（全部有默认值，缺失不影响旧配置）：
  `tracking_max_lost_frames`、`tracking_min_confidence`、`tracking_reidentify_similarity`、
  `tracking_recovered_smooth_frames`、`quality_loop_max_seconds`。
- **未改动** `settings_schema`（仍为 621），不迁移用户数据。

### 7. 模型管理
- 现状：`model_manager.manager` 管版本/会话/热更换；`models` 管清单与许可；
  `model_download` 管生成模型下载校验；`model_install` 管本地 ONNX 导入。
- v6.3.0：新增 `core/model_service.py`（`service` 单例），提供统一 `registry()/status()/verify()/
  register_local()/download()/upgrade()/rollback()/uninstall()/check_dependencies()/available()`。
  旧入口全部保留，不破坏既有调用方（`registry.py`、`assistant.py`、设置页仍可用）。

### 8. 任务状态
- 现状：`jobs.Job.status`（中文串）、`task_state`（持久化）、`job_scheduler`（队列）、
  `pipeline/ledger`（阶段）、`video_task`（视频阶段）各自定义。
- v6.3.0：`core/task_status.py` 定义 8 个规范状态 + 英文别名 + `from_stage()` 映射；
  `task_state`、`job_scheduler` 改为引用常量；`video_task` 阶段可映射到统一状态。

---

## 三、v6.3.0 架构改动清单

| 改动 | 类型 | 兼容性 |
| --- | --- | --- |
| 新增 `app/core/tracking.py` 并接入 `realtime.LiveSwapper` | 新增 + 局部修改 | 预览字段新增，旧字段保留 |
| 新增 `app/pipeline/video_task.py` 并接入 `jobs._run_video` | 新增 + 局部修改 | 返回 dict 新增 `task` 键；默认 `resume=False` 行为等价 |
| 新增 `app/pipeline/quality_loop.py`，`ai/agent.py` 改为调用 | 重构 | 返回 dict 键不变，新增 `quality_loop` |
| 新增 `app/core/model_service.py` | 新增（不改旧入口） | 纯增量 |
| 新增 `app/core/task_status.py`，`task_state`/`job_scheduler` 引用 | 新增 + 局部修改 | 状态取值不变 |
| 新增 `app/ai/generative.py`、`app/pipeline/shot_plan.py` | 新增 | 纯增量；`assistant` 仅在 `state` 里追加 `shots` |
| `installer/uninstaller.py` 删除重复的旧 `_remove_vcam_registration` | 删除死代码 | 运行时行为不变（一直由安全版本生效） |
| `core/temporal_smoothing.py` 修复 alpha=0 非直通 | 缺陷修复 | 仅影响显式传 alpha=0 的调用 |
| 新增 `tools/test_runner.py`、`tools/static_check.py`、`tools/tests/*` | 工程化 | 纯增量 |

---

## 四、未做 / 待办（诚实记录）

1. `assistant.py`、`pages_extra.py`、`ai_page.py`、`main_window.py` 未拆分（风险大于收益）。
2. UI 未接入“暂停/恢复/优先级”按钮（调度器能力已就绪并有测试，UI 留待下一版）。
3. 本地生成模型（FLUX / Wan）只有下载与校验，**没有本地推理后端**（已在 `generative.py` 中如实标记不可用）。
4. 真实摄像头 / 虚拟摄像头 / GPU / 外部 API 未验证（见 `FINAL_AUDIT_REPORT.md` 外部环境待办）。
