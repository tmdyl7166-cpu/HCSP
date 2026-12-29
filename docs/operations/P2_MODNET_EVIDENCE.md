# P2 证据报告：MODNet 人像精细分割接入（2026-12-29）

> 范围（用户批准的“方案 1”）：只做 MODNet，不重写 BiSeNet / SAM 2，不接入 Real-ESRGAN / NAFNet，
> 不改视频处理与调度器；保留**最低限度的真实画质对比**，不设复杂指标与性能硬门槛。
> 全部结论来自真实权重 + 真实 CPU 推理，未使用 Mock、全零输入或“文件存在即通过”。

## 1. 结论

| 验收点 | 结果 | 证据 |
| --- | --- | --- |
| MODNet 真实权重可用 | PASS | 25,888,640 B，SHA256 与清单逐字节一致；`ToolInstaller.install` 真实下载/校验/探活 → `READY` |
| CPU 推理成功且语义正确 | PASS | 真实人像探活 `800×320 / 前景 68% / 背景 31% / std 0.46 / 1.187s`；稳态 202.8 / 205.7 ms |
| 接入实际背景替换链路 | PASS | `replace_background` 真实出图，`mask_backend=modnet`，人像中心均值 68.6 → 68.3（未被背景覆盖） |
| 回退有效 | PASS | 移走权重后 `segment_person` → `grabcut`，`replace_background` 仍出图（`mask_backend=grabcut`），`note` 带失败原因；恢复权重后回到 `modnet` |
| 真实图片对比证据 | PASS | `reports/p2_modnet/`：5 组四宫格（原图 / MODNet 合成 / GrabCut 合成 / MODNet alpha）+ 报告 |
| 单元测试 | PASS | `tests/tools/test_modnet_backend.py` 12 用例，已登记 `test_runner`（unit / pipeline） |
| 一键复跑 | PASS | `python tools/verification/p2_modnet_check.py` → 27/27 检查通过，退出码 0 |

## 2. 权重与许可

| 项目 | 值 |
| --- | --- |
| 来源 | `https://huggingface.co/Xenova/modnet/resolve/main/onnx/model.onnx` |
| 许可 | `Apache-2.0（MODNet 官方），转换版来源单列`（`license_commercial=ok`，无需授权门禁） |
| 体积 | 25,888,640 B（与清单 `ToolFile.size` 一致） |
| SHA256 | `07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9` |
| 落位 | `%LOCALAPPDATA%\HCSP\Tools\modnet\modnet_photographic_portrait_matting.onnx` |
| 状态 | `tools_state.json` → `READY` |

真实 IO（`input_shape()` 实测）：输入 `input: float32 [batch_size,3,height,width]`、输出 `output: [batch_size,1,height,width]`，
即**动态轴**。所以适配器不写死 512×512，而按长边 ≤1024、保持比例、32 对齐（`_fit`）；把 300×790 竖幅硬压成 512×512 会让发丝横向糊成块（`Cache/mediapipe_build/modnet_alpha_probe.png` vs `modnet_alpha_fit.png` 的早期对照）。

## 3. 真实画质对比（同图同框，`feather=0` 隔离模型差异）

指标口径（最低限度，非性能/复杂指标）：

- **前景完整性**：人物中心区（高度 35–80%、宽度 30–70%）alpha 均值，要求 ≥0.80；
- **背景残留**：取画面四角中位色作背景色，统计“颜色接近背景”的像素里 alpha 均值（避免紧裁剪时肩膀压边被误算成背景），要求 ≤0.15；画面被人物填满（背景色区域 <5%）时记 N/A；
- **头发边缘**：alpha 中间值（0.1–0.9）比例 ≥0.5%，且这些软像素落在图像梯度前 25% 真实边缘上的占比（衡量软边有没有乱飘）。

| 用例 | MODNet 前景 | MODNet 背景残留 | MODNet 软边 | 软边落真实边缘 | GrabCut 前景 | GrabCut 背景残留 | GrabCut 软边 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 整幅合影（默认无框） | 0.8047 | 0.0717 | 1.19% | 97% | 0.6730 | 0.5908 | 1.13% |
| 单人头肩（探活图 300×790） | 0.9942 | 0.0687 | 1.12% | 99% | 0.9965 | 0.9255 | 0.90% |
| 合影左侧男子（300×790 裁切） | 0.9942 | 0.0663 | 1.25% | 93% | 0.9963 | 0.9248 | 0.89% |
| 合影中间老人（320×790 裁切） | 0.9870 | 0.0060 | 0.92% | 94% | 0.9882 | 0.0061 | 0.63% |
| 合影右侧女生（260×790 裁切） | 0.9676 | N/A（角落非背景 1%） | 3.15% | 77% | 1.0000 | N/A | 0.61% |
| 贴脸特写（仅作范围对照） | 0.9998 | N/A（角落非背景 4%） | 3.19% | 91% | 0.9928 | N/A | 0% |

