"""轻量表情一致性：只用 YuNet 五点关键点 + 眼/嘴局部纹理，不引入新模型。

五点关键点没有眉毛和眼睑点，不能真正判断“眉毛抬了多少、眼睛睁多大”；
这里用嘴角宽度、嘴-鼻距离、嘴部明暗/纹理、眼部明暗/纹理作为代理指标，
只在相邻帧之间比较“变化量”，不对外宣称表情语义分类。
"""
from __future__ import annotations

import cv2
import numpy as np


def _dist(a, b) -> float:
    return float(np.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1])))


def _patch_stats(gray: np.ndarray, cx: float, cy: float, r: int) -> tuple[float, float]:
    h, w = gray.shape[:2]
    x0, y0 = max(0, int(cx - r)), max(0, int(cy - r))
    x1, y1 = min(w, int(cx + r + 1)), min(h, int(cy + r + 1))
    p = gray[y0:y1, x0:x1]
    if p.size < 4:
        return 0.0, 0.0
    return float((p < 72).mean()), float(min(1.0, p.std() / 64.0))


def metrics(frame: np.ndarray, box: list[float], landmark) -> dict:
    """单张脸的代理表情指标；关键点不可靠时返回 valid=False。"""
    try:
        lm = np.asarray(landmark if landmark is not None else [], dtype=np.float32)
    except (TypeError, ValueError):
        return {"valid": False}
    if lm.shape != (5, 2) or frame is None or min(box[2], box[3]) < 24:
        return {"valid": False}
    eye_d = _dist(lm[0], lm[1])
    if eye_d < 4:
        return {"valid": False}
    mouth_w = _dist(lm[3], lm[4]) / eye_d
    nose = lm[2]
    mouth_c = ((lm[3][0] + lm[4][0]) / 2.0, (lm[3][1] + lm[4][1]) / 2.0)
    mouth_open = abs(float(mouth_c[1]) - float(nose[1])) / eye_d
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    mx0, mx1 = sorted((lm[3][0], lm[4][0]))
    my0, my1 = sorted((lm[3][1], lm[4][1]))
    pad_x, pad_y = eye_d * 0.28, eye_d * 0.32
    x0, x1 = int(mx0 - pad_x), int(mx1 + pad_x)
    y0, y1 = int(my0 - pad_y), int(my1 + pad_y)
    mp = gray[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
    mouth_dark = float((mp < 72).mean()) if mp.size else 0.0
    mouth_contrast = float(min(1.0, mp.std() / 64.0)) if mp.size else 0.0

    eye_stats = []
    r = max(3, int(eye_d * 0.16))
    for p in (lm[0], lm[1]):
        eye_stats.append(_patch_stats(gray, float(p[0]), float(p[1]), r))
    eye_dark = float(np.mean([s[0] for s in eye_stats])) if eye_stats else 0.0
    eye_contrast = float(np.mean([s[1] for s in eye_stats])) if eye_stats else 0.0
    return {"valid": True, "eye_d": round(eye_d, 3),
            "mouth_width": round(mouth_w, 3), "mouth_open": round(mouth_open, 3),
            "mouth_dark": round(mouth_dark, 3), "mouth_contrast": round(mouth_contrast, 3),
            "eye_dark": round(eye_dark, 3), "eye_contrast": round(eye_contrast, 3)}


def compare(prev: dict, cur: dict) -> dict:
    """相邻帧表情变化量（1=完全一致，0=变化很大）。

    五点关键点只能可靠量到嘴部几何；眼/嘴纹理受关键点几像素抖动和换脸纹理
    影响很大，容易把“同一张脸的正常帧间噪声”误判成表情突变。因此几何变化
    占 80%，纹理只占 20%。
    """
    if not prev or not cur or not prev.get("valid") or not cur.get("valid"):
        return {"change": 0.0, "consistency": 1.0, "parts": {}}
    parts = {}
    for k, denom in (("mouth_width", 0.10), ("mouth_open", 0.08),
                     ("mouth_dark", 0.25), ("mouth_contrast", 0.30),
                     ("eye_dark", 0.25), ("eye_contrast", 0.30)):
        parts[k] = min(1.0, abs(float(cur[k]) - float(prev[k])) / denom)
    geometry = max(parts["mouth_width"], parts["mouth_open"])
    texture = float(np.mean([parts["mouth_dark"], parts["mouth_contrast"],
                             parts["eye_dark"], parts["eye_contrast"]]))
    change = min(1.0, 0.80 * geometry + 0.20 * texture)
    return {"change": round(change, 3), "consistency": round(1.0 - change, 3),
            "parts": {k: round(v, 3) for k, v in parts.items()}}
