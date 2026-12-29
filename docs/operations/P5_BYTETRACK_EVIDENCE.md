# P5 证据报告 · bytetrack 稳定 `track_id` 接入（OP-0060）

- 阶段：P5（P4 审计第 4 项工具；用户 2026-12-30 批准实施）
- 目标：重检测帧的人脸 `track_id` 由 ByteTrack 关联给出，**遮挡/短暂消失后重现的同一张脸保持同一 ID**，
  避免 ID 重排导致下游（`MultiFaceSmoother` 平滑状态、P4-B 解析遮罩轨迹键）把状态套到别人身上。
- 判定口径：真实检测器 + 真实合影；关闭开关必须复现审计里的 ID 重排（对照），
  开启后 F1–F8 序列 ID 变化次数必须为 0；关联不可用/抛错必须退回 enumerate 且检测结果逐项一致。

## 1. 改动清单（2 个代码文件 + 1 处接线 + 测试/证据）

| 文件 | 类型 | 说明 |
|---|---|---|
| `app/core/tools/adapters/bytetrack.py` | 修改 | 新增 `available()`（NumPy + `cv2.KalmanFilter`）；`selftest` 扩为三段：双目标 8 帧 ID 稳定、**遮挡 2 帧重现保号**、**超 buffer 才换号** |
| `app/core/faces.py` | 修改 | `TrackedDetector.__init__` 新增 `stable_ids`（默认 `None` 读 `bytetrack_enabled`）；新增 `_id_backend()`（懒建 ByteTracker）与 `_track_ids()`（关联→ID 映射，异常当帧回退）；`_full` 改为“先给检测结果分配稳定 ID 再建 `TrackedFace`”；`reset()` 丢弃关联轨迹；stats 新增 `bt_frames / bt_ms / bt_fallback / bt_ids` |
| `app/core/realtime.py` | 修改（仅 2 处构造） | 实时链路显式 `stable_ids=False`：该链路 ID 由 `TrackingStateMachine` 重新编号，避免每帧 0.9–1.5 ms 无用关联 |
| `tests/tools/test_bytetrack_tracking.py` | 新增 | 13 用例：顺序重排保号、遮挡重现保号、关闭退回下标、不可用/抛错回退、reset、无关键点跳过、`stable_ids=False`、平滑器键数量 |
| `tools/verification/p4_bytetrack_check.py` | 新增 | 18 项真实验收（真实合影 8 帧 + 真实 YuNet 检测 + 真实 `TrackedDetector`），输出 `reports/p4_bytetrack/` |
| `tools/test_runner.py` | 修改 | 登记 `test_bytetrack_tracking`（unit + pipeline） |

**未改**：`TrackingStateMachine`（`app/core/tracking.py`）、`SwapEngine`、`registry._track` 离线聚类、`MultiFaceSmoother` 实现、视频调度器、安装器。

## 2. 接线事实（哪些链路真正吃到新 ID）

| 链路 | 构造点 | 是否使用 ByteTrack ID | 依据 |
|---|---|---|---|
| 视频换脸（`assistant._process_segments`） | `TrackedDetector(lambda f: eng.detect(f), key_every=key_every)` | **是**（默认 `stable_ids=None` → 读 `bytetrack_enabled`） | ID 随 `faces` 传给 `eng.swap(...)`，并被 P4-B 当作解析遮罩轨迹键 |
| 实时预览（`realtime.LiveSwapper`） | `TrackedDetector(..., stable_ids=False)` | **否**（`TrackingStateMachine` 用自身 `_next_id` 重建 `TrackedFace`） | `tracking.py::_new_track/_face` 用 `track.id` 输出，检测器 ID 被覆盖 |
| 验收对象 | `tools/verification/p4_bytetrack_check.py` | 是 | 直接驱动真实 `TrackedDetector` + 真实 `eng.detect` |

> 结论：P5 的收益落在视频链路；实时链路保持原语义（也避免了每帧无用关联开销），不是“改了但没接线”。

## 3. 真实序列结果（`assets/demo/target_group.jpg` 1600×900，YuNet 5 张脸）

序列：F1/F2 原图 → F3/F4 右半遮挡（高斯模糊+压暗，检测到 3 张脸）→ F5/F6 恢复 → F7/F8 水平翻转；
`key_every=1`（每帧强制全图检测，确保逐帧对比 ID 归属）。

