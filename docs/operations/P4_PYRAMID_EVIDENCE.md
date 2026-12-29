# P4-A 证据报告：pyramid_blender 多尺度融合接入

> 阶段：P4-A（用户已批准，仅改 `pyramid_blender.py` / `settings.py` / `swap.py` 三处业务文件）
> 生成时间：2026-12-30 · 一键复现：`python tools/verification/p4_pyramid_check.py`
> 机器可读结果：`reports/p4_pyramid/report.json`（20/20 检查 PASS）

## 1. 结论（先说事实）

- **链路已真实接通**：产品唯一贴回入口 `app/core/swap.py::_paste_back` 在 `pyramid_blend` 开启且 ROI ≤384px 时调用
  `pyramid_blender.blend`；`SwapEngine.last_swap_info["pyramid"]` 如实回传 `backend / levels / roi / reason / ms`。
- **回退全部有效**：关闭开关、ROI 超限、工具不可用（缺 `pyrDown/pyrUp`）、适配器抛错四种情形都退回原单尺度，
  输出与关闭态**逐像素一致**；真实注入 `RuntimeError` 后仍完成 5 张脸换脸，原功能不受影响。
- **画质没有可测量的整体改善**：真实换脸 A/B 中 `seam_index` 1.69→1.65（降幅 0.04，低于 0.05 判定阈值），
  `color_step` 0.014→0.016、`edge_stop` 0.436→0.570、`detail_lapvar` 204.7→196.7 三项变差；
  2× ROI（223×310）复核同样只有 `seam_index`/`color_step` 微降、`edge_stop`/细节变差。
  **因此本阶段不宣称画质提升**，只登记“已接入 + 可回退 + 无可测收益”的真实状态。

## 2. 改动清单（三处业务文件 + 测试/验收）

| 文件 | 改动 | 说明 |
|---|---|---|
| `app/core/tools/adapters/pyramid_blender.py` | 修改 | 新增 `available()`（`cv2.pyrDown/pyrUp` 能力判定）；修正 `:45` 级别下采样条件运算符优先级并 `lv=max(1,lv)`；`selftest()` 增加“半透明遮罩必须落在 base/patch 区间内”判据（权重金字塔退化会立刻暴露） |
| `app/core/settings.py` | 修改 | `pyramid_blend` 语义定为 `off\|on\|auto`（**默认 `off`**，OP-0058 按实测决定）；新增 `pyramid_blend_max_roi=384`、`pyramid_blend_levels=4` |
| `app/core/swap.py` | 修改 | 新增 `_pyramid_plan(rw, rh, force=None)` 判定（强制单/多尺度、开关、ROI 上限、能力缺失）；`_paste_back` 增加 `pyramid` 参数与门控段，成功后写 `stats["pyramid"]`，异常走 `note_swallowed` 回退；`_swap_one/_swap_impl/swap()` 透出 `pyramid` 字段（只增不改） |
| `tools/selftest_perf_p0.py` | 修改（仅测试） | `_paste_back` 等价性用例显式 `pyramid=False`，继续守住“与 legacy 逐像素等价”这条既有门禁 |
| `tests/tools/test_pyramid_blender_backend.py` | 新增 | 17 用例：清单契约（含默认 off 断言）、适配器语义、`_pyramid_plan` 五种门控、`_paste_back` 开关/超限/异常回退一致性 |
| `tools/verification/p4_pyramid_check.py` | 新增 | 一键真实验收（本报告全部数据来源） |
| `reports/p4_pyramid/` | 新增 | `report.json`、`summary.md`、`compare_single_vs_pyramid.jpg`、`diff_heatmap.jpg`、`full_single.jpg`、`full_pyramid.jpg` |

## 3. 判定表（`_pyramid_plan`，实测）

| 情形 | 入参 | 结果 |
|---|---|---|
| auto + ROI 在限内 | 122×164 | `True, 4, "启用（levels=4）"` |
| 开关 off | 122×164 | `False, 1, "开关关闭"` |
| ROI 超限 | 600×420 | `False, 1, "ROI 600x420 超过上限 384"` |
| 能力缺失（注入 `available()=False`） | 122×164 | `False, 1, "当前 OpenCV 缺少 pyrDown/pyrUp"` |

