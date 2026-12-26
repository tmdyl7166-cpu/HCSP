# 内置化与离线交付说明（v6.2.3）

> 适用范围：当前工作区（项目根目录）代码（`APP_VERSION = 6.2.3`）。
> 本文是“除基础分析 AI（Qwen3-VL-2B）与本地生成型大模型（本地 YL 模型 1/2/3）外，所有运行工具与模型随包内置”的**唯一口径**；其他文档与本文冲突时，以本文和 `Models/versions.json` 实际内容为准。
> v6.0.0 变更：Ollama 程序与 Ollama 大模型不再是例外（已彻底移除，也不再需要）；取代它的是 **llama.cpp 基础分析 AI（Qwen3-VL-2B，首次启动自动下载到 `Models/llama/`）**与 **本地生成型大模型（FLUX / Wan，用户一键下载到 `Models/generation/`）**。

## 1. 一句话结论

发布版安装完成后即可离线完成人脸检测、特征提取、换脸、修复、视频音轨合并与虚拟摄像头输出；**不需要用户另外下载模型、ffmpeg、OBS 或 Python，也不需要安装 Ollama**。基础分析 AI（Qwen3-VL-2B）首次启动自动下载，下载失败不影响启动与换脸；作图 AI 的 6 个选项（YL1/YL2/YL3 API 与本地 YL 模型 1/2/3）按需配置/下载。不配置任何 API 密钥、也不下载本地生成模型时，AI 自动工作台仍可用 llama.cpp 基础分析 AI 生成方案（生成步骤需作图 AI 就绪）。

## 2. 交付边界

| 类别 | 是否随包 | 说明 |
|---|:--:|---|
| 人脸检测 / 特征 / 换脸 / 修复模型 | **是** | 8 个文件写入安装目录 `Models/`，约 1.0 GB |
| 静态 ffmpeg | **是** | `imageio-ffmpeg` 自带 `ffmpeg-win-x86_64-v9.0.2.exe`，随主程序打包 |
| OBS 虚拟摄像头 DLL | **是** | `vendor/obs-virtualcam/obs-virtualcam-module64.dll`，首次启动复制到可写目录并注册 |
| Qt / OpenCV / ONNX Runtime / NumPy / pygrabber | **是** | PyInstaller 收集进主程序或 `_internal/` |
| 功能说明书 / 许可清单 / 图标 | **是** | `app/resources/` 随包 |
| 基础分析 AI（Qwen3-VL-2B，`.gguf`） | **否** | v6.0.0 首次启动自动下载到 `Models/llama/`；llama.cpp 本地推理（llama-cpp-python 为可选依赖） |
| 本地 YL 模型 1/2/3（FLUX / Wan 权重） | **否** | 用户在「做图 AI 选择列表 / 设置页 / 模型中心」一键下载到 `Models/generation/`，下载后 SHA256 校验 |
| API 接口类型作图 AI（YL1API / YL2API / YL3API / YL4API） | **否** | 用户显式填 API Key 并激活才联网；密钥 DPAPI 加密保存 |
| Ollama 程序与 Ollama 大模型 | **已移除** | v6.0.0 不再依赖、不再探测、不再拉起；相关文件已删除 |
| v6.1 可选画质增强模型（MediaPipe / BiSeNet / SAM 2 / Real-ESRGAN） | **否** | 用户手动放入 `Models/mediapipe|face_parsing|sam2|upscaler/` 后自动启用；未放置时使用五点几何 / 启发式分区 / GrabCut / Lanczos 降级，程序不下载 |
| CodeFormer 修复模型 | **否** | 通过现有修复模型管理导入/切换；缺失时沿用 GFPGAN/GPEN |
| 用户自选/测试 ONNX | **否** | 通过「导入模型」登记，不进入发布包 |
| 用户素材 / 项目 / 输出 / 日志 | **否** | 仅本地数据目录 |

## 3. 随包资产清单

| 文件（相对 `Models/`） | 用途 | 字节数 | SHA256 |
|---|---|---:|---|
| `face_detection_yunet_2023mar.onnx` | 人脸定位 | 232,589 | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |
| `insightface/arcface_w600k_r50.onnx` | 人脸特征 | 174,388,474 | `f1f79dc3b0b79a69f94799af1fffebff09fbd78fd96a275fd8f0cbbea23270d1` |
| `inswapper_128.onnx` | 换脸推理 | 555,303,150 | `a290273ed497312095dac48cdef20feec9d5208298223dd01288ab202b54bea7` |
| `gfpgan_1.4.onnx` | 人脸修复 | 340,299,087 | `accc4757b26bdb89b32b4d3500d4f79c9dff97c1dd7c7104bf9dcb95e3311385` |
| `inswapper_emap.npy` | 身份映射矩阵 | 1,048,704 | 由 `tools/verify_bundled_assets.py` 现场校验 |
| `opencv_faces/deploy.prototxt` | OpenCV 检测配置 | 28,104 | 同上 |
| `opencv_faces/res10_300x300_ssd_iter_140000.caffemodel` | OpenCV 检测权重 | 10,666,211 | 同上 |
| `versions.json` | 版本 / 体积 / 哈希清单 | — | 由构建前脚本回填并校验 |

模型来源与许可以 `Models/manifest.json`（缺失时回退 `app/resources/licenses/manifest.json`）为准；inswapper / ArcFace / GFPGAN 为**非商业研究用途**，商用前须自行取得授权。

## 4. 运行时保证（代码层）

