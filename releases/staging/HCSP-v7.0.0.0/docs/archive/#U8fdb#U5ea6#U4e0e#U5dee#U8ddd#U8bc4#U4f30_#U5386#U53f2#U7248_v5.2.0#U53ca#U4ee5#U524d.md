# 夜灵 AI Face Studio・进度与差距评估

> 日期：2026-12-13　｜　口径：只写有代码依据或真实跑过的内容；没实测的一律标 “未验证”。
> 代码规模：`app/` + `tools/` 共 150 个 Python 文件、约 32,679 行（`app/` 80 个、24,852 行；`tools/` 70 个、7,827 行；tools 含 1 个包初始化文件）。

## 一、总体结论

五层骨架（交互 / 智能 / 控制 / 执行 / 数据）已经落地，图片与短视频链路能真实跑通，AI 只有建议权、程序负责校验与执行，虚拟摄像头也已摆脱 OBS 独立工作。

原先最硬的三个缺口（视频不出声、断了不能续、不能只换指定的人）已在 2026-12-10 全部补齐并通过自测；素材分析的遮挡/运动模糊分类已在 M13 补到“抽样+事件补帧”级，M13.1 把遮挡/表情接入成片质评并支持全帧模式，M13.2 把视频返工从“分片整片重跑”推进到“帧级质量图 + 连续帧微片 + 按缺陷定向重跑”，M13.3 再把检测改为“关键帧全图 + 非关键帧光流跟踪”、返工窗口固定为 10–20 帧物理微片、续跑按帧区间回退。**2026-12-11 的 v4.3 已补齐安装器、离线 TOTP 安装门禁、固定激活码永久授权、机器绑定和卸载清授权，交付形态从“源码 + 脚本”升级为单文件 Windows 安装程序；M21 进一步把模型/设置路径全部相对化，修复模型安装进度窗、AI 预览旧路径、引擎状态、按钮反馈和实时摄像头身份不生效，并把安装阶段收敛为单次验证、首次启动直接进入。M22 / v4.4 再按 HCSP 2.0 基线完成 M1：帧级性能监控、ORT 执行模式与线程基准、Session 生命周期审查、实时/离线双策略、自适应跟踪、GFPGAN 遮挡门禁、身份多因子与回归套件；CPU 基线真实跑通，CUDA/TensorRT/DML 因本机无对应后端标 BLOCKED。M23 / v4.5 把主界面收敛为六入口，补齐 Ollama 服务拆分、AI 策略全模块审计、模型热更换竞态修复、ORT 启动引导和可重复的 M1 回归；最新空闲机复跑 8 个脚本全部 PASS。** 当前仍剩的硬边界：安装包未做代码签名、未在真实全新物理机与 Windows 10 干净镜像上复验，以及表情/遮挡仍是启发式证据。

现状可以概括为：**单条链路可用，安装与授权已闭环；演示级达标，签名与干净机器复验仍待补。**

## 二、已经落实的内容

### 1. 交互层（GUI）



* 侧边栏 6 个入口：项目概览、AI智能合成工作台、AR手动合成、成果内容、虚拟摄像头、系统设置。旧页面能力保留，`PAGE_ROUTE` 把旧 key 映射到新入口，不复制、不删除功能。

* AI 页只保留三件事：选来源照片、选目标素材、写一句话；结果区显示方案、执行日志、质量结论、定向返工、权限边界、任务台账。

* 结果区新增「诊断这次任务」：后台线程读台账，解释原因、给可操作建议，不阻塞界面。

* 虚拟摄像头页文案与状态已改为 “无需 OBS”，卡片显示 “内置虚拟摄像头已就绪”。

### 2. 智能层（Ollama）



* 语言模型默认按当前电脑配置自动选择：高配用本机模型（默认可从 Qwen3.5 2B 起步，也可在模型中心换更大预设），轻量配置优先云端 API；无云端 Key 时回退本机。模型负责理解需求、生成结构化计划、选择插件与参数；失败自动降级为规则计划并标注来源。换脸/修复始终在本机。模型中心另有 7 个官方本机模型预设（Qwen3.5 2B/4B/9B/27B、Qwen3-VL 8B、Molmo3 8B、Gemma 4 31B），可按内存/磁盘一键安装；低配仍优先云端。

* 计划必须经过策略层：插件白名单、参数模板、上下界夹紧、可疑字段拦截、执行前可用性复查。

* 诊断模块：把台账与质量结论翻译成 “问题 + 建议”，模型不可用时用规则话术；建议限定为用户界面能做的动作。

* 权限结论已代码化：AI 层没有 `subprocess / os.system / eval / exec` 入口，路径与命令字段进不了执行层。

### 3. 控制层（流水线）



* 固定阶段（AI 不自由编排）：

  `analyze_source → analyze_target/analyze_video → plan → engine_prepare → swap → blend → [restore] → evaluate → [retry_*] → export → report`

* 每阶段写入 `pipeline_*.json` 台账：状态、尝试次数、耗时、输入、输出、失败原因；换脸与融合中间图另存。

* 定向返工：清晰度→只重跑修复；边缘生硬→只重跑融合；身份不足→只重跑换脸；最多 2 次、同一动作不重复、无提升即停。

* 视频单帧偏软时只修该帧，不因个别帧重跑整段。

* 逻辑分片按分辨率自适应（720p 300 帧、1080p 200 帧、4K 100 帧），物理按 10–20 帧微片落盘；`resume_video` 续跑前逐片校验存在 / 可读 / 实际解码帧数，片尾截断只回退坏帧区间、不整片丢弃，再补剩余帧、拼片、质评、合并音轨；勾选人物时未匹配的帧原样写入；成片最后合并原音轨。

* 任务开始前检查可用内存与磁盘，任务串行排队并实时刷新位次 / 等待估算；报告自动附对比图（视频同帧）与规则诊断，启动时清理过期缓存。

