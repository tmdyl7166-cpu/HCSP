# P7-A / R-5 返工修复决策证据（restore 只由缺陷类型决定）

> 状态：**DONE**（2026-12-31，V5 正向证据成立 + 全量门禁 61/61 PASS）
> 已完成：代码接入 + 单测 11/11 PASS + V4/V4b 真实链路证据 + **V5f 正向证据（sharpness → 返工执行修复）** + 阶段耗时取证
> + **全量门禁真实执行（见 §13）**。
> 关联：`docs/operations/P7A_REWORK_AUDIT.md`（OP-0068 只读审计）、
> `docs/operations/P7A_REWORK_FIX_EVIDENCE.md`（OP-0069 R-1/R-2/R-3）。

## 1. 用户批准的实施边界（R-5）

| 约束 | 落地情况 |
|---|---|
| 只有 `sharpness` 类缺陷允许启用 restore | `REWORK_RESTORE_DEFECTS = ("sharpness",)` |
| `expression`/`flicker`/`seam`/`color_step` 等不得因返工强制 restore | `_rework_restore_decision()` 对其余缺陷一律 `restore=False` |
| 修复 `restore_wanted=True` 时永不返工的不对称 | 返工入口条件去掉 `and not restore_wanted` |
| 不改质量阈值 / 抽样规则 / 诊断窗口 | 未改（`quality_face_sharpness_min=25.0`、`SAMPLE_MIN/MAX`、`RETRY_DIAG_*` 原样） |
| 不动选片策略、返工后采纳门禁与回退（R-4/R-6 未批） | 未改 `_bad_segments` 选片；返工后仍不复评（见 §10 遗留） |
| R-5 单独实施、单独验收，不自动进 R-4/R-6 | 本阶段只做 restore 决策链路 |
| 不 commit / 不 push、保留工作区 | 未 commit、未 push |

## 2. 代码变更（`app/ai/assistant.py`，未提交）

| 位置 | 变更 |
|---|---|
| 常量区 | `REWORK_RESTORE_DEFECTS = ("sharpness",)` |
| `_rework_restore_decision(quality)` | 返回 `{restore, defect, reason}`：`per_frame` 中存在判不达标（`verdict != "pass"`）的 `sharpness` 帧 → `restore=True`；只有顶层 `defect=sharpness` 且没有反面证据时也给 `True`；其它/未判定 → `False` |
| `_rework_restore_params(restore, sched_args)` | 不修复 → `(False, 0.0)`；修复 → `(True, sched 强度 or scheduler.retry_restore_base_strength()=0.55)` |
| `_mark_rework_restore_failure(quality, n)` | `n>0` 时写 `quality["rework_restore_failed"]` 并返回 `True`（失败不得记成已修复） |
| 返工总入口 | 条件由 `verdict != "pass" and not restore_wanted` 改为 `verdict != "pass"`（R-3 复核门禁、帧数上限保留） |
| `retry_segments` 分支 | ledger 记 `rework_restore`/`restore_reason`；`_restore_model_for(...)` 按决策决定是否加载修复模型；`_rework_segments(..., restore=...)`；返工后写 `ledger.fallback` 说明“保留换脸结果，未计为已修复” |
| `retry_restore`（整段重跑）分支 | 同样按 `rework_restore` 传 `restore` 与 `restore_strength`（不修复时 0.0） |
| `_rework_segments(..., restore=True)` | 内部用 `_rework_restore_params`；逐帧累计 `restore_failed`/`restore_skipped`（读 `eng.last_swap_info`）；返回值新增 `restore`/`restore_strength`/`restore_failed`/`restore_skipped` |
| `_write_report` | 新增“返工修复决策：执行/不执行修复（理由）”与“返工修复失败：N 张脸未修复成功（未计为已修复）”两行 |

