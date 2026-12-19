# 夜灵 AI Face Studio

**Windows 本地 AI 视频 / 图像处理工作平台。** 上传素材、写一句需求，程序完成素材分析、方案规划、换脸与修复、质量检查、定向返工和报告输出。

产品版本：**v5.2.2**（2026-12-18；在 v5.2.1 基础上修复 QThread 生命周期缺陷、测试脚本断言、补齐 D1 审计脚本并整体 bump 版本）。M31 中间产物清理 → M32 发布收尾 → M33 第二轮独立审计 → M34 真机缺陷修复 → M35 本地运行优化 → M36 启动授权实时 TOTP 与本地性能优化 → M37 工作台三区布局 → M38 AI 工作台真实功能修正、根目录清理与 v5.2.2 重打包；M39–M44 为 v5.2.2 全新机验收修复、构建与复测修复、虚拟摄像头蓝屏修复、本地运行优化复验、TOTP 容差 ±60 秒调整与第 8 次重打包（2026-12-20））。M37 把 AI / AR / 虚拟摄像头统一为「左侧输入栏 + 中央主舞台 + 固定操作条」，主画框优先占高，窄屏可回落，参数面板默认收起；细节与实测见 [界面布局优化](docs/界面布局优化.md) §八。M36 的启动授权倒计时、tile 并行推理、非阻塞模型预热、任务 ETA 与磁盘压力清理见 [v5.1.0 启动授权与本地性能优化](docs/archive/v5.1.0_启动授权与本地性能优化.md)；性能与画质基线沿用 v4.4 / M22 并已复验。开发者：**夜灵**。

![项目概览](docs/assets/ui_v45_overview.png)

## 交付形态

- 面向普通用户：`夜灵 AI Face Studio 安装程序.exe`，Windows 10/11 x64，无需预装 Python。
- 内置功能说明书：应用顶部「功能说明书」按钮、安装器授权页和主程序启动授权窗口均可打开 `app/resources/功能说明书.html`；也可直接 [点击查看](app/resources/功能说明书.html)。
- 面向开发/排错：项目源码 + `.venv` + `run.bat` / `run_console.bat`。
- 打包形态：默认 **onefile**（单文件主程序）；可选 `python packaging\build_release.py --layout onedir` 产出 `exe + _internal/` 文件夹形态（启动不再解包），安装/卸载自动识别，详见 [docs/打包与发布.md](docs/打包与发布.md) §2.1。
- 当前发布包（**2026-12-20 03:49:11 v5.2.2 第 8 次构建**）：`dist/夜灵 AI Face Studio 安装程序.exe`，**1,191,293,750 字节（约 1136.1 MB）**，SHA256 `53f9488869c0b503253db6b3ddb1a23a7598d2f690e3b18e8cf240b001368bf5`（与 `dist/SHA256.txt` 一致）。依赖为 opencv 4.14.0.94 / onnxruntime 1.32.0 / pyinstaller 6.22.3，主程序、卸载器与安装器文件版本均 **5.2.2.0**；`tools/verification/_verify_w3_release.py` 5/5 PASS（从安装器归档提取 payload 主程序校验，不依赖 build_payload），frozen onefile 冒烟通过（临时目录安装 exit 0 / 34.8 s → 首启 `--shot` exit 0 / 18.6 s，出图 1200×680 / 84,169 字节；`install.json` 2026-12-20T03:56:30 / 5.2.2 / onefile / models_bundled=true）；上一版 M43 包（2026-12-20 02:23:53，1,191,292,857 B，SHA256 `e05092aa…`）、2026-12-19 15:48:37 包（1,191,291,478 B，SHA256 `d5bf8762…`）与 v5.2.0 包（2026-12-13 03:02:32，1,191,298,800 B，SHA256 `b9e2477c…`）均已被取代。本地运行优化复验见 [docs/optimization_suggestions.md](docs/optimization_suggestions.md)。**打包版 `--shot` 需设置 `HCSP_ALLOW_UNLICENSED_SHOT=1`**（源码运行不需要）。Ollama 程序与 Ollama 大模型不随包；人脸合成模型（约 1 GB）随安装包写入安装目录 `Models/`；静态 ffmpeg、OBS 虚拟摄像头 DLL、Qt/OpenCV/ONNX Runtime 等内嵌依赖随包。安装器已加单实例保护，重复启动只聚焦已有窗口。发布验证明细见 [docs/打包与发布.md](docs/打包与发布.md) §六；整体健康结论见 [docs/archive/项目健康报告_v5.0.1.md](docs/archive/项目健康报告_v5.0.1.md)，独立审计与 BLOCKED 清单见 [docs/archive/第二轮独立审计报告_v5.0.1.md](docs/archive/第二轮独立审计报告_v5.0.1.md)，v5.2.0 布局本轮见 [docs/界面布局优化.md](docs/界面布局优化.md) §八，v5.1.0 启动授权/性能见 [docs/archive/v5.1.0_启动授权与本地性能优化.md](docs/archive/v5.1.0_启动授权与本地性能优化.md)，真机缺陷修复与复验见 [docs/archive/v5.0.1_真机缺陷修复记录.md](docs/archive/v5.0.1_真机缺陷修复记录.md) 与 [docs/手动验证清单.md](docs/手动验证清单.md) §13.1。
- 安装、授权、卸载：见 [docs/安装与授权.md](docs/安装与授权.md)。
- 构建与发布：见 [docs/打包与发布.md](docs/打包与发布.md)。
- 交付要求与验收基线：见 [docs/最终落地要求说明_v5.2.1.md](docs/最终落地要求说明_v5.2.1.md)（DL/TR/UI/LC/AC 编号、判据、当前状态与 Go/No-Go）。

