# Phase D：API 中心与工作台闭环记录

日期：2026-12-23　版本：夜灵 AI Face Studio v6.3.2.1　口径：PASS / FAIL / PARTIAL / BLOCKED / NOT RUN（以实测证据为准）

## D0 结论速览

| 项 | 结果 | 说明 |
|---|---|---|
| 统一供应商配置中心（类型/超时/重试/并发/默认角色） | PASS | `app/core/api_providers.py`；5 家供应商全部纳入，默认角色互斥且可关闭、可重置 |
| 密钥解析顺序（环境变量优先 → DPAPI 加密存储） | PASS | `resolve_key()` 返回 `(secret, env/encrypted/none)`；单测 `test_03` |
| 用量统计（请求/成功/失败/Token/任务/最近错误脱敏） | PASS | `app/core/api_usage.py` → `Logs/api_usage.json` 原子写；坏文件返回空快照 |
| 云端 LLM 适配（OpenAI 兼容 + Gemini 原生，含图片输入） | PASS（回环 mock） | `app/ai/cloud_llm.py::chat`；真实云端调用 **NOT RUN**（本机无真实密钥，测试不消耗额度） |
| 五级状态测试（地址/Key/模型权限/文字推理/图片理解） | PASS（回环 mock） | `probe_levels()` 全通、模型不允许、坏 Key、断网、无密钥、非回环 http 拦截 6 类分支均测 |
| 云端失败/未配置 → 本地 llama.cpp 回退 | PASS | `chat_with_fallback` / `generate_json_with_fallback`；本地调用以 mock 验证调用参数与回退路径 |
| 工作台规划接入云端（planner） | PASS | `planner.make_plan` 在本地模型不可用但云端默认 LLM 可用时也能进入 AI 分支；云端返回非 JSON 自动回退本地 |
| 作图生成接入用量 | PASS | `image_ai.generate_api` 包一层记录请求/成功/任务；`_generate_api_impl` 保留原逻辑 |
| 引擎注册元数据补齐 | PASS | `EngineSpec` 新增 8 个声明字段，8 个内置引擎全部声明并出现在 `describe()` |
| 真实 API Key 端到端（真实作图/真实文字推理） | NOT RUN | 需用户自备有效密钥；本机未配置任何真实云端密钥 |

## D1 配置中心 `app/core/api_providers.py`

- 字段：`ProviderConfig`（key/label/provider/vendor/kind/base_url/model/llm_model/key_setting/auth/probe_path/timeout_s/max_retries/concurrency/default_image/default_video/default_llm/docs_url/note/key_source）。
- 默认角色归属存放在设置键 `api_provider_configs._owners`：出厂 `image=YL3API、video=YL1API、llm=YL2API`；`update_config(default_x=True)` 只修改归属，不再给其他供应商写入假的 False 覆盖；`reset_config(key)` 把归属回退到出厂默认（该缺陷为单测 `test_02` 首轮 FAIL 暴露后修复）。
- 边界：`timeout_s` 3–600、`max_retries` 0–5、`concurrency` 1–8；未知字段、模型名含空白、未知 key 均返回中文拒绝且不写设置。
- 基础 URL / 模型 / DPAPI 密钥继续复用 `image_ai` 既有设置键，不迁移不破坏旧配置；`migrate_from_image_ai()` 只补缺省字段并输出 `legacy` 只读概览。
- 环境变量 `HCSP_API_KEY_<KEY>`（如 `HCSP_API_KEY_YL3API`）优先于加密存储，避免部署时把密钥写进 Settings。

## D2 用量统计 `app/core/api_usage.py`

- 存储：`Logs/api_usage.json`（临时文件 + `os.replace` 原子写；目录随 `HCSP_HOME` 解耦）。
- 字段：`requests / ok / failed / tokens_in / tokens_out / tasks / last_error / last_at / last_kind`。
- 脱敏：`_SECRET_RE` 把 `Bearer/Token/api_key/key` 后的长串替换为 `***`，错误摘要截断 200 字；单测断言密钥原文不出现在 `last_error`。
- 健壮性：文件损坏时 `snapshot()` 返回空快照不抛异常（单测 `test_04` 实测）。
- 写入点：`cloud_llm.chat`（chat）、`probe_levels`（probe_key/probe_model/probe_text/probe_vision）、`chat_with_fallback`/`generate_json_with_fallback`（task）、`image_ai.generate_api`（image_generate，成功记 task）。