* AI 页开始前校验格式 / 同一文件 / 输出可写，处理中锁定素材与人物勾选，刷新不丢已选人物。

### 4. 执行层（引擎 + 虚拟摄像头）



* 7 个统一接口插件：人脸定位（YuNet）、人脸特征（ArcFace）、人脸合成（inswapper）、人脸修复（GFPGAN）、画面融合（自研颜色 / 羽化）、视频追踪（自研 IoU / 中心距）、质量评估（相似度 + 清晰度 + 边缘 + 时序）。

* 图片链路：五人合影 5 张脸全部替换，相似度 0.884。

* 视频链路：逐帧合成 + 融合，抽 3 帧复核，输出可播放 mp4。

* 虚拟摄像头：内嵌 OBS 33.0.3 的 64 位滤镜 DLL，自研共享内存写入端，注册到当前用户（不需要管理员），DirectShow 读回画面与推送内容平均色差 1.2。

* 性能与画质基线（v4.4 / M1，v4.5 / M23 复验）：帧级 `PerformanceMonitor` 后台批量写盘；ORT Session 统一生命周期与启动前预热；实时/离线双队列、自适应跟踪、GFPGAN 遮挡门禁和身份多因子已接入主链路。

### 5. 数据层



* 项目 / 场景 / 素材 / 人物 / 输出 / 预览按目录与 id 隔离，场景之间不互相覆盖。

* 模型清单与下载（YuNet / ArcFace /inswapper/ GFPGAN），支持断点续传。

* 输出、报告、台账、日志（`Logs\app.log`、`Logs\jobs.log`）分开存放；原始素材只读。

### 6. 工程化（M28）

* 子进程统一隐藏控制台：新增 `app/core/subprocess_win.py`，`nvidia-smi`、安装器 PowerShell 等调用改走 `run()`（Windows `CREATE_NO_WINDOW`）。
* 按钮防重复：`app/core/support.py::button_guard` 为 AI 页与摄像头页主操作加冷却守卫，冷却期内只执行一次。
* 卸载清虚拟摄像头注册：`installer/uninstaller.py::_remove_vcam_registration()` 清理 HKCU 下 CLSID 与 Instance 键，消除注册表孤项。
* 摄像头采集调优：`CAP_PROP_BUFFERSIZE=1`、`CAP_PROP_FPS=30`。
* `app/core/cache.py::clean_artifacts(days=7)` 新增中间产物清理助手（**已定义，尚未接入主流程/退出钩子**）。
* 依赖升级：opencv 4.14.0.94、onnxruntime 1.32.0、pyinstaller 6.22.3；Ollama `keep_alive`/`num_predict` 改为读设置（默认 `30m` / `600`）。`dist/` 已由 M35 于 2026-12-13 00:26:39 按冻结代码重建，当前哈希见 `docs/打包与发布.md` §六。

### 7. 本地优化（M29 / v4.8.0）

* 配置与项目原子落盘：`app/core/settings.py`、`app/core/project.py` 增加写前 `.bak`、`tmp + fsync + replace`，加载损坏时自动从备份恢复；`settings.shutdown()` 在退出时强制冲刷。
* 崩溃与重入面收敛：Qt 消息处理器只在主窗口低频轮询里弹窗；异常对话框加线程锁；单实例命名管道退出清理并在残留时重试。
* 模型热更换：`ModelManager.swap_model()/rollback()` 递增会话代数，`SwapEngine` 按代数清空输入名缓存，消除旧 Session 输入名残留。
* 任务生命周期：`JobScheduler._finish()` 必清 worker，完成任务释放 launcher/opts，失败/中断保留以支持重试。
* 可维护性：画质增强统一走 `settings.get_effective_boost()`；`button_guard` 支持 `task_aware` 与异常释放；日志与崩溃文件写入前脱敏。
* 页面懒初始化：核对确认重活均在 `refresh()`/`showEvent`，`refresh_all()` 只刷当前可见页。
* 版本与验证：`APP_VERSION` 4.8.0、文件版本资源 4.8.0.0；`compileall` EXIT 0，策略/性能/监控自测全部 PASS，专项 14/14 PASS；发布包仍待重建。

### 8. 卡顿与布局优化（M30 / v4.9.0）

* 启动分阶段：`app/main.py` 把 `ensure_vendor_assets()`、`vcam.ensure_registered()`、`cache.auto_clean()` 移到 `win.show()` 之后（0ms / 400ms / 5s），授权门禁保持在前；`gpu.warm_async()` 与主窗口构造并行预热。
* 设备探测非阻塞：`app/core/gpu.py` 新增 `warm_async()` / `snapshot()` / `ready()`，状态栏、参数面板、设置页改读快照，未就绪时最多补刷 3 次（1.5s）。
* 切页重活下放：`SettingsPage.refresh()` 的 `hardware.recommendation()` 仅在设备就绪后调用；`OutputsPage.refresh()` 的 `cache.scan()` 改为 `_CacheScanWorker(QThread)` + 15s 本地 TTL。
* 执行按设备降级：`swap_boost_auto`（CPU 256 / 4GB 384 / 独显 512）、`realtime_max_side`（0=自动，CPU 480 / CUDA 720）；`swap._pixel_boost()` 与 `estimate._boost_for()` 同档，用户显式设置优先。
* 布局响应式：最小窗口 1120×720 → 1024×680；宽 `<1280` 自动收起侧栏、高 `≥880` 默认展开底部面板，`ui_nav_manual` / `ui_dock_manual` 记录用户手动选择。
* 安装器可见性：`InstallerUI` 建窗后立即强制首帧（onefile 解包延迟属打包形态限制，未做 onedir 改造）。
* 版本与验证：`APP_VERSION` 4.9.0、文件版本资源 4.9.0.0；`compileall` EXIT 0，策略 13 项 / 性能 / 监控 8/8 全部 PASS，优化专项 20/20 PASS，离屏界面冒烟六页通过；真实帧率与 Windows 专属链路仍需真机验收，发布包仍待重建。

