"""输出超分辨率（v6.1 / v7 P3）：Real-ESRGAN ONNX（工具权重优先）+ Lanczos 降级。

与 Pixel Boost 的区别必须明确：

- Pixel Boost 只是把人脸裁得更大、分块跑同一个换脸模型，提高的是“处理分辨率”，
  不能凭空恢复原始素材里没有的信息；
- Real-ESRGAN 是真正的超分辨率模型；v7 起优先使用工具层
  ``%LOCALAPPDATA%\\HCSP\\Tools\\upscaler\\RealESRGAN_x4plus.onnx``（模型中心可下载/探活），
  兼容旧的手工放置位置 ``Models/upscaler/*.onnx``；
- 模型缺失或推理失败时本模块回退 Lanczos 高质量放大，并显式标注 ``ai=False``，
  不把普通插值冒充 AI 超分。

模型约定（可选）::

    Tools/upscaler/RealESRGAN_x4plus.onnx        # v7 工具层（推荐，4×）
    Models/upscaler/realesrgan_x2plus.onnx       # 旧手工放置（兼容）
    Models/upscaler/realesrgan_x2.onnx
    Models/upscaler/realesrgan_x4plus.onnx
"""
from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

from .paths import MODELS_DIR

MODEL_CANDIDATES = (
    MODELS_DIR / "upscaler" / "realesrgan_x2plus.onnx",
    MODELS_DIR / "upscaler" / "realesrgan_x2.onnx",
    MODELS_DIR / "upscaler" / "realesrgan_x4plus.onnx",
    MODELS_DIR / "realesrgan_x2plus.onnx",
)

_LOCK = threading.Lock()
_SESSION = None
_SESSION_PATH = ""
_SESSION_ERROR = ""


def _tool_adapter():
    """工具层适配器（未安装/未就绪/依赖缺失时返回 None，不影响旧路径）。"""
    try:
        from .tools.adapters import realesrgan as adapter

        return adapter if adapter.available() else None
    except Exception:
        return None


def model_path() -> Path | None:
    """优先工具层权重（已下载且探活 READY），其次旧的手工放置位置。"""
    try:
        from .tools import tool_paths
        from .tools.tool_manifest import get as get_spec

        spec = get_spec("realesrgan")
        if spec is not None:
            path = tool_paths.primary_model(spec)
            if path is not None and path.is_file() and _tool_adapter() is not None:
                return path
    except Exception:
        pass
    for path in MODEL_CANDIDATES:
        if path.exists():
            return path
    return None


def available() -> bool:
    return model_path() is not None


def status() -> dict:
    path = model_path()
    if path is None:
        return {"backend": "lanczos", "ai": False, "available": True, "source": "none",
                "model": "", "reason": "未放置 Real-ESRGAN 模型，使用 Lanczos 放大（非 AI 超分）"}
    source = "tool" if _tool_adapter() is not None else "legacy"
    return {"backend": "realesrgan", "ai": True, "available": True, "source": source,
            "model": str(path),
            "reason": ("Real-ESRGAN 工具权重已就绪（4× 模型，按请求倍率二次缩放）"
                       if source == "tool" else "Real-ESRGAN 超分模型已就绪（手工放置）")}


def _get_session():
    global _SESSION, _SESSION_PATH, _SESSION_ERROR
    path = model_path()
    if path is None:
        return None, "未找到 Real-ESRGAN 模型"
    key = str(path)
    with _LOCK:
        if _SESSION is not None and _SESSION_PATH == key:
            return _SESSION, ""
        try:
            from .model_manager import _ensure_ort

            ort = _ensure_ort()
            providers = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider")
                         if p in ort.get_available_providers()]
            so = ort.SessionOptions()
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            _SESSION = ort.InferenceSession(key, sess_options=so,
                                            providers=providers or ["CPUExecutionProvider"])
            _SESSION_PATH = key
            _SESSION_ERROR = ""
        except Exception as exc:
            _SESSION = None
            _SESSION_ERROR = f"{type(exc).__name__}: {exc}"
        return _SESSION, _SESSION_ERROR