## D3 云端 LLM 适配 `app/ai/cloud_llm.py`

- `chat(provider_key, messages, base_url=…, model=…, timeout=…, max_tokens=…, temperature=…, max_retries=…)`：
  - OpenAI 兼容（YL3 gpt、YL4 alibaba MaaS）：`POST {base}/chat/completions`，Bearer 鉴权，解析 `choices[0].message.content` 与 `usage`；
  - Gemini 原生（YL2）：`POST {base}/models/{model}:generateContent`，`x-goog-api-key`，支持 `systemInstruction`、`contents`、`image_url data:` → `inline_data`，解析 `usageMetadata`；
  - 可重试判定：网络错误 / 429 / 5xx；404 模型不存在不重试；重试用尽/不可重试抛 `CloudLLMError`（中文、已脱敏）。
  - YL1API（vidu）/ YL5API（阿里云百炼作图）在 `UNSUPPORTED_LLM` 中明确拒绝并给出改用建议，不伪装成已接入文字模型。
- `probe_levels(provider_key, secret=None, base_url=…, model=…, timeout=…)`：每级 `{level, id, name, ok, detail}`，失败后续级返回「前一级未通过，未继续测试」，最终 `message` 指出第几级未通过及原因。
  - 修复记录：初版第 ③④⑤ 级沿用 `cfg.base_url` 默认官方地址，测试中实际访问了真实 api.openai.com（返回 401）；已在 `base` 解析后回写 `cfg.base_url = base`，确保五级统一走本次测试地址。测试仍以回环 mock 完成，无真实密钥、无额度消耗。
  - 第 ③ 级：gpt/alibaba 先 `GET {base}/models` 匹配模型名（支持 `org/model` 后缀与包含匹配）；网关不提供列表时用 1-token 最小请求探测（400/403/404 且含 model 判无权限）；gemini 用 `GET {base}/models` 归一化比较。
