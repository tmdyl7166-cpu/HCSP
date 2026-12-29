# P4 四项工具只读审计报告 + 分阶段实施计划

- 版本基线：HCSP 7.0.0.2；审计日期 2026-12-30
- 审计范围：`pyramid_blender`、`dis_flow`、`bytetrack`、`three_ddfa`
- 审计性质：**只读**。本报告落盘前后未修改任何业务代码；`git status --porcelain` 为空（审计开始时与结束时均为 0 改动）
- 结论用途：作为 P4-A / P4-B / P5 / P6 的准入依据，**任何代码改动需用户逐阶段批准**
- 实施进度：**P4-A 已落地（2026-12-30，OP-0057/OP-0058）** —— 见 `docs/operations/P4_PYRAMID_EVIDENCE.md`
  与 `reports/p4_pyramid/`（21/21 PASS，真实换脸 A/B 判定“无可测量的整体改善”，默认已收紧为 off）；
  **P4-B 已落地（2026-12-30，OP-0059）** —— 见 `docs/operations/P4_DIS_FLOW_EVIDENCE.md`
  与 `reports/p4_dis_flow/`（17/17 PASS：真实引擎解析次数 −66.7%、遮罩真值 IoU ≥0.948、四类回退逐像素一致）；
  **P5 已落地（2026-12-30，OP-0060）** —— 见 `docs/operations/P5_BYTETRACK_EVIDENCE.md`
  与 `reports/p4_bytetrack/`（18/18 PASS：真实合影遮挡序列 ID 变化 10→0、关联 0.88 ms/帧、四类回退逐项一致）；
  **P6 已落地（2026-12-30，OP-0061）** —— 见 `docs/operations/P6_3DDFA_EVIDENCE.md`
  与 `reports/p6_3ddfa/`（27/27 PASS：真实 ONNX+BFM 权重、D1–D6 修复、38365 顶点重建、
  调度侧三维 yaw 接入、未装/抛错回退、换脸输出逐像素不变）

---

## 0. 结论摘要

| 工具 | 注册 | 资产（权重） | 探针实测 | 主业务链引用 | 审计结论 |
|---|---|---|---|---|---|
| pyramid_blender | 已注册，`batch=3`，`auto_install=False`，`files=()` | 无权重（纯 OpenCV 算法） | `opencv_pyramid` PASS；`selftest()` PASS（重建误差 patch 0.19 / base 0.20） | **零引用**（`app/` 内仅 `adapters/__init__` 导出） | **可实施**：风险最低，唯一需要判断的是“进哪一层融合 + ROI 上限” |
| dis_flow | 已注册，`batch=4`，`auto_install=False`，`files=()` | 无权重 | `opencv_dis_flow` PASS；`selftest()` PASS（遮罩中心 114.5→124.5） | **零引用** | **可实施但需先定消费场景**：全帧光流实测 767 ms/帧，只能在 512 对齐裁剪上做遮罩传播 |
| bytetrack | 已注册，`batch=4`，`auto_install=False`，`files=()` | 无权重 | `bytetrack_association` PASS；`selftest()` PASS（8 帧双目标 ID 稳定） | **零引用** | **可实施**：真实缺口明确（`_full()` 用 enumerate 下标当 ID，实测会串号） |
| three_ddfa | 已注册，`batch=5`，`auto_install=True`，4 个文件 | **4 个资产已 SHA256+size 锁定**（`asset_state=locked`），但**均未安装**（`Tools\3ddfa` 不存在） | `onnx_3ddfa_params` **FAIL**（模型缺失），且探针本身用全零输入，不构成语义验证 | **零引用** | **最后实施**：适配器有 4 处与官方实现不符的真实缺陷，必须先修再谈推理 |

四项工具的八个设置开关（`pyramid_blend` / `dis_flow_enabled` / `bytetrack_enabled` / `tools_three_ddfa_enabled` 等）**当前只被 `tool_bootstrap.py` 读取**（决定首启补齐队列是否安装），运行期无任何业务代码读取 → 开关目前对画面无影响。P4 起每个阶段都要补“能力状态 + 配置 → 运行时判定 + 回退记录”。

