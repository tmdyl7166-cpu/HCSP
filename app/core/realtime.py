"""实时换脸与虚拟摄像头输出。

线程模型刻意保持简单：
- 界面线程每 33ms 取一次摄像头帧，压入“只保留最新一帧”的队列；
- 后台线程（QThread）不断取帧、换脸，把结果放在一个锁保护的槽位里；
- 界面线程下一次 tick 直接读槽位显示，不依赖跨线程信号，避免信号排队造成的卡顿。
"""
from __future__ import annotations

import queue
import sys
import threading
import time
from collections import deque
from enum import Enum

import cv2
import numpy as np
from PySide6.QtCore import QThread

from .faces import TrackedDetector
from .performance_monitor import ProcessingMode
from .scene_change import SceneChangeDetector
from .settings import settings
from .swap import SourceFace, SwapEngine
from .temporal_smoothing import MultiFaceSmoother
from .tracking import TrackingConfig, TrackingState, TrackingStateMachine
from .error_log import note_swallowed


class RedetectState(str, Enum):
    """LiveSwapper 自身的“重新检测”控制状态（与跟踪状态机 TrackingState 分离）。

    任务书里的三态用独立枚举统一表示，不再和 ``TrackingState`` 或字符串混用：

    - ``IDLE``：正常跟踪（对应任务书的 None，没有待处理的重新检测请求）；
    - ``PENDING``：跟踪状态机已给出 ``should_redetect``，等待下一帧执行强制全图检测；
    - ``EXECUTING``：当前帧正在执行强制全图检测，等待根据结果判定成功 / 失败。

    这是一个**控制面**状态，只描述“要不要 / 正在 / 是否完成一次强制全图检测”，
    与被跟踪目标的 DETECTING / TRACKING / RECOVERED 等跟踪状态无关。
    """

    IDLE = "idle"
    PENDING = "pending"
    EXECUTING = "executing"


def _appearance_similarity(frame_a: np.ndarray | None, box_a,
                           frame_b: np.ndarray | None, box_b) -> float | None:
    """两张脸的 HSV 直方图相似度（0~1），作为身份再确认的轻量判据。

    没有 ArcFace 也可以给出外观相似度；任一裁剪无效时返回 ``None``，
    由状态机退化到几何判定，绝不让“没有模型”变成“无法恢复”。

    v6.3.1：相关性系数对稀疏直方图不敏感（不同人常落在 0 附近，映射后约 0.5，
    几乎贴着 0.55 阈值），因此再融合 Bhattacharyya 距离（交集度量）：
    ``0.4 * 相关性映射 + 0.6 * (1 - Bhattacharyya)``。
    同一张脸 ≈ 1.0，完全不同的人 ≈ 0.2，判别边界明显拉开。
    """
    if frame_a is None or frame_b is None:
        return None
    try:
        def crop(frame, box):
            x, y, w, h = [int(round(float(v))) for v in list(box)[:4]]
            x0, y0 = max(0, x), max(0, y)
            x1, y1 = min(frame.shape[1], x + w), min(frame.shape[0], y + h)
            if x1 - x0 < 12 or y1 - y0 < 12:
                return None
            return frame[y0:y1, x0:x1]

        a, b = crop(frame_a, box_a), crop(frame_b, box_b)
        if a is None or b is None:
            return None
        ha = cv2.calcHist([cv2.cvtColor(a, cv2.COLOR_BGR2HSV)], [0, 1], None,
                          [16, 8], [0, 180, 0, 256])
        hb = cv2.calcHist([cv2.cvtColor(b, cv2.COLOR_BGR2HSV)], [0, 1], None,
                          [16, 8], [0, 180, 0, 256])
        cv2.normalize(ha, ha, 0, 1, cv2.NORM_MINMAX)
        cv2.normalize(hb, hb, 0, 1, cv2.NORM_MINMAX)
        corr = float(cv2.compareHist(ha, hb, cv2.HISTCMP_CORREL))
        corr_sim = max(0.0, min(1.0, (corr + 1.0) / 2.0))
        bhatt = float(cv2.compareHist(ha, hb, cv2.HISTCMP_BHATTACHARYYA))
        bhatt_sim = max(0.0, min(1.0, 1.0 - bhatt))
        return max(0.0, min(1.0, 0.4 * corr_sim + 0.6 * bhatt_sim))
    except Exception:
        return None


def _tracking_key_every() -> int:
    """关闭自适应跟踪时回退到固定全图间隔；0 表示自适应。"""
    if bool(settings.get("perf_adaptive_tracking", True)):
        return 0
    return max(1, int(settings.get("tracking_key_every", 8) or 8))