- `generate_json_with_fallback(prompt, system="", *, model=None, timeout=None, temperature=0.15, num_predict=None)`：默认 LLM 可用 → 云端 `chat` → 解析 JSON（去 ```json 包裹、截首尾大括号）；未配置/失败/非 JSON → 本地 `llama_cpp_client.generate_json`（与原行为一致）。
- `llm_available()`：判断默认 LLM 供应商可解析到密钥且未被列入不支持集合。

## D4 工作台闭环接入

- `app/ai/planner.py::make_plan`：进入 AI 分支的条件由「本地模型可用」扩为「本地可用 **或** `cloud_llm.llm_available()`」；生成调用改为 `cloud_llm.generate_json_with_fallback(...)`。本地模型不可用且无云端默认时行为不变（规则计划）。
- 其余文本调用点（`agent.py`、`diagnose.py`、`replanner.py`）仍走本地 `generate_json`，未逐一替换 —— 云端适配层已就绪，属**保守未改点**，不是假实现。

## D5 引擎注册表声明项

- `app/engines/base.py::EngineSpec` 新增（全部带默认值，旧外部插件不受影响）：`requires_api_key / hardware / memory_mb / concurrency / timeout_s / cancellable / error_format / recoverable`；`Engine.describe()` 原样输出。
- `app/engines/registry.py` 8 个内置引擎全部声明（`requires_api_key=False`）：

| 引擎 | hardware | memory_mb | timeout_s | cancellable |
|---|---|---|---|---|
| detect_faces | cpu+gpu | 200 | 30 | False |
| embed_identity | cpu+gpu | 700 | 30 | False |
| swap_faces | cpu+gpu | 900 | 0（按检查点取消） | True |
| restore_faces | cpu+gpu | 700 | 0（按检查点取消） | True |
| blend_fusion | cpu | 120 | 10 | False |
| replace_background | cpu | 300 | 60 | False |
| track_faces | cpu | 30 | 10 | False |
| evaluate_quality | cpu+gpu | 600 | 30 | False |

> memory_mb 为按模型体积/推理峰值给出的规划估算值，非本轮实测；`recoverable=True` 表示均可在工作台单步重跑。

## D6 测试与证据

新增测试 `tools/tests/test_api_center.py`（15 个用例，进程内 `ThreadingHTTPServer` 回环 mock，Settings/Logs 写入临时 `HCSP_HOME` 沙箱，测试结束清理）：**Ran 15 tests … OK（退出码 0）**，日志 `reports/test_api_center.log`。

| # | 用例 | 断言要点 |
|---|---|---|
| 01 | registry_defaults | 5 家顺序/默认角色/类型/摘要文案 |
| 02 | update_limits_and_exclusive_default | 上下限夹紧、默认图像互斥、非法字段/空白模型名拒绝、重置回默认归属 |
| 03 | env_key_priority | 环境变量优先且来源标 `env`；移除后 `none` |
| 04 | usage_record_and_sanitize | 计数累加、Token、脱敏、文件落盘沙箱内、摘要、坏 JSON 容错 |
| 05 | openai_chat_and_usage | 回环 `/v1/chat/completions` 文本+Token 计数 |
| 06 | gemini_native_text_and_vision | 原生文本、data URL 图片 → `inline_data` 回复 |
| 07 | retry_then_success_and_errors | 500 重试一次成功 attempts=2；404 不重试；YL1 拒绝；YL4 无密钥中文提示 |
| 08 | fallback_to_local_llama | 无密钥回退本地（mock `llama.chat` 参数校验）；云端成功不走本地并记 task |
| 09 | probe_levels_openai_full_pass | 五级全通、用量≥4 次 |
| 10 | probe_levels_gemini_full_pass | 五级 id 齐全全通 |
| 11 | probe_levels_model_not_allowed | 第 3 级失败含模型名，4/5 级「前一级未通过」 |
| 12 | probe_levels_bad_key_and_unreachable | 坏 Key 第 2 级失败且不回显密钥；端口不可达第 1 级失败；空密钥提示；非回环 http 被拦 |
| 13 | image_generate_usage_hook | 未配置失败记 failed；mock 成功记 ok+tasks |
| 14 | engine_registry_metadata | 8 引擎 8 字段齐全、memory_mb>0、swap/restore cancellable |
| 15 | generate_json_with_fallback_and_planner | 云端 JSON 成功；非 JSON 回退本地；本地不可用但云端可用时 planner 仍进入 AI 分支 |

回归（日志在 `reports/regD_*.log`、`reports/regD2_*.log`）：

| 套件 | 结果 |
|---|---|
| tools.tests.test_image_ai_api + test_workbench_flow（`python -m unittest`） | Ran 57 tests OK，退出码 0 |
| tools.tests.test_ai_workbench | Ran 8 tests OK，退出码 0 |
| tools.tests.test_model_service | Ran 9 tests OK，退出码 0 |
| tools.selftest_v623 | 24/24 通过 |
| tools.selftest_v621 | 16/16 通过 |
| tools.selftest_v625 | 40/40 通过 |
| tools.selftest_policy | 全部通过（13 个 app/ai 文件无命令执行入口） |
| tools.selftest_replan（planner 改动后复跑） | 20/20 通过 |

## D7 未覆盖 / 风险

- 真实云端（OpenAI / Gemini / MaaS）端到端 **NOT RUN**：本机无有效密钥；所有云端行为均由回环 mock 验证协议、解析、错误分类、重试与用量。首次使用真实 Key 时建议先在设置页做五级测试。
- `agent.py` / `diagnose.py` / `replanner.py` 三个文本调用点未替换为云端优先（保持原本地行为）。
- 设置页未新增用量展示控件（`api_usage.summary_line()` 已可供界面/工具后续直接调用）。