### 9. 中间产物清理接入（M31 / v5.0.1）

* 三条接入路径：任务完成（`job_scheduler._on_done()` 起 daemon 线程）、启动 8s（`main._stage_artifacts_clean`）、退出 `finally`（`artifacts_clean_on_exit`，`--shot` 跳过）。
* 设置页：缓存卡新增两个开关 +「立即清理中间产物」；`refresh()` 改为 15s 页面级 TTL，开关回填用 `blockSignals` 防误存。
* 清理边界：只删 `Outputs/artifacts_*/**`（超期）与 `Settings/resume_*.json`（`status=done`）；`result_*` / `report_*` 与可续跑任务保留；新增 `dry_run` 供预览与自检。
* 卸载器：`--purge` 同步删除 `Projects/Models/Outputs/Cache/Settings/Backups/Logs`，修复源码模式只登记 PowerShell 延迟删除、实际残留 `Models/`（约 1 GB）的问题；并始终清理 onedir 形态的 `_internal`。
* 版本与验证：`APP_VERSION` 5.0.1、文件版本资源 5.0.1.0；`compileall` EXIT 0，专项 7/7 PASS、`selftest_ui_new` 76/76 PASS、Windows 链路 4/4 PASS（DPAPI / 通行证 / vcam / 安装卸载）；`dist/` 当时仍待重建（**已由下方 §10 / M32 于 2026-12-12 19:03 重建并复验**）。

### 10. 发布收尾三项（M32 / v5.0.1）

* **W2 实时帧率基线工具**：新增 `tools/bench_realtime.py`，按真实 `LiveSwapper` API（`set_source` / `set_options(max_side=…)` / `submit` / `poll`）预热 10 帧后采集 N 帧，输出 `fps_processed`、p50/p95/p99、`faces_per_frame`；默认写 `Cache/perf_baseline/`，`--publish` 才进 `docs/performance/realtime_fps.json`；模型/来源缺失直接 exit 3，不产出伪造帧率。本机 CPU 实测 480/720/1080 = **0.571 / 0.643 / 0.200 fps**（20/20 帧产出），CUDA 行 **PENDING**。
* **W1 可选 onedir 打包**：新增 `packaging/app_onedir.spec`（`exclude_binaries=True` + `COLLECT`）；`build_release.py --layout {onefile,onedir}`（默认 onefile）+ `_flatten_onedir()` 平铺产物；`installer.spec` 条件打包 `payload/_internal`；`app_installer.install()` 复制 `_internal` 目录树并在 `install.json` / 返回值写 `layout`；卸载器已删 `_internal`。专项 `tools/verification/_verify_w1_layout.py` **3/3 PASS**（onedir、onefile、onedir→onefile 切换；含 `_internal` 切换清理）。配套 `tools/bench_startup.py` 做启动耗时相对比较（源码本机 18.93s / 8.90s）。
* **W3 发布包重建**：pyinstaller 升到 6.22.3 后执行 `packaging/build_release.py`（默认 onefile）。M35 代码冻结后最终重建为 2026-12-13 00:26:39：`dist/夜灵 AI Face Studio 安装程序.exe` **1,191,285,305 字节**，SHA256 `f0946f8fc8b701fba8e9e83d68b2ecd2f40d08122745c4c84a5c295ebb9da76b`（与 `dist/SHA256.txt` 一致）；主程序 167,934,477 B / 卸载器 10,910,725 B，文件版本均 **5.0.1.0**。`tools/verification/_verify_w3_release.py` **5/5 PASS**；M35 最终重建后 onefile（含安装到 `%LOCALAPPDATA%` 的安装版）`--shot` 出图并正常退出，最终包按永久码安装后 `license.dat` 666 B；onedir 为 M32 留档，未随 M35 重建，需 `--layout onedir` 重新构建后再用。另按冻结代码重建 onedir 主程序（exe 6,411,359 B + `_internal/` 310 文件 / 432,892,796 B）；`tools.bench_startup` 实测源码 / onefile / onedir 中位 **11.41 / 17.29 / 7.84 s**（含固定 5s 等待），onefile 解包开销约 9.4 s。**新包安装器 GUI 全流程未重复实测**，`dist/` 保持 onefile 交付。

## 三、实测证据




