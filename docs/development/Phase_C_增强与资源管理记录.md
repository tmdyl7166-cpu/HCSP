# Phase C · P1 增强与资源管理（HCSP v6.3.2.1）

> 证据日志目录：`reports/archive_phaseC/`；探针脚本：`_probe_phase_c.py`、`_bench_restore.py`、`_register_codeformer.py`、`_probe_codeformer_swap.py`。
> 运行口径：`QT_QPA_PLATFORM=offscreen`、`PYTHONUTF8=1`、清除外部 `HCSP_HOME`。

## C1 修复族模型（CodeFormer / GFPGAN）— PASS（已接入可选版本，默认仍为 GFPGAN）

**CPU 可行性实测**（`bench_restore.json` / `bench_restore.log`，512×512 对齐人脸、CPUExecutionProvider）：

| 模型 | 输入 | 加载耗时 | 单脸推理（两次） | 进程峰值工作集 | 结论 |
|---|---|---|---|---|---|
| GFPGAN 1.4（随包 `Models/gfpgan_1.4.onnx`） | `input[1,3,512,512]` | 1.82s | 1.052s / 1.097s | 1365 MB | 当前默认，轻量 |
| CodeFormer（`Models/codeformer.onnx`，本轮下载登记） | `input` + `weight`(double) | 17.08s | 2.641s / 2.872s | 1942 MB | 8GB CPU 可运行，较慢 |

**接入方式**（沿用既有 `tools/install_restore_model.py` 的登记格式与引擎既有 `spec.needs_weight` 分支）：

- 权重来源：`https://github.com/facefusion/facefusion-assets/releases/download/models-3.0.0/codeformer.onnx`（376,951,650 B，SHA256 `21710e7ab61c82683576c428e9c1b6fe1ed419586b7b39e394c3449c294b550f`）。
- 登记到 `Models/versions.json` → `models.gfpgan.versions` 追加 `version="codeformer"`、`family="codeformer"`；**`current` 保持 `v1`（GFPGAN 1.4）**，不改变用户默认行为与内存占用。
- 端到端实测（`probe_codeformer_swap.log`）：`engine.set_restore_version("codeformer")` → `restore_spec()` 识别为 CodeFormer → 5 人脸真实换脸+修复 **57.61s（11.52s/脸）**，身份余弦 0.79，输出 `Cache/selftest_swap_codeformer.jpg`（240,992 B）；`_last_restore_error` 为空。
- 保真度：引擎已读取设置 `restore_fidelity`（0=更强修复，1=更贴近原脸）作为 CodeFormer `weight` 输入。
- 回归：`selftest_v621` 16/16、`selftest_v623` 24/24、`test_model_service` 9 OK 均通过。
- **Real-ESRGAN**：`app/core/upscaler.py` 需要额外权重且不随包（`Models/upscaler/*.onnx` 不存在），当前按设计返回 Lanczos 放大并明确标注“非 AI 超分”；本轮未下载登记（避免在 8GB 机器上默认启用重模型），状态标 PARTIAL。

## C2 输入质量预警 — PASS（代码 + 实测）

- 来源照片：`assistant.analyze_source` 返回 `suitable/sharpness/face_ratio/frontal/tips`（演示素材：sharpness 140.2、face_ratio 0.089、frontal 0.457、suitable=True、tips=[]）。
- 视频/目标分析：`assistant.analyze_video` 抽样 + 事件帧输出 `side_ratio / blur_ratio / occlusion_ratio / face_ratio / motion_blur_type / notes`（演示视频：5 人、min_face 80.1px、side/blur/occlusion 均 0、notes=[]）。
- 中文预警文案：`assistant.py` 内置侧脸过多、人脸偏糊、倾斜、检脸率低、遮挡、运动模糊等提示；`identity.assess_identity` 实测极端输入返回原因 `["遮挡证据 60%", "五点对齐残差 0.121", "人脸偏小（30px）", "身份相似度 0.100 低于阈值 0.45"]` 且 `strong=false`（不误触发返工）。
- 检测失败回退：`FaceDetector` 为 DNN SSD 优先、Haar 级联备用（smoke 实测 `dnn_ssd`）。

