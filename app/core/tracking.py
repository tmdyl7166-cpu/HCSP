"""实时人脸跟踪状态机（v6.3.0）。

背景与问题
----------
v6.1/v6.2 的实时链路把“检测—跟踪—短暂保持”塞在 ``faces.TrackedDetector``
里，状态只有 ``init/tracking/holding/lost/recovered``，并且：

- 丢失后重新出现的人脸没有“身份再确认”这一步，几何关联一旦命中就直接
  复用旧轨迹的 box/landmark，遇到遮挡解除、镜头大幅移动时会把**过期身份
  与过期关键点**套到新画面上；
- 多张脸共用一份 hold 队列，一张丢失会把整组状态带偏；
- 低置信度帧没有统一的“安全跳过”闸门，抖动的检测框会直接进入换脸；
- 状态超时后没有明确的 ``FAILED`` 终点，只能被动等一次全图重检。

本模块把上述逻辑收敛成一张显式状态机，并对每张脸单独维护一条 ``Track``：

    DETECTING ──检测到人脸──> TRACKING
    TRACKING  ──本帧未观测到──> TEMPORARILY_LOST ──超过保持帧数──> REDETECTING
    REDETECTING ──检测到候选──> REIDENTIFYING ──身份/几何确认──> RECOVERED
    REIDENTIFYING ──确认失败（身份不符/几何漂移）──> 丢弃旧轨迹，新建轨迹
    RECOVERED ──平滑收敛若干帧──> TRACKING
    TEMPORARILY_LOST/REDETECTING ──超过最大丢失帧数──> FAILED（清空轨迹）

设计边界（与项目既有约定一致）：
- 本模块**不做模型推理**：检测/跟踪由 ``TrackedDetector`` 与引擎提供，
  身份相似度可通过 ``matcher`` 注入（有 ArcFace 时用余弦，没有时退化为
  几何 IoU 判定），保证没有模型也能跑通状态机与单元测试；
- 只使用标准库 + numpy，不引入新依赖；
- 每次状态转换写入 ``transitions``（含帧号与原因），可直接落日志/自检报告；
- ``release()`` 清空全部轨迹与引用，供实时线程退出时释放资源。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Iterable

import numpy as np

from .faces import TrackedFace

#: 兼容 v6.1/v6.2 预览文本里的旧状态名（init/tracking/holding/lost/recovered）
LEGACY_ALIASES: dict[str, str] = {
    "init": "DETECTING",
    "tracking": "TRACKING",
    "holding": "TEMPORARILY_LOST",
    "lost": "REDETECTING",
    "recovered": "RECOVERED",
    "failed": "FAILED",
}

STATE_LABELS_CN: dict[str, str] = {
    "DETECTING": "正在检测",
    "TRACKING": "跟踪中",
    "TEMPORARILY_LOST": "短暂丢失保持",
    "REDETECTING": "重新检测中",
    "REIDENTIFYING": "身份再确认",
    "RECOVERED": "已恢复",
    "FAILED": "人脸丢失",
}


class TrackingState(str, Enum):
    """单条轨迹与整机聚合状态共用的枚举。"""

    DETECTING = "DETECTING"
    TRACKING = "TRACKING"
    TEMPORARILY_LOST = "TEMPORARILY_LOST"
    REDETECTING = "REDETECTING"
    REIDENTIFYING = "REIDENTIFYING"
    RECOVERED = "RECOVERED"
    FAILED = "FAILED"

    @classmethod
    def normalize(cls, value: Any) -> "TrackingState":
        text = str(value or "").strip()
        if text.upper() in cls.__members__:
            return cls[text.upper()]
        alias = LEGACY_ALIASES.get(text.lower(), "")
        return cls[alias] if alias else cls.DETECTING

    @property
    def label(self) -> str:
        return STATE_LABELS_CN.get(self.value, self.value)

    @property
    def active(self) -> bool:
        """是否可以在这一帧真的去换脸（低置信度/保持态都不允许）。"""
        return self in (TrackingState.TRACKING, TrackingState.RECOVERED)

    @property
    def lost(self) -> bool:
        return self in (TrackingState.TEMPORARILY_LOST, TrackingState.REDETECTING,
                        TrackingState.REIDENTIFYING)


@dataclass
class TrackingConfig:
    """状态机参数；默认值对实时 480p/720p 保守，全部可由设置页覆盖。"""

    hold_frames: int = 6             # 短暂丢失时保留展示状态的最大帧数
    redetect_every: int = 4          # 丢失期间每隔多少帧请求一次全图重检
    max_lost_frames: int = 90        # 超过该帧数判定 FAILED 并清空轨迹
    min_confidence: float = 0.40     # 低于该置信度的轨迹不参与换脸
    confidence_decay: float = 0.92   # 未观测帧的置信度衰减
    score_smoothing: float = 0.50    # 新观测与历史置信度的 EMA 权重
    reidentify_iou: float = 0.30     # 无相似度函数时，恢复所需的最小 IoU
    reidentify_similarity: float = 0.55   # 有相似度函数时，恢复所需的最小相似度
    recovered_smooth_frames: int = 4  # 恢复后仍按“强平滑”处理的帧数
    recovered_alpha: float = 0.55    # 恢复后的平滑系数（低于常态，快速收敛）
    max_tracks: int = 8              # 轨迹上限，防止异常检测结果撑爆内存

    @classmethod
    def from_settings(cls) -> "TrackingConfig":
        """从设置读取（缺失/非法一律回退默认值）。"""

        def num(key: str, default, cast=float):
            try:
                from .settings import settings

                value = settings.get(key, default)
                if value is None:
                    return default
                return cast(value)
            except Exception:
                return default

        cfg = cls()
        cfg.hold_frames = max(0, num("tracking_hold_frames", cfg.hold_frames, int))
        cfg.redetect_every = max(1, num("tracking_redetect_every", cfg.redetect_every, int))
        cfg.max_lost_frames = max(cfg.hold_frames + 1,
                                  num("tracking_max_lost_frames", cfg.max_lost_frames, int))
        cfg.min_confidence = max(0.05, min(0.95, num("tracking_min_confidence",
                                                      cfg.min_confidence)))
        cfg.reidentify_similarity = max(0.05, min(0.95, num(
            "tracking_reidentify_similarity", cfg.reidentify_similarity)))
        cfg.recovered_smooth_frames = max(0, num("tracking_recovered_smooth_frames",
                                                 cfg.recovered_smooth_frames, int))
        return cfg


@dataclass
class Track:
    """单张脸的跟踪状态；字段独立于其他轨迹，多目标互不影响。"""

    id: int
    state: TrackingState = TrackingState.DETECTING
    confidence: float = 0.0
    box: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    landmark: np.ndarray = field(default_factory=lambda: np.zeros((5, 2), np.float32))
    age: int = 0                     # 存活帧数
    missed: int = 0                  # 连续未观测帧数
    lost_frames: int = 0             # 进入丢失态后的累计帧数
    reidentify_rounds: int = 0
    smooth_left: int = 0             # 恢复后剩余强平滑帧数
    recoveries: int = 0
    last_seen_frame: int = 0

    @property
    def held(self) -> bool:
        return self.state in (TrackingState.TEMPORARILY_LOST,
                              TrackingState.REDETECTING,
                              TrackingState.REIDENTIFYING)


@dataclass
class TrackingUpdate:
    """``TrackingStateMachine.update`` 的结果。"""

    active: list[TrackedFace] = field(default_factory=list)
    held: list[TrackedFace] = field(default_factory=list)
    state: TrackingState = TrackingState.DETECTING
    reason: str = ""
    should_redetect: bool = False
    fresh_ids: list[int] = field(default_factory=list)     # 刚刚重新确认的轨迹
    low_confidence_skipped: int = 0
    identity_rejected: int = 0
    transitions: list[dict] = field(default_factory=list)


def _iou(a: Iterable[float], b: Iterable[float]) -> float:
    ax, ay, aw, ah = [float(v) for v in list(a)[:4]]
    bx, by, bw, bh = [float(v) for v in list(b)[:4]]
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = max(0.0, aw) * max(0.0, ah) + max(0.0, bw) * max(0.0, bh) - inter
    return inter / union if union > 0 else 0.0


def _center_dist(a: Iterable[float], b: Iterable[float]) -> float:
    ax, ay, aw, ah = [float(v) for v in list(a)[:4]]
    bx, by, bw, bh = [float(v) for v in list(b)[:4]]
    dx = (ax + aw / 2.0) - (bx + bw / 2.0)
    dy = (ay + ah / 2.0) - (by + bh / 2.0)
    return float((dx * dx + dy * dy) ** 0.5)


def _landmark(value: Any) -> np.ndarray:
    try:
        arr = np.asarray(value, dtype=np.float32)
    except Exception:
        arr = np.zeros((5, 2), np.float32)
    if arr.shape != (5, 2):
        return np.zeros((5, 2), np.float32)
    return arr


class TrackingStateMachine:
    """多目标、带身份再确认与超时重置的实时跟踪状态机。

    ``matcher(prev_landmark, new_landmark, prev_box, new_box) -> float | None``：
    可选的身份相似度函数（例如 ArcFace 特征余弦）。返回 ``None`` 表示当前帧
    无法给出身份判断，此时退化为几何 IoU 判定，避免“没有识别模型就永远无法恢复”。
    """

    def __init__(self, config: TrackingConfig | None = None,
                 matcher: Callable[..., float | None] | None = None) -> None:
        self.config = config or TrackingConfig()
        self.matcher = matcher
        self._tracks: dict[int, Track] = {}
        self._next_id = 1
        self._frame = 0
        self._last_full_scan = -10 ** 9
        self._state = TrackingState.DETECTING
        self._released = False
        self.stats: dict[str, int] = {
            "frames": 0, "detections": 0, "recoveries": 0,
            "identity_rejected": 0, "low_confidence_skipped": 0,
            "redetect_requests": 0, "timeouts": 0, "scene_resets": 0,
            "tracks_created": 0, "held_frames": 0,
        }
        self.transitions: list[dict] = []

    # ------------------------------------------------------------------
    # 只读视图
    # ------------------------------------------------------------------
    @property
    def state(self) -> TrackingState:
        return self._state

    @property
    def legacy_state(self) -> str:
        """旧字段名（init/tracking/holding/lost/recovered），供旧代码读取。"""
        return {
            TrackingState.DETECTING: "init",
            TrackingState.TRACKING: "tracking",
            TrackingState.TEMPORARILY_LOST: "holding",
            TrackingState.REDETECTING: "lost",
            TrackingState.REIDENTIFYING: "lost",
            TrackingState.RECOVERED: "recovered",
            TrackingState.FAILED: "lost",
        }.get(self._state, "init")

    def tracks(self) -> list[Track]:
        return list(self._tracks.values())

    def recovery_alpha(self, track_id: int) -> float | None:
        """该轨迹本帧应使用的平滑系数；``None`` 表示用运行时默认值。"""
        track = self._tracks.get(track_id)
        if track is None or track.smooth_left <= 0:
            return None
        return max(0.0, min(0.98, float(self.config.recovered_alpha)))

    def snapshot(self) -> dict:
        tracks = self.tracks()
        return {
            "state": self._state.value,
            "label": self._state.label,
            "legacy": self.legacy_state,
            "tracks": len(tracks),
            "active": sum(1 for t in tracks if t.state.active),
            "held": sum(1 for t in tracks if t.held),
            "max_confidence": round(max([t.confidence for t in tracks], default=0.0), 3),
            "transitions": len(self.transitions),
            "stats": dict(self.stats),
        }

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def _emit(self, track: Track | None, old: TrackingState, new: TrackingState,
              reason: str = "") -> dict:
        event = {"frame": self._frame, "track": track.id if track else 0,
                 "from": old.value, "to": new.value, "reason": reason}
        self.transitions.append(event)
        if len(self.transitions) > 400:
            del self.transitions[:200]
        return event

    def _set_state(self, track: Track | None, new: TrackingState, reason: str = "",
                   events: list[dict] | None = None) -> None:
        old = track.state if track is not None else self._state
        if track is not None:
            if track.state is new:
                return
            track.state = new
        elif self._state is new:
            return
        else:
            self._state = new
        self._emit(track, old, new, reason)
        if events is not None:
            events.append({"frame": self._frame, "track": track.id if track else 0,
                           "from": old.value, "to": new.value, "reason": reason})

    def reset(self, reason: str = "") -> None:
        """清空轨迹（场景切换 / 停止实时预览时调用）。"""
        if self._tracks:
            self.transitions.append({"frame": self._frame, "track": 0,
                                     "from": self._state.value,
                                     "to": TrackingState.DETECTING.value,
                                     "reason": reason or "reset"})
        self._tracks.clear()
        self._next_id = 1
        self._last_full_scan = -10 ** 9
        self._state = TrackingState.DETECTING
        if reason:
            self.stats["scene_resets"] += 1

    def release(self) -> None:
        """释放全部引用（实时线程退出时调用）。"""
        self.reset("release")
        self._released = True
        self.matcher = None
        self._state = TrackingState.DETECTING

    # ------------------------------------------------------------------
    # 主更新
    # ------------------------------------------------------------------
    def update(self, faces: Iterable[Any] | None, *, frame_index: int | None = None,
               scene_changed: bool = False) -> TrackingUpdate:
        """喂入本帧**新观测到的**人脸（不含 held 副本），返回可换脸/仅展示的人脸。"""
        cfg = self.config
        if frame_index is not None:
            self._frame = int(frame_index)
        else:
            self._frame += 1
        self.stats["frames"] += 1
        out = TrackingUpdate(state=self._state)
        if self._released:
            out.reason = "状态机已释放"
            self._state = TrackingState.FAILED
            out.state = self._state
            return out
        if scene_changed:
            self.reset("scene_change")
            out.reason = "场景切换，清空轨迹"

        observed = [f for f in (faces or []) if f is not None]
        out.identity_rejected = 0
        out.should_redetect = False
        self._expire(out)

        if observed:
            self.stats["detections"] += len(observed)
            self._last_full_scan = self._frame
            self._associate(observed, out)
        else:
            self._mark_unobserved(self._tracks.values(), out)

        active = [t for t in self._tracks.values() if t.state.active]
        low = [t for t in active if t.confidence < cfg.min_confidence]
        for _track in low:
            self.stats["low_confidence_skipped"] += 1
        out.low_confidence_skipped = len(low)
        ready = [t for t in active if t.confidence >= cfg.min_confidence]
        ready.sort(key=lambda t: -(t.box[2] * t.box[3]))
        out.active = [self._face(track) for track in ready[:cfg.max_tracks]]
        out.held = [self._face(track, held=True) for track in self._tracks.values()
                    if track.held and track.confidence >= 0.15]

        # 聚合状态：刚恢复 → RECOVERED；任意活跃轨迹 → 跟踪；全部短暂丢失 → 保持
        if any(t.state is TrackingState.RECOVERED for t in self._tracks.values()):
            target = TrackingState.RECOVERED
        elif any(t.state is TrackingState.TRACKING for t in self._tracks.values()):
            target = TrackingState.TRACKING
        elif any(t.state is TrackingState.REIDENTIFYING for t in self._tracks.values()):
            target = TrackingState.REIDENTIFYING
        elif any(t.state is TrackingState.TEMPORARILY_LOST for t in self._tracks.values()):
            target = TrackingState.TEMPORARILY_LOST
        elif any(t.state is TrackingState.REDETECTING for t in self._tracks.values()):
            target = TrackingState.REDETECTING
        elif observed:
            target = TrackingState.TRACKING
        elif self._tracks:
            target = TrackingState.FAILED
        else:
            target = TrackingState.DETECTING
        if target is not self._state:
            self._set_state(None, target, out.reason or "aggregate")
            out.reason = out.reason or f"状态更新为 {target.value}"
        out.state = self._state
        if target in (TrackingState.TEMPORARILY_LOST, TrackingState.REDETECTING,
                      TrackingState.REIDENTIFYING):
            self.stats["held_frames"] += 1
        # 丢失期间请求全图重检：按 redetect_every 节流
        if target in (TrackingState.REDETECTING, TrackingState.TEMPORARILY_LOST,
                      TrackingState.REIDENTIFYING, TrackingState.FAILED) \
                and self._frame - self._last_full_scan >= cfg.redetect_every:
            out.should_redetect = True
            self._last_full_scan = self._frame
            self.stats["redetect_requests"] += 1
        return out

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    def _face(self, track: Track, held: bool = False) -> TrackedFace:
        score = max(0.0, min(0.99, float(track.confidence)))
        return TrackedFace(tuple(float(v) for v in track.box),
                           np.array(track.landmark, dtype=np.float32, copy=True),
                           score, int(track.id), bool(held),
                           track_state=track.state.value,
                           confidence=float(track.confidence))

    def _new_track(self, face: Any, out: TrackingUpdate) -> Track:
        track = Track(
            id=self._next_id, state=TrackingState.DETECTING,
            confidence=min(0.99, max(0.0, float(getattr(face, "score", 0.0) or 0.0))),
            box=tuple(float(v) for v in face.box),
            landmark=_landmark(getattr(face, "landmark", None)),
            last_seen_frame=self._frame)
        self._next_id += 1
        self._tracks[track.id] = track
        self.stats["tracks_created"] += 1
        self._set_state(track, TrackingState.TRACKING, "new_track", out.transitions)
        return track

    def _expire(self, out: TrackingUpdate) -> None:
        """超时重置：丢失过久的轨迹清空，避免无限保留过期身份。"""
        cfg = self.config
        for tid, track in list(self._tracks.items()):
            if track.missed >= cfg.max_lost_frames and track.held:
                self.stats["timeouts"] += 1
                self._tracks.pop(tid, None)
                out.transitions.append({"frame": self._frame, "track": tid,
                                        "from": track.state.value,
                                        "to": TrackingState.FAILED.value,
                                        "reason": "timeout"})
        if not self._tracks:
            self._next_id = 1

    def _similarity(self, track: Track, face: Any) -> float | None:
        if self.matcher is None:
            return None
        try:
            value = self.matcher(np.array(track.landmark, copy=True),
                                 _landmark(getattr(face, "landmark", None)),
                                 tuple(track.box), tuple(float(v) for v in face.box))
        except Exception:
            return None
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _associate(self, observed: list[Any], out: TrackingUpdate) -> None:
        cfg = self.config
        candidates: list[tuple[float, float, int, int]] = []
        for tid, track in self._tracks.items():
            for fi, face in enumerate(observed):
                iou = _iou(track.box, face.box)
                dist = _center_dist(track.box, face.box)
                size = max(8.0, float(track.box[2]), float(track.box[3]))
                if iou <= 0.0 and dist > size * 0.8:
                    continue
                candidates.append((iou, -dist, tid, fi))
        candidates.sort(key=lambda item: (-item[0], -item[1]))
        used_tracks: set[int] = set()
        used_faces: set[int] = set()
        for iou, _neg_dist, tid, fi in candidates:
            if tid in used_tracks or fi in used_faces:
                continue
            track = self._tracks.get(tid)
            face = observed[fi]
            if track is None:
                continue
            if track.held:
                # 身份再确认：优先用注入的相似度，没有则退化为几何 IoU
                sim = self._similarity(track, face)
                self._set_state(track, TrackingState.REIDENTIFYING,
                                "候选出现，开始身份再确认", out.transitions)
                track.reidentify_rounds += 1
                if sim is not None:
                    accepted = sim >= cfg.reidentify_similarity
                    why = (f"身份相似度 {sim:.2f} {'≥' if accepted else '<'} "
                           f"{cfg.reidentify_similarity:.2f}")
                else:
                    accepted = iou >= cfg.reidentify_iou
                    why = f"几何 IoU {iou:.2f} {'≥' if accepted else '<'} {cfg.reidentify_iou:.2f}"
                if not accepted:
                    # 拒绝把过期身份套到新目标上：旧轨迹继续等待，人脸另起新轨迹
                    self.stats["identity_rejected"] += 1
                    out.identity_rejected += 1
                    out.transitions.append({"frame": self._frame, "track": tid,
                                            "from": track.state.value,
                                            "to": track.state.value,
                                            "reason": "reidentify_rejected: " + why})
                    continue
                self._confirm(track, face, out, why)
            else:
                self._observe(track, face)
            used_tracks.add(tid)
            used_faces.add(fi)
        # 本帧没被任何观测命中的轨迹：单独进入保持/重检（多目标互不影响）
        unmatched = [t for tid, t in self._tracks.items() if tid not in used_tracks]
        if unmatched:
            self._mark_unobserved(unmatched, out)
        for fi, face in enumerate(observed):
            if fi in used_faces:
                continue
            if len(self._tracks) >= cfg.max_tracks:
                break
            self._new_track(face, out)

    def _observe(self, track: Track, face: Any) -> None:
        cfg = self.config
        score = min(0.99, max(0.0, float(getattr(face, "score", 0.0) or 0.0)))
        # 置信度动态管理：历史与当前按 EMA 融合，持续低分会平滑掉到阈值以下
        track.confidence = round(
            (1.0 - cfg.score_smoothing) * track.confidence
            + cfg.score_smoothing * score, 4)
        track.box = tuple(float(v) for v in face.box)
        track.landmark = _landmark(getattr(face, "landmark", None))
        track.age += 1
        track.missed = 0
        track.lost_frames = 0
        track.last_seen_frame = self._frame
        if track.smooth_left > 0:
            track.smooth_left -= 1
        if track.state is TrackingState.RECOVERED and track.smooth_left <= 0:
            self._set_state(track, TrackingState.TRACKING, "recovered_settled")
        elif track.state in (TrackingState.DETECTING, TrackingState.REIDENTIFYING):
            self._set_state(track, TrackingState.TRACKING, "observed")

    def _confirm(self, track: Track, face: Any, out: TrackingUpdate, why: str) -> None:
        """身份/几何确认通过：用**当前观测**替换旧状态并进入 RECOVERED。"""
        cfg = self.config
        score = min(0.99, max(0.0, float(getattr(face, "score", 0.0) or 0.0)))
        track.confidence = round(max(0.45, score), 4)
        track.box = tuple(float(v) for v in face.box)
        track.landmark = _landmark(getattr(face, "landmark", None))
        track.age += 1
        track.missed = 0
        track.lost_frames = 0
        track.last_seen_frame = self._frame
        track.recoveries += 1
        track.smooth_left = max(0, int(cfg.recovered_smooth_frames))
        self.stats["recoveries"] += 1
        self._set_state(track, TrackingState.RECOVERED, "reidentify_ok: " + why,
                        out.transitions)
        out.fresh_ids.append(track.id)

    def _mark_unobserved(self, tracks: Iterable[Track], out: TrackingUpdate) -> None:
        cfg = self.config
        for track in tracks:
            track.missed += 1
            track.lost_frames += 1
            track.confidence = round(max(0.0, track.confidence * cfg.confidence_decay), 4)
            if track.missed <= cfg.hold_frames:
                self._set_state(track, TrackingState.TEMPORARILY_LOST,
                                f"未观测到人脸（{track.missed}/{cfg.hold_frames}）",
                                out.transitions)
            else:
                self._set_state(track, TrackingState.REDETECTING,
                                "保持超时，转入重新检测", out.transitions)
