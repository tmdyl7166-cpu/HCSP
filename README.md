# 夜灵 AI Face Studio

**Windows 本地 AI 视频 / 图像换脸与修复工作台。** 选择素材、写一句需求，程序完成素材分析、方案规划、换脸与画质修复、质量检查、定向返工和报告输出；全程中文界面，普通用户无需接触命令行或 Python。

- 产品版本：**v6.3.1**（源码版本 6.3.1 / 文件版本 6.3.1.0；v6.3.1 = 核心稳定性与 AI 工作台升级：实时人脸跟踪恢复增强（参考帧身份再确认、运动预测、低置信度策略、结构化失败原因）、视频镜头级状态/质量/独立返工/断点校验/音画一致性、统一任务管理界面（暂停/恢复/优先级/耗时/历史）、AI 工作台多素材多镜头流程（`app/ai/workbench.py`）、安全与数据完整性加固、测试分级与报告一致性门禁；v6.3.0 的架构与可靠性升级（跟踪状态机、视频分段续跑、质量闭环、统一模型服务、统一任务状态、生成式边界、多镜头任务）全部保留；安装包需按 `docs/打包与发布.md` 重新构建）
- 运行平台：Windows 10 / 11 x64（不支持 ARM64、32 位、Windows 7/8）
- 当前安装包：`dist/夜灵 AI Face Studio 安装程序.exe`（**注意**：下列构建信息属于上一个构建 v6.2.5；v6.3.1 源码已升级，安装包尚未在本环境重建，重建前请勿把旧安装包当作 v6.3.1 交付）
  - 构建时间：2026-12-21 06:01:55（onefile，v6.2.5 干净构建，约 8m38s）；已通过构建前版本一致性门禁（6.2.5 / 6.2.5.0）、随包资源预检（`verify_bundled_assets` **43/43**，含 6 个导航 SVG、`PySide6.QtSvg` 与打包收集检查）与 `_verify_w3_release.py` **5/5**（文件版本 6.2.5.0、主程序归档 321 项含 `Qt6Svg` 与 6 个导航 SVG）
  - 体积：**1,190,952,553 字节（1135.8 MB）**
  - SHA256：`b716da7aa267191e9346993bd044c15c417af20f9179d108f5fc59b0806556f9`（与 `dist/SHA256.txt` 一致）
  - 自检：`selftest_v625.py` **40/40**（新增：拖拽上传 / 滑动对比 / SVG 图标 / 设置页签 / 授权窗 / 安装器文案）；`verify_bundled_assets.py` **43/43**；`_verify_w3_release.py` **5/5**；冻结主程序 `--shot` exit 0（12.1 s、800×736、19,463 B）；`selftest_ui_new.py` 72/72；`selftest_no_scroll.py` 142/142；`selftest_layout_fit.py` 181/181；`selftest_ui_layout_v2.py` 57/57；`_verify_v600.py` **80/80**；`selftest_v623.py` 24/24；`selftest_api_activation.py` 31/31；`selftest_v621.py` 16/16；`selftest_v61.py` 17/17；`selftest_cancel.py` 10/10；`selftest_serial_queue.py` 通过；`selftest_degradation.py` 12/12；`selftest_realtime_tracking.py` 12/12；`selftest_gfpgan_gate.py` 4/4；`selftest_identity.py` 7/7；`selftest_ai_page.py` **19/19**；`_verify_ar_manual.py` **11/11**；`_verify_ai_workbench.py` **16/16**；`_verify_v601.py` 24/29（5 项既有断言漂移）
- 开发者：**夜灵** · Telegram：<https://t.me/lygg666>

> 内置功能说明书：程序顶部「功能说明书」按钮、安装器授权页、启动授权窗口三处均可打开 [app/resources/功能说明书.html](app/resources/功能说明书.html)。

## 一、核心能力

| 能力 | 说明 |
| --- | --- |
| AI 自动合成工作台 | v6.0.0 起 5 个窗口：参考照片添加识别 → 文字描述输入 → 做图 AI 选择列表 → 生成方案反馈 → 最终效果窗口；理解需求 → 分析素材 → 可读方案 → 用户确认（确认并生成）→ 单任务队列执行 → 完整性检查 |
| 照片 / 视频换脸 | 本机 ONNX 推理；多人合影/视频默认替换全部人脸（v6.0.0 起 AI 工作台不再提供人物勾选） |
| 画质修复 | 随包 GFPGAN 补细节；失败自动降级 USM，不拖垮整条任务；v6.1 起修复强度默认值不再静默失效，并按清晰度条件触发 |
| 质量增强（v6.1） | 人脸解析遮罩保护头发/眼镜、LAB 颜色与光照匹配（阴影协调）、MediaPipe 关键点/姿态（缺失回退五点几何）、多维质量评分（8 维 + A/B/C/D + 建议） |
| 智能调度（v6.1） | 按输入素材条件决定是否调用解析/光照/修复/超分/SAM 2；实时只启用轻量模块；每个模块都有明确降级路径 |
| 超分与分割（v6.1） | Real-ESRGAN 与 SAM 2 模型放入即启用；缺失时分别回退 Lanczos（标注非 AI）与 GrabCut，不阻塞主流程 |
| 质量门禁与返工 | 身份、清晰度、边缘、时序、表情、遮挡；视频按 10–20 帧微片定向返工，最多 2 轮 |
| 断点续跑 | 进程中断后按可解码帧区间续跑，不整段重来 |
| 音轨保留 | 随包静态 ffmpeg；原片有声则合并（libx264 分片 + 无损拼接），无声则保持无声 |
| 实时换脸 + 虚拟摄像头 | 内置 OBS DirectShow 滤镜 + 自研共享内存写入，设备名 `OBS Virtual Camera`，**无需安装 OBS** |
| 基础分析 AI | llama.cpp 本地推理 + Qwen3-VL-2B（首次启动自动安装到 `Models/llama/`，不上传素材）；Ollama 已彻底移除 |
| 作图 AI 选择列表 | 7 个选项分 2 类：API 接口类型 **YL1API(vidu) / YL2API(gemini) / YL3API(GPT) / YL4API(Alibaba MaaS · antdigital)**（密钥激活，DPAPI 加密；密钥必须与所点「激活」的接口类型匹配，失败提示给出 4 类型对照）与本地部署类型 **本地 YL 模型 1/2/3**（FLUX.2 + Wan 2.2 组合，配置提示 + 一键下载 + SHA256 校验） |
| AR 自动合成 | v6.0.0 起 3 个窗口：身份源照片 + 目标图片/视频 → 自动识别人物 → **v6.0.1 点「确认合成」后**合成全部人脸 → 默认优化增强；界面不再有识别按钮 / 人物勾选 / AI 优化勾选 / 手动合成按钮 |
| 内置功能说明书 | 单文件离线 HTML，三处入口，用自然语言说明自动合成、AR/实时视频、本机模型与授权 |
| Windows 安装包 | TOTP 安装门禁（±60 秒时钟容差）+ 固定激活码永久授权 + 本机绑定 + 卸载清授权 |
| 性能监控与基线 | 帧级指标、5 秒批量写盘、ORT 执行模式基准、实时跟踪与后端矩阵；无 GPU 的 CUDA/TensorRT/DML 明确标 BLOCKED |

