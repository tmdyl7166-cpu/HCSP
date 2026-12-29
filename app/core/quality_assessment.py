"""多维度质量评估与五阶段质量报告（v6.1）。

不再只用 ArcFace 单一相似度阈值判断合成质量，而是把可测量的证据拆成：

- identity     身份一致性（ArcFace 余弦）
- structure    五官结构完整性（表情/关键点是否可用、人脸尺寸）
- pose         姿态可靠性（偏航/俯仰/滚转）
- edge         融合边缘（改动边界突变、内外圈亮度差）
- occlusion    遮挡（肤色掩膜 + 五点的遮挡估计）
- sharpness    清晰度（拉普拉斯方差）
- color        颜色/光照一致性（LAB）
- restore      修复失真（修复前后身份变化，可选）

输出 0~1 综合分、A/B/C/D 等级、pass/retry/fail 结论、缺陷列表与中文改进建议，
并支持把“输入分析 / 人脸区域分析 / 合成引擎 / 自然融合 / 最终质检”
拼成完整五阶段报告。

与 ``engines/registry.py`` 的关系：registry 负责插件化调用与帧级质评，
本模块提供纯函数指标与报告组装，两边共用同一套边缘/接缝计算，避免漂移。
"""
from __future__ import annotations

import math

import cv2
import numpy as np
from .error_log import note_swallowed

WEIGHTS: dict[str, float] = {
    "identity": 0.24, "structure": 0.12, "pose": 0.09, "edge": 0.12,
    "occlusion": 0.09, "sharpness": 0.11, "color": 0.08, "restore": 0.05,
    "temporal": 0.08,
}

_DIM_CN = {
    "identity": "身份一致性", "structure": "五官结构", "pose": "人脸姿态",
    "edge": "边缘融合", "occlusion": "遮挡情况", "sharpness": "图像清晰度",
    "color": "颜色一致性", "restore": "修复失真", "temporal": "时序稳定性",
}
DIMENSION_LABELS = dict(_DIM_CN)

#: 时序稳定性门禁阈值（样帧序列，离线口径，真实视频样本回归后再标定）
TEMPORAL_THRESHOLDS = {
    "flicker_max": 28.0,      # 相邻人脸灰度均值差（0~255）超过此值视为闪烁
    "identity_std_max": 0.10,  # 帧间身份余弦标准差超过此值视为身份漂移
    "color_jump_max": 12.0,  # 相邻帧人脸区域 LAB ΔE 超过此值视为颜色跳变
}


def clamp01(value: float) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def laplacian_var(image: np.ndarray) -> float:
    """整图拉普拉斯方差（清晰度）。"""
    if image is None or getattr(image, "size", 0) == 0:
        return 0.0
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def region_laplacian_var(image: np.ndarray, box, region: str = "face") -> float:
    """人脸区 / 背景区分离的拉普拉斯方差（F4 清晰度分离）。

    - ``region="face"``：仅人脸框内裁剪；
    - ``region="background"``：整帧拉普拉斯方差，统计人脸框外像素（框内置掩膜）。

    框缺失/过小或图像为空时返回 0.0；缺失指标由调用方按 unavailable 处理，
    不以默认正常值填充。
    """
    if image is None or getattr(image, "size", 0) == 0:
        return 0.0
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if region == "face":
        try:
            x, y, w, h = [int(round(v)) for v in list(box)[:4]]
        except Exception:
            return 0.0
        ih, iw = gray.shape
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(iw, x + w), min(ih, y + h)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return 0.0
        return float(cv2.Laplacian(gray[y0:y1, x0:x1], cv2.CV_64F).var())
    # background：框外像素
    try:
        x, y, w, h = [int(round(v)) for v in list(box)[:4]]
    except Exception:
        return float(cv2.Laplacian(gray, cv2.CV_64F).var())
    ih, iw = gray.shape
    mask = np.ones((ih, iw), dtype=bool)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(iw, x + w), min(ih, y + h)
    mask[y0:y1, x0:x1] = False
    lap = cv2.Laplacian(gray, cv2.CV_64F)
    outside = lap[mask]
    if outside.size < 16:
        return 0.0
    return float(outside.var())


def sharpness_score(variance: float) -> float:
    """清晰度分数：20 以下接近 0，180 以上接近 1（开方曲线更贴近观感）。"""
    try:
        v = max(0.0, float(variance))
    except (TypeError, ValueError):
        return 0.0
    return clamp01(math.sqrt(v / 180.0))


def exposure_metrics(image: np.ndarray) -> dict:
    """曝光指标：亮度均值、过曝/欠曝占比、曝光分数。"""
    if image is None or getattr(image, "size", 0) == 0:
        return {"brightness": 0.0, "overexposed": 0.0, "underexposed": 0.0,
                "score": 0.0}
    h, w = image.shape[:2]
    scale = min(1.0, 320.0 / float(max(h, w)))
    small = cv2.resize(image, (max(2, int(w * scale)), max(2, int(h * scale))),
                       interpolation=cv2.INTER_AREA) if scale < 1.0 else image
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small
    brightness = float(gray.mean())
    over = float((gray >= 245).mean())
    under = float((gray <= 10).mean())
    # 理想亮度 90~170；偏离越远分数越低；过曝/欠曝再扣分
    mid = 1.0 - min(1.0, abs(brightness - 130.0) / 130.0)
    score = clamp01(mid * 0.7 + (1.0 - min(1.0, over * 2.5)) * 0.15
                    + (1.0 - min(1.0, under * 2.0)) * 0.15)
    return {"brightness": round(brightness, 1), "overexposed": round(over, 3),
            "underexposed": round(under, 3), "score": round(score, 3)}


