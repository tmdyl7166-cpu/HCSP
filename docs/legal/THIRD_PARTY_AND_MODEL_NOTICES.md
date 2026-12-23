# 夜灵 AI Face Studio 第三方组件与模型声明

**版本：3.0 · 2026-12-21 · 适用于 v6.2.3（含 v6.2.2 / v6.2.1 / v6.1.0 / v6.0.x / v5.2.2 口径）**

> v6.2.3 变更：作图 AI 新增 API 接口类型 **YL4API = Alibaba MaaS（蚂蚁数科 antdigital，`https://maas-api.antdigital.com/v1`）**，不新增随包组件、模型权重或第三方代码依赖；仅扩展用户自备密钥的在线服务对接（见 §2.2）。

> v6.1.0 变更：新增可选画质增强能力（MediaPipe Face Landmarker / BiSeNet 人脸解析 / SAM 2 分割 / Real-ESRGAN 超分 / CodeFormer 修复），相关模型权重**不随安装包**，由用户自行放置，许可以各模型官方页面为准；程序缺失时自动降级，不下载。  
> v6.0.0 变更：内嵌 Ollama 已彻底移除，改用 **llama.cpp** 本地推理；新增作图 AI 的 API 接口类型（YL1API / YL2API / YL3API）与本地部署类型（本地 YL 模型 1/2/3）。


## 1. 开源软件组件

本软件基于以下开源项目构建，分别遵循其各自开源协议：

| 组件 | 用途 | 协议 | 来源 |
|------|------|------|------|
| PySide6 | GUI 界面框架 | LGPL | https://www.qt.io |
| OpenCV (opencv-python) | 图像/视频处理 | Apache 2.0 | https://opencv.org |
| NumPy | 数值计算 | BSD | https://numpy.org |
| ONNX Runtime | 模型推理 | MIT | https://onnxruntime.ai |
| imageio-ffmpeg | 音视频编解码 | 各组件对应协议 | https://github.com/imageio/imageio-ffmpeg |
| PyInstaller | 打包工具 | GPL-2.0 (构建工具，不随包) | https://pyinstaller.org |
| OBS VirtualCam (module64.dll) | 虚拟摄像头 | GPL-2.0 | https://github.com/obsproject/obs-studio |
| llama.cpp（可选适配 llama-cpp-python） | 基础分析 AI 本地推理（v6.0.0 起替代 Ollama） | MIT | https://github.com/ggerganov/llama.cpp |

## 2. 内置人脸模型

以下模型随安装包内置，仅供本机离线使用，版权归原始权利人所有，**不得用于商业用途**：

| 模型文件 | 用途 | 授权性质 | 来源 |
|----------|------|---------|------|
| face_detection_yunet_2023mar.onnx | 人脸检测 | OpenCV Zoo 模型许可 | https://github.com/opencv/opencv_zoo |
| arcface_w600k_r50.onnx | 人脸特征提取 | InsightFace 预训练模型（仅限非商业研究） | https://github.com/deepinsight/insightface |
| inswapper_128.onnx | 换脸推理 | InsightFace inswapper（仅限非商业研究） | https://github.com/deepinsight/insightface |
| gfpgan_1.4.onnx | 人脸修复 | GFPGAN（以官方页面为准） | https://github.com/TencentARC/GFPGAN |

## 2.1 按需下载的模型（不随包）

v6.0.0 起以下模型**不随安装包内置**，由程序在用户确认后按需下载，版权归原始权利人所有：

| 模型 | 用途 | 下载时机 | 来源与许可 |
|------|------|---------|-----------|
| Qwen3-VL-2B（GGUF 量化，约 4.5 GB） | 基础分析 AI（需求理解 / 参考图片分析 / 方案生成） | 首次启动自动下载到 `Models/llama/` | Qwen 系列模型，许可以 HuggingFace 模型卡为准 |
| FLUX.2 Klein 4B / FLUX.2 [dev] | 本地 YL 模型 1/2/3 的图片生成组件 | 用户点击「一键下载」并确认配置提示后下载到 `Models/generation/` | Black Forest Labs，许可以官方模型卡为准 |
| Wan 2.2 TI2V-5B / I2V-14B / Animate-14B | 本地 YL 模型 1/2/3 的视频生成组件 | 同上 | Wan-AI，许可以官方模型卡为准 |

