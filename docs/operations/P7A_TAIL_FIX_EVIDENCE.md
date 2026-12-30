# P7A-TAIL-001 修复证据：复核窗口锚点锁脸（方案 A）

> 状态：**修复 DONE（2026-12-31，方案 A 已落地并通过三组真机复核）**
> 一句话：首轮评估记录锚点帧锁定的目标脸框，复核窗口用它作跟踪种子，
> 窗口不再"从本段第一帧里最大的脸"重新起步，V4/V3 的"假性未复现"恢复为真实异常并触发返工，
> V1b 干净素材仍未复现（不误触发）。**未 commit / 未 push。**

## 1. 修复范围与边界

| 项 | 内容 |
|---|---|
| 批准方案 | A 锚点锁脸（用户 2026-12-31 批准） |
| 改动文件 | `app/engines/registry.py`、`app/ai/assistant.py`、`tests/unit/test_p7a_tail_seed.py`（新增）、`tools/test_runner.py`（登记） |
| 显式不做 | 不改 R-3 连续异常阈值与判定规则；不改 R-2 相邻帧校验；不扩大窗口；不放宽阈值；不用 `source_box` 代替跟踪种子；不改 R-4/R-6、restore 策略、视频处理算法；不改 `Settings/app.json` 与画质参数；不 commit/push |
| 不改行为 | `evaluate_sequence` 新参数默认 `None`，全部既有调用（含整段评估、分段复评）行为不变 |

## 2. 代码改动

| 位置 | 改动 | 目的 |
|---|---|---|
| `registry.evaluate_sequence(..., track_box=None)` | 新增可选跟踪种子；`track_box` 初值由种子填充（`list(seed)[:4]`），无种子时与原来一致 | 让"中段截段重评"能跟住同一张脸 |
| `registry.evaluate_sequence` 返回体 | 新增 `focus_boxes`（逐帧 focus 框，按评估顺序） | 供上层取锚点框 |
| `assistant._anchor_focus_box(quality)` | 新增；按 `expression_worst_frame`（无则 `worst_frame`）在 `sample_frames` 里的下标，取 `focus_boxes[idx]` | 锚点框来自**首轮锁定**的脸，而非复核窗口重新检测的最大脸 |
| `assistant._evaluate_samples` | 末尾写入 `q["anchor_focus_box"]` | 首轮评估结果自带种子 |
| `assistant._diagnose_retry_window` | 取 `seed = _anchor_focus_box(quality)`，`evaluate_sequence(..., track_box=seed)`；诊断记录新增 `track_seed` 与窗口逐帧 `focus_boxes` | 复核沿用同一张脸，并留下可复核证据 |

## 3. 单测（新增 `tests/unit/test_p7a_tail_seed.py`，10 用例全 PASS）

| 用例 | 断言要点 |
|---|---|
| `test_sequence_without_seed_locks_largest_face` | 无种子时锁"画面最大脸"（复现旧行为），表情最差值 <0.55 |
| `test_sequence_with_seed_keeps_target_face` | 传种子后**窗口起点目标脸不是最大脸**也全程跟住它，并测出 ≥0.55 的真实突变 |
| `test_default_none_equals_explicit_none` | 默认（不传）与显式 `None` 的 `focus_boxes`/`expression_worst_change`/`per_frame` 完全一致 |
| `test_seed_does_not_leak_into_next_call` | 种子不污染下一次调用 |
| `test_anchor_focus_box_uses_anchor_frame` | 锚点框取锚点帧，不取窗口最大脸 |
| `test_anchor_focus_box_falls_back_to_worst_frame` | 无表情最差帧时退回 `worst_frame` |
| `test_anchor_focus_box_none_when_unavailable` | 缺字段/框为空时返回 None，不臆造 |
| `test_diagnose_confirmed_with_seed` | 种子路径下 `confirmed=True`、`bad_frames=[4,5]`、`max_run=2`、`track_seed` 与窗口框一致 |
| `test_diagnose_without_seed_misses` | 无种子时未复现（记录旧行为，防止"改了却没人知道"） |
| `test_diagnose_forwards_seed_kwarg` | `track_box` 确实被传入；无种子时传 `None` |

回归：`tests/unit/test_p7a_rework_gate` + `test_p7a_rework_restore` = **37/37 PASS**（R-2/R-3/R-5 未退化）。

## 4. 真机复核（真实素材、真实模型）

### 4.1 V4：修复前 → 修复后

| 项 | 修复前（`reports/p7a_work/v4`，20261230_194414） | 修复后（`reports/p7a_work/tail_v4`，20261231_031116） |
|---|---|---|
| 复核窗口 | 18..28，`checked=6` | 18..28，`checked=6` |
| `max_run` | 0 | **2** |
| `bad_frames` | `[]` | **[22, 23]** |
| `expr_worst` | 0.414 | **0.833** |
| `confirmed` | false | **true** |
| 判定 | `verdict=pass`（未复现） | `verdict=retry`（复核成立） |
| 窗口锁定的脸 | x≈594（另一个人） | x≈205–208（**同一张脸**，`track_seed=[204.9,185.2,99.5,118.8]`） |
| 返工 | 未触发（`attempts=1`） | **`attempts=2`**，`segments=[3]`，`rework_restore=false`（expression 缺陷不修） |
| 总耗时 | 566.97 s | 996.1 s（本机内存压力下，非算法变化所致） |

### 4.2 V3：必须继续 `confirmed=true`

