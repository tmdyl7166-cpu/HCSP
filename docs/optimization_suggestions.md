# 夜灵 AI Face Studio - 运行/处理/合成效果优化建议 (基于现有代码库，不改变主体功能)

> **目的**：在不破坏已有功能、不重写核心业务逻辑的前提下，通过延迟加载、缓存、自适应调度、线程/资源优化等方式提升启动速度、实时帧率、内存/显存使用率以及 UI 交互的流畅度。

## 1. 启动与首次就绪时间

| # | 建议 | 现状/依据 | 实施要点（不改功能） |
|---|------|-----------|----------------------|
| 1 | **把非必需的重工作作“后置”** | v5.2.2 已将 `ensure_vendor_assets()`, `vcam.ensure_registered()`, `cache.auto_clean()` 从 `win.show()` **之前** 移到 **之后**，分三个阶段（0 ms / 400 ms / 5 s）执行。 | • 对其它只在“首次使用时才需要”的模块（如某些体积较大的备用模型、日志清理、统计埋点）同样采用“延迟加载 + 进度提示”。<br>• 在主界面底部状态栏显示“正在后台预热…”，用户不感到卡顿。 |
| 2 | **模型热‑pre‑warm 只在需要时** | `LiveSwapper.set_source()`/`set_options()` 已经做一次一次性预热，但目前在 **每次启动摄像头页** 时都会运行。 | • 将预热改为 **懒加载**：只有当用户点击“开启实时换脸”才进行第一次预热，并在完成后把 `session` 缓存入 `ModelManager`。<br>• 若用户直接离线合成，则跳过预热，直接使用已缓存的会话。 |
| 3 | **启动时只加载“当前页面所需”的模型** | `ModelManager` 目前在 init 时会尝试加载清单中所有标记的模型。 | • 在 `ModelManager.__init__` 中把 `auto_load=False`，改为 **按需 `load_model("inswapper")` / `load_model("arcface")`**。<br>• 页面切换时再按需加载，并在卸载时调用 `release_sessions()` 释放内存。 |

## 2. 推理 / ONNX 运行时优化

| # | 建议 | 现状/依据 | 实施要点 |
|---|------|-----------|----------|
| 4 | **缓存 ORT `Input/Output` 名称** | `SwapEngine._session()` 已检测代数变化并清空 `_io_cache`（`swap.py` 402‑404），但每一帧仍会重新 `session().run()`。 | • 在 `SwapEngine` 内部保持一个 **每模型一次的 `input_name ↔ output_name` 映射**，后续帧直接用已缓存的名称传入数据，省去 `get_input_names` 的开销。 |
| 5 | **使用 pinned (page‑locked) 内存或 numpy 共享缓冲** | 目前帧在 OpenCV (BGR) ↔ ONNX (RGB) 之间通过 `cv2.cvtColor` 拷贝。 | • 在摄像头采集段使用 `cv2.VideoCapture.set(cv2.CAP_PROP_BUFFERSIZE, 1)`（已做）并尝试 `np.ascontiguousarray` 后直接传给 ORT，减少中间拷贝。 |
| 6 | **启用 ORT `intra_op_num_threads / inter_op_num_threads` 与硬件匹配** | `ModelManager._options()` 目前默认只使用 `CPUExecutionProvider`；未显式设置线程数。 | • 在 `settings` 中暴露 “推理线程数”开关（默认 = `os.cpu_count()`），并在 `ModelManager.__init__` 中传入 `providers=[("CPUExecutionProvider", {"intra_op_num_threads": N, "inter_op_num_threads": M})]`。 |
| 7 | **关闭不必要的后处理（如融合）时直接返回原帧** | `LiveSwapper` 默认 realtime 模式已经“丢最旧”，但在出现低帧率时仍会进行颜色匹配与羽化。 | • 在 `set_options` 中增加 `force_early_exit=True` 标志：当检测到单帧耗时 > 预设阈值（如 120 ms）时直接返回上一帧 `_latest`，避免多余运算。 |
| 8 | **批量处理离线任务** | 离线合成目前是“逐帧”跑 ORT。 | • 在 `JobScheduler` 离线模式下，将相邻帧打包成一个 batched ONNX `InferenceSession.run()`（ORT 支持一次性传入多个输入，形状 `(N, C, H, W)`）。<br>• 批次大小根据显存自适应（默认 4‑8），完成后再按原顺序写输出。 |

## 3. 記憶體 / 资源管理

| # | 建议 | 现状/依据 | 实施要点 |
|---|------|-----------|----------|
| 9 | **会话生命周期的精确计数与自动回收** | `ModelManager._generation` 已递增以通知 `SwapEngine` 清空输入名缓存（`model_manager.py` 592‑593），但未在异常退出时保证释放。 | • 在 `SwapEngine.run()` 的异常分支（`except Exception`) 中统一调用 `release_sessions()`，并把 `_latest` 设为上一有效帧（与 v5.2.1 记录的“异常不写入失败帧”相呼应）。 |
| 10 | **中间产物的内存上限与自动清理** | `cache.py` 已有 `clean_artifacts(days=7)`，但任务进行时可能累积大量 `segments/` 与 `sample_*.jpg`。 | • 在 `LiveSwapper` 每 N 帧（如 30 帧）检查一次缓存大小，超出阈值（如 1 GB）时调用 `clean_artifacts(days=0)` 只保留最近 2 GB，防止磁盘爆满导致卡死。 |
| 11 | **虚拟摄像头输出缓存** | `VirtualCamera` 目前每帧都写入共享内存，但若消费端（OBS）暂时未读，会阻塞推理线程。 | • 在 `_tick()` 中（`camera_page.py` 1402）已有“后台无产出时重发 `_last_frame`”的逻辑，进一步优化为 **“仅在检测到消费端已就绪（通过 `vcam.is_active()`）时才写入新帧，否则只更新元数据**；避免因消费端慢而导致主线程等待。 |
| 12 | **显存使用的软上限** | `LiveSwapper.set_options(max_side=…)` 可控制输出分辨率，但内部 ORT 会分配固定显存。 | • 在 `ModelManager` 初始化时根据 `gpu.snapshot()` 返回的显存大小，自动调整每个模型的 `session_options.memory_limit`（如果 Ort 支持），防止显存不足时的 OOM。 |

