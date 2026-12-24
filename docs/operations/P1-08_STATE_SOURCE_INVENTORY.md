# P1-08 各端状态来源对照清单（先盘点，后改码）

- 登记编号：P1-08
- 生成日期：2026-12-24
- 阶段：Phase 07 · 全局数据联动
- 性质：**只读盘点**。本轮未修改任何生产代码；本清单是后续状态收敛改造的依据，不作为已实现结论。
- 验收口径：IMPLEMENTED ≠ VERIFIED；本清单只陈述“代码现状由谁持有、谁读写、缺口在哪”，真实一致性需在补齐后于干净环境复测。

## 一、目标与范围

用户要求：不能让模型中心、AI 工作台、状态栏各自维护不同的模型状态；不能让视频任务、AI 任务、普通任务分别维护互不关联的执行结果；最终共享统一的模型记录、任务记录和错误信息。

本清单覆盖六个状态域：

1. 任务执行状态（排队/运行/进度/结果/错误/终止态）
2. 模型就绪状态（安装态 / 会话态 / 可推理态）
3. 成果与输出记录
4. 项目 / 场景状态
5. 实时摄像头 / 虚拟摄像头状态
6. 健康与资源状态（CPU/内存/显存/磁盘/队列）

配套但不参与界面状态判定的追溯记录：结果链路日志、流水线台账（见 §七）。

## 二、现状总览

| 状态域 | 当前名义真值（代码位置） | 持久化 | 是否存在第二套/旁路持有 | 结论 |
| --- | --- | --- | --- | --- |
| 任务执行状态 | `JobScheduler.jobs: list[Job]`（`app/core/job_scheduler.py`） | `Settings/task_state.json`（`JobStateStore`） | 有：页面私有副本、服务层可自造队列、工作台双对象、多套结果日志 | 状态词已统一，真值基本收敛，但读写旁路与副本偏多 |
| 模型就绪状态 | 无统一聚合；分四处各自读取（见 §三-B） | 模型清单/密钥在 `Settings` 与模型目录 | 有：模型中心本地字典、页面控件副本 | 未统一，“就绪”口径不一致 |
| 成果/输出记录 | 设计上 `ArtifactService` / `artifact_index.json`；实际 UI 用三源合并 | 项目 outputs 索引（服务未接线）；全局列表仅内存 | 有：`all_outputs`、`scene.outputs`、已完成 Job、服务索引 四处 | 未统一，服务层成果登记未被 UI 调用 |
| 项目/场景状态 | `core.project.Project/Scene`；工作台另用 `ai.workbench.Workbench` | 项目目录落盘 | 有：两套项目模型、`MainWindow.project` 内存持有 | 未统一 |
| 实时摄像头状态 | 设计上 `RealtimeService`；实际 `camera_page` 私有采集栈 | 无持久态 | 有：页面私有 `cap/live/vcam`，服务层未被调用 | 双栈并行 |
| 健康/资源状态 | `core.health.snapshot()` 即时聚合 | `Logs/health.log` 仅追溯 | 有：各端可各自调 resources/gpu 取不同时刻快照 | 只读聚合，无统一缓存状态源 |

## 三、分域对照明细

### A. 任务执行状态

| 项 | 位置 / 内容 |
| --- | --- |
| 规范状态词 | `app/core/task_status.py`：QUEUED 排队中 / RUNNING 处理中 / PAUSED 已暂停 / RETRYING 重试中 / DONE 已完成 / FAILED 失败 / CANCELLED 已取消 / INTERRUPTED 已中断；含 `normalize()`、`is_active/pending/terminal/retryable`、别名表 |
| 内存真值 | `app/core/job_scheduler.py` `JobScheduler.jobs`；任务模型 `app/core/jobs.py` `Job`（status/progress/message/output/error/started/finished/payload/history/project_id/project_path/shot_ids/stage/engine/retries） |
| 持久化 | `app/core/task_state.py` `JobStateStore` → `Settings/task_state.json`；退出时活动/排队态在重启后标记为“已中断”，不静默重跑 |
| 写入方 | 调度器 `_launch / _on_tick / _on_done / _on_fail / cancel / retry / pause / resume / prioritize`；worker 信号 `tick/done/fail` |
| 读取方 | `MainWindow.jobs`（`main_window.py:145`）；任务页 `pages_extra.py` 扫 `mw.jobs.jobs`；工作台 `workbench_panel._current_job()`；AI 页 `ai_page` 经 `mw.jobs`；健康巡检 `health.snapshot(jobs, ...)` |
| 结果落点 | `Job.output / Job.note / Job.payload["_result"]`；完成门禁仅对 `ai_workbench` 校验 `delivered` + 输出可解码 + 报告 `delivery.verified` |