class TemporalFuser:
    """实时模式的轻量时域融合：运动补偿后，只融合稳定区域。

    不做 ``alpha * cur + (1-alpha) * prev`` 的全帧混合，避免转头/眨眼/嘴部重影；
    场景切换、人数变化、运动残差过大时直接清空历史。
    """

    def __init__(self, alpha: float = 0.10, max_residual: float = 0.025,
                 quality_gate: bool = True, quality_max_delta: float = 40.0) -> None:
        self.alpha = max(0.0, min(0.35, float(alpha)))
        self.max_residual = max(0.005, float(max_residual))
        self.quality_gate = bool(quality_gate)
        self.quality_max_delta = max(1.0, float(quality_max_delta))
        # v6.2.1：时域融合的场景切换阈值跟随 scene_change_threshold 设置
        try:
            self.scene_threshold = max(1.0, float(settings.get("scene_change_threshold", 28.0)))
        except Exception:
            self.scene_threshold = 28.0
        self._prev_out: np.ndarray | None = None
        self._prev_faces: list | None = None
        self._prev_gray: np.ndarray | None = None
        self.fused_frames = 0
        self.quality_fallbacks = 0
        self.resets = 0

    def reset(self) -> None:
        self._prev_out = None
        self._prev_faces = None
        self._prev_gray = None
        self.resets += 1

    def _scene_changed(self, frame: np.ndarray,
                       gray: np.ndarray | None = None) -> bool:
        import cv2
        if gray is None:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (64, 36), interpolation=cv2.INTER_AREA).astype(np.float32)
        prev, self._prev_gray = self._prev_gray, small
        if prev is None:
            return True
        return float(np.mean(np.abs(small - prev))) >= self.scene_threshold

    def _clear_history(self) -> None:
        self._prev_out = None
        self._prev_faces = None
        self.resets += 1

    def apply(self, frame: np.ndarray, faces: list,
              gray: np.ndarray | None = None) -> np.ndarray:
        """只在每个人脸 ROI 内做运动补偿与融合，避免整帧 warpAffine 与浮点拷贝。"""
        import cv2
        scene = self._scene_changed(frame, gray=gray)
        if not faces:
            self._clear_history()
            return frame
        if scene or self._prev_out is None or self._prev_faces is None \
                or len(self._prev_faces) != len(faces):
            self._clear_history()
            self._prev_out = frame.copy()
            self._prev_faces = list(faces)
            return frame
        h, w = frame.shape[:2]
        out = frame.copy()
        fused = False
        check_deltas: list[float] = []
        for old, cur in zip(self._prev_faces, faces):
            old_lm = np.asarray(old.landmark, dtype=np.float32)
            cur_lm = np.asarray(cur.landmark, dtype=np.float32)
            if old_lm.shape != (5, 2) or cur_lm.shape != (5, 2):
                continue
            eye = max(1.0, float(np.linalg.norm(cur_lm[1] - cur_lm[0])))
            mat, _ = cv2.estimateAffinePartial2D(old_lm, cur_lm, method=cv2.LMEDS)
            if mat is None:
                continue
            moved = cv2.transform(old_lm.reshape(1, -1, 2), mat).reshape(-1, 2)
            residual = float(np.mean(np.linalg.norm(moved - cur_lm, axis=1)) / eye)
            if residual > self.max_residual:
                continue
            bx, by, bw, bh = cur.box
            pad = max(8.0, eye * 0.4)
            x0 = max(0, int(np.floor(bx - pad)))
            y0 = max(0, int(np.floor(by - pad)))
            x1 = min(w, int(np.ceil(bx + bw + pad)))
            y1 = min(h, int(np.ceil(by + bh + pad)))
            rw, rh = x1 - x0, y1 - y0
            if rw < 4 or rh < 4:
                continue
            # 平移仿射矩阵到目标 ROI 原点，只对人脸局部做 warpAffine
            mat_roi = np.array(mat, dtype=np.float64, copy=True)
            mat_roi[0, 2] -= x0
            mat_roi[1, 2] -= y0
            warped_roi = cv2.warpAffine(self._prev_out, mat_roi, (rw, rh),
                                        flags=cv2.INTER_LINEAR,
                                        borderMode=cv2.BORDER_REPLICATE)
            # 只在当前人脸椭圆内融合；眼、嘴单独挖空，不做任何平滑。
            mask = np.zeros((rh, rw), np.float32)
            cx, cy = (bx + bw / 2) - x0, (by + bh / 2) - y0
            cv2.ellipse(mask, (int(cx), int(cy)),
                        (max(2, int(bw * 0.42)), max(2, int(bh * 0.50))),
                        0, 0, 360, 1.0, -1)
            for pt, rx, ry in ((cur_lm[0], 0.18, 0.11), (cur_lm[1], 0.18, 0.11),
                               (cur_lm[3:5].mean(axis=0), 0.30, 0.16)):
                cv2.ellipse(mask, (int(pt[0] - x0), int(pt[1] - y0)),
                            (max(1, int(eye * rx)), max(1, int(eye * ry))),
                            0, 0, 360, 0.0, -1)
            a = (mask * self.alpha)[..., None]
            cur_roi = out[y0:y1, x0:x1].astype(np.float32)
            blended_roi = (warped_roi.astype(np.float32) * a
                           + cur_roi * (1.0 - a)).clip(0, 255).astype(np.uint8)
            out[y0:y1, x0:x1] = blended_roi
            fused = True
            if self.quality_gate:
                region = mask > 0.5
                if bool(region.any()):
                    orig_roi = frame[y0:y1, x0:x1].astype(np.float32)
                    check_deltas.append(float(np.mean(
                        np.abs(blended_roi.astype(np.float32) - orig_roi)[region])))
        if fused:
            self.fused_frames += 1
        if fused and self.quality_gate and check_deltas:
            if max(check_deltas) > self.quality_max_delta:
                # 融合把脸/背景拖出明显差异时，直接回退到未融合的原始帧，
                # 旧算法永远保留在下面，不用“新算法覆盖旧结果”。
                self.quality_fallbacks += 1
                self._clear_history()
                return frame
        self._prev_out = out.copy()
        self._prev_faces = list(faces)
        return out


def _resize(frame: np.ndarray, scale: float) -> np.ndarray:
    import cv2
    h, w = frame.shape[:2]
    size = (max(2, int(w * scale)), max(2, int(h * scale)))
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
    return cv2.resize(frame, size, interpolation=interp)


