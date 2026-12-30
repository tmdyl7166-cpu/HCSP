# P7-A 返工策略修复证据（R-1 / R-2 / R-3 + D-1 / D-2 / D-3）

> 日期：2026-12-30　版本：7.0.0.2　执行者：Doubao / MainAgent
> 上游审计：`docs/operations/P7A_REWORK_AUDIT.md`（OP-0068，只读）
> 授权范围（用户 2026-12-30 明确批准）：只做 **R-1 / R-2 / R-3**，决策点为
> **D-1**（相邻性前置校验放在 `assistant._evaluate_samples`，不改 `registry.evaluate_sequence`）、
> **D-2**（样帧异常但帧级质量图 `bad=0` 时必须做连续窗口复核）、
> **D-3**（抽样上限提到 12 帧，接受 evaluate 约 28 s）。
> **未批准**：R-4～R-8、`track_ms`（P7-B）、快速模式/默认 boost/模型/画质参数；**不 commit、不 push**。

---

## 1. 结论摘要

| 项 | 结果 | 关键真实证据 |
| --- | --- | --- |
| R-1 返工成本拆分 | **完成（只读测量）** | 强制 restore 占返工墙钟 **37.8%**，每帧 **+11.0 s（+50.6%）**；检测仅 0.67%、外层融合 0.17% |
| R-2 相邻性前置校验 | **完成** | 间隔样帧不再判 retry（V1b `verdict=pass`，150 帧/11 样帧/10 分片）；真实硬切仍判 retry（V3 `expression=0.844`） |
| R-3 返工前连续帧复核 | **完成** | V3 `diagnose_window confirmed=true`、`bad_frames=[11,12]`（连续 2 帧）→ 放行返工并真实执行 `retry_segments`（146.81 s） |
| D-2 条件强制复核 | **完成** | 仅当“样帧判不达标 且 帧级质量图 `bad=0`”才进窗口复核；确认才放行，未确认只写 warning |
| D-3 抽样上限 12 帧 | **完成（含一次二次修复）** | 150 帧实际抽 **11 帧覆盖 10/10 分片**；evaluate 4.4 s → **16.06 s** |
| 误返工是否消除 | **是** | P7 基线 700.68 s 无效返工 → V1b 同素材 **0 返工**（`attempts=1`、`retries=[]`） |
| 真实连续异常能否触发返工 | **是（本轮专门验证）** | V3 复核成立 → 分片返工真实执行；未用“复核没触发”冒充“机制已修复” |
| 门禁 | **PASS** | unit **60/60 项、716 用例、0 失败/0 未执行**（660.03 s）；静态 377 文件 0 错 42 警；版本一致；契约 48/48；报告一致 |

---

## 2. 变更清单

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `app/ai/assistant.py` | 修改 | R-2/R-3/D-3 全部改动（常量、`_sample_targets`、`_contiguous_sample_runs`、`_adjacency_metrics`、`_rejudge_samples`、`_evaluate_samples`、`_frame_map_bad_count`、`_read_frame_window`、`_diagnose_retry_window`、返工门禁、ledger meta、报告文案） |
| `tests/unit/test_p7a_rework_gate.py` | 新增 | 26 用例（抽样覆盖/相邻性/复核门禁/门禁块） |
| `tools/test_runner.py` | 修改 | 把 `test_p7a_rework_gate` 登记进 unit 套件清单（此前新增文件不会被 runner 发现，套件仍是 59 项） |
| `docs/operations/P7A_REWORK_FIX_EVIDENCE.md` | 新增 | 本文件 |
| `docs/README.md` | 修改 | 运维索引新增本文件一行 |
| `docs/audit/FINAL_AUDIT_REPORT.md` | 修改 | 事实区块同步为 static_check 377 / test_items 60 / test_passed 60 / test_cases 716（由 `verify_reports` 机器校验） |
| `docs/operations/OPERATION_LOG.md` | 修改 | 追加 OP-0069 |

