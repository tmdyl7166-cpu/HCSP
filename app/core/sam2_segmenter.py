"""SAM 2 图像分割集成（v6.1，可选）+ GrabCut 降级。

用途：复杂发际线、人物轮廓与背景分离；人脸换脸本身仍使用更轻量的
``face_parsing``，本模块主要在背景替换/精细边缘场景被调度。

模型约定（可选）::

    Models/sam2/sam2_hiera_tiny.onnx
    Models/sam2/sam2_hiera_small.onnx
    Models/sam2/sam2_hiera_base_plus.onnx

ONNX 导出方式较多（有的只导出 image encoder，有的带 points/box prompt），
本模块只在“能按 image(+box) 直接产出 mask logits”的导出上启用；
任何不匹配/失败都自动回退到 GrabCut（非 AI）并在结果里标注，
不会因为模型接口不符而让背景处理不可用。
"""
from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

from .paths import MODELS_DIR

MODEL_CANDIDATES = (
    MODELS_DIR / "sam2" / "sam2_hiera_tiny.onnx",
    MODELS_DIR / "sam2" / "sam2_hiera_small.onnx",
    MODELS_DIR / "sam2" / "sam2_hiera_base_plus.onnx",
    MODELS_DIR / "sam2.onnx",
)
MAX_SIDE = 640

_LOCK = threading.Lock()
_SESSION = None
_SESSION_PATH = ""


def model_path() -> Path | None:
    for path in MODEL_CANDIDATES:
        if path.exists():
            return path
    return None


def available() -> bool:
    return model_path() is not None


def status() -> dict:
    path = model_path()
    if path is None:
        return {"backend": "grabcut", "ai": False, "available": True,
                "model": "", "reason": "未放置 SAM 2 模型，使用 GrabCut 人像分割（非 AI）"}
    return {"backend": "sam2", "ai": True, "available": True,
            "model": str(path), "reason": "SAM 2 分割模型已放置（接口不符时会自动回退 GrabCut）"}


def _get_session():
    global _SESSION, _SESSION_PATH
    path = model_path()
    if path is None:
        return None, "未找到 SAM 2 模型"
    key = str(path)
    with _LOCK:
        if _SESSION is not None and _SESSION_PATH == key:
            return _SESSION, ""
        try:
            from .model_manager import _ensure_ort

            ort = _ensure_ort()
            providers = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider")
                         if p in ort.get_available_providers()]
            _SESSION = ort.InferenceSession(key, providers=providers or ["CPUExecutionProvider"])
            _SESSION_PATH = key
        except Exception as exc:
            _SESSION = None
            return None, f"{type(exc).__name__}: {exc}"
        return _SESSION, ""


def _ellipse_mask(shape, box) -> np.ndarray:
    h, w = shape[:2]
    mask = np.zeros((h, w), np.uint8)
    try:
        x, y, bw, bh = [float(v) for v in list(box)[:4]]
    except Exception:
        return mask
    cx, cy = int(x + bw / 2), int(y + bh * 1.35)
    cv2.ellipse(mask, (cx, cy), (max(8, int(bw * 1.25)), max(8, int(bh * 2.1))),
                0, 0, 360, 255, -1)
    return mask