> 说明：微片返工路径（`_rework_micro`）不受 `rework_restore` 开关控制，它按帧级动作执行——
> `_quality_actions()` 已把 `sharpness → ["restore"]`、`expression/identity/occlusion → ["swap","blend"]`、
> `seam/edge/flicker → ["blend"]`，因此缺陷条件与 R-5 的矩阵一致，但强度取
> `scheduler.retry_restore_base_strength()`（0.55），与 `retry_segments/retry_restore` 分支的
> `rework_restore` 强度口径不同（见 §11 观察项 `P7A-RESTORE-STATS-001`）。本次未改该口径。

## 3. 单测（`tests/unit/test_p7a_rework_restore.py`，已登记进 `tools/test_runner.py` 的 ENTRIES）

`python -m unittest tests.unit.test_p7a_rework_restore -v` → **Ran 11 tests in 49.246s / OK**

| 用例 | 断言 | 结果 |
|---|---|---|
| `test_sharpness_allows_restore` | 只有 sharpness → restore=True | PASS |
| `test_expression_blocks_restore` | expression → False | PASS |
| `test_other_defects_block_restore` | flicker/seam/color_step/identity/occlusion → False | PASS |
| `test_multi_defect_with_sharpness_allows_restore` | 多缺陷含 sharpness → True | PASS |
| `test_pass_frames_do_not_enable_restore` | 只有 pass 帧的 sharpness 不触发 | PASS |
| `test_undetermined_blocks_restore` | 未判定 → False | PASS |
| `test_params_zero_strength_when_no_restore` | 不修复 → 强度 0.0 | PASS |
| `test_params_uses_sched_or_base_strength` | 修复 → 0.42 / 0.55 | PASS |
| `test_failure_marks_quality` | 失败留痕 | PASS |
| `test_no_restore_sends_zero_strength` | 桩引擎实跑 `_rework_segments(restore=False)`：4 次 swap 全 `restore=False`、强度 0.0 | PASS |
| `test_restore_path_and_failure_are_reported` | `restore=True` → 0.55；4 帧×2 脸失败 → `restore_failed=8`、`restore_skipped=4` | PASS |

> 这 11 条只证明**决策与参数**正确，不证明真实链路效果；真实证据见 §4–§9。

## 4. 真机证据总览

素材族：`reports/p7a_work/v2/v2_cut.mp4`（24 帧硬切，5 脸，1280×720、25 fps）与 V5 系列自建素材（§8）。
参数：`quality_mode=full`、`segment_frames=10`、CPU、同一模型与源脸。

| 运行 | 素材/首轮 restore | 代码版本 | attempts | 返工是否执行 | rework_restore | 总耗时 | 结论用途 |
|---|---|---|---|---|---|---|---|
| V2 | v2_cut / 默认开 | P7-A（R-1~R-3） | 1 | 否（入口被 `not restore_wanted` 挡住） | 无 | 1022.18 s | 旧不对称现场 |
| V3 | v2_cut / `force_restore=False` | P7-A（R-1~R-3） | 2 | 执行 `retry_segments`（**带** restore） | 无（旧代码无此字段） | 1295.88 s | 旧返工耗时基准 |
| V4 | v2_cut / 默认开 | **R-5** | 2 | **未执行**（被 R-3 复核拦下，见 §5） | `false`（expression） | 566.97 s | 不对称已修 |
| V4b | v2_cut / `force_restore=False` | **R-5** | 2 | **执行** `retry_segments`（**不带** restore） | `false`（expression） | 668.13 s | expression 不修复仍返工 |
| v5b | 整帧 σ=3 模糊 / 默认开 | **R-5** | 1 | 否（首轮输出即 pass） | `false`（undetermined：未进入返工） | 790.76 s | 素材死路 1 |
| v5d | 2× 大脸 / 默认开 | **R-5** | 2 | 执行 `retry_segments`（**不带** restore） | `false`（expression） | 339.62 s | 素材死路 2 |
| v5e | 2× 大脸 + 决策探针 | **R-5** | 2 | 执行 `retry_segments`（**不带** restore） | `false`（expression） | 241.51 s | 决策正确性复核 |
| **v5f** | **3× 大脸 / 默认开** | **R-5** | **2** | **执行 `retry_micro`（带 restore）** | **`true`（sharpness）** | **1660.85 s** | **R-5 正向证据** |

