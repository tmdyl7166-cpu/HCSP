# 第二阶段：模型管理与基础 AI 环境验收报告（WIN-002 / 003 / 004 · P0）

- 验收时间：2026-12-24（UTC+8）
- 工程根：`D:\A\HCSP`；HEAD `e78c4fd`；Python 3.12.10 x64（`.venv`）
- 验收链路：文件完整性 → 哈希验证 → 许可验证 → 模型加载 → Session 创建 → 输入输出匹配 → 实际推理
- 证据文件：`model_probe.json`（基础模型实测）、`ai_generation_status.json`（分析/生成式 AI 分界）、`inswapper_probe_output.jpg`、`gfpgan_probe_output.jpg`

## 0. 结论摘要

| 验收面 | 结论 | 证据 |
| --- | --- | --- |
| 4 个核心人脸模型（YuNet/ArcFace/InSwapper/GFPGAN）+ EMAP + OpenCV DNN | **可加载、可推理，实测通过** | `model_probe.json` → `inference` |
| 模型哈希工具根目录计算错误 | **已修复**（`parents[1]` → `parents[2]`，3 个脚本） | `git diff`；`--check` 复跑通过定位 |
| 模型哈希可信来源 | **未闭合（P0 缺口）**：4 个核心模型清单 `sha256` 全空，无官方发布目录哈希回填；本地重算只能做 TOFU 基线 | `model_probe.json` → `models[].sha256` |
| 基础分析 AI（Qwen3-VL / llama.cpp） | **不可用（未安装运行时与权重）**，文字/视觉推理均未就绪 | `ai_generation_status.json` → `llama_local` |
| 云端作图 AI（5 类 API） | **后端代码齐备，但本机无已验证密钥，未激活，未做真实生成** | `ai_generation_status.json` → `cloud_image_api` |
| 本地 FLUX / Wan 生成模型 | **不可用**：权重目录为空、无本地扩散推理后端，统一登记 `available=False` | `ai_generation_status.json` → `local_generation` |
| 生成式可用性分界 | 代码已把"已下载/已登记"与"真正可执行生成"分开；未接后端的本地模型不显示为可用生成模型 | `app/core/model_service.py` `_generation_record`；`image_ai.readiness` |

> 判定：**核心人脸合成链路在 CPU 提供程序下真实跑通；生成式 AI 全部处于"未就绪"，不得在界面或台账中标记为可生成。** 可信哈希缺口在对外发布/离线打包前必须闭合。

## 1. 运行时环境（实测）

| 项 | 值 |
| --- | --- |
| ONNX Runtime | 1.32.0 |
| 可用 Provider | `AzureExecutionProvider`, `CPUExecutionProvider`（无 CUDA / DirectML，虚拟机虚拟 GPU） |
| OpenCV | 4.14.0；NumPy 2.5.5 |
| 实际推理 Provider | CPU（本机无 GPU 提供程序，自动回退 CPU） |
| Python | 3.12.10；CPU 逻辑核 6 |
| `llama_cpp` Python 包 | 不可导入（`find_spec=False`） |

## 2. 基础人脸模型逐项实测

统一状态字段：模型名称 / 版本 / 实际路径 / SHA256 / 许可证状态 / 安装状态 / 加载状态 / 运行状态 / Provider / 设备信息 / 失败原因。

### 2.1 清单与完整性（静态）

| 模型 | 版本 | 实际文件路径 | 体积（字节） | 清单 SHA256 | 本地 SHA256（TOFU 基线） | 许可状态 | 安装 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| YuNet | v1 | `Models/face_detection_yunet_2023mar.onnx` | 232,589 | 空 | 见 `model_probe.json` | ok（OpenCV Zoo） | 是 |
| ArcFace | v1 | `Models/insightface/arcface_w600k_r50.onnx` | 174,388,474 | 空 | 见 `model_probe.json` | ok（InsightFace 预训练，非商业研究） | 是 |
| InSwapper | v1 | `Models/inswapper_128.onnx` | 555,303,150 | 空 | 见 `model_probe.json` | ok（InsightFace inswapper，非商业研究） | 是 |
| EMAP | v1 | `Models/inswapper_emap.npy` | 1,048,704 | （清单未登记哈希） | 见探针 | 随 inswapper | 是 |
| GFPGAN | v1 | `Models/gfpgan_1.4.onnx` | 340,299,087 | 空 | 见 `model_probe.json` | ok（GFPGAN，以官方页面为准） | 是 |
| OpenCV DNN | — | `Models/opencv_faces/deploy.prototxt` + `res10_300x300_ssd_iter_140000.caffemodel` | 28,104 / 10,666,211 | — | — | — | 是 |