**发现的旁路与缺口：**

| 编号 | 问题 | 证据位置 | 风险 |
| --- | --- | --- | --- |
| G-01 | UI 直接改写调度器内存列表，绕过持久化/历史/信号流程 | `app/ui/pages_extra.py:347` `self.mw.jobs.jobs = [j for j in ...]`（清理终态任务时直接赋值列表） | 调度器内 `_queue/_active/_workers/_opts` 与 `jobs` 可能不一致；清理动作不一定落盘，重启后被删任务复现 |
| G-02 | 服务层在容器缺失时各自新建 `JobScheduler()`，可能出现多个队列 | `image_service.py:35`、`video_service.py:35`、`project_service.py:27`、`artifact_service.py:28`、`realtime_service.py:37` 的 `scheduler` 兜底分支 | 若任一服务未注入容器，其任务进入独立队列，与主队列状态栏/任务页脱节 |
| G-03 | 工作台任务双对象：`Workbench`（项目/镜头/报告，落项目文件）与 `Job`（队列记录）仅靠 `current_job_id` 关联 | `workbench_panel.py:43` `self.bench`、`:44` `self.current_job_id`；`_current_job()` 反查 | 项目文件与队列记录无双向强一致；一侧失败/删除另一侧不知情；报告交付态只在调度器边界校验 |
| G-04 | 结果/阶段存在三套并行记录，词汇不统一 | ① Job 记录（8 态）；② `core/result_log.py` 链路日志（started/running/ok/failed/cancelled）；③ `pipeline/ledger.py` 台账（ok/failed/skipped + degraded） | 任务页只消费 Job；链路日志与台账不参与界面状态判定，排障时三处口径需人工对照 |
| G-05 | AI 页持有页面私有状态副本，按钮可用态在页面重新扫描任务计算 | `ai_page.py` `self.status`、`self._result`、`self._ai_job`、`self._resume_job`；`:1509`、`:1526` 本地扫 jobs 判定 busy | 页面副本与调度器真值可能瞬时不一致；取消/完成后控件态可能滞后 |

### B. 模型就绪状态

| 子域 | 读取来源（代码位置） | 口径 |
| --- | --- | --- |
| 人脸合成模型安装/许可/哈希 | `app/core/models.py` `inventory()` / `swap_stack_ready()` / `missing_required()` | 文件存在 + 许可清单 + SHA256 一致 |
| 运行时引擎就绪 | `app/engines/registry.py` `engine().status`（swap_ready/detail/device/provider）；`ImageService.swap_ready()` 包装 | ONNX Session 是否加载、可推理 |
| 本地分析 AI（llama.cpp） | `app/ai/llama_cpp_client.py` `get_status()`；模型中心 `_StatusWorker` 回填 `self._status` | 运行时/二进制/主模型/视觉投影是否就绪、能否推理 |
| 云端 / 生成式 AI | `app/core/image_ai.py` `api_status()` / `local_status()` | 密钥、端点、本地生成模型状态 |

**发现的旁路与缺口：**

| 编号 | 问题 | 证据位置 | 风险 |
| --- | --- | --- | --- |
| G-06 | 模型状态无统一聚合，四个来源各取各的，“就绪”分属安装态/会话态/推理态 | 模型中心三 tab 分别读 `models.inventory()`、`llama get_status()`、`image_ai.api/local_status`；主窗口状态栏读 `image_service.swap_ready()`；健康巡检读 `models.inventory/swap_stack_ready` | 同一时刻模型中心、状态栏、工作台、健康页可能给出不同就绪结论 |
| G-07 | 模型中心本地字典与控件状态是页面副本，下载/测试完成靠 `_load()` 重拉 | `model_center.py:117` `self._status`、`:243` `api_rows`、`:282` `local_rows`；`:573` `_on_pull_done → _load()` | 重拉期间其它页面看不到最新模型状态；关闭模型中心后本地副本丢弃 |
| G-08 | 安装态与会话态未联动 | `models.inventory()` 只判断文件/许可/哈希；`engine.status` 反映 Session 加载 | 文件已装但 Session 未预热时，inventory 显示就绪而引擎未就绪，界面口径冲突 |