## 六入口主界面（v4.6，沿用 v4.5 / M23）

左侧固定六个主入口：**项目概览 / AI智能合成工作台 / AR手动合成 / 成果内容 / 虚拟摄像头 / 系统设置**。项目概览只保留项目自检、模型工具管理、当前配置、AI 模型选择；参数中心与底部时间线只在 AI 工作台常驻，其余页面优先保证四象限和表格的完整显示。

界面排版（v5.2.0）：AI / AR / 虚拟摄像头统一为「左侧输入栏 + 中央主舞台 + 固定操作条」；左栏独立滚动（宽 360/340/320），主画框优先占高（最小高 460），底部主操作常驻不随滚动消失；参数面板默认收起，仅 ≥1500 宽且用户未手动干预时自动展开；侧栏 224px 可折叠成 68px 图标栏，窗口大小仍会记住。细节与实测见 [docs/界面布局优化.md](docs/界面布局优化.md) §八。

![项目概览](docs/assets/ui_v45_overview.png)
![AI 智能合成工作台](docs/assets/ui_v45_ai.png)
![AR 手动合成](docs/assets/ui_v45_ar.png)
![成果内容](docs/assets/ui_v45_outputs.png)
![虚拟摄像头](docs/assets/ui_v45_camera.png)

## 核心能力