def _infer_tile(sess, tile_bgr: np.ndarray) -> np.ndarray | None:
    """单块推理：输入 BGR uint8 → 输出 BGR uint8（保持模型输出倍率）。"""
    try:
        rgb = cv2.cvtColor(tile_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = rgb.transpose(2, 0, 1)[None].astype(np.float32)
        inp = sess.get_inputs()[0]
        out = sess.run(None, {inp.name: blob})[0]
        arr = np.asarray(out)
        if arr.ndim != 4:
            return None
        x = np.clip(arr[0].transpose(1, 2, 0), 0.0, 1.0)
        return (x[:, :, ::-1] * 255.0 + 0.5).astype(np.uint8)
    except Exception:
        return None


def _upscale_model(image: np.ndarray, scale: int, tile: int = 256) -> np.ndarray | None:
    adapter = _tool_adapter()
    if adapter is not None:
        try:
            out = adapter.upscale(image, tile=tile)
            if out is None or getattr(out, "size", 0) == 0:
                return None
            h, w = image.shape[:2]
            out_scale = max(1, int(round(out.shape[1] / max(1, w))))
            if scale > 1 and out_scale != scale:
                out = cv2.resize(out, (w * scale, h * scale), interpolation=cv2.INTER_LANCZOS4)
            return out
        except Exception:
            return None
    sess, _ = _get_session()
    if sess is None:
        return None
    h, w = image.shape[:2]
    if max(h, w) <= tile:
        out = _infer_tile(sess, image)
        if out is None:
            return None
        out_scale = max(1, int(round(out.shape[1] / max(1, w))))
        if out_scale != scale and scale > 1:
            out = cv2.resize(out, (w * scale, h * scale), interpolation=cv2.INTER_LANCZOS4)
        return out
    overlap = max(8, min(32, tile // 8))
    step = max(8, tile - overlap)
    out_canvas = None
    out_scale = scale
    for y in range(0, h, step):
        for x in range(0, w, step):
            y1, x1 = min(h, y + tile), min(w, x + tile)
            tile_img = image[y:y1, x:x1]
            if tile_img.shape[0] < 8 or tile_img.shape[1] < 8:
                continue
            out = _infer_tile(sess, tile_img)
            if out is None:
                return None
            if out_canvas is None:
                out_scale = max(1, int(round(out.shape[1] / max(1, tile_img.shape[1]))))
                out_canvas = np.zeros((h * out_scale, w * out_scale, 3), np.uint8)
            th, tw = out.shape[:2]
            oy, ox = y * out_scale, x * out_scale
            ey, ex = min(out_canvas.shape[0], oy + th), min(out_canvas.shape[1], ox + tw)
            if ey > oy and ex > ox:
                out_canvas[oy:ey, ox:ex] = out[:ey - oy, :ex - ox]
    if out_canvas is None:
        return None
    if out_scale != scale and scale > 1:
        out_canvas = cv2.resize(out_canvas, (w * scale, h * scale),
                                interpolation=cv2.INTER_LANCZOS4)
    return out_canvas


def upscale(image: np.ndarray, scale: int = 2, *, use_model: bool | None = None,
            tile: int = 256, max_side: int = 4096) -> dict:
    """放大画面；返回 {image, scale, backend, ai, fallback, note}。"""
    if image is None or getattr(image, "size", 0) == 0:
        return {"image": image, "scale": 1, "backend": "none", "ai": False,
                "fallback": True, "note": "没有可放大的画面"}
    scale = max(1, min(4, int(scale or 1)))
    h, w = image.shape[:2]
    if scale == 1:
        return {"image": image.copy(), "scale": 1, "backend": "none", "ai": False,
                "fallback": False, "note": "倍率为 1，未处理"}
    target_w, target_h = w * scale, h * scale
    if max(target_w, target_h) > max_side:
        shrink = max_side / float(max(target_w, target_h))
        scale = max(1, int(scale * shrink))
        target_w, target_h = w * scale, h * scale
        if scale == 1:
            return {"image": image.copy(), "scale": 1, "backend": "none", "ai": False,
                    "fallback": False, "note": f"超出最大边长 {max_side}，未放大"}
    if use_model is None:
        try:
            from .settings import settings

            use_model = bool(settings.get("upscale_use_model", True))
        except Exception:
            use_model = True
    note = ""
    if use_model:
        try:
            out = _upscale_model(image, scale, tile=tile)
            if out is not None:
                src = "工具权重" if _tool_adapter() is not None else "手工放置模型"
                return {"image": out, "scale": scale, "backend": "realesrgan",
                        "ai": True, "fallback": False,
                        "note": f"Real-ESRGAN ×{scale} 超分完成（{src}）"}
            note = "Real-ESRGAN 推理失败，已回退 Lanczos 放大（非 AI 超分）"
        except Exception as exc:
            note = f"Real-ESRGAN 异常（{type(exc).__name__}），已回退 Lanczos 放大（非 AI 超分）"
    else:
        note = "未启用 Real-ESRGAN，使用 Lanczos 高质量放大（非 AI 超分）"
    out = cv2.resize(image, (target_w, target_h), interpolation=cv2.INTER_LANCZOS4)
    return {"image": out, "scale": scale, "backend": "lanczos", "ai": False,
            "fallback": True, "note": note or "Lanczos 高质量放大（非 AI 超分）"}