> 许可阻断规则核对：`model_block_reason` 仅对 `blocked=true / license_changed / license_missing` 阻断；`non_commercial / restricted` 不误判为不可用。本批 4 个核心模型 `block_reason` 均为空，未被许可阻断。

### 2.2 实际推理结果（真实图片：`assets/demo/source_face.jpg`、`target_group.jpg`）

| 模型 | 实测项 | 结果 | 判定 |
| --- | --- | --- | --- |
| YuNet | 人脸检测 | 检出 1 脸，置信度 0.9406，5×2 关键点，数值有限 | PASS |
| ArcFace | 身份特征向量 | 维度 512，有限值，L2 范数 1.0；两次提取复用同一 Session | PASS |
| InSwapper | 换脸出图 | 输出 900×1600×3 uint8，有限值，交换 5 张脸；与目标图均值绝对差 0.4633；出图留证 `inswapper_probe_output.jpg` | PASS |
| EMAP | 身份映射结构 | shape `(512, 512)`，float32，有限值，min/max 在数值域内 | PASS |
| GFPGAN | 人脸修复前后对比 | 修复会话已加载；人脸 ROI 均值绝对差 4.108；无恢复错误；出图留证 `gfpgan_probe_output.jpg` | PASS（已加载真实修复会话，非 USM 降级） |
| OpenCV DNN | 兼容检测推理 | 网络加载成功，检测输出 `1×1×200×7`，有限值，>0.5 置信人脸 5 个 | PASS |

- 引擎状态（加载后）：`swap_ready=True`，backend `onnxruntime`，device `CPU`，provider `CPUExecutionProvider`。
- 会话复用：ArcFace 第二次提取命中同一 Session；`session_count_after` 与 `session_count_after_reload` 与探针 JSON 一致。

## 3. 哈希工具修复（本次代码改动）

### 3.1 问题复现

脚本位于 `tools/model_management/`，旧代码 `ROOT = Path(__file__).resolve().parents[1]` 解析到 `tools/`，导致：

- `stamp_model_hashes --check` → 找 `D:\A\HCSP\tools\Models\versions.json`（不存在，退出码 2）
- `stamp_vendor_hash --check` → 找 `D:\A\HCSP\tools\vendor\...`
- `backfill_model_hashes` → 找 `D:\A\HCSP\tools\Models\versions.json`

### 3.2 修复内容（最小改动，3 个脚本同型问题）

| 文件 | 改动 |
| --- | --- |
| `tools/model_management/stamp_model_hashes.py:20` | `parents[1]` → `parents[2]` |
| `tools/model_management/stamp_vendor_hash.py:22` | `parents[1]` → `parents[2]` |
| `tools/model_management/backfill_model_hashes.py:20` | `parents[1]` → `parents[2]` |

### 3.3 修复后实测

- `python -m tools.model_management.stamp_model_hashes --check`：**已定位到工程根 `Models/versions.json`**；退出码 1 系内容级发现（4 个模型 `sha256` 为空），不再是路径崩溃。
- `python -m tools.model_management.stamp_vendor_hash --check`：**PASS**（虚拟摄像头 DLL 哈希与清单一致）。
- `python -m tools.model_management.backfill_model_hashes`（只读）：正确计算 4 个本地摘要。
- `python -m tools.quality_gates.verify_bundled_assets`：35/43 通过；8 项 FAIL 全部因 4 个核心模型清单哈希为空（体积一致），其余 ffmpeg / OBS DLL / 内置资源 / 证书 / 图标 / spec 收集 / 运行时不联网策略全部 PASS。
- `python -m tools.quality_gates.static_check`：错误 0，警告 47（与第一阶段基线一致，无新增错误）。

### 3.4 可信哈希来源缺口（P0，未闭合）

- 现状：`Models/versions.json` 4 个核心模型 `sha256=""`；`model_download` 写入的哈希来源标记为 `download_observed`（下载时本地自算），可信标记 `trusted_catalog` 当前**无来源填充路径**。
- 风险：本地重算哈希只能建立"此后发现替换/损坏"的 TOFU 基线，**不能证明模型与官方发布一致**；若文件已被替换或损坏后再重算写入，会掩盖问题。
- 要求（发布前必须闭合）：从官方发布页（versions.json 中已登记的 GitHub opencv_zoo / facefusion-assets releases）取得官方 digest 回填，并标记 `hash_source=trusted_catalog`；`verify(require_hash=True)` 仅对可信目录哈希判通过。
- 本次未执行 `backfill --write`：避免把本地自算摘要写成"可信哈希"。