def _grabcut_mask(image: np.ndarray, box=None) -> tuple[np.ndarray, bool]:
    """GrabCut 人像前景掩膜（与背景替换的兜底逻辑一致）。返回 (0/255 mask, fallback)。"""
    h, w = image.shape[:2]
    scale = min(1.0, MAX_SIDE / float(max(h, w)))
    small = cv2.resize(image, (max(2, int(w * scale)), max(2, int(h * scale))),
                       interpolation=cv2.INTER_AREA) if scale < 1.0 else image
    sh, sw = small.shape[:2]
    if box:
        try:
            bx, by, bw2, bh2 = [float(v) * scale for v in list(box)[:4]]
        except Exception:
            bx, by, bw2, bh2 = sw * 0.28, sh * 0.16, sw * 0.44, sh * 0.34
    else:
        bx, by, bw2, bh2 = sw * 0.28, sh * 0.16, sw * 0.44, sh * 0.34
    x0 = int(max(0, bx - bw2 * 0.9))
    y0 = int(max(0, by - bh2 * 0.6))
    x1 = int(min(sw - 1, bx + bw2 * 1.9))
    y1 = int(min(sh - 1, by + bh2 * 3.4))
    mask_small = None
    if x1 - x0 > 24 and y1 - y0 > 24:
        try:
            gc = np.zeros((sh, sw), np.uint8)
            bgm, fgm = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
            cv2.grabCut(small, gc, (x0, y0, x1 - x0, y1 - y0), bgm, fgm, 3,
                        cv2.GC_INIT_WITH_RECT)
            mask_small = np.where((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD),
                                  255, 0).astype(np.uint8)
            if float(mask_small.mean()) < 3.0:
                mask_small = None
        except Exception:
            mask_small = None
    fallback = mask_small is None
    if mask_small is None:
        mask_small = _ellipse_mask((sh, sw), (bx, by, bw2, bh2))
    if scale < 1.0:
        mask_small = cv2.resize(mask_small, (w, h), interpolation=cv2.INTER_LINEAR)
    return mask_small, fallback


def _sam2_mask(image: np.ndarray, box=None) -> np.ndarray | None:
    """尝试按常见 ONNX 导出契约调用 SAM 2；接口不符返回 None。"""
    sess, _ = _get_session()
    if sess is None:
        return None
    try:
        h, w = image.shape[:2]
        scale = min(1.0, MAX_SIDE / float(max(h, w)))
        small = cv2.resize(image, (max(2, int(w * scale)), max(2, int(h * scale))),
                           interpolation=cv2.INTER_AREA) if scale < 1.0 else image
        inp = sess.get_inputs()[0]
        name = str(inp.name).lower()
        if any(k in name for k in ("point", "prompt", "coord")):
            return None         # 只接受纯图像编码器导出，prompt 类接口需专门适配
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = rgb.transpose(2, 0, 1)[None].astype(np.float32)
        out = np.asarray(sess.run(None, {inp.name: blob})[0])
        if out.ndim == 4:
            mask = out[0, 0] if out.shape[1] == 1 else out[0].max(axis=0)
        elif out.ndim == 3:
            mask = out[0]
        else:
            return None
        mask = (mask > 0.0).astype(np.uint8) * 255
        if mask.shape[:2] != (h, w):
            mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_LINEAR)
        if float(mask.mean()) < 2.0:
            return None
        return mask
    except Exception:
        return None


def segment_person(image: np.ndarray, box=None, *, feather: float = 0.35,
                   use_model: bool | None = None) -> dict:
    """人像前景掩膜（0~1 浮点）；SAM 2 不可用时回退 GrabCut，再退椭圆。"""
    if image is None or getattr(image, "size", 0) == 0:
        return {"mask": None, "backend": "none", "ai": False, "fallback": True,
                "note": "没有可分割的画面"}
    if use_model is None:
        try:
            from .settings import settings

            use_model = str(settings.get("segmentation_backend", "auto")).lower() != "grabcut"
        except Exception:
            use_model = True
    mask = _sam2_mask(image, box) if use_model else None
    if mask is not None:
        backend, ai, fallback, note = "sam2", True, False, "SAM 2 分割完成"
    else:
        mask, fallback = _grabcut_mask(image, box)
        backend = "grabcut" if not fallback else "ellipse"
        ai = False
        note = ("SAM 2 不可用或接口不匹配，已回退 GrabCut 人像分割（非 AI）"
                if use_model else "使用 GrabCut 人像分割（非 AI）")
        if fallback:
            note = "GrabCut 分割失败，已用头肩椭圆近似"
    h, w = image.shape[:2]
    soft = mask.astype(np.float32) / 255.0
    if feather > 0:
        k = max(3, int(round(min(h, w) * feather * 0.06)) * 2 + 1)
        soft = cv2.GaussianBlur(soft, (k, k), 0)
    return {"mask": np.clip(soft, 0.0, 1.0), "backend": backend, "ai": ai,
            "fallback": bool(fallback), "note": note}