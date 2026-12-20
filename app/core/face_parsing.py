"""人脸解析（Face Parsing）：BiSeNet ONNX + 启发式分区兜底（v6.1）。

目标：把“皮肤 / 眉毛 / 眼睛 / 鼻子 / 嘴唇 / 头发 / 眼镜 / 耳朵 / 脖子”
分开，用于：

1. 生成更自然的融合遮罩（保护头发、眼镜框等不该被换脸覆盖的区域）；
2. 给质量评估提供遮挡/保护区域证据；
3. 在缺少 BiSeNet 模型时仍能用颜色 + 五点关键点给出保守分区。

模型约定（可选，放入即自动启用）::

    Models/face_parsing/bisenet_face_parsing.onnx
    Models/face_parsing/bisenet_face_parsing.onnx

输入 1×3×512×512 RGB，按 ImageNet 均值/方差归一化；输出 19 类 logits
（CelebAMask-HQ 类别）。类别映射见 ``CLASS_LABELS``。
无模型时 ``backend="heuristic"``，遮罩只做保守保护（头发/眼镜疑似区域），
不会像语义模型那样精确。
"""
from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

from .paths import MODELS_DIR

MODEL_CANDIDATES = (
    MODELS_DIR / "face_parsing" / "bisenet_face_parsing.onnx",
    MODELS_DIR / "bisenet_face_parsing.onnx",
)
INPUT_SIZE = 512
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], np.float32)

# CelebAMask-HQ 19 类
CLASS_LABELS: dict[int, str] = {
    0: "background", 1: "skin", 2: "l_brow", 3: "r_brow", 4: "l_eye",
    5: "r_eye", 6: "eye_g", 7: "l_ear", 8: "r_ear", 9: "ear_r",
    10: "nose", 11: "mouth", 12: "u_lip", 13: "l_lip", 14: "neck",
    15: "neck_l", 16: "cloth", 17: "hair", 18: "hat",
}
# 语义合并：输出给外部使用的分区
REGION_IDS: dict[str, tuple[int, ...]] = {
    "skin": (1,),
    "brow": (2, 3),
    "eye": (4, 5),
    "glasses": (6,),
    "ear": (7, 8, 9),
    "nose": (10,),
    "lips": (12, 13),
    "mouth": (11, 12, 13),
    "neck": (14, 15),
    "hair": (17,),
    "hat": (18,),
}

_LOCK = threading.Lock()
_SESSION = None
_SESSION_PATH: str = ""
_SESSION_INPUT_NAME: str = ""
_SESSION_ERROR = ""


def release_session() -> None:
    """释放 BiSeNet 会话（低内存回收或切换 ORT 运行参数时调用）。"""
    global _SESSION, _SESSION_PATH, _SESSION_INPUT_NAME
    with _LOCK:
        _SESSION = None
        _SESSION_PATH = ""
        _SESSION_INPUT_NAME = ""


def model_path() -> Path | None:
    for path in MODEL_CANDIDATES:
        if path.exists():
            return path
    return None


def status() -> dict:
    """解析后端状态：bisenet / heuristic。"""
    path = model_path()
    if path is None:
        return {"backend": "heuristic", "available": True, "model": "",
                "reason": "未放置 BiSeNet 模型，使用启发式分区（保守保护头发/眼镜区域）"}
    return {"backend": "bisenet", "available": True, "model": str(path),
            "reason": "BiSeNet 人脸解析模型已就绪"}


def _get_session():
    """懒加载 BiSeNet ONNX 会话（统一复用 model_manager 的 ORT 配置与降级链）。"""
    global _SESSION, _SESSION_PATH, _SESSION_INPUT_NAME, _SESSION_ERROR
    path = model_path()
    if path is None:
        return None, "未找到 BiSeNet 模型"
    key = str(path)
    with _LOCK:
        if _SESSION is not None and _SESSION_PATH == key:
            return _SESSION, ""
        try:
            from .model_manager import _ensure_ort, manager as model_manager

            ort = _ensure_ort()
            candidates = model_manager._provider_candidates()
            last_exc: Exception | None = None
            sess = None
            for providers in candidates:
                try:
                    sess = ort.InferenceSession(key, model_manager._options(),
                                                providers=providers)
                    if providers != candidates[0]:
                        model_manager._note_provider_fallback(
                            candidates[0], list(sess.get_providers()),
                            "BiSeNet 会话创建失败，已降级")
                    break
                except Exception as exc:
                    last_exc = exc
            if sess is None:
                raise last_exc or RuntimeError("BiSeNet 会话创建失败")
            _SESSION = sess
            _SESSION_PATH = key
            _SESSION_INPUT_NAME = str(sess.get_inputs()[0].name)
            _SESSION_ERROR = ""
        except Exception as exc:
            _SESSION = None
            _SESSION_INPUT_NAME = ""
            _SESSION_ERROR = f"{type(exc).__name__}: {exc}"
        return _SESSION, _SESSION_ERROR


