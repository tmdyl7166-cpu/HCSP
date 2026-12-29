# P1 实测证据：MediaPipe Sidecar 接通 + CodeFormer 真实修复

日期：2026-12-29　环境：Windows 10.0.19045 · CPU only · Python 3.12.10（主环境 `.venv-build`）
口径：**只有真实子进程、真实 `.onnx`/`.task` 权重、真实图片跑出来的数字才算通过**；
单元测试与 Stub 换算只证明接口契约，不替代本节结论。

## 1. 隔离构建（不污染主程序）

| 项目 | 事实 |
|---|---|
| 构建 venv | `Cache/mediapipe_build/venv`（Python 3.12.10，由 `.venv-build` 同源解释器创建） |
| 安装结果 | mediapipe 0.10.21 · numpy 1.26.4 · protobuf 4.25.3 · jax 0.4.30 · jaxlib 0.4.30 · Pillow 11.1.0 · opencv-contrib-python 4.11.0.86 |
| 主环境 | 未安装 mediapipe；OpenCV 4.14 / NumPy 2.5.5 / onnxruntime 1.32 完全未改动 |
| 打包 | PyInstaller 6.16.0 onedir → `MediaPipeWorker/MediaPipeWorker.exe`（含 `_internal/`，目标机无需 Python） |
| 产物体积 | 375.2 MB（含 mediapipe 全部计算图与 opencv；体积问题见“未解决/风险”） |
| 构建脚本 | `tools/mediapipe_worker/build.py`（`--skip-install` / `--skip-publish`） |

## 2. Worker 独立自检（Windows CPU）

```
MediaPipeWorker.exe --model face_landmarker.task --selftest
{"version": "mp0.10.21", "faces": 1, "landmarks": 478, "blendshapes": 52, "ms": 35.74}
```

模型 `%LOCALAPPDATA%\HCSP\Tools\mediapipe\face_landmarker.task` 实测 3,758,596 B，
SHA256 `64184e22…0bc9ff` 与 manifest 锁定值一致。

> 关键修正：原探活用“零黑底+椭圆”合成脸，MediaPipe 检不出（faces=0）。改为随 Worker
> 分发真实人脸 `probe_face.jpg`（64,228 B，来自 `assets/testset/frontal.jpg`）后稳定检出。

## 3. 主程序 ↔ Worker IPC（9 项全 PASS）

脚本 `tools/mediapipe_worker/verify_sidecar.py`（可重复执行，开发期名为 `.tmp/p1_mediapipe_ipc.py`，已固化并入仓库）。逐项结果：

| 场景 | 结果 |
|---|---|
| 安装（哈希校验 → 探活） | READY：`Worker vmp0.10.21 点位 478 · blendshape 52 · 37.35ms` |
| `sidecar.selftest()` | PASS · 38.99ms |
| `landmarker.status()` | `backend=mediapipe-sidecar` · 478 点 |
| `landmarker.analyze(frontal.jpg)` | 478 点 · 3D=True · pose yaw −4.6° / pitch −13.6° / roll −3.0° · `blendshape_source=mediapipe` |
| 进程崩溃恢复 | 杀掉 pid=7472 后下一次调用自动重启，仍 478 点 |
| 响应超时 | 读超时压到 0.02 s 触发 `Worker 响应超时（>0.02s），已终止进程`（进程被清理，不僵死） |
| 组件目录缺失 | `backend=geometry` + 明确原因，主链路不抛错 |
| 五点回退 | 传 5 点几何 → `landmark_count=5`、`pose=正面` |
| 正常关闭 | `shutdown()` 后 Worker 进程退出 |

## 4. CodeFormer：授权门禁 → 真实推理 → 接入修复族

| 步骤 | 实测结果 |
|---|---|
| 未解锁安装 | BLOCKED_LICENSE：`权重授权受限（NTU S-Lab License 1.0）` |
| 解锁后下载 | 376,951,650 B（SHA256 `21710e7a…` 与锁定值一致），下载 34.1 s |
| 探活（两档 fidelity 真实推理） | READY：`weight 生效（两档平均差异 0.1183）`，探活 23.9 s |
| 修复族登记 | `gfpgan/codeformer_onnx`，`family=codeformer`，路径 `Tools/codeformer/codeformer.onnx`，`current=False`（不抢用户当前选择） |
| 调度识别 | `assistant._restore_version_for("codeformer") → codeformer_onnx` |
| 端到端换脸+修复 | `faces=1 status=restored`，修复耗时 54.35 s（CPU），清晰度指标 76.54 → 57.65，全图平均像素差 3.63 |

**真实缺陷修复**：探针原本给 `weight` 喂 `float32`，CodeFormer ONNX 声明的是 `double`，
实测报 `INVALID_ARGUMENT: Unexpected input data type`。改为按模型声明取 dtype（现为 float64）。

> 观察（未判失败）：CPU 上 CodeFormer（fidelity 0.7）修复后 ROI 拉普拉斯方差下降
> （76.54→57.65），即纹理更平滑。这符合“结构修复优先、细节锐度次之”的模型特性，
> 但说明它在当前素材上并不提升锐度；P3/P8 做 A/B 画质对比时需要单独统计。

## 5. 界面（模型中心 → 图像模型页）

离屏构造 + 真实渲染截图 `reports/p1_model_center_tools.png`：

- 三行：BiSeNet（随包内置）/ MediaPipe（已就绪）/ CodeFormer（已就绪，已接入修复模型族）；
- CodeFormer 带“允许下载”勾选，默认未勾选，绑定 `tools_codeformer_enabled`；
- 真实点击 MediaPipe 的“重新校验”→ `ensure()` 返回 `READY：已就绪`。

> 限制：离屏平台缺中文字体，截图内中文显示为方块（结构正确，文字不可读）。
> 未做人工目视截图，P8 真机验收时补 GUI 目视证据。

## 6. 门禁（P1 收口）

| 命令 | 结果 |
|---|---|
| `verify_bundled_assets` | 52/52 PASS |
| `verify_tool_contracts`（dev） | 48/48 PASS（1 警告：dist 不存在） |
| `verify_tool_contracts --release` | **50/50 PASS**（MediaPipeWorker 组件已存在） |
| `static_check` | 359 文件 · 错误 0 · 警告 41（新增 4 文件 0 新增警告；`dist/_internal` 已排除） |
| `verify_versions` / `verify_reports` | PASS |
| `unittest tests.tools.test_mediapipe_sidecar` | 8/8 |
| `unittest tests.tools.test_tool_layer` | 23/23 |

## 7. 未解决 / 风险（如实保留）

1. **体积**：Worker 375.2 MB，若随安装包会让“轻量单 EXE”目标失效。P7 需决定：
   （a）作为可选组件首次启动下载；（b）裁剪 mediapipe 只保留 face_landmarker 计算图。
   本阶段只保证功能与真实运行，未做体积优化。
2. **中文字体缺失的离屏截图**：见 §5。
3. **CodeFormer 锐度**：见 §4 观察。
4. `Tools/codeformer/codeformer.onnx` 属受限授权，当前设置项已恢复为 False（默认不启用）。
