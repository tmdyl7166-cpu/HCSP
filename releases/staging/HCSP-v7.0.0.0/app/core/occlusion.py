"""轻量遮挡估计：肤色掩膜 + 五点关键点，不引入新的重型模型。

只能回答“脸上某块区域不像皮肤”，不能区分手、头发、口罩的具体语义；
类型名是启发式标签，报告里会明确写成“疑似”。
"""
from __future__ import annotations

import cv2
import numpy as np


def skin_mask(bgr: np.ndarray) -> np.ndarray:
    """YCbCr 肤色区间，返回 0/255 掩膜；对光照偏暗有一定容忍。"""
    ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    mask = cv2.inRange(ycrcb, (0, 130, 75), (255, 176, 130))
    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    return mask


def _local_frame(box: list[float], landmark: np.ndarray):
    """以双眼连线为 x 轴、垂直向下为 y 轴，返回原图坐标换算函数。"""
    left, right = landmark[0], landmark[1]
    origin = ((left[0] + right[0]) / 2.0, (left[1] + right[1]) / 2.0)
    dx, dy = float(right[0] - left[0]), float(right[1] - left[1])
    d = float(np.hypot(dx, dy)) or 1.0
    ux, uy = dx / d, dy / d
    vx, vy = -uy, ux          # 图像 y 向下，v 指向下巴方向
    if vy < 0:
        vx, vy = -vx, -vy
    return origin, (ux, uy), (vx, vy), d


def _poly(origin, u, v, d, pts) -> np.ndarray:
    """局部坐标 (x/d, y/d) 转原图整数点。"""
    return np.array([[int(round(origin[0] + (px * u[0] + py * v[0]) * d)),
                      int(round(origin[1] + (px * u[1] + py * v[1]) * d))]
                     for px, py in pts], dtype=np.int32)


def _ratio(mask: np.ndarray, poly: np.ndarray) -> float:
    if poly is None or len(poly) < 3:
        return 0.0
    h, w = mask.shape[:2]
    layer = np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(layer, poly, 255)
    area = int((layer > 0).sum())
    if area < 20:
        return 0.0
    return float(((mask > 0) & (layer > 0)).sum()) / area


def regions(box: list[float], landmark: np.ndarray) -> dict[str, np.ndarray]:
    """按人脸局部坐标给出左右脸颊、下半脸三个区域。"""
    origin, u, v, d = _local_frame(box, landmark)
    return {
        "left_cheek": _poly(origin, u, v, d,
                            [(-0.78, 0.12), (-0.18, 0.12), (-0.18, 0.72), (-0.78, 0.72)]),
        "right_cheek": _poly(origin, u, v, d,
                             [(0.18, 0.12), (0.78, 0.12), (0.78, 0.72), (0.18, 0.72)]),
        "lower_face": _poly(origin, u, v, d,
                            [(-0.52, 0.66), (0.52, 0.66), (0.52, 1.04), (-0.52, 1.04)]),
    }


def lower_face_polygon(landmark: np.ndarray) -> np.ndarray:
    """下半脸区域多边形，供单测/调试图绘制。"""
    return regions([0, 0, 100, 100], landmark)["lower_face"]


def cheek_polygon(landmark: np.ndarray, side: int = 1) -> np.ndarray:
    """脸颊多边形，side=1 右脸、-1 左脸。"""
    return regions([0, 0, 100, 100], landmark)["right_cheek" if side > 0 else "left_cheek"]


def analyze_face(frame: np.ndarray, box: list[float], landmark, score: float = 1.0,
                 skin: np.ndarray | None = None) -> dict:
    """单张脸遮挡评分；侧脸/关键点不可靠时直接跳过，避免误报。

    未传入 ``skin`` 时只在人脸外扩 ROI 内做 YCrCb 肤色分割与多边形填充，
    避免 1080p/4K 多人脸场景每张脸反复转换整张大图。
    """
    lm = np.asarray(landmark if landmark is not None else [], dtype=np.float32)
    if lm.shape != (5, 2) or min(box[2], box[3]) < 24:
        return {"score": 0.0, "types": [], "parts": {}, "skipped": "landmark"}
    eye_dx = abs(float(lm[0][0] - lm[1][0])) / max(1.0, box[2])
    if eye_dx < 0.28:
        return {"score": 0.0, "types": [], "parts": {}, "skipped": "side"}
    if skin is None:
        fh, fw = frame.shape[:2]
        bx, by, bw, bh = [float(v) for v in box[:4]]
        mx, my = max(12.0, bw * 0.35), max(12.0, bh * 0.35)
        x0 = max(0, int(np.floor(min(bx, float(lm[:, 0].min())) - mx)))
        y0 = max(0, int(np.floor(min(by, float(lm[:, 1].min())) - my)))
        x1 = min(fw, int(np.ceil(max(bx + bw, float(lm[:, 0].max())) + mx)))
        y1 = min(fh, int(np.ceil(max(by + bh, float(lm[:, 1].max())) + my)))
        if x1 - x0 >= 16 and y1 - y0 >= 16:
            roi = frame[y0:y1, x0:x1]
            skin = skin_mask(roi)
            box = [bx - x0, by - y0, bw, bh]
            lm = lm.copy()
            lm[:, 0] -= x0
            lm[:, 1] -= y0
        else:
            skin = skin_mask(frame)
    regs = regions(box, lm)
    parts = {k: round(_ratio(skin, p), 3) for k, p in regs.items()}
    areas = {k: max(0.0, float(cv2.contourArea(p))) for k, p in regs.items()}
    total_area = sum(areas.values()) or 1.0
    ratio = sum((1.0 - parts[k]) * areas[k] for k in parts) / total_area
    cheek = min(parts["left_cheek"], parts["right_cheek"])
    lower = parts["lower_face"]
    lower_def = max(0.0, 0.30 - lower) / 0.30
    cheek_def = max(0.0, 0.28 - cheek) / 0.28
    score_out = round(min(1.0, max(lower_def, cheek_def * 1.1)), 3)
    types: list[str] = []
    if score_out >= 0.45 or ratio >= 0.30:
        if cheek < 0.22 and lower < 0.28:
            types.append("大面积遮挡（手/头发）")
        elif lower < 0.28 and cheek >= 0.30:
            types.append("下半脸遮挡（口罩/下巴）")
        elif cheek < 0.22:
            types.append("单侧遮挡（手/头发/侧脸）")
        else:
            types.append("疑似遮挡")
    return {"score": score_out, "ratio": round(min(1.0, ratio), 3),
            "types": types, "parts": parts,
            "confidence": round(float(score), 3)}


def analyze_frame(frame: np.ndarray, faces: list[dict]) -> dict:
    """一帧所有人脸取最严重遮挡，供视频抽样与质量门禁汇总。"""
    best = {"score": 0.0, "ratio": 0.0, "types": [], "boxes": [], "by_face": []}
    skin = skin_mask(frame) if faces else None
    for f in faces or []:
        box = [float(v) for v in (f.get("box") or [0, 0, 0, 0])]
        one = analyze_face(frame, box, f.get("landmark"),
                           float(f.get("score") or 0), skin=skin)
        one["box"] = box
        best["by_face"].append(one)
        if one["score"] > best["score"]:
            best["score"] = one["score"]
        if one.get("ratio", 0.0) > best["ratio"]:
            best["ratio"] = one["ratio"]
        for t in one.get("types") or []:
            if t not in best["types"]:
                best["types"].append(t)
        if one["score"] >= 0.45 or one.get("ratio", 0.0) >= 0.30:
            best["boxes"].append([round(v, 1) for v in box])
    return best