并排图（原图 / MODNet 合成 / GrabCut 合成 / MODNet alpha）：

| 用例 | 文件 |
| --- | --- |
| 整幅合影 | `reports/p2_modnet/group_full_compare.jpg` |
| 单人头肩（探活图） | `reports/p2_modnet/probe_portrait_compare.jpg` |
| 合影左侧男子 | `reports/p2_modnet/group_left_man_compare.jpg` |
| 合影中间老人 | `reports/p2_modnet/group_center_elder_compare.jpg` |
| 合影右侧女生 | `reports/p2_modnet/group_right_woman_compare.jpg` |
| 贴脸特写 | `reports/p2_modnet/closeup_scope_compare.jpg` |

**如实记录的观察（不粉饰）**：

1. **整幅合影差距最大**：GrabCut 以最大人脸为前景框，把其余四人当背景，合成图上人脸/衣服被蓝块打穿（前景均值 0.673、背景残留 0.591）；MODNet 完整保留五人并有真实发丝过渡。这是本批次最直接的“真实产品链路收益”。
2. **人脸特写**：MODNet 面部 alpha≈1（放大对照 `reports/p2_modnet/face_zoom_elder.jpg` 中老人面部清晰无蓝透），头发边缘保留灰度过渡。
3. **紧贴裁切边界时**：`probe_portrait` / `group_left_man` 右侧边缘的邻人肩膀会被 MODNet 以半透明灰影保留（alpha 0.2–0.8 的窄带）。GrabCut 在这种裁切下直接切掉邻人。**这是已知限制**：主体框贴边时应留边，或接受该灰影；本轮按用户要求不扩范围做补偿算法。
4. **SAM 2 未参与对比**：`Models/sam2` 不存在，本机无 SAM 2 权重，报告与表格中如实标注 SKIP；SAM 2 分支代码未改动，回退路径仍可达（`status().tiers` 含 `sam2` 条件项）。

## 4. 产品链路真实验收

```
replace_background(mode="color", color="#2B6CB0", feather=0.35)，真实执行：
  可用性：背景处理就绪（人像分割：modnet → grabcut → ellipse，缺模型时逐级回退）
  输出：mask_backend=modnet；note=背景已换成纯色 #2B6CB0；分割后端：MODNet 软 alpha
  人像中心均值 68.6 → 68.3（未被背景覆盖）
  产物：reports/p2_modnet/product_modnet_color.jpg
回退（临时移走权重）：
  segment_person → backend=grabcut（note 带 “MODNet 推理失败：ToolNotReady: MODNet 权重缺失”）
  replace_background → mask_backend=grabcut，正常出图
  产物：reports/p2_modnet/product_fallback_grabcut.jpg
恢复权重：segment_person → backend=modnet
```

耗时（`portrait_probe.jpg` 300×790，CPU）：首调 217.4 ms（含会话初始化），稳态 202.8 / 205.7 ms；
探活整轮 1.187 s（含会话创建、前后处理与判定）。用户明确不设性能硬门槛，以上只作记录。