def blend_edge_metrics(before: np.ndarray, after: np.ndarray, box) -> dict:
    """改动边界诊断：比较换脸前后差异分布，判断改动是否在框边突然截止。"""
    try:
        x, y, w, h = [int(round(v)) for v in list(box)[:4]]
    except Exception:
        return {"blended_ratio": 0.0, "edge_stop": 0.0}
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(after.shape[1], x + w), min(after.shape[0], y + h)
    if x1 - x0 < 12 or y1 - y0 < 12:
        return {"blended_ratio": 0.0, "edge_stop": 0.0}
    roi_b = before[y0:y1, x0:x1].astype(np.float32)
    roi_a = after[y0:y1, x0:x1].astype(np.float32)
    diff = np.abs(roi_a - roi_b).mean(axis=2)
    area = diff.size
    changed = float((diff > 12).sum()) / area
    band = max(2, int(round(min(x1 - x0, y1 - y0) * 0.04)))
    edge = np.concatenate([
        diff[:band].ravel(), diff[-band:].ravel(),
        diff[:, :band].ravel(), diff[:, -band:].ravel()])
    cy0, cy1 = int((y1 - y0) * 0.35), int((y1 - y0) * 0.65)
    cx0, cx1 = int((x1 - x0) * 0.35), int((x1 - x0) * 0.65)
    center = diff[cy0:cy1, cx0:cx1].ravel()
    stop = float(edge.mean()) / (float(center.mean()) + 1e-3) if edge.size and center.size else 0.0
    return {"blended_ratio": round(changed, 3), "edge_stop": round(min(3.0, stop), 3)}


def seam_metrics(image: np.ndarray, box, band: int = 6) -> dict:
    """边缘融合诊断：人脸框内外圈的梯度比与亮度差。"""
    try:
        x, y, w, h = [int(round(v)) for v in list(box)[:4]]
    except Exception:
        return {"seam_index": 0.0, "color_step": 0.0}
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(image.shape[1], x + w), min(image.shape[0], y + h)
    if x1 - x0 < 3 * band or y1 - y0 < 3 * band:
        return {"seam_index": 0.0, "color_step": 0.0}
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    inner = mag[y0 + band:y1 - band, x0 + band:x1 - band]
    ring = np.zeros_like(mag)
    ring[y0:y1, x0:x1] = 1
    ring[y0 + band:y1 - band, x0 + band:x1 - band] = 0
    outer = mag[ring > 0]
    inner_mean = float(inner.mean()) if inner.size else 0.0
    seam = float(outer.mean()) / (inner_mean + 1e-3) if outer.size else 0.0
    b_in = gray[y0 + band:y1 - band, x0 + band:x1 - band]
    b_out = gray[ring > 0]
    step = abs(float(b_in.mean()) - float(b_out.mean())) / 255.0 if b_in.size and b_out.size else 0.0
    return {"seam_index": round(seam, 2), "color_step": round(step, 3)}


def color_consistency(image: np.ndarray, box) -> dict:
    """人脸内部与周边环带的 LAB 色差（近似 CIE76 ΔE），用于颜色一致性评分。"""
    if image is None or getattr(image, "size", 0) == 0:
        return {"available": False, "delta_e": 0.0, "score": 1.0}
    try:
        x, y, w, h = [float(v) for v in list(box)[:4]]
    except Exception:
        return {"available": False, "delta_e": 0.0, "score": 1.0}
    if w < 12 or h < 12:
        return {"available": False, "delta_e": 0.0, "score": 1.0}
    ih, iw = image.shape[:2]
    cx, cy = int(round(x + w / 2.0)), int(round(y + h / 2.0))
    rx_in, ry_in = max(2, int(w * 0.30)), max(2, int(h * 0.32))
    rx_out, ry_out = max(rx_in + 2, int(w * 0.55)), max(ry_in + 2, int(h * 0.58))
    x0, y0 = max(0, cx - rx_out), max(0, cy - ry_out)
    x1, y1 = min(iw, cx + rx_out), min(ih, cy + ry_out)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return {"available": False, "delta_e": 0.0, "score": 1.0}
    crop = image[y0:y1, x0:x1]
    lab = cv2.cvtColor(crop.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)
    inner = np.zeros(crop.shape[:2], np.uint8)
    outer = np.zeros(crop.shape[:2], np.uint8)
    lcx, lcy = cx - x0, cy - y0
    cv2.ellipse(inner, (lcx, lcy), (rx_in, ry_in), 0, 0, 360, 1, -1)
    cv2.ellipse(outer, (lcx, lcy), (rx_out, ry_out), 0, 0, 360, 1, -1)
    ring = (outer > 0) & (inner == 0)
    inner_m = inner > 0
    if int(inner_m.sum()) < 10 or int(ring.sum()) < 10:
        return {"available": False, "delta_e": 0.0, "score": 1.0}
    a = lab[inner_m].mean(axis=0)
    b = lab[ring].mean(axis=0)
    de = float(np.linalg.norm(a - b))
    return {"available": True, "delta_e": round(de, 2),
            "delta_l": round(float(a[0] - b[0]), 2),
            "score": round(clamp01(1.0 - de / 26.0), 3)}