| 能力 | 状态 | 说明 |
| --- | --- | --- |
| AI 一键处理 | 已实测 | 理解需求 → 分析素材 → 可读方案 → 用户确认 → 单任务队列执行 → 完整性检查；失败最多 2 轮重规划 |
| 照片 / 视频换脸 | 已跑通 | 本机 ONNX 推理；多人合影可全部替换，也可只替换勾选的人物 |
| 画质修复 | 已跑通 | GFPGAN 补细节；失败自动降级 USM，不拖垮整条任务 |
| 质量门禁与返工 | 已实测 | 身份、清晰度、边缘、时序、表情、遮挡；按问题微片定向返工，最多 2 次 |
| 断点续跑 | 已实测 | 进程中断后按可解码帧区间续跑，不整段重来 |
| 音轨保留 | 已实测 | 随包 ffmpeg；原片有声则合并，无声则保持无声 |
| 实时换脸 + 虚拟摄像头 | 已实测 | 内置 OBS DirectShow 滤镜 + 自研共享内存写入，**无需安装 OBS** |
| 跨设备 AI 选择 | 已实测 | 新安装默认自动：低配优先云端 API，高配用本机 Ollama；可手动固定 |
| 本机模型预设 | 已实测 | 7 个官方预设，仅 Ollama 大模型一键下载、进度、取消、安装后启用；人脸模型不在此列 |
| 内置功能说明书 | 已实测 | 单文件离线 HTML；安装器、授权页、主界面三处入口，用自然语言说明自动合成、AR/实时视频、本机模型与授权 |
| Windows 安装包 | 已构建 | TOTP 安装门禁 + 固定激活码永久授权 + 本机绑定 + 卸载清授权 |
| 性能监控与回归基线 | 已实测 | 帧级指标、5 秒批量写盘、ORT 执行模式/线程基准、实时跟踪与后端矩阵；无 GPU 的 CUDA/TensorRT/DML 明确标 BLOCKED |

本地大语言模型预设：Qwen3.5 2B / 4B / 9B / 27B、Qwen3-VL 8B、Molmo3 8B、Gemma 4 31B。**除 Ollama 程序与 Ollama 本地大模型外，所有运行工具与人脸模型都随安装包内置**：人脸检测/特征/换脸/修复模型、静态 ffmpeg、OBS 虚拟摄像头 DLL、Qt/OpenCV/ONNX Runtime 均无需用户额外下载；只有本机大语言模型按需下载。Molmo3 官方仅支持 Mac，27B/31B 建议 32 GB 内存。详见 [docs/内置化与离线交付.md](docs/内置化与离线交付.md) 与 [docs/本地模型预设与安装.md](docs/本地模型预设与安装.md)。

## 快速开始（安装包）

1. 双击 `夜灵 AI Face Studio 安装程序.exe`。
2. 安装界面会显示产品简介、功能说明书入口、开发人员「夜灵」、业务范围与 Telegram 联系方式；填写「安装授权验证码」或「永久激活码」，两者任选其一。永久激活码在安装完成后直接永久激活。连续失败 5 次退出安装。

![安装器授权验证](docs/assets/installer_gate_v45.png)

3. 点击「验证并安装」，默认安装到 `%LOCALAPPDATA%\NightSpiritAIFaceStudio`，不需要管理员权限。
4. 用动态码安装：首次启动直接进入主界面，不再弹第二个授权窗口；本次运行也不显示顶部激活条。关闭后重新启动会且只会出现一个授权窗口，输入固定码即可永久激活。
5. 用固定码安装：安装器直接写入本机授权，首次启动和后续启动都不再弹授权页。卸载/重装后需要重新验证。
6. 人脸合成模型随安装包写入安装目录 `Models/`，安装完成后可直接换脸；Ollama 与 Ollama 大语言模型不随包。

授权完全离线，不需要服务器。激活界面会显示开发者信息与 Telegram 联系方式：<https://t.me/lygg666>。

![激活界面](docs/assets/activation.png)

## 实时换脸（海外软件）

进左侧「虚拟摄像头」→ 选择目标场景（实时摄像头或视频文件）→ 开始实时 → 勾选实时换脸 → 启动输出。然后在 Telegram Desktop、WhatsApp Desktop、Facebook 网页、Google Chrome / Edge、Zoom、Teams 等软件的视频设置里，把摄像头选成 `OBS Virtual Camera`。

- 设备名固定为 `OBS Virtual Camera`，这是滤镜模块的兼容标识，不是要求安装 OBS。
- 部分 Windows 版本可以在系统设置里看到并设为默认摄像头；如果系统设置里看不到，以应用内的摄像头选择为准。
- 列表里没有时：先启动输出，再完全退出并重开目标应用；仍不显示时，用管理员权限运行 `tools.install_virtualcam.py --all-users` 做系统级注册。

![实时摄像头](assets/screenshots/camera.png)

