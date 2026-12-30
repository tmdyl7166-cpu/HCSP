# C 阶段：1 脸 / 2 脸素材上 boost=128 vs 256 的真实 A/B 报告

- 执行时间：2026-12-30（用户本地 UTC+8）
- 执行环境：`AMD Ryzen 7 5800H`（6 物理核 / 6 逻辑核，无 CUDA）、Windows、Python 3.12.10、onnxruntime 1.32.0（全部 `CPUExecutionProvider`）
- 任务性质：**只读实验**。业务代码、`Settings/app.json`、默认参数、界面均未改动；未 commit / 未 push
- 结论先行：128 档在 1 脸/2 脸素材上确实快 **3.4–5.8 倍**（端到端每帧省 4.6 s / 8.7 s），但画质代价为身份 −1.1%~−2.7%、人脸锐度 −4.8%~−9.3%、接缝略变差；逐帧通过率两档均 15/15。**支持做“显式快速模式”，不支持把 128 设为默认**（详见 §6）

---

## 1. 素材与口径

### 1.1 素材来源（真实素材，构图裁切）

本地没有现成的 2 脸视频，逐帧探测结果：

| 候选视频 | 帧数 | 尺寸 | 逐帧人数直方图 | 稳定连续段 |
|---|---|---|---|---|
| `Cache/resume_test/clip_single_face.mp4` | 50 | 320×320 | 全 1 脸 | 1 脸 0–49 |
| `Cache/vqfix_006/engine_out/S-01_f1_on_engine.mp4` | 98 | 720×888 | 全 1 脸 | 1 脸 0–97 |
| `Cache/vqfix_006/engine_out/S-03_f1_on_engine.mp4` | 161 | 512×848 | 全 1 脸 | 1 脸 0–160 |
| `Cache/vqfix_005/diag_concat.mp4` | 161 | 512×848 | 全 1 脸 | 1 脸 0–160 |
| `Cache/vqfix_006/engine_out/S-02_f1_on_engine.mp4` | 139 | 716×716 | 0/1/2/3 混合 | 最长 1 脸 18 帧；**2 脸最长仅 6 帧** |
| `Cache/demo/target_video.mp4` | 150 | 1280×720 | 全 5 脸 | 5 脸 全片 |

结论：1 脸有真实原生素材，**2 脸没有可用原生素材**（仅 6 帧零散双人段，不足 15 帧）。为让两臂只差“人数”一个变量、且人脸像素尺度与 P0 的 5 脸基线可比，两个素材均从 `Cache/demo/target_video.mp4` **第 30–44 帧（连续 15 帧，25 fps）** 裁出，只改构图、不改帧率、不缩放像素：

| 素材 | 文件 | 裁切矩形（x,y,w,h） | 帧数 | 逐帧核验 | 画面内容 |
|---|---|---|---|---|---|
| 1 脸 | `reports/p0_boost_ab/material/one_face.mp4` | 500,160,280,260 | 15 | 15/15 帧恰好 1 脸 | 老年男性半身 |
| 2 脸 | `reports/p0_boost_ab/material/two_faces.mp4` | 150,130,380,350 | 15 | 15/15 帧恰好 2 脸 | 青年男性 + 中年女性 |

- 核验脚本：`.tmp/audit/p0_build_material.py`（逐帧 `FaceDetector.detect` 计数写盘），
  结果落 `reports/p0_boost_ab/material/material_spec.json`；全量候选探测落 `reports/p0_boost_ab/material_probe.json`。
- 真实运行两臂时 `face_count_mismatch=0`（1 脸臂 15 帧全 1 脸，2 脸臂 15 帧全 2 脸），见各 `timing_*.json`。

### 1.2 固定条件（与 P0 完全一致，只改一个因子）

- 源脸：`assets/demo/source_face.jpg`（`eng.prepare_source`）
- 模型：`Models/inswapper_128.onnx`（`swap_model` 保持原位）
- 设备/执行：`ort_provider=auto` → 实测全 CPU；`swap_face_parsing=true`；`redundant_outer_blend_enabled=true`
- 链路（生产同一入口逐段调用）：`TrackedDetector.detect`（`key_every=0`）→ `eng.swap(pixel_boost=X, restore=False, color=True, feather=0.22, only_largest=False, illumination_strength=0.75)` → `assistant._outer_blend` → `video_write.open_writer` 逐帧写盘
- 唯一变量：`pixel_boost` = 128（1 tile/脸）vs 256（4 tiles/脸）
- 每臂独立进程，串行执行；`Settings/app.json` 的 `swap_pixel_boost=0`、`swap_boost_auto=true` 全程未变（脚本只把 boost 作为 `swap()` 公开入参传入）

