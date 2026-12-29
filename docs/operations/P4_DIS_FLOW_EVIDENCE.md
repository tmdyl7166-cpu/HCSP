# P4-B dis_flow 真实验收（解析遮罩跨帧复用）

- 阶段：P4-B（`dis_flow` 光流接入真实视频/贴回链路）
- 状态：**DONE**（真实权重无关算法工具；真实 BiSeNet 解析 + 真实 DIS 光流 + 真实 `SwapEngine.swap` 链路）
- 证据目录：`reports/p4_dis_flow/`（`report.json`、`summary.md`、4 张对比图）
- 一键复现：`python tools/verification/p4_dis_flow_check.py`（本次 **17/17 PASS**）
- 单测：`python -m unittest tests.tools.test_parsing_mask_cache`（**14 用例全绿**）

## 1. 目标与实际收益

审计结论（`docs/operations/P4_TOOLS_AUDIT.md`）指出：`dis_flow` 此前**从未进入业务链**，
整帧光流在 1600×900 下单步 766.6 ms 不可用。P4-B 因此把光流限定在**人脸对齐裁切空间**
（`size×size`，本次 512），只服务一个真实收益场景：

> 视频/实时链路每帧每脸调用 `face_parsing.protected_mask`（BiSeNet 512 推理，本次实测
> 240–763 ms/次）。相邻帧发型/眼镜几乎不变 → **关键帧真解析，其后用 DIS 光流把遮罩传播过去**。

实测（6 帧真实人脸窗口，`SwapEngine.swap` 真实换脸）：

| 模式 | 解析次数 | 复用次数 | 解析累计 ms | DIS 累计 ms |
| --- | --- | --- | --- | --- |
| `parsing_mask_reuse=off` | 6 | 0 | 3135.2 | 0.0 |
| `parsing_mask_reuse=on`（3 帧上限） | 2 | 4 | 1168.3 | 538.0 |

- 解析次数下降 **66.7%**，解析阶段耗时 **3135 → 1168 ms**；
- 整段墙钟 102.9 s → 86.7 s，但**换脸推理与机器负载占主导，不作为耗时改善依据**（如实记录）。

## 2. 改动清单

| 路径 | 类型 | 说明 |
| --- | --- | --- |
| `app/core/tools/adapters/dis_flow.py` | 修改 | 新增 `MaskPropagator`：常驻 `DISOpticalFlow` + 按尺寸缓存 `meshgrid`；`propagate`（二值）、`propagate_float`（浮点保羽化）、`flow`、`compose_flow`（关键帧累积流合成）、`warp_float_by`；尺寸不一致返回 `None` |
| `app/core/parsing_mask_cache.py` | 新增 | 按线程维护“轨迹 → 关键帧遮罩 + 累积流 + 上一次灰度/框/帧令牌”的缓存；`lookup/store/reset/enabled/stats` |
| `app/core/swap.py` | 修改 | `_paste_back` 新增 `parse_track/parse_box`，改为“先查缓存 → 未命中再真实解析 → 入缓存”；复用遮罩照搬 0.55/0.002 保护面积规则；`_swap_one` 透传 `track_key/box`；`_swap_impl` 汇总 `profile["parsing_cache"]`；`last_swap_info["parsing_cache"]` 透出 |
| `app/core/settings.py` | 修改 | `parsing_mask_reuse="on"`、`parsing_mask_reuse_frames=3`、`parsing_mask_reuse_iou=0.90` |
| `app/ai/assistant.py` | 修改 | `_process_segments` 开头按线程 `parsing_mask_cache.reset()`，避免跨视频任务残留 |
| `app/core/realtime.py` | 修改 | 实时线程 `run()` 启动时重置缓存（与状态机重建同处） |
| `tests/tools/test_parsing_mask_cache.py` | 新增 | 14 用例：开关一致、3 帧复用、五类失效、线程隔离、关键帧合成不劣于链式 |
| `tools/verification/p4_dis_flow_check.py` | 新增 | 17 项真实验收（真实引擎 A/B、真实遮罩保真、四类回退、视觉证据） |
| `tools/test_runner.py` | 修改 | 登记 `test_parsing_mask_cache`（unit + pipeline） |

未改动：`P5` ByteTrack、`P6` 3DDFA、外层 `registry._blend`（`blend_fusion`）、视频调度策略、安装器。

## 3. 尺寸映射、失效条件与线程安全（用户指定的三项核查）

**尺寸映射（显式，不缩放硬套）**
- 输入：`src_for_parse`（换脸前原目标对齐裁切，`size×size`），灰度与遮罩同尺寸；
- 光流：`flow = DIS(prev_gray, cur_gray)`，两者必须同形，否则 `None`；
- 输出：`cum`（关键帧→当前帧）→ `warp_float_by(key_prot, cum)` → `size×size` 浮点遮罩；
- 任何尺寸不一致（换模型/boost/分辨率变化）→ 丢弃缓存并重新解析（实测用例覆盖）。

**失效条件（任一命中即重新解析）**
1. `parsing_mask_reuse=off`；2. 缺少稳定轨迹键（单图、自检等无 `track_id` 调用点）；
3. 裁切尺寸变化；4. 人脸框 IoU < `parsing_mask_reuse_iou`（默认 0.90，本次实测 0.93）；
5. 连续复用帧数达 `parsing_mask_reuse_frames`（默认 3）；6. 同帧重复调用走 `hit_same_frame`，不推进年龄；
7. DIS 不可用 / 光流或传播返回 `None`、遮罩为空；8. 任一异常 → 抛给调用方，`_paste_back` 原样回退到重新解析。