| 检查              | 命令                                                       | 结果                                                            |
| --------------- | -------------------------------------------------------- | ------------------------------------------------------------- |
| 界面冒烟            | `tools.smoke_test`                                       | 18/18                                                         |
| AI 页端到端         | `tools.selftest_ai_page`                                 | 12/12（含权限边界、台账、诊断按钮）                                          |
| 策略层             | `tools.selftest_policy`                                  | 14/14（命令 / 路径拦截、越界夹紧、无命令入口）                                   |
| 流水线 / 返工 / 质量   | `tools.selftest_pipeline`                                | 20/20                                                         |
| 任务诊断            | `tools.selftest_diagnose`                                | 7/7（规则 + AI 两条路径）                                             |
| 虚拟摄像头           | `tools.selftest_vcam` / `selftest_vcam_app` / `selftest_chrome_vcam` | DirectShow 枚举 `OBS Virtual Camera`；1280×720 读回；真实路径色差 0.4；Chrome `getUserMedia` 读到左红右蓝 |
| 图片真实链路          | `tools.selftest_ai`                                      | 5 脸、相似度 0.884，开修复时约 2.5 分钟                                    |
| 视频链路            | `tools.selftest_pipeline`（4 帧）                           | `identity_min 0.802 / identity_std 0.002 / flicker 2.44`      |
| 质量指标标定          | 同 pipeline                                               | 正常融合 `0.137/0.601`，硬贴 `0.993/0.974`                           |
| 优化单元            | `tools.selftest_opt`                                     | 32/32（单次检测、向量复用、来源只准备一次、阈值、分片完整性、视频分析、自适应分片、SHA256、显存探针、峰值内存） |
| 素材分析专项          | `tools.selftest_analysis`                                | 17/17（遮挡类型、全局/主体/叠加模糊、事件补帧、1080p 1.9–3.1s/720p 1.4–1.6s、报告字段） |
| 质评表情/遮挡/全帧      | `tools.selftest_quality`                                 | 5/5（口罩 0.41、夸张口型 0.538、1080p 100 帧逐帧明细 178.4s） |
| 微片级返工          | `tools.selftest_micro`                                   | 22/22（100 帧中 5 帧坏、10 帧窗口、其他 9 个微片 SHA256 不变、微片 4.86s vs 整片 260.25s、两轮无提升停止、音轨 4.00s→4.00s） |
| 分片级返工           | `tools.selftest_rework`                                  | 12/12（只改第 2 片，其他分片 SHA256 不变，拼片 12 帧）                         |
| 检测跟踪 / 微片 / 帧区间续跑 | `tools/selftest_tracking`                          | 14/14（120 帧全图 15 次=12.5%、单帧 23.7ms）；`--full200` 19/19（真实 200 帧落盘 10 个 20 帧微片，只改含第 150 帧的第 8 片，其他 180 帧 SHA256 不变；截断 30→27 帧保留 3 区间） |
| 自动分片返工链路        | `tools/selftest_retry_auto`                              | 11/11（新链路优先 `retry_micro`，只重跑 1 个微片窗口/1 个不合格帧；无 `retry_restore`，成片仍 12 帧）           |
| 单帧耗时基准          | `tools.bench_stages`                                     | detect 125 ms；5 脸 swap 9.16 s；带修复 65.5 s；单帧质评 545 ms          |
| 断点续跑 / 按人物 / 音轨 | `selftest_resume` / `selftest_person` / `selftest_audio` | 17/17（含坏片回退） / 9/9 / 14/14                                    |
| 队列 / 报告 / 界面细节  | `selftest_serial_queue` / `selftest_cancel` / `selftest_ui_new` | 3/3 / 10/10 / 46/46 |
| 硬件分档 / 自动推荐     | `selftest_hardware` / `selftest_auto_provider`             | 18/18（8 组分档 + 实机 + ONNX 运行库）/ 11/11（迁移 + 保存 + 回退）             |
| 本机模型预设 / 安装     | `selftest_ai_presets` / 模型中心真机安装                     | 22/22（7 个官方 tag、内存/磁盘判定、Molmo3 平台限制、推荐）；2B 真实下载 2.7 GB、界面安装启用通过 |
| 安装器 / 离线授权       | `installer.app_installer` / `app.core.licensing` / 打包安装器 CLI | TOTP 正确安装 rc 0、错误 rc 2；激活码正确/错误；卸载删授权；重装重新要求授权；v4.4 打包安装器 180,922,873 字节，SHA256 `d478a4c0ece80571a87847c635c5f4a84dea34aecc0cfa3fd2d01951eac51107`；界面含双输入框与「验证并安装」 |
| M1 性能 / Session / 跟踪 / 门禁 | `tools.run_m1_regression` | PASS（8 个脚本，2026-12-11 空闲机复跑）：监控 8/8、Session 6/6、身份 7/7、GFPGAN 4/4、自动降级 12/12、实时 12/12（P95 57.6ms）、CPU PASS、ORT 8 组 `PASS_WITH_WARNINGS`（回归 0、尾噪 1）；CUDA/TensorRT/DML BLOCKED。本次证据在 `Cache/m1_regression/`，未覆盖已发布基线 |

## 四、还没落实的内容（按优先级）

### P0・不补就不能算交付



1. ~~视频没有音轨。~~ **已补齐（2026-12-10）**：随包 `imageio-ffmpeg`（ffmpeg 9.0.2）由 `app/core/audio.py` 解析，`run_video` 在质评 / 返工之后新增 `audio_mux` 阶段，画面 `-c:v copy`、音轨转 AAC、`-shortest` 对齐；原片无音轨或无 ffmpeg 时在台账与报告里写明原因并输出无声。实测 `tools/selftest_audio` 14/14（含无声判定、合并时长 6.0→5.99s、无 ffmpeg 降级、端到端 6 帧带音轨、台账含 `audio_mux`）。

2. ~~没有断点续跑。~~ **已补齐（2026-12-10，M13.3 细化到帧区间）**：`run_video` 按分辨率自适应记录 `segment_frames`，物理按 10–20 帧微片写 `seg_XXXX.mp4` 并原子更新 `resume_<stamp>.json`；`resume_video` 先逐片核对实际可解码帧数，片尾截断只把 `done_frames` 回退到最后一个可解码帧（后续帧重算），完全坏片才丢弃该片及之后；再拼片→质评→音轨→报告；AI 页新增「继续上次未完成任务」。实测 `selftest_resume` 17/17：杀进程后 `done=12` 可续；再把最后一片截成 0 字节，续跑丢弃 1 片后仍补齐 24 帧（不丢不重），报告与续跑台账齐全；`selftest_tracking` 另验证 30 帧末片只可解 7 帧时断点=27、保留 3 个帧区间。

### P1・明显影响可用性与真实感



1. ~~AI 链路不能按人物选择。~~ **已补齐**：`Plan.target_person_ids` 由程序侧写入，`assistant` 读人物缩略图取 ArcFace 向量、逐帧检测 + 余弦比对（阈值 0.42），未匹配的帧原样写入；AI 页人物卡片可勾选。实测 `tools/selftest_person` 9/9（选中人物相似度 0.22→0.86，其余人脸与来源差异 <0.03，脸数不变）。

