# 可选增强工具资产锁定台账（TOOL_ASSET_LOCK）

> 唯一事实源：`app/core/tools/tool_manifest.py`。
> 本文件只记录**实测证据**与锁定流程，不复制哈希数值（避免两处漂移）。
> 哈希只认本机实测，不采信任何外部转述（用户原稿/第三方 README 中的哈希一律不作为依据）。

## 1. 分类与分发策略

| 类别 | 工具 | 落位 | 分发方式 |
| --- | --- | --- | --- |
| 内嵌（随安装包） | BiSeNet 人脸解析 | `Models/face_parsing/` | 随包，安装器复制，运行时只校验 |
| 运行时补齐（可下载） | MediaPipe `.task`、MODNet、Real-ESRGAN、NAFNet、3DDFA（含 BFM pkl）、CodeFormer | `%LOCALAPPDATA%\HCSP\Tools\<tool>\` | 首启/任务预检后台补齐，不进安装包 |
| 纯算法（无权重） | Laplacian 金字塔融合、DIS 光流、ByteTrack | 代码内置 | 不下载，READY 由探活判定 |
| MediaPipe 运行时组件 | `MediaPipeWorker`（独立 venv + worker.py） | `{app}\MediaPipeWorker` | 随包组件（不含 `.task`） |

授权受限：CodeFormer（NTU S-Lab License 1.0）默认 `BLOCKED_LICENSE`，需用户手动开启
`tools_codeformer_enabled` 后才允许下载；其余工具许可为 Apache-2.0 / MIT / BSD-3-Clause。

## 2. 实测锁定流程（必须联网执行）

```powershell
# 1) 只探测可达性与体积（快）
.\.venv-build\Scripts\python.exe -m tools.model_management.probe_tool_assets

# 2) 真实下载计算 SHA256 并生成回填补丁（慢，CODE 体积大）
.\.venv-build\Scripts\python.exe -m tools.model_management.probe_tool_assets --download --lock

# 3) 把 docs/operations/tool_asset_patch.json 中的 size/sha256 回填到
#    app/core/tools/tool_manifest.py 对应 ToolFile，并把 ToolSpec.asset_state 改为 "locked"

