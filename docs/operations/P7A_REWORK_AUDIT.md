# P7-A 返工策略只读审计（质评抽样 → 异常判定 → 返工触发链路）

> 性质：**只读审计**。本轮未修改任何业务代码、未改 `Settings/app.json`、未 commit / 未 push。
> 日期：2026-12-30 · 版本 7.0.0.2 · 依据：P7 真实 150 帧运行留下的流水账、报告与代码。
> 结论口径：每条判断都给"代码位置 + 真实运行数据"，凡属待实测项的明确标注，不用推断代替测量。

## 0. 审计目标与验收标准

| 项 | 内容 |
| --- | --- |
| 目标 | 在不动代码的前提下，定位"单帧异常触发 700 s 级返工"的完整因果链，并给出可批准、可验收的修复方案 |
| 验收标准 | ① 链路每一环都有代码位置与真实数据支撑；② 每项问题写明影响与风险；③ 修复方案写清改动范围、验证方法与回退；④ 全程零代码改动 |
| 落位 | `docs/operations/P7A_REWORK_AUDIT.md`（已过 `placement_check`，kind=doc PASS） |
| 数据源 | `reports/p7_video_quality/work/pipeline_20261230_090417.json`、`report_20261230_090417.md`、`trace_20261230_090417.json`、`resume_20261230_090417.json` |

## 1. 真实运行基线（本次返工的唯一现场证据）

素材 `Cache/demo/target_video.mp4`：1280×720、25 fps、150 帧、每帧 5 脸；`quality_mode=sample`。

| 阶段 | 耗时 | 关键输出 |
| --- | --- | --- |
| `process` | 4 574.07 s（30.5 s/帧） | 150 帧、10 个 15 帧分片 |
| `evaluate` | 6.84 s | `quality_mode=sample`、**samples=3**；`verdict=retry`、`defect=expression`、`identity_min=0.813`、`identity_std=0.013`、`flicker=7.89` |
| `quality_map` | 0.01 s | `mode=samples`、`frames=3`、**`bad=0`**（3 个样帧全 `pass`） |
| `retry_segments` | **700.68 s** | `reason=样帧表情突变（变化 0.73）`、`segments=[9]`、`outputs.frames=15`、**`outputs.verdict=retry`** |
| `output_check` | 2.51 s | 可播放、解码 150 帧 |
| 合计 | 5 298.6 s | 返工占 **13.2%** |

返工后 `report_20261230_090417.md` 记录：**"需返工 —— 样帧表情突变（变化 0.75）"、"帧间闪烁 7.45"、"最差突变在第 75 帧（变化 75%）"**。
即：**花 700.68 s 返工后，触发返工的那项指标没有改善（0.73 → 0.75，反而更差）**，任务仍以"完成"收尾。

## 2. 链路逐环拆解（含代码位置）

### 环 1：抽样 —— 150 帧只取 3 帧

`app/ai/assistant.py:2413-2420`

```python
quality_mode = state.get("quality_mode", "sample")
if quality_mode == "full": ...
else:
    sample_k = 3 if limit <= 120 else min(6, max(3, limit // 40))
    sample_at = {max(1, round(limit * (i + 0.5) / sample_k)) for i in range(sample_k)}
    sample_at.add(limit)
```

- 150 帧 → `sample_k = min(6, max(3, 150//40=3)) = 3` → 样帧 `25/75/125`，落盘帧号为 `24/74/124`（`assistant.py:2529-2532` 记为 `frame_no-1`）。
- 覆盖：**3/150 = 2.0%** 的帧；10 个分片里只有 3 个分片被看一眼（30% 片覆盖）。
- 只有在 `process` 逐帧阶段"顺手"留图，不额外推理；`evaluate` 只评这 3 张（`assistant.py:3049-3087`）。
- `_augment_samples`（`assistant.py:2995-3028`）最多再加 3 个"遮挡/模糊事件帧"（总上限 9），本次没有事件帧，故仍为 3。

### 环 2：异常判定 —— 把"间隔 50 帧的样帧"当成"相邻帧"