## 二、六入口界面

左侧固定六个主入口：**项目概览 / AI 自动合成工作台 / AR 自动合成 / 成果内容 / 虚拟摄像头 / 系统设置**。

- 除系统设置外所有功能页整屏显示、无页面级滚动；AI / AR / 虚拟摄像头为「左侧输入栏 + 中央主舞台 + 固定操作条」（左栏按比例自适应 272～340px），主画框随舞台等比缩放；参数面板默认收起，只从「高级参数」手动打开。
- 侧栏 200px 可折叠为 60px 图标栏；窗口按屏幕工作区居中且完整落屏，尺寸/最大化状态会被记住；底部时间线/任务队列改为状态栏按需展开。
- 未激活时顶栏显示「未激活」胶囊（点击打开授权窗口）；已永久激活或消费一次性通行证后不再出现。

| 项目概览 | AI 智能合成工作台 |
| --- | --- |
| ![项目概览](docs/assets/ui_v45_overview.png) | ![AI 智能合成工作台](docs/assets/ui_v45_ai.png) |
| **AR 手动合成** | **成果内容** |
| ![AR 手动合成](docs/assets/ui_v45_ar.png) | ![成果内容](docs/assets/ui_v45_outputs.png) |
| **虚拟摄像头** | **系统设置** |
| ![虚拟摄像头](docs/assets/ui_v45_camera.png) | ![系统设置](docs/assets/ui_v45_settings.png) |

## 三、快速开始

### 3.1 安装包（普通用户）

1. 双击 `dist/夜灵 AI Face Studio 安装程序.exe`。建议至少预留 4 GB 磁盘空间。
2. 在授权页填写 **Google Authenticator 6 位动态码** 或 **固定 20 位激活码**，两者任选其一；连续失败 5 次退出安装。
3. 点击「验证并安装」，默认安装到 `%LOCALAPPDATA%\NightSpiritAIFaceStudio`，只写当前用户目录，无需管理员权限。
4. 安装完成后可直接启动：
   - 动态码安装：写入一次性首次启动通行证 `Settings\first_run.pass`，首次启动直接进入主界面，不再弹第二个授权窗口；
   - 固定码安装：直接写入本机永久授权 `Settings\license.dat`，首次及后续启动均不再弹授权页。
5. 人脸合成模型（约 1 GB）随安装包写入安装目录 `Models/`；基础分析 AI（Qwen3-VL-2B）首次启动自动下载到 `Models/llama/`；本地 YL 模型 1/2/3 由用户按需一键下载到 `Models/generation/`（均不随包）。

授权完全离线，不需要服务器。安装器授权页与启动授权窗口均显示开发者信息与 Telegram：<https://t.me/lygg666>。

![安装器授权验证](docs/assets/installer_gate_v45.png)

### 3.2 源码运行（开发 / 排错）

```powershell
.\setup.bat          # 创建 .venv 并安装依赖（首次 3–8 分钟，需联网）
.\run.bat            # 启动主程序（pythonw，无黑窗）
.\run_console.bat    # 调试启动（保留日志窗口，排错用）
.\install_virtualcam.bat  # 手动注册内置虚拟摄像头（当前用户，无需管理员）
```

排错要点：

- 虚拟摄像头设备名固定为 `OBS Virtual Camera`（滤镜模块的兼容标识，不要求安装 OBS）；列表看不到时先启动输出，再完全重启目标应用；仍不可见时用管理员权限执行 `.\.venv\Scripts\python.exe -m tools.install_virtualcam --all-users`。
- 打包版 `--shot` 需设置 `HCSP_ALLOW_UNLICENSED_SHOT=1`（源码运行不需要）。
- 项目内路径统一以项目根目录为基准；`HCSP_HOME` 可覆盖可写数据目录。

## 四、模型与离线交付边界

**除基础分析 AI（Qwen3-VL-2B）与本地生成型大模型（本地 YL 模型 1/2/3）外，所有运行工具与人脸模型都随安装包内置**：