API 接口类型（YL1API / YL2API / YL3API / YL4API）不下载任何模型权重，由用户自行向对应服务商申请 API 密钥并承担其服务条款与费用。

### 2.1.1 v6.1.0 可选画质增强模型（不随包、不自动下载）

| 能力 | 模型/依赖 | 放置位置 | 许可提示 |
|---|---|---|---|
| 人脸关键点/姿态 | MediaPipe Face Landmarker（`mediapipe` 可选 pip 依赖） | `Models/mediapipe/face_landmarker.task` | 以 Google MediaPipe 官方许可为准 |
| 人脸解析 | BiSeNet Face Parsing（ONNX） | `Models/face_parsing/bisenet_face_parsing.onnx` | 以 BiSeNet 官方仓库许可为准 |
| 人像分割 | SAM 2（ONNX 导出） | `Models/sam2/sam2_hiera_tiny.onnx` 等 | 以 Meta SAM 2 官方许可为准 |
| 输出超分 | Real-ESRGAN（ONNX 导出） | `Models/upscaler/realesrgan_x2plus.onnx` 等 | 以 Real-ESRGAN 官方许可为准 |
| 人脸修复（可选） | CodeFormer（ONNX） | 通过修复模型管理导入/切换 | 以 CodeFormer 官方许可为准 |

上述模型缺失时，程序使用内置降级实现（五点几何姿态 / 肤色+五点启发式分区 / GrabCut / Lanczos 放大），并在结果与报告中明确标注；不把降级结果冒充 AI 模型输出。


### 2.2 API 接口类型作图 AI（第三方在线服务）

v6.0.1 起，YL1API / YL2API / YL3API 分别对接以下第三方服务（v6.2.3 新增 YL4API），用户须自行注册并遵守其服务条款：

| 界面名称 | 服务商 | 官方 Base URL | 验证接口（v6.0.1；v6.2.3 起含 YL4API） | 文档 |
|---|---|---|---|---|
| YL1API | Vidu | `https://api.vidu.com/ent/v2` | `GET /subjects`（`Authorization: Token`） | https://platform.vidu.com/docs/api-reference/task-management/subjects |
| YL2API | Google Gemini | `https://generativelanguage.googleapis.com/v1beta` | `GET /models`（`x-goog-api-key`） | https://ai.google.dev/api/models |
| YL3API | OpenAI | `https://api.openai.com/v1` | `GET /models`（`Authorization: Bearer`） | https://platform.openai.com/docs/api-reference/models/list |
| YL4API（v6.2.3） | Alibaba MaaS（蚂蚁数科 antdigital） | `https://maas-api.antdigital.com/v1` | `GET /models`（`Authorization: Bearer`，404 回退 `/chat/completions`） | https://maas-api.antdigital.com/v1 |

本软件不内置、不代管上述服务的密钥与额度；密钥仅以 Windows DPAPI 密文保存在用户本机 `Settings/app.json`。

## 3. 商用许可边界

内置模型默认标记 `commercial_allowed: false`，即**不允许商用**。如需商业使用上述任一模型，用户须自行联系对应模型权利人取得商业授权。本软件宿主仅提供许可清单元数据与阻断机制，不替代用户对模型授权的核查。

详见《EULA》第 4 条。

## 4. 构建工具

PyInstaller 仅用于构建安装包，不随最终安装包分发，不构成本软件运行时依赖。

## 5. 责任边界

开发者对第三方组件与模型的合规性作出合理核查，但不保证第三方权利人不会变更其许可条款。用户使用本软件前应自行确认所在地区法律法规及第三方许可条款的合规性。

---

© 2026 夜灵工作室（NightSpirit Studio）。