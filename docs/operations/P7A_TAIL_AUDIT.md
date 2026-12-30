# P7A-TAIL-001 只读审计：返工前连续帧复核为何"未复现"

> 状态：**只读审计 DONE（2026-12-31）；修复已按方案 A「锚点锁脸」实施并通过三组真机复核，
> 见 `docs/operations/P7A_TAIL_FIX_EVIDENCE.md`（修复 DONE）**
> 结论一句话：登记为"片尾窗口被截断"的问题，实测**真实根因是复核窗口重新锁脸**——
> `_diagnose_retry_window` 把窗口帧当成一段新序列交给 `registry.evaluate_sequence`，
> 该函数用"本段第一帧里最大的脸"起步跟踪，于是窗口锁到的常常不是首轮被判定的那张脸；
> **截断确实存在，但不是本次漏判的成因**（把窗口从 6 帧补满到 11 帧，结果一模一样）。
> 本次仅取证与方案，不改任何业务代码、配置、阈值，不 commit/push。

## 1. 取证边界

| 项 | 做法 |
|---|---|
| 代码 | 只读 `app/ai/assistant.py::_diagnose_retry_window`（L3034–3093）、`_read_frame_window`（L3011）、返工入口门禁（L1570–1589）、`app/engines/registry.py::evaluate_sequence`（L891–1025）、`_track_face`（L873–888） |
| 数据 | 只读 V4 台账/报告/成片：`reports/p7a_work/v4/pipeline_20261230_194414.json`、`report_20261230_194414.json`、`result_20261230_194414.mp4`、`artifacts_20261230_194414/sample_*.jpg` |
| 探针 | `.tmp/audit/p7a_tail_probe.py`、`p7a_tail_probe2.py`、`p7a_tail_probe3.py`（复用项目真实 `registry`，不做 Mock；只写 `.tmp/audit/*.json`） |
| 未做 | 未改 `assistant.py`/`registry.py`/阈值/配置；未跑流水线；未改 R-3 行为；未 commit/push |

## 2. 现场事实（V4，20261230_194414）

| 环节 | 实测 |
|---|---|
| 首轮抽样 | `sample_frames = 0..23`（24 帧全抽，`pairs=23`、`runs=1`）；`expression_worst_change=0.85`、`expression_worst_frame=23` |
| 首轮逐帧 | `per_frame[23].expression_change=0.850`（其余 ≤0.124），`verdict=pass`，序列结论 `defect=expression` |
| 复核窗口 | `retry_diagnosis={anchor:23, start:18, end:28, checked:6, max_run:0, bad_frames:[], expr_worst:0.414, verdict:"pass"}` → 未复现、不返工（warning） |
| 窗口为何只剩 6 帧 | 视频共 24 帧（0..23），`start=max(0,23-5)=18`、`end=23+5=28`，`_read_frame_window` 读到末帧即停 → 18..23 共 6 帧（本应 11 帧） |

## 3. 三次口径对照（同一成片、同一源脸、阈值 0.45）

| 口径 | 读入帧 | `expr_worst` | R-3 规则下的 bad runs | 判定 |
|---|---|---|---|---|
| 成片整段 0..23 | 24 | **0.833** | `[[11,12], [22,23]]`，`max_run=2` | 异常真实存在（复现首轮 0.85） |
| 复核窗口 18..23（现状） | 6 | 0.414 | `[]` | 未复现 → 不返工 |
| 窗口 13..23（把尾窗向左补满 11 帧） | 11 | 0.414 | `[]` | **依旧未复现** ⇒ 截断不是成因 |
| 只喂 22、23 两帧 | 2 | 0.045 | `[]` | 失真更极端 |
| 18..23 但用整段序列的锁脸结果复算 R-3 | 6 | 0.833（f23） | `[[22,23]]`，`max_run=2` | **同一窗口、换对脸即 confirmed=True** |

## 4. 机制：窗口重新锁脸

`evaluate_sequence` 没有外部 `track_box` 入参，每调用一次就从"本段第一帧"重新起跟：

```
_track_face(faces, prev_box=None) -> max(faces, key=area)   # 谁最大锁谁
```

对 5 脸素材，逐帧实测（`.tmp/audit/p7a_tail_probe3.json`）：

| 帧 | 整段序列锁定的脸（box.x） | 窗口 18..23 锁定的脸（box.x） |
|---|---|---|
| f0 | 164.0（左脸，最大） | — |
| f11 | 158.7 | — |
| f12（硬切） | 210.2（跟踪跟随，expr 0.830） | — |
| f18 | 208.0 | **594.0（右脸，最大）** |
| f20 | 206.8，expr 0.122 | 592.3，expr **0.414** |
| f23 | 205.4，expr **0.833** | 592.4，expr **0.050** |