## 性能与画质基线（v4.4 / M22，v4.5 / M23 复验）

M22 按《HCSP 2.0 性能与画质升级基线》完成 M1；v4.5/M23 在空闲机复跑 8 个脚本并全部 PASS：

- **帧级监控**：`app/core/performance_monitor.py` 只记录时间戳和指标，后台线程每 5 秒批量写 `Logs/perf_*.json`；推理线程不碰磁盘。
- **Session 生命周期**：ORT 会话统一由 `ModelManager` 缓存；`SwapEngine` 委托 `session()`，`LiveSwapper` 启动前一次性预热，热更换后只保留 active 与 fallback，帧循环不再创建 Session。
- **实时/离线双策略**：`LiveSwapper` 默认 realtime（队列 1、丢最旧、`max_side=720`、强制关修复、轻量时域融合）；offline 不丢帧、`max_side=1920`、修复按用户设置。
- **自适应跟踪**：`TrackedDetector` 去掉固定 6–8 帧强制全图，改为场景切换/跟踪失败/置信度掉到 0.40 以下即时重检，并接入实时链路。
- **GFPGAN 门禁**：修复前调用 `occlusion.analyze_face`，遮挡分 >0.45 跳过修复；GFPGAN 仍按需加载。
- **身份多因子**：余弦相似度 + 姿态 + 遮挡 + 对齐误差联合判断，只输出“疑似身份丢失”，强证据才触发返工。
- **自动降级**：TensorRT/CUDA/DML 不可用时按候选链回退 CPU；跟踪丢失立即全图重检；GFPGAN 异常只跳过修复、保留换脸；融合质量超限回退未融合帧。新/旧算法并存，设置页可切 `perf_*` 开关。

复跑：

```powershell
.\.venv\Scripts\python.exe tools\run_m1_regression.py
```

详细指标、PASS/BLOCKED 矩阵和已知边界见 [docs/性能与画质基线.md](docs/性能与画质基线.md)。

实时帧率基线（v5.0.1 / M32 新增工具）：`python -m tools.bench_realtime --max-side 480 --max-side 720 --max-side 1080 --frames 20`，
本机纯 CPU 实测 480/720/1080 分别为 **0.571 / 0.643 / 0.200 fps**（单脸、预热 10 帧后采集 20 帧）；
CUDA 行 **PENDING**（本机无 NVIDIA）。启动耗时对照用 `python -m tools.bench_startup`。数据与口径见基线文档第 12 节。

## 换脸画质升级（v4.6）

128 单块推理 + 修复链路静默失效是之前"合成效果差"的两个根因，已在 v4.6 修复：

- **像素增强（pixel boost）**：把脸裁到 256/512 后做 pixel-unshuffle，按模型原生尺寸分块推理，再 pixel-shuffle 拼回；设置页可切 128–768。
- **更大的本地模型**：可换 `hyperswap_1a/1b/1c_256`（384 MB）、`alphaface_256`（530 MB），`python -m tools.install_swap_model hyperswap_1c_256` 一键下载+登记+自检，失败自动回滚。
- **GFPGAN 修复恢复生效**：修掉模板参数错位、归一化模板未乘 512、强度默认 0 三处 bug。

本机 CPU 实测（1600×900、5 张脸、人脸区域拉普拉斯方差，越大越清晰）：

| 配置 | 清晰度 |
|---|---|
| inswapper 128 · 增强 128（旧行为） | 75 |
| inswapper 128 · 增强 256 | 102 |
| HyperSwap 1C 256 · 增强 512 | 131 |
| HyperSwap 1C 256 · 512 + GFPGAN 0.6 | 239 |

使用方法、耗时数据、许可与未验证项见 [docs/archive/换脸画质升级-v4.6.md](docs/archive/换脸画质升级-v4.6.md)。

v4.6 的性能侧改动（不改变输出语义，等价性有断言守卫）：

