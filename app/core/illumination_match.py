"""人脸颜色与光照匹配（v6.1）。

解决“换上去的脸和原目标画面肤色/亮度/阴影不一致”的问题：

- 在 CIE Lab 空间做局部统计匹配（亮度 L + 色度 a/b 分开处理）；
- 亮度按“阴影区 / 亮部区”分别估计增益，再用平滑权重过渡，
  避免单一全局增益把暗部提亮成灰、或把亮部压暗；
- 只在人脸掩膜内生效，背景不参与统计也不被修改；
- 输出 ΔE（匹配前/后）与增益参数，供质量评估与报告记录。

纯 OpenCV/numpy 实现，不依赖新模型；任何异常由调用方回退到旧算法。
"""
from __future__ import annotations

import cv2
import numpy as np
from .error_log import note_swallowed
from .settings import settings


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _to_lab(bgr: np.ndarray) -> np.ndarray:
    arr = np.asarray(bgr, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("需要 BGR 三通道图像")
    if float(arr.max()) > 1.5:
        arr = arr / 255.0
    return cv2.cvtColor(arr, cv2.COLOR_BGR2LAB)


def _from_lab(lab: np.ndarray) -> np.ndarray:
    bgr = cv2.cvtColor(lab.astype(np.float32), cv2.COLOR_LAB2BGR)
    return (np.clip(bgr, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def _weights(mask, shape) -> np.ndarray:
    if mask is None:
        return np.ones(shape[:2], np.float32)
    arr = np.asarray(mask, dtype=np.float32)
    if arr.ndim == 3:
        arr = arr[..., 0]
    if arr.shape[:2] != shape[:2]:
        arr = cv2.resize(arr, (shape[1], shape[0]), interpolation=cv2.INTER_LINEAR)
    return np.clip(arr, 0.0, 1.0)


def _wstats(chan: np.ndarray, w: np.ndarray) -> tuple[float, float]:
    # 只在掩膜非零像素上做归约：ROI 贴回与整帧贴回会得到逐位一致的统计量
    sel = w > 1e-4
    if int(sel.sum()) < 1:
        return float(chan.mean()), float(chan.std() + 1e-6)
    values = chan[sel]
    weights = w[sel]
    total = float(weights.sum())
    if total < 1e-3:
        return float(values.mean()), float(values.std() + 1e-6)
    mean = float((values * weights).sum() / total)
    var = float((((values - mean) ** 2) * weights).sum() / total)
    return mean, float(np.sqrt(max(var, 0.0)) + 1e-6)


def _delta_e(lab_a: np.ndarray, lab_b: np.ndarray, w: np.ndarray) -> float:
    diff = lab_a - lab_b
    de = np.sqrt((diff[..., 0] ** 2) + (diff[..., 1] ** 2) + (diff[..., 2] ** 2))
    sel = w > 1e-4
    if int(sel.sum()) < 1:
        return float(de.mean())
    values = de[sel]
    weights = w[sel]
    total = float(weights.sum())
    if total < 1e-3:
        return float(values.mean())
    return float((values * weights).sum() / total)


def enabled() -> bool:
    try:
        from .settings import settings

        return bool(settings.get("illumination_match_enabled", True))
    except Exception:
        return True


def _strength(value: float | None) -> float:
    """v6.2.1：设置里的 illumination_match_strength 作为上限，显式强度不超过它。"""
    try:
        from .settings import settings

        cap = _clamp(float(settings.get("illumination_match_strength", 1.0)), 0.0, 1.0)
    except Exception:
        cap = 1.0
    if value is None:
        return cap
    return min(_clamp(float(value), 0.0, 1.0), cap)


def _shadow_aware(value: bool | None) -> bool:
    if value is not None:
        return bool(value)
    try:
        from .settings import settings

        return bool(settings.get("illumination_shadow_aware", True))
    except Exception:
        return True


def _luminance_map(src_l: np.ndarray, tgt_l: np.ndarray, w: np.ndarray,
                   shadow_aware: bool) -> tuple[np.ndarray | float, np.ndarray | float, dict]:
    """估计亮度匹配曲线；阴影区与亮部分别估计增益并平滑过渡。"""
    ma, sa = _wstats(src_l, w)
    mb, sb = _wstats(tgt_l, w)
    gain = _clamp(sb / sa, 0.65, 1.50)
    offset = mb - ma * gain
    info = {"luminance_gain": round(gain, 3),
            "luminance_offset": round(offset, 2),
            "shadow_gain": round(gain, 3),
            "highlight_gain": round(gain, 3)}
    if not shadow_aware or float((w > 0.2).sum()) < 64:
        return gain, offset, info
    sel = src_l[w > 0.2]
    p_lo = float(np.percentile(sel, 25))
    p_hi = float(np.percentile(sel, 75))
    if p_hi - p_lo < 3.0:
        return gain, offset, info
    # 连续权重而不是硬阈值：避免 ROI/整帧 1 LSB 插值差异导致像素在阴影/亮部间跳变
    p_min, p_max = float(sel.min()), float(sel.max())
    dark_w = w * np.clip((p_lo - src_l) / max(1.0, p_lo - p_min), 0.0, 1.0)
    bright_w = w * np.clip((src_l - p_hi) / max(1.0, p_max - p_hi), 0.0, 1.0)
    if float(dark_w.sum()) < 16 or float(bright_w.sum()) < 16:
        return gain, offset, info
    dma, dsa = _wstats(src_l, dark_w)
    dmb, dsb = _wstats(tgt_l, dark_w)
    bma, bsa = _wstats(src_l, bright_w)
    bmb, bsb = _wstats(tgt_l, bright_w)
    g_dark = _clamp(dsb / dsa, 0.60, 1.60)
    o_dark = dmb - dma * g_dark
    g_bright = _clamp(bsb / bsa, 0.60, 1.60)
    o_bright = bmb - bma * g_bright
    info["shadow_gain"] = round(g_dark, 3)
    info["highlight_gain"] = round(g_bright, 3)
    t = np.clip((src_l - p_lo) / (p_hi - p_lo), 0.0, 1.0)
    t = t * t * (3.0 - 2.0 * t)          # smoothstep：阴影/亮部平滑过渡
    gain_map = g_dark * (1.0 - t) + g_bright * t
    offset_map = o_dark * (1.0 - t) + o_bright * t
    return gain_map.astype(np.float32), offset_map.astype(np.float32), info


def _chroma_match(chan: np.ndarray, tgt: np.ndarray, w: np.ndarray,
                  keep: float = 0.90) -> np.ndarray:
    ma, sa = _wstats(chan, w)
    mb, sb = _wstats(tgt, w)
    scale = _clamp(sb / sa, 0.75, 1.30)
    shift = mb - ma * scale
    matched = chan * scale + shift
    # 色度默认只做 90% 匹配（侧脸再降低 keep）：保留原阴影层次与色偏，避免“塑料脸”
    return chan + (matched - chan) * float(keep)


def _highlight_clip_ratio(img_u8: np.ndarray, w: np.ndarray) -> float:
    """掩膜内高亮截断（BGR 最小通道 >= 248）像素占比。"""
    m = w > 0.5
    if int(m.sum()) < 10:
        m = w > 0.1
    if int(m.sum()) == 0:
        return 0.0
    px = img_u8[m]
    clip = (px.min(axis=1) >= 248).mean()
    return float(clip)


def _skin_stat_weights(tgt: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, bool]:
    """统计色彩增益时优先采样纯皮肤区域，避免眉毛/头发/牙齿/眼镜拉偏肤色。

    仅当皮肤像素与掩膜交集足够充分（>=128 像素且 >=有效区域 20%）时启用，
    否则退回原权重 ``w``，确保暗光或合成色块场景同样稳定。
    """
    try:
        from . import occlusion

        tgt_u8 = tgt if tgt.dtype == np.uint8 else np.clip(tgt, 0, 255).astype(np.uint8)
        skin = (occlusion.skin_mask(tgt_u8) > 0).astype(np.float32)
        base_cnt = float((w > 0.2).sum())
        if base_cnt < 128.0:
            return w, False
        sw = w * skin
        skin_cnt = float((sw > 0.2).sum())
        if skin_cnt >= 128.0 and skin_cnt >= base_cnt * 0.20:
            return sw, True
    except Exception as exc:
        note_swallowed('app/core/illumination_match.py:179 _skin_stat_weights', exc)
    return w, False


def match_local(swapped: np.ndarray, target: np.ndarray, mask=None, *,
                strength: float | None = None,
                shadow_aware: bool | None = None,
                use_skin_stats: bool = True,
                pose_offset: float | None = None) -> tuple[np.ndarray, dict]:
    """在 mask 覆盖的人脸区域做 Lab 颜色与光照匹配。

    返回 ``(匹配后的 BGR uint8 图, 统计信息)``；不修改输入。
    统计中含匹配前后 ΔE、亮度增益、阴影增益、色度缩放等，供报告记录。
    ``use_skin_stats=True`` 时优先只在皮肤区域统计增益，再平滑作用于整个掩膜。
    """
    if swapped is None or getattr(swapped, "size", 0) == 0:
        return swapped, {"applied": False, "reason": "empty"}
    if target is None or getattr(target, "size", 0) == 0:
        return np.asarray(swapped, dtype=np.uint8), {"applied": False, "reason": "no_target"}
    src = np.asarray(swapped, dtype=np.uint8)
    tgt = np.asarray(target)
    if tgt.shape[:2] != src.shape[:2]:
        tgt = cv2.resize(tgt, (src.shape[1], src.shape[0]),
                         interpolation=cv2.INTER_LINEAR)
    w = _weights(mask, src.shape)
    total = float(w.sum())
    if total < 4.0:
        return src.copy(), {"applied": False, "reason": "mask_too_small",
                            "pixels": int(total)}
    strength_v = _strength(strength)
    if strength_v <= 0.0:
        return src.copy(), {"applied": False, "reason": "strength_zero"}
    try:
        lab_src = _to_lab(src)
        lab_tgt = _to_lab(tgt)
        stat_w, used_skin = (_skin_stat_weights(tgt, w) if use_skin_stats
                             else (w, False))
        before = _delta_e(lab_src, lab_tgt, stat_w)
        out = lab_src.copy()
        try:
            side_thresh = float(settings.get("illumination_side_face_pose_offset", 0.22))
        except Exception:
            side_thresh = 0.22
        side_face = bool(pose_offset is not None and float(pose_offset) >= side_thresh)
        chroma_keep = 0.62 if side_face else 0.90
        src_l, tgt_l = lab_src[..., 0], lab_tgt[..., 0]
        gain, offset, info = _luminance_map(src_l, tgt_l, stat_w, _shadow_aware(shadow_aware))
        out[..., 0] = np.clip(src_l * gain + offset, 0.0, 100.0)
        out[..., 1] = np.clip(_chroma_match(lab_src[..., 1], lab_tgt[..., 1], stat_w, chroma_keep),
                              -127.0, 127.0)
        out[..., 2] = np.clip(_chroma_match(lab_src[..., 2], lab_tgt[..., 2], stat_w, chroma_keep),
                              -127.0, 127.0)
        alpha = (w * strength_v)[..., None]
        blended = lab_src * (1.0 - alpha) + out * alpha
        result = _from_lab(blended)
        after = _delta_e(_to_lab(result), lab_tgt, stat_w)
        guard_on = bool(settings.get("illumination_highlight_guard", True))
        try:
            clip_max = float(settings.get("illumination_highlight_clip_max", 0.03) or 0.03)
        except Exception:
            clip_max = 0.03
        clip_b = _highlight_clip_ratio(src, w) if guard_on else 0.0
        clip_a = _highlight_clip_ratio(result, w) if guard_on else 0.0
        if guard_on and clip_a > clip_b + clip_max:
            return src.copy(), {
                "applied": False, "reason": "highlight_clipping_worsened",
                "pixels": int((w > 0.05).sum()), "strength": round(strength_v, 3),
                "skin_stats": bool(used_skin), "delta_e_before": round(before, 2),
                "delta_e_after": round(before, 2),
                "candidate_delta_e_after": round(after, 2),
                "highlight_clip_before": round(clip_b, 4),
                "highlight_clip_after": round(clip_a, 4),
                "side_face_chroma": side_face, **info,
            }
        if after > before + 0.05:
            # Clamping / shadow-aware local gains can make a candidate worse on
            # real faces. Reject it instead of shipping a color regression.
            return src.copy(), {
                "applied": False,
                "reason": "candidate_worsened_delta_e",
                "pixels": int((w > 0.05).sum()),
                "strength": round(strength_v, 3),
                "skin_stats": bool(used_skin),
                "delta_e_before": round(before, 2),
                "delta_e_after": round(before, 2),
                "delta_e_gain": 0.0,
                "candidate_delta_e_after": round(after, 2),
                **info,
            }
        stats = {"applied": True, "pixels": int((w > 0.05).sum()),
                 "strength": round(strength_v, 3),
                 "skin_stats": bool(used_skin),
                 "delta_e_before": round(before, 2),
                 "delta_e_after": round(after, 2),
                 "delta_e_gain": round(before - after, 2),
                 "highlight_clip_before": round(clip_b, 4),
                 "highlight_clip_after": round(clip_a, 4),
                 "side_face_chroma": side_face, "chroma_keep": chroma_keep,
                 "pose_offset": round(float(pose_offset), 4) if pose_offset is not None else None,
                 **info}
        return result, stats
    except Exception as exc:
        return src.copy(), {"applied": False,
                            "reason": f"{type(exc).__name__}: {exc}"}


def match(swapped: np.ndarray, target: np.ndarray, mask=None, *,
          strength: float | None = None,
          shadow_aware: bool | None = None) -> np.ndarray:
    """只需要结果时的便捷入口。"""
    out, _ = match_local(swapped, target, mask, strength=strength,
                         shadow_aware=shadow_aware)
    return out


def analyze(swapped: np.ndarray, target: np.ndarray, mask=None) -> dict:
    """评估肤色/光照一致性（不修改图像），返回 ΔE 与 0~1 颜色分数；不可用返回 None。"""
    if swapped is None or target is None:
        return {"available": False, "delta_e": None, "color_score": None}
    src = np.asarray(swapped, dtype=np.uint8)
    tgt = np.asarray(target)
    if tgt.shape[:2] != src.shape[:2]:
        tgt = cv2.resize(tgt, (src.shape[1], src.shape[0]))
    w = _weights(mask, src.shape)
    if float(w.sum()) < 4.0:
        return {"available": False, "delta_e": None, "color_score": None}
    try:
        lab_src, lab_tgt = _to_lab(src), _to_lab(tgt)
        de = _delta_e(lab_src, lab_tgt, w)
        total = max(1e-3, float(w.sum()))
        dl = float(((lab_src[..., 0] - lab_tgt[..., 0]) * w).sum() / total)
        da = float(((lab_src[..., 1] - lab_tgt[..., 1]) * w).sum() / total)
        db = float(((lab_src[..., 2] - lab_tgt[..., 2]) * w).sum() / total)
        ml, sl = _wstats(lab_src[..., 0], w)
        mt, st = _wstats(lab_tgt[..., 0], w)
        return {"available": True, "delta_e": round(de, 2),
                "delta_l": round(dl, 2), "delta_a": round(da, 2),
                "delta_b": round(db, 2),
                "luminance_ratio": round(ml / max(1.0, mt), 3),
                "shadow_contrast_ratio": round(sl / max(1e-3, st), 3),
                "color_score": round(_clamp(1.0 - de / 24.0, 0.0, 1.0), 3)}
    except Exception as exc:
        return {"available": False, "delta_e": None, "color_score": None,
                "reason": f"{type(exc).__name__}: {exc}"}


def face_neck_color_diff(image: np.ndarray, box) -> dict:
    """脸颈色差（下巴下方颈部 ROI 与面颊下部 ROI 的 ΔE）；无颈部空间时不可用不填 0。"""
    if image is None or box is None or len(box) < 4:
        return {"available": False, "delta_e": None, "reason": "no_box"}
    try:
        x, y, w, h = [float(v) for v in box[:4]]
        ih, iw = image.shape[:2]
        nx0, nx1 = int(round(x + 0.30 * w)), int(round(x + 0.70 * w))
        ny0, ny1 = int(round(y + 1.02 * h)), int(round(y + 1.28 * h))
        fx0, fx1 = int(round(x + 0.25 * w)), int(round(x + 0.75 * w))
        fy0, fy1 = int(round(y + 0.70 * h)), int(round(y + 0.92 * h))
        nx0, nx1 = max(0, nx0), min(iw, nx1)
        fx0, fx1 = max(0, fx0), min(iw, fx1)
        ny0 = max(0, ny0)
        if ny1 > ih or (ny1 - ny0) < 6 or (nx1 - nx0) < 6:
            return {"available": False, "delta_e": None, "reason": "neck_roi_out_of_frame"}
        face_patch = image[fy0:fy1, fx0:fx1]
        neck_patch = image[ny0:ny1, nx0:nx1]
        if face_patch.size == 0 or neck_patch.size == 0:
            return {"available": False, "delta_e": None, "reason": "roi_empty"}
        fl, nl = _to_lab(face_patch), _to_lab(neck_patch)
        de = float(np.sqrt(
            np.sum((fl.mean(axis=(0, 1)) - nl.mean(axis=(0, 1))) ** 2)))
        return {"available": True, "delta_e": round(de, 2), "neck_mean_l": round(
            float(nl[..., 0].mean()), 2), "face_mean_l": round(float(fl[..., 0].mean()), 2)}
    except Exception as exc:
        return {"available": False, "delta_e": None,
                "reason": f"{type(exc).__name__}: {exc}"}


def seam_color_step(blended: np.ndarray, before: np.ndarray, box,
                    inner_ratio: float = 0.32, outer_ratio: float = 0.50) -> dict:
    """融合外圈环带色差：比较接缝环带内外圈 LAB 均值差（ΔE）作为边缘色跳指标。"""
    if blended is None or before is None or box is None or len(box) < 4:
        return {"available": False, "delta_e": None, "reason": "no_input"}
    try:
        x, y, w, h = [float(v) for v in box[:4]]
        bh, bw = blended.shape[:2]
        yy, xx = np.mgrid[0:bh, 0:bw].astype(np.float32)
        cx, cy = x + 0.5 * w, y + 0.54 * h
        rho = np.sqrt(((xx - cx) / (outer_ratio * w)) ** 2
                      + ((yy - cy) / (outer_ratio * 1.1 * h)) ** 2)
        inner = rho < (inner_ratio / max(0.05, outer_ratio)) * 0.95
        ring = (rho >= 0.82) & (rho <= 1.12)
        if int(inner.sum()) < 16 or int(ring.sum()) < 16:
            return {"available": False, "delta_e": None, "reason": "ring_too_small"}
        lab = _to_lab(np.clip(blended, 0, 255).astype(np.uint8))
        m_in, m_ring = lab[inner].mean(axis=0), lab[ring].mean(axis=0)
        de_val = float(np.sqrt(np.sum((m_in - m_ring) ** 2)))
        lab_b = _to_lab(np.clip(before, 0, 255).astype(np.uint8))
        d_before = float(np.sqrt(np.sum((lab_b[inner].mean(axis=0)
                                         - lab_b[ring].mean(axis=0)) ** 2)))
        return {"available": True, "delta_e": round(de_val, 3),
                "delta_e_before": round(d_before, 3),
                "inner_minus_ring_de": round(de_val - d_before, 3)}
    except Exception as exc:
        return {"available": False, "delta_e": None,
                "reason": f"{type(exc).__name__}: {exc}"}


def lab_color_drift(prev_img: np.ndarray, cur_img: np.ndarray, box) -> dict:
    """相邻两帧人脸区域 LAB 均值的帧间色漂（ΔE），供视频肤色稳定性评估。"""
    if prev_img is None or cur_img is None or box is None or len(box) < 4:
        return {"available": False, "delta_e": None}
    try:
        x, y, w, h = [int(round(float(v))) for v in box[:4]]
        x0, y0 = max(0, x), max(0, y)
        x1 = min(prev_img.shape[1], cur_img.shape[1], x + max(1, w))
        y1 = min(prev_img.shape[0], cur_img.shape[0], y + max(1, h))
        p, c = prev_img[y0:y1, x0:x1], cur_img[y0:y1, x0:x1]
        if p.size == 0 or c.size == 0:
            return {"available": False, "delta_e": None}
        lp, lc = _to_lab(p).mean(axis=(0, 1)), _to_lab(c).mean(axis=(0, 1))
        de = float(np.sqrt(np.sum((lp - lc) ** 2)))
        return {"available": True, "delta_e": round(de, 3)}
    except Exception as exc:
        return {"available": False, "delta_e": None,
                "reason": f"{type(exc).__name__}: {exc}"}


# 旧命名兼容
match_roi = match_local