**未改**：`registry.evaluate_sequence`（D-1 决策）、`FrameMetric.track_ms`、`Settings/app.json`、快速模式、默认 boost、模型与画质参数、`registry._blend` / 外层融合链。

---

## 3. R-1：返工成本拆分（只读测量）

脚本 `.tmp/audit/p7a_r1_split.py`，数据 `.tmp/audit/p7a_r1_split.json`，日志 `.tmp/audit/p7a_r1_split.log`。
素材：`Cache/demo/target_video.mp4` 第 120–134 帧（P7 那次返工命中的第 9 片，15 帧 × 5 脸），两臂各自独立进程，同一来源脸、同一引擎。

| 臂 | 帧数 | 总耗时 | 每帧 | 其中 restore | 检测 | 外层融合 | 编码 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `restore=True`（返工态） | 15 | 493.25 s | 32.9 s | **186.26 s（37.8% 墙钟，75 次，2.48 s/脸）** | 3.31 s（0.67%） | 0.85 s（0.17%） | 0.07 s（0.02%） |
| `restore=False`（首轮态） | 15 | 327.53 s | 21.8 s | — | — | — | — |
| 差值 | — | **+165.7 s** | **+11.0 s（+50.6%）** | — | — | — | — |

单脸对照（10 次 swap，on/off 交替）：多数 Δ 1.2–2.5 s，一次 −3.6 s、一次 +5.5 s（噪声），中位 ≈2.0 s/脸。

**结论（只用于结构归因，不做绝对换算）**：强制 `restore=True` 是结构性成本放大器；审计里把“每帧重检测”列为成本来源的判断被实测修正（检测仅 0.67%）。本机当前速度明显快于 P7 运行当时（`restore=False` 21.8 s/帧 vs 30.5 s/帧），所以 V1b/P7 之间只比结构与是否返工，不按比例套用 46.7 s/帧。

---

## 4. R-2：相邻性前置校验（D-1：只改 assistant 层）

实现要点（全部在 `app/ai/assistant.py`）：

- `_contiguous_sample_runs(sample_frames)`：只有 `gap==1` 的样帧才切成同一连续段，重复帧算新段。
- `_adjacency_metrics(q, frames, sample_frames, source_path, plan)`：
  - 无连续对 → `pairs=0`、`flicker_valid=False`、`expr_worst=0`，**不重评**；
  - 单一连续段覆盖全部样帧 → 直接复用原 `q`（不重复推理）；
  - 混合段 → 只对 `len>=2` 的段调一次 `registry.evaluate_sequence`（共用函数未改动），按对数合并权重；间隔样帧的原始值只留在 `flicker` 供观察。
- `_rejudge_samples(q, adj)`：只用“每帧绝对判决 + 遮挡 + 合法相邻帧的 expr/flicker”重算 `verdict/defect/reason`；无连续对时 reason 追加“样帧之间不连续（N 段），表情突变/闪烁不参与判定”。
- 报告新增“相邻帧校验：连续样帧对 N 个 / M 段；表情突变与闪烁参与/不参与判定（复核重评 N 段）”；闪烁值后追加“（样帧不连续，仅供观察，未参与判定）”。

**实测（两条相反的结论都拿到了真实证据）**：

| 场景 | 样帧 | 判定 | 证据 |
| --- | --- | --- | --- |
| 150 帧真实素材（全部分片间隔抽样） | 11 帧 / 11 段 / 0 连续对 | `verdict=pass`，reason“样帧之间不连续（11 段）”，闪烁 5.15 未参与 | `reports/p7a_work/v1b/report_20261230_172053.md` |
| 24 帧同场景硬切（相邻帧全部参与） | 24 帧 / 1 段 / 23 连续对 | `verdict=retry`、`defect=expression`、`expression=0.844`、`jump=[12,23]` | `reports/p7a_work/v3/report_20261230_165739.md` |

即：**间隔样帧不再被当成相邻帧误判，真实相邻帧跳变照旧能判出来**（放宽阈值没有发生，阈值仍是 0.45/0.55/28）。

---

## 5. R-3：返工前连续帧复核（D-2 条件强制）

实现要点：

