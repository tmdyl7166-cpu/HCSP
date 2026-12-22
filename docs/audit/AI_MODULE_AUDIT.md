# AI 模块审计（AI_MODULE_AUDIT）

**范围**：`app/ai/{assistant,planner,replanner,policy,toolcall,agent,diagnose,llama_cpp_client,generative}.py`
**结论先行**：AI 模块的“策略边界”实现是扎实的（白名单 + 参数模板 + 审计留痕 + 可执行性校验）；
本次审计发现的主要缺口在**闭环控制**与**生成式能力边界**，已在 v6.3.0 处理。

---

## 一、真实调用链（逐跳确认）

```
UI(ai_page.py)
  └─ assistant.preview_plan / run_image / run_video / resume_video
       ├─ planner.make_plan(request, MaterialFacts, use_ai)   ← 规则优先；use_ai 时才调 llama_cpp_client
       ├─ policy.validate_plan(plan) / ensure_executable(steps) ← 插件必须存在且可用
       ├─ _run_with_replan(max_replans=2)
       │    ├─ _run_image_once / _run_video_once
       │    │    ├─ registry.get(engine_id).run(**params)  ← engines/registry.py
       │    │    ├─ agent.optimize_image(...)              ← 规则闭环 + 可选大模型工具调用
       │    │    │    ├─ pipeline.quality_loop.run_quality_loop
       │    │    │    └─ toolcall.execute_tool → policy.sanitize_params → registry.get(...).run
       │    │    └─ quality_assessment / ledger / report
       │    └─ replanner.classify / planner.replan            ← 失败证据 → 新计划
       └─ _write_report / compare 图 / resume_*.json
```

1. **用户输入如何进入 AI 系统**：UI 把需求文本 + 素材路径交给 `assistant.run_image/run_video`；
   文本不做代码解释，只作为 `planner` 的关键词解析输入（`planner.background_step`、`_wants_*` 等）。
2. **如何转换成内部任务**：`MaterialFacts`（尺寸/人脸数/清晰度/姿态…）+ `request` →
   `planner.make_plan()` 生成 `Plan(summary, steps=[PlanStep(engine, params)], threshold)`；
   规则解析不依赖大模型，大模型只在 `use_ai=True` 且本机 `llama_cpp_client.available()` 时参与。
3. **AI 如何选择工具**：大模型只看到 `policy.SPECS` 白名单内的工具与参数说明
   （`toolcall.tool_schemas()/describe_tools()`）；`planner` 侧走 `registry.describe_all()` 的可用性。
4. **工具调用是否真正执行**：`toolcall.execute_tool` 先 `policy.sanitize_params`，再
   `registry.get(id).available()`，最后 `eng.run(...)`；不可用/未知/参数非法都会返回
   `ok=False` 与中文原因，不会“假装执行成功”。
5. **执行结果如何返回**：`ToolContext`（图像数组、history、quality）→ `agent.optimize_image`
   返回 `image/quality/score/actions/notes/tool_calls/quality_loop`；上层写入报告与台账。
6. **是否存在“调用成功但没完成任务”**：检查 `toolcall._summary` 与 `changed` 标记——
   `changed` 只在引擎返回新图像且工具属于变更类（blend/restore/background）时为真；
   `quality_loop` 只在复评分数变好时才采纳。**未发现**“返回成功但图像未变”的路径。
7. **是否存在重复执行 / 无限循环 / 错误重试**：
   - `_run_with_replan`：最多 `max_replans+1` 轮；同一动作连续失败 2 次即停（`streak`）。
   - v6.2 的 `agent.optimize_image` 规则循环：受 `max_rounds` 限制，但**没有耗时预算、
     没有连续失败上限、失败原因只记在 notes**（本次审计问题 AI-1）。
   - v6.3.0：统一改走 `pipeline.quality_loop`，新增 `max_seconds / max_no_improve /
     max_failures / tried 去重`，测试覆盖（`tools/tests/test_quality_loop.py` 9 项）。
8. **AI 是否根据执行结果调整下一步**：`replanner.FailureFacts → planner.replan` 会带
   失败原因/已试参数重规划；`quality_loop` 每轮重新 `evaluate` 再选策略。
9. **是否存在只展示不执行的接口**：`ai_page` 的“AI 优化”调用 `agent.optimize_image/optimize_file`
   （真实执行）；`generative.py` 是**新增**的生成式接口，未配置时明确返回不可用，
   不会把换脸包装成“文生图/文生视频”。