2. ~~没有备用引擎与失败降级。~~ **已补齐**：`restore_faces` 单脸 GFPGAN 失败自动降级 USM 锐化，结果与台账标注 `fallback/note`；`registry.health_report()` 输出 7 插件的可用性 / 版本 / 许可 / 备选，界面插件提示也带版本。实测 `tools/selftest_fallback` 8/8（模拟 5 脸全失败仍出图并标注）。

3. ~~没有资源调度。~~ **已补齐（内存 + 磁盘 + 显存 + 严格单任务）**：`app/core/resources.py` 按分辨率估算视频内存（720p 约 750 MB、4K 约 1.2 GB），检查输出磁盘剩余（按目标体积 ×4 估算）；有 NVIDIA 显卡时用 `nvidia-smi` 读空闲显存，CUDA 推理才准入（本机 CPU 推理自动跳过）。`JobScheduler` 固定 `MAX_CONCURRENT=1`，只取队首、按提交顺序执行，队列等待估算把当前任务剩余 + 前面每个排队任务算入；任务状态持久化，重启只标“已中断”不自动重跑。实测 `tools.selftest_serial_queue` 3/3、`selftest_cancel` 10/10、`selftest_vram` 27/27（1 项真机 SKIP）；真实 GPU 未实测。

4. ~~素材分析偏浅。~~ **已补（抽样 + 事件补帧）**：`analyze_video` 在 6 帧基础上按遮挡骤增/模糊类型变化补帧（最多 12 帧），输出 `occlusion_ratio`、`occlusion_types`、`occluded_frames`、`motion_blur_type`、`blur_frames`、`analyzed_frames`；遮挡用五点关键点 + 肤色掩膜，模糊用全图/脸区 Laplacian 差 + Farneback 一致性区分全局/主体/叠加。实测 `tools/selftest_analysis` 17/17：60 帧视频第 24–32 帧涂下半脸，输出遮挡占比 0.25、帧号 [25,27]；90 帧“正常→主体糊→全局糊”判 mixed；1080p 热态 1.9–3.1s、720p 1.4–1.6s。**仍未做**：全片逐脸区间、真实抖动/跑动标注集（当前准确率证据仅合成样本）、手/头发/口罩的语义区分。

5. **质量维度不全（已补表情/遮挡与全帧）。** ~~视频时序只在抽样 3 帧上算~~ 已改为按整段均分、长视频最多 9 帧、必含最后一帧，并记录最差样帧位置与逐帧明细；素材过糊 / 脸过小时阈值 0.45→0.38 并写进报告。M13 把遮挡/运动模糊作为素材风险提示接入规划与报告；M13.1 进一步在 `evaluate_quality/evaluate_sequence` 增加 `expression`、`occlusion` 维度，`quality_mode=sample/full` 支持全帧逐帧明细，并按 `bad_frame_runs` 输出不合格帧区间供微片返工。**边界**：表情是五点纹理代理，不识别喜怒哀乐；遮挡仍是肤色启发式，未做手/头发/口罩语义区分；全帧最多 600 帧。

5.1. ~~视频返工在分片内仍整片重跑。~~ **已补齐（M13.2 + M13.3）**：质评后生成帧级质量图，把连续不合格帧扩成 10–20 帧微片，只对选中帧执行对应步骤（`identity/occlusion/expression → swap+blend`、`sharpness → restore`、`seam/edge/flicker → blend`），未选中帧原样复用；物理按 10–20 帧落盘，返工只替换含问题帧的那 1 个微片，其他微片 SHA256 不变；同一微片最多两轮，第二轮 `abs(after-before)<0.01` 写入 `blocked_micro` 并建议换源素材；音轨仍从原片一次合并。实测 `tools.selftest_micro` 22/22：100 帧里 5 帧坏，帧图 100 条、10 帧窗口、9 个非问题微片 SHA256 全不变、微片 4.86s vs 整片 260.25s、音轨 4.00s→4.00s。**边界**：抽样模式只补算出问题的分片；`restore_wanted=True` 仍走整段修复；真实遮挡/表情标注集未建。

### P2・工程化与体验



1. ~~诊断结果不会自动写进报告，需要用户手动点一次。~~ **已补齐**：`_write_report` 自动调用 `diagnose.explain`（规则路径，不阻塞），报告与 JSON 均含「自动诊断」；实测 `tools/selftest_report` 15/15。

2. ~~没有临时文件清理策略，~~`Cache` 目录\~\~ 会随使用持续增长。\~\~ **已补齐**：`app/core/cache.py` 启动时清理 30 天前临时文件（示例素材 / 模型 / 摄像头目录白名单保护），设置页有「立即清理缓存」与体积统计；实测同一自测 10/10。

3. ~~没有安装包与签名。~~ **安装包已补齐（2026-12-11，v4.3）**：PyInstaller onefile 安装器已产出，内置 TOTP 安装门禁、固定激活码永久授权、DPAPI + 机器绑定和卸载清授权；源码级与打包级安装/激活/卸载/重装流程均已实测。**署名仍未做**：EXE 未做代码签名，全新机器首次运行仍可能触发 SmartScreen “未知发布者”，需要手动“更多信息 → 仍要运行”；这一点不能算已完成。

4. ~~没有模型完整性校验。~~ **已补齐**：`models.verify_models()` 按 SHA256 校验已安装模型，首次记录基准、之后能发现替换 / 损坏；设置页新增「校验模型文件」。本机 4 个模型已记录并复验一致。

