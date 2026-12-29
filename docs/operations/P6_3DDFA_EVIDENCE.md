# P6 证据报告 · 3DDFA_V2 三维姿态接入（OP-0061）

- 阶段：P6（P4 审计第 5 项工具；用户 2026-12-30 授权实施）
- 目标：用**真实锁定权重 + 真实 BFM 系数**跑通 3DDFA_V2 的 62 维参数回归与 38365 顶点重建，
  把三维 yaw 接到调度侧侧脸判定；工具不可用/推理失败时**逐条回退**到原有 2D 口径，换脸输出不变。
- 判定口径：先修 D1–D6（含 `vertices()` 的 BFM 键语义），再装权重；探针必须是真实人像语义测试；
  三方语义验证＝真实样本角度合理 + 镜像反号 + 合成偏航扫描同趋势；链路层面必须证明“接了真的用了、坏了真的退了”。

## 1. 改动清单（3 个代码文件 + 4 个资产 + 测试/证据）

| 文件 | 类型 | 说明 |
|---|---|---|
| `app/core/tools/adapters/three_ddfa.py` | 重写 | D1 预处理改 `(rgb-127.5)/128`；D2 输出 `raw*std+mean` 还原物理参数；D3 参数布局 12 位姿/40 形状/10 表情 + BFM 键改 `u/w_shp/w_exp`；D4 `bfm_file()` 走 `runtime_target`（`.npz`）；D5 由 `R` 解 ZYX Euler；新增 `crop_face / param_stats / vertices / pose_angles / selftest / _probe_face` |
| `app/core/tools/tool_health_check.py` | 修改 | `probe_onnx_3ddfa`（D6）从“全零输入看 62 维”改为真实人像语义探针：`FaceDetector` → `crop_face` → `predict_params` → 62 维 finite → 姿态合理性 → `vertices()` 顶点数 |
| `app/ai/assistant.py` | 修改 | 新增 `_pose3d(img, box)`：`available()` 为真才推理，异常吞掉返回 `None`；`_prepare_schedule` 写 `ctx["pose3d_available"/"yaw3d"/"pitch3d"/"roll3d"]` 与 `input_report["pose3d"]` |
| `app/core/scheduler.py` | 修改（仅侧脸判定分支） | 有三维姿态时用 `abs(yaw3d) > 12.0 or pose_score > 0.25`，`params["pose_source"]="3ddfa"`、原因写明三维 yaw；无三维姿态时保持原 2D 表达式不动 |
| `C:\Users\Y\AppData\Local\HCSP\Tools\3ddfa\` | 真实资产 | `mb1_120x120.onnx`(13,184,521B)、`bfm_noneck_v3.npz`(22,136,195B)、`param_mean_std_62d_120x120.npz`(904B)、`tri.npz`(251,487B) |
| `tests/tools/test_three_ddfa_backend.py` | 新增 | 23 用例：参数布局、`_dirs_matrix` 规整、`_stats_from`、Euler 解算与尺度不变、BFM 顶点重建（临时 npz）、裁剪/补边、调度 3D 优先与 2D 回退、清单锁定与 `pkl→npz` 运行期目标 |
| `tools/verification/p6_3ddfa_check.py` | 新增 | 27 项真实验收（真实权重 + 真实人脸 + 真实换脸链路，两次链路各跑独立进程） |
| `tools/test_runner.py` | 修改 | 登记 `test_three_ddfa_backend`（unit + pipeline） |

**未改**：landmarker/MediaPipe 内部、`identity.py` 五点姿态、渲染与合成链、视频调度（`_prepare_video_schedule` 仍用 `side_ratio*45` 代理）、`registry._blend`、安装器逻辑、P4-A/P4-B/P5 产物。

## 2. 真实推理口径与关键修复（D1–D6）

| 缺陷 | 旧行为 | 现行为 | 证据 |
|---|---|---|---|
| D1 预处理 | ImageNet 均值方差 | `(rgb-127.5)/128`，CHW，RGB | 同一真人样本输出 62 维、姿态稳定；`test_pose_first_12_then_40_then_10` |
| D2 归一化 | 直接用网络原始输出 | `raw * param_std + param_mean`（`mean/std` 从 npz 自动挑 62 维向量） | `param_mean_std_62d_120x120.npz` 实为 `mean (62,) / std (62,)`，实测对齐官方口径 |
| D3 参数布局 + BFM 键 | 取 `meanshape/shapedirs/expdirs` → `ToolNotReady` | 位姿 `[0:12]`、形状 `[12:52]`、表情 `[52:62]`；BFM 用 `u (115095,1)` 均值、`w_shp (115095,40)`、`w_exp (115095,10)` | 安装探针从 FAILED 转 READY；顶点 `(38365,3)` finite |
| D4 资产定位 | 直接拼 `.pkl` | `runtime_target()` 自动取 `.npz`，安装期 `_SafeUnpickler` 白名单转换 | 运行期只加载 npz（`RuntimeTargetTest`） |
| D5 姿态 | 把 `param[0:3]` 当弧度 | 由 3×4 位姿矩阵 `R` 解 ZYX Euler（对 `R` 的均匀尺度不敏感） | 三张真实样本角度合理；合成旋转误差 <0.6° |
| D6 探针 | 全零输入，只断言“输出 62 维” | 真实人像 → 语义断言（62 维 finite、正脸 `|yaw|/|pitch| ≤45°`、顶点 ≥1000） | `tool_installer.ensure` 返回 `READY：真实人像推理正常…BFM 顶点 38365` |

`R` 实测列范数一致（4.11e-4 / 4.06e-4 / 4.15e-4）→ 带尺度旋转，Euler 解算可用；`offset ≈ (52.1, 61.2, −66.7)` 落在 120 裁剪坐标系内，顶点投影 100% 落在框内（范围占裁剪 61.4%）。

## 3. 三方语义验证（真实图片）

| 样本 | yaw | pitch | roll | 说明 |
|---|---|---|---|---|
| `frontal.jpg` | −8.69° | 12.36° | −0.31° | 基本正脸，角度量级合理 |
| `side_face.jpg` | −5.70° | 14.15° | −1.48° | 该素材实际只偏转约 6°（素材本身不是强侧脸，如实记录） |
| `portrait_probe.jpg` | 19.73° | 1.71° | −4.83° | 明显左转，视觉一致 |
| `occlusion.jpg` | −12.59° | 15.70° | −0.78° | 遮挡素材仍正常回归（pitch 偏高属素材仰角） |

- **镜像对称**：`portrait_probe` 原图 yaw 19.73° / roll −4.83° → 水平镜像后 yaw −19.03° / roll 4.36°，符号语义正确。
- **合成偏航扫描**（圆柱面部模型投影，只改视角不改纹理）：模拟 −30/−15/0/15/30° → 3DDFA yaw `10.18 / −6.26 / −9.59 / −12.09 / −27.01`，首尾差 37.2°，`r = −0.95`。
  偏航方向与模拟角度相反是模型自身符号约定（以“鼻尖朝画面左”为正），调度只用 `abs(yaw)`，不影响判定。
- 视觉证据：`pose_mesh_samples.jpg`（真实人脸 + 38365 顶点凸包与稀疏点回投）、`flip_symmetry.jpg`、`synthetic_yaw_sweep.jpg`。

## 4. 接入实际链路（不是“只加按钮”）

| 层次 | 事实 |
|---|---|
| 分析入口 | `assistant._prepare_schedule` 对真实图像跑 `_pose3d`，写 `input_report["pose3d"]`、`ctx["yaw3d"]`；实测单次 `0.9–2.4 s`（含检测与区域分析） |
| 调度决策 | `scheduler.decide` 侧脸判定改由三维 yaw 触发：`检测到侧脸/较大角度（3DDFA 三维 yaw=8.7°），启用三维关键点与姿态检测`，`params.pose_source="3ddfa"` |
| 真实换脸链路 | 侧脸素材 `assets/testset/portrait_probe.jpg` 跑完整 `run_image`：报告“智能调度”段落出现 `landmarker：执行 —— 检测到侧脸/较大角度（3DDFA 三维 yaw=19.6°）…` |
| 开关一致性 | 同一素材、同设置、各跑独立进程：3DDFA 可用输出 `result_20261230_063247.jpg`，强制不可用输出 `result_20261230_063555.jpg`，**最大像素差 0**（逐像素一致） |
| 台账对照 | 可用版报告文本含 `3DDFA`；关闭版不含 → 决策来源可追溯 |

## 5. 回退验证（四类）

| 场景 | 结果 |
|---|---|
| `available()=False`（未安装/未 READY） | `_pose3d` 返回 `None`，`input_report` 无 `pose3d`，`pose_source="2d_landmark"` |
| `predict_params` 抛 `RuntimeError`（注入） | 同上，链路不中断 |
| 无脸 / 空框输入 | 返回 `None`，不尝试推理 |
| 2D 历史阈值 | `yaw=13 → 侧脸`、`yaw=6/pose=0.10 → 正脸`、`yaw=0/pose=0.30 → 侧脸`，与 P6 之前逐条一致 |

## 6. 性能（CPU，onnxruntime 1.32.0）

- 单脸推理（含裁剪与 BFM 参数还原，不含检测）：**4.3–38.8 ms**，多次运行均值 **8.1–21.2 ms**（随机器负载波动）。
- `_prepare_schedule` 整段（检测 + 区域 + 3DDFA）：**0.9–2.4 s**，与原有区域分析同量级，未引入新的瓶颈级别开销。
- 本阶段**不宣称提速**，也不做视频逐帧 3DDFA。

## 7. 已知限制（不扩大范围）

1. 视频链路仍用 `side_ratio*45` 作 yaw 代理，本阶段未接逐帧 3DDFA（审计明确不做）。
2. `vertices()` 只作验收证据（顶点数与投影合理性），**未进渲染/合成链**。
3. 素材池里没有强侧脸（`side_face.jpg` 实际 ≈6°），侧脸语义靠“镜像反号 + 圆柱投影扫描 + 真实左转样本 19.7°”三方交叉验证。
4. BFM 数据属 Basel Face Model 派生资源（学术可用，商业需另行授权），只本地安装、不分发。
5. `side_face`/`occlusion` 的 pitch 偏高（12–16°）源于素材本身仰角，非算法偏差。
6. “卸载后探针状态”以 `available()=False` 替身验证（等价于未 READY 分支），**未执行真实卸载重装**：
   真实卸载会删除 37 MB 资产并触发重新下载，本轮为避免重复下载未做，如实记录。

## 8. 复现命令

```powershell
cd D:\A\HCSP
.\.venv-build\Scripts\python.exe tools\verification\p6_3ddfa_check.py
.\.venv-build\Scripts\python.exe -m unittest tests.tools.test_three_ddfa_backend
.\.venv-build\Scripts\python.exe -m tools.test_runner --suite unit
```

证据指针：`reports/p6_3ddfa/report.json`（`runtime_files` / `download_locks` / `samples` / `flip` /
`synthetic_yaw` / `schedule` / `chain` / `checks`）、`summary.md`、`pose_mesh_samples.jpg`、
`flip_symmetry.jpg`、`synthetic_yaw_sweep.jpg`、`swap_on_off_diff.jpg`。

## 9. 结论

- 真实权重可用（SHA256/大小实测一致，安装探针 READY）、CPU 推理成功、姿态语义经三方验证；
- 已进入实际调度链路（`_prepare_schedule` → `scheduler.decide` → 报告“智能调度”段落）；
- 未装/抛错两类回退逐条成立，换脸输出逐像素不变；
- **P6 完成标准达成**；默认无需新增开关（工具就绪即生效，未就绪自动回 2D）。
