# B 阶段：快速模式（`swap_fast_mode` → boost=128）接入证据

> 阶段：用户批准 B（新增“快速模式（boost=128）”）后的代码/设置/界面接入 + 真机 A/B + 全量回归。
> 日期：2026-12-30 · 版本 7.0.0.2 · 设备：DESKTOP-N6KDEMN（Ryzen 7 5800H CPU、10 GB）
> 口径：本机真实运行证据；未提交、未推送（`git status` 见 §9）。

## 1. 目标与边界（用户批准范围）

| 项 | 批准要求 | 本轮落地 |
| --- | --- | --- |
| 默认值 | 默认关闭，仍用 256 | `swap_fast_mode` 默认 `False`；关闭时 `_pixel_boost` 与改动前逐条一致 |
| 开启效果 | 开启时 boost=128 | 开启后 `get_effective_boost("offline")` 直接返回 128（1 tile/脸） |
| 界面 | 显式开关 + 指定警示文案 | 设置页“快速模式（更快，画质略降）”复选框 + 警示标签（原文见 §3） |
| 持久化 | 重启后保持用户选择 | 跨进程实测：写 true → 新进程读回 raw=True / effective=128 |
| 不得改动 | YuNet/ArcFace/Inswapper/融合/跟踪/遮罩/其他画质参数 | 仅改 `settings.py` + `pages_extra.py`；融合、跟踪、遮罩、模型零改动 |
| 不得绕过 | 质量门禁、失败回退、视频返工 | 门禁臂实测：开启快速模式后门禁仍先于推理生效（§6） |
| 验证 | 单脸/双脸/多人真实视频 + 全量回归 | 1 脸 15 帧、2 脸 15 帧、5 脸 3 帧，六臂 + 回归全绿（§4/§7） |
| 交付 | 保留未提交工作区 | 未 commit / 未 push；`Settings/app.json` 仅新增键并保持 `false` |

## 2. 代码改动（3 个文件 + 2 个测试）

| 文件 | 改动 | 说明 |
| --- | --- | --- |
| `app/core/settings.py` | 新增 `FAST_MODE_BOOST = 128`；`DEFAULTS["swap_fast_mode"] = False`；`get_effective_boost()` 先判快速模式；新增 `fast_mode_enabled()` | 关闭态逻辑与改动前完全相同；实时链路（`realtime`）不读该键 |
| `app/ui/pages_extra.py` | 新增 `chk_fast_mode`（复选框）、`fast_mode_note`（警示标签）、`_on_fast_mode_toggled`、加载/保存接线、提示文案 | 只影响离线合成页；不改其他控件与默认值 |
| `tests/unit/test_fast_mode_boost.py` | 新增 8 用例 | 默认 False、关闭等价 256、显式 512 仍生效、开启=128、关闭恢复、实时不受影响、无副作用、save/load 往返 |
| `tests/gui/test_fast_mode_ui.py` | 新增 4 用例（offscreen） | 默认关、警示文案、开启写入并落盘 true、关闭恢复 256、显式 512 仍被快速模式优先覆盖 |
| `docs/audit/FINAL_AUDIT_REPORT.md` | 事实区块 `static_check_files` 374 → 376，并补 B 阶段实测口径段 | 由 `verify_reports --strict-tests` 门禁驱动 |

### 生效优先级（实测）

| 场景 | 解析出的 boost | 证据 |
| --- | --- | --- |
| 默认（关闭） | 256（`swap_pixel_boost=0` → 自动 CPU 基准） | 臂 `one_off` / `two_off` / `five_off` 的 `boost_calls` 全为 256 |
| 开启 | 128（1 tile/脸） | 臂 `one_on` / `two_on` / `five_on` 全为 128 |
| 关闭 + 显式 `swap_pixel_boost=512` | 512（原逻辑未变） | 单元测试 `test_explicit_key_still_wins_when_fast_mode_off` |
| 开启 + 显式 512 | 128（快速模式优先） | 界面测试第 4 例 |