**线程安全**
- 缓存条目、DIS 实例、统计量全部在 `threading.local`，视频任务线程与实时预览线程互不共享；
- 计数与失效在同一线程内串行推进，无需全局锁；跨线程不共用轨迹，因此不存在竞争；
- 实测：主线程写入的条目在工作线程中查不到（`test_entries_are_per_thread`）。

## 4. 遮罩保真（真实 BiSeNet 真值 vs 真实 DIS 传播）

| 帧 | 类型 | 复用年龄 | 真值占比 | 复用占比 | 遮罩 IoU | DIS ms |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 关键帧（真实解析） | 0 | 0.1532 | 0.1532 | 1.000 | - |
| 2 | 复用 | 1 | 0.1536 | 0.1533 | 0.9491 | 71.3 |
| 3 | 复用 | 2 | 0.1531 | 0.1533 | 0.9508 | 87.5 |
| 4 | 复用 | 3 | 0.1536 | 0.1534 | 0.9483 | 43.4 |
| 5 | 关键帧（达上限重解析） | 0 | 0.1532 | 0.1532 | 1.000 | - |
| 6 | 复用 | 1 | 0.1536 | 0.1533 | 0.9494 | 40.8 |

- 最小 IoU **0.9483**、平均 **0.9663**，保护面积占比偏差 **0.0003**（< 0.05 阈值）；
- 说明：链式重采样会累积漂移（早期版本 3 帧后 IoU 降到 0.887），改为**关键帧累积流合成**
  后稳定在 0.948 以上，`test_keyframe_composition_reduces_drift` 锁定该性质。

## 5. 画质 A/B（真实换脸输出，第 4 帧 face 区）

| 指标 | off（逐帧解析） | on（复用+光流） |
| --- | --- | --- |
| seam_index | 1.51 | 1.50 |
| color_step | 0.048 | 0.048 |
| edge_stop | 0.646 | 0.641 |
| detail_lapvar | 112.2 | 111.2 |
| 全帧差异 >4 灰度占比 | 0 | 最大 0.017% |
| 逐帧平均绝对差 | 0 | 最大 0.014 |

结论：接缝与色阶无恶化，边缘截断略降，细节 −1.0（在噪声量级）；视觉对比见
`compare_parse_vs_reuse.jpg` 与 `diff_heatmap.jpg`。**未宣称画质提升**，只宣称“画质无感 + 解析次数 −66.7%”。

## 6. 回退验证（四类，全部真实链路）

| 场景 | 结果 |
| --- | --- |
| 关闭复用（有轨迹键） vs 无缓存调用 | 逐像素一致（`off_pixel_identical`） |
| 人脸框突移 50%（IoU 0.33） | 立即重新解析，不复用陈旧遮罩 |
| DIS 不可用（注入 `available()=False`） | 逐帧解析 2/2，输出与关闭态逐像素一致 |
| 光流抛错（注入 `flow` RuntimeError） | 逐帧解析 2/2，输出与关闭态逐像素一致 |

原有 `BiSeNet → 启发式` 解析链、`SAM2/GrabCut` 分割、金字塔融合、GFPGAN/CodeFormer 修复均未改动。

## 7. 默认值依据与已知限制

**默认 `parsing_mask_reuse=on`**，依据：解析次数 −66.7%、遮罩真值 IoU ≥0.948、画质指标无恶化、
四类回退逐像素一致。与 P4-A（`pyramid_blend` 默认 off）的差别在于：P4-A 未测到改善，
P4-B 测到了明确且可复现的解析开销下降且画质无感。

**已知限制（如实保留）**
1. 复用期间若遮罩内容发生**真实语义变化**（如把头发从额前撩到耳后、戴上/摘下眼镜），
   在最多 3 帧内仍沿用旧遮罩；第 4 帧重解析纠正（IoU 门禁只管几何，不管语义）；
2. 大角度转头/快速运动时人脸框 IoU 会跌破 0.90 → 自动回到逐帧解析（性能收益归零但不劣化画质）；
3. 光流在**同尺寸裁切**上计算，裁切由关键点对齐决定；关键点抖动会同时影响光流与遮罩，
   本阶段未改跟踪/关键点（P5 范围）；
4. 整段墙钟收益被换脸推理掩盖，本阶段不宣称“视频更快”。

## 8. 复现命令

```powershell
# 真实验收（约 2–4 分钟，CPU）
python tools/verification/p4_dis_flow_check.py
# 单测
python -m unittest tests.tools.test_parsing_mask_cache -v
# 关闭复用（对照组，逐像素等价旧行为）
#   Settings/app.json: "parsing_mask_reuse": "off"
```

## 9. 证据指针

- `reports/p4_dis_flow/report.json`：17 项检查、逐帧缓存计数、遮罩保真表、回退行数据；
- `reports/p4_dis_flow/summary.md`：同口径汇总；
- `reports/p4_dis_flow/compare_parse_vs_reuse.jpg`：原帧 / 逐帧解析 / 复用+光流 3× 三联；
- `reports/p4_dis_flow/diff_heatmap.jpg`：两路输出差异热图（仅脸缘与发际少量像素）；
- `reports/p4_dis_flow/mask_truth_vs_propagated.jpg`：BiSeNet 真值 vs 光流传播遮罩；
- `reports/p4_dis_flow/full_off.jpg` / `full_on.jpg`：整帧输出。
