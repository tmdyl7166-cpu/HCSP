# Phase E：生成式扩展可行性评估与接入记录

日期：2026-12-23　版本：夜灵 AI Face Studio v6.3.2.1　口径：PASS / FAIL / PARTIAL / BLOCKED / NOT RUN

## E0 结论速览

| 项 | 结论 | 证据 |
|---|---|---|
| FLUX / Wan 本地推理在本机 CPU-only 环境可行性 | **不可行（实测硬件 + 模型清单双重不满足）** | `reports/archive_phaseE/probe_phase_e.json` |
| 本地生成推理后端 | **未接入（NOT IMPLEMENTED）**，界面与工作台如实返回「未接入」原因 | `app/ai/generative.py::LocalGenerativeService.status/generate`；`test_phase_e_cloudgen` 10/10 边界用例 |
| 本地生成模型下载清单 | **存在缺陷（FAIL，已记录未改）**：登记的 6 个直链 HEAD 返回 404/401，且每个组合只登记了主权重 1 个文件，缺 VAE/文本编码器/分片等配套组件 | 探针实测 + HuggingFace API 仓库文件列表 |
| 云端托管生成路径（提交 / 轮询 / 下载 / 重试 / 统计） | **PASS（mock 实测）+ 真实云端 NOT RUN（无 Key）** | `tools/tests/test_phase_e_cloudgen.py` 11/11；`test_image_ai_api + test_generative` 32/32 |
| 镜头计划 / 图生视频 / 多镜头编排依赖底层生成能力 | 底层不可用 → 工作台生成镜头保持「阻塞 + 中文原因」，不产生演示结果 | `app/ai/workbench.py::_run_generative` |

## E1 本机硬件实测（`_probe_phase_e.py`，2026-12-23）

| 指标 | 实测值 |
|---|---|
| 硬件摘要 | 9.8 GB 内存 · 6 核 CPU · VirtualBox Graphics Adapter (WDDM) · 处理器模式 |
| CUDA / 独立显存 | 无（`cuda=false`，`vram_gb=0.0`） |
| 资源分级 | `low`（轻量） |
| 可用内存（探针时刻） | 4053 MB（约 4.0 GB；重型任务运行时曾低至 2.5 GB） |
| D 盘剩余 / 总容量 | 5.4 GB / 9.76 GB |

## E2 本地 FLUX / Wan 可行性判定

`app/core/model_download.py::LOCAL_MODELS` 登记的 3 套组合与最低要求，以及 `hardware.fits_generation()` 在本机的判定：

| 组合 | 组件 | 最低要求 | 建议配置 | 本机判定 | 不满足项 |
|---|---|---|---|---|---|
| 本地 YL 模型 1 | FLUX.2 Klein 4B + Wan 2.2 TI2V-5B | 内存 16GB / 显存 8GB / 磁盘 50GB | 32GB / 12GB / 100GB | 不满足（ok=false） | 内存 9.8<16；无 NVIDIA 加速；磁盘 5.4<50 |
| 本地 YL 模型 2 | FLUX.2 [dev] + Wan 2.2 I2V-14B | 32GB / 16GB / 100GB | 64GB / 24GB / 200GB | 不满足 | 9.8<32；无加速；5.4<100 |
| 本地 YL 模型 3 | FLUX.2 [dev] + Wan2.2-Animate-14B | 32GB / 24GB / 150GB | 64GB / 32GB / 300GB | 不满足 | 9.8<32；无加速；5.4<150 |

**下载清单直链实测（仅 HEAD，不下载）**：

| 组合 | 文件 | 结果 |
|---|---|---|
| 1 | `black-forest-labs/FLUX.2-klein-4b/.../flux2_klein_4b.safetensors` | HTTP 404 |
| 1 | `Wan-AI/Wan2.2-TI2V-5B/.../Wan2.2_TI2V_5B.safetensors` | HTTP 404 |
| 2 | `black-forest-labs/FLUX.2-dev/.../flux2_dev.safetensors` | HTTP 401（gated，需授权） |
| 2 | `Wan-AI/Wan2.2-I2V-14B` 直链 | HTTP 401 |
| 3 | `black-forest-labs/FLUX.2-dev` 同上 | HTTP 401 |
| 3 | `Wan-AI/Wan2.2-Animate-14B/.../Wan2.2_Animate_14B.safetensors` | HTTP 404 |

**HuggingFace 仓库 API 核对**（`/api/models/<repo>`，只读）：

- `black-forest-labs/FLUX.2-klein-4b`（非 gated）：实际权重名为 `flux-2-klein-4b.safetensors`，另含 `text_encoder/model-0000*-of-00002.safetensors`、`transformer/diffusion_pytorch_model.safetensors`、`vae/diffusion_pytorch_model.safetensors` 等，共 25 个文件；
- `Wan-AI/Wan2.2-TI2V-5B`（非 gated）：权重为 `diffusion_pytorch_model-00001-of-00003.safetensors` 等 3 个分片，共 23 个文件；
- `black-forest-labs/FLUX.2-dev`：gated=auto（需授权），权重 `flux2-dev.safetensors` 等 39 个文件；
- `Wan-AI/Wan2.2-Animate-14B`：444 个文件；`Wan-AI/Wan2.2-I2V-14B` 仓库 API 返回 401。

