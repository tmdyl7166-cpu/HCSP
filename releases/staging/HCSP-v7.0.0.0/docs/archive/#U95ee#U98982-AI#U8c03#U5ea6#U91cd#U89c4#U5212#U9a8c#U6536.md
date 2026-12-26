# 问题 2 · AI 调度中心多轮重规划与执行前方案预览验收记录

**项目**：`项目根目录` 夜灵 AI Face Studio  
**日期**：2026-12-10  
**状态**：已完成并实测；代码、GUI、报告、回归测试均已落地，不是方案稿。

## 1. 结论

问题 2 要求的“规划 → 执行 → 反思 → 重规划”已经接入真实执行链：

- 执行前先生成 JSON 方案，GUI 不启动执行线程；用户可改 `threshold` / `feather` 后再确认执行。
- 执行失败或质评未通过时，把失败阶段、原因、质量指标、已尝试参数封装为 `FailureFacts`，交给 `planner.replan(...)`。
- 重规划优先调用本地 Ollama；模型不可用、输出没有实际改参、或只改了与失败动作无关的参数时，自动走确定性规则修正；`restore / sharpness / identity / edge` 还会以 AI 计划为底稿补齐对应动作。
- 重规划计划与首次计划共用 `policy.validate_plan()`，仍受插件白名单、参数夹紧和禁用字段检查约束。
- 默认最多 2 轮重规划；同一动作连续失败 2 次立即停止，报告列出“已尝试方案”和“建议用户操作”。

## 2. 代码落点

| 文件 | 关键实现 |
|---|---|
| `app/ai/replanner.py` | 新增 `FailureFacts`、`classify()`、`rule_replan()`、`replan()`、`recommendations()`、`_audit()`；失败归入 `restore / identity / edge / sharpness / no_face / occlusion / expression / generic` |
| `app/ai/planner.py` | 新增 `REPLAN_SYSTEM_PROMPT`、`replan()`、`_plan_from_raw_safe()`；重规划只保留 `summary/steps/restore/swap_all/threshold/note` |
| `app/ai/assistant.py` | 原 `run_image` / `run_video` 拆成 `_run_image_once` / `_run_video_once`；新增 `_run_with_replan()`、`preview_plan()`、`_failure_report()`；`_write_report` 增加重规划章节 |
| `app/ai/policy.py` | 新增 `validate_plan(plan)`；`restore_faces` 参数模板增加 `usm` 布尔项；首次规划与重规划共用审计 |
| `app/engines/registry.py` | GFPGAN 缺失仍保持插件可用，并说明自动降级；`_restore(..., usm=True)` 与单脸失败时走 `_unsharp_face()`，结果标注 `fallback/note` |
| `app/ui/ai_page.py` | 新增 `_PreviewWorker`；`btn_run` 初始为“预览方案”，预览后变“确认并执行”；新增 `spin_threshold`（0.20–0.90）与 `spin_feather`（0.00–0.60）；执行前把用户改值写回计划 |
| `tools/selftest_replan.py` | 新增问题 2 专项自检，覆盖预览、USM 降级、连续失败停止、报告文案、策略层拦截 |
| `tools/selftest_ai_page.py` | 改为“第一次点击只预览 → 改阈值/羽化 → 第二次点击执行” |

## 3. 实际行为

### 3.1 执行前预览

`assistant.preview_plan()` 只做来源分析、目标分析/视频分析和规划，不调用换脸、修复或导出。GUI 第一次点击“预览方案”时：

- 生成计划 JSON，写入方案区；
- 把计划里的 `threshold` 和 `feather` 回填到两个数值控件；
- 不启动 `_Worker` 执行线程；
- 输入或模式变化后，旧预览失效，必须重新预览。

第二次点击“确认并执行”时，把用户改过的 `threshold` / `feather` 写回计划副本，附上“用户在预览中确认”的 note，再交给执行层。

### 3.2 失败后重规划

`_run_with_replan()` 的外层循环默认 `max_replans=2`，即最多“首轮 + 2 轮修正”：

