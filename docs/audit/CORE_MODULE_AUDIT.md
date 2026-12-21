# 核心模块审计（CORE_MODULE_AUDIT）

**范围**：`app/core/*`（62 个模块，约 13k 行）
**方法**：逐个读取输入/输出/调用关系/异常路径；重点看线程、资源释放、路径与配置一致性。

---

## 一、媒体与人脸链路

| 模块 | 真实职责 | 输入 → 输出 | 结论 |
| --- | --- | --- | --- |
| `faces.py` | 检测（OpenCV DNN SSD，缺模型降级 Haar）、人物聚类、大头照裁剪、`TrackedDetector`（关键帧全图 + LK 光流） | 帧 → `FaceBox` / `TrackedFace` | 保留。`TrackedDetector` 状态仍为 init/tracking/holding/lost/recovered，v6.3.0 起其状态**不再**决定换脸可用性 |
| `tracking.py`（新） | 显式 7 状态跟踪状态机、多目标隔离、身份再确认、置信度衰减、超时重置、恢复平滑 | 观测人脸 → active/held + 转换日志 | 新增，13 项单测 |
| `swap.py` | ONNX 会话、ArcFace 特征、inswapper 推理、对齐模板、身份校验、修复 | 帧+来源 → 换脸帧 | 保留（未重写）；`_emap = np.load(...)` 默认 `allow_pickle=False`，安全 |
| `landmarker.py` / `face_parsing.py` / `occlusion.py` / `illumination_match.py` / `upscaler.py` / `sam2_segmenter.py` | 关键点、解析、遮挡、光照、超分、SAM2 | 帧+框 → 指标/掩膜 | 保留；缺失模型时均返回不可用原因，不伪造结果 |
| `quality_assessment.py` | 8 维质评 + A/B/C/D + 五阶段报告 | 帧 → 质量报告 | 保留，被 `engines/registry.evaluate` 与 `assistant` 复用 |
| `temporal_smoothing.py` | 单/多人脸 EMA 平滑 | box/lm → 平滑 box/lm | **修复**：`alpha=0` 时被运动自适应抬到 0.15（`selftest_temporal` 失败根因）；改为目标值 `min(a, 0.15)`，并新增可选 `alpha` 覆盖（供恢复期收敛） |
| `realtime.py` | `TemporalFuser`、`LiveSwapper`（QThread）、`VirtualCamera` | 帧 → 换脸帧/虚拟摄像头 | **修改**：接入 `TrackingStateMachine`；预览新增字段；`stop()` 释放状态机与参考帧 |
| `video_write.py` / `audio.py` | ffmpeg/libx264 写入、探测、拼接、混音（无 ffmpeg 降级 mp4v/无声） | 帧/文件 → 视频/音轨 | 保留；`release()` 失败会删除半成品并抛错 |

## 二、任务与调度

| 模块 | 问题 | v6.3.0 处理 |
| --- | --- | --- |
| `task_status.py`（新） | 状态字符串分散在 5 处，容易出现“UI 与调度器理解不一致” | 统一 8 个规范状态 + 别名归一化 + `from_stage()` |
| `task_state.py` | 持久化只存可序列化字段（正确）；`options_from_dict` 按字段名过滤（新增字段兼容） | 引用统一状态；`priority` 随任务持久化 |
| `jobs.py` | 视频导出：单文件顺序写、取消即丢弃全部进度、无输出校验、无法续跑 | 改为分段编码 + 每段落盘 + 取消保留断点 + 分段/成片双重校验；`JobOptions` 新增 `resume/segment_frames` |
| `job_scheduler.py` | 只有 FIFO；无优先级/暂停/恢复 | 新增 `priority`（稳定插入，同优先级 FIFO）、`pause/resume/prioritize`；运行中任务**明确不支持**抢占式暂停 |
| `scheduler.py` | 智能调度决策（纯函数） | 保留（`decide/parsing_needed/illumination_decision` 有单测） |
| `scheduler.py` / `jobs.py` 资源门禁 | 内存不足时 `_run_with_replan` 会失败重试 | 审计确认：这是**环境条件**，测试运行器新增 `memory` 前置条件避免并发压测误判 |

## 三、模型管理

- `models.py`：清单 `MODEL_ITEMS`（yunet/arcface/inswapper/gfpgan）+ 许可清单 + `is_installed`
  （**只按文件体积 ≥92% 判断**，不校验哈希 —— 设计上由 `model_manager.verify_file` 在加载时做哈希）。