- 整段序列从头锁左脸，硬切后跟着同一张脸到 f23，f23 记录 0.833 的真实跳变；
- 窗口从 f18 起跟，锁到右侧那张脸 → 窗口内看到的是**另一个人**的运动，0.414/0.050 与此无关；
- `identity` 无区分度：5 张脸被换成同一源脸，逐帧 identity 都在 0.747–0.797 之间，无法靠它发现"换人了"。

V3 之所以能 confirmed，是运气：`anchor=12`、窗口 7..17 的起点在硬切之前，f7 的最大脸恰好就是首轮被判定的那张脸。

## 5. 影响面（现状会被漏判的情形）

1. 锚点窗口起点处"目标脸不是最大脸"（多人素材、目标脸偏小、目标脸靠画面右侧）→ 复核换人，真实连续异常被判"未复现"，返工被挡。
2. 片尾锚点窗口只剩 6 帧（截断），在**锁脸正确**时仍可能减少发现连续 2 帧的概率（本次未触发，但风险独立存在）。
3. 反方向风险同样存在：窗口锁到的脸上恰好有别的运动（本例 0.414）→ 可能凭"别人的动作"错误放行返工，属误报方向。
4. 只喂 2 帧（`sample_23/24` 对照）也会失真，说明问题不限于复核窗口，凡是"从中间截一段重新评估"的调用都可能换脸。

## 6. 候选方案（未实施，等批准）

| 方案 | 做法 | 改动面 | 优点 | 风险/代价 |
|---|---|---|---|---|
| **A（推荐）锚点锁脸** | 首轮评估时把锚点帧的 `focus_box` 记进 `quality`；复核时把该 box 作为起始跟踪种子传给 `evaluate_sequence`（新增可选入参 `track_box`） | `registry.evaluate_sequence` 增加可选参数（默认 None，行为不变）+ `assistant._diagnose_retry_window` 传种子 | 复核看的就是首轮那张脸；不放松阈值；默认行为零变化 | 需在 `_evaluate_samples` 里持久化锚点 box；box 漂移（硬切后目标脸位置变了）需靠 `_track_face` 的 IoU/最近中心退化处理 |
| B 固定 `source_box` | 复核时把锚点 box 当 `source_box` 传入（复用现有入参，不改 registry 签名） | 只改 `assistant` 调用 | 改动最小 | `source_box` 语义是源脸裁剪，传给 `evaluate_sequence` 会影响 `prepare_source`，语义污染，不推荐 |
| C 复核改读分片产物 | 复核帧从首轮被判定的分片文件读，保持与首轮相同的上下文 | `assistant` 内 | 与首轮数据同源 | 分片边界/拼接差异仍在，且首轮抽样本身就是全帧序列，无法还原"整段上下文" |
| D 放宽阈值/扩大窗口 | — | — | — | **不采纳**：本次证据表明换窗口、换宽度都不改变结果，放宽阈值只会把误判放大 |

A 的验收设计（若批准）：V4 场景必须 `confirmed=true`（bad=[22,23]，max_run=2；依据 §3 末行实测）；V3 场景必须仍 `confirmed=true`；干净素材（V1b）必须仍 `confirmed=false`；单测覆盖"窗口起点目标脸非最大脸"的构造用例。其余不变：不改阈值、不改 `RETRY_DIAG_*`、不放松 R-3 语义。

## 7. 与登记描述的差异（需要更新）

`P7A-TAIL-001` 原描述"复核窗口在视频片尾被截断 → 真实异常落在窗口外 → 判未复现"，实测只对了前半句：
- 截断是事实（6/11 帧），但补满到 11 帧结果不变；
- 决定性因素是**窗口重新锁脸**；
- 因此本项应改为"复核窗口重新锁脸导致未复现（片尾截断为叠加风险）"，修复优先级与方案随之调整。

## 8. 证据文件索引

| 路径 | 内容 |
|---|---|
| `.tmp/audit/p7a_tail_probe.py` / `p7a_tail_probe.json` | 五口径对照（整段/6 帧/11 帧/2 帧/抽样图对） |
| `.tmp/audit/p7a_tail_probe2.py` / `p7a_tail_probe2.json` | 窗口宽度对比（含 0..12 对照） |
| `.tmp/audit/p7a_tail_probe3.py` / `p7a_tail_probe3.json` | **逐帧锁脸表（本报告 §4 的数据来源）** |
| `reports/p7a_work/v4/report_20261230_194414.json` | 首轮 24 帧 `per_frame`（f23=0.850） |
| `reports/p7a_work/v4/pipeline_20261230_194414.json` | `meta.retry_diagnosis`（anchor 23 / checked 6 / max_run 0） |
| `reports/p7a_work/v4/result_20261230_194414.mp4` | 复评用的真实成片（24 帧） |
