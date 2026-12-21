# 覆盖率与测试范围说明（v6.3.0）

> 说明：仓库未安装 `coverage` / `pytest-cov`（按“不盲目增加依赖”约束），
> 因此本文件**不报告行覆盖率百分比**，只记录用例数量、覆盖的模块与静态检查范围。
> 精确的通过/失败/未执行明细见 `reports/test_results.json` 与 `reports/test_summary.md`。

## 一、新增单元测试覆盖（`tools/tests/`，62 用例）

| 被测模块 | 测试文件 | 用例 | 覆盖要点 |
| --- | --- | ---: | --- |
| `app/core/tracking.py` | `test_tracking_fsm.py` | 13 | 7 状态流转、多目标隔离、身份接受/拒绝、几何退化、置信度闸门、重检节流、超时重置、场景重置、转换日志、资源释放、配置读取 |
| `app/pipeline/video_task.py` + `core/jobs._run_video` | `test_video_task.py` | 9 | 状态落盘往返、参数比对、分段边界、分段/成片校验、取消可续跑、分段导出与清理、续跑跳过已完成段、参数变化不复用断点、取消保留断点 |
| `app/pipeline/quality_loop.py` + `ai/agent.optimize_image` | `test_quality_loop.py` | 9 | 只采纳改善、回退、失败上限、轮次上限、耗时预算、缺指标跳过、空图报错、默认分数、Agent 返回契约 |
| `app/core/model_service.py` | `test_model_service.py` | 9 | 注册表字段、核心模型、状态一致性、可用性、依赖检查、校验、拒绝卸载当前版本、dry-run、路径守卫 |
| `app/ai/generative.py` | `test_generative.py` | 6 | 默认服务不可用原因、本地生成明确未接入、未配置 API、未知能力不成功、模拟服务路由、能力清单不含换脸 |
| `app/pipeline/shot_plan.py` + `ai/assistant._sync_shots` | `test_shot_plan.py` | 7 | 分段→镜头、状态流转、质量/返工、帧边界、新增与失败、落盘往返、脏数据容错、assistant 同步 |
| `app/core/task_status.py` + `job_scheduler` + `task_state` | `test_task_manager.py` | 9 | 状态常量/别名、判定函数、阶段映射、优先级持久化、优先级排序、暂停/恢复、取消暂停任务、优先级重排 |

## 二、既有测试纳入情况（由 `tools/test_runner.py` 统一调度）

| 套件 | 测试项（清单见 `python -m tools.test_runner --list`） |
| --- | --- |
| unit | 7 个单元测试 + 18 个逻辑自测脚本 |
| pipeline | 流水线自测 8 个（含 `test_video_task`、`test_shot_plan`、`test_quality_loop`） |
| ai | 策略/重规划/重试/预设/分析/生成式/质量闭环 |
| integration | 冒烟、UI 新版、布局适配、无滚动、布局 v2、串行队列、`verify_v601` |
| regression | `verify_v601`、`selftest_v61/v621/v623/v625`、`_verify_ai_workbench`、实时/性能/显存/跟踪/换脸/人物、API 激活、Chrome 虚拟摄像头 |

## 三、静态检查覆盖

- 扫描：`app/`、`tools/`、`installer/`、`packaging/` 共 **206** 个 Python 文件；
- 规则：语法、本地导入目标存在性、同模块重复定义、`subprocess(shell=True)`、
  明文密钥（`sk-…`/`AIza…`/`AKIA…`/私钥头）、硬编码盘符（警告）、`except: pass`（警告）、TODO（警告）；
- 结果：**0 error**，19 warn（明细见 `reports/static_check.md`）。

## 四、未覆盖 / 需要外部环境

| 区域 | 原因 |
| --- | --- |
| 真实摄像头 / 虚拟摄像头输出 | 无设备与驱动（`requires=vcam/camera`） |
| GPU / CUDA / TensorRT | 无可用 GPU |
| 外部生成 API | 无真实密钥（`requires=network`，默认不联网） |
| 安装器/卸载器实机行为 | 需要真实 Windows 安装环境与构建产物 |
| 真实模型推理（部分） | 本机 8 GB 内存，可用内存常低于产品 900 MB 门禁；运行器以 `memory` 前置条件记为未执行 |