### 1.3 度量

- 产品自带质评 `registry.get("evaluate_quality")`：身份 best/avg、人脸锐度、seam_index、edge_stop、color_step、blended_ratio、遮挡比、quality_overall、逐帧 verdict
- 产品自带序列质评 `evaluate_sequence`：identity_min/avg/std、flicker、verdict
- 帧间稳定性：人脸框并集区域帧间平均绝对差（与 P0 同口径）
- 耗时：脚本内 `perf_counter` 逐帧 wall + `eng.last_swap_info["stage_ms"]` 分阶段

---

## 2. 耗时实测

### 2.1 四臂原始值（15 帧，独立进程）

| 素材 | boost | tiles/脸 | wall 均值 | 去首帧均值 | p50 | 15 帧合计 | swap 均值 | swap 去首帧 | parsing | blend | 失败 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 脸 | 128 | 1 | 1 323.8 ms | 949.5 ms | 930.1 ms | 19.9 s | 734.8 ms | 727.1 ms | 104.6 ms | 125.9 ms | 0 |
| 1 脸 | 256 | 4 | 5 993.0 ms | 5 520.9 ms | 4 076.6 ms | 89.9 s | 5 201.1 ms | 5 186.3 ms | 201.1 ms | 227.4 ms | 0 |
| 2 脸 | 128 | 1 | 3 620.2 ms | 2 939.5 ms | 2 450.9 ms | 54.3 s | 2 313.4 ms | 2 327.5 ms | 207.0 ms | 248.9 ms | 0 |
| 2 脸 | 256 | 4 | 12 112.4 ms | 11 680.2 ms | 9 943.3 ms | 181.7 s | 11 008.7 ms | 10 966.0 ms | 326.8 ms | 389.1 ms | 0 |

- 冷启动：各臂首帧显著偏高（6 564 / 12 602 / 13 150 / 18 163 ms），故并列给出“去首帧”口径；两档倍数在两种口径下方向一致。
- 逐帧明细：`reports/p0_boost_ab/c_*/timing_{128,256}.json`；汇总：`reports/p0_boost_ab/timing_c_summary.json`。

### 2.2 倍数与节省量

| 素材 | wall 均值倍数 | 去首帧倍数 | p50 倍数 | swap 倍数 | 每帧省（去首帧） | 15 帧省 |
|---|---|---|---|---|---|---|
| 1 脸 | 4.53× | 5.81× | 4.38× | 7.08× | 4.57 s | 70.0 s |
| 2 脸 | 3.35× | 3.97× | 4.06× | 4.76× | 8.74 s | 127.4 s |

- 单脸 swap 成本：128 档 727 ms/脸、256 档 5 186 ms/脸（≈7.1×）。
- 2 脸时单脸 128 档涨到 1 164 ms/脸（比 1 脸时 +60%），256 档 5 483 ms/脸（+5.7%），与 P7 审计“脸多时单 tile 涨价”的观察一致。
- 换算：128 档省下的时间**与脸数近线性**（1 脸 4.6 s/帧、2 脸 8.7 s/帧），此前“1–2 脸省 3–6 s”的线性推算在本机真实数据上偏高估，实测更大。

---

## 3. 画质实测

### 3.1 聚合指标（15 帧均值）

| 素材 | boost | 身份 best | 身份 min | 身份 avg | 人脸锐度 | 锐度 min | seam | edge_stop | blended | color_step | color_max | 遮挡 | overall | 逐帧通过 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 脸 | 128 | 0.4872 | 0.474 | 0.4872 | 75.39 | 61.7 | 1.2953 | 0.3785 | 0.1223 | 0.0445 | 0.050 | 0 | 0.8 | 15/15 |
| 1 脸 | 256 | **0.5005** | **0.491** | **0.5005** | **83.11** | **68.8** | **1.2673** | **0.3875** | 0.1197 | 0.0447 | 0.052 | 0 | 0.8 | 15/15 |
| 2 脸 | 128 | 0.6629 | 0.626 | 0.6454 | 97.41 | 83.7 | 1.0653 | 0.5043 | 0.0913 | 0.0416 | 0.069 | 0 | 0.9 | 15/15 |
| 2 脸 | 256 | **0.6705** | **0.646** | **0.6512** | **102.32** | **90.7** | **1.0527** | **0.5197** | 0.0944 | **0.0402** | **0.048** | 0 | 0.9 | 15/15 |