- `model_manager.py`：版本清单、SHA256 校验、会话缓存、热更换、失败回滚、事件日志；
  `verify_file` 先查缓存 `(path, size, mtime)` 再算哈希（正确，避免每次加载都读 500MB）。
- `model_download.py`：生成模型下载（`.part` 续传、SHA256 校验、manifest、硬件检查）。
- `model_install.py`：本地 ONNX 导入（先登记 → 建会话校验 → 失败撤销登记）。
- **重复管理**：三处各自维护“文件在哪/是否装好”，但职责不重叠；v6.3.0 新增
  `model_service.py` 统一对外（`registry/status/verify/install/download/upgrade/rollback/uninstall/
  check_dependencies/available`），旧入口不改。
- 审计发现：
  - **M-1（P2）**`is_installed` 仅按体积判断 → 文件被替换成等大坏文件时会被误判为“已安装”。
    缓解：真正的加载路径 `verify_file` 会做 SHA256；`model_service.verify()` 提供显式强校验。
  - **M-2（P2）** 卸载缺少安全边界（旧代码里没有统一入口）→ `model_service.uninstall`
    拒绝卸载当前版本、先备份到 `Backups/models/<时间戳>/`、只允许操作 `Models/` 内文件。
  - **M-3（P3）**`models.MODEL_ITEMS` 的 `expect` 为静态字节数，自定义模型需靠 `versions.json` 的
    `size`（`_expected_size` 已处理）。

## 四、路径 / 配置 / 缓存 / 日志 / 其它

- `paths.py`：`APP_ROOT`（可写）与 `BUNDLE_ROOT`（只读）分离正确；`display_text` 把绝对路径压成相对名；
  `verify_vendor_assets` 强制校验 DLL 哈希，缺失清单直接拒绝注册（安全默认）。
- `settings.py`：单例 JSON + 原子写；本次只新增**带默认值**的键，不改 schema。
- `atomic.py`：`replace_with_retry`（Windows 文件占用重试）——被 `ledger`、`task_state`、`video_task` 复用。
- `cache.py`：`clean/auto_clean/clean_artifacts` 有 `_real_inside` 路径保护，且会保护仍可续跑任务的
  `resume_*.json` 与 `artifacts_*`；本次未修改。
- `support.py`：全局 excepthook + `log()` 写 `Logs/`；未发现把密钥写进日志（`image_ai._sanitize` 负责脱敏）。
- `licensing.py` / `auth_config.py` / `secret_store.py`：离线授权 + DPAPI 存密钥；读取失败返回未授权，不抛异常。
- `vcam.py` / `subprocess_win.py`：虚拟摄像头注册表与共享内存；`subprocess_win` 隐藏控制台窗口。
- `gpu.py` / `hardware.py` / `resources.py`：探测失败返回 `available=False` 的快照，不阻塞界面；
  硬编码路径（`nvidia-smi`、`powershell`、OBS 安装目录）属系统程序位置，静态检查记为警告。

## 五、线程与资源释放

| 位置 | 检查结果 |
| --- | --- |
| `LiveSwapper` | 入队“只保留最新一帧”；`stop()` 置位 + 清队列 + `wait(5000)`；v6.3.0 追加释放跟踪状态机与参考帧 |
| `jobs._Worker` | `run()` 统一 try/except → `fail.emit`；视频循环 `finally: writer.release()`；`_run_video` 外层 `finally: cap.release()` |
| `job_scheduler` | `_finish` 先 `quit()` → `wait()` → `deleteLater()`；`shutdown()` 取消并等待全部 worker |
| `VirtualCamera` | `stop()` 关闭共享内存/相机并清空 backend |
| `model_manager` | `unload_model/unload_all` 清会话并 `gc.collect()`；`set_runtime_config` 同步释放 `face_parsing` 会话 |
| 潜在风险 | `_Worker._run_video` 中 `self._open_at()` 会释放并重建 `VideoCapture`，异常路径由外层 `finally` 兜底关闭（已核对） |

## 六、v6.3.0 核心模块改动

`tracking.py`（新）、`realtime.py`、`temporal_smoothing.py`、`faces.py`（`TrackedFace` 新增
`track_state/confidence` 默认字段）、`jobs.py`、`job_scheduler.py`、`task_state.py`、
`task_status.py`（新）、`model_service.py`（新）。
