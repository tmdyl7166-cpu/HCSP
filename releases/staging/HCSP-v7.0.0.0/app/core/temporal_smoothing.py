"""人脸关键点与检测框时域平滑：消除帧间抖动，避免换脸位置跳变。

采用一维 EMA（指数移动平均）滤波，独立对 box(x,y,w,h) 和 5 点 landmark 做平滑。
检测置信度低时自动增大平滑系数（更依赖历史），避免抖动的检测框导致换脸闪烁。
场景切换或跟踪丢失时重置滤波器状态。
"""
from __future__ import annotations

import numpy as np
from .error_log import note_swallowed


class FaceSmoother:
    """对单张人脸的 box 和 landmark 做 EMA 时域平滑。"""

    def __init__(self, alpha: float = 0.75, low_conf_alpha: float = 0.90) -> None:
        """
        alpha: 正常置信度下的平滑系数（0-1，越大越依赖历史，越平滑但延迟越大）。
        low_conf_alpha: 低置信度下的平滑系数。
        """
        self.alpha = max(0.0, min(1.0, float(alpha)))
        self.low_conf_alpha = max(0.0, min(1.0, float(low_conf_alpha)))
        self._box: np.ndarray | None = None      # (4,) float32 [x, y, w, h]
        self._lm: np.ndarray | None = None       # (5, 2) float32
        self._initialized = False

    def update(self, box: tuple[float, float, float, float],
               landmark: np.ndarray,
               score: float = 1.0,
               alpha: float | None = None) -> tuple[tuple[float, float, float, float], np.ndarray]:
        """用当前帧检测结果更新平滑状态，返回平滑后的 box 和 landmark。

        运动自适应平滑：静止/小抖动时维持 ``alpha`` 防抖；快速转头/大幅位移时
        （按双眼距归一化位移）平滑降低历史权重，消除低帧率下的拖尾与延迟。

        v6.3.0：``alpha`` 可由跟踪状态机传入（例如身份恢复后的收敛阶段），
        传 ``None`` 时保持原有“正常/低置信度”两档策略。
        """
        cur_box = np.array([box[0], box[1], box[2], box[3]], dtype=np.float32)
        cur_lm = np.asarray(landmark, dtype=np.float32).reshape(5, 2)
        a = self.low_conf_alpha if score < 0.40 else self.alpha
        if alpha is not None:
            try:
                a = max(0.0, min(1.0, float(alpha)))
            except (TypeError, ValueError) as exc:
                note_swallowed('app/core/temporal_smoothing.py:44 FaceSmoother.update', exc)

        if not self._initialized:
            self._box = cur_box.copy()
            self._lm = cur_lm.copy()
            self._initialized = True
            return (float(cur_box[0]), float(cur_box[1]), float(cur_box[2]), float(cur_box[3])), cur_lm.copy()

        # 按双眼距离归一化位移估计运动速度（>=0.35 眼距时大幅降低历史权重）
        eye_d = max(4.0, float(np.linalg.norm(cur_lm[1] - cur_lm[0])))
        motion = float(np.mean(np.linalg.norm(cur_lm - self._lm, axis=1))) / eye_d
        if motion > 0.05 and a > 0.0:
            # 0.05 -> 保持原 alpha；0.35+ -> 降到 0.15 跟手。
            # v6.3.0：目标值取 min(a, 0.15)，保证 alpha=0（关闭平滑）时仍是直通，
            # 不再被运动自适应抬到 0.15（selftest_temporal「alpha=0 直通」失败根因）。
            t = min(1.0, (motion - 0.05) / 0.30)
            a = a * (1.0 - t) + min(a, 0.15) * t

        # 自适应 EMA 平滑
        self._box = a * self._box + (1.0 - a) * cur_box
        self._lm = a * self._lm + (1.0 - a) * cur_lm
        return (float(self._box[0]), float(self._box[1]),
                float(self._box[2]), float(self._box[3])), self._lm.copy()

    def reset(self) -> None:
        """重置状态（场景切换或跟踪丢失时调用）。"""
        self._box = None
        self._lm = None
        self._initialized = False

    @property
    def initialized(self) -> bool:
        return self._initialized


class MultiFaceSmoother:
    """为多张人脸独立维护 FaceSmoother，按 track_id 关联。"""

    def __init__(self, alpha: float = 0.75, low_conf_alpha: float = 0.90,
                 max_lost_frames: int = 5) -> None:
        self.alpha = alpha
        self.low_conf_alpha = low_conf_alpha
        self.max_lost_frames = max_lost_frames
        self._smoothers: dict[int, FaceSmoother] = {}
        self._lost_counts: dict[int, int] = {}

    def update(self, track_id: int,
               box: tuple[float, float, float, float],
               landmark: np.ndarray,
               score: float = 1.0,
               alpha: float | None = None) -> tuple[tuple[float, float, float, float], np.ndarray]:
        """用指定 track_id 的检测结果更新，返回平滑后的 box 和 landmark。"""
        if track_id not in self._smoothers:
            self._smoothers[track_id] = FaceSmoother(self.alpha, self.low_conf_alpha)
            self._lost_counts[track_id] = 0
        smoother = self._smoothers[track_id]
        self._lost_counts[track_id] = 0
        return smoother.update(box, landmark, score, alpha=alpha)

    def get(self, track_id: int) -> tuple[tuple[float, float, float, float], np.ndarray] | None:
        """若该 track_id 最近有更新，返回平滑后的结果；否则返回 None。"""
        if track_id not in self._smoothers:
            return None
        smoother = self._smoothers[track_id]
        if not smoother.initialized:
            return None
        return (float(smoother._box[0]), float(smoother._box[1]),
                float(smoother._box[2]), float(smoother._box[3])), smoother._lm.copy()

    def mark_lost(self, track_id: int) -> bool:
        """标记该 track_id 一帧未检测到。若连续丢失超过阈值，返回 True（应移除）。"""
        if track_id not in self._lost_counts:
            return True
        self._lost_counts[track_id] += 1
        return self._lost_counts[track_id] > self.max_lost_frames

    def remove(self, track_id: int) -> None:
        """移除指定 track_id 的平滑器。"""
        self._smoothers.pop(track_id, None)
        self._lost_counts.pop(track_id, None)

    def reset(self) -> None:
        """重置所有平滑器（场景切换时调用）。"""
        self._smoothers.clear()
        self._lost_counts.clear()