## 4. 真实换脸 A/B（`assets/demo/target_group.jpg` + `source_face.jpg`，boost=512，同帧同源）

| 指标 | 单尺度 | 金字塔 | 更优 |
|---|---|---|---|
| seam_index（越低越好） | 1.69 | 1.65 | 金字塔（幅度 0.04，低于判定阈值） |
| color_step（越低越好） | 0.014 | 0.016 | 单尺度 |
| edge_stop（越低越好） | 0.436 | 0.570 | 单尺度 |
| detail_lapvar（越高越好） | 204.7 | 196.7 | 单尺度 |
| blended_ratio | 0.275 | 0.255 | - |
| 金字塔单次融合 | - | 1.76 ms（ROI 166×166） | - |

- 输出差异：max=17、mean=0.083、>4 灰度占比 0.1815% —— 差异集中在人脸轮廓环带（见 `diff_heatmap.jpg`）。
- 2× ROI 复核（ROI 285×311）：seam 1.58→1.54、color_step 0.038→0.037、edge_stop 0.564→0.596、细节 31.9→31.4，
  金字塔单次 20.7 ms。放大 ROI 后差异仍在接缝环带，未出现层次性改善。
- `stage_ms.blend_ms`（含面部解析）单尺度 2939.5 ms / 金字塔 2279.5 ms **不可用于比较融合开销**：
  该阶段被 BiSeNet 解析遮罩主导，两次运行顺序不同，数值只作记录。

## 5. 回退验证（全部真实链路）

| 情形 | 实际结果 |
|---|---|
| 工具不可用 | `backend="single"`、`reason="当前 OpenCV 缺少 pyrDown/pyrUp"`，输出与关闭态逐像素一致 |
| 适配器抛错（注入 RuntimeError） | `backend="fallback"`、`reason="RuntimeError: P4-A 注入故障"`，仍出图 5 张脸，输出与关闭态逐像素一致 |
| ROI 超限（3× 放大图，ROI 489×490） | `backend="single"`、`reason="ROI 489x490 超过上限 384"` |
| 与原实现等价 | `tools.selftest_perf_p0.test_paste_equivalence`（`pyramid=False` 固定）独立进程 FAILS 0 |

## 6. 默认值与已知限制（2026-12-30 用户决定：默认 off）

1. **默认已改为 `off`**（OP-0058）：`pyramid_blend` 出厂默认 `off` → 默认走原单尺度羽化贴回，画质与旧版本一致；
   `on` 保留手动启用（仍受 384px ROI 上限约束），`auto` 保留为兼容模式（按 ROI 上限自动判定），算法与回退链全保留。
2. **无可测画质收益**：166×166 与 285×311 两种 ROI 下，除接缝梯度比微降（0.04，低于 0.05 阈值）外，
   色阶差、边缘截断比、细节能量均变差——这是默认改成 `off` 的直接依据。
3. 小 ROI（<200px）下多尺度与单尺度差异极小（>4 灰度仅 0.18% 像素），属算法特性。
4. `settings.set` 会写入 `Settings/app.json`；验收脚本按进入时的值回填，测试用 `tearDown` 还原原值。
5. 外层 `app/engines/registry.py::_blend`（视频 `blend_fusion`）本轮未改，是否接入待真实证据后单独决定。

## 7. 复现命令

```powershell
# 单测（15 用例）
.\.venv-build\Scripts\python.exe -m unittest tests.tools.test_pyramid_blender_backend -v
# 真实验收（约 10-15 分钟，CPU 真实换脸 6 组）
.\.venv-build\Scripts\python.exe tools\verification\p4_pyramid_check.py
# 既有等价门禁（回归套件条目）
.\.venv-build\Scripts\python.exe -c "import numpy as np, tools.selftest_perf_p0 as m; m.FAILS.clear(); m.test_paste_equivalence(np.random.default_rng(2024)); print(m.FAILS)"
```