class LiveSwapper(QThread):
    """实时换脸工作线程。界面用 submit() 送帧、poll() 取结果。"""

    def __init__(self, engine: SwapEngine, parent=None,
                 mode: ProcessingMode | str = ProcessingMode.REALTIME) -> None:
        super().__init__(parent)
        self.engine = engine
        self._mode = ProcessingMode.normalize(mode)
        self._in: queue.Queue = queue.Queue(
            maxsize=0 if self._mode is ProcessingMode.OFFLINE else 1)
        self._source: SourceFace | None = None
        self._running = False
        self._restore = False
        self._restore_strength = 0.0
        self._color = True
        self._feather = 0.22
        self._max_side = self._default_side()
        self._only_largest = True
        self._slot_lock = threading.Lock()
        self._latest: tuple[np.ndarray, int, float] | None = None
        self._error = ""
        self._tracker = TrackedDetector(self.engine.detect,
                                        key_every=_tracking_key_every(), max_missed=2,
                                        stable_ids=False)   # P5：ID 由下面状态机给出
        self._fuser = TemporalFuser(
            alpha=0.10,
            quality_gate=bool(settings.get("perf_fusion_quality_gate", True)),
            quality_max_delta=float(settings.get("fusion_quality_max_delta", 40.0) or 40.0))
        # v6.3.0：实时跟踪状态机（身份再确认 / 多目标隔离 / 超时重置）
        self._tracking = TrackingStateMachine(
            TrackingConfig.from_settings(), matcher=self._identity_matcher)
        self._match_frame: np.ndarray | None = None
        self._match_prev_frame: np.ndarray | None = None
        # v6.3.1：每条轨迹最后一次可信观测所在的帧与框，身份再确认只与它比较，
        # 彻底避免“保持多帧后再比对上一帧（此时人脸并不在框里）”的误判。
        self._track_refs: dict[int, tuple[np.ndarray, tuple[float, float, float, float]]] = {}
        self._last_tracking: TrackingState = TrackingState.DETECTING

        self._tracking_info: dict = {}
        self._error_count = 0
        self._adaptive_errors = 0
        self._adaptive_error_msg = ""
        # v6.3.0：实时重新检测控制状态机（任务二）。用独立枚举 RedetectState，
        # 不与跟踪状态机 TrackingState 混用。
        self._redetect_state: RedetectState = RedetectState.IDLE
        self._redetect_request_time: float | None = None
        self._redetect_attempt_count = 0
        self._redetect_max_attempts = 3
        self._last_successful_detect_frame = 0
        self._current_redetect_reason = ""
        self._last_redetect_failure_reason = ""
        # 可观测计数（任务四）：反映实际执行行为，而非仅请求次数
        self._redetect_stats: dict[str, int] = {
            "requests": 0, "executions": 0, "successes": 0,
            "failures": 0, "empty_results": 0, "exceptions": 0,
        }
        # v6.3.2.1：帧队列统计（任务五：输入帧 / 处理帧 / 丢弃帧）
        self._queue_stats: dict[str, int] = {
            "submitted": 0, "dropped": 0, "processed": 0,
        }
        # v6.3.2.1：性能记录（任务九）：每帧处理耗时样本（有界，用于 avg / P95）
        self._perf_samples: deque[float] = deque(maxlen=240)
        self._perf_total_ms = 0.0
        self._perf_count = 0
        # 重新检测恢复耗时样本（有界，用于平均 / 最大恢复时间）
        self._recovery_durations_ms: deque[float] = deque(maxlen=120)
        self._scene = SceneChangeDetector(
            threshold=float(settings.get("scene_change_threshold", 28.0)))
        self._smoother = MultiFaceSmoother(
            alpha=float(settings.get("smoother_alpha", 0.75)),
            low_conf_alpha=float(settings.get("smoother_low_conf_alpha", 0.90)),
            max_lost_frames=int(settings.get("smoother_max_lost_frames", 5)))
        self._temporal = True
        self._prewarmed = False
        self._frame_idx = 0
        self._queue_wait_ms = 0.0
        self.done_frames = 0
        self.last_ms = 0.0
        self.scene_change_count = 0
        # v6.1：实时质量预览（检测状态 / 跟踪状态 / 质量 / 模型 / FPS / 延迟）
        self._fps = FrameStats()
        self._preview: dict = {}
        self.last_preview: dict = {}
        # v6.2.1：实时条件触发（解析/光照）探测缓存；每 4 帧或场景切换更新一次
        self._probe_every = 4
        self._probe_frame = 0
        self._parse_arg: bool | None = None
        self._illum_arg: float | None = None
        self._adaptive_info: dict = {}

    def start(self, priority=QThread.Priority.InheritPriority) -> None:
        # Publish the running intent before Qt schedules run(); stop() may race
        # with the worker's first instruction and must never be overwritten.
        self._running = True
        super().start(priority)

    def _default_side(self) -> int:
        """最长边策略：离线 1920；实时按设备自动（CPU 480 / CUDA 720）。

        纯 CPU 上 720p 实时换脸常低于 15fps，降到 480 后帧率与嘴型跟手感明显
        改善；有 CUDA 时保持 720p。用户可在设置页用 ``realtime_max_side``
        固定为 480/720/1080（0=自动）。
        """
        if self._mode is not ProcessingMode.REALTIME:
            return 1920
        override = int(settings.get("realtime_max_side", 0) or 0)
        if override > 0:
            return override
        try:
            from . import gpu

            device = gpu.snapshot().get("device", "CPU")
        except Exception:
            device = "CPU"
        return 720 if device == "CUDA" else 480

    def _identity_matcher(self, prev_lm, new_lm, prev_box, new_box,
                          track_id: int | None = None) -> float | None:
        """状态机回调：用该轨迹**最后一次可信观测帧**与当前帧的人脸外观做身份再确认。

        v6.3.1：保持多帧后 ``prev_box`` 是旧轨迹的框，但“上一帧”里可能根本没有脸
        （正是丢失的那几帧），拿它裁剪只会得到背景，导致相似度随机。这里改为按
        ``track_id`` 取参考帧（最后一次观测到该轨迹时的整帧 + 框），只有找不到参考
        时才退回旧的上一帧逻辑。
        """
        ref = self._track_refs.get(int(track_id)) if track_id is not None else None
        if ref is not None:
            frame_a, box_a = ref
        else:
            frame_a, box_a = self._match_prev_frame, prev_box
        return _appearance_similarity(frame_a, box_a, self._match_frame, new_box)

    @property
    def mode(self) -> ProcessingMode:
        return self._mode

    def set_mode(self, mode: ProcessingMode | str) -> None:
        """切换实时/离线策略；必须在 start() 前调用，运行中切换会重建队列。"""
        self._mode = ProcessingMode.normalize(mode)
        self._in = queue.Queue(
            maxsize=0 if self._mode is ProcessingMode.OFFLINE else 1)
        self._max_side = self._default_side()
        if self._mode is ProcessingMode.REALTIME:
            self._restore = False

    # ---- 配置 ----
    def set_source(self, source: SourceFace | None) -> None:
        self._source = source

    def set_options(self, restore: bool = False, color: bool = True,
                    feather: float = 0.22, max_side: int | None = None,
                    only_largest: bool = True, temporal: bool | None = None,
                    restore_strength: float = 0.0) -> None:
        # 实时模式强制关闭 GFPGAN：修复模型太大，会把帧率拖垮；离线模式尊重用户设置。
        self._restore = bool(restore) and self._mode is ProcessingMode.OFFLINE
        self._restore_strength = max(0.0, min(1.0, float(restore_strength)))
        self._color = bool(color)
        self._feather = float(feather)
        if max_side is not None:
            self._max_side = int(max_side)
        else:
            self._max_side = self._default_side()
        self._only_largest = bool(only_largest)
        # 未显式传参时读设置页开关；关闭后每帧独立换脸，回到旧实现。
        want_temporal = bool(settings.get("perf_temporal_fusion", True)) if temporal is None \
            else bool(temporal)
        self._temporal = want_temporal and self._mode is ProcessingMode.REALTIME
        if not self._temporal:
            self._fuser.reset()
        self._fuser.quality_gate = bool(settings.get("perf_fusion_quality_gate", True))
        self._fuser.quality_max_delta = float(settings.get("fusion_quality_max_delta", 40.0) or 40.0)
        # 自适应/固定关键帧开关可在运行中切换，下一帧即生效。
        self._tracker.key_every = _tracking_key_every()
        # v6.3.0：跟踪状态机阈值随设置刷新（保持帧数 / 重检间隔 / 置信度门槛）
        self._tracking.config = TrackingConfig.from_settings()
        # v6.2.1：参数变更后立即重新探测解析/光照条件
        self._probe_frame = 0

    # ---- 帧投递 / 取结果 ----
    def submit(self, frame: np.ndarray) -> None:
        """投递一帧；实时队列满时丢掉最旧的一帧，离线队列不丢帧。"""
        item = (frame, time.perf_counter())
        self._queue_stats["submitted"] += 1
        try:
            self._in.put_nowait(item)
        except queue.Full:
            try:
                self._in.get_nowait()
                # 丢弃的是队列里最旧、尚未处理的一帧
                self._queue_stats["dropped"] += 1
            except queue.Empty as exc:
                note_swallowed('app/core/realtime.py:370 LiveSwapper.submit', exc)
            try:
                self._in.put_nowait(item)
            except queue.Full as exc:
                self._queue_stats["dropped"] += 1
                note_swallowed('app/core/realtime.py:374 LiveSwapper.submit', exc)

    def poll(self) -> tuple[np.ndarray, int, float] | None:
        """取出最近一次换脸结果（取走即清空）。"""
        with self._slot_lock:
            item, self._latest = self._latest, None
        return item

    def pop_error(self) -> str:
        err, self._error = self._error, ""
        return err

    def clear(self) -> None:
        while True:
            try:
                self._in.get_nowait()
            except queue.Empty:
                break
        with self._slot_lock:
            self._latest = None

    def stop(self) -> None:
        self._running = False
        self.clear()
        if self.isRunning():
            self.wait(5000)
        self._fuser.reset()
        self._smoother.reset()
        # v6.3.0：释放跟踪状态机与参考帧，避免线程退出后仍持有整帧图像
        self._tracking.release()
        self._match_frame = None
        self._match_prev_frame = None
        self._track_refs.clear()
        # 重置重新检测控制状态，避免停止后仍停留在 executing
        self._redetect_state = RedetectState.IDLE
        self._redetect_attempt_count = 0

    # ---- 线程体 ----
    def run(self) -> None:
        # 一次性预热：Session 创建移出帧循环，失败也不让实时线程带着半初始化状态跑。
        if not self.engine.prewarm(include_restore=self._restore):
            self._error = f"实时换脸预热失败：{self.engine.status.detail or self.engine._last_error}"
            self._running = False
            return
        self._tracker = TrackedDetector(self.engine.detect,
                                        key_every=_tracking_key_every(), max_missed=2,
                                        stable_ids=False)   # P5：ID 由下面状态机给出
        # 重新启动（例如停止后再次开始预览）时重建状态机，清除 released 标记
        self._tracking = TrackingStateMachine(
            TrackingConfig.from_settings(), matcher=self._identity_matcher)
        self._track_refs.clear()
        self._fuser.reset()
        # P4-B：实时线程启动时清空解析遮罩缓存（线程内状态，避免上次预览残留）
        try:
            from . import parsing_mask_cache

            parsing_mask_cache.reset()
        except Exception as exc:
            note_swallowed("app/core/realtime.py:run:parsing_cache_reset", exc)
        # 重新开始预览：清掉上一次遗留的重新检测状态
        self._redetect_state = RedetectState.IDLE
        self._redetect_attempt_count = 0
        while self._running:
            try:
                frame, enqueued = self._in.get(timeout=0.2)
            except queue.Empty:
                continue
            if self._source is None:
                self._store(frame, 0, 0.0)
                continue
            wait_ms = (time.perf_counter() - enqueued) * 1000.0
            try:
                out, n, dt, display_faces = self._process_frame(frame, wait_ms)
            except Exception as exc:
                # 单帧失败不终止整条链路：记录结构化错误并继续暴露上一帧，
                # 避免消费端（虚拟摄像头）长时间无新帧。
                self._error = f"实时换脸出错：{exc}"
                self._error_count += 1
                self._frame_idx += 1
                continue
            self.last_ms = dt * 1000.0
            self._record_perf(dt)
            self._queue_stats["processed"] += 1
            self._fps.tick()
            self._update_preview(display_faces, n, dt)
            self._store(out, n, dt)

    def _process_frame(self, frame: np.ndarray, wait_ms: float = 0.0):
        """处理单帧并返回 ``(输出帧, 换脸数, 耗时秒, 展示人脸)``。

        从 QThread 循环里拆出来后，单元测试可以直接喂模拟帧验证 LiveSwapper 的
        真实接入逻辑（跟踪状态机、身份参考帧、平滑器清理、错误计数），
        不需要启动线程或真实摄像头。
        """
        source = self._source
        t0 = time.perf_counter()
        h, w = frame.shape[:2]
        scale = 1.0
        if self._max_side > 0 and max(h, w) > self._max_side:
            scale = self._max_side / float(max(h, w))
            frame = _resize(frame, scale)
        # 场景切换检测：切换时重置跟踪器与时域融合，避免旧场景数据污染
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        scene_changed, _ = self._scene.detect(gray)
        if scene_changed:
            self.scene_change_count += 1
            self._tracker.reset()
            self._fuser.reset()
            self._smoother.reset()
            self._track_refs.clear()
        prev_detect = float(self._tracker.stats.get("detect_ms", 0.0))
        prev_track = float(self._tracker.stats.get("track_ms", 0.0))
        # v6.3.0：重新检测控制状态机（任务二）。强制全图检测**融入本帧唯一**的
        # 检测调用里（替换 detect()），不再另起一次 detect/update —— 避免重复消费、
        # 避免身份参考帧（_match_frame）还是上一帧导致误判身份不匹配。
        forced_redetect = False
        if self._redetect_state is RedetectState.PENDING:
            self._redetect_state = RedetectState.EXECUTING
        if self._redetect_state is RedetectState.EXECUTING:
            faces = self._forced_full_detect(frame, gray)
            forced_redetect = True
        else:
            faces = self._tracker.detect(frame, gray=gray)
        # v6.3.0：检测结果先进入跟踪状态机（身份再确认 / 多目标隔离 /
        # 保持与超时 / 低置信度闸门），再决定这一帧是否贴图。
        observed = [f for f in faces if not getattr(f, "held", False)]
        self._match_prev_frame = self._match_frame
        self._match_frame = frame
        update = self._tracking.update(observed, frame_index=self._frame_idx,
                                       scene_changed=scene_changed)
        self._last_tracking = update.state
        self._tracking_info = {
            "state": update.state.value, "reason": update.reason,
            "redetect": bool(update.should_redetect),
            "identity_rejected": int(update.identity_rejected),
            "low_confidence_skipped": int(update.low_confidence_skipped),
            "fresh_ids": list(update.fresh_ids),
            "expired_ids": list(update.expired_ids),
            "reasons": list(update.reasons),
        }
        # v6.3.0：先根据本帧强制全图检测的结果推进状态机（成功退出 / 有限重试），
        # 再处理本帧新产生的重检请求（若已在 pending/executing 不重复创建）。
        if forced_redetect:
            self._finish_redetect(update, empty=not faces)
        if update.should_redetect and self._redetect_state is RedetectState.IDLE:
            self._redetect_state = RedetectState.PENDING
            self._redetect_request_time = time.perf_counter()
            self._current_redetect_reason = update.reason or "redetect_required"
            self._redetect_attempt_count = 0
            self._redetect_stats["requests"] += 1
        # 被超时/身份不匹配丢弃的轨迹：清掉平滑器与参考帧，防止旧身份残留
        for tid in update.expired_ids:
            self._smoother.remove(int(tid))
            self._track_refs.pop(int(tid), None)
        # 重新确认身份的轨迹：清掉旧平滑器，避免过期 box/关键点混进新观测
        for tid in update.fresh_ids:
            self._smoother.remove(int(tid))
        # M3.2 时域平滑：对每张人脸的 box 和 landmark 做 EMA 平滑，消除帧间抖动
        smoothed_faces = []
        for f in update.active:
            track_id = int(getattr(f, "track_id", 0))
            # v6.3.1：记录该轨迹最后一次可信观测（未平滑的检测框），
            # 下次身份再确认只与参考帧里的这张脸比较
            self._track_refs[track_id] = (frame, tuple(float(v) for v in f.box))
            alpha = self._tracking.recovery_alpha(track_id)
            s_box, s_lm = self._smoother.update(
                track_id, f.box, f.landmark,
                float(getattr(f, "score", 0.0)), alpha=alpha)
            # 创建平滑后的副本，不修改原始 TrackedFace 对象
            smoothed_faces.append(type(f)(
                box=s_box, landmark=s_lm,
                score=float(getattr(f, "score", 0.0)),
                track_id=track_id,
                track_state=str(getattr(f, "track_state", "") or "TRACKING"),
                confidence=float(getattr(f, "confidence", 0.0) or 0.0)))
        # 状态机里已经不存在的轨迹：同步移除平滑器与参考帧（长会话不泄漏整帧图像）
        alive_ids = set(self._tracking.track_ids())
        for tid in list(self._track_refs):
            if tid not in alive_ids:
                self._track_refs.pop(tid, None)
                self._smoother.remove(tid)
        # 保持态人脸只用于状态/叠框展示，不用于贴图
        active_faces = smoothed_faces
        display_faces = smoothed_faces + list(update.held)
        # v6.2.1：实时也按素材条件触发解析与光照匹配（每 4 帧探测一次）
        parse_arg, illum_arg = self._adaptive_modules(
            frame, active_faces, scene_changed=scene_changed)
        # 实时模式按关键帧抽检身份（每 8 帧或场景切换），避免每帧多跑一次 ArcFace
        guard_this = (self._frame_idx % 8 == 0) or scene_changed
        out, n = self.engine.swap(
            frame, source, None, restore=self._restore,
            color=self._color, feather=self._feather,
            only_largest=self._only_largest, faces=active_faces,
            mode=self._mode, queue_wait_ms=wait_ms,
            frame_index=self._frame_idx,
            detect_ms=float(self._tracker.stats.get("detect_ms", 0.0)) - prev_detect,
            track_ms=float(self._tracker.stats.get("track_ms", 0.0)) - prev_track,
            restore_strength=self._restore_strength,
            face_parsing=parse_arg,
            illumination_strength=illum_arg,
            identity_guard=guard_this)
        self._frame_idx += 1
        if self._temporal and n > 0:
            out = self._fuser.apply(out, active_faces, gray=gray)
        if scale != 1.0:
            out = _resize(out, 1.0 / scale)
        dt = time.perf_counter() - t0
        return out, n, dt, display_faces

    # ---- v6.3.0：重新检测控制状态机辅助 ----
    def _forced_full_detect(self, frame: np.ndarray, gray: np.ndarray):
        """执行一次**强制全图检测**（跳过 key_every / redetect_every 的自适应节流）。

        - 真实 ``TrackedDetector`` 提供 ``_full()``：直接调用，保证绕过自适应节流，
          真正执行一次全图检测并把结果写回其内部轨迹（不是 reset）；
        - 测试替身没有 ``_full()`` 时退回 ``detect()``（仍算一次实际执行）。

        检测抛异常时：记录原因、清理临时状态、按有限次数重试推进状态机，
        绝不永久卡在 EXECUTING；随后把异常继续抛出，交由帧循环按单帧错误处理。
        """
        self._redetect_stats["executions"] += 1
        self._redetect_attempt_count += 1
        try:
            if hasattr(self._tracker, "_full"):
                return self._tracker._full(frame, gray)
            return self._tracker.detect(frame, gray=gray)
        except Exception as exc:
            self._redetect_stats["exceptions"] += 1
            self._last_redetect_failure_reason = f"detect_exception: {exc}"
            if self._redetect_attempt_count >= self._redetect_max_attempts:
                self._redetect_stats["failures"] += 1
                self._redetect_state = RedetectState.IDLE
                self._redetect_attempt_count = 0
            else:
                self._redetect_state = RedetectState.PENDING
            raise

    def _finish_redetect(self, update, *, empty: bool) -> None:
        """根据本帧强制全图检测的结果推进状态机。

        成功判据：跟踪状态机给出可换脸的活跃目标（TRACKING / RECOVERED），
        即“检测结果已进入跟踪器并获得有效新检测信息”。检测到无人脸 / 全部被
        身份闸门拒绝导致无活跃目标，都不算恢复成功，进入有限重试。
        """
        success = bool(update.active) and update.state in (
            TrackingState.TRACKING, TrackingState.RECOVERED)
        if success:
            self._redetect_state = RedetectState.IDLE
            self._redetect_attempt_count = 0
            self._last_successful_detect_frame = self._frame_idx
            self._last_redetect_failure_reason = ""
            self._redetect_stats["successes"] += 1
            # 记录恢复耗时（从发出重检请求到成功恢复），用于平均/最大恢复时间
            if self._redetect_request_time is not None:
                try:
                    dur_ms = max(0.0, (time.perf_counter()
                                       - self._redetect_request_time) * 1000.0)
                    self._recovery_durations_ms.append(dur_ms)
                except Exception as exc:
                    note_swallowed('app/core/realtime.py _finish_redetect', exc)
                self._redetect_request_time = None
            return
        if empty:
            self._redetect_stats["empty_results"] += 1
        if self._redetect_attempt_count >= self._redetect_max_attempts:
            self._redetect_stats["failures"] += 1
            self._redetect_state = RedetectState.IDLE
            self._redetect_attempt_count = 0
            self._last_redetect_failure_reason = "max_attempts_exceeded"
            self._redetect_request_time = None
        else:
            self._redetect_state = RedetectState.PENDING

    # ---- v6.3.2.1：性能记录（任务九）----
    def _record_perf(self, dt: float) -> None:
        """记录一帧处理耗时（毫秒），用于平均 / P95 统计。"""
        try:
            ms = max(0.0, float(dt) * 1000.0)
        except (TypeError, ValueError):
            return
        self._perf_samples.append(ms)
        self._perf_total_ms += ms
        self._perf_count += 1

    def performance_stats(self) -> dict:
        """性能指标快照（任务九）。均为真实运行采样；无样本时返回 0。

        注意：本模块不做任何“模拟帧性能”的虚构——没有运行过就没有样本，
        相关字段保持 0。真实摄像头 / 真实 GPU 下的数值仍需实机验证。
        """
        samples = list(self._perf_samples)
        avg_ms = (round(self._perf_total_ms / self._perf_count, 2)
                  if self._perf_count else 0.0)
        p95_ms = 0.0
        if samples:
            ordered = sorted(samples)
            idx = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
            p95_ms = round(float(ordered[idx]), 2)
        detect_total = float(self._tracker.stats.get("detect_ms", 0.0))
        track_total = float(self._tracker.stats.get("track_ms", 0.0))
        detect_frames = max(1, int(self._tracker.stats.get("frames", 0)))
        track_frames = max(1, int(self._tracker.stats.get("tracked_frames", 0)))
        rec = list(self._recovery_durations_ms)
        # 分阶段耗时来自引擎最近一帧的 stage_ms（真实采样；无样本时为 0）
        stage = dict(getattr(self.engine, "last_swap_info", {}) or {}).get("stage_ms") or {}
        return {
            "frames_processed": int(self._perf_count),
            "frames_output": int(self.done_frames),
            "fps": round(float(self._fps.fps), 1),
            "avg_ms": avg_ms,
            "p95_ms": p95_ms,
            "last_ms": round(float(self.last_ms), 2),
            "detect_avg_ms": round(detect_total / detect_frames, 2),
            "track_avg_ms": round(track_total / track_frames, 2),
            "detect_ms_total": round(detect_total, 2),
            "track_ms_total": round(track_total, 2),
            "swap_ms": round(float(stage.get("swap_ms", 0.0) or 0.0), 2),
            "blend_ms": round(float(stage.get("blend_ms", 0.0) or 0.0), 2),
            "align_ms": round(float(stage.get("align_ms", 0.0) or 0.0), 2),
            "restore_ms": round(float(stage.get("restore_ms", 0.0) or 0.0), 2),
            "queue": dict(self._queue_stats),
            "redetect_requests": int(self._redetect_stats.get("requests", 0)),
            "redetect_successes": int(self._redetect_stats.get("successes", 0)),
            "recovery_count": len(rec),
            "recovery_avg_ms": round(sum(rec) / len(rec), 2) if rec else 0.0,
            "recovery_max_ms": round(max(rec), 2) if rec else 0.0,
        }

    def _adaptive_modules(self, frame: np.ndarray, faces: list,
                          scene_changed: bool = False) -> tuple[bool | None, float | None]:
        """v6.2.1：实时模式按素材条件决定是否启用解析遮罩与光照匹配。

        默认每 4 帧（或场景切换）用轻量启发式分析主脸一次：眼镜 ≥ 0.01 /
        遮挡分 ≥ 0.30 / 发际线 ≥ 0.04 才启用解析；LAB 色差按 ΔE 分段
        （<2 跳过，2–6 → 0.75，6–20 → 0.85，≥20 → 1.0）。关闭智能调度时
        返回 (None, None)，沿用旧的固定设置行为。
        """
        if not bool(settings.get("smart_scheduler_enabled", True)):
            return None, None
        if not faces:
            self._parse_arg, self._illum_arg = False, 0.0
            return False, 0.0
        if not scene_changed and self._probe_frame % self._probe_every != 0:
            self._probe_frame += 1
            return self._parse_arg, self._illum_arg
        self._probe_frame += 1
        main = max(faces, key=lambda f: float(
            getattr(f, "area", 0.0) or (f.box[2] * f.box[3])))
        box = [float(v) for v in main.box]
        lm = main.landmark
        glasses = hair = occ_ratio = occ_score = color_de = 0.0
        try:
            from . import face_parsing, occlusion

            pres = face_parsing.analyze_face(frame, box, lm, use_model=False)
            glasses = float(pres.get("glasses_ratio") or 0.0)
            hair = float(pres.get("hair_ratio") or 0.0)
            occ = occlusion.analyze_face(frame, box, lm,
                                         float(getattr(main, "score", 0.0)))
            occ_ratio = float(occ.get("ratio") or 0.0)
            occ_score = float(occ.get("score") or 0.0)
        except Exception as exc:
            # 轻量分析失败不能拖垮实时链路，但必须留下可追踪记录
            self._adaptive_errors += 1
            self._adaptive_error_msg = f"解析/遮挡分析失败：{exc}"
        from . import scheduler

        parse_on, parse_why, _cost = scheduler.parsing_needed(
            glasses_ratio=glasses, occlusion_ratio=occ_ratio,
            occlusion_score=occ_score, hair_ratio=hair,
            realtime=True, faces=len(faces))
        try:
            from . import quality_assessment

            color = quality_assessment.color_consistency(frame, box)
            if color.get("available"):
                color_de = float(color.get("delta_e") or 0.0)
        except Exception as exc:
            self._adaptive_errors += 1
            self._adaptive_error_msg = f"光照一致性分析失败：{exc}"
        illum_on, illum_strength, illum_why = scheduler.illumination_decision(
            color_de, faces=len(faces),
            enabled=bool(settings.get("illumination_match_enabled", True)))
        if bool(settings.get("swap_face_parsing_realtime", False)):
            parse_on, parse_why = True, "设置中已显式开启实时人脸解析"
        self._parse_arg = bool(parse_on)
        self._illum_arg = float(illum_strength) if illum_on else 0.0
        self._adaptive_info = {
            "glasses_ratio": round(glasses, 4), "hair_ratio": round(hair, 4),
            "occlusion_score": round(occ_score, 3),
            "color_delta_e": round(color_de, 2),
            "parse_reason": parse_why, "illumination_reason": illum_why,
        }
        return self._parse_arg, self._illum_arg

    def _store(self, frame: np.ndarray, faces: int, dt: float) -> None:
        with self._slot_lock:
            self._latest = (frame, faces, dt)
        self.done_frames += 1

    # ---- v6.1：实时质量预览 ----
    def _update_preview(self, faces: list, swapped: int, dt: float) -> None:
        info = getattr(self.engine, "last_swap_info", {}) or {}
        active = [f for f in faces if not getattr(f, "held", False)]
        held = [f for f in faces if getattr(f, "held", False)]
        snap = self._tracking.snapshot()
        state = snap["legacy"]                    # 旧字段：init/tracking/holding/lost/recovered
        state_cn = snap["label"]                  # 中文状态名（来自状态机）
        model = ""
        try:
            spec = self.engine.active_spec()
            model = spec.display if spec is not None else ""
        except Exception:
            model = ""
        sim = float(getattr(self.engine, "identity_sim_mean", 1.0) or 0.0)
        occ_skips = int(info.get("occlusion_skipped", 0) or 0)
        pose = info.get("pose") or {}
        illum = info.get("illumination") or {}
        quality = 0.0
        if active or swapped:
            quality = (0.70 * max(0.0, min(1.0, sim))
                       + 0.15 * (1.0 - min(1.0, occ_skips / max(1, len(active))))
                       + 0.15 * (1.0 if swapped else 0.5))
            de = illum.get("delta_e_after")
            if isinstance(de, (int, float)):
                quality *= max(0.6, 1.0 - max(0.0, float(de) - 4.0) / 40.0)
            quality = round(max(0.0, min(1.0, quality)), 3)
        self._preview = {
            "faces": len(active), "held": len(held), "swapped": int(swapped),
            "tracking_state": state, "tracking_label": state_cn,
            # v6.3.0：跟踪状态机明细（新增字段，旧字段保持兼容）
            "tracking_fsm": snap["state"],
            "tracking_confidence": snap["max_confidence"],
            "tracking_tracks": snap["tracks"],
            "tracking_transitions": snap["transitions"],
            "tracking_recoveries": int(snap["stats"].get("recoveries", 0)),
            "identity_rejected": int(self._tracking_info.get("identity_rejected", 0)),
            "low_confidence_skipped": int(
                self._tracking_info.get("low_confidence_skipped", 0)),
            "redetect_requested": bool(self._tracking_info.get("redetect", False)),
            # v6.3.0：重新检测控制状态机可观测字段
            "redetect_state": self._redetect_state.value,
            "redetect_attempts": int(self._redetect_attempt_count),
            "redetect_reason": str(self._current_redetect_reason or ""),
            "redetect_failure": str(self._last_redetect_failure_reason or ""),
            "redetect_stats": dict(self._redetect_stats),
            # v6.3.2.1：帧队列统计（任务五：输入 / 丢弃 / 处理）
            "queue_submitted": int(self._queue_stats["submitted"]),
            "queue_dropped": int(self._queue_stats["dropped"]),
            "queue_processed": int(self._queue_stats["processed"]),
            "tracking_reason": str(self._tracking_info.get("reason", "")),
            # v6.3.1：结构化失败原因 / 轨迹清理 / 单帧错误计数
            "tracking_reasons": list(self._tracking_info.get("reasons") or []),
            "tracking_reason_counts": dict(snap.get("reasons") or {}),
            "tracking_expired": int(len(self._tracking_info.get("expired_ids") or [])),
            "frame_errors": int(self._error_count),
            "adaptive_errors": int(self._adaptive_errors),
            "adaptive_error": str(self._adaptive_error_msg or ""),
            "model": model, "fps": round(float(self._fps.fps), 1),
            "latency_ms": round(float(dt) * 1000.0, 1),
            "frame": int(self._frame_idx),
            "quality": quality,
            "quality_label": (f"{int(round(quality * 100))} 分"
                              if (active or swapped) else "待检测"),
            "identity_sim": round(sim, 3),
            "pose_label": str(pose.get("label") or ""),
            "occlusion_skipped": occ_skips,
            "parsing_backend": str((info.get("parsing") or {}).get("backend", "")),
            "illumination_delta_e": illum.get("delta_e_after"),
            "parsing_enabled": bool(self._parse_arg),
            "illumination_strength": float(self._illum_arg or 0.0),
            "adaptive_probe": dict(self._adaptive_info),
        }
        self.last_preview = dict(self._preview)

    def preview(self) -> dict:
        """当前实时质量预览数据（检测/跟踪/质量/模型/FPS/延迟）。"""
        return dict(self._preview or self.last_preview)

    def preview_text(self) -> str:
        """一行中文预览文本，供状态栏直接显示。"""
        p = self.preview()
        if not p:
            return "实时质量预览尚未开始"
        bits = [f"检测 {p.get('faces', 0)} 张"]
        if p.get("held"):
            bits.append(f"保持 {p.get('held')} 张")
        bits.append(f"跟踪：{p.get('tracking_label', '未知')}")
        bits.append(f"质量 {p.get('quality_label', '-')}")
        if p.get("faces") or p.get("swapped"):
            bits.append(f"身份 {float(p.get('identity_sim', 0.0)):.2f}")
            if p.get("occlusion_skipped"):
                bits.append(f"遮挡跳过 {p.get('occlusion_skipped')}")
        if p.get("pose_label"):
            bits.append(f"姿态：{p.get('pose_label')}")
        bits.append(f"模型：{p.get('model') or '未就绪'}")
        bits.append(f"{float(p.get('fps', 0.0)):.1f} fps")
        bits.append(f"{float(p.get('latency_ms', 0.0)):.0f} ms")
        return " · ".join(bits)