台账：`reports/p7a_work/{v2,v3,v4,v4b,v5b,v5d,v5e,v5f}/pipeline_*.json`；
结果摘要：`.tmp/audit/p7a_v4_result.json`、`p7a_v4b_result.json`、`p7a_v5d_result.json`、`p7a_v5f_result.json`；
阶段耗时：`.tmp/audit/p7a_r5_stages.json`（由 `.tmp/audit/p7a_r5_stages.py` 只读提取，含 `retry_micro` 桶）。

## 5. V4：不对称已修，但被 R-3 复核拦下（同时暴露片尾窗口问题）

- `attempts=2`，说明“首轮开了 restore”不再让返工分支整体跳过 → **PA-3 的逻辑不对称已消除**；
  旧代码同条件（V2）根本进不到返工分支，也不会产生 `diagnose_window` 阶段。
- `meta.rework_restore = {restore:false, defect:"expression", reason:"缺陷类型=expression，修复对该类缺陷无效"}`；
  `quality.rework_restore` 同值 → 决策被判成“不修复”，符合 R-5 矩阵。
- 但 `meta.retry_gate` = “窗口第 19–29 帧最多连续 0 帧异常（要求 ≥2 帧），单样帧异常不足以返工”，
  `retry_diagnosis = {confirmed:false, anchor:23, start:18, end:28, checked:6, max_run:0, bad_frames:[]}`。
  原因：首轮开 restore 后 `expression_worst_frame` 从 12 漂到 **23**（片尾前一帧），锚点 ±5 的窗口
  `18–28` 被 24 帧的视频末尾截断成 6 帧，硬切发生在第 11→12 帧，落在窗口之外，因此“复核未复现”。
- 结论：V4 只能证明“restore 开启不再阻断返工入口 + 缺陷类型决策正确”，**不能**证明返工执行。

## 6. V4b：expression 缺陷“不修复但照常返工”的真实证据

`retries[0] = {action:"restore_segments", attempt:2, segments:[3], verdict:"retry",
reason:"相邻样帧表情突变（变化 0.84）", rework_restore:false,
restore_reason:"缺陷类型=expression，修复对该类缺陷无效", restore_failed:0}`

阶段耗时（`.tmp/audit/p7a_r5_stages.json`）：

| 阶段 | V3（旧：返工带 restore） | V4b（新：返工不带 restore） | 变化 |
|---|---|---|---|
| `process`（首轮） | 1081.14 s | 526.22 s | 不同机况，不作比较 |
| `evaluate` + `quality_map` | 26.08 s | 9.54 s | 同上 |
| `diagnose_window` | 9.58 s | 7.26 s | 同上 |
| `retry_segments`（返工） | **146.81 s**（4 帧） | **108.23 s**（4 帧） | **−26.3%** |
| 折算每帧返工 | 36.70 s/帧 | 27.06 s/帧 | −9.64 s/帧 |
| 返工占总耗时 | 11.3 % | 16.2 % | 返工基准不同，别直接比百分比 |

每帧返工成本与 R-1 只读测量（`restore=True` 32.9 s/帧 vs `restore=False` 21.8 s/帧，Δ≈11.1 s/帧）
方向一致：同一个 expression 缺陷，不跑修复模型后返工阶段少了约 1/4 的墙钟时间。

`restore_failed=0`：`_rework_segments` 读 `eng.last_swap_info` 累计，未修复路径不计失败。

## 7. 阶段耗时取证（V5f 与全部对照，同一提取器）

`.tmp/audit/p7a_r5_stages.py v3 v4 v4b v5b v5d v5e v5f` → `.tmp/audit/p7a_r5_stages.json`
（脚本按 stage 名分桶：prepare / first_pass / evaluate / diagnose / rework（含 `retry_micro`）/ writeout）