### C. 成果与输出记录

| 项 | 位置 / 内容 |
| --- | --- |
| 设计真值 | `app/application/artifact_service.py` `list_artifacts()` / `register_artifact()`，登记到项目 `outputs/artifact_index.json` |
| 实际 UI 来源 1 | `MainWindow.all_outputs`（内存列表，上限 500，会话内）`main_window.py:154`、`:1868` |
| 实际 UI 来源 2 | 当前场景 `scene.outputs`（内存 Project）`pages_extra.py:671` |
| 实际 UI 来源 3 | 调度器已完成任务 `Job.output` `pages_extra.py:675` |
| 服务索引 | `artifact_index.json`（`ArtifactService.register_artifact` 写入） |

**发现的旁路与缺口：**

| 编号 | 问题 | 证据位置 | 风险 |
| --- | --- | --- | --- |
| G-09 | 成果页渲染时合并三来源并按路径去重；`ArtifactService` 未被任何 UI import，服务索引为死写路径 | `pages_extra.py:668-721`；全仓 grep `register_artifact/list_artifacts` 仅命中服务自身 | 同一成果在四处重复或漂移；删除/重开时各来源与索引不一定同步 |
| G-10 | 全局成果仅内存持久化，重启丢失 | `main_window.py:1878` all_outputs 截断 500；无项目时不落盘 | 无项目会话产生的成果重启后在成果页不可见 |
| G-11 | 成果与任务/项目关联靠渲染补齐，无外键一致性校验 | 合并行临时补 `task_id/project/report`；Job 记录与 artifact 记录未互相校验 | 成果被移动/删除后，任务记录、报告链接可能指向失效路径 |

### D. 项目 / 场景状态

| 项 | 位置 / 内容 |
| --- | --- |
| 经典项目模型 | `app/core/project.py` `Project` / `Scene`；服务包装 `app/application/project_service.py` |
| 工作台项目模型 | `app/ai/workbench.py` `Workbench`（项目/镜头/报告）；页面 `workbench_panel` 持有 `self.bench` |
| UI 持有 | `MainWindow.project` / `MainWindow.scene_id`（内存）`main_window.py:141-142`；`ProjectService._current_project` 仅内存 |

**发现的旁路与缺口：**

| 编号 | 问题 | 证据位置 | 风险 |
| --- | --- | --- | --- |
| G-12 | 两套项目模型并存，未统一到 ProjectService | `core.project.Project` vs `ai.workbench.Workbench`；`MainWindow` 直接持有 project，未走 `project_service` | 项目元数据、素材清单、成果归属在两套模型间可能不一致 |
| G-13 | 场景成果为内存列表，重开项目后的恢复链路待核对 | `scene.outputs` | 重启后场景成果展示依赖项目文件恢复，未验证全量还原 |

### E. 实时摄像头 / 虚拟摄像头状态

| 项 | 位置 / 内容 |
| --- | --- |
| 设计服务 | `app/application/realtime_service.py`：`_running/_capture/_live/_virtual/_last_faces/_last_error`，`get_stats()` 聚合帧率/延迟/人脸数/虚拟摄像头状态 |
| 实际页面 | `app/ui/camera_page.py` 自建 `self.cap(cv2.VideoCapture)`、`self.live(LiveSwapper)`、`self.vcam(VirtualCamera)`；`camera_page.py:18` 已 import `service_container`，但未调用 `RealtimeService` |

**发现的旁路与缺口：**

