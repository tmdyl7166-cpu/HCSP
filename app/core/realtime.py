"""实时换脸与虚拟摄像头输出。

线程模型刻意保持简单：
- 界面线程每 33ms 取一次摄像头帧，压入“只保留最新一帧”的队列；
- 后台线程（QThread）不断取帧、换脸，把结果放在一个锁保护的槽位里；
- 界面线程下一次 tick 直接读槽位显示，不依赖跨线程信号，避免信号排队造成的卡顿。
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque

import cv2
import numpy as np
from PySide6.QtCore import QThread

from .faces import TrackedDetector
from .performance_monitor import ProcessingMode
from .scene_change import SceneChangeDetector
from .settings import settings
from .swap import SourceFace, SwapEngine
from .temporal_smoothing import MultiFaceSmoother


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

    def _scene_changed(self, frame: np.ndarray) -> bool:
        import cv2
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

    def apply(self, frame: np.ndarray, faces: list) -> np.ndarray:
        import cv2
        scene = self._scene_changed(frame)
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
        check_mask = np.zeros((h, w), np.float32)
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
            warped = cv2.warpAffine(self._prev_out, mat, (w, h),
                                    flags=cv2.INTER_LINEAR,
                                    borderMode=cv2.BORDER_REPLICATE)
            # 只在当前人脸椭圆内融合；眼、嘴单独挖空，不做任何平滑。
            mask = np.zeros((h, w), np.float32)
            cx, cy = cur.box[0] + cur.box[2] / 2, cur.box[1] + cur.box[3] / 2
            cv2.ellipse(mask, (int(cx), int(cy)),
                        (max(2, int(cur.box[2] * 0.42)), max(2, int(cur.box[3] * 0.50))),
                        0, 0, 360, 1.0, -1)
            for pt, rx, ry in ((cur_lm[0], 0.18, 0.11), (cur_lm[1], 0.18, 0.11),
                               (cur_lm[3:5].mean(axis=0), 0.30, 0.16)):
                cv2.ellipse(mask, (int(pt[0]), int(pt[1])),
                            (max(1, int(eye * rx)), max(1, int(eye * ry))),
                            0, 0, 360, 0.0, -1)
            check_mask = np.maximum(check_mask, mask)
            a = (mask * self.alpha)[..., None]
            out = (warped.astype(np.float32) * a
                   + out.astype(np.float32) * (1.0 - a)).clip(0, 255).astype(np.uint8)
            fused = True
        if fused:
            self.fused_frames += 1
        if fused and self.quality_gate:
            region = check_mask > 0.5
            if bool(region.any()):
                delta = float(np.mean(np.abs(out.astype(np.float32) - frame.astype(np.float32))[region]))
                if delta > self.quality_max_delta:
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
                                        key_every=_tracking_key_every(), max_missed=2)
        self._fuser = TemporalFuser(
            alpha=0.10,
            quality_gate=bool(settings.get("perf_fusion_quality_gate", True)),
            quality_max_delta=float(settings.get("fusion_quality_max_delta", 40.0) or 40.0))
        self._scene = SceneChangeDetector(
            threshold=float(settings.get("scene_change_threshold", 28.0)))
        self._smoother = MultiFaceSmoother(
            alpha=float(settings.get("smoother_alpha", 0.75)),
            low_conf_alpha=float(settings.get("smoother_low_conf_alpha", 0.90)),
            max_lost_frames=int(settings.get("smoother_max_lost_frames", 5)))
        # M3.3 Track ID 稳定绑定：缓存每个 track_id 对应的 SourceFace，避免身份跳变
        self._track_source_cache: dict[int, SourceFace] = {}
        self._track_lost_counts: dict[int, int] = {}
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
        # M3.3 来源变更时清空 track_id 缓存，避免身份跳变
        self._track_source_cache.clear()
        self._track_lost_counts.clear()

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
        # v6.2.1：参数变更后立即重新探测解析/光照条件
        self._probe_frame = 0

    # ---- 帧投递 / 取结果 ----
    def submit(self, frame: np.ndarray) -> None:
        """投递一帧；实时队列满时丢掉最旧的一帧，离线队列不丢帧。"""
        item = (frame, time.perf_counter())
        try:
            self._in.put_nowait(item)
        except queue.Full:
            try:
                self._in.get_nowait()
            except queue.Empty:
                pass
            try:
                self._in.put_nowait(item)
            except queue.Full:
                pass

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

    # ---- 线程体 ----
    def run(self) -> None:
        self._running = True
        # 一次性预热：Session 创建移出帧循环，失败也不让实时线程带着半初始化状态跑。
        if not self.engine.prewarm(include_restore=self._restore):
            self._error = f"实时换脸预热失败：{self.engine.status.detail or self.engine._last_error}"
            self._running = False
            return
        self._tracker = TrackedDetector(self.engine.detect,
                                        key_every=_tracking_key_every(), max_missed=2)
        self._fuser.reset()
        while self._running:
            try:
                frame, enqueued = self._in.get(timeout=0.2)
            except queue.Empty:
                continue
            source = self._source
            if source is None:
                self._store(frame, 0, 0.0)
                continue
            wait_ms = (time.perf_counter() - enqueued) * 1000.0
            t0 = time.perf_counter()
            try:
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
                    self._tracker = TrackedDetector(
                        self.engine.detect,
                        key_every=_tracking_key_every(), max_missed=2)
                    self._fuser.reset()
                    self._smoother.reset()
                    # M3.3 场景切换时清空 track_id 缓存，避免旧场景身份污染新场景
                    self._track_source_cache.clear()
                    self._track_lost_counts.clear()
                prev_detect = float(self._tracker.stats.get("detect_ms", 0.0))
                prev_track = float(self._tracker.stats.get("track_ms", 0.0))
                faces = self._tracker.detect(frame, gray=gray)
                # M3.2 时域平滑：对每张人脸的 box 和 landmark 做 EMA 平滑，消除帧间抖动
                smoothed_faces = []
                for f in faces:
                    track_id = getattr(f, "track_id", 0)
                    s_box, s_lm = self._smoother.update(
                        track_id, f.box, f.landmark, float(getattr(f, "score", 0.0)))
                    # 创建平滑后的副本，不修改原始 TrackedFace 对象
                    smoothed_faces.append(type(f)(
                        box=s_box, landmark=s_lm,
                        score=float(getattr(f, "score", 0.0)),
                        track_id=track_id))
                stats = self._tracker.stats
                # v6.1：短暂丢失保持的 held 人脸只用于状态/叠框展示，不用于贴图
                active_faces = [f for f in smoothed_faces if not getattr(f, "held", False)]
                # v6.2.1：实时也按素材条件触发解析与光照匹配（每 4 帧探测一次）
                parse_arg, illum_arg = self._adaptive_modules(
                    frame, active_faces, scene_changed=scene_changed)
                out, n = self.engine.swap(
                    frame, source, None, restore=self._restore,
                    color=self._color, feather=self._feather,
                    only_largest=self._only_largest, faces=active_faces,
                    mode=self._mode, queue_wait_ms=wait_ms,
                    frame_index=self._frame_idx,
                    detect_ms=float(stats.get("detect_ms", 0.0)) - prev_detect,
                    track_ms=float(stats.get("track_ms", 0.0)) - prev_track,
                    restore_strength=self._restore_strength,
                    face_parsing=parse_arg,
                    illumination_strength=illum_arg)
                self._frame_idx += 1
                if self._temporal and n > 0:
                    out = self._fuser.apply(out, active_faces)
                if scale != 1.0:
                    out = _resize(out, 1.0 / scale)
            except Exception as exc:  # 单帧失败不终止整条链路，保留上一帧避免虚拟摄像头蓝屏
                self._error = f"实时换脸出错：{exc}"
                self._frame_idx += 1
                if self._latest is not None:
                    # 继续暴露最后一帧有效结果，避免消费端（虚拟摄像头）长时间无新帧
                    pass
                continue
            dt = time.perf_counter() - t0
            self.last_ms = dt * 1000.0
            self._fps.tick()
            self._update_preview(smoothed_faces, n, dt)
            self._store(out, n, dt)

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
        except Exception:
            pass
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
        except Exception:
            pass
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
        state = getattr(self._tracker, "state", "init")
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
        state_cn = {"init": "初始化", "tracking": "跟踪中", "holding": "短暂丢失保持",
                    "lost": "人脸丢失", "recovered": "已恢复"}.get(state, str(state))
        self._preview = {
            "faces": len(active), "held": len(held), "swapped": int(swapped),
            "tracking_state": state, "tracking_label": state_cn,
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

    @property
    def active(self) -> bool:
        return self._cam is not None or self._shared is not None

    @property
    def frames(self) -> int:
        return self._sent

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
                except Exception:
                    pass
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
            shared.push(bgr)
            self._sent += 1
            return True
        cam = self._cam
        if cam is None:
            return False
        import cv2
        h, w = bgr.shape[:2]
        if (w, h) != (self.width, self.height):
            bgr = cv2.resize(bgr, (self.width, self.height), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        with self._lock:
            try:
                cam.send(rgb)
                self._sent += 1
            except Exception as exc:
                self.error = f"推流失败：{exc}"
                return False
        return True

    def stop(self) -> None:
        shared, self._shared = self._shared, None
        if shared is not None:
            try:
                shared.close()
            except Exception:
                pass
        cam, self._cam = self._cam, None
        if cam is not None:
            try:
                cam.close()
            except Exception:
                pass
        self.backend = ""


def _obs_installed() -> bool:
    from pathlib import Path
    for p in (r"C:\Program Files\obs-studio\bin\64bit\obs64.exe",
              r"C:\Program Files (x86)\obs-studio\bin\32bit\obs32.exe",
              r"C:\Program Files\obs-studio\data\obs-plugins\win-dshow\virtualcam-install.bat"):
        if Path(p).exists():
            return True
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