| 运行 | prepare | 首轮 process | evaluate(+quality_map) | diagnose | 返工 | writeout | 总耗时 | 返工占比 |
|---|---|---|---|---|---|---|---|---|
| v3 | 29.29 | 1081.14 | 26.08 | 9.58 | 146.81（retry_segments） | 0.40 | 1295.88 | 11.3 % |
| v4 | 6.15 | 540.20 | 12.01 | 7.11 | 未执行 | 0.72 | 566.97 | 0.0 % |
| v4b | 15.46 | 526.22 | 9.54 | 7.26 | 108.23（retry_segments） | 0.51 | 668.13 | 16.2 % |
| v5b | 18.91 | 755.32 | 14.64 | — | 未执行 | 0.85 | 790.76 | 0.0 % |
| v5d | 12.94 | 256.67 | 4.79 | 4.46 | 57.01（retry_segments） | 0.37 | 339.62 | 16.8 % |
| v5e | 25.14 | 142.37 | 17.11 | 2.52 | 52.52（retry_segments） | 0.73 | 241.51 | 21.7 % |
| **v5f** | **10.17** | **770.50** | **7.21** | **—（微片路径无诊断窗）** | **870.81（retry_micro ×2）** | **0.44** | **1660.85** | **52.4 %** |

v5f 返工两轮：`retry_micro` 第 1 次 390.48 s、第 2 次 480.33 s（各 15 帧，含逐帧 restore）；
两次之间差值来自机况与缓存，不作为性能结论。首轮 770.50 s / 15 帧 ≈ 51.4 s/帧（1286×1286 大脸单脸素材）。

## 8. V5 素材迭代：两条已实测的死路（保留现场，不覆盖）

用户要求 V5 必须用“真实锐度不足素材”。三次迭代均以真机流水线验证，前两次均未产出 sharpness 触发：

**死路 1（v5b：把整帧模糊化）**
- 素材：`Cache/demo/target_video.mp4` 第 120–134 帧整帧 GaussianBlur σ=3，15 帧 1280×720，`reports/p7a_work/v5b/r5_soft.mp4`（已校验可解码 15 帧）。
- 单帧预检：直接 `eng.swap` 后 `face_sharpness` 13.8–20.8 → `retry/sharpness`。
- 真机结果：`verdict=pass / attempts=1`（790.76 s），输出实测 `face_sharpness` 110.2 ⇒ **inswapper 会重建人脸高频**，
  输入整帧模糊不等于输出人脸偏软，素材路径无效。
- 另：上一轮（20:10:15）被掉线中断的 `reports/p7a_work/v5/pipeline_20261230_201015.json` 是不完整 JSON、
  `v5/r5_soft.mp4` 不可解码（`moov atom not found`），已保留不覆盖、**不作证据**。

**死路 2（v5d/v5e：把脸区放大 2× 做“高清特写”）**
- 素材：帧 120 第 2 张脸（box `[591,203,96,134]`）pad 1.6、放大 2×（858×858），`v5d/v5e/r5_bigface.mp4`。
- 单帧探针：换脸后 `face_sharpness` 18.0 → `retry/sharpness`；真机首轮输出实测 **33.01（pass）**，
  只有序列级表达突变（0.76）触发返工，`rework_restore=false`（expression）。
- `.tmp/audit/p7a_r5_v5e_decision.json` 抓真实决策输入：`per_frame` 15 帧**全部 pass**、`defect=""`，
  顶层 `defect=expression` → `_rework_restore_decision` 返回 `false` 属**符合当前规则的正确行为**，不是代码缺陷。
- 返工后再评估 33.01 → 24.52（`improved_frames=0`，重编码变软），属 R-4/R-6 采纳门禁范围，本轮不裁决。
- 其他已实测无效路径：软化来源照片（σ=1.5/2.5/4、下采样 0.5/0.35）换脸后 `face_sharpness` 94–97 全 pass
  （`.tmp/audit/p7a_r5_probe2.json`、`p7a_r5_probe2_measure.json`）。

**有效路线（v5f：脸区放大 3×）**
- 素材：同 box 按 3× 建帧 → `reports/p7a_work/v5f/r5_bigface3x.mp4`，1286×1286、15 帧、单脸，crop `(424,55,853,484)`。
- 预检（脚本出口判定，不通过就不启动流水线）：
  `PREFLIGHT {"ok": true, "face_sharpness": 7.7, "identity": 0.801, "verdict": "retry", "defect": "sharpness", "faces": 1}`。