| 随包内容 | 说明 |
| --- | --- |
| 人脸检测 / 特征 / 换脸 / 修复模型 | YuNet、ArcFace、inswapper_128、GFPGAN 1.4 + emap + OpenCV 检测文件 + `versions.json`，约 1.0 GB |
| 静态 ffmpeg | `imageio-ffmpeg` 内置 `ffmpeg-win-x86_64-v9.0.2.exe` |
| 虚拟摄像头 DLL | `vendor/obs-virtualcam/obs-virtualcam-module64.dll`（OBS 33.0.3，GPL-2.0） |
| Python 运行时 | PySide6、OpenCV、ONNX Runtime、NumPy、pygrabber 全部打进主程序或 `_internal/` |
| 其它 | 功能说明书、许可清单、图标 |

**不随包**：基础分析 AI（Qwen3-VL-2B GGUF，首次启动自动下载）、本地 YL 模型 1/2/3（FLUX / Wan 权重，一键下载）、API 接口类型作图 AI 的密钥与云端服务（用户自带）。v6.0.0 已彻底移除 Ollama：不再探测、不再拉起、相关模块已删除。用户自选/测试模型、用户素材/项目/输出/日志同样不随包。

运行时不下载模型：`app/core/model_install.py::RUNTIME_DOWNLOADS = False`。构建前 `packaging/build_release.py` 会强制校验随包模型与哈希（`tools.verify_bundled_assets` 29/29）。详见 [docs/内置化与离线交付.md](docs/内置化与离线交付.md)。

## 五、授权与隐私

- 安装阶段只校验一次：Google 6 位动态码或固定 20 位激活码；动态码校验允许前后各 60 秒时钟偏差（±2 个 30 秒窗口）。
- 一次启动最多一个验证界面：动态码安装写一次性通行证，首次启动消费后不再弹授权窗口，也不显示顶部激活条；未永久激活的后续启动只出现一个授权窗口。
- 激活码在代码中只保存 SHA-256，不保存明文；授权文件由 Windows DPAPI 保护，并绑定本机 MachineGuid + 系统盘卷序列号；指纹只在本机比对，不上传。
- 连续失败 5 次锁定 5 分钟（跨进程计数）。
- 未做代码签名，Windows SmartScreen 可能提示“未知发布者”；这是证书问题，不是安装失败。

详见 [docs/安装与授权.md](docs/安装与授权.md)、[隐私说明.md](隐私说明.md)、[EULA.md](EULA.md)。

## 六、性能与画质基线

- **帧级监控**：`app/core/performance_monitor.py` 只记录时间戳与指标，后台线程每 5 秒批量写 `Logs/perf_*.json`，推理线程不碰磁盘。
- **Session 生命周期**：ORT 会话统一由 `ModelManager` 缓存；热更换后只保留 active 与 fallback，帧循环不创建 Session。
- **实时 / 离线双策略**：实时队列 1、丢最旧、纯 CPU 最长边 480（CUDA 720）、强制关修复、轻量时域融合；离线不丢帧、最长边 1920、修复按用户设置。
- **自适应跟踪**：关键帧全图检测 + 五点光流跟踪；场景切换/跟踪失败/置信度掉到 0.40 以下即时重检。
- **GFPGAN 门禁**：遮挡分 >0.45 跳过修复；GFPGAN 失败自动降级 USM，保留换脸结果。
- **自动降级**：TensorRT/CUDA/DML 不可用时按候选链回退 CPU；融合质量超限回退未融合帧；新/旧算法并存，设置页可切 `perf_*` 开关。

回归入口：

```powershell
.\.venv\Scripts\python.exe -m tools.run_m1_regression
.\.venv\Scripts\python.exe -m tools.bench_realtime --max-side 480 --max-side 720 --max-side 1080 --frames 20
.\.venv\Scripts\python.exe -m tools.bench_startup
```

详细指标、PASS/BLOCKED 矩阵与已知边界见 [docs/性能与画质基线.md](docs/性能与画质基线.md)。

## 七（最新）、v6.2.2 增量与 v6.2.1 优化落地记录（2026-12-20）

> **v6.2.2**：AR 自动合成左栏「身份源照片选择窗口」「目标图片/视频选择窗口」选图后画布与窗口内容区同宽铺满（`CanvasBox(fill=True)` + `FrameCanvas.set_stage_fill()`；1440×900 舒适密度下 96×144 居中 → 314×237），两卡平分左栏高度、左栏无滚动条；版本号同步为 `APP_VERSION=6.2.2` / 文件版本 6.2.2.0；其余功能与 v6.2.1 相同。详细记录：[docs/v6/v6.2.2_optimization_record.md](docs/v6/v6.2.2_optimization_record.md)。
>
> **v6.2.1**：依据 v6.2.1 优化方案补齐审计发现的缺口；详细记录：[docs/v6/v6.2.1_optimization_record.md](docs/v6/v6.2.1_optimization_record.md)；回归素材：`assets/testset/`。

