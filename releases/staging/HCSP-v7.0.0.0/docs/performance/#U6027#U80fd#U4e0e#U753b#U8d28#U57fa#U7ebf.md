# HCSP 2.0 性能与画质基线（M1 / v4.4；v4.5 / M23、v4.6 复验）

> **v6.2.1 注（2026-12-20）**：ORT 自动线程改为按物理核数显式设置（上限 6，本机 4 核 → 4），实时解析/光照按素材条件触发（每 4 帧探测一次，眼镜 ≥0.01 / 遮挡分 ≥0.30 / 发际线 ≥0.04），任务间低内存（< max(1 GB, 显存预留×2)）自动释放引擎会话；验证见 [v6/v6.2.1_optimization_record.md](../archive/v6/v6.2.1_optimization_record.md)。
>
> **v6.0.0 注（2026-12-20）**：本文写于 v5.x 时期，其中的 Ollama / 云端模型切换、7 个本机预设、AI 页人物勾选、AR 手动合成等描述已被 v6.0.0 取代；当前需求基线见 [v6/v6.0.0_final_state.md](../archive/v6/v6.0.0_final_state.md)，当前实现与验证见 [进度与差距评估.md](../history/进度与差距评估.md) 与 [打包与发布.md](../deployment/打包与发布.md) §六；**v6.1.0 质量增强模块与调度策略见本文 §13** 与 [v6/v6.1_optimization_record.md](../archive/v6/v6.1_optimization_record.md)；**v6.2.1 调度与资源策略见本文 §14**。

日期：2026-12-12。基线在 v4.4 / M22 建立，v4.5 / M23 在空闲机复验，v4.6 追加第 11 节（性能优化）。上传文档中的“HCSP 2.0”作为本次架构基线名使用，不改变产品既有 4.x 版本序列。本文只记录本机实际跑出的数据和边界，未跑通的项不会写成通过。

## 1. M1 验收矩阵

| 项 | 状态 | 证据 |
|---|---|---|
| M1-1 帧级性能监控 | PASS | `tools/selftest_performance_monitor.py` 8/8；单次 record 约 3–37µs；真实 swap/实时运行产生 `Logs/perf_*.json` |
| M1-2 ORT 执行模式/线程基准 | PASS_WITH_WARNINGS | `tools/selftest_ort_perf.py` 8 组完成、回归 0 项、尾噪 1 项（`sequential_intra4` P95 +55.67%，P50 -38.35%）；mem pattern 矩阵完成 |
| M1-3 后端可用性 | PASS（仅 CPU） | CPU init 600.5ms、P50 58.06ms；CUDA/TensorRT/DML 均 `BLOCKED` |
| M1-4 Session 生命周期 | PASS | `tools/selftest_session_lifecycle.py` 6/6；`tools/selftest_model_hotswap.py` PASS；帧循环无新 Session 调用 |
| M1-5 实时跟踪与双模式 | PASS | `tools/selftest_realtime_tracking.py` 12/12；全图检测 6/60=10%，排除 prewarm 后首帧的 59 帧 P95 57.6ms，遮挡后 1 帧恢复，身份跳变 0 |
| M1-6 GFPGAN 门禁 | PASS | `tools/selftest_gfpgan_gate.py` 4/4；遮挡分 1.00 时 `occlusion_skipped=1`，未加载 GFPGAN |
| M1-7 身份多因子 | PASS | `tools/selftest_identity.py` 7/7；高质量低分才 `strong=True` |
| M1-8 自动降级与新旧并存 | PASS | `tools/selftest_degradation.py` 12/12；CUDA 失败真实回退 CPU、GFPGAN 失败保住换脸、融合质量回退、`key_every` 回退、设置开关均通过 |
| 汇总回归 | PASS | v4.5 / M23 空闲机串行 8 个脚本全部通过，本次结果见 `Cache/m1_regression/m1_regression.json`；已发布基线仍保留在 `docs/performance/`，本次未覆盖 |

`BLOCKED` 表示本机没有该执行后端，无法验证；不是失败，也不是通过。

## 2. 性能监控

`app/core/performance_monitor.py` 的约束：

- 推理线程只做 `perf_counter` 和内存 deque 追加，写盘交给后台 writer；
- 环形缓存 `max_samples=2000`，`_pending` 上限 `max(64, max_samples*4)`，溢出丢最旧；
- 后台线程每 5 秒或待写样本达到阈值时，批量写 `Logs/perf_<task>_<stamp>.json`；
- 写临时文件后 `replace`，避免半截 JSON；`atexit` 时 flush；
- `FrameMetric` 记录 detect/track/align/swap/blend/restore/total、queue_wait、faces、restore_skipped、restore_failed，以及 CPU/GPU/RSS 字段。

实测：

