"""OpenCV DIS 光流：把首帧遮罩按逐帧光流传播到当前帧，用于视频换脸后的遮罩跟随。

相比逐帧重新解析，光流传播成本极低（DIS 在 720p 上约 1–3 ms），
且能在脸快速移动/轻微转头时保持遮罩贴合。
"""
from __future__ import annotations

import cv2
import numpy as np

_PRESET = cv2.DISOPTICAL_FLOW_PRESET_MEDIUM if hasattr(cv2, "DISOPTICAL_FLOW_PRESET_MEDIUM") else 0


class FlowTracker:
    def __init__(self) -> None:
        self._dis = cv2.DISOpticalFlow_create(_PRESET)
        self._dis.setUseSpatialPropagation(True)
        self._prev_gray: np.ndarray | None = None
        self._mask: np.ndarray | None = None
        self._grid: np.ndarray | None = None

    def reset(self, mask: np.ndarray, frame_bgr: np.ndarray) -> None:
        h, w = frame_bgr.shape[:2]
        self._mask = (mask > 0).astype(np.uint8) * 255
        self._prev_gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        self._grid = np.stack(np.meshgrid(np.arange(w, dtype=np.float32),
                                          np.arange(h, dtype=np.float32)), axis=-1)
        self._shape = (h, w)

    def step(self, frame_bgr: np.ndarray) -> np.ndarray | None:
        """返回传播后的遮罩（与帧同尺寸）；首帧或尺寸变化时返回初始遮罩。"""
        if self._prev_gray is None or self._mask is None or self._grid is None:
            return None
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        if gray.shape != self._prev_gray.shape:
            self._prev_gray = gray
            return self._mask
        flow = self._dis.calc(self._prev_gray, gray, None)
        warped = cv2.remap(self._mask, self._grid - flow, None, cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        warped = (warped > 127).astype(np.uint8) * 255
        self._prev_gray = gray
        self._mask = warped
        return warped


def warp_mask(mask: np.ndarray, prev_gray: np.ndarray, cur_gray: np.ndarray) -> np.ndarray:
    """无状态版本：给定上一帧/当前帧灰度，返回传播后的遮罩（形状须一致）。"""
    if prev_gray.shape != cur_gray.shape:
        return (mask > 0).astype(np.uint8) * 255
    dis = cv2.DISOpticalFlow_create(_PRESET)
    dis.setUseSpatialPropagation(True)
    flow = dis.calc(prev_gray, cur_gray, None)
    h, w = cur_gray.shape[:2]
    grid = np.stack(np.meshgrid(np.arange(w, dtype=np.float32),
                                np.arange(h, dtype=np.float32)), axis=-1)
    warped = cv2.remap((mask > 0).astype(np.uint8) * 255, grid - flow, None,
                       cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    return (warped > 127).astype(np.uint8) * 255


def available() -> bool:
    return hasattr(cv2, "DISOpticalFlow_create")


def selftest() -> tuple[bool, str]:
    """合成"整帧纹理右移 10 像素"的序列，验证光流把遮罩带到位。"""
    try:
        h, w = 200, 260
        rng = np.random.default_rng(11)
        base = cv2.GaussianBlur(rng.integers(0, 255, (h, w), dtype=np.uint8), (5, 5), 1.2)
        nxt = np.roll(base, 10, axis=1)
        mask = np.zeros((h, w), np.uint8)
        mask[70:140, 80:150] = 255
        out = warp_mask(mask, base, nxt)
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    ys, xs = np.nonzero(out)
    if xs.size == 0:
        return False, "传播后遮罩为空"
    cx = float(xs.mean())
    if not 120.0 <= cx <= 130.0:
        return False, f"遮罩中心偏移异常：{cx:.1f}（期望 114.5→124.5）"
    return True, f"遮罩中心 {cx:.1f}（源 114.5 → 目标 124.5）"