## 5. 改动清单（仅 P2 范围）

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `app/core/tools/tool_health_check.py` | 修改 | `probe_onnx_modnet` 改为真实人像语义探活（`_probe_portrait` / `_modnet_blob`），Replace 全零输入 |
| `app/core/tools/adapters/modnet.py` | 修改 | `release()` / `input_shape()`；`_fit` 长宽比 32 对齐；alpha 非有限值/形状/退化（std<0.01）校验并抛 `ToolNotReady` |
| `app/core/sam2_segmenter.py` | 修改 | 分层 `MODNet → SAM 2 → GrabCut → 椭圆`；`modnet_available()` / `release_session()` / `_modnet_alpha()`；`status()` 增加 `tiers` |
| `app/engines/registry.py` | 修改 | `_portrait_mask` 返回三元组；`_background` 透出 `mask_backend` 与后端提示；`replace_background` 版本 `bg-1.1`、描述与回退文案、`_background_ready` 动态 tiers |
| `app/ui/model_center.py` | 修改 | 工具行加入 `modnet`，详情显示“已接入背景替换的人像分割链（MODNet → SAM 2 → GrabCut）” |
| `assets/testset/portrait_probe.jpg` | 新增 | 真实人像探活样本（300×790，46 KB，来自 `assets/demo/target_group.jpg` 裁切） |
| `tests/tools/test_modnet_backend.py` | 新增 | 12 用例：权重锁、动态轴、`_fit` 对齐、退化/NaN 拒绝、GrabCut 跳过、失败回退、三返回值、`mask_backend` 透出、tiers |
| `tools/verification/p2_modnet_check.py` | 新增 | 一键真实验收（安装/IO/对比/产品链路/回退），输出 `reports/p2_modnet/` |
| `tests/tools/test_tool_layer.py` | 修改 | `test_inspect_reports_missing_without_network` 改为临时空 Tools 目录，不再依赖本机是否装过 MODNet |
| `docs/api/前后端接口文档.md` | 修改 | `segment_person` 后端枚举 + `tiers` / `modnet_available` / `release_session` |

未改动（按用户禁止项）：`face_parsing.py`、BiSeNet 链路、SAM 2 实现、`scheduler.py`、`assistant`、视频处理模块、`packaging`。

## 6. 测试与门禁

| 检查 | 结果 |
| --- | --- |
| `python -m unittest tests.tools.test_modnet_backend` | PASS · 12 用例 |
| `python -m unittest tests.tools.test_tool_layer tests.tools.test_modnet_backend` | PASS · 35 用例 |
| `python -m tools.quality_gates.verify_versions` | PASS · 7.0.0.2 |
| `python -m tools.quality_gates.static_check` | PASS · 361 文件 · 错误 0 · 警告 41 |
| `python -m tools.quality_gates.verify_bundled_assets` | PASS · 52/52 |
| `python -m tools.quality_gates.verify_tool_contracts` | PASS · 48/48（1 警告：dist 不存在） |
| `python -m tools.quality_gates.verify_tool_contracts --release` | PASS · 50/50（1 警告） |
| `python -m tools.test_runner --suite unit` | PASS（0 失败）· 53 项：通过 46 / 失败 0 / 错误 0 / 未执行 7（均因可用内存 <2500 MB 跳过真实推理项）· 用例 552 · 439.11 s |
| `python -m tools.quality_gates.verify_reports --strict-tests` | PASS · 事实区块（361 文件 / 53 项 / 46 通过 / 7 未执行 / 552 用例）与两份报告一致 |

## 7. 全量回归结果（真实执行）

```
python -m tools.test_runner --suite unit
  合计 53 项：通过 46 · 失败 0 · 错误 0 · 未执行 7（超时 0） · 用例 552 · 439.11 s
  未执行明细（全部为运行环境内存不足，不是代码失败）：
    selftest_report / selftest_quality / selftest_ai / selftest_audio /
    selftest_model_hotswap / selftest_degradation / selftest_session_lifecycle
    —— “可用内存低于 2500 MB，真实推理测试需在内存充足时执行”
```

与 P1 收口（52 项 / 49 通过 / 3 未执行 / 574 用例）相比：新增 `test_modnet_backend` 12 用例并全通过；
未执行项由 3 增至 7 是本机当前可用内存更低造成的门禁行为，非新增失败；本轮失败数仍为 0。
`verify_reports --strict-tests` 已按真实结果把 `docs/audit/FINAL_AUDIT_REPORT.md` 事实区块同步为 361 / 53 / 46 / 7 / 552。

## 8. 已知限制与后续（不在 P2 范围）

1. 该 Xenova 转换版权重 alpha 近二值（软边 1–3%），发丝层次弱于官方 PyTorch 权重；如需更细发丝，应在 P7 决策是否换权重源（本批次不改）。
2. 主体贴边裁切时邻人会留半透明灰影；建议 UI 侧人像框留 10–15% 边距（本轮不改框逻辑）。
3. SAM 2 本机未安装，未做 SAM 2 对比；代码分支保留。
4. 模型中心离屏截图中文字体仍缺字（P1 已知问题，未在本批次修）。