- 新常量 `RETRY_DIAG_SPAN=5`、`RETRY_DIAG_MIN_RUN=2`。
- `_read_frame_window(path, start, end)`：按 grab 跳帧顺序读，避免二次 seek。
- `_diagnose_retry_window(out_path, quality, source_path, plan, span)`：锚点优先 `expression_worst_frame`，否则 `worst_frame`；窗口 `[anchor±5]`；用 `registry.evaluate_sequence` 评窗口；`bad` = 该帧非 pass，或 `expression_change>=0.55` 时把**前后两帧都标 bad**（否则一次真实跳变只标 1 帧，永远凑不够“连续 2 帧”）；`confirmed = max_run>=2`。
- 返工入口（`_run_video_once`）：仅当 `not micro_runs and _frame_map_bad_count(frame_quality_map)==0` 时进入 `diagnose_window` 阶段；`confirmed` 才继续返工；否则 `retry_gate` 生效，三处返工分支（微片/分片/整段）都加 `and not retry_gate`，块尾写 `quality["retry_skipped"]`、`quality["retry_gate"]`、reason 追加“（连续帧复核未复现：…）”，`ledger.meta` 记录 `retry_diagnosis` / `retry_warnings` / `retry_gate`。

**实测（V3，真实硬切素材 + `force_restore=False` 复现 P7 条件）**：

```
diagnose_window 1 ok 9.58s
  confirmed=true  anchor=12  window=[7,17]  checked=11  max_run=2
  bad_frames=[11,12]  bad_runs=[[11,12]]  expr_worst=0.832
  note="窗口第 8–18 帧连续 2 帧异常，复核成立，允许返工"
retry_segments 2 ok 146.81s  frames=4  segments=[3]  concat="解码帧数 24/24 一致（3 片）"
attempts=2  retries=[{"action":"restore_segments","attempt":2,"segments":[3],"reason":"相邻样帧表情突变（变化 0.84）"}]
```

报告正文同步输出：“返工前连续帧复核：第 8–18 帧，检查 11 帧，最长连续异常 2 帧（要求 ≥2 帧），窗口表情最大变化 0.83 → 复核成立，已按问题分片返工”。

**反向验证（V2，`restore` 默认开启同素材）**：`verdict=retry`、`expression=0.85`、帧级质量图 `bad=0`，但 `attempts=1`、`retries=[]`、无 `diagnose_window` 阶段。原因不在本轮改动：`restore_wanted=True` 时整段返工分支本来就不进入（审计 PA-3 记录、修复方案 R-5 **未获批**）。所以 V2 只作“R-2 不吞真实异常”的证据，不作为 R-3 证据；R-3 的放行证据由 V3 提供。

---

## 6. D-3：抽样上限 12 帧与“每个分片至少 1 帧”

实现：`SAMPLE_MIN=3`、`SAMPLE_MAX=12`；`_sample_targets(limit, fps, seg_len)` = 每 2 秒一帧 ∪ 每分片中心一帧 ∪ 末帧，取并集后按上限 12 截断。

**过程中发现的真实缺口（已修复，属 D-3 目标未达成的实现缺陷）**：

- 第一次真实复跑（V1）实测样帧只有 **4 帧** `[24,74,124,149]`，10 个分片只看 4 个。
- 根因：`_process_segments` 传给 `_sample_targets` 的 `seg_len` 用了 `state["segment_frames"]`，而 720p 下 `_segment_frames_for` 返回 **300**，与真正落盘的分片长度（`min(300, _micro_span(150)=15)=15`）不符，导致按“1 个分片”算，`k=max(3,1,3)=3`。
- 修复：改为 `seg_len = min(state["segment_frames"], _micro_span(limit))`；并补 1 条单测（`test_720p_segment_trap`）把“720p 配置 300 帧/片、实际 15 帧/片”的陷阱钉住。

**修复后的真实证据（V1b）**：`sample_frames=[7,21,37,51,67,81,97,111,127,141,149]` 共 **11 帧**，覆盖 **10/10 分片**（单测同口径断言 `covered == set(range(10))`）；`evaluate` 由 4.4 s（4 样帧）升至 **16.06 s**（11 样帧），比批准时预估的 ≈28 s 更低。