- 64 次 `record` 总耗时约 1.3–2.4ms；单次约 3–37µs（随机负载波动）；v4.5 复验为 1.3ms / 4.0µs。
- 开/关监控的对照开销 v4.4 为 **1.08%**、v4.5 复验为 **0.25%**，均低于 5% 上限；记录本身不是瓶颈。
- 环形缓存上限、淘汰最旧、手动 flush、后台自动落盘均通过。
- Windows 上通过 `GetSystemTimes` 采样系统 CPU、`GetProcessMemoryInfo` 采样进程 RSS；GPU 显存只在存在 `nvidia-smi` 时采样，本机无 NVIDIA，字段为 0，不能当作 GPU 监控已验证。
- CPU/RSS 采样按 4 秒节流，避免每帧调用系统 API；`FrameMetric` 的 `cpu_percent`、`rss_mb` 会在记录时补齐，摘要包含 `cpu_percent_avg`、`rss_mb_max`、`restore_failed`。

## 3. ORT 执行模式与线程

`tools/selftest_ort_perf.py` 在 CPUExecutionProvider 下跑 ArcFace 112 输入，每组 2 batch × 60 次。v4.5 / M23 空闲机复验（`Cache/m1_regression/ort_last_run.json`）：

| 配置 | P50 (ms) | P95 (ms) |
|---|---:|---:|
| sequential intra=1 | 126.24 | 174.27 |
| sequential intra=2 | 65.00 | 88.48 |
| sequential intra=4 | 35.82 | 146.91 |
| sequential intra=8 | 24.36 | 50.87 |
| parallel intra=1 | 123.06 | 160.63 |
| parallel intra=2 | 64.23 | 70.28 |
| parallel intra=4 | 36.50 | 39.81 |
| parallel intra=8 | 23.42 | 36.50 |

结论：

- **不把默认执行模式从 `ORT_SEQUENTIAL` 切到 `ORT_PARALLEL`。** 本轮 1/2/4 线程的 P50 差距有限，8 线程两者接近；parallel 在高线程下仍会拉高进程 CPU 和抢占风险，默认保持 `sequential`，线程留 `auto`。
- 本轮回归 **0 项**；`sequential_intra4` 的 P95 从 94.37ms 升到 146.91ms（+55.67%），但 P50 同时下降 38.35%（本轮 35.82ms），按“P95/P50 同时 >10% 才算回归”的口径记为 1 项 `TAIL_NOISE`。这是 Windows 调度尾延迟，不是可确认的代码回归，也不能据此宣称性能提升。
- mem pattern 矩阵：`arcface` pattern=False p50 25.36ms / True 37.93ms；`inswapper` False 711.98ms / True 740.7ms；`gfpgan` 只验证会话创建（False 3749.4ms、True 704.4ms，创建耗时波动大，不做推理）。**没有一致的加速证据，默认 `perf` 保持 `enable_mem_pattern=False`**，需要时可在设置页开启。
- 已发布基线 `docs/performance/baseline_ort.json` 保持原状态；本次 `Cache/m1_regression/ort_last_run.json` 为 `PASS_WITH_WARNINGS`，`regressions=[]`、`p95_tail_warnings` 1 项。默认回归命令不再自动改写已发布基线，只有全部 PASS 后显式 `--publish` 才发布。

判定口径：脚本以 **P95 与 P50 同时 >10%** 才判 `REGRESSION`，仅 P95 上升记 `TAIL_NOISE`。这是为 Windows 调度抖动做的收敛，比文档原句“P95>10% 即回归”更保守；该口径已在结果里明示，需在验收时确认是否接受。

## 4. Session 生命周期

`app/core/model_manager.py` 统一持有 ORT Session：

- `RuntimeConfig` 描述 execution mode、intra/inter-op、mem pattern、provider；
- `build_session_options` 是运行时代码和基准脚本共用的唯一入口，避免两套参数漂移；
- `set_runtime_config()` 清空 `_sessions`/`_fallback`、`generation += 1`、`gc.collect()`；
- `SwapEngine.ensure_loaded()` 检查代数，代数变化就丢弃旧引用；必须同时有 `arcface` 和 `inswapper` 才算加载完成；
- `LiveSwapper.run()` 启动前只 `prewarm()` 一次，不在帧循环里创建 Session；
- `swap_model` 成功后只保留 active + fallback，回滚后只保留回滚版本。

实测：

- 参数切换后 `generation` 推进；Manager 缓存 0；Engine 旧 Session 指针不复用；`ensure_loaded` 重建新 Session。
- 模型加载失败时 `swap` 返回原帧、不抛异常，实时线程不会被打断。
- 模型热更换 v1→v2 成功；坏模型回滚 v2 成功；同进程推理正常。

已知边界：`set_runtime_config()` 目前不做“配置未变化就跳过”的判断；频繁点应用会重建 Session。这是可控行为，但会带来一次预热成本。

## 5. 实时与离线双模式

`LiveSwapper`：

| 维度 | realtime（默认） | offline |
|---|---|---|
| 队列 | `maxsize=1`，满则丢最旧 | `maxsize=0`，不丢帧 |
| 最大边 | 720 | 1920 |
| GFPGAN 修复 | 强制关闭 | 按调用方设置 |
| 跟踪 | `TrackedDetector` 自适应 | 同一检测器 |
| 时域融合 | 可选，默认开 | 不启用 |