- **贴回改成 ROI 运算**：换脸/修复只在脸框 ROI 内做 warp、羽化、色彩匹配与混合，1920×1080 单脸贴回实测 396 ms → 80 ms。
- **成片编码换 libx264**：分片从 `mp4v` 改为 ffmpeg `libx264 -crf 18` 管道（同内容体积约 1/3），拼接仍是无损 `-c copy`，无 ffmpeg 时自动回退 `mp4v`。
- **顺手消掉的重复计算**：人脸掩膜 `lru_cache`、ORT 输入名缓存、实时链路灰度图复用、虚拟摄像头 NV12 缓存、坏分片质评改为流式读取。

回归门槛：`python -m tools.selftest_perf_p0`（38 条等价性/收益断言），数据与未验证项见
[docs/性能与画质基线.md](docs/性能与画质基线.md) 第 11 节。

## 工程化修复（v4.6 / M28）

- **子进程不闪黑窗**：新增 `app/core/subprocess_win.py`，`run()` / `Popen()` 在 Windows 下默认带 `CREATE_NO_WINDOW`；`nvidia-smi`、安装器创建快捷方式的 PowerShell 等调用统一改走该包装器。
- **按钮防重复点击**：新增 `app.core.support.button_guard(key, cooldown_ms)` 装饰器；AI 页「生成方案 / 确认执行 / 继续上次任务 / 深度优化 / 诊断」与摄像头页「开关摄像头 / AI 分析 / 启动虚拟摄像头」在冷却期内只执行一次，避免重复提交任务。
- **卸载清虚拟摄像头注册**：`installer/uninstaller.py` 新增 `_remove_vcam_registration()`，卸载时清理 `HKCU\Software\Classes\CLSID\{A3FCE0F5-...}` 与 `...\{860BB310-...}\Instance\{A3FCE0F5-...}`，避免注册表孤项。
- **摄像头采集调优**：打开 `VideoCapture` 后设 `CAP_PROP_BUFFERSIZE=1`、`CAP_PROP_FPS=30`，降低内部缓冲延迟。
- **中间产物清理助手**：`app/core/cache.py` 新增 `clean_artifacts(days=7)`，清 7 天前的 `artifacts_*/segments/*`、`sample_*.jpg` 与已 `done` 的 `resume_*.json`，保留最终输出与可续跑任务；**v5.0.1 / M31 已接入**任务完成、启动 8s 与退出三条路径，设置页可开关与手动清理。
- **依赖与 AI 参数**：`opencv-python` 4.14.0.94、`onnxruntime` 1.32.0、`pyinstaller` 6.22.3（本地 `.venv` 已同步，`import cv2` 4.14 已验证；**2026-12-12 19:03 重建的安装包已带上这些依赖**）；新增 `ai_keep_alive`（默认 `30m`）与 `ai_num_predict`（默认 `600`）设置，Ollama 请求改由设置读取。

## 本地优化（v4.8.0 / M29）

- **配置与项目不再写坏**：`AppSettings.save()` 与 `Project.save()` 改为「写前备份 `.bak` → 写 `.tmp` → `fsync` → `replace`」；主文件损坏时启动自动从 `.bak` 恢复。程序退出调用 `settings.shutdown()` 强制冲刷最后一次设置。
- **崩溃提示不重入**：Qt 消息处理器只记录日志并置位，主窗口每秒轮询 `qt_critical_pending()` 后在事件循环空闲时统一弹窗；异常对话框用锁保证同一时刻只弹一个。
- **单实例管道残留**：启动时最多 3 次清理/重建命名管道；授权未通过与正常退出都会 `_release_single_instance()`，避免下次无法启动。
- **模型热更换竞态**：`ModelManager.swap_model()` / `rollback()` 成功后递增会话代数；`SwapEngine` 检测代数变化即清空 ORT 输入名缓存，避免旧 Session 输入名残留。
- **任务生命周期**：`JobScheduler._finish()` 必清 worker；已完成任务释放 launcher/opts，失败/中断保留以支持“重试”。
- **可维护性**：画质增强统一读 `settings.get_effective_boost()`；`button_guard` 支持 `task_aware` 与异常立即释放；日志/崩溃文件写入前脱敏本地路径、授权文件名与 64 位哈希。
- **页面懒初始化**：核对确认摄像头扫描（`_scanned` 门控）、模型清单等重活都在 `refresh()` / `showEvent` 执行，`refresh_all()` 只刷当前可见页；本轮补契约注释，未破坏 NAV/stack 索引。