def temporal_metrics(metrics: dict | None) -> dict:
    """序列时序稳定性指标（样帧/视频帧间）。

    可入参（缺任一即按未知处理，不默认通过）：
    - ``flicker``：相邻人脸区域灰度均值差（0~255），越小越稳
    - ``identity_std``：帧间身份余弦相似度标准差（0~1），越小越稳
    - ``color_jump``：相邻帧人脸区域 LAB ΔE 均值，越小越稳
    - ``identity_switch``：bool，帧间身份是否发生切换（强失败信号）

    返回 ``available / score / flicker / identity_std / color_jump /
    identity_switch / flicker_norm / id_std_norm / color_norm``。
    """
    m = metrics or {}
    flicker = m.get("flicker")
    identity_std = m.get("identity_std")
    color_jump = m.get("color_jump")
    switch = bool(m.get("identity_switch"))
    has_flicker = flicker is not None
    has_std = identity_std is not None
    has_color = color_jump is not None
    available = has_flicker or has_std or has_color

    thr = TEMPORAL_THRESHOLDS
    flicker_norm = clamp01(float(flicker) / thr["flicker_max"]) if has_flicker else 0.0
    id_std_norm = clamp01(float(identity_std) / thr["identity_std_max"]) if has_std else 0.0
    color_norm = clamp01(float(color_jump) / thr["color_jump_max"]) if has_color else 0.0
    score = 1.0 - 0.45 * flicker_norm - 0.35 * id_std_norm - 0.20 * color_norm
    if switch:
        score = min(score, 0.35)
    return {
        "available": available,
        "score": round(clamp01(score), 3),
        "flicker": round(float(flicker), 3) if has_flicker else None,
        "identity_std": round(float(identity_std), 4) if has_std else None,
        "color_jump": round(float(color_jump), 3) if has_color else None,
        "identity_switch": switch,
        "flicker_norm": round(flicker_norm, 3),
        "id_std_norm": round(id_std_norm, 3),
        "color_norm": round(color_norm, 3),
    }


def pose_metrics(box, landmark, frame=None) -> dict:
    """姿态指标（优先 MediaPipe，不可用时五点几何）。"""
    from . import landmarker

    res = {"backend": "geometry"}
    try:
        if frame is not None:
            res = landmarker.analyze(frame, box, landmark)
            pose = dict(res.get("pose") or {})
        else:
            pose = landmarker.pose_from_five(box, landmark)
    except Exception:
        pose = landmarker.pose_from_five(box, landmark)
    pose["score"] = round(clamp01(1.0 - float(pose.get("pose_score", 0.5))), 3)
    pose["backend"] = res.get("backend", "geometry")
    return pose


def _face_entries(faces, image=None):
    """把多种人脸表示统一成 {box, landmark} 列表。"""
    entries = []
    for f in faces or []:
        if isinstance(f, dict):
            box = f.get("box") or f.get("bbox") or [0, 0, 0, 0]
            lm = f.get("landmark")
        else:
            box = getattr(f, "box", [0, 0, 0, 0])
            lm = getattr(f, "landmark", None)
        try:
            box_f = [float(v) for v in list(box)[:4]]
        except Exception:
            continue
        if len(box_f) != 4 or box_f[2] <= 0 or box_f[3] <= 0:
            continue
        entries.append({"box": box_f, "landmark": lm})
    return entries


def analyze_input(image: np.ndarray, faces=None, *, max_pose_faces: int = 5) -> dict:
    """阶段一：输入照片/画面分析（清晰度、分辨率、曝光、人脸数、姿态）。"""
    if image is None or getattr(image, "size", 0) == 0:
        return {"stage": "input", "available": False, "width": 0, "height": 0,
                "faces": 0, "issues": ["no_image"], "suggestions": ["没有可分析的画面"],
                "score": 0.0}
    h, w = image.shape[:2]
    sharp = laplacian_var(image)
    exp = exposure_metrics(image)
    entries = _face_entries(faces, image)
    faces_n = len(entries)
    sizes = [min(e["box"][2], e["box"][3]) for e in entries]
    min_face = min(sizes) if sizes else 0.0
    poses = []
    for e in entries[:max_pose_faces]:
        p = pose_metrics(e["box"], e["landmark"])
        poses.append({"box": [round(v, 1) for v in e["box"]],
                      "yaw": p.get("yaw", 0.0), "pitch": p.get("pitch", 0.0),
                      "roll": p.get("roll", 0.0),
                      "pose_score": p.get("pose_score", 0.5),
                      "label": p.get("label", "未知"),
                      "backend": p.get("backend", "geometry")})
    issues: list[str] = []
    suggestions: list[str] = []
    if faces_n == 0:
        issues.append("no_face")
        suggestions.append("画面里没有检测到人脸，请更换素材或检查清晰度")
    if min(w, h) < 480:
        issues.append("low_resolution")
        suggestions.append("输入分辨率偏低，建议开启超分辨率或换用更清晰的素材")
    if sharp < 30:
        issues.append("blurry")
        suggestions.append("输入画面偏模糊，建议适度人脸修复（避免过度修复）")
    if exp["overexposed"] > 0.25:
        issues.append("overexposed")
        suggestions.append("画面过曝明显，建议降低曝光或避开强光")
    if exp["underexposed"] > 0.35:
        issues.append("underexposed")
        suggestions.append("画面大面积欠曝，细节会丢失，建议补光")
    if poses and max(float(p.get("pose_score", 0.0)) for p in poses) > 0.30:
        issues.append("side_face")
        suggestions.append("存在侧脸/较大角度，姿态分析与关键点匹配已自动启用")
    if 0 < min_face < 48:
        issues.append("small_face")
        suggestions.append("人脸偏小，建议靠近镜头或提高分辨率")
    if faces_n > 3:
        issues.append("multiple_faces")
        suggestions.append(f"画面中有 {faces_n} 张人脸，按当前设置处理目标人脸")
    face_score = 1.0 if min_face >= 96 else clamp01(min_face / 96.0)
    pose_avg = (sum(float(p.get("score", 1.0 - p.get("pose_score", 0.5)))
                    for p in poses) / len(poses)) if poses else 0.0
    score = clamp01(0.40 * sharpness_score(sharp) + 0.25 * float(exp["score"])
                    + 0.20 * face_score + 0.15 * pose_avg)
    return {"stage": "input", "available": True, "width": int(w), "height": int(h),
            "resolution": [int(w), int(h)], "faces": faces_n,
            "min_face": round(min_face, 1), "sharpness": round(sharp, 1),
            "sharpness_score": round(sharpness_score(sharp), 3),
            "exposure": exp, "poses": poses, "issues": issues,
            "suggestions": suggestions, "score": round(score, 3)}