1. 首轮使用首次计划或 GUI 传入的 `plan_override`；
2. 若 `quality.verdict == "pass"`，立即返回；
3. 若质评未通过，封装 `FailureFacts(stage, reason, quality, tried_params, previous_plan)`；
4. 调用 `planner.replan()`；模型可用时走 RePlan 提示词，模型不可用或输出参数未变化时走 `rule_replan()`；
5. 修正计划经 `policy.validate_plan()` 复检后进入下一轮；
6. 同一动作连续失败 2 次，写入 `stop_reason` 并停止。

### 3.3 修复降级

当 GFPGAN 缺失或在单脸推理中抛异常：

- 重规划动作归为 `restore`；
- 规则计划把 `restore_faces` 改为 `usm=true`，并关闭生成式修复标志；
- 引擎直接走 USM 锐化，返回结果带 `fallback` / `note`；
- 报告写明“GFPGAN 不可用，改用 USM 锐化降级”，不会把整条任务卡死。

### 3.4 失败报告

自动重规划仍未通过时，`_failure_report()` 仍生成 Markdown 报告，包含：

- `## 重规划记录`：每轮阶段、原因、动作、已尝试参数；
- `- 已尝试方案：...`；
- `- 建议用户操作：...`；
- `- 停止原因：...`。

## 4. 验收矩阵

| 验收项 | 实测结果 | 证据 |
|---|---|---|
| 执行前可预览 JSON 方案，预览不执行 | `selftest_replan`：“预览只返回计划不执行”“预览包含可执行步骤”通过；`selftest_ai_page`：“预览阶段未启动执行线程”通过 | 历史日志已清理 |
| GUI 可改 `threshold` / `feather` 后执行 | 预览阈值 0.45、羽化 0.22；改为 0.42 / 0.30 后执行，`plan_doc.threshold=0.42`，质量 `pass`，相似度 0.744 | 历史日志已清理 |
| GFPGAN 崩溃后自动重规划为 USM 并出图 | 注入“模拟 GFPGAN 推理崩溃”后，计划出现 `restore_faces.usm=true`，`restore=False`，仍产出图片 | 历史日志已清理 |
| 重规划计划必须过策略层 | 重规划计划 `policy={blocked:[], adjusted:[], dropped:[], unknown_plan_keys:[]}`；策略自检拦截 `swap_faces.shell`，并把 `feather=0.99` 夹到 `0.60` | 历史日志已清理 |
| 最多 2 轮重规划后停止 | 连续注入两轮身份不合格，`replan.history` 正好 2 条，`stop_reason=同一动作连续失败 2 次，停止自动重规划` | 历史日志已清理 |
| 失败报告列出已尝试方案与建议操作 | 报告含“已尝试方案”“建议用户操作”“停止原因”三段 | 同上 |
| 同一动作连续失败 2 次不无限循环 | `selftest_replan`：“同动作失败 2 次即停”通过 | `selftest_replan.log` |
| 预览改参不会绕过策略层 | GUI 改的是计划副本；执行时仍走 `_validate` / `policy.validate_plan` | 代码路径 + `selftest_ai_page` 实跑 |
| 修复插件健康卡不新增第 8 个插件 | 健康卡仍为 7 个插件；`selftest_fallback` 8/8 | 历史日志已清理 |
| 真实模型 RePlan 提示词链路 | 临时启动 Ollama、以 `OLLAMA_MODEL=qwen2.5:3b` 探测：模型给出 `AI 重规划`，但只改了羽化、未解决身份不足；系统标记“动作校正”，以 AI 计划为底稿补上 `restore_faces`，策略层 clean | 历史日志已清理 |
| 视频路径同样支持预览 + `plan_override` | 200 帧源视频只处理前 20 帧：成片 20 帧、`verdict=pass`、报告/台账生成 | 历史日志已清理 |

## 5. 本轮实际跑过的命令与结果