## 9. V5f：sharpness → 返工执行修复的**正向证据**（本轮核心）

台账 `reports/p7a_work/v5f/pipeline_20261230_230034.json`；结果摘要 `.tmp/audit/p7a_v5f_result.json`；
成片 `result_20261230_230034.mp4`（首轮）→ `result_20261230_230034_retry.mp4`（返工后）。

| 取证点 | 实测值 | 判定 |
|---|---|---|
| 缺陷类型 | 15/15 帧 `verdict=retry / defect=sharpness`（`face_sharpness` 11.4–14.2 < 阈值 25） | 真实锐度不足 |
| 返工决策 | `meta.rework_restore = {restore:true, defect:"sharpness", reason:"样帧缺陷含锐度不足（sharpness）"}` | **restore=true** |
| 返工是否执行 | `attempts=2`；`retries[0..1] = {action:"micro", micro_segments:[1–10, 11–15], actions:["restore"]}` | 执行 `retry_micro` |
| 修复模型实际调用 | 包裹 `scheduler.retry_restore_base_strength` 计数：**45 次，全部 0.55**（首轮 selective 15 + 两轮微片各 15）；每帧均写 `restore_faces(strength=0.55)` | 真实调用 |
| 修复前后锐度（逐帧） | 首轮 avg **12.61** → 返工后 avg **17.68**；15/15 帧提升（最低 16.5、最高 19.5） | 有提升 |
| 是否达阈值 | 17.68 < 25.0 ⇒ 最终仍 `retry`（`improved_frames=15`） | 未达标（属 R-4/R-6） |
| 报告行 | `返工修复决策：执行修复（样帧缺陷含锐度不足（sharpness））`；`微片返工记录`4 条均标 `restore` | 文案与事实一致 |
| 失败计数 | `rework_restore_failed=null`、报告无“返工修复失败”行 | 未发生失败 |
| 阶段耗时 | process 770.50 s → evaluate 7.20 s → `retry_micro` 390.48 s + 480.33 s（占总 52.4 %） | 见 §7 |
| 峰值内存 | 3860.0 MB | 机况记录 |

**结论边界（必须与下面的观察项一起读）**
1. 正向证据成立：真实 sharpness 缺陷 → 缺陷类型决策给出 `restore=true` → 返工真实执行修复 → 锐度 15/15 帧提升。
2. 但**修复后仍不达采纳阈值**（17.68 < 25）：这轮只证明“修复被真实执行且有效果”，**不能**宣称“锐度问题已修复”。
3. 返工后身份相似度从 0.499–0.514 降到 0.428–0.454（USM 强化纹理的副作用），本轮只记录不改参。
4. 本轮未覆盖“修复失败的真实链路”（用户要求不得人为破坏模型制造失败证据），继续标 **NOT RUN**。

## 10. 仍未证明的两件事（不得用本文件结论代替）

1. **修复失败的真实链路表现**：只有桩引擎单测（`restore_failed=8` → `rework_restore_failed=8`）；
   真实失败需人为破坏修复模型/路径，**未获授权，不做**，状态维持 NOT RUN。
2. **返工后是否有采纳门禁**：V4b/V5f 返工后都没有新的 `evaluate` 阶段，`verdict` 仍是首轮或重算值
   （V5f 的 after 锐度由离线测量通道 `registry._evaluate` 得到，不是流水线二次质评）→ 属 R-4/R-6，未批准，未改。

## 11. 后续问题登记（本次不改）