---

## 7. 真实运行证据汇总

| 运行 | 素材 / 条件 | 帧 | attempts / retries | 判定 | 关键耗时 |
| --- | --- | --- | --- | --- | --- |
| P7 基线（改前，审计引用） | target_video 150 帧，sample 模式，restore 关 | 150 | 2 / 1 次 `restore_segments`（第 9 片，700.68 s） | retry（expression 0.73） | process 4574.07 s、evaluate 6.84 s（3 样帧） |
| V1（修 R-2/R-3 后首次复跑） | 同上 | 150 | 1 / 0 | **pass**（4 段不连续） | process 3428.02 s、evaluate 4.4 s（4 样帧，D-3 未达） |
| **V1b（D-3 修复后定稿）** | 同上 | 150 | 1 / 0 | **pass**（11 段不连续，闪烁 5.15 未参与） | process 3992.73 s（10 片）、evaluate **16.06 s**（11 样帧） |
| V2（相邻帧异常验证） | 24 帧硬切（120–131 + 0–11），restore 默认开启 | 24 | 1 / 0 | retry（expression 0.85） | process 955.36 s、evaluate 50.95 s |
| **V3（复核放行验证）** | 同 V2 素材，`force_restore=False` | 24 | **2 / 1**（`restore_segments` 第 3 片 146.81 s） | retry（expression 0.844） | diagnose 9.58 s、rework 146.81 s |

**误返工消除**：同素材口径下 P7 那次 700.68 s 定向返工在 V1b 中不再发生（`attempts=1`、`retries=[]`、`verdict=pass`）。本机两次运行速度不同（P7 30.5 s/帧 vs V1b 26.6 s/帧），因此只声明“不再触发返工”，不把 700.68 s 与 V1b 的差值直接算成收益。

**为什么只返工第 3 片而不是切口所在的第 2 片**：复核放行后选片仍走原有 `_bad_segments` 退化路径（帧级质量图 `bad=0` → 退化为“最差样帧”选片，报告里显示“最差样帧位置：第 22 帧，相似度 0.725”）。这属审计 R-4/R-6 范围，**本轮未获批、未修改**，在此如实登记。

---

## 8. 测试与门禁

### 8.1 单元用例

`tests/unit/test_p7a_rework_gate.py`：**26 用例全 PASS**（0.01 s 级）。覆盖：

- 抽样：每片一帧覆盖、上限 12、空片、重复帧段切分、720p 300 帧/片陷阱；
- `_adjacency_metrics`：无连续对 / 单一连续段复用 / 混合段只重评 1 次；
- `_rejudge_samples`：间隔 expr 不能 retry、连续 expr 必须 retry、遮挡 retry、per-frame bad retry、合法 flicker>28 retry；
- `_diagnose_retry_window`：单帧不成立 / 连续 2 帧成立 / 一次 expr 跳变标 [60,61] 成立 / 干净窗口不成立 / 无锚点 / 窗口读不出；
- `_frame_map_bad_count`。

### 8.2 全量套件（三次尝试，全部如实记录）

| 尝试 | 结果 | 说明 |
| --- | --- | --- |
| 第 1 次 | 59 项：通过 50 · 失败 1 · 未执行 8（981.38 s） | 当时 `test_p7a_rework_gate` 还没登记进 runner（套件仍 59 项）；`test_workbench_flow` 返回 `3221226505`（STATUS_STACK_BUFFER_OVERRUN）崩在 31 用例；`test_workbench_ui` 超时 300 s；7 个 `selftest_*` 因可用内存 <2500 MB 主动 SKIP；当时可用物理内存仅 1.3 GB（Doubao/Chrome/4 个 VS Code + 用户自建仓库的 pytest 占满） |
| — | 单测隔离复核 | `--only test_workbench_flow` 单独跑 **PASS 31 用例 65.12 s**（与完整套件里的崩溃对照，说明是内存/负载撞车而非本轮代码） |
| 第 2 次 | 未跑完（父进程在 22/60 项被系统回收） | 日志停在 `[21/60]`，同机用户侧另有 2 个 `pytest tests -q`（`D:\D\MyRemote-Admin-1.0-main`）在跑，可用内存回落到 1.3 GB |
| **第 3 次（定稿基线）** | **60 项：通过 60 · 失败 0 · 错误 0 · 未执行 0（超时 0）· 用例 716 ·660.03 s** | 用户侧 pytest 结束后可用内存 4.69 GB，内存门禁全部放行，`selftest_audio` 也真实执行（14 用例 150.94 s） |