5. ~~报告没有前后对比图，只有数字与路径。~~ **已补齐**：`_comparison_sheet` 生成「来源 / 处理前 / 处理后」三栏对比图，视频用质评样本的同一帧（记录帧号），临时帧写入 `artifacts_*`；报告另有指标说明、阶段耗时占比、进程峰值内存、成片自检与诊断建议。实测同一自测 15/15。

## 五、还可以优化的方面（非必须，按收益排序）



1. ~~跳帧检测 + 跟踪复用~~ **已实测并落地（M13.3）**：原先 `bench_stages` 显示检测 125 ms/帧、五人换脸 9.16 s/帧，判断“检测占比小”而未做；M13.3 仍把逐帧全图改为关键帧（每 8 帧/场景切换）+ 非关键帧五点 LK 光流，跟丢/置信度<0.4 立即重检测。实测 120 帧全图只 15 次（12.5%，减少 87.5%），单帧检测+跟踪 23.7 ms；因为换脸仍占大头，不宣称整条视频成倍变快。

2. ~~只处理选中人物 ROI~~ **已落地一部分**：按人物模式不再每帧检测两次，未选中帧直接原样写入；真正的 “只换人脸框区域” 仍受融合 / 修复整帧接口限制，未改。

3. ~~按人物 / 按镜头抽样质评~~ **已补齐**：按整段均分、长视频最多 9 帧、必含最后一帧，记录最差样帧位置；不再固定前 3 帧。

4. ~~阈值自适应~~ **已补齐**：清晰度 <40 或最小脸占比 <4.5% 时 0.45→0.38，报告写明原因。

5. ~~报告增强：前后对比缩略图、诊断建议、失败步骤高亮。~~ ✅ 对比图、诊断、阶段耗时、峰值内存、成片自检已入报告；失败步骤高亮仍未做。

6. ~~插件能力卡补全：版本、许可、备选路径。~~ ✅ 已进 `health_report()`；~~模型哈希~~ 已补 SHA256 校验；显存占用只在预检里读，未进健康卡。

7. ~~队列显式化：明确并发上限、排队位置、预计剩余时间。~~ ✅ 已改为严格单任务：同一时刻最多 1 个实际任务，按提交顺序执行，队首资源不足时等待而不跳过；排队位次与串行 ETA 已做。

8. ~~分片级返工~~ **已补齐**：不达标样帧定位到分片，只带修复重跑那几片并原子替换，其他分片字节不变；`selftest_rework` 12/12、`selftest_retry_auto` 11/11。M13.2/M13.3 进一步把返工粒度降到 10–20 帧物理微片：`selftest_micro` 22/22（5% 坏帧、10 帧窗口、其他 9 个微片 SHA256 不变、4.86s vs 260.25s）。

9. ~~**AI 多轮规划 / 方案预览**~~ **已补齐（M13.4）**：`app/ai/replanner.py` 把失败阶段/原因/质量指标/已尝试参数收敛成 `FailureFacts`；`planner.replan` 优先本地/云端模型、模型不可用走规则，生成的新计划仍过 `policy.validate_plan`。`run_image`/`run_video` 外层最多 2 轮重规划，成功且 `verdict=pass` 才跳出；同一动作连续失败 2 次停止并写“已尝试方案 + 建议用户操作”。GUI 第一次点“预览方案”只分析+规划，显示可读方案与折叠 JSON，用户可改 `threshold`/`feather`，再点“确认并执行”；执行中可安全取消。GFPGAN 缺失/崩溃时重规划为 `restore_faces.usm=true`，报告标注 USM 降级。实测 `selftest_replan` 20/20、`selftest_ai_page` 19/19、`selftest_cancel` 10/10。**边界**：执行中“暂停后改指令再规划”、批处理、时间轴任意帧预览仍未做；重规划是“失败后重跑修正计划”，不是同一进程内无缝暂停/恢复。

## 六、与最终要求的差距对照



| 最终要求                                     | 现状                                                              | 差距                                                                                                 |
| ---------------------------------------- | --------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| GUI 统一管理项目 / 场景 / 素材 / 任务 / 预览 / 结果      | 11 页全部可用                                                        | ✅ 达标                                                                                               |
| 项目与场景数据隔离                                | 目录 + id 隔离                                                      | ✅ 达标                                                                                               |
| 素材分析（时长 / 帧率 / 人脸 / 角度 / 清晰度 / 遮挡 / 运动）  | 元信息、人脸数、最小脸、清晰度、人数、运动量、侧脸占比、糊帧占比、遮挡占比/类型、全局/主体/叠加模糊类型与帧号、事件补帧（6–12 帧） | ◐ 仍是抽样+事件补帧，不是逐帧全量；遮挡为“疑似”启发式，真实场景准确率未建标注集 |
| AI 调度中心（理解→结构化任务→建议→解释日志→报告→失败分析）        | 规划、校验、诊断、报告；执行前 JSON 方案预览；失败后最多 2 轮证据重规划；同一动作连续失败 2 次停止 | ◐ 不是无限多轮对话；执行中暂停/改指令未做；重规划是失败后重跑修正计划，不是同进程热改 |
| 专业引擎插件化、统一接口、可替换                         | 7 个插件、统一 `describe/available/run`、健康卡带版本 / 许可 / 备选；模型 SHA256 校验 | ◐ 无热插拔的模型版本管理（需重启加载）                                                                               |
| 把 6 个开源仓库 “内嵌进程序”                        | 采用等价 ONNX 管线：InsightFace 模型、inswapper、GFPGAN                    | ◐ FaceFusion (AGPL)、CodeFormer (S-Lab 非商用)、RestoreFormer、ComfyUI-ReActor **未内嵌**（许可取舍，不是能力等价就万事大吉） |
| 视频流水线（读取→预处理→检测→追踪→匹配→合成→融合修复→重建→检查→归档）  | 阶段固定、台账完整、10–20 帧微片续跑、按人物匹配、音轨合并、成片自检、微片级返工 | ◐ 跟踪帧关键点由光流预测，快速转头/遮挡可能偏，靠质评兜底；未建立跟踪 vs 检测的人脸对齐人工标注集 |
| 质量评估（一致性 / 清晰度 / 边缘 / 光照 / 表情 / 时序 / 遮挡） | 身份、清晰度、边缘融合、时序漂移、闪烁；表情五点代理一致性、逐帧遮挡率/类型/框；抽样默认最多 9 帧，关键帧补充；`quality_mode=full` 逐帧明细与不合格帧区间 | ◐ 表情是代理指标不是语义分类；遮挡/模糊类型仍是启发式；全帧上限 600 帧，真实表情/遮挡标注集未建 |
| 不合格按步骤返工，有次数与阈值上限                        | 图像三步定向返工；视频帧级质量图 + 10–20 帧物理微片，只重跑选中帧的对应步骤，未选中帧/其他微片复用；同一微片两轮无提升停止并建议换素材 | ◐ 抽样模式只补算出问题的分片，不做全片逐帧扫描；`restore_wanted=True` 仍走整段修复；真实遮挡/表情标注集未建 |
| 数据 / 模型 / 环境管理（显存监控、队列、日志、清理、断点）         | 内存 / 磁盘预检 + 显存探针 + 严格单任务队列 + 串行 ETA + 日志 + 缓存引用保护 + 断点续跑            | ◐ GPU 显存准入未在真机验证；调度规则已固定为单任务 |
| AI 不得直接控制电脑、无命令执行权限                      | 策略层 + 执行前门禁 + 静态审计                                              | ✅ 达标                                                                                               |
| 不依赖 OBS，自主虚拟摄像头                          | 内置滤镜 + 共享内存 + HKCU 注册                                           | ✅ 达标（仅 64 位）                                                                                       |