## C3 音轨完整性与音画同步 — PASS（ffmpeg 真实生成/合并/解码证据）

日志：`probe_phase_c.log`。用随包 ffmpeg 生成 2.0s 320×240 25fps 无声视频与 2.0s 正弦音轨：

| 检查 | 结果 |
|---|---|
| `audio.probe(silent.mp4)` | `{audio: False, video: True, duration: 2.0}` |
| `audio.probe(with_audio.mp4)` | `{audio: True, video: True, duration: 2.0}` |
| `audio.mux_audio(work, tone.wav, work)`（就地合并，与 `_mux_audio_stage` 同路径） | `True`「已保留原视频音轨（48kHz 立体声，2.00s）」；合并后 probe `{audio: True, video: True, duration: 2.0}` |
| `VideoTaskState.validate_audio_video(work, 2.0, audio_seconds=2.0)` | `True` 音画时长一致（diff 0.0） |
| `VideoTaskState.validate_output(work, expect_frames=50, fps=25, audio_seconds=2.0)` | `True` 输出可播放 |
| 失配负例 `audio_seconds=6.0` | `False`「音频时长 6.00s 与视频时长 2.00s 不一致（差 4.00s）」 |
| 无音轨分支 | `True`「输出无音轨（视频时长检查通过）」；`_mux_audio_stage` 跳过并记「原视频无音轨，输出保持无声」 |
| 多音轨输入 | `mux_audio` 固定 `-map 1:a:0`，只保留源第一路音轨（行为明确，非静默） |
| 真实视频链路 | Phase A `selftest_audio` 14/14 PASS（真实视频+音轨合并回读） |

## C4 批量排队与断点续跑 — PASS（沿用并复测）

- `selftest_queue` 复跑 **17/17 PASS**（`reports/archive_phaseC/selftest_queue.log`）：多任务依次完成、排队估算随进度刷新、严格串行（任意时刻运行数 ≤1）。
- 断点续跑 `selftest_resume` 17/17 PASS（Phase A `tier2_run.log`）；微片返工 `selftest_rework` 12/12 PASS；取消 `selftest_cancel` 10/10 PASS。
- `selftest_pipeline`（本轮重跑 PASS）验证定向返工只重跑失败步骤、基础阶段不重复执行、返工上限 2、不达标结论如实保留。

## C5 资源分级 — PASS（设置页可见 + 实测数据）

- `hardware.detect()` 实测：`tier=low`、`tier_label=轻量`、`summary=9.8 GB 内存 · 6 核 CPU · VirtualBox Graphics Adapter (WDDM) · 处理器模式`；`gpu_info() available=False`（CPU 模式）。
- `resources.available_mb()` 2548 MB、`free_disk_mb()` 5535 MB、`check_capacity(1200)` → True「可用内存 2548 MB，满足 1200 MB 预检」。
- 设置页「电脑能力」区（`pages_extra.py:2174-2222`）展示：显卡/显存、`AI 方案 ... 轻量配置`、硬件依据、音轨保留（ffmpeg）、`任务执行 严格单任务 · 运行 x/1 · 排队 y`、显存监控（CPU 模式不监控）；模型中心页也有 `p.tier_label` 状态芯片（`model_center.py:402`）。
- 并发策略：`job_scheduler` 固定单任务串行（只允许调显存预留），与 8GB CPU 环境匹配。

## 结论

| 子项 | 结论 |
|---|---|
| C1 修复族 | PASS（CodeFormer 已实测并登记为可选版本；Real-ESRGAN 未随包，PARTIAL） |
| C2 输入质量预警 | PASS |
| C3 音轨 | PASS |
| C4 批量与恢复 | PASS |
| C5 资源分级 | PASS |