验证：`python -m compileall -q app installer tools` EXIT 0；`tools.selftest_policy`、`tools.selftest_perf_p0`、`tools.selftest_performance_monitor` 全部 PASS；专项 14/14 PASS。完整记录见 [docs/archive/v4.8.0_优化修复方案.md](docs/archive/v4.8.0_优化修复方案.md) 与 [docs/里程碑记录.md](docs/里程碑记录.md) M29。发布包已于 2026-12-12 19:03 重建（当时版本资源 5.0.1.0，含 4.8.0 起的全部改动）。

## 卡顿与布局优化（v4.9.0 / M30）

- **启动不再假死**：`app/main.py` 把 `ensure_vendor_assets()`（复制虚拟摄像头 DLL）、`vcam.ensure_registered()`（写 HKCU 注册）、`cache.auto_clean()`（遍历 Cache）从 `win.show()` 之前挪到之后，按 `0ms / 400ms / 5s` 三阶段执行；授权门禁仍在显示窗口之前。
- **设备探测不再卡界面**：`app/core/gpu.py` 新增 `warm_async()` + `snapshot()`，`probe()`（`nvidia-smi` + `powershell` + 导入 ORT，首次 1~8 秒）只在后台线程跑；状态栏、参数面板、设置页全部读非阻塞快照，未就绪时最多补刷 3 次。
- **切页更顺**：设置页的 `hardware.recommendation()` 只在设备就绪后调用；成果页的 `cache.scan()` 改为 `_CacheScanWorker(QThread)` + 15 秒本地 TTL，不再在切换页面时 `os.walk` 整个 Cache。
- **按设备自动降级**：新增 `swap_boost_auto`（默认开，纯 CPU 离线增强上限 256 / 4GB 显存 384 / 独显 512）与 `realtime_max_side`（默认 `0`=自动，纯 CPU 实时 480 / CUDA 720）；`swap._pixel_boost()` 与 `estimate._boost_for()` 保持同档。
- **小屏布局更合理**：最小窗口 1120×720 → **1024×680**；启动时按实际尺寸自适应——宽 `< 1280` 自动收起侧栏为图标栏、高 `≥ 880` 默认展开底部时间线/任务队列；用户手动点过折叠按钮后写入 `ui_nav_manual` / `ui_dock_manual`，不再自动改。
- **安装器更早可见**：`InstallerUI` 建窗后立即 `update_idletasks()` + `update()` 强制首帧，减轻轻量级“双击没反应”的观感（onefile 解包延迟属打包形态限制）。

验证：`.venv\Scripts\python.exe -m compileall -q app installer tools` EXIT 0；`tools.selftest_policy`、`tools.selftest_perf_p0`、`tools.selftest_performance_monitor`（8/8，开销 0.02%）全部 PASS；优化专项 20/20 PASS；离屏界面冒烟：1200×700 侧栏自动收起、1600×1000 自动展开，六页逐个 `navigate + refresh` 无异常，设备“未就绪”状态下六页同样无异常。完整记录见 [docs/archive/v4.9.0_卡顿与布局优化.md](docs/archive/v4.9.0_卡顿与布局优化.md) 与 [docs/里程碑记录.md](docs/里程碑记录.md) M30。

## 源码运行



```powershell
.\setup.bat
.\run.bat
```

排错用 `run_console.bat`。所有项目内路径均以项目根目录为基准；打包后 `APP_ROOT` 指向 EXE 所在目录，只读资源从 PyInstaller 解包目录读取，`HCSP_HOME` 可覆盖数据目录。

