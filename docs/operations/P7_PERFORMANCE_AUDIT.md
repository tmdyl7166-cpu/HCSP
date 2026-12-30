# P7 视频性能瓶颈审计（只读）

- 日期：2026-12-30
- 版本：7.0.0.2（`verify_versions` 口径）
- 范围：视频处理链路的**真实耗时归因**，只读审计。**未修改任何业务代码、未改 `Settings/app.json`、未 commit/push。**
- 素材：`Cache/demo/target_video.mp4`（1280×720 / 25 fps / 150 帧 / 每帧 5 张脸）；源图 `assets/demo/source_face.jpg`
- 证据：`reports/p7_video_quality/perf_summary.json`、`swap_units.json`、`ort_latency.json`、`io_bench.json`、`perf_breakdown.jpg`
- 原始帧级日志：`Logs/perf_default_*.json`（产品自带 `app/core/swap.py:791` → `PerformanceMonitor` 落盘，采样窗 2026-12-30 09:00–10:40，去重后 **172 帧**）

> 与 P7 视频画质审计（`P7_VIDEO_QUALITY_AUDIT.md`）使用同一条真实处理记录：`reports/p7_video_quality/work/pipeline_20261230_090417.json`（process 4574.1 s / 150 帧 = **30.49 s/帧**）。

---

## 0. 结论摘要

1. **单帧 30.5 s 里 89.9% 是 inswapper 推理本身**，不是调度、检测、对齐、编码或外层融合。
2. 推理耗时 = 人脸数 × 每脸 tile 数 × 单 tile 推理时间：本机 **5 脸 × 4 tile（boost=256）× ≈0.95–1.03 s = 19–21 s**（同进程单脸测试单 tile 0.63–0.70 s）。
3. 因此性能杠杆只有两个方向：**减少每脸 tile 数（像素增强档位）**、**减少每帧参与换脸的人脸数**；其余环节（检测 26 ms、对齐 4 ms、blend 50 ms、视频 I/O 21.6 ms/帧）合计不到 3%。
4. 第二个可量化浪费不在引擎里，而在**返工策略**：3 个抽样帧（150 帧的 2%）中 1 帧被判“表情突变”，触发 15 帧定向返工，成本 **700.7 s = 整任务 13%**。
5. 本机（AMD Ryzen 7 5800H / 6 逻辑核 / 无 CUDA）上单次 128×128 inswapper 推理 p50 **877 ms**、均值 924 ms（10 次真跑）。ORT 已确认落在 `CPUExecutionProvider`（`AzureExecutionProvider` 只是可用、**未被选用**），不存在“换错 EP 就能快几十倍”的简单问题；线程数 1/2/3/4/6 的实测都在 1.9–4.2 s 区间内波动，线程不是根因。
6. **未宣称任何提速结论**：本审计没有做任何参数调整后的 A/B，只有“哪一层在花时间”的证据。

![单帧耗时构成](D:/A/HCSP/reports/p7_video_quality/perf_breakdown.jpg)

---

## 1. 口径与环境

| 项 | 值 | 来源 |
|---|---|---|
| 机器 | AMD Ryzen 7 5800H，6 物理核 / 6 逻辑核，无 CUDA | `Win32_Processor` |
| ORT | 1.32.0；会话实际 provider = `["CPUExecutionProvider"]` | `sess.get_providers()` 实测 |
| ORT 参数 | sequential / intra=6 / inter=1 / mem_pattern=False | `Settings/app.json` |
| 像素增强 | `swap_pixel_boost=0`、`swap_boost_auto=true` → `recommended_boost()=256` → **每脸 4 tile** | `swap_units.json.info` |
| 解析遮罩 | `swap_face_parsing=true`，后端 auto（实测生效为 MODNet/sam2 链路的解析入口） | `swap_units.json.info` |
| 采样期机器状态 | 用户侧两个 `uvicorn`（backend）常驻 + 浏览器在跑，采样时 LoadPercentage 84% | 任务管理器/进程实测 |

**口径限制（必须先知道）**：采样期机器有并行负载，绝对耗时会比空闲机偏高、抖动更大；本文所有结论都以“**占比与倍数关系**”为主，绝对秒数只作参考。

---

## 2. 阶段级实测（172 帧真实样本，单位 ms）