| 项目 | 落地内容 |
| --- | --- |
| v6.2.2 版本与文档 | `APP_VERSION=6.2.2`、三个 `packaging/version_*.txt` 为 `(6, 2, 2, 0)` / `'6.2.2.0'`；`tools/selftest_v621.py` 版本用例改为动态比对 `APP_VERSION`；`app/resources/功能说明书.html` 版本 fact / 新增「v6.2.2 界面微调」/ 页脚更新（[docs/v6/v6.2.2_optimization_record.md](docs/v6/v6.2.2_optimization_record.md)） |
| v6.2.2 打包 | `python packaging/build_release.py`（onefile，干净构建） | `dist/夜灵 AI Face Studio 安装程序.exe` **1,190,859,254 B（1135.7 MB）**，2026-12-20 23:49:20，SHA256 `a5ddb4d0d329bafdc872075c7cfdfa0c2a14d9bc5b7d232d1310b44873563f9c` |
| v6.2.2 产物校验 | `tools.verification._verify_w3_release.py` | **5/5 PASS**（体积 / SHA256 / 文件版本 6.2.2.0 / 主程序归档 313 项 / 安装器归档 969 项、payload/Models 8 文件；无 ollama / .gguf / blobs）；冻结主程序 `--shot` exit 0（11.4 s、800×736、15,890 B） |
| 默认值与迁移 | `restore_auto_select=True`、`identity_fallback_enabled=True`；旧配置首次加载一次性迁移并写入 `settings_schema=621`，之后尊重用户手动关闭 |
| 调度器修正 | `restore_auto_select` 语义修正（开启时清晰度 <35 选 CodeFormer，否则 GFPGAN；关闭固定 GFPGAN）；ΔE 分段：<2 跳过 / 2–6 → 0.75 / 6–20 → 0.85 / ≥20 → 1.0；`illumination_match_strength` 作为全局上限 |
| 视频与实时 | 视频任务接入智能调度与 `sched_args`；实时按眼镜 ≥0.01 / 遮挡分 ≥0.30 / 发际线 ≥0.04 条件触发解析，光照按 ΔE 自适应；预览文本补充身份相似度与遮挡跳过，并同步到主窗口状态栏 |
| 修复模型切换 | `SwapEngine.set_restore_version()` 按任务覆盖 CodeFormer/GFPGAN 版本，不修改全局 active；`ModelManager.run(..., version=)` 支持指定版本 |
| 性能与资源 | ORT 线程按物理核数显式设置（上限 6，本机 4 核 → 4）；`JobScheduler._finish()` 在低内存（< max(1 GB, vram_reserve×2)）时调用 `release_sessions()` |
| 设置界面 | 新增自动修复模型、实时解析、自动/优先 Real-ESRGAN、多块并行、实时像素增强/最长边/超分倍率/固定全图间隔；Pixel Boost 提示明确“不是 AI 超分” |
| 验证 | `tools.selftest_v621` **16/16**；`tools.selftest_v61` 17/17；`selftest_ui_new` 71/71；`selftest_layout_fit` 181/181；`selftest_no_scroll` 142/142；`selftest_degradation` 12/12；`selftest_realtime_tracking` 12/12；`selftest_gfpgan_gate` 4/4；`selftest_identity` 7/7；`_verify_v600` 80/80（修正 4 条 v6.2.0 FitPage 后的过期滚动断言）；`selftest_realtime` 换脸链路正常（本机未安装内置虚拟摄像头，仅驱动项 exit 2） |
| 打包（v6.2.1 补丁） | `python packaging/build_release.py`（onefile） | `dist/夜灵 AI Face Studio 安装程序.exe` **1,190,857,071 B（1135.7 MB）**，2026-12-20 23:25:53，SHA256 `33a5dc1316d179ad2ef6c5e606b7023606d12864f8d156cbe8486f23d1d2fd6c`（已被 v6.2.2 包取代） |
| 产物校验（v6.2.1 补丁） | `tools.verification._verify_w3_release.py` | **5/5 PASS**（体积 / SHA256 / 文件版本 6.2.1.0 / 主程序归档 313 项 / 安装器归档 969 项、payload/Models 8 文件；不含 ollama / .gguf / blobs）；冻结主程序 `--shot` exit 0（800×736、15,553 B） |
| AR 左栏画布（v6.2.2 起） | AR 自动合成页左栏两个选择窗口 | 画布与窗口同宽铺满（1440×900 下 96×144 → 314×237），6 档窗口左栏无滚动；主舞台/AI/摄像头页 2:3 画框不变（[docs/界面布局优化.md](docs/界面布局优化.md) §十四） |

## 七（历史）、v6.1.0 验证与构建记录（2026-12-20 / M48）

> 需求基线：`docs/archive/v6.1_project_update_optimization_plan.md`；落地记录：[docs/v6/v6.1_optimization_record.md](docs/v6/v6.1_optimization_record.md)；历史证据目录 `Cache/v61/` 已随缓存清理。

| 类别 | 命令 / 操作 | 结果 |
| --- | --- | --- |
| 静态 | `python -m compileall -q app tools installer packaging` | exit 0 |
| 随包资源 | `tools.stamp_model_hashes --check`、`tools.verify_bundled_assets`、`packaging/build_release.py --preflight-only` | 全部 exit 0；资源 29/29 |
| v6.1 专项 | `tools.selftest_v61` | **17/17**（关键点/解析/光照匹配/质量报告/调度/超分与分割降级/台账/换脸链路/修复强度/质评报告/跟踪状态机/实时预览） |
| 核心回归 | `selftest_perf_p0`、`selftest_degradation` 12/12、`selftest_quality` 5/5、`selftest_realtime_tracking` 12/12、`selftest_pipeline`、`selftest_gfpgan_gate`、`selftest_identity`、`selftest_occlusion_gate`、`selftest_swap`、`selftest_policy` | 全部 exit 0 |
| UI / 布局 | `selftest_ui_new`、`selftest_layout_fit` 181/181、`selftest_ai_page` 19/19 | 全部 exit 0；布局自检发现并修复两处文字裁切（`PreviewArea.scene_label`、设置页本地模型标签） |
| v6 验收 | `tools.verification._verify_v601` 28/28、`_verify_v600` 80/80、`_verify_ar_manual` 11/11、`selftest_api_activation` 24/24、`selftest_ai_presets` 15/15 | 全部 exit 0 |
| 打包 | `python packaging/build_release.py`（onefile） | `dist/夜灵 AI Face Studio 安装程序.exe` **1,191,436,718 B（1136.2 MB）**，2026-12-20 17:49:34，SHA256 `0fd328092b4eaa8a6d35d7e0319c5580b65952ab3d1b25e5d3dcdcb9c0c73781` |
| 产物校验 | `tools.verification._verify_w3_release.py` | **5/5 PASS**（体积 / SHA256 / 文件版本 6.1.0.0 / 主程序归档 318 项 / 安装器归档 969 项、payload/Models 8 文件） |
| 冻结主程序冒烟 | 从安装器归档提取主程序，`HCSP_ALLOW_UNLICENSED_SHOT=1 --shot` | exit 0；出图 101,314 B（`Cache/v61/frozen_shot.png`） |

