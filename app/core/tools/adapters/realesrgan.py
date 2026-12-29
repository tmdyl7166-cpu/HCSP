"""Real-ESRGAN（ONNX）分块超分，替代原 Lanczos 单尺度放大。"""
from __future__ import annotations

import threading

import cv2
import numpy as np

from ._runtime import model_path, session, tool_ready

_TILE = 256
_OVERLAP = 16

_LOCK = threading.Lock()
_SESS = None
_INPUT = ""
_SHAPE: list[int] = []


class ToolNotReady(RuntimeError):
    pass


def available() -> bool:
    return tool_ready("realesrgan") and model_path("realesrgan") is not None


def release() -> None:
    """释放会话（低内存回收路径调用）。"""
    global _SESS, _INPUT, _SHAPE
    with _LOCK:
        _SESS = None
        _INPUT = ""
        _SHAPE = []


def input_shape() -> tuple[int | None, int | None]:
    """模型声明的输入高/宽（动态轴返回 None），用于证据记录。"""
    _, _, shape = _load()
    h = shape[2] if len(shape) > 2 and shape[2] > 0 else None
    w = shape[3] if len(shape) > 3 and shape[3] > 0 else None
    return h, w


def _load():
    global _SESS, _INPUT, _SHAPE
    with _LOCK:
        if _SESS is not None:
            return _SESS, _INPUT, _SHAPE
        path = model_path("realesrgan")
        if path is None or not path.is_file():
            raise ToolNotReady("Real-ESRGAN 权重缺失")
        sess = session(path)
        ins = sess.get_inputs()
        if len(ins) != 1:
            raise ToolNotReady(f"输入数量异常：{len(ins)}")
        _SESS = sess
        _INPUT = ins[0].name
        _SHAPE = [d if isinstance(d, int) else -1 for d in ins[0].shape]
        return _SESS, _INPUT, _SHAPE


def _run_tile(sess, name: str, patch_bgr: np.ndarray) -> np.ndarray:
    rgb = cv2.cvtColor(patch_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    x = np.transpose(rgb, (2, 0, 1))[None, ...]
    out = sess.run(None, {name: np.ascontiguousarray(x, dtype=np.float32)})[0]
    arr = np.asarray(out, dtype=np.float32).squeeze(axis=0)
    arr = np.transpose(np.clip(arr, 0, 1), (1, 2, 0)).astype(np.float32)
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR).astype(np.float32)


def upscale(image_bgr: np.ndarray, scale: int = 0, *, tile: int = _TILE,
            overlap: int = _OVERLAP) -> np.ndarray:
    """分块放大（重叠区按权重平均，避免拼接缝）。

    ``scale=0`` 时按模型输出比例自动识别（2×/3×/4×）；``tile``/``overlap``
    可调，用于验证分块边界与内存占用。
    """
    sess, name, _shape = _load()
    h, w = image_bgr.shape[:2]
    tile = max(32, int(tile))
    overlap = max(0, min(int(overlap), tile // 2))
    # 先跑一整块探测实际倍率
    probe = image_bgr[:min(h, 64), :min(w, 64)]
    probe_out = _run_tile(sess, name, probe)
    ratio = max(1, int(round(probe_out.shape[0] / max(1, probe.shape[0]))))
    if scale and scale != ratio:
        ratio = scale
    full_h, full_w = h * ratio, w * ratio
    canvas = np.zeros((full_h, full_w, 3), dtype=np.float32)
    weight = np.zeros((full_h, full_w, 1), dtype=np.float32)
    step = max(1, tile - overlap)
    for y in range(0, h, step):
        for x in range(0, w, step):
            y0, x0 = max(0, y - overlap), max(0, x - overlap)
            y1, x1 = min(h, y + tile + overlap), min(w, x + tile + overlap)
            patch = image_bgr[y0:y1, x0:x1]
            out = _run_tile(sess, name, patch)
            oy0, ox0 = y0 * ratio, x0 * ratio
            hh = min(out.shape[0], full_h - oy0)
            ww = min(out.shape[1], full_w - ox0)
            if hh <= 0 or ww <= 0:
                continue
            canvas[oy0:oy0 + hh, ox0:ox0 + ww] += out[:hh, :ww]
            weight[oy0:oy0 + hh, ox0:ox0 + ww] += 1.0
    canvas = canvas / np.maximum(weight, 1e-6)
    result = (np.clip(canvas, 0, 1) * 255.0).astype(np.uint8)
    if result.shape[0] != full_h or result.shape[1] != full_w:
        result = cv2.resize(result, (full_w, full_h), interpolation=cv2.INTER_LANCZOS4)
    return result