- 相对差：1 脸身份 +2.7%、锐度 +10.2%（128 相对 256）；2 脸身份 +1.1%、锐度 +5.0%。
- seam_index 越小越平滑：256 档在 1 脸 −2.2%、2 脸 −1.2%（128 档接缝略明显）。
- color_step：1 脸两档基本持平（0.0445 vs 0.0447）；2 脸 128 档差 3.5%（0.0416 vs 0.0402），且 128 档最差帧 0.069 明显高于 256 的 0.048。
- 遮挡保留两档均 0 遮挡比（素材无遮挡脸），quality_overall 1 脸 0.8 / 2 脸 0.9，两档同级。

### 3.2 逐帧同向性（不是只看均值）

| 素材 | 指标 | 256 更好的帧数 | Δ 均值（256−128） | 区间 |
|---|---|---|---|---|
| 1 脸 | 身份 best | 15/15 | +0.0133 | +0.002 ~ +0.027 |
| 1 脸 | 人脸锐度 | 14/15 | +7.71 | −1.6 ~ +18.1 |
| 1 脸 | seam（越小越好） | 11/15 | −0.028 | −0.10 ~ +0.02 |
| 1 脸 | color_step（越小越好） | 8/15 | +0.0001 | −0.008 ~ +0.007 |
| 2 脸 | 身份 best | 10/15 | +0.0076 | −0.008 ~ +0.035 |
| 2 脸 | 人脸锐度 | 14/15 | +4.91 | −8.4 ~ +9.5 |
| 2 脸 | seam（越小越好） | 11/15 | −0.0127 | −0.11 ~ +0.02 |
| 2 脸 | color_step（越小越好） | 8/15 | −0.0014 | −0.031 ~ +0.003 |

- 身份与锐度的优势方向稳定（锐度 1 脸 14/15、2 脸 14/15），不是单帧偶然；2 脸身份优势只在 10/15 帧，说明多人小脸时 128 档的身份代价更小。
- 颜色台阶两档互有胜负，128 档不是系统性偏差，但个别帧（2 脸第 12 帧 0.069）会跳高。

### 3.3 序列级与帧间稳定性

| 素材 | 原片 flicker | 128 flicker（均值/最大） | 256 flicker（均值/最大） | 序列 verdict |
|---|---|---|---|---|
| 1 脸 | 2.1719 / 3.1449 | 1.6740 / 2.2045 | 1.6522 / 2.1964 | pass / pass |
| 2 脸 | 2.4386 / 3.1556 | 2.0658 / 2.7961 | 2.1084 / 2.9113 | **retry / retry** |

- 两档换脸后的帧间差都低于原片（换脸本身把两个人统一到同一身份，反而更稳定），128 与 256 差异在 1–2% 量级。
- 2 脸两臂的序列级 verdict 均为 `retry`（flicker 3.85 / 4.34），但两档同结论、逐帧 verdict 均 15/15 pass。**这是素材/序列口径问题，不是 boost 差异**，记录在此不掩盖。

---

## 4. 视觉证据

- 1 脸三联（帧 0 / 7 / 14，原片｜128｜256，脸区放大 + 全帧）：`reports/p0_boost_ab/c_one_face_contact_sheet.jpg`
- 1 脸紧裁 4× 对比（帧 7）：`reports/p0_boost_ab/c_one_face_tight_zoom.jpg`
- 2 脸三联：`reports/p0_boost_ab/c_two_faces_contact_sheet.jpg`
- 2 脸紧裁 4× 对比（帧 7）：`reports/p0_boost_ab/c_two_faces_tight_zoom.jpg`
- 两臂完整输出：`reports/p0_boost_ab/c_one_128/one_face_boost128.mp4`、`c_one_256/one_face_boost256.mp4`、`c_two_128/two_faces_boost128.mp4`、`c_two_256/two_faces_boost256.mp4`

目视结论（逐帧核对了 3 个时间点 × 2 素材）：
- 两档均完整保留发际线/发丝走向、无明显硬边、无背景溢出、无遮挡穿透；正常视距下两档几乎无法区分。
- 3–4× 放大后可见 256 档皮肤纹理与发丝分缕更清晰，128 档偏“磨平”；与锐度指标 +5%~+10% 一致。
- 2 脸场景右侧第三人的手臂边缘有极窄入画（无人脸），不影响检测计数，仅作素材说明。

---

## 5. 与 P0（5 脸）的横向对照