## 七（历史）、v6.0.1 验证记录（2026-12-20 / M47，4 项实测反馈修复）

| 类别 | 命令 / 操作 | 结果 |
| --- | --- | --- |
| 静态 | `python -m compileall -q app installer packaging tools` | exit 0 |
| v6.0.1 验收 | `tools/verification/_verify_v601.py` | **28/28**（AR 选素材不自动跑 + 「确认合成」可用；AI/AR/摄像头/卡片/对比 2:3 画布；宽屏三栏 / 窄屏并入；官方端点与鉴权；无密钥不算激活） |
| API 真实验证 | `tools/selftest_api_activation.py`（本地 mock 三家接口） | **24/24**（200/401/403/400-API_KEY_INVALID、GPT 404 回退 `/chat/completions`、模型名不存在、网络失败分类、端点校验、恢复默认、回环直连、失败不落盘、三家生成） |
| v6.0.0 回归 | `tools/verification/_verify_v600.py` | **80/80** |
| UI / 布局 | `tools/selftest_ui_new.py` | **71/71** |
| AR 自动合成 | `tools/verification/_verify_ar_manual.py` | **11/11**（确认后合成 5/5 人脸 + 默认优化增强） |
| AI 页端到端 | `tools/selftest_ai_page.py` | **19/19**（质量 pass，0.886） |
| AI 工作台 | `tools/verification/_verify_ai_workbench.py` | **16/16** |
| 基础分析预设 | `tools/selftest_ai_presets.py` | **15/15** |
| 截图 | `python -m app.main --shot Cache/v601/shots/<page>.png --nav <key>` | `ai2.png`（三栏 + 2:3 画布）、`ar.png`（确认合成）、`settings.png` |
| 打包 | `python packaging/build_release.py` | `dist/夜灵 AI Face Studio 安装程序.exe` 1,191,340,929 B / SHA256 `05b96ebd…`；主程序与安装器文件版本 6.0.1.0 |
| 产物校验 | `tools/verification/_verify_w3_release.py` | **5/5 PASS**（体积 / SHA256 / 6.0.1.0 / 主程序 318 项 / 安装器 969 项） |

### 7.0 v6.0.1 变更摘要

1. **AR**：删除“选完素材就自动合成”，新增「确认合成」按钮与状态机；进度卡移入画面下方；
2. **画布**：所有选图后的预览控件本身为 720×1080（2:3）画布（`CanvasBox`，缩略图 120×180）；
3. **API**：按官方文档验证真实密钥才激活（Vidu `Token`+`/subjects`；Gemini `x-goog-api-key`+`/models`；
   GPT `Bearer`+`/models` 404 回退 chat）；后台线程验证、可改端点/代理、失败不保存；
4. **布局**：AI 页宽屏三栏（输入 | 2:3 画布 | 控制），窄屏右栏并入左栏；卡片标题上下排、边距收紧。

## 七、v6.0.0 验证记录（2026-12-20 / M46）

> 需求基线：[docs/v6/v6.0.0_final_state.md](docs/v6/v6.0.0_final_state.md)（§12 为实现与验证状态）；
> 回归证据目录：`Cache/v6/`（日志、截图、`v600_verify.json`）。

| 类别 | 命令 / 操作 | 结果 |
| --- | --- | --- |
| 静态 | `python -m compileall -q app installer packaging tools` | exit 0 |
| v6 验收自检 | `tools/verification/_verify_v600.py` | 全项 PASS（版本 / Ollama 移除 / llama.cpp / 6 个作图 AI / 5 窗口 / 3 窗口 / 设置页 / 模型中心 / 布局） |
| UI / 布局 | `tools/selftest_ui_new.py` | 70/70（含 1120×720、1294×771 六页不横向裁切、卡片不被压缩） |
| 基础分析预设 | `tools/selftest_ai_presets.py` | 15/15 |
| AI 页端到端 | `tools/selftest_ai_page.py` | 19/19（质量 pass，相似度 0.886） |
| AI 工作台回归 | `tools/verification/_verify_ai_workbench.py` | 15/16（同进程二次人物筛选被内存准入拦下；独立进程探针 `Cache/_v6_probe_person.py`：`faces=1` / verdict=pass） |
| AR 自动合成 | `tools/verification/_verify_ar_manual.py` | 8/8（自动合成 5/5 人脸、默认优化增强、画框 fit、进度 100） |
| 六页截图 | `python -m app.main --shot Cache/v6/<page>.png --nav <key> --size 1440x900` | 见 `Cache/v6/ai3.png`、`ar.png`、`settings.png` |
| 打包 | `python packaging/build_release.py`（onefile） | `dist/夜灵 AI Face Studio 安装程序.exe` 1,191,312,107 B / SHA256 `68965342…`；主程序与安装器文件版本 6.0.0.0 |
| 产物校验 | `tools/verification/_verify_w3_release.py` | **5/5 PASS**（体积 / SHA256 / 6.0.0.0 / 主程序归档 318 项 / 安装器归档 969 项、`payload/Models` 8 文件，无 ollama / .gguf） |
| 冻结包冒烟 | `build_payload\夜灵 AI Face Studio.exe --shot`（`HCSP_ALLOW_UNLICENSED_SHOT=1`、`QT_QPA_PLATFORM=windows`） | exit 0；截图 `Cache/v6/frozen_ai3.png`（AI 自动合成工作台 5 窗口，状态栏 v6.0.0） |