---

## 1. 审计方法与证据

| 项 | 证据 |
|---|---|
| 适配器代码 | `app/core/tools/adapters/{pyramid_blender,dis_flow,bytetrack,three_ddfa}.py` 全文 |
| 清单与资产锁 | `app/core/tools/tool_manifest.py`（`ToolSpec` 195/211/228/266 行附近，锁表 `_ASSET_LOCK_2026_12_29` 305–373，`locked` 属性 79–82） |
| 注册状态 | `tool_registry.state_file_exists()` + `registry().snapshot()`；状态文件 `%LOCALAPPDATA%\HCSP\Manifests\tools_state.json`（**不在** `Tools\` 下） |
| 探针 | `tool_health_check.run_probe(spec, persist=False)`（不写 registry），`probe_opencv_pyramid` 393、`probe_opencv_dis` 405、`probe_bytetrack` 438、`probe_onnx_3ddfa` 373 |
| 业务链引用 | `app/` 递归检索 `pyramid_blender|warp_mask|FlowTracker|ByteTracker|three_ddfa` |
| 开销实测 | `.tmp/p4_audit_measure.py`（金字塔融合 + 接缝）、`.tmp/p4_audit_measure2.py`（解析 + 光流）、`.tmp/p4_audit_measure3.py`（跟踪 ID） |
| 官方实现核对 | 3DDFA_V2 官方 `TDDFA_ONNX.py` / `utils/tddfa_util.py`（归一化、参数 rescale、62 维布局） |

实测快照（`persist=False`）：

```
registry 已知 6 项 READY：bisenet / codeformer / mediapipe / modnet / nafnet / realesrgan
pyramid_blender: files=0 locked=False probe=opencv_pyramid  auto_install=False batch=3
dis_flow:        files=0 locked=False probe=opencv_dis_flow auto_install=False batch=4
bytetrack:       files=0 locked=False probe=bytetrack_association auto_install=False batch=4
three_ddfa:      files=4 locked=True  auto_install=True batch=5
  mb1_120x120.onnx 13,184,521 B  exists=False
  bfm_noneck_v3.pkl → .npz 24,393,598 B exists=False
  param_mean_std_62d_120x120.pkl → .npz 713 B exists=False
  tri.pkl → .npz 913,040 B exists=False