| 阶段 | mean | p50 | p95 | max | 占单帧均值 |
|---|---|---|---|---|---|
| **swap（inswapper 推理）** | **28 682.6** | 26 080.1 | 53 979.7 | 87 966.5 | **89.89%** |
| restore（仅返工帧触发） | 1 326.8 | 0.0 | 12 445.8 | 29 418.9 | 4.16% |
| blend（含解析遮罩贴回） | 921.5 | 464.2 | 2 865.9 | 4 250.7 | 2.89% |
| swap() 内未归因（帧拷贝/遮挡门禁/landmarker/金字塔等） | 948.4 | — | — | — | 2.97% |
| detect（YuNet） | 25.9 | 0.0（复用帧） | 231.2 | 632.9 | 0.08% |
| align | 4.2 | 3.2 | 9.1 | 25.0 | 0.01% |
| track | 0.0 | 0.0 | 0.0 | 0.0 | 0% |
| total（swap() 整体） | 31 909.4 | 28 995.4 | 60 308.0 | 89 659.4 | 100% |

- 分阶段之和 30 961 ms vs total 31 909 ms，差 948 ms（3%）；也就是说 **swap() 之外几乎不花时间**，pipeline 层（读帧、写帧、状态落盘）对 30 s/帧没有实质贡献。
- 会话切分（按 >60 s 空档）显示同一任务内不同时间段的 total 均值在 26.0 → 31.2 s 之间漂移，波动来自机器负载，不是算法分支差异。

---

## 3. swap 内部拆解：真帧单元实验（第 31 帧，5 脸）

脚本：`.tmp/audit/bench_swap_units.py`（直接调用产品 `SwapEngine.swap`，只读，不写产品状态）

| 用例 | boost | tile/脸 | 脸数 | 总 tile | wall | swap | 单 tile |
|---|---|---|---|---|---|---|---|
| auto_1face #0 | 256 | 4 | 1 | 4 | 7 533 ms（含首跑预热） | 2 502 ms | 625 ms |
| auto_1face #1 | 256 | 4 | 1 | 4 | 3 000 ms | 2 453 ms | 613 ms |
| native128_1face #0/#1 | 128 | 1 | 1 | 1 | 1 290 / 1 314 ms | 679 / 632 ms | 679 / 632 ms |
| boost256_1face #0/#1 | 256 | 4 | 1 | 4 | 3 106 / 3 366 ms | 2 679 / 2 807 ms | 670 / 702 ms |
| boost512_1face | 512 | 16 | 1 | 16 | 11 609 ms | 11 037 ms | 690 ms |
| **auto_5faces #0/#1** | 256 | 4 | 5 | **20** | **22 383 / 21 257 ms** | **20 526 / 19 085 ms** | 1 026 / 954 ms |
| auto_5faces_parsing_off | 256 | 4 | 5 | 20 | 24 031 ms | 23 239 ms | 1 162 ms |
| auto_5faces_parsing_on | 256 | 4 | 5 | 20 | 26 027 ms | 21 672 ms | 1 084 ms |

读法：

- **单 tile 成本几乎恒定**：1 脸时 613–690 ms，1 脸 16 tile（512 档）也是 690 ms/tile。→ 换脸耗时对 tile 数**近似线性**。
- **5 脸时单 tile 涨到 0.95–1.03 s**（+40~60%）：同帧内连续 20 次推理出现缓存/内存带宽压力，属于“脸越多单价越贵”，不是调度失误。
- 档位效应：同一张脸 **128 档 1.29–1.31 s → 256 档 3.11–3.34 s → 512 档 11.61 s**，即 1×/2.4×/9×。当前生产默认是 **256 档**。
- **解析遮罩（parsing）单脸 0.25–0.53 s**：关掉后 blend 从 1 307–2 746 ms 降到 50 ms（5 脸），但 swap 阶段不受影响（因为解析发生在贴回阶段）。它占总时长 3–8%，不是主因。
- 实验期间可用内存 2 586 MB → 1 355 MB，未触发 OOM，说明“跑一帧 20 tile”的内存不是瓶颈。