### 7.1 v6.0.0 已知边界

- **本地 YL 模型（FLUX / Wan）推理**：下载 / SHA256 校验 / 安装状态 / 配置提示已落地；扩散推理需要外部运行时
  （`torch` / `diffusers`，安装包按设计排除），本地部署类型在「确认并生成」时执行内置本地 AI 合成流水线；
  如需真正本地扩散推理，通过 `Models/external/plugins.json` 接入外部插件引擎。
- **API 类型作图 AI**：本机无生产密钥，实网生成未验证；已覆盖未配置 / 空密钥 / 激活失败 / 密钥不落明文 / 就绪门禁。
- **llama.cpp**：`llama-cpp-python` 本机未安装，已实测失败降级（程序可启动、规则方案可用、界面提示未就绪）。
- **历史脚本**：`selftest_auto_provider.py`、`selftest_cloud_models.py` 属 v5.2.2 已移除能力，已移入 `tools/verification/legacy/`。

## 七（附）、v5.2.2 本轮验证（2026-12-20 / M45，历史记录）

### 7.1 发现并修复的问题

本轮对工作区源码做了全量核对，发现 `main` 分支合并提交（`gxx` 两次合并）把部分产品文件覆盖成了损坏版本：3 个文件存在语法错误（`cache.py` / `settings.py` / `vcam.py`），`realtime.py` 的 `LiveSwapper` 丢失 `run()` / `_default_side()` / `submit()` / `poll()` 等方法，`licensing.py` 的 `_attempts_file()` 存在错误导入，另有若干未文档化且重复/无效的改动。已按最后一次正常提交（`a73b53a`）恢复产品代码，并保留 M44 的 TOTP 容差与失败提示改动；同时修复 `tools/selftest_chrome_vcam.py` 的页面加载竞态与非精确 `deviceId` 约束。修复后 `compileall` exit 0，`tools.env_check` 仅 3 项 CPU 环境建议。

### 7.2 实际验证结果（证据目录 `Cache/verify/20261220_final_verify/`）

| 类别 | 脚本 / 操作 | 结果 |
| --- | --- | --- |
| 静态 | `compileall -q app installer tools packaging`；`tools.env_check`；`stamp_model_hashes --check`；`verify_bundled_assets`；`build_release.py --preflight-only` | 全部 exit 0；资源 29/29 |
| 核心 / 策略 / 队列 | `selftest_policy`、`queue`、`cancel`、`vram`、`backend`、`ort_perf`、`perf_p0`、`opt` | 全部 PASS（`opt` 32/32、`queue` 17/17） |
| 画质 / 降级 / 身份 | `selftest_quality`、`swap`、`degradation`、`fallback`、`gfpgan_gate`、`identity`、`occlusion_gate`、`session_lifecycle`、`performance_monitor` | 全部 PASS（`quality` 5/5、`degradation` 12/12、`gfpgan_gate` 4/4、`session_lifecycle` 6/6、`performance_monitor` 8/8） |
| 视频流水线 | `selftest_pipeline`、`resume`、`rework`、`retry_auto`、`audio`、`video_ai`、`analysis`、`person`、`tracking`、`realtime_tracking`、`micro` | 全部 PASS（`resume` 17/17、`rework` 12/12、`retry_auto` 11/11、`audio` 14/14、`video_ai` 9/9、`person` 9/9、`tracking` 14/14、`realtime_tracking` 12/12、`micro` 22/22） |
| AI / 规划 | `selftest_ai`、`ai_page`、`replan`、`ai_presets`、`cloud_models`、`auto_provider`、`diagnose`、`_verify_ai_workbench.py`、`_verify_ai_video.py`、`_verify_ar_manual.py` | 全部 PASS（`ai` 质量 pass / 相似度 0.887、`ai_page` 19/19、`replan` 20/20、`ai_presets` 22/22、`cloud_models` 30/30、`workbench` 16/16、`ai_video` 5/5、`ar_manual` 5/5） |
| UI / 布局 | `selftest_ui_new`、`ui_layout_v2`、`layout_fit`、`tools.smoke_test`、6 个主入口 `--shot` 离屏截图 | 全部 PASS（`ui_new` 76/76、`ui_layout_v2` 56/56、`layout_fit` 181/181、`smoke_test` 133.6 s 全通过；六页截图见证据目录） |
| 实时 / 虚拟摄像头 | `selftest_realtime`、`vcam`、`vcam_app`、`chrome_vcam` | 全部 PASS（10/10 帧；DirectShow 读回 1280×720 左红右蓝；色差 0.4；Chrome 1280×720 左红右蓝） |
| 授权 / 安装器 | `_verify_v501.py`、`_verify_v501_fixes.py`、`_verify_v501_win.py`、`_verify_w1_layout.py`、`_probe_cache_clean.py`、`_probe_installer_ui.py`、`verify_optimizations.py`、`verify_ui_optimizations.py` | `_verify_v501` 7/7；`verify_optimizations` 10/10；`verify_ui_optimizations` 4/4；`probe_cache_clean` PASS；其余 3 个旧脚本各 1 处断言过期（非产品回归）、`probe_installer_ui` 150% 受 720p 屏幕高度限制（100%/125% PASS） |
| 构建 | `packaging/build_release.py`（onefile） | 主程序 / 卸载器 / 安装程序均 5.2.2.0；安装程序见顶部体积与 SHA256 |
| 产物校验 | `tools/verification/_verify_w3_release.py` | **5/5 PASS**（体积 / SHA256 / 版本 / 主程序归档 / 安装器归档） |
| 冻结包冒烟 | 永久码安装 → 首启 `--shot`；TOTP 动态码安装 → `first_run.pass` → 首启消费 | 见 §7.3（均 exit 0） |