```powershell
cd <项目根目录>
.\.venv\Scripts\python.exe -m compileall -q app tools
.\.venv\Scripts\python.exe -m tools.selftest_replan
.\.venv\Scripts\python.exe -m tools.selftest_ai_page
.\.venv\Scripts\python.exe -m tools.selftest_fallback
.\.venv\Scripts\python.exe -m tools.selftest_policy
.\.venv\Scripts\python.exe -m tools.selftest_opt
.\.venv\Scripts\python.exe -m tools.selftest_pipeline
.\.venv\Scripts\python.exe -m tools.selftest_report
.\.venv\Scripts\python.exe -m tools.selftest_resume
.\.venv\Scripts\python.exe -m tools.selftest_micro
.\.venv\Scripts\python.exe -m tools.selftest_tracking
```

结果：

| 测试 | 结果 |
|---|---|
| `compileall` | 通过，退出码 0 |
| `selftest_replan` | **20/20 通过** |
| `selftest_ai_page` | **19/19 通过**，六阶段界面流程，含结果预览/输出检查/成果历史 |
| `selftest_fallback` | **8/8 通过** |
| `selftest_policy` | 全部通过 |
| `selftest_opt` | **32/32 通过** |
| `selftest_pipeline` | 全部通过；阶段顺序、定向返工、视频质评均正常 |
| `selftest_report` | **15/15 通过** |
| `selftest_resume` | **17/17 通过**，24 帧不丢不重 |
| `selftest_micro` | **22/22 通过**；微片 8.57s vs 整片 230.84s，比例 0.04 |
| `selftest_tracking` | **14/14 通过**；全图检测 15/120=12.5%，单帧 23.6ms |

## 6. 证据文件

- 专项日志：`历史测试日志（已清理）`
- GUI 日志：`历史测试日志（已清理）`
- 修复降级：`历史测试日志（已清理）`
- 策略层：`历史测试日志（已清理）`
- 报告/续跑：`历史测试日志（已清理）`、`selftest_resume.log`
- 微片/跟踪：本轮控制台输出；此前完整日志为 `历史测试日志（已清理）`、`历史测试日志（已清理）`
- 成功重规划报告：`历史测试日志（已清理）`
- 连续失败报告：`历史测试日志（已清理）`
- GUI 执行报告：`Outputs/report_20261210_182729.md`
- GUI 完成截图：`历史测试日志（已清理）`
- 模型探测日志：`历史测试日志（已清理）`

## 7. 边界与未验证

1. **不是执行中热改计划**：预览发生在执行前；执行开始后暂停、改指令、重新规划未做。当前“多轮”指失败后基于证据重跑修正计划。
2. **GUI 只开放两个参数**：`threshold` 和 `feather` 可在预览后修改；步骤增删、`only_largest`、修复开关等仍需改计划 JSON 或代码，未做完整表单编辑。
3. **默认模型与已安装模型可能不一致**：项目默认 `qwen3.5:2b`；本机当前安装的是 `qwen3.5:9b`、`qwen2.5:3b`、`qwen2.5:0.5b` 等，没有 `qwen3.5:2b`。该情况下 `available()` 返回不可用，系统按设计回退规则计划；真实 AI 路径用 `OLLAMA_MODEL=qwen2.5:3b` 单独探测通过。部署时应统一默认模型或设置环境变量。
4. **规则修正不能修素材问题**：遮挡、表情突变、目标无脸属于素材事实，规则只写“换素材/换片段”建议。AI 输出若只改无关参数，`restore / sharpness / identity / edge` 会用规则补齐动作；但遮挡/表情/无脸仍无法靠参数根治，不承诺语义最优。
5. **默认 2 轮，不是无限重试**：最多首轮 + 2 轮修正；同一动作连续失败 2 次立即停，避免烧算力。
6. **USM 不是 GFPGAN**：`restore_faces.usm=true` 只是锐化降级，清晰度提升有限；报告会标注 fallback。
7. **多脸 GFPGAN 性能风险**：五人合影在质评失败后触发内部 `retry_swap` 且 `restore=True` 时，单次曾实测约 1018s；重规划专项使用单脸裁图，多脸重规划耗时未作为性能验收。



