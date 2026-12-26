# app/ai/ AI 规划层

> 职责：理解需求、分析素材、产出任务计划与工具调用建议、执行后重规划。**不负责判定任务成功**。

## 1. 模块分工（13 个 .py）

| 模块 | 作用 |
| --- | --- |
| `planner.py` | 生成初始执行计划 |
| `replanner.py` | 失败/质量问题后的重规划 |
| `policy.py` | 计划与参数的策略校验（越界、不可行、危险操作拦截） |
| `toolcall.py` | 工具调用建议与参数组织 |
| `workbench.py` / `workbench_runner.py` | AI 工作台的编排与执行 |
| `agent.py` / `assistant.py` | 对话式入口与助手逻辑 |
| `cloud_llm.py` / `llama_cpp_client.py` | 云端 API 与本地 llama.cpp 客户端 |
| `generative.py` | 图像/视频生成调用 |
| `diagnose.py` | 失败归因与诊断建议 |

## 2. 权责边界

- AI 输出的是**计划**，实际执行由 `app/core/` 与 `app/engines/` 完成；
- 任务是否成功由质量检查与文件校验判定（见《逻辑设计说明书》§六），AI 不得写入成功状态；
- 任何 AI 生成的参数都要过 `policy.py`，不得绕过。

## 3. 验证

```powershell
python -m tools.test_runner --suite ai
python tools/selftest_ai_presets.py      # 预设与降级路径自检
```

## 4. 相关文档

- 执行逻辑与状态机：根《逻辑设计说明书.md》§六、§七
- API 配置：`docs/API_CONFIGURATION.md`
- 本地模型预设：`docs/user/本地模型预设与安装.md`