> 遗留观察（未改）：`stamp_vendor_hash.py:19` 的 `sys.path.insert` 仍为 `dirname(dirname(__file__))`（指向 `tools/`），当前靠 `python -m` 把工程根加入 `sys.path` 才正常；非 `__main__` 方式调用时存在导入隐患，列入 P1 观察项。

## 4. 边界用例实测

| 用例 | 实测方式 | 结果 | 判定 |
| --- | --- | --- | --- |
| 文件缺失 | 对不存在版本调 `verify_file` | 抛 `ModelError: 文件不存在：…` | PASS（按预期拦截） |
| 文件损坏 | 截断 Yunet ONNX 前 4KB 到 `.tmp/corrupt_yunet.onnx`，调 `_build` | 抛 `OpenCV: Could not parse ONNX model` | PASS（截断文件被拒绝加载） |
| 文件被删除 | 同"文件缺失"路径 | 未安装/不可用，状态落 `installed=false` | PASS |
| 版本不兼容 | `swap_model("arcface", "v999_not_exist")` | `ok=False`，失败回滚，不切坏当前模型 | PASS |
| CPU Provider 回退 | 本机无 CUDA/DirectML | 自动落到 `CPUExecutionProvider`，会话正常创建 | PASS（本机实测） |
| 运行中切换模型 | 仅以不存在版本验证失败回滚 | 回滚成功 | 部分通过；同一模型族双版本真实热切换需第二份权重，当前目录每模型仅一份 |
| Session 释放 | `release_sessions()` → 再 `ensure_loaded()` | 释放后会话数归零，重新加载成功 | PASS |
| 多任务复用同一模型 | 两次 ArcFace 提取 | 复用同一 Session 对象 | PASS |
| CUDA Provider 加载失败 | 本机无 CUDA 运行时 | **NOT RUN**：虚拟机虚拟 GPU，未实测 GPU 路径；降级链路见 `ModelManager._provider_candidates` | 未执行（如实标注） |
| 显存不足 | 本机无独立显存 | **NOT RUN**：未实测 OOM 分支；运行期兜底见 `SwapEngine._swap_impl` 的 restore 异常保护与会话回滚 | 未执行（如实标注） |

## 5. 基础分析 AI 与生成式 AI 分界

### 5.1 Qwen3-VL 基础分析（llama.cpp）—— 不可用

`get_status(verify_hash=False, check_server=False, probe_inference=False)` 实测：

| 检查项 | 实测值 |
| --- | --- |
| 运行时（llama-server.exe，`Models/llama/runtime/b13597`） | 未安装，`runtime_installed=false` |
| 主模型 `Qwen3VL-2B-Instruct-Q4_K_M.gguf` | 不存在，`model_file_exists=false` |
| 视觉投影 `mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf` | 不存在，`mmproj_exists=false` |
| 本地服务 | 未运行，`server_running=false` |
| 文字推理就绪 | `text_inference_ready=false` |
| 视觉推理就绪 | `vision_inference_ready=false` |
| `Models/llama/` 目录 | 不存在 |

- 未执行视觉输入与结构化输出推理：运行时/主模型/mmproj 三要素均缺，探针按设计不启动。
- 与"已登记"区分：`Settings/app.json` 中 `ai_analysis_installed=false`、`ai_analysis_model=qwen3-vl-2b`，属待安装，不代表可分析。

### 5.2 云端作图 AI —— 后端齐备，本机未激活

| 接口 | Provider | 默认模型 | 密钥 | 已验证激活 | 就绪判定 |
| --- | --- | --- | --- | --- | --- |
| YL1API | Vidu | viduq1 | 未设置 | 否 | 未填密钥 |
| YL2API | Google Gemini | gemini-2.5-flash-image | 未设置 | 否 | 未填密钥 |
| YL3API | OpenAI GPT | gpt-image-1 | 未设置 | 否 | 未填密钥 |
| YL4API | 阿里云 MaaS (AntDigital) | qwen-image | 未设置 | 否 | 未填密钥 |
| YL5API | 阿里云百炼 Model Studio | qwen-image | 未设置 | 否 | 未填密钥 |

- 后端代码：只读密钥探针 `probe_api`（GET `/subjects`、`/models`，OpenAI 兼容回退最小 chat 请求）与真实生成 `generate_api`（Vidu 异步轮询 / Gemini inlineData / DashScope 异步任务 / OpenAI 兼容 images/generations）均已实现。
- 本机 `Settings/app.json`：5 类密钥字段为空，`image_ai_api_verified` 全 false；**未发起扣费的真实生成**。云图生成验证需先填入有效密钥并通过只读探针，再做一次真实出图留证（属后续 P0 验收项）。
- 当前选中：`image_ai_type=local`，`image_ai_selected=本地YL模型1`（见 5.3，本地模型不可用）。