`TrackedDetector` 已去掉固定帧数强制全图：首帧、场景切换、跟踪失败或置信度 <0.40 才全图；连续无人脸时用 `_empty_scene` 保持空结果，避免每帧全图。

实测 `tools/selftest_realtime_tracking.py`：

- 60 帧合成视频，全图检测 6 次（10%），跟踪帧 58；
- 单帧检测/跟踪 P95 **57.6ms**（阈值 120ms；统计排除 prewarm 后的首帧，共 59 帧；高后台负载轮次曾到 148.3ms，不作为基线）；
- 25–34 帧下半脸遮挡后 **1 帧**恢复；
- 场景切换触发全图 4→5；
- 身份跳变 0；
- 接 `LiveSwapper` 跑 4 帧全部产出，`mode=realtime`，`TrackedDetector` 已接入，修复强制关闭。

时域融合 `TemporalFuser`：五点 affine 运动补偿 + 人脸椭圆 EMA（alpha=0.10），眼/嘴挖空，运动残差 >0.025 眼距、场景灰度差 ≥28、人数变化时清空历史。它是轻量融合，不是完整光流；新增质量门禁：融合后在 check_mask 区域与原始帧比平均像素差，超过 `fusion_quality_max_delta=40` 就回退未融合帧并清历史。未做大样本画质主观对比，可能出现轻微拖影，需真实摄像头验收。

## 6. GFPGAN 遮挡门禁

`_swap_impl()` 在 `restore=True` 时先算遮挡分；`score > 0.45` 增加 `occlusion_skipped`，不调用 GFPGAN。旧路径的 `restore_skipped` 仍保留，门禁断言按两者之和判断。GFPGAN 只在真正进入 `_restore_one` 时按需加载。

实测：

- 合成下半脸黑块，遮挡分 **1.00**；`swap(restore=True)` 的 `occlusion_skipped=1`（`restore_skipped=0`），`_sessions` 只有 `arcface`/`inswapper`，GFPGAN 未加载。
- 正常脸 `restore=True` 时 GFPGAN 会加载并执行；本机 CPU 单张约 **85.9 秒**（`restore_ms=85900.88`）。因此实时模式强制关闭修复是必要策略，不是可选项。
- 正常脸 `restore=False` 不加载 GFPGAN。

0.45 是文档建议值；目前只用合成遮挡样本验证了“高遮挡必跳过”，尚未用多组真实口罩/手挡/头发样本校准阈值。

修复异常兜底：`_restore_one` 抛错（显存不足、模型损坏）时只增加 `restore_failed`，保留已换脸结果，不把整帧打回原图；`last_swap_info.restore_error` 记录异常类型，设置页“推理降级”可看到。自测用强制抛错验证 `done=1 / restore_failed=1`。

## 7. 身份多因子

`app/core/identity.py` 把余弦相似度与姿态、遮挡、五点对齐残差、脸大小一起评估：

- `cosine >= threshold` → `ok`；
- `cosine < threshold` → `suspect_loss`，只标记“疑似身份丢失”；
- 只有姿态 <0.22、遮挡 <0.30、对齐残差 <0.045、脸 ≥56px，且余弦低于阈值至少 0.10 时，`strong=True`，才允许 `registry` 设 `retry/identity`；
- 侧脸、遮挡、小脸、略低于阈值都只提示，不返工。

实测 7/7：正脸姿态损失 0.000；高余弦 ok；高质量低余弦强证据；高遮挡/侧脸/小脸/略低阈值均不强判。`registry._evaluate` 已输出 `identity_verdict` 与 `identity_evidence`，无脸分支为 `no_face`。

## 8. 自动降级与新旧实现并存

原则：**性能优化必须允许自动降级，不能为了速度破坏输出质量；新旧算法并存，通过配置切换，失败时回退到已验证的旧路径。**

| 失败点 | 自动降级 | 质量边界 |
|---|---|---|
| TensorRT 会话不可用/不兼容 | 按 `TensorRT → CUDA → CPU` 候选链继续尝试 | 记录 `provider_events`，最后才抛 `ModelError`；不会静默用错后端 |
| CUDA 初始化失败 | 同一进程内回退 `CUDAExecutionProvider → CPUExecutionProvider` | 已用真实 ORT 会话验证，`last_provider_fallback` 可见 |
| DML 不可用 | `DML → CPU` | 本机无 DML，链已覆盖但 `BLOCKED` |
| 光流/跟踪丢失 | 立即全图重检，不用“跟得住的脸”凑结果 | `TrackedDetector._last_track_missed` 驱动；`key_every` 仍可固定关键帧 |
| GFPGAN 显存不足/模型异常 | 单脸 `try/except`，保留已换脸结果，`restore_failed += 1` | 不向整帧抛异常；实时线程不中断；离线仍可看到错误计数 |
| 新时域融合质量不合格 | 丢弃融合帧，返回原始帧并清历史 | 在 check_mask 区域算与原始帧平均像素差，超过 `fusion_quality_max_delta` 即回退 |
| 模型加载失败 | `swap` 返回原帧、`done=0` | 不输出半成品，不静默标记成功 |
| 监控写盘失败 | 只影响日志，不影响推理 | writer 异常吞掉并保留内存环形缓存 |

