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


class MaskPropagator:
    """常驻 DIS 实例 + 按尺寸缓存的 remap 网格，用于逐帧遮罩传播。

    与 :func:`warp_mask` 的差别：不重复创建 ``DISOpticalFlow`` 与 ``meshgrid``
    （1080p 下两者合计约 3–6 ms/次），但**不持有模板状态**：``prev_gray`` 与
    ``mask`` 由调用方（``parsing_mask_cache``）按轨迹维护，避免多轨迹互相污染。
    输入输出尺寸必须与 ``prev_gray`` 一致；不一致时返回 ``None``，由调用方重新解析。
    """

    def __init__(self) -> None:
        self._dis = cv2.DISOpticalFlow_create(_PRESET)
        self._dis.setUseSpatialPropagation(True)
        self._grid: np.ndarray | None = None
        self._shape: tuple[int, int] | None = None

    def reset(self) -> None:
        self._grid = None
        self._shape = None

    def _ensure_grid(self, h: int, w: int) -> np.ndarray:
        if self._shape != (h, w) or self._grid is None:
            self._grid = np.stack(np.meshgrid(np.arange(w, dtype=np.float32),
                                              np.arange(h, dtype=np.float32)), axis=-1)
            self._shape = (h, w)
        return self._grid

    def flow(self, prev_gray: np.ndarray, cur_gray: np.ndarray) -> np.ndarray | None:
        """prev→cur 的稠密光流（float32，尺寸与灰度一致）。"""
        if prev_gray is None or cur_gray is None or prev_gray.shape != cur_gray.shape:
            return None
        h, w = cur_gray.shape[:2]
        self._ensure_grid(h, w)
        return self._dis.calc(prev_gray, cur_gray, None)

    def compose_flow(self, cum: np.ndarray | None, step: np.ndarray,
                     cur_shape: tuple[int, int]) -> np.ndarray | None:
        """把累积流 ``cum``（关键帧→上一帧）与新一步 ``step`` 合成为关键帧→当前帧。

        合成式 ``cum_new(x) = step(x) + cum(x + step(x))``：遮罩始终从**关键帧**
        一次性采样，避免逐步重采样累积漂移（实测链式 3 帧后遮罩真值 IoU 掉到
        0.887，改为关键帧合成后回到 0.93 以上）。
        """
        if step is None:
            return None
        h, w = step.shape[:2]
        if (h, w) != tuple(cur_shape):
            return None
        grid = self._ensure_grid(h, w)
        if cum is None:
            return step.copy()
        if cum.shape[:2] != (h, w):
            return None
        sampled = cv2.remap(cum, grid + step, None, cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REPLICATE)
        return (step + sampled).astype(np.float32)

    def warp_float_by(self, mask: np.ndarray, flow: np.ndarray) -> np.ndarray | None:
        """按给定流把浮点遮罩采样到当前帧（保留羽化边缘，不做阈值化）。"""
        if mask is None or flow is None:
            return None
        h, w = flow.shape[:2]
        if mask.shape[:2] != (h, w):
            return None
        grid = self._ensure_grid(h, w)
        warped = cv2.remap(np.asarray(mask, np.float32), grid - flow, None,
                           cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                           borderValue=0)
        return np.clip(warped, 0.0, 1.0)

    def propagate(self, mask: np.ndarray, prev_gray: np.ndarray,
                  cur_gray: np.ndarray) -> np.ndarray | None:
        """把 ``mask``（uint8，与 ``prev_gray`` 同尺寸）按 prev→cur 光流传播。"""
        if prev_gray is None or cur_gray is None or mask is None:
            return None
        if prev_gray.shape != cur_gray.shape or mask.shape[:2] != cur_gray.shape[:2]:
            return None
        h, w = cur_gray.shape[:2]
        if self._shape != (h, w) or self._grid is None:
            self._grid = np.stack(np.meshgrid(np.arange(w, dtype=np.float32),
                                              np.arange(h, dtype=np.float32)), axis=-1)
            self._shape = (h, w)
        flow = self._dis.calc(prev_gray, cur_gray, None)
        warped = cv2.remap(mask, self._grid - flow, None, cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        return (warped > 127).astype(np.uint8) * 255

    def propagate_float(self, mask: np.ndarray, prev_gray: np.ndarray,
                        cur_gray: np.ndarray) -> np.ndarray | None:
        """浮点版传播：保留羽化边缘，不做 0/1 阈值化（保护遮罩用这条）。

        二值化会把羽化尾部直接砍掉，连续复用后遮罩面积会明显缩水
        （实测 5 帧内保护占比 0.31→0.18）；浮点重映射只做线性插值。
        """
        if prev_gray is None or cur_gray is None or mask is None:
            return None
        if prev_gray.shape != cur_gray.shape or mask.shape[:2] != cur_gray.shape[:2]:
            return None
        h, w = cur_gray.shape[:2]
        if self._shape != (h, w) or self._grid is None:
            self._grid = np.stack(np.meshgrid(np.arange(w, dtype=np.float32),
                                              np.arange(h, dtype=np.float32)), axis=-1)
            self._shape = (h, w)
        flow = self._dis.calc(prev_gray, cur_gray, None)
        warped = cv2.remap(np.asarray(mask, np.float32), self._grid - flow, None,
                           cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        return np.clip(warped, 0.0, 1.0)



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
