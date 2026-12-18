"""全局 vs 主体运动模糊分类：背景清晰度、脸区清晰度、稀疏光流一致性。"""
from __future__ import annotations

import cv2
import numpy as np


def _sharp(gray: np.ndarray) -> float:
    if gray is None or gray.size == 0:
        return 0.0
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def flow_consistency(prev: np.ndarray, nxt: np.ndarray) -> float:
    """光流方向一致性 0~1；整体平移接近 1，主体局部运动/静止接近 0。"""
    if prev is None or nxt is None or prev.shape != nxt.shape:
        return 0.0
    p = cv2.resize(cv2.cvtColor(prev, cv2.COLOR_BGR2GRAY), (320, 180))
    n = cv2.resize(cv2.cvtColor(nxt, cv2.COLOR_BGR2GRAY), (320, 180))
    p = cv2.GaussianBlur(p, (5, 5), 0)
    n = cv2.GaussianBlur(n, (5, 5), 0)
    flow = cv2.calcOpticalFlowFarneback(p, n, None, 0.5, 3, 15, 3, 5, 1.2, 0)
    mag = np.linalg.norm(flow, axis=2)
    keep = mag > 0.8
    if keep.sum() < 200:
        return 0.0
    vecs = flow[keep]
    mean = vecs.mean(axis=0)
    # 既要方向一致，也要整体确实在移动；静止画面的光流噪声不算“全局运动”
    coherent = float(np.linalg.norm(mean) / (float(mag[keep].mean()) + 1e-6))
    strength = min(1.0, float(np.linalg.norm(mean)) / 2.0)
    return float(min(1.0, coherent * strength))


def classify(frame: np.ndarray, next_frame: np.ndarray | None,
             box: list[float], flow: float | None = None) -> dict:
    """返回 none / global / subject / mixed，并带可解释的数值。"""
    if frame is None:
        return {"type": "none", "reason": "无帧", "global_sharp": 0.0,
                "face_sharp": 0.0, "flow": 0.0, "score": 0.0}
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    scale = min(1.0, 480.0 / max(1, w))
    global_sharp = _sharp(cv2.resize(gray, (max(1, int(w * scale)), max(1, int(h * scale)))))
    x, y, bw, bh = [int(round(v)) for v in box[:4]]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(w, x + bw), min(h, y + bh)
    face = gray[y0:y1, x0:x1]
    face_sharp = _sharp(face)
    if flow is None:
        flow = flow_consistency(frame, next_frame) if next_frame is not None else 0.0
    if face_sharp >= 22:
        kind, reason = "none", "脸区清晰"
    elif global_sharp < 30:
        kind = "global"
        reason = ("相机整体抖动/失焦" if flow >= 0.5 else "相机抖动且方向不一致")
    elif global_sharp >= 45:
        kind = "subject"
        reason = "背景清晰但脸区糊，主体运动导致"
    else:
        kind, reason = "mixed", "背景与脸区都偏糊，可能全局与主体运动叠加"
    score = round(min(1.0, max(0.0, 1.0 - face_sharp / 25.0)), 3)
    return {"type": kind, "reason": reason, "global_sharp": round(global_sharp, 1),
            "face_sharp": round(face_sharp, 1), "flow": round(flow, 3),
            "score": score}