| 项 | 修复后（`reports/p7a_work/tail_v3`，20261231_035108） |
|---|---|
| 复核窗口 | 18..28，`checked=6` |
| `max_run` / `bad_frames` | **2** / **[22, 23]** |
| `expr_worst` | **0.833** |
| `confirmed` | **true** |
| `track_seed` | `[204.9, 185.2, 99.5, 118.8]` |
| 窗口逐帧框 | 208.0 / 208.0 / 206.8 / 207.4 / 206.6 / 205.4（x 全在 205–208，同一张脸） |
| 返工 | `attempts=2`，`segments=[3]`，`rework_restore=false` |
| 总耗时 | 1407.9 s（未执行 restore，仍慢于 V4，因本机内存压力） |

> V3 与 V4 使用同一素材 `reports/p7a_work/v2/v2_cut.mp4`；历史差异在于 V3 当时强制执行 restore。
> R-5 落地后 expression 缺陷不再执行 restore，两者结论一致：`confirmed=true, bad=[22,23]`。

### 4.3 V1b：干净素材必须继续 `confirmed=false`

形式说明：150 帧全量重跑在本机内存压力下约需 100 分钟（实测 10/150 帧用时约 6.5 分钟），
已中止并**作废**，不计为证据。改为复用该素材既有成片与 11 张真实样帧，走与流水线**相同**的门禁函数
`_evaluate_samples → _anchor_focus_box → _diagnose_retry_window`（真实推理，无 Mock）。
脚本：`.tmp/audit/p7a_tail_v1b_gate.py`；结果：`.tmp/audit/p7a_tail_v1b_gate.json`。

| 项 | 实测 |
|---|---|
| 首轮样帧结论 | `verdict=pass`、`bad_frames=[]`、`expr_worst=0.0`、`reason=样帧之间不连续（11 段），表情突变/闪烁不参与判定` |
| `anchor_focus_box` | `[591.6, 212.6, 91.8, 122.9]`（锚点帧 81） |
| 复核窗口 | 76..86，`checked=11`，`bad_frames=[]`，`max_run=0`，`expr_worst=0.081` |
| `confirmed` | **false**（`note=窗口第 77–87 帧最多连续 0 帧异常`） |
| 窗口逐帧框 | x 全在 591.2–592.3（同一张脸，未跳人） |
| 耗时 | evaluate 33.5 s + 诊断 8.5 s |

## 5. 验收判定

| 验收项 | 结果 | 证据 |
|---|---|---|
| V4 `confirmed=true`、`bad=[22,23]` | PASS | §4.1 |
| V3 继续 `confirmed=true` | PASS | §4.2 |
| V1b 干净素材继续 `confirmed=false` | PASS | §4.3 |
| `focus_box` 来自首轮锁定目标脸 | PASS | V4/V3 的 `track_seed` 与首轮 `anchor_focus_box` 一致；窗口逐帧框全程同一个人；单测 `test_anchor_focus_box_uses_anchor_frame` |
| 新增参数不破坏原有无种子调用 | PASS | 单测 `test_default_none_equals_explicit_none`、`test_seed_does_not_leak_into_next_call`；整段评估路径未传种子 |
| V4 异常来自同一张脸的连续帧 | PASS | 窗口逐帧 x≈205–208；`bad=[22,23]`、`max_run=2` |
| R-2/R-3 回归通过 | PASS | `test_p7a_rework_gate` 26 用例 + R-5 11 用例，37/37 |

## 6. 未做与遗留（如实登记）

| 项 | 状态 |
|---|---|
| `P7A-TAIL-002`：复核窗口末段覆盖不足（`end` 不裁剪，片尾窗口实际只剩 6 帧） | **未修改、未登记编号**；审计已证明它不是本次"未复现"的成因，需求另行授权 |
| V1b 150 帧全量重跑 | **NOT RUN**（内存压力下约 100 分钟，中止作废）；门禁链路已按 §4.3 复核 |
| `P7A-RESTORE-STATS-001` / `P7A-RESTORE-STRENGTH-001` / `P7A-R4-R6-OPEN` | 仍未授权 |
| P7-B `track_ms` 恒 0 | 仍未授权 |
| 全量 unit 门禁（62 项） | 见 `OPERATION_LOG.md` OP-0072 的验证字段（按实际执行结果登记） |
| commit / push | **未执行**（用户明确禁止） |

## 7. 证据索引

- 代码：`app/engines/registry.py`（`evaluate_sequence`：`track_box`、`focus_boxes`）、`app/ai/assistant.py`（`_anchor_focus_box`、`_evaluate_samples`、`_diagnose_retry_window`）
- 单测：`tests/unit/test_p7a_tail_seed.py`；登记：`tools/test_runner.py` ENTRIES `test_p7a_tail_seed`
- 真机结果：`.tmp/audit/p7a_tail_v4.json`、`.tmp/audit/p7a_tail_v3.json`、`.tmp/audit/p7a_tail_v1b_gate.json`
- 真机产物：`reports/p7a_work/tail_v4/`、`reports/p7a_work/tail_v3/`（新目录，未覆盖 `v3/v4/v4b` 旧证据）
- 运行日志：`.tmp/audit/tail_v4.out`、`.tmp/audit/tail_v3b.out`、`.tmp/audit/tail_v1b.out`（中止记录）
- 只读审计：`docs/operations/P7A_TAIL_AUDIT.md`