新旧实现并存与配置开关：

| 设置键 | 默认 | 关闭后的旧路径 |
|---|---|---|
| `perf_adaptive_tracking` | `True` | 固定 `tracking_key_every` 帧全图检测 |
| `perf_temporal_fusion` | `True` | 每帧独立换脸，不做时域融合 |
| `perf_fusion_quality_gate` | `True` | 不做融合质量回退（只保留算法本身） |
| `fusion_quality_max_delta` | `40.0` | 阈值；越小越保守 |
| `perf_gfpgan_gate` | `True` | 有修复请求就全部修复，不做遮挡门禁 |
| `perf_monitor` | `True` | 不记录帧指标、不写 `Logs/perf_*.json` |
| `ort_provider` | `auto` | `auto/cuda/tensorrt/dml/cpu` 映射候选链 |
| `ort_execution_mode` | `sequential` | `sequential/parallel` |
| `ort_enable_mem_pattern` | `False` | 开启后复用内存 pattern；基准未显示一致收益 |

`tools/selftest_degradation.py` 12/12 通过：候选链、真实 CUDA 失败回退 CPU、回退事件记录、GFPGAN 失败保住换脸、融合正常不回退、融合超限回退、关闭门禁不回退、`key_every` 固定回退、时域开关、监控关闭、ORT 设置映射。v4.5 / M23 结果见 `Cache/m1_regression/degradation.json`。界面自测 `tools/selftest_ui_new.py` 53/53，六入口、“性能与运行”卡与开关默认值已实际渲染检查。

**质量优先约束**：实时模式仍强制关闭 GFPGAN；GFPGAN 修复失败不会回退成“无脸”或“坏脸覆盖”，只保留换脸结果；融合质量不合格宁可回到未融合帧，也不输出拖影；跟踪丢失宁可多一次全图检测，也不让某张脸静默消失。

## 9. 复跑

```powershell
cd <项目根目录>
.\.venv\Scripts\python.exe tools\run_m1_regression.py
```

单独跑：

```powershell
.\.venv\Scripts\python.exe tools\selftest_performance_monitor.py
.\.venv\Scripts\python.exe tools\selftest_session_lifecycle.py
.\.venv\Scripts\python.exe tools\selftest_identity.py
.\.venv\Scripts\python.exe tools\selftest_gfpgan_gate.py
.\.venv\Scripts\python.exe tools\selftest_realtime_tracking.py
.\.venv\Scripts\python.exe tools\selftest_backend.py
.\.venv\Scripts\python.exe tools\selftest_degradation.py
.\.venv\Scripts\python.exe tools\selftest_ort_perf.py
# 实时帧率基线（W2 / M32）：默认写 Cache/perf_baseline/，--publish 才进 docs/performance/
.\.venv\Scripts\python.exe -m tools.bench_realtime --max-side 480 --max-side 720 --max-side 1080 --frames 20
```

ORT 基线只在确认硬件/负载稳定后更新：

```powershell
.\.venv\Scripts\python.exe tools\selftest_ort_perf.py --update-baseline
```

## 10. 未验证边界

- 本机无 NVIDIA GPU；CUDA、TensorRT、DML 全部 `BLOCKED`，不能宣称 GPU 加速通过，也没有 GPU 显存峰值。自动降级链已用“模拟 CUDA 失败”真实回退 CPU，但没有在真实 CUDA 机器上验证 TensorRT→CUDA 的驱动/版本兼容。
- 物理摄像头当前不可用；实时只验证合成帧、`LiveSwapper` 链路和虚拟摄像头枚举，未做真实摄像头画面验收。
- GFPGAN CPU 单张约 86 秒，离线开启修复会很慢；这是硬件事实，不是可调参数能消除的。实时仍强制关闭修复。
- 未实现 batch 推理；当前仍是逐脸循环，文档要求“暂不默认启用”已遵守。
- 时域融合、遮挡阈值、`fusion_quality_max_delta=40`、实时/离线 `max_side` 都是首版参数，未做大规模真实素材对比；质量门禁阈值需用真实口罩/手挡/头发/大样本校准。
- ORT P95 尾噪受 Windows 抢占影响；跨机器比较应以同机、同电源模式、同后台负载为前提。
- `selftest_backend` 的 CPU 节点分配为 204/204 落在 `CPUExecutionProvider`；GPU 节点分配无法验证，不能用 CPU 结果推断 GPU。
- v4.5 / M23 已于 2026-12-11 在空闲机复跑 8 个脚本，全部 PASS；高负载轮次曾把实时跟踪 P95 推到 148.3ms，该轮不作为基线，也不算代码回归。复跑时先确认 CPU 与后台负载，证据默认写 `Cache/m1_regression/`，全 PASS 后显式 `--publish` 才更新 `docs/performance/`。
- 已发布安装包最终为 2026-12-13 00:26:39 重建的 v5.0.1（1,191,285,305 字节，SHA256 `f0946f8fc8b701fba8e9e83d68b2ecd2f40d08122745c4c84a5c295ebb9da76b`）；M35 复测 480p 为 **1.155 fps / p50 869.28 ms**（20 帧，仅作当前基线，不归因于会话预热）。大小与 SHA256 以 `docs/打包与发布.md` §六 的最终构建记录为准。