def _run_bisenet(face: np.ndarray) -> np.ndarray | None:
    """跑 BiSeNet，返回与 face 同尺寸的 19 类标签图（uint8）。"""
    sess, err = _get_session()
    if sess is None:
        return None
    try:
        h, w = face.shape[:2]
        rgb = cv2.cvtColor(face, cv2.COLOR_BGR2RGB)
        blob = cv2.resize(rgb, (INPUT_SIZE, INPUT_SIZE),
                          interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
        blob = (blob - IMAGENET_MEAN) / IMAGENET_STD
        blob = blob.transpose(2, 0, 1)[None].astype(np.float32)
        inp_name = _SESSION_INPUT_NAME or str(sess.get_inputs()[0].name)
        feed = {inp_name: blob}
        out = sess.run(None, feed)[0]
        arr = np.asarray(out)
        if arr.ndim == 4:
            if arr.shape[1] == 19:          # NCHW
                labels = np.argmax(arr[0], axis=0)
            elif arr.shape[-1] == 19:       # NHWC
                labels = np.argmax(arr[0], axis=-1)
            else:
                return None
        elif arr.ndim == 3:
            if arr.shape[0] == 19:
                labels = np.argmax(arr, axis=0)
            elif arr.shape[-1] == 19:
                labels = np.argmax(arr, axis=-1)
            else:
                return None
        else:
            return None
        labels = labels.astype(np.uint8)
        if labels.shape[:2] != (h, w):
            labels = cv2.resize(labels, (w, h), interpolation=cv2.INTER_NEAREST)
        return labels
    except Exception:
        return None


def _default_landmarks(size: int) -> np.ndarray:
    """ArcFace 128 对齐模板在边长 size 下的五点（仅无关键点时的兜底）。"""
    s = float(size)
    return np.array([[0.360 * s, 0.404 * s], [0.637 * s, 0.404 * s],
                     [0.500 * s, 0.560 * s], [0.387 * s, 0.722 * s],
                     [0.616 * s, 0.722 * s]], np.float32)


def _fill_ellipse(shape, center, axes, value=1.0) -> np.ndarray:
    mask = np.zeros(shape[:2], np.float32)
    cx, cy = int(round(center[0])), int(round(center[1]))
    ax, ay = max(1, int(round(axes[0]))), max(1, int(round(axes[1])))
    cv2.ellipse(mask, (cx, cy), (ax, ay), 0, 0, 360, float(value), -1)
    return mask


def _heuristic_labels(face: np.ndarray, landmark=None) -> tuple[np.ndarray, dict]:
    """颜色 + 五点启发式分区；返回 (标签图, 附加信息)。"""
    from . import occlusion

    h, w = face.shape[:2]
    lm = np.asarray(landmark if landmark is not None else [], dtype=np.float32)
    if lm.shape != (5, 2):
        lm = _default_landmarks(min(h, w))
    lm = lm.astype(np.float32).copy()
    lm[:, 0] = np.clip(lm[:, 0], 0, max(1, w - 1))
    lm[:, 1] = np.clip(lm[:, 1], 0, max(1, h - 1))
    eye_mid = (lm[0] + lm[1]) / 2.0
    mouth_mid = (lm[3] + lm[4]) / 2.0
    eye_d = max(4.0, float(np.linalg.norm(lm[1] - lm[0])))
    cx = float((eye_mid[0] + mouth_mid[0]) / 2.0)
    cy = float(eye_mid[1] + (mouth_mid[1] - eye_mid[1]) * 0.45)
    rx, ry = eye_d * 1.35, eye_d * 1.55

    face_mask = _fill_ellipse(face.shape, (cx, cy), (rx, ry))
    skin_px = occlusion.skin_mask(face)
    skin_ok = float((skin_px > 0).mean()) > 0.04
    skin = (skin_px > 0).astype(np.float32)
    if not skin_ok:
        skin = face_mask.copy()

    # 五官
    eye_l = _fill_ellipse(face.shape, lm[0], (eye_d * 0.25, eye_d * 0.14))
    eye_r = _fill_ellipse(face.shape, lm[1], (eye_d * 0.25, eye_d * 0.14))
    brow_y = float(eye_mid[1] - eye_d * 0.28)
    brow_l = _fill_ellipse(face.shape, (lm[0][0], brow_y), (eye_d * 0.30, eye_d * 0.10))
    brow_r = _fill_ellipse(face.shape, (lm[1][0], brow_y), (eye_d * 0.30, eye_d * 0.10))
    nose = _fill_ellipse(face.shape, lm[2], (eye_d * 0.22, eye_d * 0.32))
    lip_w = max(eye_d * 0.25, float(np.linalg.norm(lm[4] - lm[3])) * 0.62)
    lips = _fill_ellipse(face.shape, mouth_mid, (lip_w, eye_d * 0.20))

    gray = cv2.cvtColor(face, cv2.COLOR_BGR2GRAY)
    # 头发：额头以上 + 肤色不像的区域（保守，只在脸椭圆内部生效）
    top_limit = eye_mid[1] - eye_d * 0.42
    yy = np.arange(h, dtype=np.float32)[:, None]
    hair = ((skin < 0.5) & (yy < top_limit)).astype(np.float32)
    hair = cv2.morphologyEx(hair, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    # 眼镜：眼周带状区域内、眼睛/眉毛之外的暗色框体
    band = np.zeros((h, w), np.float32)
    x0 = int(max(0, min(lm[0][0], lm[1][0]) - eye_d * 0.38))
    x1 = int(min(w, max(lm[0][0], lm[1][0]) + eye_d * 0.38))
    y0 = int(max(0, eye_mid[1] - eye_d * 0.50))
    y1 = int(min(h, eye_mid[1] + eye_d * 0.46))
    if x1 - x0 > 4 and y1 - y0 > 4:
        band[y0:y1, x0:x1] = 1.0
    exclude = np.clip(eye_l + eye_r + brow_l + brow_r, 0, 1)
    dark = (gray < 80).astype(np.float32)
    glasses = dark * band * (1.0 - exclude)
    glasses = cv2.morphologyEx(glasses, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    glasses_ratio = float(glasses.sum() / max(1.0, eye_d * eye_d))
    # 鼻梁判据：镜框一定会跨过鼻梁；没有鼻梁暗色时按误报处理（如睫毛/眼影）
    bx0 = int(max(0, min(lm[0][0], lm[1][0]) + eye_d * 0.30))
    bx1 = int(min(w, max(lm[0][0], lm[1][0]) - eye_d * 0.30))
    by0 = int(max(0, eye_mid[1] - eye_d * 0.20))
    by1 = int(min(h, eye_mid[1] + eye_d * 0.20))
    # 鼻梁连续暗线覆盖率：真实眼镜/墨镜在鼻梁处会有一条连续暗线，
    # 而深眼窝/睫毛/眼影只在局部有暗色，不会覆盖绝大多数列。
    bridge_cov = 0.0
    if bx1 - bx0 > 1 and by1 - by0 > 1:
        sub = gray[by0:by1, bx0:bx1]
        bridge_cov = float((sub < 88).any(axis=0).mean())
    # 启发式只识别明显的深色镜框/墨镜；细节眼镜交给 BiSeNet 语义模型。
    if glasses_ratio < 0.08 or glasses_ratio > 0.85 or bridge_cov < 0.75:
        glasses = np.zeros((h, w), np.float32)
        glasses_ratio = 0.0

    # 脖子：脸颊椭圆下方 + 肤色
    neck = ((skin > 0.5) & (yy > cy + ry * 0.88)).astype(np.float32)

    labels = np.zeros((h, w), np.uint8)
    labels[face_mask > 0.5] = 1                      # skin
    labels[(nose > 0.5) & (labels > 0)] = 10
    labels[(lips > 0.5) & (labels > 0)] = 12
    labels[(brow_l > 0.5) & (labels > 0)] = 2
    labels[(brow_r > 0.5) & (labels > 0)] = 3
    labels[(eye_l > 0.5) & (labels > 0)] = 4
    labels[(eye_r > 0.5) & (labels > 0)] = 5
    labels[(glasses > 0.5) & (labels > 0)] = 6
    labels[(hair > 0.5) & (face_mask > 0.5)] = 17
    labels[(neck > 0.5) & (labels == 0)] = 14
    info = {"skin_ok": bool(skin_ok), "glasses_ratio": round(glasses_ratio, 4),
            "eye_distance": round(eye_d, 2),
            "face_center": [round(cx, 1), round(cy, 1)],
            "face_axes": [round(rx, 1), round(ry, 1)]}
    return labels, info


def _labels_to_masks(labels: np.ndarray) -> dict[str, np.ndarray]:
    masks: dict[str, np.ndarray] = {}
    for name, ids in REGION_IDS.items():
        mask = np.isin(labels, ids).astype(np.float32)
        masks[name] = mask
    return masks


def _feather(mask: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0:
        return mask
    k = max(3, int(round(sigma * 3)) * 2 + 1)
    return cv2.GaussianBlur(mask.astype(np.float32), (k, k), 0)


def parse(face: np.ndarray, landmark=None, *, use_model: bool = True,
          feather: float = 0.0) -> dict:
    """解析一张人脸画面。

    返回：``labels``（uint8 标签图）、``masks``（各分区 0~1 浮点掩膜）、
    ``protected``（头发/眼镜/帽子等需保护区域）、``backend`` 与统计信息。
    模型缺失或推理失败自动回退启发式，不抛异常。
    """
    if face is None or getattr(face, "size", 0) == 0:
        return {"backend": "none", "available": False, "labels": None,
                "masks": {}, "protected": None, "protected_ratio": 0.0,
                "glasses_ratio": 0.0, "hair_ratio": 0.0,
                "note": "没有可解析的画面"}
    note = ""
    backend = "heuristic"
    info: dict = {}
    labels = _run_bisenet(face) if use_model else None
    if labels is not None:
        backend = "bisenet"
        lm = np.asarray(landmark if landmark is not None else [], dtype=np.float32)
        if lm.shape != (5, 2):
            lm = _default_landmarks(min(face.shape[:2]))
        eye_d = max(4.0, float(np.linalg.norm(lm[1] - lm[0])))
        info["glasses_ratio"] = round(
            float((labels == 6).sum()) / max(1.0, eye_d * eye_d), 4)
        info["skin_ok"] = True
    else:
        labels, info = _heuristic_labels(face, landmark)
        if use_model:
            note = "未使用 BiSeNet（模型缺失或推理失败），已回退启发式分区"
    masks = _labels_to_masks(labels)
    if feather > 0:
        masks = {k: _feather(v, feather) for k, v in masks.items()}
    protected = np.clip(masks.get("hair", 0.0) + masks.get("glasses", 0.0)
                        + masks.get("hat", 0.0), 0.0, 1.0)
    if backend == "bisenet":
        protected = np.clip(protected + masks.get("ear", 0.0), 0.0, 1.0)
    area = float(max(1, int((labels > 0).sum())))
    hair_ratio = float(masks["hair"].sum() / area) if masks else 0.0
    glasses_ratio = float(info.get("glasses_ratio", 0.0))
    if backend != "bisenet" and masks:
        glasses_ratio = max(glasses_ratio,
                            float(masks["glasses"].sum() / area))
        info["glasses_ratio"] = round(glasses_ratio, 4)
    return {"backend": backend, "available": True, "labels": labels,
            "masks": masks, "protected": protected,
            "protected_ratio": round(float(protected.mean()), 4),
            "glasses_ratio": round(glasses_ratio, 4),
            "hair_ratio": round(hair_ratio, 4), "info": info, "note": note,
            "feather": float(feather)}


def protected_mask(face: np.ndarray, landmark=None, base_mask=None, *,
                   use_model: bool | None = None) -> tuple[np.ndarray, dict]:
    """生成“换脸贴回时不应覆盖”的保护掩膜（0~1，与 face 同尺寸）。

    base_mask 为本次贴回的基础椭圆掩膜：只在这个范围内计算保护占比；
    保护区域超过基础掩膜 55% 时直接放弃保护（避免误把整张脸排除）。
    """
    if face is None or getattr(face, "size", 0) == 0:
        return np.zeros((1, 1), np.float32), {"backend": "none", "skipped": True,
                                              "reason": "没有画面"}
    if use_model is None:
        try:
            from .settings import settings

            use_model = str(settings.get("face_parsing_backend", "auto")).lower() != "heuristic"
        except Exception:
            use_model = True
    try:
        res = parse(face, landmark, use_model=bool(use_model))
    except Exception as exc:
        return (np.zeros(face.shape[:2], np.float32),
                {"backend": "error", "skipped": True,
                 "reason": f"解析失败：{type(exc).__name__}"})
    prot = res.get("protected")
    if prot is None:
        return (np.zeros(face.shape[:2], np.float32),
                {"backend": res.get("backend", "none"), "skipped": True,
                 "reason": "未生成保护区域"})
    prot = np.asarray(prot, dtype=np.float32)
    occupied = 0.0
    if base_mask is not None:
        base = np.asarray(base_mask, dtype=np.float32)
        if base.shape[:2] != prot.shape[:2]:
            base = cv2.resize(base, (prot.shape[1], prot.shape[0]))
        total = float(base.sum())
        occupied = float((base * prot).sum() / total) if total > 1.0 else 0.0
    info = {"backend": res.get("backend", "heuristic"),
            "glasses_ratio": float(res.get("glasses_ratio") or 0.0),
            "hair_ratio": float(res.get("hair_ratio") or 0.0),
            "protected_ratio": round(occupied, 4), "skipped": False,
            "note": res.get("note") or ""}
    if occupied > 0.55:
        info.update(skipped=True, reason="保护区域占比过高，已放弃保护以避免整脸不融合")
        return np.zeros(prot.shape[:2], np.float32), info
    if occupied < 0.002:
        info.update(skipped=True, reason="未检测到头发/眼镜等需保护区域")
        return np.zeros(prot.shape[:2], np.float32), info
    size = max(prot.shape[:2])
    sigma = max(0.8, size * 0.004)
    k = max(3, int(round(sigma * 3)) * 2 + 1)
    # 轻微膨胀 + 高斯羽化，避免保护边界出现硬切
    prot = cv2.dilate(prot, np.ones((3, 3), np.uint8), iterations=1)
    prot = cv2.GaussianBlur(prot, (k, k), 0)
    return np.clip(prot, 0.0, 1.0), info


def analyze_face(image: np.ndarray, box, landmark=None, *, margin: float = 0.45,
                 use_model: bool | None = None) -> dict:
    """对原图中一张脸做解析摘要（用于质量评估阶段二）。"""
    if image is None or getattr(image, "size", 0) == 0:
        return {"available": False, "backend": "none", "note": "没有画面"}
    h, w = image.shape[:2]
    try:
        bx, by, bw, bh = [float(v) for v in list(box)[:4]]
    except Exception:
        return {"available": False, "backend": "none", "note": "人脸框无效"}
    x0 = int(max(0, bx - bw * margin * 0.5))
    y0 = int(max(0, by - bh * margin * 0.75))
    x1 = int(min(w, bx + bw * (1.0 + margin * 0.5)))
    y1 = int(min(h, by + bh * (1.0 + margin * 0.35)))
    if x1 - x0 < 16 or y1 - y0 < 16:
        return {"available": False, "backend": "none", "note": "人脸区域太小"}
    crop = image[y0:y1, x0:x1]
    lm = np.asarray(landmark if landmark is not None else [], dtype=np.float32)
    crop_lm = None
    if lm.shape == (5, 2):
        crop_lm = lm.copy()
        crop_lm[:, 0] -= x0
        crop_lm[:, 1] -= y0
    res = parse(crop, crop_lm, use_model=True if use_model is None else use_model)
    labels = res.get("labels")
    area = float(max(1, int((labels > 0).sum()))) if labels is not None else 1.0
    ratios = {}
    for name in ("skin", "brow", "eye", "glasses", "hair", "neck", "lips", "nose"):
        m = res.get("masks", {}).get(name)
        ratios[name] = round(float(m.sum() / area), 4) if m is not None else 0.0
    return {"available": True, "backend": res.get("backend"),
            "crop_box": [x0, y0, x1 - x0, y1 - y0],
            "ratios": ratios, "glasses_ratio": res.get("glasses_ratio", 0.0),
            "hair_ratio": res.get("hair_ratio", 0.0),
            "protected_ratio": res.get("protected_ratio", 0.0),
            "note": res.get("note") or ""}