## 七、建议的下一阶段（按顺序，每项都有验收口径）



1. ~~音轨～～～～：随包 ffmpeg，~~`run_video`\~\~ 输出后合并原音轨。\~\~ ✅ 已完成（`app/core/audio.py`，验收 14/14）。

2. ~~断点续跑：台账增加阶段产物与 `resume` 入口。~~ ✅ 已完成（M13.3 细化到帧区间：10–20 帧物理微片 + 截断只回退坏帧，验收 17/17）。

3. ~~按人物选择～～～～：AI 计划增加 ~~`target_person_ids`~~，界面把勾选传入。~~ ✅ 已完成（验收 9/9）。

4. ~~备用引擎～～～～：修复失败切备选；插件健康检查。~~ ✅ 已完成（单脸降级 + 健康卡，验收 8/8）。

5. ~~资源与队列～～～～：内存预检 + 串行队列 + 预计时间。~~ ✅ 内存预检与排队位次已完成（验收 9/9）；显存准入待做。

6. ~~质量补维：引入 68/106 点关键点模型评估遮挡与表情~~ **已用现有 YuNet 五点 + 肤色/纹理代理完成（M13.1，5/5 专项自检）**；若后续需要真实表情类别，再评估轻量 FER ONNX 的体积与速度，当前不默认引入。

7. ~~**性能**：跳帧检测 + 跟踪复用，跑同一段视频做前后耗时对比，再决定是否默认启用。~~ ✅ 已完成（M13.3）：120 帧全图 15 次、单帧 23.7ms；`selftest_tracking` 14/14。

## 八、复验命令



```
.\.venv\Scripts\python.exe -m tools.smoke_test
.\.venv\Scripts\python.exe -m tools.selftest_policy
.\.venv\Scripts\python.exe -m tools.selftest_pipeline
.\.venv\Scripts\python.exe -m tools.selftest_audio
.\.venv\Scripts\python.exe -m tools.selftest_resume
.\.venv\Scripts\python.exe -m tools.selftest_person
.\.venv\Scripts\python.exe -m tools.selftest_fallback
.\.venv\Scripts\python.exe -m tools.selftest_queue
.\.venv\Scripts\python.exe -m tools.selftest_report
.\.venv\Scripts\python.exe -m tools.selftest_ui_new
.\.venv\Scripts\python.exe -m tools.selftest_opt
.\.venv\Scripts\python.exe -m tools.selftest_rework
.\.venv\Scripts\python.exe -m tools.selftest_retry_auto
.\.venv\Scripts\python.exe -m tools.bench_stages
.\.venv\Scripts\python.exe -m tools.selftest_diagnose
.\.venv\Scripts\python.exe -m tools.selftest_ai_page
.\.venv\Scripts\python.exe -m tools.selftest_vcam
```

## 九、v5.0.1 收尾结论（M33，2026-12-12）

- **代码层**：第二轮独立审计新增 1 个 P2（`clean_artifacts` 找错续跑台账目录）与 3 个 P3（启动清理阻塞 GUI、onedir→onefile 残留 `_internal`、验证脚本副作用），全部修复并复验；专项与回归 FAIL 0。
- **发布包**：代码冻结后按默认 onefile 重建，体积、SHA256 与 W3 5/5 见 `docs/打包与发布.md` §六。
- **新增文档**：`docs/项目健康报告_v5.0.1.md`、`docs/第二轮独立审计报告_v5.0.1.md`；`docs/手动验证清单.md` §13 为发布前真机验收表。
- **仍未验证（外部条件）**：安装器 GUI 全流程、干净 Win10/11 虚拟机、物理摄像头链路、CUDA/TensorRT/DML 帧率、代码签名、完整 onedir 安装器。所需条件与判定规则见审计报告 §6。
- **结论**：代码层可发布，可进入真机验收；上述真机项完成前不建议大规模推送生产环境。

## 十、v5.1.0 启动授权与本地性能优化（M36，2026-12-13）