## 11. v4.6 性能优化（2026-12-12）

本轮只削「不改变输出语义」的固定开销，每项都配了等价性断言，脚本 `tools/selftest_perf_p0.py`（38 条，本机全 PASS）。

| 热点 | 原实现 | 现实现 | 位置 |
|---|---|---|---|
| 换脸贴回 | 每张脸把对齐脸图 warp 到**整帧**，再整帧 float32 混合 + 整帧色彩统计（1080p 每脸约 6 次 24 MB 临时数组） | 用逆矩阵把裁剪框 4 角变换成目标 ROI（含 2px 余量），warp / 羽化 / 色彩统计 / 混合全部只在 ROI 内做 | `core/swap.py::_paste_back` |
| 修复贴回 | 同上 | `_paste_back_restore`，同为 ROI 运算 + 强度混合 | `core/swap.py` |
| 人脸掩膜 | 每脸每帧重算 512² 椭圆 + 高斯模糊（0.55 ms） | `_face_mask` 按（尺寸, 羽化, 自适应）`lru_cache`，命中返回副本（0.37 ms，且只在首帧真算一次） | `core/swap.py::_face_mask_cached` |
| ORT 输入名 | 每块 / 每帧 `sess.get_inputs()` | 按会话 id 缓存，热换模型自动失效 | `core/swap.py::_io_names` |
| 视频编码 | 4 处 `cv2.VideoWriter(mp4v)`；成片靠 `-c copy` 拼接，所以**分片编码器就是成片画质** | `core/video_write.py`：rawvideo → 随包 ffmpeg `libx264 -preset veryfast -crf 18 -pix_fmt yuv420p`；首次使用前探测一次，探测失败 / 奇数宽高 / fps 非法自动回退 mp4v | `core/video_write.py`、`ai/assistant.py`（4 处）、`core/jobs.py` |
| 实时灰度图 | 每帧 `cvtColor` 3 次（场景检测 / 跟踪器 / 时域融合） | 场景检测算出的 gray 传给 `TrackedDetector.detect(frame, gray=…)` | `core/faces.py`、`core/realtime.py` |
| 虚拟摄像头 NV12 | 30fps 持续写，同一帧也重复 resize + cvtColor | `push()` 递增 seq，`_write(seq=…)` 命中则复用上次 NV12 | `core/vcam.py` |
| 坏分片质评 | 把整段分片读进 list（300 帧 1080p ≈ 1.8 GB） | `evaluate_sequence` 接受生成器、单遍流式遍历；`_frame_quality_map` 逐帧产出，边读边评 | `engines/registry.py`、`ai/assistant.py` |

### 11.1 等价性与收益（本机实测）

- **ROI 贴回等价性**：6 组几何场景 × color 开关，无旋转时与整帧实现**逐像素一致**（max=0）；有旋转时 OpenCV 定点插值权重会因目标原点平移产生 1 LSB 级差异，平滑内容 max≤2、`assets/demo` 真实照片 max≤7 且 p99.9≤1、差异像素占比 <0.005%。修复贴回 3 组用例 max=0。
- **收益**：1920×1080 单脸贴回 **396 ms → 80 ms（5.0×）**；5 张脸一帧的 blend 段从约 2 s 降到约 0.4 s。本轮机器负载很高（可用内存紧张），绝对值偏大，比例仍可比。
- **编码**：30 帧 320×240 同一内容，libx264 19 KB / mp4v 53 KB；两者都可解码、帧数一致、首帧平均差 1.7/255。
- **虚拟摄像头**：同 seq 只转换 1 次且 Y 平面字节与重新转换完全一致；push 新帧后重新转换。

复跑：

```powershell
cd <项目根目录>
.\.venv\Scripts\python.exe -m tools.selftest_perf_p0
```

产物写入 `Cache/selftest_perf_p0/`（编码器对比用的两个 mp4，可删）。

### 11.2 本轮未验证

- 本机 `Models/` 为空（权重未下载），**真实模型推理下的画质与端到端耗时未在本轮复测**；等价性用的是合成内容 + `assets/demo` 真实照片，不含模型输出。
- 「libx264 分片 → `-c copy` 拼成完整成片」这条链路没有跑真实视频任务（缺模型）；单段编码/解码/帧数/体积已单独验证。分片参数集中在 `video_write._popen()`，改动那里就必须同步确认拼接仍是无损。
- 像素增强仍是 16 块逐个 `session.run`：inswapper / HyperSwap 输入 batch 固定为 1，真合批需要换模型；本轮只做了输入名缓存。
- 视频质量图改为流式读取后，只在 `tools/selftest_opt.py`（stub 引擎，28/28）与代码审查层面验证，未在真实坏分片返工流程复跑。