def analyze_regions(image: np.ndarray, box, landmark=None) -> dict:
    """阶段二：人脸区域分析（解析分区 + 遮挡 + 需保护区域）。"""
    from . import face_parsing, occlusion

    res = face_parsing.analyze_face(image, box, landmark)
    occ = {"score": 0.0, "ratio": 0.0, "types": []}
    try:
        occ = occlusion.analyze_face(image, [float(v) for v in list(box)[:4]], landmark)
    except Exception as exc:
        note_swallowed('app/core/quality_assessment.py:283 analyze_regions', exc)
    occ_ratio = float(occ.get("ratio") or 0.0)
    occ_score = float(occ.get("score") or 0.0)
    glasses = float(res.get("glasses_ratio") or 0.0)
    hair = float(res.get("hair_ratio") or 0.0)
    face_sharp = 0.0
    bg_sharp = 0.0
    try:
        bx, by, bw, bh = [float(v) for v in list(box)[:4]]
        ih, iw = image.shape[:2]
        fx0, fy0 = max(0, int(bx)), max(0, int(by))
        fx1, fy1 = min(iw, int(bx + bw)), min(ih, int(by + bh))
        if fx1 - fx0 > 8 and fy1 - fy0 > 8:
            face_sharp = region_laplacian_var(image, box, "face")
            bg_sharp = region_laplacian_var(image, box, "background")
    except Exception:
        face_sharp = 0.0
        bg_sharp = 0.0
    suggestions: list[str] = []
    if occ_score >= 0.45:
        suggestions.append("遮挡较严重，已按遮挡门禁跳过或保护该区域")
    if glasses >= 0.02:
        suggestions.append("检测到眼镜区域，融合遮罩会保护镜框不被覆盖")
    if hair >= 0.06:
        suggestions.append("发际线区域明显，融合时已启用头发保护")
    needs = {"parsing": True, "protect_glasses": glasses >= 0.02,
             "protect_hair": hair >= 0.04, "occlusion_gate": occ_score >= 0.45}
    return {"stage": "region", "available": bool(res.get("available")),
            "backend": res.get("backend"), "ratios": res.get("ratios") or {},
            "glasses_ratio": round(glasses, 4), "hair_ratio": round(hair, 4),
            "face_sharpness": round(face_sharp, 1),
            "background_sharpness": round(bg_sharp, 1),
            "protected_ratio": float(res.get("protected_ratio") or 0.0),
            "occlusion": {"score": round(occ_score, 3),
                          "ratio": round(occ_ratio, 3),
                          "types": list(occ.get("types") or [])},
            "needs": needs, "suggestions": suggestions,
            "score": round(clamp01(1.0 - occ_ratio * 1.2), 3),
            "note": res.get("note") or ""}


# --------------------------------------------------------------------------
# 质量门禁配置：关键指标必须具备有效结果，缺失标记 unknown 不可默认通过
# --------------------------------------------------------------------------

#: 关键指标：必须具备有效测量结果，缺失时不得给出 pass 结论
KEY_METRICS: tuple[str, ...] = ("identity",)

#: 独立质量门禁：每个门禁对应一个缺陷码，缺失时标记 unknown
QUALITY_GATES: dict[str, dict] = {
    "identity": {
        "metric_key": "identity",
        "defect": "identity",
        "threshold": 0.45,   # 低于此阈值视为身份相似度不足
        "strong_margin": 0.10,  # 再低此值且无遮挡/姿态可接受时，判定为强身份丢失
    },
    "occlusion": {
        "metric_key": "occlusion_ratio",
        "defect": "occlusion",
        "threshold": 0.30,   # 遮挡比例超过此值视为不合格
    },
    "misalignment": {
        "metric_key": "pose_score",
        "defect": "pose",
        "threshold": 0.40,   # 姿态偏转超过此值视为不可靠
    },
}