probe: pyramid TRUE / dis TRUE / bytetrack TRUE / three_ddfa FALSE（模型文件缺失）
three_ddfa.available()=False, bfm_file()=None
```

---

## 2. P4-A · pyramid_blender 审计

### 2.1 实现事实

- 接口三件套：`blend(base_bgr, patch_bgr, mask, levels=4)`、`feather(mask, radius=5)`、`selftest()`；尺寸不一致抛 `ValueError`（供调用方回退）。
- 遮罩先 `GaussianBlur(mask/255, sigma=3)`；权重层用**高斯金字塔**（源码注释已说明“用差分金字塔会让细节层权重恒为 0”）；重建 float32 → clip → uint8。
- `lv` 自动降级到短边 ≥8。

**发现的实现缺陷（2 处，P4-A 内修）**

1. `pyramid_blender.py:45` 运算符优先级：`while lv > 1 and (h >> (lv - 1)) < 8 or (w >> (lv - 1)) < 8:` 实际等价于 `(lv>1 and h<8) or w<8`，短边 <8 的极端 ROI 会把 `lv` 减到 0（当前靠 `_pyramid` 对 levels=0 的容错“凑巧可用”，属隐患）。
2. `selftest()` 只覆盖全 0 / 全 255 遮罩，缺“半透明遮罩下 patch 与 base 按比例混合”的判据，无法发现“权重层退化”。

### 2.2 开销与效果实测（真实 CPU）

| ROI | 单次 `blend(levels=4)` | 对照：单尺度 alpha 混合 |
|---|---|---|
| 96×96 | 4.4 ms | — |
| 128×128 | 4.3 ms | — |
| 230×272（样例合影最大脸的贴回 ROI） | 15.5 ms | — |
| 256×256 | 48.2 ms | — |
| 512×512 | 151.5 ms | 32.1 ms（≈4.7×） |
| 1024×1024 | 362.0 ms | — |

样本：`assets/demo/target_group.jpg`（1600×900，YuNet 检出 5 张脸，最大脸 118×160，贴回 ROI 230×272）。

**结论性提示**：`boost`（贴回分辨率）在离线模式取 `max(spec.size, get_recommended_boost())`，可能到 512 以上；按 5 张脸/帧估算，视频链若全量使用金字塔融合约 +750 ms/帧 → 必须设 ROI 上限或按模式启用，不能无脑替换。

### 2.3 接缝可行性测量（非 P4-A 验收，仅用于排除“无效接入”）

构造方式：取真实合影 ROI，把图像整体右移 2px 并做轻微通道偏移当作“贴回补丁”（模拟“换脸脸与基底不完全一致但同源”），椭圆软遮罩：

| 方案 | 边界环带梯度 mean / std | 实心区与 patch 平均差 |
|---|---|---|
| 原图（未贴回） | 47.46 / 69.92 | — |
| 单尺度 alpha | 41.92 / 58.79 | 0.26 |
| 多尺度金字塔 | 41.60 / 58.09 | 0.51 |

**解读（重要）**：在这类“补丁≈基底”的合成条件下，金字塔与单尺度差异可忽略（41.60 vs 41.92）。这**证明**该工具的价值只在“换脸脸与基底存在明显低频差（亮度/色温/纹理尺度不同）”时体现，因此 **P4-A 的 A/B 必须用真实换脸结果做，不能用合成近似图自证**——这一点会写进 P4-A 验收标准。

### 2.4 唯一真实融合落点（行号已核对）

| 位置 | 现状 | 是否接入 |
|---|---|---|
| `app/core/swap.py::_paste_back` 1333–1410 | 每张脸必走：`mask=_face_mask`(1363) → 可选 `face_parsing.protected_mask`(1365–1381) → `warped=warpAffine`(1382) → `alpha=warpAffine(mask)`(1384) → 色彩匹配(1387–1404) → 颗粒匹配(1405) → **单尺度混合 1407** | **主接入点**：替换 1407 的混合 |
| `app/engines/registry.py::_blend` 312–429（引擎 `blend_fusion`，可选外层二次融合，`_seam_interior_mask` 432–446，混合 419） | 仅在 `_outer_blend` 开关 ON 时执行，属“外圈接缝回填” | **本轮不动**（避免内部+外层双重融合、避免顺带重构外层链路）；后续可单独立项评估 |

### 2.5 P4-A 实施计划（待批准）

- **目标**：`_paste_back` 的最终混合可切换为多尺度金字塔融合；失败/超限/关闭时保持现有单尺度行为。
- **改动文件与范围**（预计 3 个文件、约 +70/−10 行）：
  1. `app/core/tools/adapters/pyramid_blender.py`：修 `:45` 优先级、`lv` 下限 1；`selftest()` 增加半透明遮罩用例；新增 `available()`（`cv2.pyrDown/pyrUp` 存在 + 模块可导入）。
  2. `app/core/swap.py`：`_paste_back` 增加关键字参数 `pyramid: bool | None = None`、`track_key=None`（P4-B 预留）；在 1407 处按“能力+配置+ROI 上限”分支；`stats["pyramid"]` 记录 `backend/levels/roi/ms/reason`。
  3. `app/core/settings.py`：`pyramid_blend` 语义细化为 `auto|on|off` + 新增 `pyramid_blend_max_roi`（默认 384）、`pyramid_blend_levels`（默认 4）。
- **判定规则**：`on` → 强制用（仅受 ROI 上限）；`auto` → 仅当 `ROI 短边 ≤ pyramid_blend_max_roi` 且工具 `available()`；`off` → 完全不进入。
- **回退**：`ValueError`/`Exception`/ROI 超限/遮罩退化 → 回到 1407 原式，`stats` 记 `fallback + reason`；**不改变任何既有默认视觉效果**（默认 `auto` 且 ROI 上限保守）。
- **不做**：不改 `_blend` 外层链路、不改 `_paste_back_restore`、不改视频调度与安装器、不改 BiSeNet/SAM2。
- **测试**：
  - 单测（新增 `tests/tools/test_pyramid_blender_backend.py`）：全 0/全 255/半透明遮罩重建误差；ROI 超限回退；`off` 时与原式逐像素一致；`ValueError` 回退；`stats` 字段齐全。
  - 真实链路验收（新增 `tools/verification/p4_pyramid_check.py`）：用 `assets/demo/{source_face,target_group}.jpg` 跑真实换脸，分别 `off`/`on` 出图；用现有 `quality_assessment.blend_edge_metrics`（`edge_stop`）与 `seam_metrics`（`seam_index`/`color_step`）做量化对照 + 产物拼图 `reports/p4_pyramid/`。
  - **验收标准**：`on` 时 `seam_index`/`edge_stop` 不劣于 `off`，且人脸区细节（`region_laplacian_var`）不下降；两张真实换脸图肉眼对照（融合边界、下颌线、发际线）；关闭工具时输出与现状逐像素一致。
- **风险**：ROI 大时单帧耗时上升（151 ms@512）。缓解：默认 `auto` + 384 上限；视频多人脸场景由上限自动回退单尺度并记 `reason`。

---

## 3. P4-B · dis_flow 审计

### 3.1 实现事实

- `FlowTracker`：`reset(mask, frame_bgr)` 建网格并二值化遮罩；`step(frame_bgr)` = `DISOpticalFlow(MEDIUM).calc(prev_gray, gray)` + `cv2.remap(grid - flow)` + `>127`；尺寸变化时重置并原样返回。
- 无状态 `warp_mask(mask, prev_gray, cur_gray)`；`available()` = `hasattr(cv2,"DISOpticalFlow_create")`。
- `selftest()`：整帧纹理右移 10px，断言遮罩中心 114.5→124.5（允许 120–130）→ 实测 PASS。
- 探针 `probe_opencv_dis` 用的是 `PRESET_FAST`，与适配器运行时的 `PRESET_MEDIUM` 不一致（探针只证明“DIS 可用”，不证明运行时预设可用）——次要发现，P4-B 内让探针改用适配器同一预设。

### 3.2 开销实测

| 场景 | reset | step |
|---|---|---|
| 1600×900（整帧） | 89.4 ms | **766.6 ms** |
| 512×512（对齐裁剪） | 8.0 ms | 89.7 ms |
| 256×256 | 1.5 ms | 21.1 ms |
| `warp_mask` 1600×900 | — | 573.3 ms（质心 649.5 → 654.5） |

**结论**：整帧 DIS 在视频链不可用（单帧 0.77 s）；在 512 对齐裁剪上 90 ms 才具有工程意义。

### 3.3 消费场景裁决（这是 P4-B 的关键判断）

现状检索结论：

- 视频换脸链**没有跨帧分割遮罩传播**：`_paste_back` 每帧用 `_face_mask` 合成椭圆 + 可选 BiSeNet 解析保护（`swap.py:1363–1376`）。
- 视频链**没有背景替换**：`replace_background` 只在 `registry.py:576`（引擎）与 `app/ai/*`（工具声明）出现，`_process_segments` 内不调用 → “人像 mask 传播”当前无消费者。
- 但离线默认**逐帧逐脸跑 BiSeNet**：`scheduler.py:246–256` 默认“离线合成默认启用分割遮罩”，实测 `face_parsing.protected_mask(512)` 首次 8027 ms（含会话加载）、**二次 915.5 ms**。

因此 P4-B 的唯一有真实收益的接入点 = **人脸解析遮罩的跨帧传播**（关键帧解析 → 中间帧用 DIS 把遮罩传播到当前对齐裁剪），换掉大部分 915 ms 的重复解析；而不是“给视频加一套新光流链路”。

### 3.4 P4-B 实施计划（待批准）

- **目标**：同一 `track_key` 的连续帧，BiSeNet 解析按间隔重算；中间帧用 DIS 在 512 对齐裁剪上把上帧 `_protected_mask` 传播过来；任一环节失败立即回到“每帧解析”。
- **改动文件**（预计 3 个文件、约 +110/−15 行）：
  1. `app/core/swap.py::_paste_back`：`use_parsing` 分支改为走“解析缓存/传播”封装（新增内部函数 `_parsing_mask(..., track_key, frame_index)`）；`stats["parsing"]` 增 `mode=reuse|propagated|fresh`、`iou_to_fresh`。
  2. `app/core/tools/adapters/dis_flow.py`：新增 `available()` 已有；补 `warp_mask_to(mask, prev_crop, cur_crop)`（内部 resize 到 512、`PRESET_MEDIUM`、输出与输入同尺寸）与 `selftest` 半透明/非刚性用例；探针改为 MEDIUM。
  3. `app/core/settings.py`：`dis_flow_enabled` 生效于运行期；新增 `face_parsing_reuse_frames`（默认 3，0=禁用传播）。
- **判定**：`dis_flow_enabled` 且 `available()` 且 `face_parsing_reuse_frames>0` 且存在同 `track_key` 的上一帧缓存 → 传播；否则每帧解析（现状）。
- **失效保护**：光流位移中位数 > 裁剪边长 8%（大位移/场景切换）或传播遮罩面积比上一帧变化 >25% → 丢弃缓存、强制重新解析，并记录原因。
- **回退**：任何异常/尺寸不符 → `face_parsing.protected_mask` 原路径。
- **验收**：同一段真实视频（用现有 `reports/video_quality_fix_005` 的素材或由 `target_group.jpg` 合成 60 帧平移视频）跑 `off` / `reuse=3`：① 解析调用次数下降（计数证据）；② 传播遮罩与“每帧解析”遮罩的平均 IoU ≥0.90（抽样 ≥20 帧）；③ 输出帧 `seam_index`/`edge_stop` 不劣化；④ 关闭开关时逐帧解析次数与现状一致。
- **不做**：不加新的视频光流分支、不改 `TrackedDetector`（属 P5）、不改实时链（`realtime.py` 的 `_TemporalSmoother` 不涉及分割遮罩）。

---

## 4. P5 · bytetrack 审计

### 4.1 实现事实

- 纯 NumPy + `cv2.KalmanFilter(8,4)`；两段匹配（高分先贪心 IoU，低分只续 `hits>=2` 轨迹）；`update(dets, frame_index)` 返回 `[[x1,y1,x2,y2,id,score]]`；`buffer=30`；`selftest()` 8 帧双目标直线运动断言 ID 稳定 → 实测 PASS。
- 无 `available()`（P5 内补）。

### 4.2 真实缺口实测（同一张真实合影，模拟“短暂消失→恢复”）

| 帧 | 输出（id: 人脸中心 x） |
|---|---|
| F1/F2 原图 | `0:803  1:318  2:1307  3:530  4:1061` |
| F3/F4 右半遮挡 | `0:318  1:530  2:777`（原 id 1/3/4 全部重排） |
| F5/F6 恢复原图 | `0:803  1:318  2:1307  3:530  4:1061`（x=530 这张脸从 id=1 变回 id=3） |
| F7/F8 水平翻转 | `0:796  1:1279  2:1069  3:292  4:539`（顺序整体变化） |

根因：`faces.py::_full`（302–320）用 `enumerate` 下标当 `track_id`，重检测后 ID 与“人”的绑定随之改变。下游 `MultiFaceSmoother.update(track_id, ...)`（`temporal_smoothing.py:92`）按 track_id 维护平滑状态 → ID 换人即平滑状态被继承错人（可致瞬时时序抖动）。

### 4.3 P5 实施计划（待批准）

- **目标**：重检测帧的 `track_id` 由 ByteTrack 关联给出，人脸消失/重现后同一人保持同一 ID；跟踪状态机结构、`hold_frames`/`redetect_every` 逻辑**不改**。
- **改动文件**（预计 2 个文件、约 +50/−8 行）：
  1. `app/core/faces.py::_full`：检测结果先按 IoU 交给 `ByteTracker.update`，用返回 tid 建立 `TrackedFace`；未匹配到轨迹的新脸用 tid 新建；`bytetrack.available()` 或 `bytetrack_enabled=False` 时退回 enumerate 下标（与原行为一致）。
  2. `app/core/tools/adapters/bytetrack.py`：补 `available()`；`selftest` 增“遮挡 2 帧后重现仍保持同 ID”用例。
- **判定/回退**：开关关闭或适配器异常 → 原 enumerate 路径；异常单次捕获并 `note_swallowed`。
- **验收**：用 4.2 同一序列：`off` 时 ID 变化如现状；`on` 时 x=530 这张脸在 F3→F5 保持同一 ID；再加 8 帧遮挡（>buffer 上限则允许换 ID，符合语义）；`MultiFaceSmoother` 的 `_smoothers` 键数量在 `on` 时不随遮挡暴涨。
- **不做**：不重写 `TrackingStateMachine`、不改 `registry._track` 离线轨迹聚类（`track_faces` 分析引擎）、不改 `_track` 的 LK 逻辑（仅在 ID 分配处接入）。

---

## 5. P6 · three_ddfa 审计

### 5.1 资产与生命周期

- 4 个文件已锁定（size+SHA256，`_ASSET_LOCK_2026_12_29`），`asset_state=locked`、`auto_install=True`、`batch=5`；来源 `huggingface.co/Stable-Human/3ddfa_v2`。
- 运行期只应加载安装时 `pkl_to_npz` 转换出的 `.npz`（清单 notes 已写明“禁止直接反序列化来源未验证的 pickle”）。
- **现状：全部未安装**（`Tools\3ddfa` 不存在，`exists=False`×4，registry 无条目，`probe=FAIL`）。许可：3DDFA_V2 MIT + BFM 需单独记录（台账 §待补）。

### 5.2 适配器缺陷（与官方实现逐条核对）

官方 `TDDFA_ONNX.__call__`：`img = (img - 127.5) / 128.`，`param = param * param_std + param_mean`；官方 `_parse_param`：`param[:12]` reshape(3,4)，`R = param[:12].reshape(3,-1)[:, :3]`，`offset = [:, -1]`，`alpha_shp = [12:52]`，`alpha_exp = [52:62]`。

| # | 位置 | 现状 | 正确做法 | 影响 |
|---|---|---|---|---|
| D1 | `three_ddfa.py:18–19,53` | ImageNet 均值/方差归一化 | `(img-127.5)/128` | 输入分布错 → 62 维参数无意义 |
| D2 | `three_ddfa.py:55–59` | 直接取网络原始输出 | 需 `* param_std + param_mean`（读 `param_mean_std_62d_120x120.npz`） | 参数级差，姿态/顶点全错 |
| D3 | `three_ddfa.py:91–94` | `p[:40]` 当形状、`p[40:50]` 当表情 | `p[12:52]`、`p[52:62]`；顶点还需 R/offset 变换 | BFM 重建错位 |
| D4 | `three_ddfa.py:69` | `item.rel.endswith("bfm.npz")` 判定，清单 rel 是 `.pkl` | 用 `tool_paths.runtime_target(spec, item)` 的 `.npz` 判定 | **装完也永远拿不到 BFM → `vertices()` 恒抛 ToolNotReady** |
| D5 | `three_ddfa.py:101` | `p[0:3]` 当弧度欧拉角 | 由 `R` 矩阵解算 pitch/yaw/roll | 姿态角错 |
| D6 | `tool_health_check.py:383` | 全零输入只校验 62 维 | 用真实人脸样本 + 语义断言（见 5.3） | 探针“通过”不代表可用 |

### 5.3 P6 实施计划（已实施，2026-12-30，OP-0061）

- **前置**：先修 D1–D6（仅 `three_ddfa.py` + 探针函数），再安装权重，再谈姿态验证。
- **权重落地**：走现有 `ToolInstaller`（`auto_install=True`）真实下载 → 校验 size+SHA256 → 记录许可（3DDFA_V2 MIT；BFM 条款单独写台账，见 `TOOL_ASSET_LOCK.md` §13）。
- **真实推理验收**：真实人像跑 `predict_params`（CPU），断言：① 62 维；② `param_mean_std` 已应用；③ `vertices()` 顶点数 = 38365；④ 顶点投影 100% 落在 120 裁剪框内；⑤ 姿态语义三方验证（真实样本角度、镜像反号、合成偏航扫描 `r=-0.95`）。
- **接入点**：调度侧“侧脸判定”（`scheduler.py` 原 `yaw/pose_score`）增加“3DDFA 可用时用 3D 姿态”分支（`params.pose_source=3ddfa`）；`registry._blend` 的 `pose_guard` 保持现状。不可用/抛错回退 2D 口径，`Decision.fallback` 写明。
- **不做**：不改 `landmarker` 内部、不改 `identity`、不改渲染、不在本阶段做视频逐帧 3DDFA。
- **验收（实测结果）**：安装探针 READY（真实人像 62 维 + 38365 顶点）；`reports/p6_3ddfa/` 27/27 PASS；
  未装/抛错两类回退成立，换脸输出最大像素差 **0**；证据见 `docs/operations/P6_3DDFA_EVIDENCE.md`。

---

## 6. 调度与配置现状（四项工具共同问题）

- `settings.py:180–184` 的四个键只在 `tool_bootstrap.py:29–32 ENABLE_KEYS` 被读（决定首启是否下载），**运行期零消费**。
- 调度器（`scheduler.decide`）现有步骤：`quality_check`、`landmarker`、`face_parsing`、`illumination_match`、`swap_faces`、`restore_faces`、`upscale`、`blend_fusion`（外层）等；**四项工具都没有对应步骤**，也没有“能力状态→步骤”的映射。
- `_outer_blend` 开关 `redundant_outer_blend_enabled` 控制的是 `blend_fusion` 外层引擎（`assistant.py:397–422`），与 P4-A 的 `_paste_back` 内部融合是两条独立链路——这是 P4-A 只改内部融合的依据。

P4 每个阶段的统一要求（写进各阶段实现）：能力判定要落 `stats`/`Decision` 可观测字段，回退必须单向（新工具失败 → 老算法，不允许反向依赖）。

---

## 7. 阶段计划总表（等批准后逐阶段执行）

| 阶段 | 范围 | 主要文件 | 关键验收 | 回退 | 风险 |
|---|---|---|---|---|---|
| P4-A | `_paste_back` 多尺度融合 | `adapters/pyramid_blender.py`、`swap.py`、`settings.py`、新增单测 + `tools/verification/p4_pyramid_check.py` | 真实换脸 `on/off` 对照（`seam_index`/`edge_stop` 不劣化、细节不下降）+ `off` 逐像素一致 | ROI 超限/异常 → 原单尺度 | 512 ROI 151 ms/脸 |
| P4-B | 解析遮罩跨帧传播 | `swap.py`、`adapters/dis_flow.py`、`settings.py`、新增单测 + `p4_dis_flow_check.py` | 解析调用次数下降、传播遮罩 IoU ≥0.90、画质不劣化、关闭即回原路径 | 大位移/面积突变/异常 → 每帧解析 | 传播误差累积、光流在快速运动下失真 |
| P5 | 重检测 ID 稳定化 | `faces.py::_full`、`adapters/bytetrack.py`、新增单测 + `p4_bytetrack_check.py` | 遮挡重现 ID 保持、`_smoothers` 键不暴涨、关闭退回 enumerate | 开关关闭/异常 → enumerate | 低 |
| P6 | 3DDFA 真实推理 + 姿态 | `adapters/three_ddfa.py`、`tool_health_check.py`、`scheduler.py`（侧脸分支）、安装与证据脚本 | 真实权重 SHA 校验、CPU 推理、BFM 顶点、姿态一致性、调度回退 | 未装/失败 → MediaPipe/五点 | 适配器 4 处缺陷需先修；BFM 许可 |

每阶段收口统一动作：单测 + 真实链路脚本 + `reports/p4_*` 证据 + `TOOL_ASSET_LOCK.md` 对应段落 + `P4_*_EVIDENCE.md` + `OPERATION_LOG.md` 追加 OP + `FINAL_AUDIT_REPORT.md` 事实区块更新。**全程不 commit、不 push。**

---

## 8. 明确不做（本轮与后续阶段的边界）

1. 不重写 BiSeNet / SAM2；不改 `face_parsing` 模型本身（只做遮罩复用与传播）。
2. 不顺带接入 Real-ESRGAN / NAFNet / Laplacian 以外的任何新工具；P3 已完成项不动。
3. 不改安装器、视频调度器、`realtime.py` 的平滑逻辑（P4-B 只碰解析遮罩路径）。
4. 不重构 `TrackingStateMachine`、不改离线 `track_faces` 聚类。
5. 不在 P4 阶段解决 MODNet 发丝细节（已知限制保留）。
6. 不 commit / 不 push；保留本地工作区（审计结束时 `git status` 为空）。

---

## 9. 复现命令

```powershell
cd D:\A\HCSP
$py = ".\.venv-build\Scripts\python.exe"

# 状态与探针（不写 registry）
& $py .tmp\p4_audit_state.py

# 融合开销 + 接缝可行性
& $py .tmp\p4_audit_measure.py

# 解析开销 + DIS 开销
& $py .tmp\p4_audit_measure2.py

# 跟踪 ID 稳定性（遮挡/翻转）
& $py .tmp\p4_audit_measure3.py

# 落位检查（已完成，PASS）
& $py .agents\skills\project-doc-first-protocol\scripts\placement_check.py --root . `
    --path docs/operations/P4_TOOLS_AUDIT.md --kind doc
```

审计临时脚本位于 `.tmp/`（项目允许的临时目录），P4 全部收口时统一清理或转正为 `tools/verification/`。

---

## 10. 需用户决策的 4 点

1. **P4-A ROI 上限**：默认 `pyramid_blend_max_roi=384`、`levels=4` 是否接受？（512 时 151 ms/脸，5 脸/帧约 +750 ms）
2. **P4-B 传播间隔**：`face_parsing_reuse_frames=3`（每 3 帧解析一次）是否作为默认？IoU ≥0.90 作为验收阈值是否接受？
3. **P6 前置修复**：同意先在 `three_ddfa.py` 修 D1–D5（含 `bfm_file()` 判定 bug）并改探针为真实人脸语义测试，再下载权重？
4. **外层融合**：`blend_fusion`（`registry._blend`）本轮保持不动，仅在 P4-A 完成后按证据决定是否单独立项——是否认可？

> 审计结论：四项工具全部“已注册、可探活（3DDFA 待装）、从未进入业务链”；P4-A 风险最低可先做，P4-B 必须先锁定“解析遮罩传播”这一消费场景，P5 缺口明确，P6 需先修适配器再谈真实推理。