## 3. 界面与文案

- 复选框文本：`快速模式（更快，画质略降）`；tooltip 说明“离线换脸改用 128 像素档（1 tile/脸），皮肤纹理与发丝细节会略降”。
- 警示标签原文（严格包含用户指定句）：

  > 处理更快，但皮肤纹理和发丝细节可能降低，边缘融合效果可能略有差异。

- 载入时若已开启，性能提示行追加“当前已开启快速模式…”。
- 界面测试断言该警示句必须存在，避免后续误删。

## 4. 真机 A/B（同素材、同源脸、同模型、同设备、独立进程）

素材：`reports/p0_boost_ab/material/one_face.mp4`（1 脸 15 帧）、`two_faces.mp4`（2 脸 15 帧）、
`Cache/demo/target_video.mp4` 第 30–32 帧（5 脸 3 帧）；源脸 `assets/demo/source_face.jpg`；模型 `Models/inswapper_128.onnx`。

| 素材 | 帧 | 脸/帧 | on boost | off boost | on 单帧 wall | off 单帧 wall | 端到端倍数 | swap 阶段 on/off | swap 倍数 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `one_face` | 15 | 1 | 128 | 256 | 1 559.2 ms | 3 468.3 ms | 2.22× | 944.5 / 2 772.7 ms | 2.94× |
| `two_faces` | 15 | 2 | 128 | 256 | 1 930.6 ms | 6 208.7 ms | 3.22× | 1 387.0 / 5 469.3 ms | 3.94× |
| `target_video` f30–32 | 3 | 5 | 128 | 256 | 6 349.8 ms | 17 912.5 ms | 2.82× | 3 903.1 / 14 663.5 ms | 3.76× |

- 六臂均 `failures=0`、`face_count_mismatch=0`、`settings_unchanged_except_flag=true`、`settings_diff_keys=[]`：
  除 `swap_fast_mode` 外没有任何设置被改动。
- 单帧 wall 已排除首帧（首帧含引擎加载与解析预热；原始 `wall_mean_ms` 含首帧，见各臂 `run_*.json`）。
- 计时绝对值受机器负载影响：C 阶段（同一素材）为 1 323.8 / 5 993.0 ms，本轮为 1 559.2 / 3 468.3 ms；
  两轮倍数不同（4.53× → 2.22×），因此**倍数只用于同批次横比，不可跨批次外推**。

## 5. 画质指标（产品自带 `evaluate_quality` / `evaluate_sequence`）

| 素材 | 身份(best) on/off | 人脸锐度 on/off | seam on/off | color_step on/off | 逐帧通过 on/off | 序列 verdict on/off |
| --- | --- | --- | --- | --- | --- | --- |
| `one_face` | 0.4872 / 0.5005（−2.7%） | 75.39 / 83.11（−9.3%） | 1.2953 / 1.2673 | 0.0445 / 0.0447 | 15/15 · 15/15 | pass / pass |
| `two_faces` | 0.6629 / 0.6705（−1.1%） | 97.41 / 102.32（−4.8%） | 1.0653 / 1.0527 | 0.0416 / 0.0402 | 15/15 · 15/15 | retry / retry（flicker 3.85/4.34，非 boost 差异） |
| `target_video`（5 脸） | 0.7613 / 0.7753（−1.8%） | 113.40 / 119.27（−4.9%） | 1.8100 / 1.4767 | 0.0280 / 0.1353 | 3/3 · 1/3 | pass / pass |

- 1 脸、2 脸的身份/锐度/seam/color_step 与 C 阶段逐项完全相同（例：0.4872/0.5005、75.39/83.11），
  说明两轮产物一致、差异确实只来自 boost 档位。
- 5 脸 off 臂出现色阶跳变：`color_step` 第 2、3 帧 0.192 / 0.185（on 臂 0.029 / 0.027 / 0.028），
  导致逐帧 verdict `retry 2`。**仅 3 帧样本，登记为观察项**，不外推为“256 在多人场景更差”，
  也不据此改动默认值。