#: 最低指标覆盖率：必须有多少比例的指标具备有效结果，才允许给出最终结论
MIN_METRIC_COVERAGE = 0.60  # 至少 60% 的维度有有效测量


def quality_thresholds(overrides: dict | None = None) -> dict:
    """F4：返回合并后的质量阈值配置（内置默认 < 设置项覆盖 < 调用参数覆盖）。"""
    from .settings import settings
    base = {
        "identity": 0.45,
        "occlusion": float(QUALITY_GATES["occlusion"]["threshold"]),
        "pose": float(QUALITY_GATES["misalignment"]["threshold"]),
        "sharpness_soft": 25.0,
        "restore_distortion_delta": 0.12,
        "flicker_max": float(TEMPORAL_THRESHOLDS["flicker_max"]),
        "identity_std_max": float(TEMPORAL_THRESHOLDS["identity_std_max"]),
        "color_jump_max": float(TEMPORAL_THRESHOLDS["color_jump_max"]),
    }
    for src in (settings.get("quality_threshold_overrides", {}) or {}, overrides or {}):
        if isinstance(src, dict):
            for k, v in src.items():
                if k in base and _metric_available(v):
                    try:
                        base[k] = float(v)
                    except (TypeError, ValueError):
                        pass
    return base


def _metric_available(value) -> bool:
    """判断一个指标是否具有有效测量结果。"""
    if value is None:
        return False
    if isinstance(value, float) and (value != value):  # NaN
        return False
    return True