| 帧 | 关闭 `ids`（下标） | 开启 `ids`（ByteTrack） |
|---|---|---|
| F1 原图 | 0,1,2,3,4 | 1,2,3,4,5 |
| F2 原图 | 0,1,2,3,4 | 1,2,3,4,5 |
| F3 右半遮挡 | 0,1,2 | 1,2,4 |
| F4 右半遮挡 | 0,1,2 | 1,2,4 |
| F5 恢复 | 0,1,2,3,4 | 1,2,3,4,5 |
| F6 恢复 | 0,1,2,3,4 | 1,2,3,4,5 |
| F7 水平翻转 | 0,1,2,3,4 | 1,2,3,4,5 |
| F8 水平翻转 | 0,1,2,3,4 | 1,2,3,4,5 |

- **ID 变化次数**：关闭 **10**（对照，复现审计 4.2 的 x=530 脸由 id=1 变 id=3）；开启 **0**。
- 按位置跟踪的 ID 序列（开启）：x=803 → 1×8，x=318 → 2×8，x=1307 → 3×6，x=530 → 4×8，x=1061 → 5×6；
  消失过的两张脸（x=1307 / 1061）重现后 `churn=0`。
- 同帧不出现重复 ID。
- 平滑器键数量：关闭 5 / 开启 5（未因重排膨胀；5 = 每帧最大人脸数）。
- 耗时：关联 **0.7–0.9 ms/帧**（8 帧均值）；关闭/开启单帧总耗时差异被检测器主导（≈200–500 ms/帧），
  **不宣称提速**，只宣称 ID 稳定。

## 4. 回退验证（四类都逐项核对）

| 场景 | 结果 |
|---|---|
| `bytetrack_enabled=False` | 返回 `0..n-1` 下标，`bt_frames=0`，与 P5 之前逐项一致（检测框/关键点/顺序不变） |
| 适配器 `available()=False` | 同一帧返回下标 ID（`bt_fallback=1`），人脸数不变 |
| `ByteTracker.update` 抛 `RuntimeError` | 当帧退回下标，且检测结果与正常路径**逐框一致**（5/5 张） |
| `reset()`（场景切换/重启） | 丢弃关联轨迹与已分配 ID，下一次从 1 重新编号；平滑器在同一时刻由调用方清理 |
| `stable_ids=False`（实时链路） | `bt_frames=0`，ID 由状态机给出（原行为） |

## 5. 已知限制（本阶段不扩大范围）

1. 遮挡超过 `buffer=30` 帧（约 1 秒 @30fps）后重现会分配新 ID —— 与“久消失即新人”的语义一致，非缺陷。
2. 镜头切换/大范围移动时 IoU 低于 `match_iou=0.25` 会给新 ID；本阶段不做外观 ReID（未接入 ArcFace 向量）。
3. 长方形人脸框在侧脸/大角度时会缩短，IoU 下降 → 可能换号；属检测框质量问题，不在 P5 范围。
4. 实时链路的 ID 语义仍由 `TrackingStateMachine` 决定（本阶段只在构造处传入 `stable_ids=False`，未改状态机结构）。

## 6. 复现命令

```powershell
cd D:\A\HCSP
.\.venv-build\Scripts\python.exe tools\verification\p4_bytetrack_check.py
.\.venv-build\Scripts\python.exe -m unittest tests.tools.test_bytetrack_tracking
.\.venv-build\Scripts\python.exe -m tools.test_runner --suite unit
```

证据指针：`reports/p4_bytetrack/report.json`（`off/on` 逐帧 ids、`tracks_on`、`stats`、`checks`）、
`reports/p4_bytetrack/summary.md`、`compare_ids_off_on.jpg`（原帧/关闭/开启 三联 × F1/F3/F5）、
`frame3_occluded_off.jpg`、`frame3_occluded_on.jpg`。

## 7. 默认值建议

`bytetrack_enabled` 出厂默认 **True**（P0 契约层已写入且此前未被业务读取）。本阶段首次接入后实测：
ID 变化 10 → 0（同一遮挡序列）、关联开销 0.7–0.9 ms/帧、四类回退逐项一致 → **有可测量的真实改善，建议保持默认 on**；
`off` 保留为诊断/对照开关，行为与 P5 之前完全一致。