### 5.3 本地 FLUX / Wan —— 无权重、无推理后端

| 登记项 | 组件 | 目录 | 权重 | 本地后端 | 状态 |
| --- | --- | --- | --- | --- | --- |
| 本地 YL 模型 1 | FLUX.2 Klein 4B + Wan 2.2 TI2V-5B | `Models/generation/flux_klein_4b/` | 缺失（safetensors 未下载） | 无（app 内无 torch / diffusers / safetensors 加载器，仅下载清单字符串） | `installed=false, available=false` |
| 本地 YL 模型 2 | FLUX.2 [dev] + Wan 2.2 I2V-14B | `Models/generation/flux_dev_i2v_14b/` | 缺失 | 无 | `installed=false, available=false` |
| 本地 YL 模型 3 | FLUX.2 [dev] + Wan2.2-Animate-14B | `Models/generation/flux_dev_animate_14b/` | 缺失 | 无 | `installed=false, available=false` |

- `model_service._generation_record()` 对本地生成模型统一硬编码 `available=False`，原因："模型权重已存在，但未接入本地推理后端，不能执行生成"。
- `image_ai.readiness()` 对本地模型：即使权重存在，也返回"权重文件存在，但本地生成推理后端未接入，不能用于图片或视频生成"。
- 统一服务视图：`total=7, installed=4, available=4, missing=3`；4 个可用项全部为核心人脸模型，3 个生成项缺失且不可用。

### 5.4 AI 工作台闭环

- 现状：工作台调用云图走 `generate_api`（需已激活密钥）；调用本地生成无后端实现。在当前无密钥、无本地后端的条件下，**工作台无法返回真实生成文件**。
- 产品决策（与用户要求一致）：未接入推理后端的本地模型不得显示为可用生成模型；后续要么真正接入后端，要么明确标记"尚不可运行"，不能只做下载与展示。

## 6. 缺口清单与下一步

| 编号 | 缺口 | 级别 | 闭合方式 |
| --- | --- | --- | --- |
| G2-1 | 4 个核心模型清单哈希为空，无可信发布目录哈希 | P0 | 取官方 digest 回填并标记 `trusted_catalog`，`verify(require_hash=True)` 通过后再打包/发布 |
| G2-2 | Qwen3-VL 运行时 + 主模型 + mmproj 未安装，文字/视觉推理未就绪 | P0（依赖安装） | 经既有入口 `python -m tools.model_management.fetch_models --all` 或 llama 安装流程补齐；完成后跑 `get_status(probe_inference=True)` 取证 |
| G2-3 | 云端 5 类 API 无已验证密钥，真实生成未测 | P0（依赖密钥） | 填入有效密钥 → 只读探针通过 → 一次真实出图留证 |
| G2-4 | 本地 FLUX/Wan 无扩散推理后端 | P0（产品/工程） | 接入真实后端（torch/diffusers 等）后开放生成；否则界面保持"不可运行"标记 |
| G2-5 | CUDA 失败回退 / 显存不足分支未在本机实测 | P1 | 在带 GPU 环境补测；当前仅代码路径核对 |
| G2-6 | `stamp_vendor_hash.py` sys.path 深度为 P1 隐患 | P1 | 改为工程根 `parents[2]` 后做非 `-m` 方式导入验证 |
| G2-7 | 同一模型族双版本真实热切换未测 | P1 | 准备第二份权重后补测 `swap_model` 双版本切换 |

## 7. 复现命令

```powershell
cd D:\A\HCSP
$py = ".venv\Scripts\python.exe"

# 基础模型逐项实测（产出本目录 model_probe.json 与两张出图）
& $py .tmp\probe_models.py

# 分析 / 生成式 AI 状态分界（产出 ai_generation_status.json）
& $py .tmp\probe_ai_status.py

# 哈希工具校验
& $py -m tools.model_management.stamp_model_hashes --check
& $py -m tools.model_management.stamp_vendor_hash --check
& $py -m tools.quality_gates.verify_bundled_assets
& $py -m tools.quality_gates.static_check
```

## 8. 证据清单

| 文件 | 内容 |
| --- | --- |
| `model_probe.json` | 6 类模型静态清单/哈希/许可、推理指标、边界用例、未执行项 |
| `ai_generation_status.json` | llama.cpp 状态、5 类云图 API 状态与就绪判定、3 个本地生成目录、统一服务视图 |
| `inswapper_probe_output.jpg` | InSwapper 真实换脸出图 |
| `gfpgan_probe_output.jpg` | GFPGAN 真实修复出图 |
