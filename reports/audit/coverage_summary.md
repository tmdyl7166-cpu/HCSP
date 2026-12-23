# 覆盖率与测试范围说明（v6.3.1）

> 说明：仓库未安装 `coverage` / `pytest-cov`（按“不盲目增加依赖”约束），
> 因此本文件**不报告行覆盖率百分比**，只记录用例数量、覆盖的模块与静态检查范围。
> 精确的通过/失败/未执行明细见 `reports/test_results.json` 与 `reports/test_summary.md`。

## 一、单元测试覆盖（`tools/tests/`，11 个文件、120 用例）

| 被测模块 | 测试文件 | 用例 | 覆盖要点 |
| --- | --- | ---: | --- |
| `app/core/tracking.py` | `test_tracking_fsm.py` | 23 | 7 状态流转、多目标隔离、身份接受/拒绝、几何/形状退化、置信度闸门与低分保护、连续低分转保持、运动预测、拒绝超限丢弃、重检节流、超时重置/清理、场景重置、`expired_ids/cleanup`、结构化原因、转换日志、资源释放、配置读取、matcher 签名兼容 |
| `app/core/realtime.py`（LiveSwapper 真实接入） | `test_realtime_liveswapper.py` | 10 | 连续人脸、短暂消失恢复（参考帧）、换人身份拒绝、大幅移动重定位、新人物进入、多脸交替遮挡、低置信度跳过、场景切换、超时清理平滑器与参考帧、单帧异常计数与停止释放 |
| `app/pipeline/video_task.py` + `core/jobs._run_video` | `test_video_task.py` | 16 | 状态落盘往返、参数/素材指纹比对、分段边界、分段/成片/音画校验、取消可续跑、分段导出与清理、续跑跳过已完成段、参数或素材变化作废旧断点、损坏断点明确报错、镜头级报告与评分、失败段独立返工、失败保留恢复数据、清理不碰用户素材 |
| `app/pipeline/quality_loop.py` + `ai/agent.optimize_image` | `test_quality_loop.py` | 9 | 只采纳改善、回退、失败上限、轮次上限、耗时预算、缺指标跳过、空图报错、默认分数、Agent 返回契约 |
| `app/core/model_service.py` | `test_model_service.py` | 9 | 注册表字段、核心模型、状态一致性、可用性、依赖检查、校验、拒绝卸载当前版本、dry-run、路径守卫 |
| `app/ai/generative.py` | `test_generative.py` | 6 | 默认服务不可用原因、本地生成明确未接入、未配置 API、未知能力不成功、模拟服务路由、能力清单不含换脸 |
| `app/pipeline/shot_plan.py` + `ai/assistant._sync_shots` | `test_shot_plan.py` | 12 | 分段→镜头、状态流转、质量/返工历史/评分、帧边界、新增与失败、落盘往返、脏数据容错、镜头独立需求与参数、`preserve_from` 保真、分段级字段保真、镜头拆分、assistant 同步 |
| `app/core/task_status.py` + `job_scheduler` + `task_state` | `test_task_manager.py` | 11 | 状态常量/别名、判定函数、阶段映射、优先级/耗时/历史持久化、优先级排序、暂停/恢复、取消暂停任务、优先级重排、调度器耗时与历史记录 |
| `app/ui/pages_extra.py::TasksPage`（离屏 Qt） | `test_task_ui.py` | 5 | 任务表列/行、运行中任务暂停明确提示（不显示虚假成功）、排队任务暂停/恢复、优先级/取消、历史记录与重试、清空已完成 |
| `app/ai/workbench.py` | `test_ai_workbench.py` | 8 | 多参考照片/混合素材/多镜头、镜头独立需求参数、确认门禁、生成式不可用 blocked 不伪造不回退、生成式可用返回结果、失败→重规划→跳过已完成、质量不通过自动返工、保存/加载/续跑、完整报告 |
| 安全与数据完整性 | `test_security.py` | 11 | 密钥日志脱敏与掩码、模型 SHA256 严格校验（缺哈希/不一致/一致）、Models 路径守卫、卸载越权路径拒绝、拒卸当前版本、子进程参数列表、静态检查 0 error |

## 二、既有测试纳入情况（由 `tools/test_runner.py` 统一调度）

| 套件 | 测试项（清单见 `python -m tools.test_runner --list`） |
| --- | --- |
| unit | 11 个单元测试 + 18 个逻辑自测脚本 |
| pipeline | 流水线自测 8 个（含 `test_video_task`、`test_realtime_liveswapper`、`test_shot_plan`、`test_quality_loop`） |
| ai | 策略/重规划/重试/预设/分析/生成式/质量闭环/AI 工作台 |
| integration | 冒烟、UI 新版、布局适配、无滚动、布局 v2、串行队列、`verify_v601`、任务管理界面 |
| regression | `verify_v601`、`selftest_v61/v621/v623/v625`、`_verify_ai_workbench`、实时/性能/显存/跟踪/换脸/人物、API 激活、Chrome 虚拟摄像头 |

## 三、静态检查覆盖

- 扫描：`app/`、`tools/`、`installer/`、`packaging/` 共 **212** 个 Python 文件；
- 规则：语法、本地导入目标存在性、同模块重复定义、`subprocess(shell=True)`、
  明文密钥（`sk-…`/`AIza…`/`AKIA…`/私钥头）、硬编码盘符（警告）、
  `except: pass`（警告，v6.3.1 起包含带类型 except，按类别汇总）、TODO（警告）；
- 结果：**0 error**，193 warn（全部为 `except: pass`，其中关键执行链路已核改/标注，
  见 `reports/static_check.md` 与 `docs/audit/FINAL_AUDIT_REPORT.md`）。

## 四、未覆盖 / 需要外部环境

| 区域 | 原因 |
| --- | --- |
| 真实摄像头 / 虚拟摄像头输出 | 无设备与驱动（`requires=vcam/camera`） |
| GPU / CUDA / TensorRT | 无可用 GPU |
| 外部生成 API | 无真实密钥（`requires=network`，默认不联网） |
| 安装器/卸载器实机行为 | 需要真实 Windows 安装环境与构建产物 |
| 真实模型推理 | 本仓库 `Models/` 未随源码携带随包模型，相关测试按 `models` 前置条件记为“未执行（缺少随包模型）” |
| 本地生成模型推理 | 当前版本未接入本地推理后端（能力边界见 `KNOWN_LIMITATIONS.md`） |