def assess_final(metrics: dict | None = None,
                 threshold_overrides: dict | None = None) -> dict:
    """阶段五：最终多维度质量评分与结论。

    质量门禁逻辑：
    1. 关键指标（identity）必须具备有效结果，缺失时不得 pass；
    2. 缺失指标标记 unavailable / missing_metrics，绝不填入 0 遮挡之类的虚构正常值，
       仅在可用维度上重归一权重，同时受 MIN_METRIC_COVERAGE 与门禁约束；
    3. 身份、遮挡、姿态设置独立质量门禁（阈值支持 settings/参数配置覆盖）；
    4. 清晰度评分优先采用人脸区 ``face_sharpness``，整帧 ``sharpness`` 仅作参考与兜底。
    """
    m = dict(metrics or {})
    thr_cfg = quality_thresholds(threshold_overrides)
    threshold = float(m.get("threshold", thr_cfg["identity"]) or thr_cfg["identity"])
    identity = m.get("identity")
    pose_score = m.get("pose_score")
    if pose_score is None and isinstance(m.get("pose"), dict):
        pose_score = m["pose"].get("pose_score")
    occ_raw = m.get("occlusion_ratio")
    has_occ = _metric_available(occ_raw)
    occlusion_ratio = float(occ_raw) if has_occ else 0.0
    sharpness = m.get("sharpness")
    face_sharpness = m.get("face_sharpness")
    background_sharpness = m.get("background_sharpness")
    from .settings import settings as _settings
    use_face_sharp = bool(_settings.get("quality_face_sharpness_enabled", True))
    sharp_for_score = (face_sharpness
                       if (use_face_sharp and _metric_available(face_sharpness))
                       else sharpness)
    color_de = m.get("color_delta_e")
    color_step = m.get("color_step")
    edge_stop = m.get("edge_stop")
    blended_ratio = m.get("blended_ratio")
    seam_index = m.get("seam_index")
    expression_valid = m.get("expression_valid")
    face_size = m.get("face_size")
    restore_delta = m.get("restore_identity_delta")
    no_face = bool(m.get("no_face")) or int(m.get("faces", 1) or 0) == 0
    temporal = temporal_metrics(m)
    output_validity = m.get("output_validity")
    if output_validity is not None and not isinstance(output_validity, dict):
        output_validity = None
    # 上下文适用性：时序门禁仅在序列/视频场景生效；输出文件门禁仅在需要交付成品时生效
    sequence_context = bool(m.get("is_sequence")) or temporal["available"]
    output_context = output_validity is not None or bool(m.get("output_expected"))

    scores: dict[str, float] = {}
    missing_metrics: list[str] = []

    if _metric_available(identity):
        scores["identity"] = clamp01((float(identity) - 0.18) / 0.57)
    else:
        missing_metrics.append("identity")

    small_pen = (max(0.0, (48.0 - float(face_size)) / 48.0) * 0.25
                 if face_size is not None else 0.0)
    if has_occ:
        scores["structure"] = clamp01(1.0 - 0.55 * min(1.0, occlusion_ratio / 0.40)
                                      - (0.15 if expression_valid is False else 0.0)
                                      - small_pen)
    else:
        missing_metrics.append("structure")

    if _metric_available(pose_score):
        scores["pose"] = clamp01(1.0 - float(pose_score))
    else:
        missing_metrics.append("pose")

    if edge_stop is not None or color_step is not None:
        e = (1.0 - 0.5 * clamp01(((float(edge_stop or 0.0)) - 0.25) / 0.60)
             - 0.5 * clamp01(((float(color_step or 0.0)) - 0.06) / 0.25))
        scores["edge"] = clamp01(e)
    else:
        missing_metrics.append("edge")

    if has_occ:
        scores["occlusion"] = clamp01(1.0 - occlusion_ratio / 0.35)
    else:
        missing_metrics.append("occlusion")

    if _metric_available(sharp_for_score):
        scores["sharpness"] = sharpness_score(float(sharp_for_score))
    else:
        missing_metrics.append("sharpness")

    if color_de is not None:
        scores["color"] = clamp01(1.0 - float(color_de) / 24.0)
    elif color_step is not None:
        scores["color"] = clamp01(1.0 - clamp01((float(color_step) - 0.04) / 0.25))
    else:
        missing_metrics.append("color")

    if restore_delta is not None:
        scores["restore"] = clamp01(1.0 - max(0.0, float(restore_delta)) / 0.25)
    else:
        missing_metrics.append("restore")

    if temporal["available"]:
        scores["temporal"] = temporal["score"]
    elif sequence_context:
        missing_metrics.append("temporal")

    available_dims = [k for k in scores if k in WEIGHTS]
    total_w = sum(WEIGHTS[k] for k in available_dims)
    overall = (sum(scores[k] * WEIGHTS[k] for k in available_dims) / total_w
               if total_w > 0 else 0.0)

    total_defined = len(WEIGHTS)
    coverage = len(available_dims) / total_defined if total_defined > 0 else 0.0

    grade = "A" if overall >= 0.85 else ("B" if overall >= 0.72
                                        else ("C" if overall >= 0.60 else "D"))

    gate_results: dict[str, dict] = {}
    gate_failures: list[str] = []

    def _check_gate(gate_name, gate_cfg, metric_value, metric_score):
        result = {
            "metric": gate_cfg["metric_key"],
            "available": _metric_available(metric_value),
            "passed": True,
            "status": "pass",
            "defect": gate_cfg["defect"],
            "reason": "",
        }
        if not _metric_available(metric_value):
            result["passed"] = False
            result["status"] = "unknown"
            result["reason"] = f"{gate_cfg['metric_key']} 指标缺失，无法验证"
            gate_failures.append(gate_cfg["defect"])
        elif gate_cfg["defect"] == "identity" and metric_value is not None:
            if float(metric_value) < threshold:
                result["passed"] = False
                result["status"] = "fail"
                result["reason"] = f"身份相似度 {float(metric_value):.3f} < 阈值 {threshold:.3f}"
                gate_failures.append("identity")
        elif gate_cfg["defect"] == "occlusion":
            if occlusion_ratio >= gate_cfg["threshold"]:
                result["passed"] = False
                result["status"] = "fail"
                result["reason"] = f"遮挡比例 {occlusion_ratio:.1%} >= 阈值 {gate_cfg['threshold']:.0%}"
                gate_failures.append("occlusion")
        elif gate_cfg["defect"] == "pose" and metric_value is not None:
            if float(metric_value) > gate_cfg["threshold"]:
                result["passed"] = False
                result["status"] = "fail"
                result["reason"] = f"姿态分数 {float(metric_value):.3f} > 阈值 {gate_cfg['threshold']:.3f}"
                gate_failures.append("pose")
        gate_results[gate_name] = result

    for gate_name, gate_cfg in QUALITY_GATES.items():
        if gate_cfg["defect"] == "identity":
            _check_gate(gate_name, gate_cfg, identity, None)
        elif gate_cfg["defect"] == "occlusion":
            cfg_occ = dict(gate_cfg, threshold=thr_cfg["occlusion"])
            _check_gate(gate_name, cfg_occ, occlusion_ratio if has_occ else None, None)
        elif gate_cfg["defect"] == "pose":
            cfg_pose = dict(gate_cfg, threshold=thr_cfg["pose"])
            _check_gate(gate_name, cfg_pose, pose_score, scores.get("pose"))

    # 时序稳定性门禁（序列/视频）：非序列场景 N/A；序列缺失未知；闪烁/漂移/跳变/切换判返工
    temporal_gate = {"metric": "temporal", "available": temporal["available"],
                     "status": "na", "passed": True, "defect": "temporal", "reason": ""}
    if not sequence_context:
        temporal_gate["reason"] = "非序列/单帧场景，时序稳定性不适用"
    elif not temporal["available"]:
        temporal_gate["status"] = "unknown"
        temporal_gate["passed"] = False
        temporal_gate["reason"] = "时序指标缺失，无法验证帧间稳定性"
        gate_failures.append("temporal")
    else:
        thr = {"flicker_max": thr_cfg["flicker_max"],
               "identity_std_max": thr_cfg["identity_std_max"],
               "color_jump_max": thr_cfg["color_jump_max"]}
        bad: list[str] = []
        if temporal["flicker"] is not None and temporal["flicker"] > thr["flicker_max"]:
            bad.append(f"帧间闪烁 {temporal['flicker']:.1f} > {thr['flicker_max']:.0f}")
        if temporal["identity_std"] is not None and temporal["identity_std"] > thr["identity_std_max"]:
            bad.append(f"身份漂移标准差 {temporal['identity_std']:.3f} > {thr['identity_std_max']:.2f}")
        if temporal["color_jump"] is not None and temporal["color_jump"] > thr["color_jump_max"]:
            bad.append(f"颜色跳变 {temporal['color_jump']:.1f} > {thr['color_jump_max']:.0f}")
        if temporal["identity_switch"]:
            bad.append("帧间身份发生切换")
        if bad:
            temporal_gate["status"] = "fail"
            temporal_gate["passed"] = False
            temporal_gate["reason"] = "；".join(bad)
            gate_failures.append("temporal")
        else:
            temporal_gate["status"] = "pass"
    gate_results["temporal"] = temporal_gate

    # 输出文件有效性硬门禁：需要交付成品时生效；未要求交付时 N/A，不默认通过也不阻塞
    output_gate: dict = {"metric": "output_validity", "available": output_context,
                         "status": "na", "passed": True, "defect": "output_invalid", "reason": ""}
    if not output_context:
        output_gate["reason"] = "当前环节不要求交付成品，输出文件校验不适用"
    elif output_validity is None:
        output_gate["status"] = "unknown"
        output_gate["passed"] = False
        output_gate["reason"] = "未提供输出文件校验结果，无法验证交付有效性"
        gate_failures.append("output_invalid")
    elif not bool(output_validity.get("passed", False)):
        output_gate["status"] = "fail"
        output_gate["passed"] = False
        reasons = output_validity.get("reasons") or ["输出文件未通过有效性校验"]
        output_gate["reason"] = "；".join(str(r) for r in reasons)
        gate_failures.append("output_invalid")
    else:
        output_gate["status"] = "pass"
    gate_results["output"] = output_gate

    defects: list[str] = []
    if no_face:
        defects.append("no_face")
    if "identity" in gate_failures:
        defects.append("identity")
    if "occlusion" in gate_failures:
        defects.append("occlusion")
    if _metric_available(sharp_for_score) and float(sharp_for_score) < thr_cfg["sharpness_soft"]:
        defects.append("sharpness")
    if ((edge_stop is not None and float(edge_stop) > 0.45
         and float(blended_ratio or 0.0) > 0.90)
            or (color_step is not None and float(color_step) > 0.16)):
        defects.append("seam")
    if pose_score is not None and float(pose_score) > thr_cfg["pose"]:
        defects.append("pose")
    if restore_delta is not None and float(restore_delta) > thr_cfg["restore_distortion_delta"]:
        defects.append("restore_distortion")
    if face_size is not None and float(face_size) < 40:
        defects.append("small_face")
    if "color" in scores and scores["color"] < 0.50 and "seam" not in defects:
        defects.append("color")
    if "temporal" in gate_failures:
        defects.append("temporal")
    if "output_invalid" in gate_failures:
        defects.append("output_invalid")
    for missing in missing_metrics:
        if missing not in defects:
            defects.append(missing)

    strong_identity = (identity is not None and float(identity) < threshold - 0.10
                       and float(pose_score if pose_score is not None else 0.0) < 0.22
                       and has_occ and occlusion_ratio < 0.30
                       and float(face_size if face_size is not None else 100.0) >= 56)
    retry_codes = {"occlusion", "sharpness", "seam", "restore_distortion", "small_face", "temporal"}

    if no_face:
        verdict = "fail"
    elif "output_invalid" in gate_failures:
        verdict = "fail"
    elif (overall < 0.30 and "identity" in defects):
        verdict = "fail"
    elif ("identity" in missing_metrics or coverage < MIN_METRIC_COVERAGE):
        verdict = "retry"
    elif gate_failures:
        verdict = "retry"
    elif (defects and (retry_codes & set(defects) or strong_identity)) or grade == "D":
        verdict = "retry"
    else:
        verdict = "pass"

    advice = {
        "no_face": "画面里没有检测到人脸，无法评估合成质量",
        "identity": "身份相似度偏低：可提高像素增强或修复强度，或换用更清晰的来源照片；侧脸/遮挡时属于正常波动",
        "occlusion": "人脸遮挡比例较高：已按遮挡门禁保护，必要时更换更清晰的素材",
        "sharpness": "画面偏软：建议开启适度人脸修复（GFPGAN/CodeFormer），避免过度锐化",
        "seam": "人脸边缘融合可能偏生硬：可加大羽化或使用面部解析遮罩重新融合",
        "pose": "姿态偏转较大：建议使用更接近正面的目标素材，或降低对该帧的预期",
        "restore_distortion": "修复后身份变化偏大：降低修复强度或提高 CodeFormer 保真度",
        "small_face": "人脸偏小、细节不足：建议提高分辨率或靠近镜头",
        "color": "肤色/光照差异仍偏大：确认目标画面光照均匀或提高颜色匹配强度",
        "temporal": "帧间存在闪烁/颜色跳变或身份漂移：加强时域平滑、稳定跟踪并检查目标身份是否丢失",
        "output_invalid": "输出文件无效：不存在、不可重读、格式/尺寸错误或为空，需重新生成并校验成品",
    }
    for missing in missing_metrics:
        if missing not in advice:
            advice[missing] = f"{missing} 指标缺失，无法验证该维度质量"
    suggestions = [advice[c] for c in defects if c in advice]
    reason = suggestions[0] if suggestions else "质量达标"

    rounded_scores = {k: round(v, 3) for k, v in scores.items()}
    fusion_dims = [scores[k] for k in ("edge", "color") if k in scores]
    group_scores = {
        "identity": rounded_scores.get("identity"),
        "fusion": round(sum(fusion_dims) / len(fusion_dims), 3) if fusion_dims else None,
        "clarity": rounded_scores.get("sharpness"),
        "continuity": rounded_scores.get("temporal"),
        "file_valid": (bool(output_validity.get("passed")) if output_validity is not None else None),
    }
    unavailable_dims = {k: True for k in WEIGHTS if k not in rounded_scores}
    raw_unavailable = [k for k in ("identity", "pose_score", "occlusion_ratio",
                                   "face_sharpness" if use_face_sharp else "sharpness",
                                   "color_delta_e", "color_step")
                       if not _metric_available(m.get(k))]
    risk_notes = []
    for gk in gate_failures:
        gr = gate_results.get({"identity": "identity", "occlusion": "occlusion",
                               "pose": "pose"}.get(gk, gk), {})
        if gr.get("reason"):
            risk_notes.append(str(gr["reason"]))
    for m_name in missing_metrics:
        risk_notes.append(f"{_DIM_CN.get(m_name, m_name)}指标不可用/缺失，未计入正常分")
    for a in (m.get("anomaly_reasons") or []):
        risk_notes.append(str(a))
    return {
        "version": "7.0",
        "overall": round(overall, 3), "overall_100": int(round(overall * 100)),
        "grade": grade, "verdict": verdict,
        "scores": rounded_scores,
        "scores_100": {k: int(round(v * 100)) for k, v in scores.items()},
        "group_scores": group_scores,
        "identity_score": group_scores["identity"],
        "fusion_score": group_scores["fusion"],
        "clarity_score": group_scores["clarity"],
        "continuity_score": group_scores["continuity"],
        "file_valid": group_scores["file_valid"],
        "unavailable": unavailable_dims,
        "unavailable_metrics": sorted(set(raw_unavailable)),
        "face_sharpness": round(float(face_sharpness), 2) if _metric_available(face_sharpness) else None,
        "background_sharpness": round(float(background_sharpness), 2) if _metric_available(background_sharpness) else None,
        "risk_notes": risk_notes,
        "anomaly_frames": [int(x) for x in (m.get("anomaly_frames") or []) if isinstance(x, (int, float))],
        "thresholds_used": thr_cfg,
        "dimension_labels": dict(_DIM_CN),
        "weights": {k: WEIGHTS[k] for k in scores if k in WEIGHTS},
        "defects": defects,
        "defect_labels": [_DIM_CN.get(d, d) for d in defects],
        "missing_metrics": missing_metrics,
        "metric_coverage": round(coverage, 3),
        "min_metric_coverage": MIN_METRIC_COVERAGE,
        "suggestions": suggestions, "reason": reason,
        "strong_identity_loss": bool(strong_identity),
        "gate_results": gate_results,
        "gate_failures": gate_failures,
        "temporal": temporal,
        "output_validity": output_validity,
        "metrics": {k: (round(v, 4) if isinstance(v, float) else v)
                    for k, v in m.items() if k not in ("pose", "occlusion_types")},
        "threshold": threshold,
    }


