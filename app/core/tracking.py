"""实时人脸跟踪状态机（v6.3.0 引入，v6.3.1 增强恢复与可观测性）。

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

v6.3.1 增强（对应“实时人脸合成稳定性升级”）：

- **短暂丢失 / 遮挡 / 大幅动作恢复**：为每条轨迹维护速度估计，关联时用
  “预测框”而非上一帧静态框做门限，快速移动也能命中；保持态使用更大的
  搜索门限（``reidentify_search_scale``）；
- **身份再确认**：优先用注入的相似度（ArcFace 余弦或外观直方图），缺失时
  退化为“预测框 IoU”或“关键点归一化形状距离”，快速转头/侧脸时形状判据
  比 IoU 更稳；连续拒绝超过 ``max_reidentify_rounds`` 次直接丢弃旧轨迹，
  避免过期身份长期悬挂；
- **低置信度帧策略**：低分观测只衰减置信度、不覆盖最后一次可信的
  box/landmark（防止抖动污染轨迹），连续低分超过 ``low_conf_patience``
  帧转入保持/重检；
- **防止旧数据污染新轨迹**：确认恢复时只用**当前观测**覆盖 box/landmark，
  清空速度与拒绝计数，并通过 ``fresh_ids`` 通知调用方清掉旧平滑器；
- **轨迹清理**：``expired_ids`` 返回本帧被超时/身份不匹配丢弃的轨迹号，
  ``cleanup(keep_ids)`` 主动清理；``release()`` 释放全部引用；
- **结构化失败原因**：``reasons`` / ``reason_counts`` 记录
  ``FailureReason`` 枚举码（低置信度、身份不匹配、几何漂移、超时、
  场景切换、大幅运动、重检请求等），供日志与自检报告直接消费。

设计边界（与项目既有约定一致）：
- 本模块**不做模型推理**：检测/跟踪由 ``TrackedDetector`` 与引擎提供，
  身份相似度可通过 ``matcher`` 注入（有 ArcFace 时用余弦，没有时退化为
  几何 IoU 判定），保证没有模型也能跑通状态机与单元测试；
- ``matcher`` 兼容旧签名 ``(prev_lm, new_lm, prev_box, new_box)``，也接受
  可选关键字参数 ``track_id``（调用方据此取该轨迹最后一次可信的参考帧）；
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


class FailureReason(str, Enum):
    """结构化失败/事件原因码（写入 ``reasons`` 与 ``reason_counts``）。"""

    LOW_CONFIDENCE = "low_confidence"            # 低置信度观测被安全跳过
    LOW_CONFIDENCE_HOLD = "low_confidence_hold"  # 连续低置信度，转入保持/重检
    IDENTITY_MISMATCH = "identity_mismatch"      # 身份再确认未通过
    IDENTITY_DROPPED = "identity_dropped"        # 拒绝次数超限，丢弃旧轨迹
    GEOMETRY_DRIFT = "geometry_drift"            # 几何漂移过大，拒绝复用旧身份
    TRACK_TIMEOUT = "track_timeout"              # 丢失超时，清空轨迹
    SCENE_CHANGE = "scene_change"                # 场景切换，清空轨迹
    RAPID_MOTION = "rapid_motion"                # 大幅动作，用预测框命中
    REDETECT_REQUIRED = "redetect_required"      # 丢失期间请求全图重检
    RECOVERED = "recovered"                      # 身份确认恢复
    NEW_TRACK = "new_track"                      # 新建轨迹
    RELEASED = "released"                        # 状态机已释放
    STALE_LANDMARK = "stale_landmark"            # 候选关键点形状异常，忽略


REASON_LABELS_CN: dict[str, str] = {
    FailureReason.LOW_CONFIDENCE.value: "低置信度跳过",
    FailureReason.LOW_CONFIDENCE_HOLD.value: "连续低置信度转入保持",
    FailureReason.IDENTITY_MISMATCH.value: "身份不匹配",
    FailureReason.IDENTITY_DROPPED.value: "拒绝超限丢弃旧轨迹",
    FailureReason.GEOMETRY_DRIFT.value: "几何漂移",
    FailureReason.TRACK_TIMEOUT.value: "跟踪超时",
    FailureReason.SCENE_CHANGE.value: "场景切换",
    FailureReason.RAPID_MOTION.value: "大幅动作",
    FailureReason.REDETECT_REQUIRED.value: "请求重新检测",
    FailureReason.RECOVERED.value: "身份恢复",
    FailureReason.NEW_TRACK.value: "新建轨迹",
    FailureReason.RELEASED.value: "状态机已释放",
    FailureReason.STALE_LANDMARK.value: "关键点过期",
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
    # ---- v6.3.1 稳定性增强（全部有安全默认值）----
    low_conf_patience: int = 6       # 连续低置信度观测超过该帧数转入保持/重检
    low_conf_decay: float = 0.85     # 低置信度观测的置信度衰减系数
    reidentify_shape: float = 0.35   # 关键点归一化形状距离上限（眼距倍数）
    reidentify_search_scale: float = 2.0   # 保持态搜索门限（相对人脸尺寸），增大以适应大幅动作后的重新检测
    active_search_scale: float = 0.8       # 活跃态搜索门限（相对人脸尺寸）
    max_reidentify_rounds: int = 5   # 连续拒绝超过该次数直接丢弃旧轨迹
    velocity_damping: float = 0.6    # 速度估计阻尼（0=不用预测，1=完全外推）
    max_velocity: float = 0.6        # 速度上限（人脸尺寸/帧），防止异常外推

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
        cfg.low_conf_patience = max(1, num("tracking_low_conf_patience",
                                           cfg.low_conf_patience, int))
        cfg.max_reidentify_rounds = max(1, num("tracking_max_reidentify_rounds",
                                               cfg.max_reidentify_rounds, int))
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
    # v6.3.1：运动预测与拒绝计数（用于大幅动作恢复 / 过期身份清理）
    velocity: tuple[float, float] = (0.0, 0.0)   # 人脸中心每帧位移（像素）
    low_conf_streak: int = 0         # 连续低置信度观测帧数
    reject_rounds: int = 0           # 身份再确认连续拒绝次数
    last_score: float = 0.0          # 最后一次原始检测分（未平滑）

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
    # v6.3.1：被超时/身份不匹配丢弃的轨迹号（调用方据此清理平滑器与参考帧）
    expired_ids: list[int] = field(default_factory=list)
    # v6.3.1：本帧结构化原因（[{code, track, detail}]）
    reasons: list[dict] = field(default_factory=list)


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


def _shape_distance(a: np.ndarray, b: np.ndarray) -> float:
    """关键点归一化形状距离（单位：眼距），与平移/缩放无关。

    快速转头、侧脸时检测框 IoU 会明显下降，但五点之间的相对几何仍连续，
    因此用“减眼中点 + 除以眼距”的方式比较形状，作为恢复判据的兜底。
    """
    try:
        la = np.asarray(a, dtype=np.float32).reshape(5, 2)
        lb = np.asarray(b, dtype=np.float32).reshape(5, 2)
    except Exception:
        return 9.9
    if not np.isfinite(la).all() or not np.isfinite(lb).all():
        return 9.9
    eye_a = max(2.0, float(np.linalg.norm(la[1] - la[0])))
    eye_b = max(2.0, float(np.linalg.norm(lb[1] - lb[0])))
    na = (la - (la[0] + la[1]) / 2.0) / eye_a
    nb = (lb - (lb[0] + lb[1]) / 2.0) / eye_b
    return float(np.mean(np.linalg.norm(na - nb, axis=1)))


def _box_center(box: Iterable[float]) -> tuple[float, float]:
    x, y, w, h = [float(v) for v in list(box)[:4]]
    return x + w / 2.0, y + h / 2.0


def _predict_box(track: "Track", missed: int, max_velocity: float) -> tuple[float, float, float, float]:
    """用轨迹速度外推当前位置：快速转头/大幅移动后仍能落在同一搜索门限内。"""
    x, y, w, h = [float(v) for v in track.box[:4]]
    vx, vy = track.velocity
    scale = max(8.0, max(w, h))
    limit = max(0.05, float(max_velocity)) * scale
    steps = max(0, min(int(missed), 12))
    dx = max(-limit, min(limit, vx * steps))
    dy = max(-limit, min(limit, vy * steps))
    return (x + dx, y + dy, w, h)


class TrackingStateMachine:
    """多目标、带身份再确认与超时重置的实时跟踪状态机。

    ``matcher(prev_landmark, new_landmark, prev_box, new_box, track_id=...) -> float | None``：
    可选的身份相似度函数（例如 ArcFace 特征余弦或外观直方图相似度）。
    返回 ``None`` 表示当前帧无法给出身份判断，此时退化为几何判据
    （预测框 IoU / 关键点归一化形状距离），避免“没有识别模型就永远无法恢复”。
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
            "rapid_motion_hits": 0, "geometry_recoveries": 0,
            "low_confidence_holds": 0, "identity_drops": 0,
            "stale_landmarks": 0,
        }
        self.transitions: list[dict] = []
        # v6.3.1：结构化原因计数与最近日志（有界，避免长时间运行无限增长）
        self.reason_counts: dict[str, int] = {}
        self.reason_log: list[dict] = []

    # ------------------------------------------------------------------
    # 结构化原因
    # ------------------------------------------------------------------
    def _note_reason(self, code: FailureReason | str, out: TrackingUpdate | None,
                     track: Track | None = None, detail: str = "") -> None:
        key = code.value if isinstance(code, FailureReason) else str(code)
        self.reason_counts[key] = int(self.reason_counts.get(key, 0)) + 1
        event = {"frame": self._frame, "code": key,
                 "label": REASON_LABELS_CN.get(key, key),
                 "track": track.id if track is not None else 0,
                 "detail": str(detail or "")[:200]}
        self.reason_log.append(event)
        if len(self.reason_log) > 400:
            del self.reason_log[:200]
        if out is not None:
            out.reasons.append(dict(event))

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
            "reasons": dict(self.reason_counts),
        }

    def track_ids(self) -> list[int]:
        return sorted(self._tracks)

    def cleanup(self, keep_ids: Iterable[int] | None = None) -> list[int]:
        """主动清理轨迹：只保留 ``keep_ids``（默认清空全部），返回被移除的轨迹号。

        供实时线程在停止/切场景/发现外部状态丢失时同步清理平滑器与参考帧。
        """
        if keep_ids is None:
            keep = set()
        else:
            keep = {int(i) for i in keep_ids}
        removed = [tid for tid in self._tracks if tid not in keep]
        for tid in removed:
            self._tracks.pop(tid, None)
        if not self._tracks:
            self._next_id = 1
        return removed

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
        self.reason_log.clear()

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
        self._frame_low_skipped = 0
        out = TrackingUpdate(state=self._state)
        if self._released:
            out.reason = "状态机已释放"
            self._note_reason(FailureReason.RELEASED, out)
            self._state = TrackingState.FAILED
            out.state = self._state
            return out
        if scene_changed:
            self.reset("scene_change")
            out.reason = "场景切换，清空轨迹"
            self._note_reason(FailureReason.SCENE_CHANGE, out, detail="scene_changed=True")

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
        # 本帧因低置信度被安全跳过的轨迹数（含刚转入保持态的低分轨迹）
        out.low_confidence_skipped = max(len(low), int(self._frame_low_skipped))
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
            self._note_reason(FailureReason.REDETECT_REQUIRED, out,
                              detail=f"state={target.value}")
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
        score = min(0.99, max(0.0, float(getattr(face, "score", 0.0) or 0.0)))
        track = Track(
            id=self._next_id, state=TrackingState.DETECTING,
            confidence=score,
            box=tuple(float(v) for v in face.box),
            landmark=_landmark(getattr(face, "landmark", None)),
            last_seen_frame=self._frame, last_score=score)
        self._next_id += 1
        self._tracks[track.id] = track
        self.stats["tracks_created"] += 1
        self._set_state(track, TrackingState.TRACKING, "new_track", out.transitions)
        self._note_reason(FailureReason.NEW_TRACK, out, track)
        if score < self.config.min_confidence:
            # 新出现的人脸本身就低于置信度门槛：建立轨迹用于后续恢复，
            # 但本帧标记为低置信度跳过并记录结构化原因。
            self._frame_low_skipped = int(getattr(self, "_frame_low_skipped", 0)) + 1
            self._note_reason(FailureReason.LOW_CONFIDENCE, out, track,
                              detail=f"新轨迹 score={score:.2f}")
        return track

    def _expire(self, out: TrackingUpdate) -> None:
        """超时重置：丢失过久的轨迹清空，避免无限保留过期身份。"""
        cfg = self.config
        for tid, track in list(self._tracks.items()):
            if track.missed >= cfg.max_lost_frames and track.held:
                self.stats["timeouts"] += 1
                self._tracks.pop(tid, None)
                out.expired_ids.append(tid)
                out.transitions.append({"frame": self._frame, "track": tid,
                                        "from": track.state.value,
                                        "to": TrackingState.FAILED.value,
                                        "reason": "timeout"})
                self._note_reason(FailureReason.TRACK_TIMEOUT, out, track,
                                  detail=f"missed={track.missed}")
        if not self._tracks:
            self._next_id = 1

    def _similarity(self, track: Track, face: Any) -> float | None:
        if self.matcher is None:
            return None
        args = (np.array(track.landmark, copy=True),
                _landmark(getattr(face, "landmark", None)),
                tuple(track.box), tuple(float(v) for v in face.box))
        try:
            try:
                value = self.matcher(*args, track_id=track.id)
            except TypeError:
                # 兼容只接受 4 个位置参数的旧 matcher
                value = self.matcher(*args)
        except Exception:
            return None
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _drop_track(self, track: Track, out: TrackingUpdate, code: FailureReason,
                    detail: str = "") -> None:
        """丢弃一条轨迹（身份不匹配 / 过期），并通知调用方清理关联资源。"""
        self._tracks.pop(track.id, None)
        if track.id not in out.expired_ids:
            out.expired_ids.append(track.id)
        out.transitions.append({"frame": self._frame, "track": track.id,
                                "from": track.state.value,
                                "to": TrackingState.FAILED.value,
                                "reason": f"{code.value}: {detail}"})
        self._note_reason(code, out, track, detail)
        if code is FailureReason.IDENTITY_DROPPED:
            self.stats["identity_drops"] += 1
        # 注意：这里不重置 _next_id —— 丢弃旧身份后必须换新轨迹号，
        # 否则同一帧新建的轨迹会复用旧号，与调用方的平滑器/参考帧键冲突。

    def _associate(self, observed: list[Any], out: TrackingUpdate) -> None:
        cfg = self.config
        # (iou, -dist, tid, fi, moved) —— 用运动预测框做门限，快速移动也能命中
        candidates: list[tuple[float, float, int, int, bool]] = []
        for tid, track in self._tracks.items():
            pred = _predict_box(track, track.missed, cfg.max_velocity)
            gate = max(8.0, float(track.box[2]), float(track.box[3])) * (
                cfg.reidentify_search_scale if track.held else cfg.active_search_scale)
            moved = abs(pred[0] - track.box[0]) > 1.0 or abs(pred[1] - track.box[1]) > 1.0
            for fi, face in enumerate(observed):
                iou_next = _iou(pred, face.box)
                dist = _center_dist(pred, face.box)
                if iou_next <= 0.0 and dist > gate:
                    continue
                candidates.append((iou_next, -dist, tid, fi, moved))
        candidates.sort(key=lambda item: (-item[0], -item[1]))
        used_tracks: set[int] = set()
        used_faces: set[int] = set()
        for iou_value, _neg_dist, tid, fi, moved in candidates:
            if tid in used_tracks or fi in used_faces:
                continue
            track = self._tracks.get(tid)
            face = observed[fi]
            if track is None:
                continue
            if track.held:
                # 身份再确认：优先用注入的相似度，没有则退化为几何判据
                sim = self._similarity(track, face)
                self._set_state(track, TrackingState.REIDENTIFYING,
                                "候选出现，开始身份再确认", out.transitions)
                track.reidentify_rounds += 1
                if sim is not None:
                    accepted = sim >= cfg.reidentify_similarity
                    why = (f"身份相似度 {sim:.2f} {'≥' if accepted else '<'} "
                           f"{cfg.reidentify_similarity:.2f}")
                else:
                    shape = _shape_distance(track.landmark,
                                            _landmark(getattr(face, "landmark", None)))
                    accepted = (iou_value >= cfg.reidentify_iou
                                or shape <= cfg.reidentify_shape)
                    why = (f"几何 IoU {iou_value:.2f} / 形状距离 {shape:.2f} "
                           f"（IoU≥{cfg.reidentify_iou:.2f} 或 形状≤{cfg.reidentify_shape:.2f}）")
                    if accepted:
                        self.stats["geometry_recoveries"] += 1
                if moved and accepted:
                    self.stats["rapid_motion_hits"] += 1
                    self._note_reason(FailureReason.RAPID_MOTION, out, track,
                                      detail=f"预测框命中（missed={track.missed}）")
                if not accepted:
                    # 拒绝把过期身份套到新目标上：旧轨迹继续等待，人脸另起新轨迹
                    self.stats["identity_rejected"] += 1
                    out.identity_rejected += 1
                    track.reject_rounds += 1
                    out.transitions.append({"frame": self._frame, "track": tid,
                                            "from": track.state.value,
                                            "to": track.state.value,
                                            "reason": "reidentify_rejected: " + why})
                    self._note_reason(FailureReason.IDENTITY_MISMATCH, out, track, why)
                    if track.reject_rounds >= cfg.max_reidentify_rounds:
                        # 多次确认都不是同一个人：丢弃旧轨迹，新目标另起轨迹
                        self._drop_track(track, out, FailureReason.IDENTITY_DROPPED,
                                         f"连续拒绝 {track.reject_rounds} 次")
                    continue
                self._confirm(track, face, out, why)
            else:
                if moved and iou_value > 0.0:
                    self.stats["rapid_motion_hits"] += 1
                self._observe(track, face, out)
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

    def _observe(self, track: Track, face: Any, out: TrackingUpdate | None = None) -> None:
        cfg = self.config
        score = min(0.99, max(0.0, float(getattr(face, "score", 0.0) or 0.0)))
        track.age += 1
        track.missed = 0
        track.lost_frames = 0
        track.last_seen_frame = self._frame
        track.last_score = score
        track.reject_rounds = 0
        if score < cfg.min_confidence:
            # 低置信度帧：只衰减置信度、不覆盖最后一次可信的 box/landmark，
            # 避免抖动框污染轨迹；连续低分超过容忍帧数则按未观测处理。
            track.confidence = round(max(0.0, track.confidence * cfg.low_conf_decay), 4)
            track.low_conf_streak += 1
            self._frame_low_skipped = int(getattr(self, "_frame_low_skipped", 0)) + 1
            if track.low_conf_streak in (1, cfg.low_conf_patience):
                self._note_reason(FailureReason.LOW_CONFIDENCE, out, track,
                                  detail=f"score={score:.2f} 连续 {track.low_conf_streak} 帧")
            if track.low_conf_streak > cfg.low_conf_patience:
                self.stats["low_confidence_holds"] += 1
                self._note_reason(FailureReason.LOW_CONFIDENCE_HOLD, out, track,
                                  detail=f"连续低置信度 {track.low_conf_streak} 帧")
                holder = out if out is not None else TrackingUpdate()
                self._mark_unobserved([track], holder)
                if out is None:
                    out = holder
                return
        else:
            track.low_conf_streak = 0
            # 置信度动态管理：历史与当前按 EMA 融合
            track.confidence = round(
                (1.0 - cfg.score_smoothing) * track.confidence
                + cfg.score_smoothing * score, 4)
            old_cx, old_cy = _box_center(track.box)
            new_box = tuple(float(v) for v in face.box)
            new_cx, new_cy = _box_center(new_box)
            size = max(8.0, float(track.box[2]), float(track.box[3]))
            limit = max(0.05, float(cfg.max_velocity)) * size
            vx = max(-limit, min(limit, new_cx - old_cx))
            vy = max(-limit, min(limit, new_cy - old_cy))
            damping = max(0.0, min(1.0, float(cfg.velocity_damping)))
            if track.age <= 1:
                track.velocity = (0.0, 0.0)
            else:
                track.velocity = (
                    round(damping * vx + (1 - damping) * track.velocity[0], 3),
                    round(damping * vy + (1 - damping) * track.velocity[1], 3))
            # 只用当前观测覆盖（旧关键点不会残留到新画面）
            track.box = new_box
            track.landmark = _landmark(getattr(face, "landmark", None))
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
        old_cx, old_cy = _box_center(track.box)
        new_box = tuple(float(v) for v in face.box)
        new_cx, new_cy = _box_center(new_box)
        track.confidence = round(max(0.45, score), 4)
        track.box = new_box
        track.landmark = _landmark(getattr(face, "landmark", None))
        track.age += 1
        track.missed = 0
        track.lost_frames = 0
        track.last_seen_frame = self._frame
        track.last_score = score
        track.reject_rounds = 0
        track.low_conf_streak = 0
        track.velocity = (0.0, 0.0)
        track.recoveries += 1
        track.smooth_left = max(0, int(cfg.recovered_smooth_frames))
        self.stats["recoveries"] += 1
        self._set_state(track, TrackingState.RECOVERED, "reidentify_ok: " + why,
                        out.transitions)
        self._note_reason(FailureReason.RECOVERED, out, track,
                          detail=f"move=({new_cx - old_cx:.1f},{new_cy - old_cy:.1f}) {why}")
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