## 4. UI 与线程响应

| # | 建议 | 现状/依据 | 实施要点 |
|---|------|-----------|----------|
| 13 | **按钮防重复（`button_guard`）的冷却时长根据任务粒度自适应** | 目前固定 `cooldown_ms=800‑1000`（`support.py` 297）。 | • 在 `button_guard` 中引入 `task_aware=True` 时，根据被装饰函数的 `estimated_ms()`（从 `performance_monitor` 里读最近均值）动态调整冷却时长，避免在轻量操作上过度卡顿。 |
| 14 | **进度对话框的非阻塞显示** | 目前的错误/提示框已加入 `_DIALOG_LOCK` 防重入（`support.py`）。 | • 对长耗时任务（如 GFPGAN 修复）使用 **`QProgressDialog`** 配合 `QThread`，并在 dialog 的 `canceled` 信号中通过 `button_guard` 的 “异常立即释放” 提前终止子任务。 |
| 15 | **实时帧率在状态栏实时显示** | `PerformanceMonitor` 已记录每帧耗时到 JSON，但 UI 层未实时展示。 | • 在主窗口状态栏每秒更新一次 `fps = 1000 / avg_total_ms`（从 monitor 读取最近 100 条），让用户直观感知性能变化。 |
| 16 | **页面懒初始化的进一步细粒度** | `refresh_all()` 只刷当前可见页（`realtime.md` 146），但某些子控件仍在 `showEvent` 中做全局扫描。 | • 在 `AiPage` / `CameraPage` 的 `showEvent` 中增加 `if not self._initialized: …` 门控，并把“模型清单扫描、GPU 探测”放入 `QTimer.singleShot(0, …)` 延迟执行，避免页面弹出瞬间卡顿。 |

## 5. 合成效果 / 画质‑性能平衡

| # | 建议 | 现状/依据 | 实施要点 |
|---|------|-----------|----------|
| 17 | **自适应 `swap_boost_auto` 根据实时显负载动态调整** | 已有 `swap_boost_auto`（默认开，上限 256 / 384 / 512）但固定。 | • 在 `LiveSwapper.run()` 中每 5 s 采样一次 CPU/GPU 负载，若检测到持续 > 80%，自动将 `boost` 下调至下一级（如从 512 → 256），并在状态栏提示“因负载自动降低增强级别”。 |
| 18 | **ROI ‑ 像素增强的缓存** | v4.6 已把“贴回改成 ROI 运算”，单脸贴回从 396 ms → 80 ms（`README.md` 122）。 | • 对相同（source‑face‑id、target‑frame）的 ROI 结果做 **LRU 缓存**（大小 20‑30），避免对已处理过的小块再次做 pixel‑unshuffle / shuﬄe。 |
| 19 | **GFPGAN 门禁的二次检测** | 已有遮挡分 >0.45 跳过修复（`README.md` 85），但在某些边缘情况（半遮挡）可能仍然触发不必要的 GFPGAN。 | • 在 `occlusion.analyze_face` 后再检测 “边缘梯度变化”。若边缘变化极小，直接标记为 “no‑repair needed”，省去 GFPGAN 的 86 s/张开销。 |
| 20 | **色彩匹配的自适应强度** | 目前色彩匹配是固定参数。 | • 在 `color_match()` 中根据 “源图与目标图的整体亮度差” 与 “饱和度差” 按比例缩放匹配系数，避免在色差小的场景下过度增强（这也间接降低了融合开销）。 |

## 6. 其它微小但易实现的改进

| # | 建议 | 简要说明 |
|---|------|----------|
| 21 | **日志/崩溃前的脱敏** | `support.py` 已有 `_sanitize()`，确保在 `write_crash()` 中自动屏蔽盘符路径、授权文件名与 64 位哈希，防止敏感信息外泄。 |
| 22 | **单实例命名管道的健全清理** | `main.py` 已有 `_release_single_instance()`（最多重试 3 次），但在异常终端（如强制 Kill）可能残留。<br>• 在进程 `atexit` 注册时额外调用 `_release_single_instance()`，确保退出时 toujours 清理。 |
| 23 | **配置持久化的原子写入与校验和** | `settings.py` / `project.py` 已有 “写前 `.bak` → `.tmp` → `fsync` → `replace`” 模式，保证文件损坏时可恢复。<br>• 在 `settings.save()` 中再加一层 **校验和**（SHA‑256）写入 `.tmp`，`load()` 读取后校验一致性，若不一致自动回 `.bak`。 |
| 24 | **多语言 / 字符串常量的集中管理** | 目前部分提示文案散落在 `.py` 文件中，易导致文字与逻辑耦合。<br>• 把所有 UI 字符串抽离至 `app/resources/strings_zh.json`（或已有的 i18n 结构），便于后期维护且不会改变运行逻辑。 |
| 25 | **依赖版本锁定的自检脚本** | `requirements.txt` 已固定 `opencv‑python==4.14.0.94`、`onnxruntime==1.32.0`。<br>• 在 `tools/selftest_policy` 中新增一条 “检查已安装版本是否匹配”，若不匹配则弹出警告（不阻止运行），帮助用户避免因依赖升级导致的性能退化。

---