**判定**：即便忽略清单缺陷，本机 9.8GB 内存（可用 2.5–4.0GB）、无 CUDA、磁盘仅剩 5.4GB，与最低 16GB 内存 / 8GB 显存 / 50GB 磁盘差距悬殊；朴素 CPU 推理 4B–14B 扩散模型预计单图需数十分钟、单段视频以小时计且必然 OOM。**本地推理不可行，不接**。按方案第 2 条转入云端托管路径。

## E3 云端托管生成路径（现状 + 本轮补齐）

仓库已有 `app/core/image_ai.py` 的 5 家 API 生成实现（`tools/tests/test_image_ai_api.py` 覆盖）：

| 供应商 | 类型 | 接入方式 | 协议/流程 |
|---|---|---|---|
| YL1API（vidu） | 视频 | `_generate_vidu` | POST `/text2video` 或 `/img2video` 提交 → 轮询 `/tasks/{id}/creations` → 下载结果 mp4 |
| YL2API（gemini） | 图片 | `_generate_gemini` | `generateContent` 内联图片返回 |
| YL3API（gpt） | 图片 | `_generate_gpt` | OpenAI 兼容 `/images/generations`，含 b64 解析 |
| YL4API（alibaba MaaS） | 图片 | `_generate_gpt`（OpenAI 兼容分支） | 同上 |
| YL5API（alibaba_cloud 百炼） | 图片 | `_generate_alibaba_cloud` | 提交异步任务 → 轮询 → 下载（已有 mock 测试覆盖失败分支） |

本轮补齐（Phase E）：

1. **轮询临时故障重试**：`_generate_vidu` 轮询遇网络错误 / 429 / 5xx 时连续重试最多 3 次（`transient` 计数），超过后返回「查询任务失败（已重试 3 次，HTTP xxx）」；非临时错误（401/403/404 等）立即失败，不重试。
2. **用量统计**：所有 `generate_api` 调用（含视频任务成功计 `tasks`、失败记脱敏错误）写入 `Logs/api_usage.json`（Phase D 的 `api_usage`）。
3. **既有超时/失败状态/下载失败** 分支经 mock 实测确认。

**测试 `tools/tests/test_phase_e_cloudgen.py`：Ran 11 tests OK（退出码 0，0.286s）**，日志 `reports/archive_phaseE/test_phase_e_cloudgen.log`：

| 用例 | 覆盖 |
|---|---|
| 01 | 提交 POST `/text2video` → 轮询 processing → success 带 URL → 下载落盘 mp4 且字节一致 |
| 02 | 轮询连续 3 次临时故障（连接错误/502/429）后第 4 次成功 → 整体成功 |
| 03 | 持续 500 → 第 4 次判失败，提示「已重试 3 次」，不无限循环 |
| 04 | 任务 state=failed → 返回「任务失败」 |
| 05 | 超过截止时间 → 返回「任务超时」 |
| 06 | 提交 401 → 「密钥无效」；结果下载抛异常 → 「结果下载失败」 |
| 07 | `generate_api` 失败记入用量（requests=1/failed=1/tasks=0） |
| 10–13 | 生成式边界：未配置时 `status().available=False` 且原因含「未接入」；`generate()` 返回 ok=False/available=False；未知能力（含 `swap_faces`）拒绝；`describe()` 两项能力均不可用 |

回归：`python -m unittest -v tools.tests.test_generative tools.tests.test_image_ai_api` → **Ran 32 tests OK**。

## E4 界面与工作台的真实标注

- `generative.status()` 实测输出（无 Key）：生成式图片 `available=false`，原因「未配置可用的生成式图片服务（需要填写并激活 YL2API/YL3API/YL4API/YL5API 的密钥）；尚未下载本地生成模型，且本地推理后端尚未接入；请到设置页下载模型并使用云端 API 生成」；视频同理（YL1API）。
- `LocalGenerativeService.status()` 恒为 `available=False`，原因明确写「本地推理后端尚未接入（模型文件可下载校验，但本版本不会执行本地生成）」。
- 工作台 `Workbench.generative_status()` / `_run_generative()` 直接读上述状态；不可用时生成镜头返回 `{"ok": False, "available": False, "blocked": True, "message": 原因}`，不会落到演示结果或传统换脸。
- 生成式请求只会路由到 `cloud_api`（已激活的真实云端 API）或 `local_generative`（恒不可用）；传统换脸/修复不在生成式能力清单内。

## E5 未完成 / 遗留

- **本地 FLUX/Wan 推理**：BLOCKED（硬件不满足）+ 未实现（本版本无本地扩散推理后端）。若未来在 ≥16GB 内存 + ≥8GB 显存 + ≥50GB 磁盘的机器上启用，需先重写模型下载清单（正确文件名、分片、VAE/文本编码器、gated 授权说明）再谈推理接入。
- **模型下载清单缺陷**（`app/core/model_download.py::LOCAL_MODELS`）：6 个直链 5 个 404/1 个 401 或 401/404 组合，且只列主权重。本轮未改（改动涉及下载器/清单/界面文案与既有测试），已作为遗留缺陷登记入 Phase G 报告。
- **真实云端生成**：NOT RUN —— 本机无任何真实 API Key；协议与流程由 `test_image_ai_api`（32 项）+ `test_phase_e_cloudgen`（11 项）mock 实测。
- 镜头计划 / 图生视频 / 多镜头编排的生成式镜头：依赖云端 Key 激活后才可用，本机保持「需要外部服务 / 未接入」状态展示。