`app/engines/registry.py:916-948`（`evaluate_sequence`）

```python
for f in chain((first,), stream):
    q = _evaluate(f, ...)
    if prev_expr is not None:
        cmp = quality_expression.compare(prev_expr, expr)   # 与"上一张样帧"比
        q["expression_change"] = cmp["change"]
    prev_expr = expr
...
flicker = mean(|crops[i] - crops[i-1]|)                      # 同样按"上一张样帧"
```

- 该函数语义是"序列逐帧"，但抽样模式喂进去的是 **第 24、74、124 帧**——时间上相隔 2 秒。
- 于是 `expression_change` 实际是"2 秒内的表情差"，`flicker` 是"2 秒内的画面差"（7.89/255）。
- 判定阈值（`registry.py:957-973`）：`expr_worst >= 0.55` → `verdict=retry`、`defect=expression`、reason `样帧表情突变`。本次 `0.73` 越过阈值。
- 结论：**"表情突变"这一判据在抽样模式下不成立**——它测的是采样间隔内的自然运动，不是突变。

### 环 3：触发 —— 单一样帧指标即可起返工，无二次确认

`app/ai/assistant.py:1546`

```python
if quality.get("verdict") != "pass" and not restore_wanted and 0 < res["frames"] <= 3000:
```

- 只要 `verdict != pass`（由 2 个样帧差值决定）就进入返工分支；**没有"连续 N 个样帧异常"的最低证据要求**，也没有置信度/复核环节。
- 附带的不对称：若用户本次开启 `restore`（`restore_wanted=True`），则**任何**样帧异常都不触发返工；同一份质评结论，会因无关开关而走向两种极端的处理。

### 环 4：定位 —— 缺陷是"表情"，落点却是"身份最差的样帧"

1. `quality_map`：3 个样帧全 `pass` → `bad=0` → 不补算整片逐帧（`assistant.py:2617-2620`）。
2. `_micro_runs(frame_map)` 因此为空 → **微片定向返工整条路径被跳过**（`assistant.py:1552-1558`、`1631`）。
3. 退化为分片返工，而分片选择来自 `_bad_segments`（`assistant.py:2845-2860`）：

```python
bad = [i for i, p in enumerate(per) if p.get("verdict") != "pass"]
if not bad:
    wi = quality.get("worst_index")          # ← 3 个样帧都 pass，于是取"最差身份"样帧
    bad = [int(wi)] if isinstance(wi, int) else []
```

- 本次 `worst_index` 指向第 124 帧（`identity 0.813` 为三帧最低），映射到第 9 片（帧 120–135）。
- 即：**"表情"缺陷被翻译成"身份最差那一片"，两者不是同一件事**；返工目标与缺陷无因果关系。

### 环 5：执行 —— 返工无条件打开 restore、逐帧全量检测

`app/ai/assistant.py:2890-2898`（`_rework_segments`）

```python
if embs: targets, faces = _person_targets(eng, frame, embs)   # 每帧重新取目标
...
out, n = eng.swap(frame, face, targets, restore=True,
                  restore_strength=(float(sched_args.get("restore_strength") or 0.0)
                                    or scheduler.retry_restore_base_strength()), ...)
```

- `restore=True` 是**硬编码**，与缺陷类型无关；强度回落到 `scheduler.retry_restore_base_strength()`（默认 0.55，`app/core/scheduler.py:431-437`）。
- 本次原始任务的 `restore=false`（`restore_summary: strength 0 / restored_frames 0`），返工却对 **15 帧 × 5 脸**全部加跑修复模型。
- 单元成本对比：首轮 30.5 s/帧（无 restore）vs 返工 46.7 s/帧（有 restore）→ **+16.2 s/帧（+53%）**。
  其中 restore 的占比本轮**未单独实测**（列为 P7-A 实施阶段的必测项，见 §5 R-1），不在此断言。

### 环 6：复核与采纳 —— 返工后重评了，但既无采纳门禁也无回退

`app/ai/assistant.py:1643-1665`：返工 → 重新拼接 → `_refresh_samples` → `_evaluate_samples` → 写回 `frame_quality_map`，然后……