## 12. 实时帧率基线（W2 / M32，2026-12-12）

工具：`tools/bench_realtime.py`（新增）。同一素材、同一来源人脸，分别测 `max_side=480/720/1080`，
预热 10 帧后采集 20 帧，统计 `LiveSwapper.poll()` 返回的单帧换脸耗时与端到端产出帧率。

```powershell
.\.venv\Scripts\python.exe -m tools.bench_realtime --max-side 480 --max-side 720 --max-side 1080 --frames 20 --publish
```

- 默认写 `Cache/perf_baseline/realtime_fps_<stamp>.json`；`--publish` 才写 `docs/performance/realtime_fps.json`。
- 模型不可用或来源人脸缺失时**直接退出（exit 3）并说明原因**，不产出伪造帧率。

### 12.1 本机实测（CPU / inswapper，2026-12-12 18:53）

素材：`assets/demo/target_group.jpg` 缩放到 1280×720；来源 `assets/demo/source_face.jpg`；
`only_largest=True`（每帧 1 张脸）、`temporal=True`、修复强制关闭（实时链路规则）。

| max_side | 产出帧 | fps（产出） | p50 | p95 | p99 | 采集总时长 |
| --- | --- | --- | --- | --- | --- | --- |
| 480 | 20/20 | **0.571** | 1523.5 ms | 2920.8 ms | 4179.0 ms | 35.0 s |
| 720 | 20/20 | **0.643** | 1362.7 ms | 2154.6 ms | 2439.7 ms | 31.1 s |
| 1080 | 20/20 | **0.200** | 2643.0 ms | 11276.1 ms | 30346.1 ms | 99.9 s |

口径与解读：

- `fps_processed` = 产出帧数 / 采集时长，是**换脸能力口径**；`fps_submit` 在本工具中与它相等（串行投递、逐帧等待结果），
  真实摄像头场景下投递速率由摄像头决定，两者会分离。
- 480 与 720 的差异在噪声范围内（本机后台负载波动），**不能据此宣称 720 比 480 快**；1080 明显更慢且尾延迟极大
  （p99 30 s），与「分辨率越高检测/贴回越贵」一致。
- 本机为纯 CPU（无 NVIDIA GPU），单脸 1.4–2.6 s 属该硬件事实；**这些数字不代表 GPU 机器表现**，
  也不能用来推断「实时可用」。实时可用性结论仍需 CUDA 真机复测。

### 12.2 未验证 / PENDING

- **CUDA / TensorRT / DML 帧率：PENDING**（本机无 NVIDIA 显卡）。复测命令同上，在 CUDA 机器上执行后 `--publish` 覆盖基线，
  并在本节补 GPU 行；不得用 CPU 数字外推。
- 物理摄像头链路（采集 → 换脸 → 虚拟摄像头输出）的端到端帧率未测，本基线只覆盖 `LiveSwapper` 换脸段。
- 未做多脸（`only_largest=False`）与开启修复的帧率对照；实时链路强制关闭修复，多脸场景帧率会按脸数近似线性下降。

### 12.3 启动耗时对照工具（W1 配套）

`tools/bench_startup.py`：测量「进程启动 → `--shot` 截图完成退出」的墙钟时间（含固定 5 s 窗口等待），
用于 onefile / onedir / 源码三种方式的**相对比较**，不是纯冷启动毫秒数。

```powershell
.\.venv\Scripts\python.exe -m tools.bench_startup --source --runs 3
.\.venv\Scripts\python.exe -m tools.bench_startup --exe "<onefile>\夜灵 AI Face Studio.exe" --exe "<onedir>\夜灵 AI Face Studio.exe" --runs 3 --publish
```

本机实测（2026-12-12，`--runs 2`，两种冻结形态均 `--shot` 退出码 0 并出图）：

| 形态 | 两次运行 | 中位 | 扣掉 5s 等待后的估算 |
| --- | --- | --- | --- |
| 源码 | 13.44 s / 9.37 s | 11.41 s | 6.41 s |
| onefile（`build_payload/`） | 19.04 s / 15.54 s | 17.29 s | 12.29 s |
| onedir（`build_onedir/夜灵 AI Face Studio/`） | 8.51 s / 7.17 s | 7.84 s | 2.84 s |

→ **onefile 解包开销在本机约 9.4 s**（17.29 − 7.84）；onedir 甚至快于源码启动（冻结产物省去了源码导入与 `.pyc` 查找）。
数据已发布 `docs/performance/startup_layout.json`。注意：这是同机、同后台负载下的相对比较，绝对值随机器/磁盘/杀毒软件变化；
首次运行含冷缓存（源码首次 13.44 s、onefile 首次 19.04 s），跨机器比较请取多次中位。

## 13. v6.1.0 质量增强模块与策略（2026-12-20）