| 场景 | 脸数 | 128 档 wall 均值 | 256 档 wall 均值 | 端到端倍数 | 身份代价 | 锐度代价 |
|---|---|---|---|---|---|---|
| P0 | 5 | 13 011.5 ms | 32 852.4 ms | 2.52× | −2.4% | −3.0% |
| C 1 脸 | 1 | 1 323.8 ms | 5 993.0 ms | 4.53× | −2.7% | −9.3% |
| C 2 脸 | 2 | 3 620.2 ms | 12 112.4 ms | 3.35× | −1.1% | −4.8% |

- 倍数随脸数下降（5 脸 2.52× → 2 脸 3.35× → 1 脸 4.53×）：脸越多，非 swap 开销（解析/贴回/外层融合）和调度摊薄越明显，128 档的相对收益被稀释。这与 P7“推理占 89.9%、其余 10%”的结论一致。
- 身份代价在 2 脸最低（−1.1%），锐度代价在 2 脸也最低（−4.8%），1 脸锐度代价最大（−9.3%）。

---

## 6. 结论与建议（供 B 阶段决策）

1. **提速是真实的、可复现的**：1 脸每帧省 4.57 s、2 脸每帧省 8.74 s，端到端 3.35×–5.81×；不是推算而是本机 15 帧 × 4 臂实测。
2. **画质代价存在但可控**：身份 −1.1%~−2.7%、锐度 −4.8%~−9.3%、接缝略差、color_step 2 脸差 3.5%；逐帧通过与 overall 等级两档同级（1 脸 0.8、2 脸 0.9，均 15/15 pass）。
3. **不建议把 128 设为默认**：锐度代价在 1 脸达 9.3%，且 2 脸有单帧 color_step 0.069 的跳高，属于“用户能看出来”的量级；默认仍应是 256。
4. **建议做显式“快速模式（boost=128）”**：作为独立的可选档位，界面上标注“更快但更软/接缝略明显”，默认关闭；对 2 脸以上多人批量场景收益最大（8.7 s/帧），对单脸半身也有 4.6 s/帧。
5. 本条建议是**证据结论**，是否开发 B 阶段由用户批准；本轮未改任何代码、配置、默认值与界面。

---

## 7. 未覆盖与风险

- 素材是真实视频裁切（构图变化），人脸像素尺度约 90–120 px，与 P0 基线同量级；**大幅近景（脸 300 px 以上，如 `S-01` 267×402）的 128/256 差异未测**，理论上近景对 128 档更不利。
- 只测 25 fps、15 帧短片段；未覆盖整段视频的调度、返工（P1 未批准）与分段写入放大效应。
- 只用 `inswapper_128` + CPU；GPU 或其他 EP 下的倍数不适用本结论。
- 2 脸素材右侧有第三人手臂入画（无人脸），不改变人数计数。
- 2 脸两臂序列 verdict 均为 retry（flicker 偏高），与本轮 boost 对比无关，另行登记。
- 内存：1 脸 128 臂收尾可用内存 895 MB（低于换脸任务的 900 MB 拒跑阈值），说明连续跑多臂时需间隔释放；本轮串行执行未失败。

---

## 8. 复跑命令

```powershell
cd D:\A\HCSP
$env:PYTHONIOENCODING='utf-8'
# 0) 重建素材与逐帧人数核验
& .\.venv-build\Scripts\python.exe .tmp\audit\p0_build_material.py
# 1) 四臂（各独立进程；--video/--start/--n/--boost/--out 可换素材）
& .\.venv-build\Scripts\python.exe .tmp\audit\p0_ab_run_c.py --video reports/p0_boost_ab/material/one_face.mp4 --n 15 --boost 128 --expect-faces 1 --out reports/p0_boost_ab/c_one_128
& .\.venv-build\Scripts\python.exe .tmp\audit\p0_ab_run_c.py --video reports/p0_boost_ab/material/one_face.mp4 --n 15 --boost 256 --expect-faces 1 --out reports/p0_boost_ab/c_one_256
& .\.venv-build\Scripts\python.exe .tmp\audit\p0_ab_run_c.py --video reports/p0_boost_ab/material/two_faces.mp4 --n 15 --boost 128 --expect-faces 2 --out reports/p0_boost_ab/c_two_128
& .\.venv-build\Scripts\python.exe .tmp\audit\p0_ab_run_c.py --video reports/p0_boost_ab/material/two_faces.mp4 --n 15 --boost 256 --expect-faces 2 --out reports/p0_boost_ab/c_two_256
# 2) 耗时汇总 / 逐帧质评 / 视觉对照
& .\.venv-build\Scripts\python.exe .tmp\audit\p0_timing_c.py
& .\.venv-build\Scripts\python.exe .tmp\audit\p0_ab_metrics_c.py
& .\.venv-build\Scripts\python.exe .tmp\audit\p0_ab_visual_c.py
```