由实测换算生产环境：**20 tile × 0.95–1.03 s ≈ 19–21 s**，与 172 帧日志的 swap 均值 28.7 s 的差异来自生产帧还要叠加遮挡门禁/landmarker/金字塔/整帧拷贝与机器负载（对应上表“swap() 内未归因”与 total 差）。

---

## 4. 会话层归因：单次推理本身有多慢

脚本：`.tmp/audit/bench_ort_latency.py`（随机 NCHW 张量喂真实 `inswapper_128.onnx`，与产品同模型同 EP）

| 会话 | providers | intra | p50 | mean | min / max |
|---|---|---|---|---|---|
| **产品会话（model_manager 载入）** | CPU | 6 | **877 ms** | 924 ms | 657 / 1 245 ms |
| 新建 CPU 会话 | CPU | 1 | 4 022 ms | 4 208 ms | 3 111 / 5 537 ms |
| 新建 CPU 会话 | CPU | 2 | 2 707 ms | 2 664 ms | 1 592 / 3 773 ms |
| 新建 CPU 会话 | CPU | 3 | 3 193 ms | 3 992 ms | 2 137 / 8 110 ms |
| 新建 CPU 会话 | CPU | 4 | 1 820 ms | 1 926 ms | 1 190 / 2 872 ms |
| 新建 CPU 会话 | CPU | 6 | 1 680 ms | 2 109 ms | 865 / 4 246 ms |

结论：

1. 产品会话单次 128×128 推理 **p50 877 ms**，与该机型 6 核 CPU、`inswapper_128` 的已知 CPU 水平相符；**这不是配置写错，而是“这模型在纯 CPU 上就这么慢”**。
2. `AzureExecutionProvider` 在可用列表里，但**没有任何会话落在它上面**（实测 `get_providers()` 全部是 `CPUExecutionProvider`）；不需要怀疑 EP 混用。
3. intra 线程数不是可调杠杆：1→4.2 s、4→1.9 s、6→2.1 s，且同档位内最大/最小差 3–4 倍，说明**机器负载与调频主导波动**。重建会话比产品会话慢 2 倍，也印证了“同一份代码在负载不同机器上不可比”。

---

## 5. 非换脸环节：确认都不是瓶颈

| 环节 | 实测 | 占 30.5 s |
|---|---|---|
| 视频读（1280×720 解码） | 15.95 ms/帧（p50 9.72） | 0.05% |
| 视频写（分段编码） | 5.60 ms/帧（p50 2.11） | 0.02% |
| 检测（YuNet，5 脸） | 124 ms（单元实验）；管道内 150 帧只做 **14 次全量检测**（`full_detections=14`，`recoveries=13`） | ≤0.4% |
| 跟踪（TrackedDetector） | `track_ms` 合计 1 766 ms / 150 帧 = **11.8 ms/帧**；检测合计 2 804 ms / 150 帧 = 18.7 ms/帧 → 检测+跟踪 30.5 ms/帧 | 0.1% |
| 对齐 | 4.2 ms | 0.01% |
| blend（不含解析） | 50 ms / 5 脸 | 0.2% |
| 帧级 total 与各阶段差（帧拷贝/门禁/landmarker 等） | 948 ms | 3.0% |

`_process_segments` 的逐帧主线（`app/ai/assistant.py:2441`起）已经做过检测复用（150 帧里只做了 14 次全量检测），性能上也没有可以“顺手捡回来”的大块时间。

**同时发现一处监控口径缺口（只登记、未改码）**：`FrameMetric.track_ms` 在视频链路里**恒为 0**（`engines/registry` 没把 `TrackedDetector.stats["track_ms"]` 传进来），而真实跟踪开销是 11.8 ms/帧；也就是说“帧级性能日志”目前**看不到跟踪与管道级检测**，只能看到 `SwapEngine.detect` 内部那一次。这不影响本文结论（量级 30 ms，占 0.1%），但会影响以后做性能回归的判定粒度。

---

## 6. 返工策略成本（策略问题，不是引擎问题）

| 项 | 值 |
|---|---|
| 总任务 | 5 298.6 s |
| process（首轮 150 帧） | 4 574.1 s（86%） |
| **retry_segments（返工 15 帧）** | **700.7 s（13%）**，46.7 s/帧 |
| evaluate（质评 3 样帧） | 6.8 s |
| 触发原因 | `quality_mode=sample`、`sample_k=3`，3 帧中 1 帧“表情突变（变化 0.73/0.75）” |
| 折算 | 3 个样帧 → 700.7 s 返工，即 **每个抽样帧的判罚成本 ≈234 s** |

