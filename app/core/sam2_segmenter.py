"""人像分割调度：MODNet 精细 matting → SAM 2 → GrabCut → 头肩椭圆（v6.1 / v7 P2）。

用途：复杂发际线、人物轮廓与背景分离；人脸换脸本身仍使用更轻量的
``face_parsing``，本模块主要在背景替换/精细边缘场景被调度。

分层顺序（``settings["segmentation_backend"]``，默认 auto）：

1. ``modnet``：可选增强工具（Apache-2.0），真实 ONNX 推理输出软 alpha，
   仅在工具注册表 READY 且权重存在时启用；
2. ``sam2``：``Models/sam2/*.onnx`` 存在时尝试，接口不符自动跳过；
3. ``grabcut``：传统分割，不需要模型；
4. ``ellipse``：头肩椭圆近似，最后兜底。

``grabcut`` 模式会同时跳过 MODNet 与 SAM 2；``sam2`` 模式跳过 MODNet。
任何一层失败都不抛异常，只写进 ``note`` 并继续往下回退。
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


def modnet_available() -> bool:
    """MODNet 是否就绪（工具 READY + 权重存在 + 适配器可导入）。"""
    try:
        from .tools.adapters import modnet as modnet_adapter

        return bool(modnet_adapter.available())
    except Exception:
        return False


def release_session() -> None:
    """释放 SAM 2 与 MODNet 会话（低内存回收路径调用）。"""
    global _SESSION, _SESSION_PATH
    with _LOCK:
        _SESSION = None
        _SESSION_PATH = ""
    try:
        from .tools.adapters import modnet as modnet_adapter

        modnet_adapter.release()
    except Exception as exc:  # 释放失败不影响主流程，但保留日志痕迹
        from .error_log import note_swallowed

        note_swallowed("app/core/sam2_segmenter.py:release_session", exc)


def status() -> dict:
    path = model_path()
    if modnet_available():
        backend, model = "modnet", "%LOCALAPPDATA%/HCSP/Tools/modnet"
        reason = "MODNet 人像精细分割已就绪（SAM 2 缺失或未使用时自动回退）"
    elif path is not None:
        backend, model = "sam2", str(path)
        reason = "SAM 2 分割模型已放置（接口不符时会自动回退 GrabCut）"
    else:
        backend, model = "grabcut", ""
        reason = "未放置 SAM 2 模型，使用 GrabCut 人像分割（非 AI）"
    tiers = ["modnet"] if modnet_available() else []
    tiers += (["sam2"] if path is not None else []) + ["grabcut", "ellipse"]
    return {"backend": backend, "ai": backend in ("modnet", "sam2"), "available": True,
            "model": model, "reason": reason, "tiers": tiers}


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


def _modnet_alpha(image: np.ndarray) -> tuple[np.ndarray | None, str]:
    """跑 MODNet 得软 alpha；不可用/失败返回 (None, 原因)，由调用方继续回退。"""
    try:
        from .tools.adapters import modnet as modnet_adapter
    except Exception as exc:
        return None, f"MODNet 适配器不可导入：{type(exc).__name__}"
    if not modnet_adapter.available():
        return None, "MODNet 未就绪（未安装或探活未通过）"
    try:
        alpha = modnet_adapter.predict_alpha(image)
    except Exception as exc:
        return None, f"MODNet 推理失败：{type(exc).__name__}: {exc}"
    alpha = np.asarray(alpha, dtype=np.float32)
    if alpha.shape[:2] != image.shape[:2]:
        return None, f"MODNet 输出尺寸不符：{alpha.shape[:2]} vs {image.shape[:2]}"
    if float(alpha.std()) < 0.01:
        return None, f"MODNet 输出退化（std={float(alpha.std()):.4f}）"
    return np.clip(alpha, 0.0, 1.0), ""


def segment_person(image: np.ndarray, box=None, *, feather: float = 0.35,
                   use_model: bool | None = None) -> dict:
    """人像前景掩膜（0~1 浮点）：MODNet → SAM 2 → GrabCut → 椭圆。"""
    if image is None or getattr(image, "size", 0) == 0:
        return {"mask": None, "backend": "none", "ai": False, "fallback": True,
                "note": "没有可分割的画面"}
    mode = "auto"
    try:
        from .settings import settings

        mode = str(settings.get("segmentation_backend", "auto")).lower()
        if use_model is None:
            use_model = mode != "grabcut"
    except Exception:
        if use_model is None:
            use_model = True
    h, w = image.shape[:2]
    soft: np.ndarray | None = None
    backend, ai, fallback, note = "", False, False, ""
    modnet_err = ""
    if use_model and mode in ("auto", "modnet"):
        soft, modnet_err = _modnet_alpha(image)
        if soft is not None:
            backend, ai, fallback = "modnet", True, False
            note = "MODNet 人像精细分割完成（软 alpha，发丝/半透明边缘按模型输出保留）"
    if soft is None and use_model:
        mask = _sam2_mask(image, box)
        if mask is not None:
            soft = mask.astype(np.float32) / 255.0
            backend, ai, fallback = "sam2", True, False
            note = "SAM 2 分割完成"
            if modnet_err:
                note += f"（MODNet 未使用：{modnet_err}）"
    if soft is None:
        mask, ellipse_fallback = _grabcut_mask(image, box)
        soft = mask.astype(np.float32) / 255.0
        backend = "grabcut" if not ellipse_fallback else "ellipse"
        ai = False
        fallback = ellipse_fallback
        note = ("MODNet/SAM 2 不可用，已回退 GrabCut 人像分割（非 AI）"
                if use_model else "使用 GrabCut 人像分割（非 AI）")
        if ellipse_fallback:
            note = "GrabCut 分割失败，已用头肩椭圆近似"
        if modnet_err:
            note += f"（MODNet 未使用：{modnet_err}）"
    if feather > 0:
        k = max(3, int(round(min(h, w) * feather * 0.06)) * 2 + 1)
        soft = cv2.GaussianBlur(soft, (k, k), 0)
    return {"mask": np.clip(soft, 0.0, 1.0), "backend": backend, "ai": ai,
            "fallback": bool(fallback), "note": note}