- **没有 before/after 比较**，没有"无改善则保留原片"的分支（微片路径有 `abs(after-before) < 0.01 → blocked`，分片路径没有）。
- **第二次 evaluate 没有独立 ledger 阶段**：`stages` 里只有 1 条 `evaluate`，返工后的重评结果只体现在最终报告文本里（0.75/7.45），流水账无法直接归因。
- 本次实际后果：`retry_segments.outputs.verdict=retry`，报告仍写"需返工"，但 `attempts` 已用尽 → 直接进入 `audio_mux/report`，任务标记 done。

### 环 7（相邻问题，非本轮返工触发点）：报告把"指标缺失"当"缺陷"

`app/core/quality_assessment.py:717-719` + `806-807`：`missing_metrics` 会被并入 `defects`，标签表把 `restore` 译成 **"修复失真"**（`quality_assessment.py:38`）。
本次 `restore` 未执行 → 指标缺失 → 报告出现 **"缺陷：修复失真 / 改进建议：restore 指标缺失，无法验证"**，与"未修复"事实矛盾（P7 问题 B）。

## 3. 已定位问题清单

| ID | 问题 | 证据 | 影响 | 风险等级 |
| --- | --- | --- | --- | --- |
| PA-1 | 抽样覆盖过低且与分片不对齐（150 帧 3 帧、10 片只看 3 片） | `assistant.py:2418`、pipeline `evaluate.inputs.samples=3` | 大量帧从未被检查；返工定位缺少素材 | 高 |
| PA-2 | 序列指标把"间隔样帧"当"相邻帧" | `registry.py:916-948`、样帧 24/74/124、`flicker=7.89`、`expression 0.73` | 产生**假异常**，是本轮返工的直接起点 | **最高** |
| PA-3 | 单点异常直接起返工，无二次确认/无最低证据 | `assistant.py:1546` | 一条不可靠判据即可触发 13% 运行时 | 高 |
| PA-4 | 缺陷与落点错配：expression → 按"身份最差样帧"选片 | `assistant.py:2845-2860`、`segments=[9]` | 返工打的不是问题位置，收益无法保证 | 高 |
| PA-5 | 返工硬编码 `restore=True`，与缺陷无关 | `assistant.py:2896-2898`、46.7 vs 30.5 s/帧 | 成本结构性放大（本次 +53%/帧） | 中高 |
| PA-6 | 返工后无采纳门禁、无回退、无独立阶段记录 | `assistant.py:1643-1665`、`outputs.verdict=retry`、stages 仅 1 条 evaluate | 花 700 s 且指标变差仍按"完成"收尾，且事后无法归因 | 高 |
| PA-7 | "指标缺失"被当作"缺陷"输出 | `quality_assessment.py:717-719`、报告"缺陷：修复失真" | 报告自相矛盾，误导用户以为修复失败 | 中（口径层） |

## 4. 成本模型（本轮实测 + 待实测项）

| 项 | 数值 | 来源 |
| --- | --- | --- |
| 返工耗时 | 700.68 s | pipeline `retry_segments.seconds` |
| 返工帧数/单帧成本 | 15 帧 / 46.7 s | 700.68 ÷ 15 |
| 首轮单帧成本 | 30.5 s | 4 574.07 ÷ 150 |
| 每帧额外成本 | +16.2 s（+53%） | 差值（**归因待实测**，见 R-1） |
| 返工结果 | 指标未改善（0.73 → 0.75） | pipeline outputs + report md |
| 若按"10 帧窗口 + 不强制 restore"估算 | ≈ 10 × 30.5 = 305 s（−56%） | **纯估算，未实测，不得作为验收依据** |

## 5. 修复方案（待批准；本轮不实施）

### 5.1 建议实施顺序（按"先掐假异常、再控成本、最后补覆盖"）