| 编号 | 问题 | 证据 | 影响 | 建议 |
|---|---|---|---|---|
| P7A-TAIL-001 | 复核窗口在视频片尾被截断：锚点靠近末帧时 `start–end` 只剩几帧，真实连续异常落在窗口外会被判“未复现”，从而不返工 | V4 `retry_diagnosis={anchor:23,start:18,end:28,checked:6,max_run:0}` | 片尾附近的真实缺陷可被放过 | 后续单独立项：窗口向片头方向平移而不是裁剪；不属 R-3 已批范围，本次未改 |
| P7A-R4-R6-OPEN | 返工后无 before/after 采纳门禁、无回退（用户未批） | V4b/V5f 无二次 `evaluate` | 返工可能“看起来做了”但未验证 | 等用户单独批准 R-4/R-6 |
| P7A-TRACK-MS | `track_ms` 恒为 0（P7-B，未批） | `docs/operations/P7_PERFORMANCE_AUDIT.md` | 性能归因缺跟踪耗时 | 单独实施 P7-B |
| P7A-RESTORE-STATS-001 | `restore_summary` 口径不聚合微片返工：V5f 里 `restored_frames=0 / avg_strength=0.0`，而 `selective_restores=15`；微片路径的 30 次 `restore_faces` 不进任何汇总字段，`restore_trace_path` 为空 | V5f `restore_summary={strength_used:0.75, restored_frames:0, avg_strength:0.0, selective_restores:15}`、`restore_trace_path=null`、`strength_reads=45×0.55` | 只看 `restore_summary` 会误判“没修复”；审计需叠加 `strength_reads` | 归入监控/统计口径类（与 P7-B 同族），单独批准后再改 |
| P7A-RESTORE-STRENGTH-001 | 微片路径 restore 强度固定 0.55（`retry_restore_base_strength`），`rework_restore` 分支用 sched 强度（本机 0.75）——两条返工路径强度口径不一致 | `_rework_micro` L2902–2904 与 `_rework_restore_params` | 同一缺陷两类返工修复力度不同，横向比较需注意 | 属参数统一，未批，未改 |

## 12. 证据文件索引

| 路径 | 内容 |
|---|---|
| `.tmp/audit/p7a_r5_probe.json` | 软化强度探针（σ=3 → face_sharpness 8.3） |
| `.tmp/audit/p7a_r5_probe2.json` / `p7a_r5_probe2_measure.json` | 软化来源照片探针（换脸后 94–97 全 pass） |
| `.tmp/audit/p7a_r5_probe3.json` | 脸区放大探针（2×/3× 后 18.0 / 6.7 / 11.9 / 5.0） |
| `.tmp/audit/p7a_r5_sharp_diff.py` | 同帧直接 swap 13.8 vs 流水线输出 110.2 的对照脚本 |
| `.tmp/audit/p7a_r5_v4.py` / `.log` / `p7a_v4_result.json` | V4（首轮 restore 开） |
| `.tmp/audit/p7a_r5_v4b.py` / `.log` / `p7a_v4b_result.json` | V4b（expression 不修复但返工） |
| `.tmp/audit/p7a_r5_v5.py` | V5 第一版（运行被掉线中断，保留、不作证据） |
| `.tmp/audit/p7a_r5_v5b.py` / `.log` | V5b（整帧模糊死路） |
| `.tmp/audit/p7a_r5_v5d.py` / `p7a_r5_v5d_inspect.py` | V5d（2× 大脸死路）+ 产物探针 |
| `.tmp/audit/p7a_r5_v5e.py` / `p7a_r5_v5e_decision.json` | V5e（决策输入探针：per_frame 全 pass、defect=expression） |
| `.tmp/audit/p7a_r5_v5f.py` / `.log` / `p7a_v5f_result.json` | **V5f 正向证据（含强度读取探针、前后锐度逐帧）** |
| `.tmp/audit/p7a_r5_stages.py` / `p7a_r5_stages.json` | 阶段耗时提取器与结果（v2/v3/v4/v4b/v5b/v5d/v5e/v5f） |
| `reports/p7a_work/v4/`、`v4b/` | 两次真机运行的成片、report、pipeline、trace |
| `reports/p7a_work/v5/` | 被中断的 V5 首次运行产物（pipeline JSON 不完整、`r5_soft.mp4` 不可解码，仅作现场保留） |
| `reports/p7a_work/v5b/` | 整帧模糊素材与 pass 结果（死路 1） |
| `reports/p7a_work/v5d/`、`v5e/` | 2× 大脸素材与 expression 返工结果（死路 2） |
| `reports/p7a_work/v5f/` | **3× 大脸素材、首轮与返工成片、report、pipeline（R-5 正向证据）** |
| `tests/unit/test_p7a_rework_restore.py` | R-5 单测（11 用例，已登记 ENTRIES） |