# 4) 严格门禁复核
.\.venv-build\Scripts\python.exe -m tools.quality_gates.verify_tool_contracts --release
```

回填后必须重跑：`verify_bundled_assets`（52 项）、`verify_tool_contracts`、`static_check`、`unit` 套件。

## 3. 2026-12-29 实测记录（HEAD 探测）

| 工具 | 文件 | HTTP | 体积（实测） | 锁定状态 |
| --- | --- | --- | --- | --- |
| mediapipe | face_landmarker.task | 200 | 3.6 MB | 见 probe json |
| codeformer | codeformer.onnx | 200 | 359.5 MB | 见 probe json（授权受限，需手动解锁） |
| modnet | modnet_photographic_portrait_matting.onnx | 200 | 24.7 MB | 见 probe json |
| realesrgan | RealESRGAN_x4plus.onnx | 200 | 63.9 MB | 见 probe json |
| three_ddfa | mb1_120x120.onnx | 200 | 12.6 MB | 见 probe json |
| three_ddfa | bfm_noneck_v3.pkl | 200 | 23.3 MB | 见 probe json |
| three_ddfa | param_mean_std_62d_120x120.pkl | 200 | < 1 MB | 见 probe json |
| three_ddfa | tri.pkl | 200 | 0.9 MB | 见 probe json |
| nafnet | nafnet_sidd_w32.onnx | 200 | 111.7 MB | 见 probe json |
| bisenet（内嵌） | bisenet_face_parsing.onnx | 200 | 53,374,205 B | 已下载 + 探活 READY（19 类、3 路输出） |

原始探测证据：`docs/operations/tool_asset_probe.json`；回填补丁：`docs/operations/tool_asset_patch.json`。

## 4. 状态与探活判据（READY 四关）

1. 文件存在且体积与清单一致；
2. 已锁定 SHA256 时哈希一致（未锁定时状态最多 `candidate`，`--release` 门禁报错）；
3. 可创建 onnxruntime Session / OpenCV 能力可用 / Sidecar ping 成功；
4. 真实冒烟推理通过（见 `app/core/tools/tool_health_check.py` 的十项探针）：

| 探针 | 判据 |
| --- | --- |
| `onnx_bisenet_19cls` | 合成人脸输入激活 ≥5 个解析类 |
| `sidecar_landmarker` | 478 点 + blendshape，Worker ping 版本 |
| `onnx_codeformer_weight` | 两档 `weight` 输入输出差异 > 1e-4（fidelity 生效） |
| `onnx_modnet_alpha` | alpha ∈ [0,1]，非全 0/全 1 |
| `onnx_realesrgan_scale` | 64×64 输入输出等比 4× |
| `onnx_3ddfa_params` | 62 维参数且 BFM npz 存在 |
| `onnx_nafnet_denoise` | 输出尺寸与输入一致且数值变化可测 |
| `opencv_pyramid` | 全 255/全 0 遮罩重建误差 ≤6（0–255） |
| `opencv_dis_flow` | 平移 10 px 后遮罩中心落在 120–130 |
| `bytetrack_association` | 8 帧两目标 ID 稳定不互换 |

## 5. 发布边界

- `packaging/build_release.py` 在生成 `manifests/tool_manifest.json` 时会拒绝：
  - 载荷中出现 `Tools/` 或 `*.part`；
  - 任一可下载工具仍缺 size 或 sha256（`BLOCKED_LICENSE` 且未解锁项同样按未锁定处理）。
- 安装包 [Files] 只复制 `HCSP.exe`（夜灵 AI Studio）、`_internal`、`Models`（含 `face_parsing`）、`MediaPipeWorker`、`manifests`。

## 6. MediaPipeWorker 组件（P1 落地，2026-12-29）

| 项目 | 事实 |
|---|---|
| 源码 | `tools/mediapipe_worker/worker.py`（本进程不导入项目模块，可独立启动） |
| 构建 | `python tools/mediapipe_worker/build.py`（独立 venv `Cache/mediapipe_build/venv` + PyInstaller onedir） |
| 依赖 | `tools/mediapipe_worker/requirements-worker.txt`（mediapipe 0.10.21 / numpy 1.26.4 / protobuf 4.25.3 / jax 0.4.30 / Pillow 11.1.0） |
| 产物 | 项目根 `MediaPipeWorker/`：`MediaPipeWorker.exe` + `_internal/` + `probe_face.jpg`（375.2 MB，`gitignore` 忽略，发布时由构建重新生成） |
| 启动约定 | 客户端优先 `MediaPipeWorker.exe --model <Tools\mediapipe\face_landmarker.task>`，其次目录内 `python.exe`/`.venv`；可用 `HCSP_MEDIAPIPE_WORKER` 覆盖目录 |
| 探活 | 用 `probe_face.jpg`（真实人脸 64,228 B）做检测，要求 478 点 + 52 项 blendshape；合成色块检不出，不能当探活图 |
| 发布 | `installer.iss` 随包复制（`skipifdoesntexist`）；`.task` 仍为运行时下载（首启补齐），`--release` 门禁已校验组件目录存在 |

## 7. MODNet 人像分割权重（P2 落地，2026-12-29）

| 项目 | 事实 |
|---|---|
| 工具 ID | `modnet`（`batch="p2"`，`asset_state="locked"`，`license_commercial="ok"`，**无授权门禁**） |
| 许可 | 模型卡 `Xenova/modnet` 声明 `license: apache-2.0`（MODNet 官方 MIT/Apache-2.0 血统；转换版来源单列） |
| 锁定资产 | `modnet_photographic_portrait_matting.onnx` · 25,888,640 B · SHA256 `07c308cf…84df9`（真实下载实测，非文档抄写） |
| 落位 | `%LOCALAPPDATA%\HCSP\Tools\modnet\`（运行时补齐，不随包；下载临时区 `%LOCALAPPDATA%\HCSP\Cache\downloads\modnet\`） |
| 真实 IO | 输入 `input: float32 [batch_size,3,height,width]`（**动态轴**）；输出 `output: [batch_size,1,height,width]`；alpha 值域 0–1 |
| 输入对齐 | 长边上限 1024、保持长宽比、32 对齐（`_fit`）；把 300×790 竖幅硬压 512×512 会把发丝糊成块 |
| 探活 | `probe_onnx_modnet` 用真实人像 `assets/testset/portrait_probe.jpg`（300×790，46 KB）跑语义检查：std≥0.02、均值 0.03–0.93、前景>5%、背景>2%、中间透明度≥0.2%；实测 `800×320 / 前景 68% / 背景 31% / 软边偏硬 1.0% / std 0.46 / 1.187s` → READY |
| 输出特性 | 该 Xenova 转换版 alpha 接近二值（约 68% 全前景、31% 全背景、1% 中间值）；探针按此校正，不把“软边少”误判为失败，文案明写“软边偏硬” |
| 接入 | `sam2_segmenter.segment_person` 顶层（`auto`/`modnet`）；失败/缺权重回退 SAM 2 → GrabCut → 椭圆，`note` 带原因；`registry._background` 结果透出 `mask_backend` |
| 验收证据 | `tools/verification/p2_modnet_check.py` → `reports/p2_modnet/report.json` + 5 组并排图；`docs/operations/P2_MODNET_EVIDENCE.md` |
| 已知限制 | 主体紧贴裁切边界时，画面边缘的相邻人物会以半透明灰影残留（MODNet 无法判定归属），建议人像框留边；发丝细节逊于官方 PyTorch 权重 |

## 8. Real-ESRGAN 超分权重（P3-A 落地，2026-12-30）

| 项目 | 事实 |
|---|---|
| 工具 ID | `realesrgan`（`asset_state="locked"`，`license_commercial="ok"`，**无授权门禁**） |
| 许可 | `BSD-3-Clause`（Real-ESRGAN 官方 BSD-3-Clause 血统；ONNX 转换版来源单列） |
| 锁定资产 | `upscaler/RealESRGAN_x4plus.onnx` · 67,051,650 B · SHA256 `4851ec156207d271f5328605d0582eeb851e656227da8aca093ced9e60789291`（真实下载实测） |
| 落位 | `%LOCALAPPDATA%\HCSP\Tools\upscaler\RealESRGAN_x4plus.onnx`（运行时补齐，不随包） |
| 真实 IO | 输入 `input: float32 ['batch',3,'height','width']`（**动态**）；输出 `output: ['batch',3,'height_x4','width_x4']`（固定 4×） |
| 接入 | `app/core/upscaler.py` 优先工具权重（`source="tool"`）→ 4× 推理后按请求倍率 Lanczos 二次缩放；旧 `Models/upscaler/*.onnx` 保留兼容 |
| 分块 | `upscale(tile, overlap)` 参数化，重叠区按累计权重平均；实测 tile=128/overlap=32 与整块单跑接缝处平均差 0.34、块内 0.39（无可见接缝） |
| 探活 | `probe_onnx_realesrgan`：真实人像 128×128 → 512×512，要求非纯色、细节 Laplacian 方差 ≥ Lanczos 1.10×、回缩 PSNR ≥15 dB；实测细节 613 vs Lanczos 52、PSNR 38.9 dB → READY |
| 回退 | 权重缺失/会话失败 → Lanczos 高质量放大，`backend="lanczos", ai=False, fallback=True`，`note` 明写“非 AI 超分” |
| 真实性能 | CPU（本机）：256×256→1024×1024 约 23.4 s；64×64→256 约 1.1 s；产品入口 150×150×2 约 5.3 s；进程私有内存 975 MB |
| 画质 | 与真值 PSNR 33.14 dB（Lanczos 37.68 dB，GAN 类锐化牺牲插值保真度，属模型特性）；细节方差 3619 vs Lanczos 714（5.1×）；身份余弦 0.90+ |
| 验收证据 | `tools/verification/p3_realesrgan_check.py` → `reports/p3_realesrgan/report.json` + `summary.md` + `compare_gt_lanczos_esrgan.jpg` / `compare_face_zoom.jpg` / `product_upscale_x2.jpg`（15/15 PASS） |

## 9. NAFNet 降噪权重（P3-B 落地，2026-12-30）

| 项目 | 事实 |
|---|---|
| 工具 ID | `nafnet`（`asset_state="locked"`，`license_commercial="ok"`，**无授权门禁**） |
| 许可 | `MIT（NAFNet 官方），转换版来源单列` |
| 锁定资产 | `nafnet/nafnet_sidd_w32.onnx` · 117,085,438 B · SHA256 `092dc37894ee36f3ceef1359f73b0e566a24c9194138458cfd92b56d8f74647a`（真实下载实测） |
| 落位 | `%LOCALAPPDATA%\HCSP\Tools\nafnet\nafnet_sidd_w32.onnx`（运行时补齐，不随包） |
| 真实 IO | 输入 `input: float32 [1,3,'h','w']`（batch 固定 1、HW 动态）；输出同尺寸、同通道 |
| 接入 | `registry._restore` 在 `detect` 前做整图降噪（`restore_nafnet` 开关 + `restore_nafnet_strength`），结果新增 `denoise` 字段并在 `note` 标注；GFPGAN/CodeFormer 逐脸修复能力不变 |
| 强度混合 | 整强度会抹平纹理与身份特征（细节能量 44%、身份余弦 0.565），默认 **0.5 混合**（PSNR +4.99 dB、结构相关性 0.798→0.898） |
| 分块/对齐 | `_pad` 按 32 对齐（4 级下采样），>512 图整图失败时按 512/32 重叠分块 |
| 探活 | `probe_onnx_nafnet`：真实人像 σ25 噪声 → 高通 std 必须降至 ≤0.60×、PSNR 提升 ≥3 dB、细节不低于干净图 25%、输出非平坦；实测 16.7→5.8、20.4→28.5 dB、细节 56% → READY |
| 回退 | 关闭开关/强度 0/权重缺失/推理失败 → 保留原图不降噪，`denoise.backend="none"` 且 `reason` 写明原因，修复链照常执行 |
| 真实性能 | CPU：256×256 混合 0.5 约 2.3 s（首调 5.2 s 含会话）、全强度约 1.0 s；完整修复（NAFNet+GFPGAN）约 14 s/脸 |
| 已知限制 | 全强度输出还有可见偏色（面部放大图最右一格），故默认混合；SIDD 去噪模型**不支持去模糊**：9×9 均匀模糊后锐度 251→163（-35%），模糊恢复仍由 GFPGAN/USM 承担；混合后仍有残余噪声（高频 8.9 vs 干净 5.3） |
| 验收证据 | `tools/verification/p3_nafnet_check.py` → `reports/p3_nafnet/report.json` + `summary.md` + `compare_clean_noisy_denoise.jpg` / `compare_face_zoom.jpg` / `product_restore_on.jpg` / `product_restore_off.jpg`（21/21 PASS） |

## 10. Laplacian 金字塔融合（P4-A 落地，2026-12-30）

| 项目 | 事实 |
|---|---|
| 工具 ID | `pyramid_blender`（纯 OpenCV 算法，`files=()`、`auto_install=False`、`asset_state` 无权重条目、**无授权门禁**） |
| 许可 | `OpenCV/NumPy 现有依赖`（不额外分发第三方权重） |
| 落位 | 无资产；运行时用 `cv2.pyrDown/pyrUp`，能力判定 `available()` |
| 接入 | `app/core/swap.py::_paste_back` 唯一主贴回入口；判定见 `_pyramid_plan`：`pyramid_blend=off\|on\|auto`（**默认 off**，OP-0058）+ ROI 上限 `pyramid_blend_max_roi=384` + `pyramid_blend_levels=4` |
| 透出 | `SwapEngine.last_swap_info["pyramid"]` = `{backend: tool|single|fallback, levels, roi, reason, ms}` |
| 回退 | 开关 off / ROI 超限 / `available()` False / 适配器抛错 → 原单尺度羽化贴回，输出与关闭态**逐像素一致**（真实注入 RuntimeError 验证过） |
| 真实性能 | CPU：ROI 166×166 单次 1.76 ms；ROI 285×311 单次 20.7 ms（贴回阶段总耗时由 BiSeNet 解析主导，不可作对比） |
| 画质（真实换脸 A/B） | `seam_index` 1.69→1.65（降 0.04，低于阈值）、`color_step` 0.014→0.016、`edge_stop` 0.436→0.570、细节拉普拉斯 204.7→196.7 → **无可测量的整体改善**，不宣称画质提升 |
| 已知限制 | 差异集中在人脸轮廓环带（>4 灰度仅 0.18% 像素）；ROI 放大到 285×311 仍无层次性改善；默认值已按实测改为 `off`（2026-12-30 用户决定，OP-0058）；`on` 手动启用、`auto` 兼容模式均保留 |
| 验收证据 | `tools/verification/p4_pyramid_check.py` → `reports/p4_pyramid/`（report.json 20/20 PASS、compare_single_vs_pyramid.jpg、diff_heatmap.jpg）+ `docs/operations/P4_PYRAMID_EVIDENCE.md` |


## 11. DIS 光流遮罩传播（P4-B 落地，2026-12-30）

| 项目 | 事实 |
|---|---|
| 工具 ID | `dis_flow`（纯 OpenCV 算法，`files=()`、`auto_install=False`、无权重、**无授权门禁**） |
| 许可 | `OpenCV/NumPy 现有依赖`（不额外分发第三方权重） |
| 落位 | 无资产；`app/core/tools/adapters/dis_flow.py` 新增常驻 `MaskPropagator`（DIS + 网格缓存 + 累积流合成） |
| 接入 | `app/core/parsing_mask_cache.py` 按线程维护轨迹遮罩缓存；`swap._paste_back` 在 `use_parsing` 分支先查缓存、未命中再真实解析；`_swap_one/_swap_impl` 透传轨迹键与人脸框 |
| 设置 | `parsing_mask_reuse=on|off`（默认 on）、`parsing_mask_reuse_frames=3`、`parsing_mask_reuse_iou=0.90` |
| 透出 | `SwapEngine.last_swap_info["parsing_cache"]` = `{reuse, parse, dis_ms}`；逐脸 `parsing` 增加 `cache/age/iou/dis_ms` |
| 失效条件 | 开关 off / 缺轨迹键 / 裁切尺寸变化 / 人脸框 IoU < 0.90 / 复用满 3 帧 / 帧序变化 / DIS 不可用 / 传播失败 / 异常 |
| 尺寸映射 | 只在 `size×size` 对齐裁切上做光流（整帧 DIS 1600×900 实测 766.6 ms 不可用）；尺寸不一致返回 None 并重解析，不缩放硬套 |
| 线程安全 | 缓存、DIS 实例、统计量全在 `threading.local`；视频线程与实时线程互不共享；视频任务/实时启动各自 `reset()` |
| 真实性能（CPU，512 裁切） | DIS 单步 40.8–157.9 ms；BiSeNet 解析单次 240.5–763.5 ms → 3 帧复用后解析次数 −66.7%、解析累计 3135→1168 ms |
| 遮罩保真（真实 BiSeNet 真值对照） | 最小 IoU 0.9483 / 平均 0.9663；保护面积占比偏差 0.0003（关键帧累积流合成，避免链式漂移 0.887→0.948） |
| 画质（真实换脸 A/B） | seam 1.51→1.50、color_step 0.048→0.048、edge_stop 0.646→0.641、细节 112.2→111.2；全帧 >4 灰度占比 ≤0.017% → **画质无感**，仅宣称解析开销下降 |
| 回退 | 关闭复用/框突移/DIS 不可用/光流抛错 四类均逐像素回到关闭态；原有 BiSeNet→启发式解析链、SAM2/GrabCut、金字塔、GFPGAN/CodeFormer 均未改动 |
| 已知限制 | 遮罩“语义变化”（撩头发、戴/摘眼镜）在最多 3 帧内沿用旧遮罩；大角度转头 IoU 跌破门禁即回逐帧解析；本阶段不宣称整段视频更快（换脸推理占主导） |
| 验收证据 | `tools/verification/p4_dis_flow_check.py` → `reports/p4_dis_flow/`（17/17 PASS、compare_parse_vs_reuse.jpg、mask_truth_vs_propagated.jpg、diff_heatmap.jpg）+ `docs/operations/P4_DIS_FLOW_EVIDENCE.md` |

## 12. ByteTrack 稳定 track_id（P5 落地，2026-12-30）

| 项目 | 事实 |
|---|---|
| 工具 ID | `bytetrack`（纯 NumPy + `cv2.KalmanFilter(8,4)`；`files=()`、`auto_install=False`、无权重、无需授权门禁） |
| 许可 | `MIT`（算法参考 FoundationVision/ByteTrack，本仓库只做轻量实现，不分发第三方权重） |
| 落位 | 无资产；`app/core/tools/adapters/bytetrack.py` 新增 `available()` + selftest 三段（ID 稳定 / 遮挡 2 帧重现保号 / 超 buffer 换号） |
| 接入 | `app/core/faces.py::TrackedDetector` 新增 `stable_ids` 参数、`_id_backend()`、`_track_ids()`；`_full` 先分配稳定 ID 再建 `TrackedFace`；`reset()` 丢弃关联轨迹 |
| 设置 | `bytetrack_enabled`（默认 **True**，P0 已有键，P5 首次真正生效）；`off` = 退回 enumerate 下标（与 P5 之前逐项一致） |
| 生效链路 | 视频换脸（`assistant._process_segments`，默认开）；实时预览显式 `stable_ids=False`（ID 由 `TrackingStateMachine` 编号，避免每帧无用关联） |
| 透出 | `TrackedDetector.stats` 新增 `bt_frames` / `bt_ms` / `bt_fallback` / `bt_ids` |
| 真实结果（1600×900 五人合影） | 关闭 ID 变化 **10** → 开启 **0**；F3/F4 遮挡后剩余 3 张脸 ID 保持 1/2/4；重现后 x=1307、1061 两张脸回到原号；同帧无重复 ID |
| 性能 | 关联 **0.7–0.9 ms/帧**（8 帧均值）；单帧总耗时由检测器主导（≈200–500 ms/帧），不宣称提速 |
| 回退 | 开关 off / `available()=False` / `update` 抛错 / `reset` / 实时 `stable_ids=False` 五类均验证；抛错时检测框与关键点逐项一致 |
| 已知限制 | 遮挡 > `buffer=30` 帧后重现换新 ID（语义正确）；镜头大幅跳变 IoU < 0.25 换新 ID；侧脸框缩短可能换号；未接外观 ReID |
## 13. 3DDFA_V2 三维姿态与 BFM 系数（P6 落地，2026-12-30）

| 项目 | 事实 |
|---|---|
| 工具 ID | `three_ddfa`（`files=4`、`auto_install=True`、`batch=5`、`probe=onnx_3ddfa_params`、`asset_state=locked`） |
| 许可（代码） | `MIT`（cleardusk/3DDFA_V2：ONNX 权重 `mb1_120x120.onnx` 与注册/推理代码） |
| 许可（BFM 数据，单独记录） | `bfm_noneck_v3.pkl` / `param_mean_std_62d_120x120.pkl` / `tri.pkl` 属于 **Basel Face Model 派生数据**（3DDFA_V2 论文配套的可变形模型），**不是 MIT 覆盖范围**：学术/研究可用，商业用途需自行取得 BFM 授权。本仓库只做**本地安装**（`%LOCALAPPDATA%\HCSP\Tools\3ddfa\`），**不随包分发、不进 Git**，安装器按清单直连下载并在安装后只保留转换产物 |
| 锁定资产（实测 HEAD 200 + 字节数一致） | `3ddfa/mb1_120x120.onnx` 13,184,521 B `1c0a8acd50db28987773324a9b2b816361468e3aa13cb6b212c911b889e08c3e`；`3ddfa/bfm_noneck_v3.pkl` 24,393,598 B `89ac96480eddc331120f2c8401737c55a5fcc97b10f8a64574e63976c3d246ca`；`3ddfa/param_mean_std_62d_120x120.pkl` 713 B `090d7150f77cb66c29ddae21e4508fbde59123dcd1dea7facc24a7ed06d1c795`；`3ddfa/tri.pkl` 913,040 B `0562a594d8369f7d1c86306522ff76fd3a2c81cf90ba9443893c1191ad0abbb8` |
| 反序列化策略 | 运行期只加载 `bfm_noneck_v3.npz` / `param_mean_std_62d_120x120.npz` / `tri.npz`（安装期 `pkl_to_npz` 用 `_SafeUnpickler` 白名单转换）；原始 pkl 留在 `Cache/downloads/three_ddfa/` 不入库 |
| BFM 真实键语义 | `u (115095,1)`=平均形状；`w_shp (115095,40)`=形状基；`w_exp (115095,10)`=表情基；`tri (3,76073)`；`keypoints (204,)`。115095 = 38365×3 → **38365 顶点**；旧代码按 `meanshape/shapedirs/expdirs` 取名直接失败（P6 缺陷 D3 修好） |
| 接入 | `app/core/tools/adapters/three_ddfa.py`（`crop_face / predict_params / param_stats / vertices / pose_angles / selftest`）；`app/ai/assistant.py::_pose3d`（真实推理，异常吞掉返回 None）；`app/core/scheduler.py` 侧脸判定在有三维姿态时改用 `yaw3d`，`params["pose_source"]=3ddfa` |
| 设置 | 无新增开关（工具就绪即生效；`three_ddfa` 未 READY 或推理失败 → 自动回 2D 口径） |
| 真实推理口径 | `(rgb-127.5)/128` → ONNX 62 维 → `raw*std+mean` 还原物理参数（前 12 位姿 / 40 形状 / 10 表情）；`R` 为**带尺度**的旋转（列范数一致），Euler 用 ZYX 分解，对均匀缩放不敏感 |
| 真实性能 | CPU 单脸推理 **4.3–38.8 ms**（均值约 8–21 ms，随机器负载波动）；`_prepare_schedule` 含检测与区域分析合计 **0.9–2.4 s** |
| 回退 | 未安装/未 READY、权重缺失、推理抛错、无脸输入四类均回退 2D（`|yaw|>12° 或 pose_score>0.25` 逐条不变），换脸输出**逐像素一致** |
| 已知限制 | 本阶段不做视频逐帧 3DDFA（视频仍用 `side_ratio*45` 代理）；`vertices()` 只作验收证据，未进渲染链；侧脸样本 `side_face.jpg` 实际只偏转约 6°，偏航语义用“镜像反号 + 圆柱投影扫描”验证；`occlusion.jpg` 上 pitch 略高（15.7°）属素材本身仰角 |
| 验收证据 | `tools/verification/p6_3ddfa_check.py` → `reports/p6_3ddfa/`（`report.json`、`pose_mesh_samples.jpg`、`flip_symmetry.jpg`、`synthetic_yaw_sweep.jpg`、`swap_on_off_diff.jpg`）+ `docs/operations/P6_3DDFA_EVIDENCE.md` |