## 授权与隐私

- 安装阶段只校验一次：Google 6 位动态码或固定激活码；动态码安装会写入一次性首次启动通行证，固定码安装直接写永久授权。
- 一次启动最多一个验证界面：首次启动消费通行证后不再弹授权窗口，也不显示顶部激活条；未永久激活的后续启动只出现一个授权窗口，输入 TOTP 仅放行本次运行。
- 激活码在代码中只保存 SHA-256，不保存明文；授权文件用 Windows DPAPI 保护，并绑定本机 MachineGuid + 系统盘卷序列号。
- 机器指纹只在本地计算和比对，不上传；激活后无需联网。
- TOTP 密钥必须内置在安装器中才能离线校验，因此无法做到密码学意义上的“不可提取”；当前做了拆分与异或混淆，降低随手读取的概率。
- 未做代码签名，Windows SmartScreen 可能提示“未知发布者”；这是证书问题，不是安装失败。

## 已知识边界

- 保证范围：Windows 10/11 x64、无 Python 环境；ARM64、Windows 7/8、Server 旧版未验证。
- 人脸合成模型（换脸 / 特征 / 修复 / 检测，约 1 GB）随安装包内置并写入 `Models/`；静态 ffmpeg、OBS 虚拟摄像头 DLL、Qt/OpenCV/ONNX Runtime 也全部随包。**唯一例外是 Ollama 程序与 Ollama 下载的大语言模型**：它们不随包，按需在设置页安装。用户自选/测试模型不会被打进安装包。
- 高配模型（27B/31B）与 NVIDIA CUDA 峰值校准未在高配真机验证；当前开发机为 10 GB 内存、无 NVIDIA。CUDA/TensorRT/DML 后端矩阵已执行探测，均标 `BLOCKED`，不能宣称已通过。
- 实时链路已验证静态帧/合成视频和虚拟摄像头；物理摄像头仍未接入本机复验。GFPGAN 在本机 CPU 上单张修复约 86 秒，实时模式强制关闭修复。
- ORT 基线的 P95 尾延迟在 Windows 上受系统抢占影响，个别配置出现 >10% 波动；脚本同时记录 P50，只有 P95 与 P50 同时 >10% 才判代码回归，P95 尾噪单独标记，详见基线文档。
- 云端 API 未配置真实 Key，联网链路未实测；默认自动模式在本机模型可用时优先本机，低配无 Key 时回退本机。云端模型下拉列表（`GET /models` 自动拉取 + 推荐排序）已用本机伪 OpenAI 兼容服务自检 30/30 通过（`tools/selftest_cloud_models.py`），真实厂商接口未用真 Key 跑过。
- 安装器与授权逻辑已实测：单次门禁、TOTP 首次启动通行证、固定码永久激活、卸载删除授权、重装重新验证；未做真实全新物理机测试。

## 文档