- 结论仍是 C 阶段判定的延续：128 的提速真实（2.22×–3.22×），代价是锐度与身份小幅下降，
  因此**只能作为用户显式开启的可选项，默认保持 256**。

## 6. 门禁与回退

| 验证 | 设置 | 结果 | 结论 |
| --- | --- | --- | --- |
| 门禁不被绕过 | 快速模式开 + 遮挡门禁阈值 0.0 | 2/2 帧 `occlusion_skipped`、`swapped=0`、单帧 108 ms（未进入 inswapper） | 快速模式不改变门禁判定顺序，不能绕过质量门禁 |
| 门禁默认行为 | 快速模式开 + 阈值 0.01 | 0 次跳过（该素材遮挡分 0.0） | 素材本身无遮挡；不是门禁失效证据 |
| 失败回退 | 沿用既有链路 | 六臂 `failures=0`；`spec` 不可用时仍在 boost 解析前抛出原有异常 | 未新增回退分支，也未削弱原有回退 |

## 7. 测试与全量回归（2026-12-30 本机实测）

| 项 | 命令 | 结果 |
| --- | --- | --- |
| 快速模式单元测试 | `python -m unittest tests.unit.test_fast_mode_boost` | 8 用例 OK（0.156 s） |
| 快速模式界面测试 | `$env:QT_QPA_PLATFORM='offscreen'; python -m unittest tests.gui.test_fast_mode_ui` | 4 用例 OK（12.8 s） |
| 单元套件（全量） | `python -m tools.test_runner --suite unit` | **59/59 项 PASS · 690 用例 · 0 失败 · 0 错误 · 0 未执行（1 006.22 s，无内存 SKIP）** |
| 静态检查 | `python -m tools.quality_gates.static_check` | 376 文件 · 错误 0 · 警告 42 |
| 版本一致性 | `python -m tools.quality_gates.verify_versions` | PASS（7.0.0.2） |
| 工具契约 | `python -m tools.quality_gates.verify_tool_contracts` | 48/48 PASS（1 条 `dist/` 不存在警告） |
| 报告一致性 | `python -m tools.quality_gates.verify_reports --strict-tests` | PASS（事实区块已同步为 376 / 59 / 690） |

跨进程持久化（`reports/fast_mode/persistence_check.json`，隔离 `HCSP_HOME`）：
进程 1 写 `swap_fast_mode=true` → 磁盘 `true`；进程 2（新进程）读回 `raw=true`、`effective_offline=128`。

实测中发现并修复的一个测试隔离缺陷：`tests/unit/test_fast_mode_boost.py` 原先 `os.environ.pop("HCSP_HOME")`，
会把 `swap_fast_mode=True` 真实写进本机 `Settings/app.json`（13:22:53 / 13:23:27 两次实测污染）。
已改为导入前指向临时 `HCSP_HOME`，复测不再写真实文件；本机 `Settings/app.json` 已恢复 `swap_fast_mode=false`
（其余键 `swap_pixel_boost=0`、`occlusion_gate_enabled=true`、`occlusion_threshold=0.45` 未变）。

## 8. 已知限制（如实登记）

1. 快速模式只对**离线链路**生效；实时链路（`realtime`）行为不变。
2. 若换脸模型原生尺寸为 256，`_pixel_boost` 会把 128 抬回 256 → 该模型上快速模式无加速效果；本轮模型为 inswapper 128，未受此限。
3. 计时受机器负载影响显著（同素材两轮 256 档 5 993 → 3 468 ms），倍数不可跨批次外推。
4. 5 脸 256 臂的色阶跳变仅为 3 帧观察项，未做因果结论。
5. 既有 GUI 用例复跑时会整体回写面板设置到 `Settings/app.json`（历史行为，非本次引入）；
   本轮只确认新增键始终为 `false`。