### 13.1 新增与默认行为

| 能力 | 默认 | 实时模式 | 失败/缺失回退 |
|---|---|---|---|
| 关键点/姿态（MediaPipe 或五点几何） | 开（`landmarker_backend=auto`） | 开（轻量） | 五点几何估计，不伪造 478 点 |
| 人脸解析遮罩（BiSeNet 或启发式） | 离线开（`swap_face_parsing=true`） | 默认关（`swap_face_parsing_realtime=false`） | 启发式分区分区；保护占比 >55% 放弃保护 |
| LAB 颜色与光照匹配 | 开（强度 1.0，阴影协调开） | 开（差异小时自动跳过） | 异常回退旧 RGB 均值/方差匹配 |
| 智能工具调度 | 开（`smart_scheduler_enabled=true`） | 轻量策略（修复/超分/SAM2/模型对比不执行） | 调度异常时保持原计划步骤 |
| 输出超分（Real-ESRGAN） | 仅短边 <540 或显式要求 | 关 | 回退 Lanczos，显式 `ai=false` |
| SAM 2 背景分割 | 模型存在时启用 | 关 | 回退 GrabCut / 头肩椭圆 |
| 实时跟踪状态机 | 开（保持 6 帧、重检间隔 4 帧） | 开 | 持续失败回退逐帧全图检测 |

### 13.2 本机实测（CPU-only，2026-12-20）

- `tools.selftest_v61`：**17/17**（含 800×450 5 脸换脸链路：解析/姿态/光照接入，约 16.4 s/次）；
- `tools.selftest_perf_p0`：ROI 贴回等价、掩码缓存、视频编码、虚拟摄像头、灰度复用全部通过（旧 RGB 兼容路径保持逐像素等价）；
- `tools.selftest_quality`：5/5（1080p×100 帧全帧质评约 75 s；新增质量报告仅在单帧质评中增加少量 LAB/色差计算）；
- `tools.selftest_realtime_tracking`：12/12（全图检测占比 10%，P95 达标，遮挡后恢复 ≤3 帧，场景切换重检）；
- `tools.selftest_pipeline`：通过（新增 `smart_schedule / quality_report` 阶段；示例项目 5 脸换脸约 14–36 s，取决于是否触发修复）。

### 13.3 说明

- 质量报告中的权重见 `app/core/quality_assessment.py::WEIGHTS`，为经验值；素材库扩充后可继续标定；
- 启发式眼镜保护只针对明显深色墨镜；普通细框眼镜需要 BiSeNet 模型；
- Pixel Boost 仅提升处理分辨率，不等同于 Real-ESRGAN 超分辨率。

## 14. v6.2.1 调度与资源策略（2026-12-20）

| 项 | 变化 | 验证 |
|---|---|---|
| ORT 线程 | 自动线程按物理核数设置，上限 6（本机 4 核 → 4）；设置页显示“自动（物理核数，最多 6）” | `tools.selftest_v621` 物理核/ORT 线程用例 |
| 修复模型选择 | `restore_auto_select=True`：清晰度 <35 且 CodeFormer 可用 → CodeFormer，否则 GFPGAN；关闭时固定 GFPGAN | `selftest_v621` 修复模型选择 |
| 光照匹配 | ΔE 分段：<2 跳过 / 2–6 → 0.75 / 6–20 → 0.85 / ≥20 → 1.0；`illumination_match_strength` 为全局上限 | `selftest_v621` ΔE 分段与上限 |
| 实时条件触发 | 每 4 帧或场景切换探测；眼镜 ≥0.01 / 遮挡分 ≥0.30 / 发际线 ≥0.04 启用解析；LAB 色差按 ΔE 决定光照 | `selftest_v621` 实时条件触发/素材触发 |
| 场景切换阈值 | `TemporalFuser.scene_threshold` 跟随 `scene_change_threshold`（默认 28.0） | `selftest_realtime_tracking` 12/12 |
| 低内存释放 | 任务结束可用内存 < max(1024 MB, vram_reserve×2) 时调用 `release_sessions()` | `selftest_v621` 低内存释放用例 |
| 内存/质量实测 | 本机 CPU-only、4 核 8 GB：上述用例全部通过；未做物理摄像头与 GPU 压测 | 各命令 exit 0 |

结论：v6.2.1 不引入新的性能回退路径；线程数从逻辑核上限 16 收敛到物理核上限 6，实时链路只在需要时启用解析/光照，任务间自动释放会话。GPU 后端（CUDA/TensorRT/DML）仍受本机无 NVIDIA 条件限制为 `BLOCKED`。

## 15. v6.2.3+ P0/P1 性能与画质优化（2026-12-21，源码已验证、未重打包）

### 15.1 已落地改动