| 序 | 方案 | 改动范围（预估） | 验证方法 | 回退 |
| --- | --- | --- | --- | --- |
| R-1 必测 | 先实测"返工单帧 +16.2 s"的构成（restore / 全量检测 / 编码 / 缓存） | **不改代码**，用 15 帧微片跑一次 profile | 对同一 15 帧分别跑「强制 restore」「不 restore」两臂，记录 swap/restore/detect/blend 分阶段耗时 | 无（只读测量） |
| R-2 核心 | **序列指标只在相邻帧成立**：`expression_change`/`flicker` 仅当两帧帧号连续（gap==1）才计入；样帧间隔 >1 时不计入序列指标，改为"逐样帧绝对指标"判定 | `app/engines/registry.py` 的 `evaluate_sequence`（需用户批准动共用质评函数）**或** 在 `assistant._evaluate_samples` 层做前置/后置校验（不动 registry） | 构造已知素材：连续帧真实表情变化 vs 间隔样帧，验证前者仍 retry、后者不 retry | 方案级开关（默认新逻辑，可回落旧判定） |
| R-3 核心 | **返工前二次确认（诊断窗口）**：对最差样帧取 ±5 帧连续窗口做 `evaluate_sequence`，窗口内连续 ≥2 帧异常才返工；否则记 `warning` 不返工 | `app/ai/assistant.py` 返工入口（约 `1546` 前后） | 用本轮同一素材重跑：预期不触发返工（诊断窗口无连续异常），并记录诊断耗时（估 ≈ 11 帧 × 2.3 s ≈ 25 s） | 关闭开关即回到现有单点触发 |
| R-4 核心 | **定向最小重算**：表达/闪烁类缺陷不再退化为整片重跑；诊断窗口得到连续坏帧后走 `_rework_micro`（窗口 ≤10 帧） | `app/ai/assistant.py` 分支选择（`1631` 一带） | 用构造的"连续 3 帧真实突变"素材，验证只重算窗口内帧、窗口外字节不变 | 保留 `_rework_segments` 作为兜底 |
| R-5 成本 | **restore 由缺陷决定**：仅 `sharpness/restore` 类缺陷在返工时开 restore；其余沿用原调度（本次 run 即 restore=off） | `app/ai/assistant.py:2896-2898` | 同 R-1 两臂对照 + P7-A 复跑返工耗时对比 | 保留强制开关作为显式选项 |
| R-6 采纳 | **返工采纳门禁 + 回退**：返工后比较该缺陷对应指标，无改善则保留原片并登记 `blocked`；同时新增 `evaluate_retry` 阶段记录 | `app/ai/assistant.py:1643-1665`、`app/pipeline/ledger.py` 用法 | 用本轮素材复跑：预期返工不发生（R-3 已挡住）；另构造"返工无效"场景验证回退与 `blocked` 记录 | 关闭门禁即恢复现有行为 |
| R-7 覆盖 | **抽样按秒+按片**：目标"≤6 s 每 2 s 一帧，且每分片至少 1 帧"，上限 12 帧（当前 3 帧） | `app/ai/assistant.py:2418-2420` | 记录 evaluate 用时变化（当前 6.84 s / 3 帧 ≈ 2.3 s/帧；12 帧估算 ≈ 28 s），并核对片覆盖 10/10 | 上限可配置，回落到旧公式 |
| R-8 口径 | **"指标缺失"不再进 defects**；`restore` 未执行时不输出"修复失真" | `app/core/quality_assessment.py:717-719`、报告渲染 | 单元/界面断言：`restore=false` 的报告不含"修复失真" | 纯展示层 |

### 5.2 本轮明确不做的

1. 不改阈值 `expr_worst >= 0.55`：**用调阈值掩盖"间隔帧比较"的结构性缺陷，会把真实突变也一起放过**。
2. 不改 `process` 主链（换脸/融合/跟踪/遮罩）与 P0–P6 已接入的工具。
3. 不改快速模式默认值、`swap_pixel_boost` 与任何画质参数。
4. 不做与返工无关的重构（不重写 `run_video`，不合并微片与分片两条路径的语义）。
5. 不把"5 脸 3 帧色阶异常"当成算法缺陷（用户已明确要求保留为观察项）。

### 5.3 需要用户决策的三点