class VirtualCamera:
    """虚拟摄像头输出。优先用程序内置的 OBS 滤镜模块，不再依赖 OBS 主程序。

    两个后端：
    - builtin：`app/core/vcam.py` 直接写 OBS 虚拟摄像头共享内存，需要内置滤镜已注册；
    - obs：退回到 pyvirtualcam + 本机 OBS（仅在用户自己装了 OBS 时使用）。
    """

    def __init__(self) -> None:
        self._cam = None
        self._shared = None
        self._lock = threading.Lock()
        self.width = 0
        self.height = 0
        self.fps = 0
        self.device = ""
        self.error = ""
        self.backend = ""
        self._sent = 0
        self._last_push_ms = 0.0

    @property
    def active(self) -> bool:
        return self._cam is not None or self._shared is not None

    @property
    def frames(self) -> int:
        with self._lock:
            return self._sent

    @property
    def push_ms(self) -> float:
        """上一次写虚拟摄像头共享内存/后端发送的耗时（毫秒，真实采样，无运行时为 0）。"""
        with self._lock:
            return round(float(self._last_push_ms), 2)

    def available(self) -> tuple[bool, str]:
        """返回（能否使用，中文说明）。"""
        try:
            from . import vcam
            ok, msg = vcam.registered()
        except Exception as exc:
            ok, msg = False, f"内置虚拟摄像头不可用：{exc}"
        if ok:
            return True, msg

        module = None
        last = None
        for _ in range(2):
            try:
                import pyvirtualcam
                module = pyvirtualcam
                break
            except Exception as exc:
                last = exc
                # 精简系统可能缺 VC 运行库，PySide6 自带一份，加入搜索路径后重试
                try:
                    import os
                    import PySide6
                    os.add_dll_directory(os.path.dirname(PySide6.__file__))
                except Exception as exc:
                    note_swallowed('app/core/realtime.py:765 VirtualCamera.available', exc)
        if module is not None and _obs_installed():
            return True, "内置模块未注册，但检测到 OBS Studio，可用 OBS 后端输出。"
        return False, f"内置虚拟摄像头未安装（{msg}）；也没有检测到 OBS Studio。"

    def start(self, width: int, height: int, fps: int = 30) -> tuple[bool, str]:
        if self.active:
            return True, "虚拟摄像头已在运行"
        ok, msg = self.available()
        if not ok:
            self.error = msg
            return False, msg

        # 内置后端：分辨率必须偶数，且与写入端一致
        width, height = int(width) // 2 * 2, int(height) // 2 * 2
        try:
            from . import vcam
            builtin_ok, _ = vcam.registered()
        except Exception:
            builtin_ok = False

        if builtin_ok:
            try:
                shared = vcam.ObsSharedCam(width, height, fps)
                shared.open()
                shared.start()
                vcam.publish_default_format(width, height, fps)
            except Exception as exc:
                self.error = f"内置虚拟摄像头启动失败：{exc}"
                return False, self.error
            self._shared = shared
            self.backend = "builtin"
            self.device = vcam.DEVICE_NAME
            self.width, self.height, self.fps = width, height, fps
            self._sent = 0
            self.error = ""
            return True, f"已推送到 {self.device}（{width}×{height} {fps}fps，无需 OBS）"

        try:
            import pyvirtualcam
            cam = pyvirtualcam.Camera(width, height, fps, backend="obs", print_fps=False)
        except Exception as exc:
            self.error = (f"虚拟摄像头启动失败：{exc}。"
                          "请打开 OBS → 工具 → 虚拟摄像头 → 启动，然后重试。")
            return False, self.error
        self._cam = cam
        self.backend = "obs"
        self.width, self.height, self.fps = width, height, fps
        self.device = getattr(cam, "device", "OBS Virtual Camera")
        self._sent = 0
        self.error = ""
        return True, f"已推送到 {self.device}（{width}×{height} {fps}fps）"

    def send(self, bgr: np.ndarray) -> bool:
        if bgr is None:
            return False
        shared = self._shared
        if shared is not None:
            t_push = time.perf_counter()
            shared.push(bgr)
            push_ms = (time.perf_counter() - t_push) * 1000.0
            with self._lock:
                self._sent += 1
                self._last_push_ms = push_ms
            return True
        cam = self._cam
        if cam is None:
            return False
        import cv2
        h, w = bgr.shape[:2]
        if (w, h) != (self.width, self.height):
            bgr = cv2.resize(bgr, (self.width, self.height), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        t_push = time.perf_counter()
        with self._lock:
            try:
                cam.send(rgb)
                self._sent += 1
                self._last_push_ms = (time.perf_counter() - t_push) * 1000.0
            except Exception as exc:
                self.error = f"推流失败：{exc}"
                return False
        return True

    def stop(self) -> None:
        shared, self._shared = self._shared, None
        if shared is not None:
            try:
                shared.close()
            except Exception as exc:  # noqa: swallow 设备已断开时 close 会抛错，不能阻止停止流程
                self.error = f"关闭内置虚拟摄像头失败：{exc}"
        cam, self._cam = self._cam, None
        if cam is not None:
            try:
                cam.close()
            except Exception as exc:  # noqa: swallow 同上：OBS 后端关闭失败只记录
                self.error = f"关闭虚拟摄像头失败：{exc}"
        self.backend = ""


def _obs_installed() -> bool:
    """检测本机是否装了 OBS Studio。

    v6.3.1：不再写死 ``C:\\Program Files`` 盘符，改为按系统环境变量
    （ProgramFiles / ProgramFiles(x86) / ProgramW6432）拼接标准安装路径，
    既消除硬编码盘符警告，也兼容系统盘不是 C 盘的机器。
    """
    import os
    from pathlib import Path

    roots: list[Path] = []
    for key in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        value = os.environ.get(key, "").strip()
        if value:
            roots.append(Path(value) / "obs-studio")
    if not roots:
        roots.append(Path("obs-studio"))   # 非 Windows 或变量缺失时不探测
    relatives = (("bin", "64bit", "obs64.exe"),
                 ("bin", "32bit", "obs32.exe"),
                 ("data", "obs-plugins", "win-dshow", "virtualcam-install.bat"))
    for root in roots:
        for rel in relatives:
            try:
                if root.joinpath(*rel).exists():
                    return True
            except OSError:
                continue
    return False


class FrameStats:
    """滑动窗口帧率统计。"""

    def __init__(self, window: int = 30) -> None:
        self._t: deque[float] = deque(maxlen=window)

    def tick(self) -> None:
        self._t.append(time.time())

    @property
    def fps(self) -> float:
        if len(self._t) < 2:
            return 0.0
        span = self._t[-1] - self._t[0]
        return (len(self._t) - 1) / span if span > 0 else 0.0


class CameraCapture:
    """真实摄像头采集适配（服务层用，不依赖 Qt）。

    与界面里的 ``_FrameGrabber``（UI 抓帧线程）分工不同：这里是
    “打开 → 读帧 → 释放”的同步封装，供 ``RealtimeService`` 与无界面调用方
    按需驱动。不做任何伪造：打开失败、读帧失败都返回失败并带上可追踪原因。
    """

    def __init__(self, device_index: int = 0, width: int = 1280, height: int = 720,
                 fps: int = 30, mirror: bool = True) -> None:
        self.device_index = int(device_index)
        self.request_width = int(width)
        self.request_height = int(height)
        self.request_fps = int(fps)
        self.mirror = bool(mirror)
        self._cap = None
        self._frames = 0
        self._failures = 0
        self.last_error = ""

    # ---- 状态 ----
    @property
    def is_open(self) -> bool:
        return bool(self._cap is not None and self._cap.isOpened())

    @property
    def frames_read(self) -> int:
        return self._frames

    @property
    def read_failures(self) -> int:
        return self._failures

    @property
    def actual(self) -> dict:
        """协商后的真实参数；未打开时全部为 0（不猜设备规格）。"""
        if not self.is_open:
            return {"width": 0, "height": 0, "fps": 0.0}
        try:
            return {
                "width": int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0),
                "height": int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0),
                "fps": float(self._cap.get(cv2.CAP_PROP_FPS) or 0.0),
            }
        except Exception as exc:
            note_swallowed("app/core/realtime.py:CameraCapture.actual", exc)
            return {"width": 0, "height": 0, "fps": 0.0}

    # ---- 生命周期 ----
    def open(self) -> bool:
        """打开设备并读一帧验证。返回 True 才算真正可用。"""
        self.close()
        cap = None
        try:
            backend = getattr(cv2, "CAP_DSHOW", 0) if sys.platform == "win32" else 0
            cap = cv2.VideoCapture(self.device_index, backend) if backend \
                else cv2.VideoCapture(self.device_index)
            if not cap.isOpened():
                self.last_error = (f"无法打开第 {self.device_index} 个摄像头："
                                   "设备不存在或已被其它程序占用")
                cap.release()
                return False
            if self.request_width > 0:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.request_width)
            if self.request_height > 0:
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.request_height)
            if self.request_fps > 0:
                cap.set(cv2.CAP_PROP_FPS, self.request_fps)
            ok, frame = cap.read()
            if not ok or frame is None:
                self.last_error = "摄像头已打开但读不到画面：可能被其它程序占用或没有访问权限"
                cap.release()
                return False
            self._cap = cap
            self._frames = 0
            self._failures = 0
            self.last_error = ""
            return True
        except Exception as exc:
            self.last_error = f"打开摄像头异常：{type(exc).__name__}: {exc}"
            note_swallowed("app/core/realtime.py:CameraCapture.open", exc, level="warning")
            if cap is not None:
                try:
                    cap.release()
                except Exception as rel_exc:
                    note_swallowed("app/core/realtime.py:CameraCapture.open.release", rel_exc)
            return False

    def read(self) -> np.ndarray | None:
        """读一帧；失败返回 None 并记录原因（不静默）。"""
        if not self.is_open:
            self.last_error = "摄像头未打开"
            return None
        ok = False
        frame = None
        try:
            ok, frame = self._cap.read()
        except Exception as exc:
            note_swallowed("app/core/realtime.py:CameraCapture.read", exc, level="warning")
            ok, frame = False, None
        if not ok or frame is None:
            self._failures += 1
            self.last_error = "读取摄像头画面失败：设备可能被拔出或被其它程序占用"
            return None
        self._frames += 1
        return cv2.flip(frame, 1) if self.mirror else frame

    def close(self) -> None:
        cap, self._cap = self._cap, None
        if cap is None:
            return
        try:
            cap.release()
        except Exception as exc:
            note_swallowed("app/core/realtime.py:CameraCapture.close", exc)