| 编号 | 问题 | 证据位置 | 风险 |
| --- | --- | --- | --- |
| G-14 | 摄像头/采集/换脸/推流双栈并行，页面私有成员不回写服务层 | `camera_page.py:149/179/180/202` 及 `:816/:1165` 直接构造；服务层 `_capture/_live/_virtual` 始终为空 | 任务中心、状态栏、健康巡检读不到实时链路真实状态；服务层统计与页面实际运行脱节 |

### F. 健康与资源状态

| 项 | 位置 / 内容 |
| --- | --- |
| 聚合入口 | `app/core/health.py` `snapshot(jobs, project)`：CPU/内存/显存/磁盘/缓存/队列/模型/最近输出文件有效性；`MainWindow._HealthWorker` 后台线程计算，`self._last_health` 缓存最近一次 |
| 追溯日志 | `Logs/health.log`（`health.log()`，30s 节流） |

**发现的旁路与缺口：**

| 编号 | 问题 | 证据位置 | 风险 |
| --- | --- | --- | --- |
| G-15 | 健康快照即时计算，无统一缓存状态源；各端可各自调 `resources/gpu` 取不同时刻值 | `health.snapshot()` 每次现算；页面/服务可直接读 `resources`、`gpu` | 不同页面展示的资源占用/队列压力可能来自不同时刻快照 |

## 四、错误信息现状

| 错误落点 | 位置 | 词汇 | 消费方 |
| --- | --- | --- | --- |
| Job.error / Job.message | `job_scheduler._on_fail` | 中文原因，已 `redact_secrets` | 任务页、工作台 |
| 结果链路日志 | `core/result_log.py` `error` 字段 | 自由文本 | 排障/测试 |
| 流水线台账 | `pipeline/ledger.py` `error` / `note` | 阶段级失败原因 | 报告/返工定位 |
| 服务层 last_error | 各 Service `_last_error`；RealtimeService 等 | 中文原因 | 服务返回值，部分未上抛 UI |

缺口：错误信息未形成“任务记录为主、日志台账为辅”的统一结构；同一失败在 Job、result_log、Ledger 三处各存一份，缺少按 task_id 的关联索引。

## 五、收敛方向建议（仅方向，未实施）

1. **任务状态单一真值**：以 `JobScheduler.jobs` 为唯一执行状态源；UI 只读并订阅 `changed` 信号，禁止直接改写 `jobs` 列表（消除 G-01）；服务层统一注入容器 scheduler，移除自造 `JobScheduler()` 兜底（G-02）。
2. **统一模型状态聚合**：建一个模型状态快照，区分安装态 / 会话态 / 推理态，模型中心、状态栏、工作台、健康页订阅同一快照（G-06/07/08）。
3. **成果记录单一真值**：以 `ArtifactService` / `artifact_index.json` 为登记真值；`all_outputs`、`scene.outputs`、`Job.output` 改为派生视图；接线登记/删除/重开同步与外键校验（G-09/10/11）。
4. **项目状态统一入口**：收敛到 `ProjectService`，明确 `Workbench` 与 `Project` 的映射关系（G-12/13）。
5. **实时链路走服务层**：摄像头页改调 `RealtimeService`，移除私有采集/换脸/推流栈，状态回写服务统一对外（G-14）。
6. **错误信息关联**：以 task_id 串联 Job 错误、链路日志、台账；界面判定只认 Job 记录，日志台账作追溯（G-04、§四）。
7. **资源状态快照共享**：健康/资源快照由统一入口产生并短周期刷新，避免各端独立采样（G-15）。

## 六、本轮验证与边界

- 本轮为只读盘点，未改生产代码；未运行新的功能验证。
- 基线门禁（上一轮结果）：`verify_versions` PASS、`verify_reports` PASS、`static_check` 错误 0；四套件 FAIL=0/ERR=0（详见 `WINDOWS_VALIDATION_REPORT.md`）。
- 受环境限制未实测：真实摄像头、GPU、云端密钥、本地生成模型；上述相关状态结论以代码走读为准。

## 七、关联文档

- 任务台账：`WINDOWS_VALIDATION_TRACKER.md`（P1-08 条目）
- 真实验收证据：`WINDOWS_VALIDATION_REPORT.md`
- 阶段路线：`PROJECT_STATUS.md`（Phase 07 全局数据联动）