- **启动授权**：`ActivationDialog` 增加 30 秒 TOTP 倒计时（250 ms 刷新、最后 5 秒红色提示），不显示密钥或当前动态码；安装器只显示倒计时，窗口高度 690→710。门禁顺序保持“永久授权 → 一次性首次通行证 → 每次启动 TOTP/固定码窗口”。
- **本地性能**：`SwapEngine._run_tiles()` 默认并行（`perf_parallel_tiles` 可关，最多 4 线程，索引回填、串行回退）；模型预热移到 `MainWindow._PrewarmWorker`（QThread，6 秒后执行，状态栏反馈，`--shot`/offscreen 跳过）；`JobScheduler.job_eta()` + 任务页第 7 列「预计完成」；磁盘可用空间低于 `artifacts_min_free_gb`（默认 2 GB）时强制清理中间产物，最终结果不动。
- **版本与发布**：`APP_VERSION` 5.1.0、文件版本资源 5.1.0.0；2026-12-13 01:39:26 重建 `dist/夜灵 AI Face Studio 安装程序.exe` **1,191,288,681 字节**，SHA256 `29e2bafc47a62212d4d115560afbf537a31f1e788899cae157857728325233eb`（与 `dist/SHA256.txt` 一致）；主程序 167,937,900 B / 卸载器 10,910,914 B；W3 **5/5 PASS**；frozen onefile `--shot` 出图 105,867 B、退出码 0。
- **验证**：`compileall` EXIT 0；`selftest_policy`、`selftest_perf_p0`、`selftest_serial_queue` 全部 PASS；`selftest_performance_monitor` 8/8；`selftest_ui_new` 76/76；TOTP API/授权窗口、任务 ETA、磁盘压力清理、tile 串行/并行等价、预热线程内联检查全部 PASS。
- **仍未验证**：安装器 GUI 全流程、真实全新物理机、整片 tile 并行吞吐 A/B、低磁盘真机触发、onedir 完整安装器；发布包保持 onefile 交付。

## 十一、v5.2.0 工作台三区布局与全局响应式（M37，2026-12-13）

- **三区外壳**：新增 `app/ui/studio.py`（`StudioShell` / `StudioActionBar` / `StagePanel` / `rail_host`），AI、AR、虚拟摄像头统一为「左输入栏 + 中央主舞台 + 固定操作条」；窄屏只改布局方向与栏宽，不重建控件。
- **舞台优先**：`STUDIO_STAGE_MIN_H=460`；左栏独立滚动（360/340/320，横向滚动条关闭），信息卡不再挤压 2:3 画框。1440×900 实测画框：AI 766×396、AR 780×522、摄像头 780×542；三页页面级纵向滚动为 0。
- **全局响应式**：参数面板默认收起，仅 ≥1500 宽且未手动干预时自动展开；侧栏 <1280 折叠；底部 Dock 不再自动展开；主窗口 `resizeEvent` 80ms 防抖。
- **验证**：`selftest_ui_layout_v2` 56/56、`selftest_layout_fit` 181/181、`selftest_ui_new` 76/76、`selftest_ai_page` 19/19（修正后真实推理 20.3s、5 人全换、质量 pass 0.886；冷启动更久）；`selftest_realtime` 10/10 帧链路正常、`selftest_vcam_app` 读回 1280×720 色差 0.4。
- **发布包**：`APP_VERSION` 5.2.0、文件版本资源 5.2.0.0；2026-12-13 03:02:32 重建 `dist/夜灵 AI Face Studio 安装程序.exe` **1,191,298,800 字节**，SHA256 `b9e2477c1036a7c39271f57c09606de09d3d81e57f4f1b0d3ca1f72a7ee18083`（与 `dist/SHA256.txt` 一致）；主程序 167,948,196 B / 卸载器 10,910,959 B；`_verify_w3_release.py` **5/5 PASS**；frozen onefile `--shot` 退出码 0、出图 1920×883（111,426 B，字节数随窗口记忆变化）。
- **未验证**：真实 1366×768 / 4K 物理屏人工点检；<860 窄屏由 `set_compact` 强制验证（窗口最小宽 1024）；安装器 GUI 全流程仍按 §13 真机表。
- **详细记录**：`docs/界面布局优化.md` §八；手动验收 `docs/手动验证清单.md` §15。

## 十二、v5.2.0 AI 工作台功能修正（2026-12-13 复验）

- **多人只换 1 脸**：旧规则在 `people>1` 时自动 `only_largest=True`，与 `swap_all=True` 冲突；5 人合影台账 `swap faces=1`。已统一 `normalize_swap_scope()` 与执行层 `_only_largest()`，修正后 `swap faces=5`。
- **结果显示裁切**：720×1080 + `fill` 会把 1600×900 横图左右裁掉；AI/AR 主画框与缩略图改 `fit`，结果完整显示，切页后保留最后输出。
- **AI 规划慢**：旧链路可卡 161 秒；新增 `ai_plan_timeout=30s`，超时回退规则。官方 `selftest_ai_page` 复跑 19/19；热态 34.6 秒、冷态 224.7 秒（预览 107.7s / 执行 9.0s，受本机模型加载与磁盘状态影响）。
- **复验**：`tools/verification/_verify_ai_workbench.py` 16/16、`_verify_ai_video.py` 5/5（6 帧×5 人=30 次换脸）、`_verify_ar_manual.py` 5/5、`selftest_video_ai` 9/9、`selftest_policy` 通过、`selftest_ui_new` 76/76、`selftest_ui_layout_v2` 56/56、`selftest_layout_fit` 181/181。
- **未验证**：真实物理屏、GPU 后端、安装器 GUI 全流程、云端 Key、`selftest_person` 项目夹具；本轮源码修正尚未重新打包。
- **详细记录**：`docs/v5.2.0_AI工作台功能验证与修正报告.md`。







