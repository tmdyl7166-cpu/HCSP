"""NAFNet 图像去噪（ONNX）：整图优先，显存/内存不足时按块回退。

v7 P3：``denoise(image, strength)`` 支持按比例与原图混合——整强度输出会把皮肤纹理
一起抹平（实测身份特征余弦 0.74→0.62），产品链路默认 0.5 混合，避免过度平滑。
"""
from __future__ import annotations

import threading

import cv2
import numpy as np

from ._runtime import model_path, session, tool_ready

_TILE = 512
_OVERLAP = 32
_PAD_MUL = 32          # NAFNet 4 级下采样，按 32 对齐最稳

_LOCK = threading.Lock()
_SESS = None
_INPUT = ""
_SHAPE: list[int] = []


class ToolNotReady(RuntimeError):
    pass


def available() -> bool:
    return tool_ready("nafnet") and model_path("nafnet") is not None


def release() -> None:
    """释放会话（低内存回收路径调用）。"""
    global _SESS, _INPUT, _SHAPE
    with _LOCK:
        _SESS = None
        _INPUT = ""
        _SHAPE = []


def input_shape() -> tuple[int | None, int | None]:
    """模型声明的输入高/宽（动态轴返回 None）。"""
    _, _, shape = _load()
    h = shape[2] if len(shape) > 2 and shape[2] > 0 else None
    w = shape[3] if len(shape) > 3 and shape[3] > 0 else None
    return h, w


def _load():
    global _SESS, _INPUT, _SHAPE
    with _LOCK:
        if _SESS is not None:
            return _SESS, _INPUT, _SHAPE
        path = model_path("nafnet")
        if path is None or not path.is_file():
            raise ToolNotReady("NAFNet 权重缺失")
        sess = session(path)
        ins = sess.get_inputs()
        if len(ins) != 1:
            raise ToolNotReady(f"输入数量异常：{len(ins)}")
        _SESS, _INPUT = sess, ins[0].name
        _SHAPE = [d if isinstance(d, int) else -1 for d in ins[0].shape]
        return _SESS, _INPUT, _SHAPE


def _pad(img: np.ndarray, mul: int = _PAD_MUL) -> tuple[np.ndarray, int, int]:
    h, w = img.shape[:2]
    ph = int(np.ceil(h / mul) * mul) - h
    pw = int(np.ceil(w / mul) * mul) - w
    if ph or pw:
        img = cv2.copyMakeBorder(img, 0, ph, 0, pw, cv2.BORDER_REFLECT_101)
    return img, h, w


def _forward(sess, name: str, patch: np.ndarray) -> np.ndarray:
    rgb = cv2.cvtColor(patch, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    x = np.transpose(rgb, (2, 0, 1))[None, ...]
    out = sess.run(None, {name: np.ascontiguousarray(x, dtype=np.float32)})[0]
    arr = np.asarray(out, dtype=np.float32).squeeze(axis=0)
    if arr.ndim != 3:
        raise ValueError(f"NAFNet 输出形状异常：{np.shape(out)}")
    if arr.shape[0] == 1:
        arr = np.repeat(arr, 3, axis=0)
    if not np.isfinite(arr).all():
        raise ValueError("NAFNet 输出含 NaN/Inf")
    arr = np.transpose(np.clip(arr, 0, 1), (1, 2, 0))
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def denoise(image_bgr: np.ndarray, strength: float = 1.0) -> np.ndarray:
    """降噪并按 ``strength``（0–1，越大越接近模型输出）与原图混合。"""
    if image_bgr is None or image_bgr.size == 0:
        raise ValueError("空图像")
    strength = max(0.0, min(1.0, float(strength)))
    if strength <= 0.0:
        return image_bgr.copy()
    sess, name, _shape = _load()
    h, w = image_bgr.shape[:2]
    padded, oh, ow = _pad(image_bgr)
    try:
        out = _forward(sess, name, padded)
        clean = out[:oh, :ow]
    except Exception as exc:  # ORT 在大图上会抛各类 RuntimeError/内存错误
        if h <= _TILE and w <= _TILE:
            raise ToolNotReady(f"NAFNet 推理失败：{type(exc).__name__}: {exc}") from exc
        clean = _denoise_tiled(sess, name, image_bgr)
    clean_u8 = (np.clip(clean, 0, 1) * 255.0).astype(np.uint8)[:h, :w]
    if strength >= 0.999:
        return clean_u8
    blend = (image_bgr.astype(np.float32) * (1.0 - strength)
             + clean_u8.astype(np.float32) * strength)
    return np.clip(blend, 0, 255).astype(np.uint8)


def _denoise_tiled(sess, name: str, image_bgr: np.ndarray) -> np.ndarray:
    h, w = image_bgr.shape[:2]
    acc = np.zeros((h, w, 3), dtype=np.float32)
    cnt = np.zeros((h, w, 1), dtype=np.float32)
    step = max(1, _TILE - _OVERLAP)
    for y in range(0, h, step):
        for x in range(0, w, step):
            y0, x0 = max(0, y - _OVERLAP), max(0, x - _OVERLAP)
            y1, x1 = min(h, y + _TILE + _OVERLAP), min(w, x + _TILE + _OVERLAP)
            patch, ph, pw = _pad(image_bgr[y0:y1, x0:x1])
            out = _forward(sess, name, patch)[:ph, :pw]
            acc[y0:y1, x0:x1] += out
            cnt[y0:y1, x0:x1] += 1.0
    return acc / np.maximum(cnt, 1e-6)
