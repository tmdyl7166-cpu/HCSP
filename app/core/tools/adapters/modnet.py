"""MODNet 人像精细分割（trimap-free matting）。

输入：BGR uint8 人像/半身区域；输出：float32 alpha（0–1）同尺寸。
仅在 registry 判定 READY 后才会真正加载 Session；否则抛 ToolNotReady，调用方回退 SAM2/GrabCut。
"""
from __future__ import annotations

import threading

import cv2
import numpy as np

from ._runtime import model_path, session, tool_ready

_MIN_SIZE = 160
_MAX_SIZE = 1024
_STEP = 32

_LOCK = threading.Lock()
_SESS = None
_IO = None


class ToolNotReady(RuntimeError):
    """工具未就绪（调用方应回退到既有实现）。"""


def available() -> bool:
    return tool_ready("modnet") and model_path("modnet") is not None


def release() -> None:
    """释放会话（低内存回收路径调用）；与 ``predict_alpha`` 可安全交叉调用。"""
    global _SESS, _IO
    with _LOCK:
        _SESS = None
        _IO = None


def _load():
    global _SESS, _IO
    with _LOCK:
        if _SESS is not None:
            return _SESS, _IO
        path = model_path("modnet")
        if path is None or not path.is_file():
            raise ToolNotReady("MODNet 权重缺失")
        sess = session(path)
        ins = sess.get_inputs()
        if len(ins) != 1:
            raise ToolNotReady(f"MODNet 输入数量异常：{len(ins)}")
        iv = ins[0]
        _SESS = sess
        _IO = (iv.name, [d if isinstance(d, int) else -1 for d in iv.shape])
        return _SESS, _IO


def input_shape() -> tuple[int | None, int | None]:
    """返回模型声明的输入高/宽（动态轴返回 None），用于证据记录与探活对齐。"""
    _, (_, shape) = _load()
    h = shape[2] if len(shape) > 2 and shape[2] > 0 else None
    w = shape[3] if len(shape) > 3 and shape[3] > 0 else None
    return h, w


def _fit(h: int, w: int) -> tuple[int, int]:
    """动态输入时按长边上限缩放并 32 对齐；保持长宽比，避免把人像硬压成方图。"""
    scale = min(1.0, _MAX_SIZE / max(h, w))
    nh = max(_MIN_SIZE, int(round(h * scale)))
    nw = max(_MIN_SIZE, int(round(w * scale)))
    nh = int(np.ceil(nh / _STEP) * _STEP)
    nw = int(np.ceil(nw / _STEP) * _STEP)
    return nh, nw


def predict_alpha(image_bgr: np.ndarray) -> np.ndarray:
    """返回同尺寸 alpha（float32, 0–1）。失败抛 ToolNotReady/ValueError。"""
    if image_bgr is None or image_bgr.size == 0:
        raise ValueError("空图像")
    sess, (in_name, shape) = _load()
    h, w = image_bgr.shape[:2]
    nh = shape[2] if len(shape) > 2 and shape[2] > 0 else None
    nw = shape[3] if len(shape) > 3 and shape[3] > 0 else None
    if nh is None or nw is None:
        nh, nw = _fit(h, w)
    rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA)
    x = resized.astype(np.float32) / 255.0
    x = (x - 0.5) / 0.5
    x = np.transpose(x, (2, 0, 1))[None, ...]
    out = sess.run(None, {in_name: np.ascontiguousarray(x, dtype=np.float32)})[0]
    arr = np.asarray(out, dtype=np.float32).squeeze()
    if arr.ndim == 3:
        # 兼容多通道导出：取通道均值，保留 2D alpha
        arr = arr.mean(axis=0)
    if arr.ndim != 2:
        raise ValueError(f"MODNet 输出形状异常：{np.shape(out)}")
    if not np.isfinite(arr).all():
        raise ValueError("MODNet 输出含 NaN/Inf")
    if arr.min() < 0.0 or arr.max() > 1.0:
        # 少数导出把 alpha 当 logits；只有明显越界时才转换，0~1 输出原样保留
        arr = 1.0 / (1.0 + np.exp(-arr)) if arr.min() < -1.0 else np.clip(arr, 0, 1)
    alpha = cv2.resize(arr, (w, h), interpolation=cv2.INTER_LINEAR)
    alpha = np.clip(alpha, 0.0, 1.0).astype(np.float32)
    if float(alpha.std()) < 0.01:
        # 全 1/全 0 属于退化输出：交给调用方回退，不能当成功结果
        raise ToolNotReady(f"alpha 退化（std={float(alpha.std()):.4f}），未形成有效分割")
    return alpha


def soft_trimap(alpha: np.ndarray, lo: float = 0.05, hi: float = 0.95) -> np.ndarray:
    """把 alpha 转成 soft trimap（0/128/255），供 GrabCut 精修使用。"""
    out = np.full(alpha.shape, 128, dtype=np.uint8)
    out[alpha <= lo] = 0
    out[alpha >= hi] = 255
    return out