---

## 二、发现的问题

| 编号 | 级别 | 位置 | 问题 | 处理 |
| --- | --- | --- | --- | --- |
| AI-1 | P2 | `ai/agent.py::optimize_image` | 规则优化内联循环缺少耗时预算/连续失败上限/结构化过程记录；`ai_optimize` 失败原因只拼进 notes | v6.3.0 抽出 `pipeline/quality_loop.py` 并接入；返回新增 `quality_loop` 报告 |
| AI-2 | P2 | `ai/agent.py` | 与 `assistant` 返工逻辑风格不一致（一处有台账，一处只有 notes） | 闭环结果提供 `report()`（steps/score/stopped_reason/failures） |
| AI-3 | P2 | `ai/`（缺生成式接口） | 没有“生成式图片/视频”的服务抽象，容易被误当作换脸能力 | 新增 `ai/generative.py`：能力枚举、服务注册、状态查询、明确不可用原因 |
| AI-4 | P3 | `ai/planner.py` / `replanner.py` | 规则解析覆盖关键词有限，未知需求退回“标准流程” | 保留（有测试 `selftest_policy` / `selftest_replan`），文档说明 |
| AI-5 | P3 | `ai/llama_cpp_client.py` | 基础分析 AI 依赖用户机器下载/安装，缺失时全部功能降级为规则 | 既有设计，保留；`available()` 已如实返回原因 |
| AI-6 | P3 | `ai/assistant.py` | 单文件 2.8k 行，图片/视频两条链路 + 报告混在一起 | 记录技术债，不在本版拆分 |

---

## 三、安全边界复核（与 `policy.py` 一致）

- 工具白名单：`AGENT_TOOLS = (detect_faces, evaluate_quality, blend_fusion, restore_faces, replace_background)`；
  `execute_tool` 对白名单外名称直接拒绝。
- 参数模板：`policy.SPECS` 写死类型/范围；`_FORBIDDEN_PREFIX` 拦截 `cmd/path/file/url/token/key/...`；
  `_DANGEROUS_VALUE` 拦截 `powershell`、`cmd.exe`、`http(s)://`、盘符路径等字符串。
- 计划对象：`policy.validate_plan` 在首次计划与重规划后都会检查插件是否存在且可用。
- 审计留痕：`Audit(blocked/adjusted/dropped/unknown_plan_keys)` 写入 `tool_calls` 与报告。

**未发现**大模型输出能绕过策略层直接触达文件系统、子进程或网络的路径。

---

## 四、v6.3.0 之后的验证

- `tools/tests/test_quality_loop.py`：9 项（含 `AgentOptimizeTest` 验证 `optimize_image` 契约不变）。
- `tools/tests/test_generative.py`：6 项（默认服务诚实不可用、未知能力不返回成功、传统换脸不在生成式清单）。
- 既有：`tools/selftest_policy.py` 14 项、`selftest_replan.py`、`selftest_retry_auto.py`（见 `reports/`）。

---

## 五、v6.3.2.1 工作台整改补充

- `ai/workbench.py`：删除重复 `_checkpoint()`；恢复 `executor_accepts_cancel()` 与 `_cancel_predicate()`；
  `default_executor(shot, project, cancel=None)` 支持启动前取消并返回 `cancelled=True`；
  `_execute_shot()` 对 2/3 参数执行器按签名调用，取消结果保持 `pending`、不记失败；
  手动返工清理遗留取消标记，自动返工沿用只读取消判据。
- 交付校验：`verify_output_file()` 支持显式总帧数/帧率；`deliver()` 无已完成镜头时明确抛出 `WorkbenchError`；
  最终成片复验使用全部镜头总帧数；`reconcile_after_load()` 直接校验拼接成片与报告一致性。
- 镜头状态补充 `cancelled/interrupted/save_failed`；重载时 `running → interrupted`；历史记录包含镜头/任务/错误/输出。
- 验证：`test_ai_workbench` 8 项、`test_workbench_flow` 31 项、`test_workbench_ui` 6 项全部通过
  （测试替身执行器/生成式；输出文件为真实可解码临时文件）。
- 限制：生成式本地 FLUX/Wan 仍未接入推理后端；生成式服务不可用时镜头保持 `blocked`，不回退换脸。