### 7.3 冻结包冒烟

- **永久码**：安装 exit 0（46.8 s，`install.json` = 2026-12-20T06:36:03 / 5.2.2 / onefile / models_bundled=true，`license.dat` 666 B，`Models/` 8 文件）→ 首启 `--shot` exit 0（32.1 s，出图 1200×680 / 84,585 B）。
- **TOTP 动态码**：安装 exit 0（22.9 s，`install.json` = 2026-12-20T06:36:59 / 5.2.2 / onefile）；`Settings/first_run.pass` 写入 666 B、`Settings/license.dat` 不存在 → 首启 `--shot` exit 0（13.5 s，出图 1200×680 / 84,042 B），首启后 `first_run.pass` 已消费。
- **W3 产物校验**：5/5 PASS（`w3_9.log`）；主程序归档 318 项、安装器归档 969 项、`payload/Models` 8 文件，无 `ollama` / `.gguf` / `blobs`。

### 7.4 已知非产品问题（测试脚本 / 环境限制）

- 3 个旧验证脚本（`_verify_v501_fixes.py` FIX-7、`_verify_w1_layout.py` W1-1/W1-2、`_verify_v501_win.py` W4B-4）仍按 M39 之前的卸载语义断言，详见 [docs/archive/optimization_suggestions.md](docs/archive/optimization_suggestions.md) §6.1；对应安全行为已由 `verify_optimizations.py` 10/10 覆盖。
- 本机显示 1280×720，安装器 150% DPI 无法原生显示（976px 高度模拟 PASS）。
- 示例项目目录从 `D:\HCSP` 迁到 `D:\A\HCSP` 后，`project.json` 与 `Settings/app.json` 中的绝对路径需同步修正（项目数据会记录素材绝对路径；换目录/换机后请重新导入素材或修正路径）。本轮验证前已修正示例项目与本机 `Settings/app.json` 路径。

## 八、项目结构

```
app/
  main.py               程序入口（单实例、授权门禁、启动分阶段任务）
  core/                 设置、项目、模型管理、换脸/修复引擎、实时、虚拟摄像头、授权、缓存、硬件探测
  ai/                   规则/模型规划、策略白名单、重规划、诊断、报告
  engines/              插件注册表与外部插件协议
  pipeline/             任务台账
  ui/                   六入口主界面、三区工作台、参数中心、时间线、主题与布局令牌
  resources/            功能说明书、图标、许可清单
installer/              Tk 安装器（TOTP/固定码门禁）与卸载器
packaging/              PyInstaller spec、版本资源、build_release.py
tools/                  selftest_* 自测、bench_* 基准、安装工具、verification/ 专项验证
docs/                   使用说明、打包与发布、手动验证清单、里程碑、审计与历史归档
Models/                 随包人脸模型（约 1 GB，构建时写入安装包）
assets/                 示例素材与截图
vendor/obs-virtualcam/  内置 OBS 虚拟摄像头模块（GPL-2.0）
```

## 九、常用命令

```powershell
# 环境自检与静态检查
.\.venv\Scripts\python.exe -m compileall -q app installer tools packaging
.\.venv\Scripts\python.exe -m tools.env_check
.\.venv\Scripts\python.exe -m tools.verify_bundled_assets

# 构建（先预检，再正式构建；构建会清空 build/、build_payload/、dist/）
.\.venv\Scripts\python.exe packaging\build_release.py --preflight-only
.\.venv\Scripts\python.exe packaging\build_release.py
.\.venv\Scripts\python.exe tools\verification\_verify_w3_release.py

# 核心回归（节选）
.\.venv\Scripts\python.exe -m tools.selftest_policy
.\.venv\Scripts\python.exe -m tools.selftest_degradation
.\.venv\Scripts\python.exe -m tools.selftest_ai_page
.\.venv\Scripts\python.exe -m tools.selftest_pipeline
.\.venv\Scripts\python.exe -m tools.selftest_realtime
.\.venv\Scripts\python.exe -m tools.smoke_test

# GUI 专项（按路径执行，非 Python 包）
.\.venv\Scripts\python.exe tools\verification\_verify_ai_workbench.py
.\.venv\Scripts\python.exe tools\verification\_verify_ai_video.py
.\.venv\Scripts\python.exe tools\verification\_verify_ar_manual.py
```