这是**最大的“非推理”浪费**：抽样只覆盖 2% 的帧，却按整段 15 帧窗口重算，且判罚基于单帧阈值，没有连续性要求。P7 视频画质审计已把“质评口径两问题”列为待批准改动，本次性能数据给出它的成本量化（13%）。

---

## 7. 建议（需你批准才动码；本次一条都没实施）

| 优先级 | 建议 | 预期收益（基于本文数据） | 风险/代价 |
|---|---|---|---|
| **P0（可先只测不改）** | 用同一帧做 **boost=128 vs 256** 的真实画质 + 耗时对照（5 脸 × 15 帧），得到“4× 时间换多少画质”的实数 | 若画质差距可接受，单帧 19–21 s 可降到约 5–7 s（≈4×） | 画质下降（原生 128 贴回更糊），必须用真实 A/B 决定，不能拍脑袋 |
| **P1（小改）** | 质评抽样按 `limit/segment` 自适应 + 返工要求“连续 2 个样帧异常” | 直接砍掉本次 700.7 s（13%）中的大部分触发 | 需要真视频回归，防止漏判真实缺陷 |
| **P2（小改）** | 把 `parsing_ms` 写进 `FrameMetric`（现在只在 `last_swap_info`） | 让 8–10% 的解析开销可长期观测 | 只增字段，不改算法 |
| **P3（研究，不建议现在做）** | 多脸/多 tile 批处理（batch inference）或 GPU 路径 | 理论上能改善“5 脸时单 tile 涨价 40–60%” | 需要改会话/输入组织，属结构性改动；本机无 CUDA，收益不可验证 |
| **不做** | 提高 ORT 线程数、切换 EP、并行 tile 池 | 实测已证明线程/EP 不是根因；`perf_parallel_tiles` 在 intra≥3 时是串行，改动无收益证据 | — |

---

## 8. 未覆盖与限制（如实登记）

1. 只有 1 段视频素材，且**每帧 5 脸**属非常规条件；1–2 脸视频的绝对耗时未测（按 §3 的线性关系可预估，但未实测）。
2. 采样期机器有并行负载（用户 uvicorn + 浏览器 + 本次测量脚本自身），绝对秒数偏高；**要设性能门槛必须先做空闲机复测**。
3. `restore` 只在返工帧触发，覆盖样本少（p95 12.4 s/帧只代表那 15 帧）。
4. GPU / CUDA / DirectML 路径未测（本机不可用）。
5. 未验证 `ort_execution_mode=parallel`、`enable_mem_pattern=True` 的效应（属可选试验，未获授权）。
6. 解析遮罩后端在 `auto` 下具体命中 MODNet 还是 SAM2 分支，本次没有逐帧拆分（`parsing_ms` 只有总量）。

---

## 9. 复跑命令（全部只读）

```bat
:: 1) 聚合产品自带帧级日志（时间窗写在脚本内）
.venv-build\Scripts\python.exe .tmp\audit\perf_aggregate.py

:: 2) 真帧换脸单元分解（会加载引擎，约 2–4 分钟，需 ≥1.5 GB 可用内存）
.venv-build\Scripts\python.exe .tmp\audit\bench_swap_units.py

:: 3) ORT 单次推理延迟与线程档位
.venv-build\Scripts\python.exe .tmp\audit\bench_ort_latency.py

:: 4) 视频读/写单帧开销
.venv-build\Scripts\python.exe .tmp\audit\bench_io.py

:: 5) 重画耗时构成图
.venv-build\Scripts\python.exe .tmp\audit\draw_perf_chart.py
```

产物：`reports/p7_video_quality/perf_summary.json`（172 帧聚合）、`swap_units.json`（11 个真帧用例）、`ort_latency.json`（6 组会话）、`io_bench.json`（20 帧读写）、`perf_breakdown.jpg`。

> 注：`.tmp/audit/*.py` 是审计脚本，按项目规则放在临时目录、不纳入交付物；`reports/` 未纳入 git 跟踪。
