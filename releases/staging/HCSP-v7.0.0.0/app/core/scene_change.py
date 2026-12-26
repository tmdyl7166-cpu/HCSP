"""场景切换检测：基于灰度图下采样帧差，检测视频场景突变。

检测到切换时，上一场景的人脸跟踪状态、颜色参数、时域融合历史都可能不再适用，
需要清空以避免污染下一场景。
"""
from __future__ import annotations

import cv2
import numpy as np


class SceneChangeDetector:
    """轻量场景切换检测器。

    每帧对当前灰度图与上一帧灰度图（64×36 下采样）做绝对差均值，
    超过阈值判定为场景切换。静止或缓慢变化的画面不会误触发。
    """

    def __init__(self, threshold: float = 28.0, size: tuple[int, int] = (64, 36)) -> None:
        self.threshold = float(threshold)
        self.size = size
        self._prev_small: np.ndarray | None = None
        self._frame_idx = 0
        self.change_count = 0

    def detect(self, gray: np.ndarray) -> tuple[bool, float]:
        """返回 (是否切换, 差分得分)。首帧默认返回 (True, 0.0)。"""
        self._frame_idx += 1
        small = cv2.resize(gray, self.size, interpolation=cv2.INTER_AREA).astype(np.float32)
        if self._prev_small is None:
            self._prev_small = small
            return True, 0.0
        diff = float(np.mean(np.abs(small - self._prev_small)))
        self._prev_small = small
        changed = diff >= self.threshold
        if changed:
            self.change_count += 1
        return changed, diff

    def reset(self) -> None:
        """清空历史状态，下一帧重新建立基准。"""
        self._prev_small = None
        self._frame_idx = 0