| 类别 | 模块 | 改动 |
| --- | --- | --- |
| 画质 bug 修复 | `app/core/swap.py` | `_paste_back()` 改用换脸前的**原目标裁切图** `parse_source=crop` 计算 `face_parsing.protected_mask()`，确保检测原目标的眼镜/刘海/帽子而非换脸后生成脸；保护遮罩同步传入 `_restore_one_impl()` 与 `_paste_back_restore()` |
| 身份校验修复 | `app/core/swap.py`、`app/core/settings.py` | `_identity_guard()` 统一使用 **ArcFace 原始余弦相似度**（不再用 `(cos+1)/2` 压缩导致 `cos=0.10` 陌生人误通过），默认阈值调为 `0.35`；修复画面左/上边缘裁切时回退椭圆中心偏移 |
| 遮挡 ROI 化与去重 | `app/core/occlusion.py`、`app/core/swap.py` | `analyze_face()` 在未传入 `skin` 时先按人脸外扩 35% ROI 裁切再算 YCrCb 肤色与多边形；`_swap_impl()` 单脸仅计算一次遮挡分并复用到修复门禁，尊重 `self._occlusion_threshold` |
| 拷贝与线程优化 | `app/core/swap.py` | `_swap_impl()` 入口仅 `frame.copy()` 一次，多脸与修复阶段 `in_place=True` 写 ROI；`_embedding()` 复用 `_io_names` 缓存；`_run_tiles()` 复用模块级线程池且在 CPU `intra_op>=3` 时走串行，避免过度订阅 |
| 肤色/纹理/修复 | `app/core/illumination_match.py`、`app/core/swap.py` | LAB 光照匹配默认仅在**纯皮肤区域**统计均值/方差（交集充足时启用）；`_paste_back()` 增加轻量确定性高频亮度颗粒匹配（`swap_grain_match=0.18`）与平滑过渡（LAB 路径去除 `alpha>0.1` 硬跳变）；`_paste_back_restore()` 补 `0.35` 强度 LAB 颜色回对齐；新增 `SwapEngine.prepare_source_multi()` 多参考照加权平均身份融合 |
| 会话与哈希缓存 | `app/core/model_manager.py`、`app/core/face_parsing.py` | `verify_file()` 按 `(path, size, mtime_ns)` 缓存 SHA-256（热更换仍 `force_hash=True`）；`set_runtime_config()` 等值早退；BiSeNet 接入 `model_manager` 参数/降级链并在 `unload_all()` 中统一释放 |
| 实时与编码优化 | `app/core/realtime.py`、`app/core/faces.py`、`app/core/temporal_smoothing.py`、`app/core/video_write.py` | `TemporalFuser.apply()` 改为人脸 ROI 仿射与混合并复用 `gray`；`TrackedDetector.reset()` 保留统计与配置；移除死代码 `_track_source_cache`/`_track_lost_counts`；`FaceSmoother` 改为运动自适应平滑；实时模式每 8 帧/场景切换抽检身份校验；`FFmpegWriter.write()` 移除逐帧同步 `stdin.flush()` |
| LLM 与资产校验 | `app/ai/llama_cpp_client.py`、`tools/verify_bundled_assets.py` | `llama_cpp.Llama` 模块级会话缓存 + `release_llm()` + 物理核线程上限 6；`pull_model()` 仅在有 `Content-Length` 时按 92% 校验；`verify_bundled_assets` 增加功能说明书版本与 `APP_VERSION` 一致性检查 |

### 15.2 本机实测验证（CPU-only，未重打包）

- `occlusion.analyze_face` 1080p ROI vs 全帧：**35.32 ms → 1.35 ms（26.2×）**，遮挡分一致；
- `tools.selftest_perf_p0`：**全部通过（失败 0 条）**，1080p ROI 贴回 **382.6 ms → 43.8 ms（8.7×）**，无旋转场景 `max=0`；
- `tools.selftest_degradation`：**12/12 PASS**；
- `tools.selftest_identity`：**7/7 PASS**；
- `tools.selftest_gfpgan_gate`：**4/4 PASS**；
- `tools.selftest_session_lifecycle`：**6/6 PASS**；
- `tools.selftest_realtime_tracking`：**12/12 PASS**（全图检测 6/60=10%，P95 61.2 ms，遮挡 1 帧恢复，身份跳变 0）；
- `tools.selftest_v61`：**17/17 PASS**（LAB 匹配 ΔE 20.87 → 1.21，5 脸换脸约 14.6 s）；
- `tools.selftest_v621`：**16/16 PASS**；
- `tools.verify_bundled_assets`：**33/33 PASS**（新增说明书版本一致性检查）；
- 10 项专项单测（原图 `parse_source`、原始余弦拒陌生人、哈希缓存与等值早退、运动自适应平滑、`TrackedDetector.reset`、颗粒匹配、`skin_stats`、`llama_cpp` 缓存接口、`TemporalFuser` ROI + `gray` 复用）：**10/10 PASS**；
- `compileall -q app installer packaging tools`：**exit 0**。

> 注：按要求本轮**未执行重新打包**；现有 `dist/夜灵 AI Face Studio 安装程序.exe` 仍为 2026-12-21 02:47:54 构建包（含 Amazon Root CA 1 修复），不包含 §15 源码优化。后续确认无其他修改后可再统一重打包。