def build_report(input_report: dict | None = None, region_report: dict | None = None,
                 synthesis: dict | None = None, fusion: dict | None = None,
                 final: dict | None = None) -> dict:
    """组装五阶段质量检测报告：输入 → 区域 → 合成引擎 → 自然融合 → 最终质检。"""
    final_doc = final if final else assess_final({})
    stages = {
        "input": input_report or {"stage": "input", "available": False},
        "region": region_report or {"stage": "region", "available": False},
        "synthesis": synthesis or {"stage": "synthesis", "available": False},
        "fusion": fusion or {"stage": "fusion", "available": False},
        "final": final_doc,
    }
    suggestions: list[str] = []
    for stage in (input_report, region_report, final_doc):
        for s in (stage or {}).get("suggestions") or []:
            if s not in suggestions:
                suggestions.append(s)
    report = {
        "version": "6.1",
        "stages": stages,
        "overall": final_doc.get("overall", 0.0),
        "overall_100": final_doc.get("overall_100", 0),
        "grade": final_doc.get("grade", "D"),
        "verdict": final_doc.get("verdict", "retry"),
        "scores": final_doc.get("scores", {}),
        "scores_100": final_doc.get("scores_100", {}),
        "defects": final_doc.get("defects", []),
        "suggestions": suggestions,
        "reason": final_doc.get("reason", ""),
    }
    report["text"] = report_text(report)
    return report


def report_text(report: dict) -> str:
    """把报告压成几行中文文本（界面提示/日志/报告共用）。"""
    if not report:
        return "暂无质量报告"
    scores = report.get("scores") or {}
    labels = _DIM_CN
    parts = [f"{labels.get(k, k)} {int(round(float(v) * 100))}"
             for k, v in scores.items() if v is not None]
    verdict_cn = {"pass": "通过", "retry": "需返工", "fail": "失败"}.get(
        str(report.get("verdict")), str(report.get("verdict")))
    head = (f"综合 {int(report.get('overall_100', 0))} 分"
            f"（等级 {report.get('grade', '-')}，结论：{verdict_cn}）")
    line2 = "；".join(parts)
    text = head + ("\n" + line2 if line2 else "")
    if report.get("suggestions"):
        text += "\n建议：" + "；".join(report["suggestions"][:3])
    return text