| # | 决策点 | 选项 A（推荐） | 选项 B |
| --- | --- | --- | --- |
| D-1 | R-2 改哪一层 | 只在 `assistant._evaluate_samples` 层做"相邻性校验"，不动共用质评函数 | 直接修 `registry.evaluate_sequence` 的序列语义（影响面更大，需回归全部序列用例） |
| D-2 | 返工前是否强制"诊断窗口"（≈25 s/次） | 强制：宁可每次多 25 s，也不误触发 700 s | 仅在"样帧异常但帧级图全 pass"时强制；其余保持现状 |
| D-3 | 抽样上限是否提到 12 帧 | 提到 12 帧（每片至少 1 帧），接受 evaluate 时间从 6.8 s 升到 ≈28 s | 维持 3–6 帧，仅修判定逻辑 |

## 6. 建议的 P7-A 验收标准（若获批准实施）

1. **不再出现假异常触发**：用本轮同一素材（`Cache/demo/target_video.mp4`，150 帧 5 脸，sample 模式）重跑，`evaluate` 不得因"间隔样帧表情差"判 `retry`；同时用构造的"连续 2–3 帧真实突变"素材证明真实异常仍能被判出。
2. **返工范围**：出现真实 exception 类缺陷时，返工帧数 ≤ 诊断窗口（≤10 帧），不得整片 15 帧全跑；窗口外分片 SHA256 不变。
3. **成本有实测对比**：返工单帧耗时、`retry_*` 阶段总耗时与首轮对比，数字入证据文件；R-1 的归因必须有实测拆分。
4. **采纳门禁生效**：返工无效时保留原片并登记 `blocked`，流水账出现 `evaluate_retry` 阶段。
5. **报告口径一致**：`restore=false` 的报告不再出现"修复失真"。
6. **回归**：`tests/unit` 全量、`static_check`、`verify_tool_contracts`、`verify_reports --strict-tests` 全绿；新增用例覆盖 R-2/R-3/R-6。

## 7. 复核命令（只读，可随时重放）

```powershell
cd D:\A\HCSP
$py = ".\.venv-build\Scripts\python.exe"
$env:PYTHONIOENCODING = 'utf-8'

# 1) 本轮返工现场（流水账 + 报告）
& $py -c "import json;d=json.load(open('reports/p7_video_quality/work/pipeline_20261230_090417.json',encoding='utf-8'));[print(s['stage'],s['seconds'],s.get('inputs'),s.get('outputs')) for s in d['stages'] if s['stage'] in ('process','evaluate','quality_map','retry_segments')]"

# 2) 报告口径（返工结论 / 缺陷标签）
Select-String -Path reports\p7_video_quality\work\report_20261230_090417.md -Pattern "需返工|质评范围|缺陷|修复失真"

# 3) 代码位置自查
Select-String -Path app\ai\assistant.py -Pattern "sample_k|verdict\) != .pass|_bad_segments|restore=True" -Context 0,2
Select-String -Path app\engines\registry.py -Pattern "expression_change|flicker = mean|expr_worst" -Context 0,2
```

## 8. 结论

1. 本轮 700.68 s 返工是**一条假判据触发的无效返工**：样帧 24/74/124 相隔 2 秒，却被当作相邻帧计算"表情突变 0.73"，越过 0.55 阈值；返工后同一指标变成 0.75，收益为负。
2. 返工落点由"身份最差样帧"决定，与"表情"缺陷无因果关系；返工又硬编码 `restore=True`，把成本从 30.5 s/帧抬到 46.7 s/帧。
3. 返工后没有采纳门禁与回退，也没有独立阶段记录，导致"花了 13% 运行时、指标更差"仍以完成收尾。
4. 根因不是阈值松紧，而是**序列指标的时间相邻性假设**在抽样模式下不成立；因此修复顺序应为 **R-1 实测 → R-2 相邻性 → R-3 二次确认 → R-4 定向最小重算 → R-5/R-6 成本与采纳 → R-7 覆盖 → R-8 口径**。
5. 本审计未改动任何代码、配置与产物；等待批准后再进入 R-1（只读测量）与 R-2 起的代码修改。