| 保证 | 实现位置 | 验证方式 |
|---|---|---|
| 运行时模型安装入口不下载 | `app/core/model_install.py`：`RUNTIME_DOWNLOADS = False`；`install_swap` / `install_restore` / `install_detection` 只调用 `verify_bundled_*` | `tools/verify_bundled_assets.py` 检查函数字节码未引用 `download` / `urlopen` |
| 下载只用于开发机构建 | `model_install.download()` 仅被 `tools/fetch_models.py` 调用 | `Select-String` / 预检脚本 |
| ffmpeg 优先随包 | `app/core/audio.py::ffmpeg_exe()` 先取 `imageio_ffmpeg.get_ffmpeg_exe()`，PATH 仅兜底 | 预检脚本要求路径包含 `imageio_ffmpeg` |
| 安装包一定带模型 | `packaging/build_release.py::verify_bundled_assets()` + `stage_models()` | `python packaging/build_release.py --preflight-only` |
| 模型哈希非空且一致 | `Models/versions.json` + `tools/stamp_model_hashes.py --check` | 构建前硬门禁 |
| 界面不再提示“联网下载” | 设置页 / 模型中心 / 错误提示统一改为“检查随包模型；仍缺失请重新运行安装程序修复” | `selftest_ui_new`、`selftest_auto_provider` |

## 5. 常用验证命令

```powershell
# 1) 回填/校验模型哈希（修改模型后必须执行）
& .venv\Scripts\python.exe -m tools.stamp_model_hashes
& .venv\Scripts\python.exe -m tools.stamp_model_hashes --check

# 2) 随包资源与离线策略自检（29 项）
& .venv\Scripts\python.exe -m tools.verify_bundled_assets

# 3) 构建前预检（不清理目录、不构建）
& .venv\Scripts\python.exe packaging\build_release.py --preflight-only

# 4) 界面回归（模型中心 / 设置页文案与布局）
& .venv\Scripts\python.exe -m tools.selftest_auto_provider
& .venv\Scripts\python.exe -m tools.selftest_ui_new
```

## 6. 例外与禁止项

- 禁止在发布版中新增 `urllib` / `requests` 模型下载路径；如需新增随包模型，必须同时更新 `MODEL_BUNDLE_FILES`、`Models/versions.json` 与本清单。
- 禁止把 Ollama 安装包或 `.gguf` / blobs 塞进安装器；Ollama 只作为外部运行时探测。
- 用户自选 ONNX 只能通过「导入模型」进入本机 `Models/`，不得被打进发布包。
- 云端 API 不是随包工具；未配置 Key 时程序必须回退本机模型或规则计划。

## 7. 本次变更记录（2026-12-17）

- `app/core/model_install.py`：删除运行时下载逻辑，新增 `verify_bundled_swap/restore/detection`，旧函数名保留为“只校验”的兼容入口。
- `app/core/audio.py`：ffmpeg 解析顺序改为“随包 imageio-ffmpeg → 系统 PATH”。
- `packaging/build_release.py`：新增 `verify_bundled_assets()` 与 `--preflight-only`；哈希为空/不一致直接停止构建。
- `Tools`：新增 `tools/stamp_model_hashes.py`、`tools/verify_bundled_assets.py`；`tools/fetch_models.py` 明确为开发机构建脚本。
- `Models/versions.json`：4 个 `sha256` 已回填；`tools.verify_bundled_assets` 29/29 PASS。
- UI：设置页/模型中心/错误对话框统一改为“随包模型”口径，移除“一键安装/下载模型”的误导文案。

## 8. 发布前状态（2026-12-20 v6.2.2 / M50）

1. 运行 `tools/selftest_*` 全量回归，确认没有测试仍断言旧的“下载安装”文案。
   - 2026-12-20：`selftest_v621` 16/16、`selftest_v61` 17/17、UI/布局/无滚动与核心回归全部通过；历史脚本差异保留在归档报告中。
2. 按当前发布流程重建安装包。
   - **已完成**：按 v6.2.3 完成干净构建（2026-12-21 01:28:39，1,190,861,984 B / SHA256 `a9143299…`），W3 5/5（文件版本 6.2.3.0）、冻结主程序 `--shot` 通过（38.7 s，1152×626、83,420 B）；`verify_bundled_assets` 29/29、`stamp_model_hashes --check` exit 0；详见 [打包与发布.md](打包与发布.md) §六 / §十一。v6.2.2 包（2026-12-20 23:49:20，1,190,859,254 B / `a5ddb4d0…`）已被取代并备份在 `C:\HCSP_dist_backup_20261221_v622\`。
3. 在干净 Win10/Win11 x64 虚拟机安装，断网验证首次换脸、视频音轨合并、虚拟摄像头。
   - 仍待干净机/外部条件；本机源码级与临时目录/构建载荷冒烟已通过。
4. 校验安装器归档内 `payload/Models/` 恰为 8 个文件，且不含 `ollama` / `.gguf` / `blobs`。
   - **已校验**：W3-4/W3-5 PASS（主程序归档 313 项、安装器归档 969 项，payload/Models 8 文件，无 ollama/.gguf/blobs）。
5. 签名或明确声明未签名；更新 `SHA256.txt` 与发布记录。
   - **已声明未签名**（`发布说明.md`、`代码签名说明.md`）；`dist/SHA256.txt` 为 `a5ddb4d0d329bafdc872075c7cfdfa0c2a14d9bc5b7d232d1310b44873563f9c`（与 `Get-FileHash` 一致）。
6. 打包范围清理：主程序只带 `assets/demo/`；`assets/testset/` 与 `assets/screenshots/` 不随包（2026-12-20 v6.2.1 起）。