- [docs/使用说明.md](docs/使用说明.md)：普通用户操作。
- [docs/安装与授权.md](docs/安装与授权.md)：安装、TOTP、激活码、卸载与换机。
- [docs/打包与发布.md](docs/打包与发布.md)：构建、产物、兼容范围与验证记录。
- [docs/内置化与离线交付.md](docs/内置化与离线交付.md)：随包模型/工具清单、SHA256、Ollama 例外与预检命令。
- [docs/archive/v5.0.1_本地运行优化记录.md](docs/archive/v5.0.1_本地运行优化记录.md)：M35 TOTP 密钥核对、CPU 会话预热、安装器 DPI 布局、中文路径与自测隔离。
- [docs/archive/v5.1.0_启动授权与本地性能优化.md](docs/archive/v5.1.0_启动授权与本地性能优化.md)：M36 启动授权实时 TOTP 倒计时、tile 并行推理、非阻塞模型预热、任务 ETA 与磁盘压力清理。
- [docs/optimization_suggestions.md](docs/optimization_suggestions.md)：2026-12-20 本地运行优化复验（M35 14 项 + M36 8 项）、专项探针结果与第 8 次构建最终状态报告。
- [docs/archive/v5.2.0_工作台布局重构报告.md](docs/archive/v5.2.0_工作台布局重构报告.md)：M37 三区工作台 11 项优化的改前/改后、关联修复、验证与回滚。
- [docs/archive/v5.2.0_AI工作台功能验证与修正报告.md](docs/archive/v5.2.0_AI工作台功能验证与修正报告.md)：本轮真实端到端复验：多人只换 1 脸、结果裁切、AI 规划超时的根因、修正与逐项回执。
- [docs/本地模型预设与安装.md](docs/本地模型预设与安装.md)：7 个本机模型预设。
- [docs/archive/云端API自动列出模型.md](docs/archive/云端API自动列出模型.md)：云端地址+密钥验证通过后自动列出可选模型。
- [docs/手动验证清单.md](docs/手动验证清单.md)：回归与手动验收。
- [docs/进度与差距评估.md](docs/进度与差距评估.md)：已完成项与未验证边界。
- [docs/里程碑记录.md](docs/里程碑记录.md)：M1–M37 历史记录（M24 为 v4.6 画框与结果优化，M25 为发布包重建，M26 为安装器重复窗口修复，M27 为单次验证与随包人脸模型，M28 为子进程隐藏窗口、按钮防重复、卸载清虚拟摄像头注册、中间件清理与嵌入工具升级，M29 为 v4.8.0 配置/项目原子写、Qt 消息轮询、单实例管道、模型热更换代数、任务生命周期与日志脱敏，M30 为 v4.9.0 启动/切页/执行卡顿与响应式布局优化，M31 为 v5.0.1 中间产物清理接入与版本号同步，M32 为 v5.0.1 发布收尾：实时帧率基线工具、可选 onedir 打包与发布包重建，M33–M35 为独立审计、真机缺陷修复与本地运行优化，M36 为 v5.1.0 启动授权实时 TOTP、tile 并行推理、非阻塞预热、任务 ETA 与磁盘压力清理，M37 为 v5.2.0 三区工作台、舞台优先、固定操作条与全局响应式；M38–M44 为 v5.2.2 源码审计收尾、全新机验收修复与版本 bump、构建与复测修复、虚拟摄像头蓝屏修复、本地运行优化复验、TOTP 容差调整与第 8 次构建）。
- [docs/性能与画质基线.md](docs/性能与画质基线.md)：M1 帧级指标、ORT 基准、后端矩阵、实时跟踪与 GFPGAN 门禁。
- [docs/界面布局优化.md](docs/界面布局优化.md)：窗口/排版/密度与布局自测；§八为 v5.2.0 三区工作台、断点、实测与回滚。
- [docs/archive/换脸画质升级-v4.6.md](docs/archive/换脸画质升级-v4.6.md)：像素增强、更大本地模型与 GFPGAN 修复恢复。
- [docs/前后端接口文档.md](docs/前后端接口文档.md)：前端与后端统一调度接口、线程模型与配置键。
- [docs/archive/v4.8.0_优化修复方案.md](docs/archive/v4.8.0_优化修复方案.md)：v4.8.0 / M29 本地优化十二项落实与验证记录（附录保留 M28 历史）。
- [docs/archive/v4.9.0_卡顿与布局优化.md](docs/archive/v4.9.0_卡顿与布局优化.md)：v4.9.0 / M30 五个卡顿与布局场景的根因、落地项、验证与回滚。
- [docs/archive/v5.0.1_中间产物清理.md](docs/archive/v5.0.1_中间产物清理.md)：v5.0.1 / M31 中间产物清理三条接入路径、设置页开关、Windows 链路验证与回滚。
- [docs/archive/](docs/archive/)：历史专项验收文档，保留结论，不再作为当前入口。

## 开发者

夜灵

- 各类程序、软件、平台开发搭建
- 国际收款商户、POS 机定制代办
- 美区数据、发信、通道代收

Telegram：<https://t.me/lygg666>