### 8.3 其他门禁

- `python -m tools.quality_gates.static_check` → **377 文件 · 错误 0 · 警告 42**（比 OP-0067 的 376 多 1，即新增测试文件）。
- `python -m tools.quality_gates.verify_versions` → `APP_VERSION=7.0.0.2` 一致。
- `python -m tools.quality_gates.verify_tool_contracts` → **48/48 通过**（1 条 `dist/` 不存在的警告，与之前一致）。
- `python -m tools.quality_gates.verify_reports --strict-tests` → **PASS**（事实区块已同步 377 / 60 / 60 / 716）。

---

## 9. 未修项与边界（如实登记，均未获本轮授权）

1. **`restore_wanted=True` 时永不返工**（审计 PA-3 / 方案 R-5）：V2 实测复现（`verdict=retry` 但 `retries=[]`）。修它会改变“开修复时是否返工”的产品语义，需单独批准。
2. **复核放行后的选片仍是“最差样帧”退化路径**（R-4/R-6）：V3 返工落在第 3 片而非切口所在第 2 片。
3. **返工后无 before/after 采纳门禁、无回退**（R-4）：V3 返工后仍 `verdict=retry`（硬切是素材固有缺陷，返工不可能修掉），流程结束后不再二次判定。
4. **`restore=false` 仍打印“缺陷：修复失真”**（PA-7 / R-8）：V3 报告仍出现该文案，括号内已写“restore 指标缺失”。
5. **`FrameMetric.track_ms` 恒为 0**（P7-B）：未改。

---

## 10. 回滚

- 代码：`git diff app/ai/assistant.py` 回退到 OP-0068 之后的状态即可（本轮新增常量与 7 个函数、`_process_segments` 抽样行、返工门禁块、`_write_report` 三处文案）。
- 测试：删除 `tests/unit/test_p7a_rework_gate.py` 与 `tools/test_runner.py` 中的 `test_p7a_rework_gate` 登记项。
- 文档：删除本文件、回退 `docs/README.md` 索引行、`docs/operations/OPERATION_LOG.md` 的 OP-0069、`docs/audit/FINAL_AUDIT_REPORT.md` 事实区块回 376/59/59/690。
- 运行数据：`reports/p7a_work/{v1,v1b,v2,v3}`、`.tmp/audit/p7a_*` 可整体删除，不影响业务。
- 回退后行为等价于 P7-A 之前（间隔样帧照旧参与表情判定、无复核门禁、抽样 3 帧）。

---

## 11. 复核命令（只读）

```powershell
# 单测
python -m unittest tests.unit.test_p7a_rework_gate
python -m tools.test_runner --only test_p7a_rework_gate

# 真实运行证据
python -c "import json;print(json.load(open(r'reports/p7a_work/v1b/pipeline_20261230_172053.json',encoding='utf-8'))['stages'])"
python -c "import json;print(json.load(open(r'reports/p7a_work/v3/pipeline_20261230_165739.json',encoding='utf-8'))['meta']['retry_diagnosis'])"

# 门禁
python -m tools.test_runner --suite unit          # 需可用内存 ≥ 2.5 GB，否则 selftest_* 会 SKIP
python -m tools.quality_gates.static_check
python -m tools.quality_gates.verify_versions
python -m tools.quality_gates.verify_tool_contracts
python -m tools.quality_gates.verify_reports --strict-tests
```