## 13. 全量门禁执行记录（2026-12-31，真实单次运行）

| 门禁 | 命令 | 结果 |
|---|---|---|
| unit 套件 | `python -m tools.test_runner --suite unit` | **61 项全 PASS / 0 失败 / 0 错误 / 0 未执行 / 0 超时，727 用例，937.71 s**（`reports/test_results.json` generated 2026-12-31 02:28:26） |
| 静态检查 | `python -m tools.static_check` | **378 文件 / 0 错误 / 42 警告** |
| 版本一致性 | `python -m tools.quality_gates.verify_versions` | PASS（7.0.0.2 一致） |
| 工具契约 | `python -m tools.quality_gates.verify_tool_contracts` | PASS 48/48，1 条警告（`dist/` 不存在，跳过权重混入检查） |
| 报告一致性 | `python -m tools.quality_gates.verify_reports --strict-tests` | PASS（事实区块与 `reports/static_check.json`、`reports/test_results.json` 吻合） |

**7 项内存门禁真实执行（不是 SKIP）**：`selftest_report`（15 用例 / 139.79 s）、`selftest_quality`、
`selftest_ai`（33.23 s）、`selftest_audio`（14 用例 / 188.29 s）、`selftest_model_hotswap`（75.25 s）、
`selftest_degradation`（12 用例 / 15.97 s）、`selftest_session_lifecycle`（6 用例 / 167.87 s）——全部 PASS。
判定口径：`tools/test_runner.py` 的 `MEMORY_MIN_MB=2500`，由 `resources.available_mb()`（`ullAvailPhys`）在每个
`requires=("memory",)` 条目开始时判定一次；本轮起跑可用内存 3625 MB（`.tmp/audit/gate8_mem.txt`），运行中在
1.4–3.7 GB 间波动，上述 7 项判定时均 ≥2500 MB，因此未触发 SKIP。

**此前失败尝试如实保留（全部作废，不作结论）**
| 轮次 | 日志 | 结果 |
|---|---|---|
| 1 | `.tmp/audit/p7a_r5_unit_gate.log` | 30/61 时设备掉线，进程被杀 |
| 2 | `.tmp/audit/p7a_r5_unit_gate2.log` | 61 项跑完但 **54 PASS / 7 未执行**（可用内存 <2500 MB，7 项内存门禁 SKIP） |
| 3 | `.tmp/audit/p7a_r5_unit_gate3.log` | 1–56 项全 PASS（含前一轮 SKIP 的 3 项）后设备掉线，剩 5 项未跑 |
| 4 | `.tmp/audit/gate4.out` | 46/61 时可用内存跌到 1505 MB，主动终止（后续内存门禁必 SKIP） |
| 5 | `.tmp/audit/gate5.out` | 43/61 时设备掉线中断 |
| — | `.tmp/audit/gate6.out` / `.err` | 28/61 时进程收到 `^C` 中断 |
| — | `.tmp/audit/gate7.out` | 用计划任务起进程，环境与原会话不同导致 `test_modnet_backend` 报 0 用例 FAIL（单独与会话内复跑均 12 用例 PASS），该轮作废 |
| **定稿** | **`.tmp/audit/gate8.out`** | **61/61 PASS / 727 用例 / 937.71 s，7 项内存门禁全部真实执行** |

> 口径纪律：定稿轮由 `Start-Process -WindowStyle Hidden` 起独立进程（PID 4452，独立控制台，避免 `^C` 广播），
> 起跑可用内存写在 `.tmp/audit/gate8_mem.txt`；掉线、`^C`、内存不足而中断的轮次一律不拼数据、不当作通过。