## 十、文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/README.md](docs/README.md) | 文档总索引与维护约定 |
| [docs/使用说明.md](docs/使用说明.md) | 普通用户操作（v6.2.2）：AI 自动合成 5 窗口、AR 自动合成 3 窗口（确认合成）、实时摄像头、设置 |
| [docs/安装与授权.md](docs/安装与授权.md) | TOTP 门禁、永久授权、一次性通行证、失败锁定、卸载重装 |
| [docs/打包与发布.md](docs/打包与发布.md) | 构建命令、两种打包形态、产物与验证记录（含 v6.2.2 / v6.2.1 构建记录） |
| [docs/v6/v6.0.0_final_state.md](docs/v6/v6.0.0_final_state.md) | **v6.0.0 需求基线** + §12 实现与验证状态 + §13 v6.0.1 变更注记 |
| [docs/v6/v6.1_optimization_record.md](docs/v6/v6.1_optimization_record.md) | v6.1.0 质量增强与智能调度落地记录 |
| [docs/v6/v6.2.3_optimization_record.md](docs/v6/v6.2.3_optimization_record.md) | **v6.2.3 增量记录**：新增作图 AI 接口 YL4API（Alibaba MaaS）、修复“API 密钥填进去以后无法激活”、7 选项与 2×2 网格、迁移与重打包 |
| [docs/v6/v6.2.2_optimization_record.md](docs/v6/v6.2.2_optimization_record.md) | **v6.2.2 增量记录**：AR 左栏画布与窗口同宽铺满、版本号 6.2.2 / 6.2.2.0 同步、重打包与回归 |
| [docs/v6/v6.2.1_optimization_record.md](docs/v6/v6.2.1_optimization_record.md) | **v6.2.1 优化落地记录**：默认值/迁移、调度修正、实时/视频触发、修复模型切换、ORT 物理核、低内存会话释放、UI 补齐与发布 |
| [docs/内置化与离线交付.md](docs/内置化与离线交付.md) | 随包模型/工具清单、哈希、基础分析 AI / 本地生成模型例外与预检 |
| [docs/本地模型预设与安装.md](docs/本地模型预设与安装.md) | llama.cpp + Qwen3-VL-2B 与作图 AI 7 个选项（4 API 真实验证 / 本地 YL 模型 1/2/3） |
| [docs/手动验证清单.md](docs/手动验证清单.md) | 回归与真机人工验收步骤（§19 = v6.1.0，§20 = v6.2.1，§21 = v6.2.2，§22 = v6.2.3） |
| [docs/性能与画质基线.md](docs/性能与画质基线.md) | 帧级监控、ORT 基准、后端矩阵、实时跟踪与降级 |
| [docs/界面布局优化.md](docs/界面布局优化.md) | 设计令牌、断点、三区工作台与响应式（§十四 = v6.2.2 AR 左栏画布，§十五 = v6.2.3 AI 页 2×2 网格） |
| [docs/进度与差距评估.md](docs/进度与差距评估.md) | 当前状态、差距与路线（§6.12 = v6.2.1 / M49，§6.13 = v6.2.2 / M50，§6.14 = v6.2.3 / M51） |
| [docs/里程碑记录.md](docs/里程碑记录.md) | M1–M51 版本流水 |
| [docs/前后端接口文档.md](docs/前后端接口文档.md) | UI 与 core 的接口、线程模型与配置键（含 §7.6 v6.2.1、§7.7 v6.2.2、§7.8 v6.2.3） |
| [docs/archive/](docs/archive/) | 历史归档：v5.x 报告、审计、发布操作手册与 v6.1 优化方案基线 |
| [发布说明.md](发布说明.md) | 当前版本（v6.2.3）增量、构建/验证结果、已知问题（含 v6.2.2 / v6.2.1 / v6.1.0 历史） |
| [安装器GUI全流程验证记录.md](安装器GUI全流程验证记录.md) | 安装器 GUI 验证模板、当前状态与责任分工 |
| [代码签名说明.md](代码签名说明.md) | 未签名状态说明与签名步骤 |
| [回滚步骤.md](回滚步骤.md) | v6.2.3 / v6.2.2 / v6.2.1 / v6.1.0 / v6.0.x → v5.2.2 回滚步骤（含 v5.2.2 → v5.2.1） |
| [新机器验收说明.md](新机器验收说明.md) | 新机器源码/安装包验收须知 |
| [EULA.md](EULA.md) / [隐私说明.md](隐私说明.md) / [第三方与模型声明.md](第三方与模型声明.md) | 合规草稿（待法务审批） |

## 十一、已知边界与未完成项

- **硬件后端**：当前开发机无 NVIDIA GPU，CUDA / TensorRT / DML 后端矩阵为 `BLOCKED`，不能宣称已通过；性能数据为纯 CPU 实测。
- **作图 AI 实网**：本机未配置生产 API Key，API 类型作图 AI（YL1API/YL2API/YL3API）的实网生成未验证；已实测「未配置 / 空密钥 / 激活失败 / 密钥不落明文 / 就绪门禁」路径。基础分析 AI 的 `llama-cpp-python` 可选依赖本机未安装，已实测失败降级路径（程序可启动、规则方案可用、界面提示未就绪）。
- **真实干净机**：未在全新物理机 / 干净 Win10 虚拟机安装验收（当前验证均在开发机与临时目录完成）；ARM64 / 32 位 / Win7-8 不在支持范围。
- **安装器 GUI 人工全流程**：已手动执行过主流程，但按模板逐步截图与退出码证据待补（见 [安装器GUI全流程验证记录.md](安装器GUI全流程验证记录.md)）。
- **代码签名**：未签名，SmartScreen 可能提示；证书到位后按 [代码签名说明.md](代码签名说明.md) 签名。
- **法务审批**：EULA / 隐私说明 / 第三方与模型声明的法务审核未完成。
- **性能边界**：实时链路已在静态帧/合成视频与虚拟摄像头链路验证；物理摄像头受虚拟机占位影响，真机视频会议软件长期稳定性仍需真机复测。GFPGAN 纯 CPU 单张约 86 秒，实时模式强制关闭修复。
- **项目路径**：`project.json` 记录素材绝对路径；整体移动项目目录或换机后需重新导入素材。

## 十二、开发者

夜灵

- 各类程序、软件、平台开发搭建
- 国际收款商户、POS 机定制代办
- 美区数据、发信、通道代收

Telegram：<https://t.me/lygg666>

---

© 2026 夜灵工作室（NightSpirit Studio）。保留所有权利。许可与合规文本见 [EULA.md](EULA.md)、[隐私说明.md](隐私说明.md)、[第三方与模型声明.md](第三方与模型声明.md) 与 [LICENSE](LICENSE)。