6. P2 MODNet 发丝细节不足仍是已知限制，本轮未处理（用户明确要求不扩大范围）。

## 9. 工作区状态（未提交）

```
M app/core/settings.py
M app/ui/pages_extra.py
M docs/audit/FINAL_AUDIT_REPORT.md
M docs/README.md
M docs/operations/OPERATION_LOG.md
?? tests/unit/test_fast_mode_boost.py
?? tests/gui/test_fast_mode_ui.py
?? docs/operations/B_PHASE_FAST_MODE_REPORT.md
?? reports/fast_mode/            （臂产物、指标、视觉证据，reports/ 未纳入 git）
```

未执行 `git add / commit / push`；`Settings/` 仍在 `.gitignore` 内。

## 10. 复跑命令（Windows / PowerShell）

```powershell
cd D:\A\HCSP
$py = ".\.venv-build\Scripts\python.exe"
$env:PYTHONIOENCODING = 'utf-8'

# 1) 六臂真机 A/B（每臂独立进程，改的是设置里的开关，不改代码）
& $py .tmp\audit\fast_mode_real_run.py --video reports/p0_boost_ab/material/one_face.mp4 --n 15 --mode on  --expect-faces 1 --out reports/fast_mode/one_on
& $py .tmp\audit\fast_mode_real_run.py --video reports/p0_boost_ab/material/one_face.mp4 --n 15 --mode off --expect-faces 1 --out reports/fast_mode/one_off
& $py .tmp\audit\fast_mode_real_run.py --video reports/p0_boost_ab/material/two_faces.mp4 --n 15 --mode on  --expect-faces 2 --out reports/fast_mode/two_on
& $py .tmp\audit\fast_mode_real_run.py --video reports/p0_boost_ab/material/two_faces.mp4 --n 15 --mode off --expect-faces 2 --out reports/fast_mode/two_off
& $py .tmp\audit\fast_mode_real_run.py --video Cache/demo/target_video.mp4 --start 30 --n 3 --mode on  --expect-faces 5 --out reports/fast_mode/five_on
& $py .tmp\audit\fast_mode_real_run.py --video Cache/demo/target_video.mp4 --start 30 --n 3 --mode off --expect-faces 5 --out reports/fast_mode/five_off

# 2) 门禁臂（阈值 0.0 → 必然跳过，验证快速模式不能绕过门禁）
& $py .tmp\audit\fast_mode_real_run.py --video reports/p0_boost_ab/material/one_face.mp4 --n 2 --mode on --expect-faces 1 --occlusion-threshold 0.0 --out reports/fast_mode/gate_on

# 3) 指标 / 视觉 / 持久化 / 汇总
& $py .tmp\audit\fast_mode_metrics.py
& $py .tmp\audit\fast_mode_visual.py
& $py .tmp\audit\fast_mode_persistence.py
& $py .tmp\audit\fast_mode_summary.py

# 4) 测试与门禁
& $py -m unittest tests.unit.test_fast_mode_boost
$env:QT_QPA_PLATFORM = 'offscreen'; & $py -m unittest tests.gui.test_fast_mode_ui
& $py -m tools.test_runner --suite unit
& $py -m tools.quality_gates.static_check
& $py -m tools.quality_gates.verify_versions
& $py -m tools.quality_gates.verify_tool_contracts
& $py -m tools.quality_gates.verify_reports --strict-tests
```

## 11. 结论

- 快速模式已按要求接通：**默认关闭（256）→ 显式开启（128）→ 关闭恢复原策略**，界面带指定警示，
  设置跨进程持久化，且只影响离线链路。
- 真实视频证据：1 脸 2.22×、2 脸 3.22×、5 脸 2.82×（同批次）；画质代价为身份 −1.1%~−2.7%、锐度 −4.8%~−9.3%。
- 门禁与回退未被绕过；全量回归 59/59、690 用例、0 失败、0 未执行。
- 默认值维持 `swap_fast_mode=false`；是否调整默认仍以用户决策为准，本轮不自行变更。
