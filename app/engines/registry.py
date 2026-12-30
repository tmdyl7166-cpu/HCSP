"""内置引擎插件注册表：把人脸检测、识别、合成、修复、追踪、融合、质评统一成插件。"""
from __future__ import annotations

import time
from itertools import chain
from typing import Iterable

import numpy as np

from ..core import (identity, illumination_match, models, occlusion,
                    quality_assessment, quality_expression, sam2_segmenter)
from ..core.scheduler import face_pose_offset_from_lm
from ..core.settings import settings
from ..core.swap import (EngineStatus, SourceFace, SwapEngine, _face_mask, _pick_face)
from .base import Engine, EngineError, EngineSpec, FuncEngine
from .external import ExternalEngine, load_external_plugins
from ..core.error_log import note_swallowed

_ENGINE: SwapEngine | None = None


def engine() -> SwapEngine:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = SwapEngine()
    return _ENGINE


def _use_version(key: str, version: str | None) -> None:
    """插件可选 model_version：按需热更换，失败给出明确原因。"""
    if not version:
        return
    res = engine().swap_model(key, str(version))
    if not res.get("ok"):
        raise EngineError(key, res.get("message") or f"{key} 版本 {version} 不可用")


# --------------------------------------------------------------------------
# 人脸检测
# --------------------------------------------------------------------------
def _detect_ready() -> tuple[bool, str]:
    item = models.item_by_key("yunet")
    if item and models.is_installed(item):
        return True, "人脸定位模型已就绪"
    return False, "缺少人脸定位模型"


def _detect(image: np.ndarray, max_side: int = 1280,
            model_version: str | None = None) -> dict:
    _use_version("yunet", model_version)
    e = engine()
    if not e.ensure_loaded():
        raise EngineError("detect_faces", e.status.detail or "引擎未就绪")
    faces = e.detect(image, max_side)
    return {
        "count": len(faces),
        "faces": [{"box": list(map(float, f.box)), "score": float(f.score),
                   "area": float(f.area), "landmark": f.landmark.tolist()} for f in faces],
        "width": int(image.shape[1]), "height": int(image.shape[0]),
    }


# --------------------------------------------------------------------------
# 身份特征（同时评估素材是否适合当“来源脸”）
# --------------------------------------------------------------------------
def _embed_ready() -> tuple[bool, str]:
    item = models.item_by_key("arcface")
    if item and models.is_installed(item):
        return True, "人脸特征模型已就绪"
    return False, "缺少人脸特征模型"


def _embed(image: np.ndarray, box: list[float] | None = None,
           model_version: str | None = None) -> dict:
    _use_version("arcface", model_version)
    import cv2
    e = engine()
    if not e.ensure_loaded():
        raise EngineError("embed_identity", e.status.detail or "引擎未就绪")
    faces = e.detect(image)
    if not faces:
        raise EngineError("embed_identity", "画面里没有检测到人脸")
    picked = _pick_face(faces, tuple(box) if box else None, image.shape)
    crop, _ = e._align(image, picked.landmark, 112)
    if crop is None:
        raise EngineError("embed_identity", "人脸对齐失败")
    emb = e._embedding(crop)
    # 素材可用性：清晰度 + 人脸占比 + 是否正脸
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    ratio = float((picked.box[2] * picked.box[3]) / (image.shape[0] * image.shape[1] + 1e-6))
    frontal = abs(float(picked.landmark[0][0] - picked.landmark[1][0])) / max(1.0, picked.box[2])
    tips = []
    if sharp < 40:
        tips.append("照片偏模糊")
    if ratio < 0.04:
        tips.append("人脸偏小")
    if frontal < 0.25:
        tips.append("脸偏侧，正脸效果更好")
    return {"embedding": emb.astype("float32"), "box": list(map(float, picked.box)),
            "sharpness": round(sharp, 1), "face_ratio": round(ratio, 3),
            "frontal": round(frontal, 3), "tips": tips, "suitable": not tips}


# --------------------------------------------------------------------------
# 人脸合成
# --------------------------------------------------------------------------
def _swap_ready() -> tuple[bool, str]:
    st = engine().status
    return (True, "换脸模型已就绪") if st.swap_ready else (False, st.detail or st.reason)


def _swap(frame: np.ndarray | None = None, source_path: str = "", source_box=None,
          targets=None, restore: bool = False, color: bool = True, feather: float = 0.22,
          only_largest: bool = False, frames: list[np.ndarray] | None = None,
          indices: list[int] | None = None, model_version: str | None = None) -> dict:
    """单帧换脸；传 frames + indices 时只处理指定帧，其余帧原样返回。

    微片返工需要“只重跑第 145-152 帧”，批量入口避免调用方自己循环时
    每帧重复准备来源脸。indices 是 0 基、相对 frames 的下标列表。
    """
    _use_version("inswapper", model_version)
    e = engine()
    face: SourceFace | None = e.prepare_source(source_path, source_box)
    if face is None:
        raise EngineError("swap_faces", "来源照片里没有找到可用的人脸")
    if frames is not None:
        picked = None if indices is None else {int(i) for i in indices}
        outs, total, processed = [], 0, 0
        t0 = time.time()
        for i, one in enumerate(frames):
            if picked is not None and i not in picked:
                outs.append(one)
                continue
            if isinstance(targets, (list, tuple)) and len(targets) == len(frames) \
                    and all(t is None or isinstance(t, (list, tuple)) for t in targets):
                tgt = targets[i]
            else:
                tgt = targets
            out, n = e.swap(one, face, tgt, restore=restore, color=color,
                            feather=feather, only_largest=only_largest)
            outs.append(out)
            total += n
            processed += 1
        return {"frames": outs, "images": outs, "faces": total, "processed": processed,
                "seconds": round(time.time() - t0, 3)}
    t0 = time.time()
    out, n = e.swap(frame, face, targets, restore=restore, color=color, feather=feather,
                    only_largest=only_largest)
    return {"image": out, "faces": n, "seconds": round(time.time() - t0, 3)}


# --------------------------------------------------------------------------
# 人脸修复
# --------------------------------------------------------------------------
def _restore_ready() -> tuple[bool, str]:
    item = models.item_by_key("gfpgan")
    if item and models.is_installed(item):
        return True, "人脸修复模型已就绪"
    # GFPGAN 缺失时插件仍可执行：降级为 USM 锐化，不能把整条任务卡死
    return True, "GFPGAN 缺失，将自动降级为 USM 锐化"


def _unsharp_face(image: np.ndarray, box) -> np.ndarray:
    """GFPGAN 不可用时的兜底：对脸部区域做轻度 USM 锐化（不是生成式修复）。"""
    import cv2
    x, y, w, h = [int(round(v)) for v in box[:4]]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(image.shape[1], x + w), min(image.shape[0], y + h)
    if x1 - x0 < 16 or y1 - y0 < 16:
        return image
    roi = image[y0:y1, x0:x1].astype(np.float32)
    blur = cv2.GaussianBlur(roi, (0, 0), 2.0)
    sharp = cv2.addWeighted(roi, 1.6, blur, -0.6, 0)
    out = image.copy()
    out[y0:y1, x0:x1] = sharp.clip(0, 255).astype(np.uint8)
    return out


def _restore_denoise(image: np.ndarray) -> tuple[np.ndarray, dict]:
    """修复前 NAFNet 去噪（v7 P3）：按强度与原图混合，失败/未装都保留原图。

    整强度输出会把皮肤纹理一起抹平（实测身份余弦 0.74→0.62），因此默认 0.5 混合；
    返回（处理后的图, 说明字典），说明字典进结果里的 ``denoise`` 字段。
    """
    doc: dict = {"backend": "none", "strength": 0.0, "reason": ""}
    try:
        if not bool(settings.get("restore_nafnet", True)):
            doc["reason"] = "设置中已关闭 NAFNet 降噪"
            return image, doc
        strength = max(0.0, min(1.0, float(settings.get("restore_nafnet_strength", 0.5) or 0.0)))
        doc["strength"] = round(strength, 3)
        if strength <= 0.0:
            doc["reason"] = "降噪强度为 0"
            return image, doc
        from ..core.tools.adapters import nafnet as adapter

        if not adapter.available():
            doc["reason"] = "NAFNet 未安装或未探活通过"
            return image, doc
        t0 = time.perf_counter()
        out = adapter.denoise(image, strength=strength)
        if out is None or out.shape[:2] != image.shape[:2]:
            doc["reason"] = "NAFNet 输出尺寸不符"
            return image, doc
        doc.update({"backend": "nafnet", "ms": round((time.perf_counter() - t0) * 1000.0, 1)})
        return out, doc
    except Exception as exc:
        doc["reason"] = f"NAFNet 降噪失败：{type(exc).__name__}: {exc}"[:140]
        return image, doc


def _restore(image: np.ndarray, strength: float = 1.0, usm: bool = False,
             model_version: str | None = None) -> dict:
    """对画面里每张脸做一次修复；strength 控制贴回比例，usm=True 强制降级。

    GFPGAN 单脸失败或模型缺失时自动降级为 USM 锐化并在结果里标注 fallback，
    不让一张脸/一个模型文件拖垮整次任务。F2：strength 直接透传给 `_restore_one`，
    在贴回 ROI 内完成比例混合，避免整帧 float 混合造成重叠人脸 ROI 二次混合。
    """
    _use_version("gfpgan", model_version)
    strength_v = max(0.0, min(1.0, float(strength if strength is not None else 1.0)))
    e = engine()
    if not e.ensure_loaded():
        raise EngineError("restore_faces", e.status.detail or "引擎未就绪")
    item = models.item_by_key("gfpgan")
    missing = not (item and models.is_installed(item))
    if not missing and strength_v > 0.0:
        try:
            e.detector  # YuNet 与许可无关，只加载检测器
            e._session("gfpgan")
        except Exception as exc:
            raise EngineError("restore_faces", f"修复模型加载失败：{exc}") from exc
    denoise_doc: dict = {"backend": "none", "strength": 0.0, "reason": ""}
    work = image
    if strength_v > 0.0 or usm:
        work, denoise_doc = _restore_denoise(image)
    faces = e.detect(work)
    if not faces:
        return {"image": work, "faces": 0, "fallback": 0, "usm": bool(usm),
                "note": "画面里没有人脸", "restore_details": [], "denoise": denoise_doc}
    if strength_v <= 0.0 and not usm:
        return {"image": work, "faces": 0, "fallback": 0, "usm": False,
                "note": "恢复强度为 0，跳过人脸修复", "restore_details": [],
                "restore_status": "off", "denoise": denoise_doc}
    out = work
    done = fallback = 0
    errors: list[str] = []
    details: list[dict] = []
    for f in faces:
        t0 = time.perf_counter()
        s_b = quality_assessment.region_laplacian_var(out, f.box, "face")
        entry = {"box": [round(float(v), 1) for v in f.box[:4]],
                 "strength": round(strength_v, 4), "restore_strength": round(strength_v, 4),
                 "sharpness_before": round(float(s_b or 0.0), 2), "sharpness_after": None,
                 "restore_status": "restored", "restore_reason": "", "fallback": False}
        if usm or missing:
            fixed = _unsharp_face(out, f.box)
            fallback += 1
            out = fixed
            entry["restore_status"] = "usm_missing_model" if missing else "usm_forced"
            entry["restore_reason"] = "GFPGAN 模型缺失" if missing else "指定 USM 降级修复"
            entry["fallback"] = True
            if missing:
                errors.append("GFPGAN 模型缺失")
        else:
            try:
                try:
                    out = e._restore_one(out, f.landmark, strength=strength_v)
                except TypeError as te:
                    if "strength" not in str(te):
                        raise
                    # 旧式替身不支持 strength 参数：退回整帧线性混合
                    fixed = e._restore_one(out, f.landmark)
                    if strength_v >= 0.999:
                        out = fixed
                    else:
                        blend = (out.astype(np.float32) * (1 - strength_v)
                                 + fixed.astype(np.float32) * strength_v)
                        out = blend.clip(0, 255).astype(np.uint8)
                entry["restore_reason"] = f"GFPGAN 按 ROI 强度 {strength_v:.2f} 贴回"
            except Exception as exc:
                err_s = str(exc)[:120]
                errors.append(err_s)
                out = _unsharp_face(out, f.box)
                fallback += 1
                entry["restore_status"] = "fallback_usm"
                entry["restore_reason"] = f"GFPGAN 异常降级 USM：{err_s}"
                entry["fallback"] = True
                entry["error"] = f"{type(exc).__name__}: {err_s}"
        entry["sharpness_after"] = round(
            float(quality_assessment.region_laplacian_var(out, f.box, "face") or 0.0), 2)
        entry["seconds"] = round(time.perf_counter() - t0, 4)
        details.append(entry)
        done += 1
    note = ""
    if denoise_doc.get("backend") == "nafnet":
        note = f"NAFNet 前置降噪（强度 {denoise_doc['strength']:.2f}）"
    if fallback:
        note = (note + "；" if note else "") + f"{fallback}/{done} 张脸使用 USM 锐化"
        note += "（GFPGAN 模型缺失，已降级）" if missing else "（GFPGAN 失败，已降级）"
        if errors:
            note += f"：{errors[0]}"
    return {"image": out, "faces": done, "fallback": fallback, "usm": bool(usm),
            "note": note, "restore_details": details,
            "restore_strength": round(strength_v, 4), "denoise": denoise_doc}


# --------------------------------------------------------------------------
# 画面融合（光照 / 颜色一致性）
# --------------------------------------------------------------------------
def _blend(before: np.ndarray | list[np.ndarray], after: np.ndarray | list[np.ndarray],
           box: list[float] | None = None, color: bool = True, feather: float = 0.22,
           indices: list[int] | None = None,
           faces: list | None = None,
           preserve_interior: bool | None = None,
           pose_guard: bool | None = None,
           pose_offset_limit: float | None = None,
           illumination_strength: float | None = None) -> dict:
    """外层接缝融合：只在外圈过渡带混合 before/after，内部保持引擎换脸结果。

    - ``preserve_interior=True``（默认按设置 ``blend_preserve_interior``）：实心内核
      alpha=1，消除旧椭圆边缘把原目标脸回填到脸颊/下颌造成的身份二次稀释；
    - ``pose_guard=True``：鼻偏移比超过 ``pose_offset_limit`` 的极端侧脸跳过外层融合，
      避免通用矩形/椭圆遮罩与侧脸轮廓错位；
    - ``faces``：可复用上游已检测的人脸列表，避免重复跑 YuNet；
    - ``illumination_strength``：透传给局部光照匹配（None=按设置默认）。
    """
    e = engine()
    preserve_interior = (bool(settings.get("blend_preserve_interior", True))
                         if preserve_interior is None else bool(preserve_interior))
    pose_guard = (bool(settings.get("blend_pose_guard_enabled", True))
                  if pose_guard is None else bool(pose_guard))
    if pose_offset_limit is None:
        try:
            pose_offset_limit = float(settings.get("blend_pose_guard_offset", 0.38))
        except Exception:
            pose_offset_limit = 0.38
    pose_offset_limit = max(0.05, float(pose_offset_limit))

    if isinstance(before, (list, tuple)) or isinstance(after, (list, tuple)):
        befores, afters = list(before), list(after)
        if len(befores) != len(afters):
            raise EngineError("blend_fusion", "before/after 帧数不一致")
        picked = None if indices is None else {int(i) for i in indices}
        outs, total = [], 0
        for i, (b, a) in enumerate(zip(befores, afters)):
            if picked is not None and i not in picked:
                outs.append(a)
                continue
            result = _blend(b, a, box=box, color=color, feather=feather,
                            faces=faces, preserve_interior=preserve_interior,
                            pose_guard=pose_guard, pose_offset_limit=pose_offset_limit,
                            illumination_strength=illumination_strength)
            outs.append(result["image"])
            total += int(result.get("faces") or 0)
        return {"frames": outs, "images": outs, "faces": total,
                "processed": len(outs) if picked is None else len(picked)}

    def _norm_item(item):
        if isinstance(item, dict):
            return list(item.get("box") or [0, 0, 0, 0]), item.get("landmark")
        return list(item.box), getattr(item, "landmark", None)

    if box is not None:
        pairs = [(list(box), None)]
    elif faces is not None:
        pairs = [_norm_item(f) for f in faces]
    else:
        pairs = [(list(face.box), getattr(face, "landmark", None))
                 for face in e.detect(before)]
    if not pairs:
        return {"image": after, "faces": 0, "boxes": [], "skipped_faces": [],
                "blend_mode": "interior_preserve" if preserve_interior else "legacy_ellipse",
                "illumination_by_face": []}
    out = after.copy()
    blended_boxes: list[list[int]] = []
    illumination_by_face: list[dict] = []
    skipped_faces: list[dict] = []
    for raw_box, lm in pairs:
        pose_off = face_pose_offset_from_lm(lm, raw_box) if lm is not None else 0.0
        if pose_guard and lm is not None and pose_off >= pose_offset_limit:
            skipped_faces.append({"box": [round(float(v), 1) for v in raw_box[:4]],
                                  "reason": "pose_guard_side_face",
                                  "pose_offset": round(pose_off, 4)})
            continue
        x, y, bw, bh = [int(round(v)) for v in raw_box[:4]]
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(before.shape[1], x + bw), min(before.shape[0], y + bh)
        w, h = x1 - x0, y1 - y0
        if w <= 8 or h <= 8:
            continue
        a_crop = after[y0:y1, x0:x1].astype(np.float32)
        b_crop = before[y0:y1, x0:x1].astype(np.float32)
        mask = (_seam_interior_mask(w, h, feather) if preserve_interior
                else _blend_face_mask(w, h, feather))
        illum_stats: dict = {}
        if color:
            m_img = a_crop.clip(0, 255).astype(np.uint8)
            b_img = b_crop.clip(0, 255).astype(np.uint8)
            m_kwargs = {"pose_offset": pose_off if lm is not None else None}
            if illumination_strength is not None:
                m_kwargs["strength"] = float(illumination_strength)
            matched, illum_stats = illumination_match.match_local(
                m_img, b_img, mask, **m_kwargs)
            if illum_stats.get("applied") or \
                    illum_stats.get("reason") in ("candidate_worsened_delta_e",
                                                   "highlight_clipping_worsened"):
                a_crop = matched.astype(np.float32)
            else:
                # LAB unavailable: use the established RGB fallback. Explicitly
                # rejected LAB candidates remain untouched to avoid regression.
                for c in range(3):
                    sa = a_crop[..., c].std() + 1e-6
                    sb = b_crop[..., c].std() + 1e-6
                    a_crop[..., c] = ((a_crop[..., c] - a_crop[..., c].mean()) * (sb / sa)
                                      + b_crop[..., c].mean())
        alpha = mask[..., None]
        blended = b_crop * (1 - alpha) + a_crop.clip(0, 255) * alpha
        out[y0:y1, x0:x1] = blended.clip(0, 255).astype(np.uint8)
        blended_boxes.append([x0, y0, w, h])
        illumination_by_face.append(illum_stats)
    return {"image": out, "faces": len(blended_boxes),
            "box": blended_boxes[0] if len(blended_boxes) == 1 else None,
            "boxes": blended_boxes,
            "skipped_faces": skipped_faces,
            "blend_mode": "interior_preserve" if preserve_interior else "legacy_ellipse",
            "illumination": illumination_by_face[-1] if illumination_by_face else {},
            "illumination_by_face": illumination_by_face}


def _seam_interior_mask(width: int, height: int, feather: float = 0.22) -> np.ndarray:
    """外圈接缝过渡遮罩：人脸核心区域 alpha=1，仅在外圈环带平滑衰减到 0。

    椭圆外边界与 `_blend_face_mask` 同量级（rx=0.46w, ry=0.52h，中心略下移），
    内边界半径比随 ``feather`` 增大而收窄，避免原目标脸从遮罩中心/脸颊被二次混入。
    """
    width, height = max(1, int(width)), max(1, int(height))
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    cx, cy = width * 0.5, height * 0.54
    rx, ry = max(1.0, width * 0.46), max(1.0, height * 0.52)
    rho = np.sqrt(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2)
    f = max(0.08, min(0.65, float(feather))) * 1.4
    r_in = max(0.35, 1.0 - f)
    t = np.clip((1.0 - rho) / (1.0 - r_in), 0.0, 1.0)
    return (t * t * (3.0 - 2.0 * t)).astype(np.float32)


def _blend_face_mask(width: int, height: int, feather: float) -> np.ndarray:
    """Create a centered ellipse directly in the rectangular face ROI."""
    import cv2
    width, height = max(1, int(width)), max(1, int(height))
    mask = np.zeros((height, width), np.float32)
    cv2.ellipse(mask, (width // 2, height // 2),
                (max(1, int(width * 0.40)), max(1, int(height * 0.46))),
                0, 0, 360, 1.0, -1)
    short_side = min(width, height)
    adaptive = max(0.02, min(0.9, float(feather))) * (
        0.35 + 0.20 * min(short_side / 128.0, 1.0))
    kernel = max(3, int(short_side * adaptive * 0.5) | 1)
    if kernel > 3:
        mask = cv2.GaussianBlur(mask, (kernel, kernel), 0)
    return np.clip(mask, 0.0, 1.0)


# --------------------------------------------------------------------------
# 背景处理（替换 / 虚化 / 渐变棚拍）+ 人像前景掩膜
# --------------------------------------------------------------------------
_PORTRAIT_SIDE = 640          # 掩膜计算分辨率上限，保证交互速度


def _parse_color(text: str) -> tuple[int, int, int]:
    """'#RRGGBB' → BGR；非法输入回退到中性蓝灰，绝不抛错。"""
    raw = str(text or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    if len(raw) != 6:
        return (176, 138, 96)
    try:
        r, g, b = (int(raw[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (176, 138, 96)
    return (b, g, r)


def _ellipse_portrait_mask(shape, box) -> np.ndarray:
    """没有分割结果时的兜底：以人脸为中心的头肩椭圆掩膜。"""
    import cv2
    h, w = shape[:2]
    mask = np.zeros((h, w), np.uint8)
    x, y, bw, bh = [float(v) for v in box[:4]]
    cx, cy = int(x + bw / 2), int(y + bh * 1.35)
    cv2.ellipse(mask, (cx, cy), (max(8, int(bw * 1.25)), max(8, int(bh * 2.1))),
                0, 0, 360, 255, -1)
    return mask


def _portrait_mask(image: np.ndarray, box=None) -> tuple[np.ndarray, bool, str]:
    """人像前景掩膜：MODNet（可选）→ SAM 2（可选）→ GrabCut → 椭圆兜底。

    返回（0~1 浮点掩膜, 是否退化为椭圆, 后端名）。缺模型/推理失败都不会让背景替换失败。
    """
    import cv2
    try:
        seg = sam2_segmenter.segment_person(image, box, feather=0.0)
        if seg.get("mask") is not None:
            backend = str(seg.get("backend") or "grabcut")
            if backend == "modnet":
                # MODNet 输出本身是软 alpha，不再做 0/255 量化
                return seg["mask"], bool(seg.get("fallback")), backend
            return seg["mask"], bool(backend == "ellipse"), backend
    except Exception as exc:
        note_swallowed('app/engines/registry.py:339 _portrait_mask', exc)
    h, w = image.shape[:2]
    scale = min(1.0, _PORTRAIT_SIDE / float(max(h, w)))
    small = cv2.resize(image, (max(2, int(w * scale)), max(2, int(h * scale))),
                       interpolation=cv2.INTER_AREA) if scale < 1.0 else image
    sh, sw = small.shape[:2]
    if box:
        bx, by, bw2, bh2 = [float(v) * scale for v in box[:4]]
    else:
        bx, by, bw2, bh2 = sw * 0.28, sh * 0.16, sw * 0.44, sh * 0.34
    # 头肩范围：上方留头顶、下方到胸口，两侧略宽
    x0 = int(max(0, bx - bw2 * 0.9))
    y0 = int(max(0, by - bh2 * 0.6))
    x1 = int(min(sw - 1, bx + bw2 * 1.9))
    y1 = int(min(sh - 1, by + bh2 * 3.4))
    mask_small: np.ndarray | None = None
    if x1 - x0 > 24 and y1 - y0 > 24:
        try:
            gc = np.zeros((sh, sw), np.uint8)
            bgm, fgm = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
            cv2.grabCut(small, gc, (x0, y0, x1 - x0, y1 - y0), bgm, fgm, 3,
                        cv2.GC_INIT_WITH_RECT)
            mask_small = np.where((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD),
                                  255, 0).astype(np.uint8)
            if float(mask_small.mean()) < 3.0:      # 分割几乎为空，视为失败
                mask_small = None
        except Exception:
            mask_small = None
    fallback = mask_small is None
    if mask_small is None:
        mask_small = _ellipse_portrait_mask((sh, sw), (bx, by, bw2, bh2))
    # 羽化边缘，避免拼接感
    k = max(3, int(round(min(sh, sw) * 0.02)) * 2 + 1)
    mask_small = cv2.GaussianBlur(mask_small, (k, k), 0)
    mask = (cv2.resize(mask_small, (w, h), interpolation=cv2.INTER_LINEAR)
            .astype(np.float32) / 255.0)
    return mask, fallback, ("ellipse" if fallback else "grabcut")


def _studio_background(shape, color: tuple[int, int, int]) -> np.ndarray:
    """竖向渐变的棚拍背景：上亮下暗，比纯色更像真实背景。"""
    h, w = shape[:2]
    base = np.zeros((h, w, 3), np.float32)
    for c, value in enumerate(color):
        ramp = np.linspace(min(255.0, value * 1.25), max(0.0, value * 0.55), h,
                           dtype=np.float32)[:, None]
        base[..., c] = np.repeat(ramp, w, axis=1)
    return base


def _background(image: np.ndarray, mode: str = "blur", strength: float = 0.7,
                color: str = "#2B6CB0", feather: float = 0.35,
                box: list[float] | None = None) -> dict:
    """替换 / 虚化 / 渐变背景，只改人像以外的区域，人脸像素保持原样。

    mode:
      - blur    ：背景强虚化（模拟大光圈），strength 越大越糊；
      - color   ：背景换成指定纯色；
      - gradient：背景换成竖向渐变（棚拍感）。
    box 可显式给出人脸框；不给时用引擎检测到的最大人脸。
    """
    import cv2
    if image is None or getattr(image, "size", 0) == 0:
        raise EngineError("replace_background", "没有可处理的画面")
    box = list(box) if box else None
    faces = 0
    if box is None:
        try:
            detected = engine().detect(image)
        except Exception:
            detected = []
        if detected:
            faces = len(detected)
            box = [float(v) for v in max(detected, key=lambda f: f.area).box]
    mask, fallback, mask_backend = _portrait_mask(image, box)
    strength = max(0.0, min(1.0, float(strength)))
    mode = str(mode or "blur").lower()
    if mode == "color":
        bgr = _parse_color(color)
        bg = np.empty_like(image)
        bg[:, :] = bgr
        text = f"背景已换成纯色 {color}"
    elif mode == "gradient":
        bg = _studio_background(image.shape, _parse_color(color))
        text = f"背景已换成渐变棚拍（主色 {color}）"
    else:
        mode = "blur"
        sigma = 3.0 + 27.0 * strength
        bg = cv2.GaussianBlur(image, (0, 0), sigma)
        # 轻微压暗背景，进一步突出主体
        bg = (bg.astype(np.float32) * (1.0 - 0.12 * strength)).clip(0, 255)
        text = f"背景已虚化（强度 {strength:.2f}）"
    soft = max(0.0, min(0.6, float(feather)))
    if soft > 0:
        k = max(3, int(round(min(image.shape[:2]) * soft * 0.08)) * 2 + 1)
        mask = cv2.GaussianBlur(mask, (k, k), 0)
    a = mask[..., None]
    out = (image.astype(np.float32) * a + bg.astype(np.float32) * (1.0 - a))
    out = out.clip(0, 255).astype(np.uint8)
    note = text + ("；人像边界无法精确分割，已用头肩范围近似" if fallback else "")
    if mask_backend == "modnet":
        note += "；分割后端：MODNet 软 alpha"
    elif mask_backend == "sam2":
        note += "；分割后端：SAM 2"
    elif mask_backend == "grabcut":
        note += "；分割后端：GrabCut"
    if not box:
        note += "；画面里没有检测到人脸，按画面中部估算人像范围"
    return {"image": out, "mode": mode, "faces": faces or (1 if box else 0),
            "mask_fallback": fallback, "mask_backend": mask_backend, "note": note}


# --------------------------------------------------------------------------
# 视频追踪（跨帧把同一张脸串起来）
# --------------------------------------------------------------------------
def _track(faces_per_frame: list[list[dict]], similarity=None) -> dict:
    """输入逐帧的人脸框列表，输出带 track_id 的轨迹。

    判据：与上一帧某轨迹中心距离 < 0.6×脸宽，且 IoU > 0.2 或尺寸比 > 0.6。
    没有人脸嵌入时也能工作，适合快速统计“视频里有几个人”。
    """
    tracks: list[dict] = []
    next_id = 1
    for idx, faces in enumerate(faces_per_frame):
        used = set()
        for f in faces:
            fx, fy, fw, fh = f["box"][:4]
            cx, cy = fx + fw / 2, fy + fh / 2
            best, best_d = None, 1e9
            for t in tracks:
                if t["last"] != idx - 1 or t["tid"] in used:
                    continue
                dx, dy = cx - t["cx"], cy - t["cy"]
                d = (dx * dx + dy * dy) ** 0.5
                if d < 0.6 * max(fw, t["w"]) and d < best_d:
                    best, best_d = t, d
            if best is None:
                tracks.append({"tid": next_id, "first": idx, "last": idx, "count": 1,
                               "cx": cx, "cy": cy, "w": fw, "boxes": [f["box"]]})
                used.add(next_id)
                next_id += 1
            else:
                best["last"] = idx
                best["count"] += 1
                best["cx"], best["cy"], best["w"] = cx, cy, fw
                best["boxes"].append(f["box"])
                used.add(best["tid"])
    people = [{"track_id": t["tid"], "frames": t["count"],
               "from": t["first"], "to": t["last"],
               "center": [round(t["cx"], 1), round(t["cy"], 1)]} for t in tracks]
    return {"people": people, "count": len(people)}


# --------------------------------------------------------------------------
# 质量评估
# --------------------------------------------------------------------------
def _evaluate_ready() -> tuple[bool, str]:
    ok1, r1 = _detect_ready()
    ok2, r2 = _embed_ready()
    return (ok1 and ok2, "质评就绪" if ok1 and ok2 else f"{r1} {r2}")


def _blend_edge(before: np.ndarray, after: np.ndarray, box: list[float]) -> dict:
    """改动边界诊断：比较“换脸前/后”的差异分布，判断改动是否在框边突然截止。

    计算统一放在 ``quality_assessment.blend_edge_metrics``，避免两处实现漂移。
    """
    return quality_assessment.blend_edge_metrics(before, after, box)


def _seam(image: np.ndarray, box: list[float], band: int = 6) -> dict:
    """边缘融合诊断：比较人脸框“外圈”和“内圈”的梯度与均值色差。"""
    return quality_assessment.seam_metrics(image, box, band)


def _source_ref(e, face) -> np.ndarray:
    """来源脸的参照向量：整个任务只算一次，避免每帧重新检测+对齐+推理。"""
    src_faces = e.detect(face.preview)
    if not src_faces:
        raise EngineError("evaluate_quality", "来源裁剪里找不到人脸")
    return e._embedding(e._align(face.preview, src_faces[0].landmark, 112)[0])


def _landmark_array(value):
    """把五点关键点统一成 (5,2) 数组；测试替身或坏数据返回 None，不让质评崩。"""
    if value is None:
        return None
    try:
        arr = np.asarray(value, dtype=np.float32)
    except (TypeError, ValueError):
        return None
    return arr if arr.shape == (5, 2) else None


def _evaluate(image: np.ndarray, source_path: str, source_box=None,
              threshold: float = 0.45, before: np.ndarray | None = None,
              face=None, ref: np.ndarray | None = None,
              faces: list | None = None, model_version: str | None = None,
              focus=None) -> dict:
    """换脸后的画面与来源身份比对：相似度、清晰度、人脸尺寸、边缘融合、遮挡，给出返工建议。"""
    _use_version("arcface", model_version)
    import cv2
    e = engine()
    face = face if face is not None else e.prepare_source(source_path, source_box)
    if face is None:
        raise EngineError("evaluate_quality", "来源照片不可用，无法评估")
    faces = faces if faces is not None else e.detect(image)
    if not faces:
        no_face_report = quality_assessment.assess_final({"no_face": True, "faces": 0})
        return {"identity": 0.0, "identity_best": 0.0, "identity_avg": 0.0,
                "sharpness": 0.0, "verdict": "fail", "defect": "no_face",
                "reason": "画面里没有检测到人脸", "faces": 0, "min_face": 0.0,
                "seam_index": 0.0, "color_step": 0.0, "blended_ratio": 0.0,
                "edge_stop": 0.0, "occlusion_ratio": 0.0, "occlusion_types": [],
                "occlusion_boxes": [], "expression": {"valid": False},
                "identity_verdict": "no_face", "identity_evidence": {},
                "quality_report": no_face_report,
                "quality_overall": no_face_report["overall"],
                "quality_grade": no_face_report["grade"],
                "quality_scores": no_face_report["scores"],
                "suggestions": no_face_report["suggestions"]}
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    # 参照向量必须和被测向量在同一空间（原始 ArcFace 归一化向量），
    # 不能用 emap 投影后的 latent，否则跨空间比较会得到接近 0 的无意义分数。
    ref = ref if ref is not None else _source_ref(e, face)
    vals, sizes = [], []
    best_i = -1
    for i, f in enumerate(faces):
        crop, _ = e._align(image, f.landmark, 112)
        if crop is None:
            continue
        vals.append(float(e._embedding(crop) @ ref))
        sizes.append(float(min(f.box[2], f.box[3])))
        if best_i < 0 or vals[-1] >= max(vals[:-1] or [-1.0]):
            best_i = i
    best = max(vals) if vals else 0.0
    avg = float(sum(vals) / len(vals)) if vals else 0.0
    min_face = min(sizes) if sizes else 0.0
    biggest = max(faces, key=lambda f: f.area)
    focus = focus if focus is not None else biggest
    face_dicts = []
    for f in faces:
        lm = _landmark_array(f.landmark)
        face_dicts.append({"box": list(map(float, f.box)),
                           "score": float(getattr(f, "score", 0.0)),
                           "landmark": lm.tolist() if lm is not None else []})
    occ = occlusion.analyze_frame(image, face_dicts)
    focus_lm = _landmark_array(focus.landmark)
    expr = (quality_expression.metrics(image, focus.box, focus_lm) if focus_lm is not None
            else {"valid": False})
    edge = {"blended_ratio": 0.0, "edge_stop": 0.0}
    edge_box = biggest.box
    if before is not None and before.shape == image.shape:
        # 多张脸时逐脸比较改动量，取改动最大的那张做边缘诊断：
        # 只检查“最大脸”会漏掉其它人脸上的硬贴/生硬边界。
        best_score = -1.0
        for cand in faces:
            one = _blend_edge(before, image, cand.box)
            score = float(one.get("blended_ratio", 0.0)) * 2.0 \
                + float(one.get("edge_stop", 0.0))
            if score > best_score:
                best_score = score
                edge = one
                edge_box = cand.box
    seam = _seam(image, edge_box)
    verdict = "pass"
    reasons = []
    defect = ""
    # 身份只看 ArcFace 余弦会误伤侧脸/遮挡；先汇总多因子证据，再由“强证据”决定返工。
    best_face = faces[best_i] if 0 <= best_i < len(faces) else biggest
    best_occ = 0.0
    by_face = occ.get("by_face") or []
    if 0 <= best_i < len(by_face):
        best_occ = float(by_face[best_i].get("score") or 0.0)
    ident = identity.assess_identity(
        best, best_face.box, _landmark_array(best_face.landmark),
        threshold=threshold, occlusion=best_occ,
        face_size=float(min(best_face.box[2], best_face.box[3])))
    if ident.verdict == "suspect_loss":
        reasons.append("疑似身份丢失：" + "；".join(ident.reasons))
        if ident.strong:
            verdict = "retry"
            defect = "identity"
    face_sharp_vals = [quality_assessment.region_laplacian_var(image, f.box, "face")
                       for f in faces]
    face_sharp = float(sum(face_sharp_vals) / len(face_sharp_vals)) if face_sharp_vals else 0.0
    bg_sharp = float(quality_assessment.region_laplacian_var(image, biggest.box, "background"))
    use_face_sharp = bool(settings.get("quality_face_sharpness_enabled", True))
    sharp_min = float(settings.get("quality_face_sharpness_min", 25.0) or 25.0)
    soft_sharp = face_sharp if use_face_sharp else sharp
    if soft_sharp < sharp_min:
        verdict = "retry"
        defect = defect or "sharpness"
        reasons.append(f"人脸区域偏软（人脸清晰度 {soft_sharp:.1f} < {sharp_min:.0f}，"
                       f"整帧/背景清晰度 {sharp:.1f} 不代表人脸细节），建议适度画质修复")
    if (before is not None and edge["blended_ratio"] > 0.90 and edge["edge_stop"] > 0.45) \
            or seam["color_step"] > 0.16:
        if verdict == "pass":
            verdict = "retry"
        defect = defect or "seam"
        reasons.append(f"人脸边缘可能偏生硬（改动覆盖 {edge['blended_ratio']:.0%}，"
                       f"边缘突变 {edge['edge_stop']:.2f}，内外亮度差 {seam['color_step']:.2f}）")
    if occ["ratio"] >= 0.30:
        verdict = "retry"
        defect = defect or "occlusion"
        types = "、".join(occ["types"]) or "疑似遮挡"
        reasons.append(f"人脸遮挡面积 {occ['ratio']:.0%}（{types}）")
    if min_face < 48:
        reasons.append("有偏小的人脸，细节会不足")
    color_info = quality_assessment.color_consistency(image, biggest.box)
    report_metrics = {
        "faces": len(faces), "identity": best, "threshold": threshold,
        "pose_score": ident.pose_score,
        "pose": {"yaw": ident.yaw, "pitch": ident.pitch,
                 "roll": ident.roll_deg, "pose_score": ident.pose_score},
        "occlusion_ratio": occ["ratio"], "occlusion_types": occ["types"],
        "expression_valid": bool(expr.get("valid")),
        "face_size": float(min(biggest.box[2], biggest.box[3])),
        "sharpness": sharp, "face_sharpness": round(face_sharp, 1),
        "background_sharpness": round(bg_sharp, 1), "color_step": seam["color_step"],
        "color_delta_e": color_info.get("delta_e") if color_info.get("available") else None,
        "seam_index": seam["seam_index"], "edge_stop": edge["edge_stop"],
        "blended_ratio": edge["blended_ratio"],
    }
    qreport = quality_assessment.assess_final(report_metrics)
    return {"identity_best": round(best, 3), "identity_avg": round(avg, 3),
            "sharpness": round(sharp, 1), "face_sharpness": round(face_sharp, 1),
            "background_sharpness": round(bg_sharp, 1),
            "sharpness_soft_used": round(soft_sharp, 1), "faces": len(faces),
            "min_face": round(min_face, 1), "verdict": verdict,
            "defect": defect, "reason": "；".join(reasons) or "质量达标",
            "identity_verdict": ident.verdict,
            "identity_evidence": ident.as_dict(),
            "seam_index": seam["seam_index"], "color_step": seam["color_step"],
            "blended_ratio": edge["blended_ratio"], "edge_stop": edge["edge_stop"],
            "occlusion_ratio": occ["ratio"], "occlusion_types": occ["types"],
            "occlusion_boxes": occ["boxes"], "expression": expr,
            "color_delta_e": color_info.get("delta_e", 0.0),
            "color_score": color_info.get("score", 1.0),
            "quality_report": qreport,
            "quality_overall": qreport["overall"],
            "quality_grade": qreport["grade"],
            "quality_scores": qreport["scores"],
            "suggestions": qreport["suggestions"],
            "focus_box": [float(v) for v in focus.box],
            "threshold": threshold}


def _iou(a, b) -> float:
    ax, ay, aw, ah = [float(v) for v in a[:4]]
    bx, by, bw, bh = [float(v) for v in b[:4]]
    x0, y0 = max(ax, bx), max(ay, by)
    x1, y1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    return inter / max(1.0, aw * ah + bw * bh - inter)


def _track_face(faces: list, prev_box):
    """在相邻抽样帧里跟住同一张脸，避免“谁最大就换谁”把两个人的表情拿来比。"""
    if not faces:
        return None
    if prev_box is None:
        return max(faces, key=lambda f: f.area)
    best_iou = max(faces, key=lambda f: _iou(f.box, prev_box))
    if _iou(best_iou.box, prev_box) >= 0.25:
        return best_iou
    # 快速平移/缩放时 IoU 可能掉下去，退化为“离上一帧中心最近且不太远”
    px, py, pw, ph = [float(v) for v in prev_box[:4]]
    limit = max(pw, ph) * 0.9
    near = [f for f in faces
            if np.hypot((f.box[0] + f.box[2] / 2) - (px + pw / 2),
                        (f.box[1] + f.box[3] / 2) - (py + ph / 2)) <= limit]
    return max(near, key=lambda f: _iou(f.box, prev_box)) if near else max(faces, key=lambda f: f.area)


def evaluate_sequence(frames: Iterable[np.ndarray], source_path: str, source_box=None,
                      threshold: float = 0.45, model_version: str | None = None,
                      track_box=None) -> dict:
    """视频时序质评：逐帧评估 + 身份稳定性/闪烁指标。

    ``frames`` 既可以是列表也可以是生成器：坏分片动辄几百帧 1080p（≈1.8GB），
    调用方按需逐帧产出即可——这里只做一遍流式遍历，不再要求整段驻留内存。

    - identity_min 用最差帧把关，避免“抽到最好的一帧就宣布通过”；
    - identity_std 反映身份在帧间的漂移；
    - flicker 是相邻帧人脸区域的平均灰度差（0~255），越大越像“闪”。

    P7A-TAIL-001：``track_box`` 是**可选**跟踪种子（默认 None，行为与既往完全一致）。
    复核"从视频中段截一段"重新评估时，若不传种子，``_track_face`` 会用本段第一帧
    里面积最大的脸起步，可能锁到另一个人；传首轮锚点帧的 ``focus_box`` 就能跟住同一张脸。
    """
    _use_version("arcface", model_version)
    import cv2
    stream = iter(frames)
    first = next(stream, None)
    if first is None:
        return {"verdict": "retry", "reason": "没有可用帧", "frames_checked": 0}
    e = engine()
    src_face = e.prepare_source(source_path, source_box)
    ref = _source_ref(e, src_face) if src_face is not None else None
    per = []
    crops = []
    focus_boxes: list = []
    prev_expr = None
    expr_changes = []
    track_box = list(track_box)[:4] if track_box is not None else None
    for f in chain((first,), stream):
        faces = e.detect(f)
        focus = _track_face(faces, track_box)
        q = _evaluate(f, source_path, source_box, threshold, face=src_face, ref=ref,
                      faces=faces, focus=focus)
        expr = q.get("expression") or {"valid": False}
        cmp = {"parts": {}}
        if prev_expr is not None:
            cmp = quality_expression.compare(prev_expr, expr)
            q["expression_change"] = cmp["change"]
            q["expression_consistency"] = cmp["consistency"]
            expr_changes.append(cmp["change"])
        else:
            q["expression_change"] = 0.0
            q["expression_consistency"] = 1.0
        q["expression_parts"] = cmp["parts"] if prev_expr is not None else {}
        prev_expr = expr
        per.append(q)
        focus_boxes.append([float(v) for v in (q.get("focus_box") or [])] or None)
        if focus is not None:
            track_box = list(q.get("focus_box") or focus.box)
            x, y, w, h = [int(round(v)) for v in track_box]
            x, y = max(0, x), max(0, y)
            crop = f[y:y + h, x:x + w]
            if crop.size:
                crops.append(cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (64, 64)))
    ids = [p["identity_best"] for p in per]
    sharp = [p["sharpness"] for p in per]
    worst = min(per, key=lambda p: p["identity_best"])
    flicker = 0.0
    if len(crops) > 1:
        diffs = [float(np.mean(np.abs(crops[i].astype(np.float32) - crops[i - 1].astype(np.float32))))
                 for i in range(1, len(crops))]
        flicker = float(np.mean(diffs))
    identity_std = float(np.std(ids)) if len(ids) > 1 else 0.0
    occ_ratios = [float(p.get("occlusion_ratio") or 0.0) for p in per]
    occ_bad = [i for i, r in enumerate(occ_ratios) if r >= 0.30]
    occ_types = sorted({t for p in per for t in (p.get("occlusion_types") or [])})
    expr_consistency = (round(1.0 - float(np.mean(expr_changes)), 3)
                        if expr_changes else 1.0)
    expr_worst = round(max(expr_changes), 3) if expr_changes else 0.0
    expr_worst_idx = (int(np.argmax(expr_changes)) + 1) if expr_changes else 0
    expr_jump = [i + 1 for i, c in enumerate(expr_changes) if c >= 0.45]
    verdict = "pass" if all(p["verdict"] == "pass" for p in per) else "retry"
    reasons = list(dict.fromkeys(p["reason"] for p in per if p["verdict"] != "pass"))
    if flicker > 28:
        verdict = "retry"
        reasons.append(f"帧间闪烁偏高（{flicker:.1f}/255）")
    if identity_std > 0.10:
        reasons.append(f"身份在帧间有漂移（标准差 {identity_std:.3f}）")
    if occ_bad:
        verdict = "retry"
        reasons.append(f"{len(occ_bad)} 个样帧遮挡面积超过 30%"
                       + (f"（{'、'.join(occ_types)}）" if occ_types else ""))
    if expr_worst >= 0.55:
        verdict = "retry"
        reasons.append(f"样帧表情突变（变化 {expr_worst:.2f}）")
    defect = "occlusion" if occ_bad else ("expression" if expr_worst >= 0.55 else
                                          worst.get("defect") or ("flicker" if flicker > 28 else ""))
    per_frame = [{"identity": round(float(p["identity_best"]), 3),
                  "verdict": p["verdict"], "defect": p.get("defect") or "",
                  "reason": p.get("reason") or "",
                  "sharpness": round(float(p["sharpness"]), 1),
                  "seam_index": p.get("seam_index", 0.0),
                  "color_step": p.get("color_step", 0.0),
                  "blended_ratio": p.get("blended_ratio", 0.0),
                  "occlusion_ratio": round(float(p.get("occlusion_ratio") or 0.0), 3),
                  "occlusion_types": p.get("occlusion_types") or [],
                  "occlusion_boxes": p.get("occlusion_boxes") or [],
                  "expression_change": round(float(p.get("expression_change") or 0.0), 3)}
                 for p in per]
    seq_metrics = {
        "faces": len(per), "identity": float(np.mean(ids)), "threshold": threshold,
        "pose_score": float(np.mean([
            float((p.get("identity_evidence") or {}).get("pose_score", 0.0))
            for p in per])),
        "occlusion_ratio": round(max(occ_ratios), 3),
        "sharpness": float(np.mean(sharp)),
        "color_step": float(np.mean([float(p.get("color_step") or 0.0) for p in per])),
        "edge_stop": float(max([float(p.get("edge_stop") or 0.0) for p in per])),
        "blended_ratio": float(max([float(p.get("blended_ratio") or 0.0) for p in per])),
        "expression_valid": all(bool((p.get("expression") or {}).get("valid", False))
                                for p in per),
        "face_size": float(min(
            [min(float((p.get("focus_box") or [0, 0, 100, 100])[2]),
                 float((p.get("focus_box") or [0, 0, 100, 100])[3]))
             for p in per] or [0.0])),
        "flicker": flicker,
        "identity_std": identity_std,
        "is_sequence": True,
    }
    seq_report = quality_assessment.assess_final(seq_metrics)
    return {"identity_best": round(max(ids), 3), "identity_min": round(min(ids), 3),
            "identity_avg": round(float(np.mean(ids)), 3),
            "quality_report": seq_report,
            "quality_overall": seq_report["overall"],
            "quality_grade": seq_report["grade"],
            "quality_scores": seq_report["scores"],
            "identity_std": round(identity_std, 3),
            "sharpness": round(float(np.mean(sharp)), 1),
            "flicker": round(flicker, 2), "frames_checked": len(per),
            "per_frame": per_frame, "worst_index": int(np.argmin(ids)),
            "focus_boxes": focus_boxes,
            "seam_index": max(p.get("seam_index", 0.0) for p in per),
            "occlusion_ratio": round(max(occ_ratios), 3),
            "occlusion_types": occ_types, "occlusion_frames": occ_bad,
            "expression_consistency": expr_consistency,
            "expression_worst_change": expr_worst,
            "expression_worst_index": expr_worst_idx,
            "expression_jump_frames": expr_jump,
            "verdict": verdict, "defect": defect,
            "reason": "；".join(reasons) or "逐帧质量达标", "threshold": threshold}


# --------------------------------------------------------------------------
# 注册
# --------------------------------------------------------------------------
_REGISTRY: dict[str, Engine] = {}


def register(e: Engine) -> Engine:
    _REGISTRY[e.spec.id] = e
    return e


register(FuncEngine(
    EngineSpec("detect_faces", "人脸定位", "detect", "OpenCV YuNet（自研集成）",
               "Apache-2.0", "找出画面里的人脸和五个关键点", ["画面"], ["人脸框", "关键点"], "很快",
               version="YuNet 2023mar", model_key="yunet", hot_swap=True,
               hardware="cpu+gpu", memory_mb=200, timeout_s=30.0, cancellable=False,
               recoverable=True),
    _detect, _detect_ready))
register(FuncEngine(
    EngineSpec("embed_identity", "人脸特征", "embed", "InsightFace ArcFace w600k_r50（模型非商业）",
               "代码 MIT / 模型仅限研究", "提取身份特征，并判断照片是否适合当来源脸",
               ["画面"], ["512 维特征", "清晰度", "可用性建议"], "快",
               model_key="arcface", hot_swap=True,
               hardware="cpu+gpu", memory_mb=700, timeout_s=30.0, cancellable=False,
               recoverable=True),
    _embed, _embed_ready))

register(FuncEngine(
    EngineSpec("swap_faces", "人脸合成", "swap", "FaceFusion inswapper_128（模型非商业）",
               "AGPL-3.0 / 模型仅限研究", "把来源脸替换到目标人脸",
               ["画面或帧列表", "来源照片", "目标人脸框", "可选帧下标"], ["换脸后的画面", "换了几个"], "CPU 上约 1 秒/脸",
               version="inswapper_128 + emap", model_key="inswapper", hot_swap=True,
               hardware="cpu+gpu", memory_mb=900, timeout_s=0.0, cancellable=True,
               recoverable=True),
    _swap, _swap_ready))

register(FuncEngine(
    EngineSpec("restore_faces", "人脸修复", "restore", "GFPGAN 1.4（TencentARC）+ 可选 NAFNet 降噪",
               "Apache-2.0 / MIT（NAFNet）", "把换脸后面部补清晰", ["画面"], ["更清晰的画面"], "CPU 上约 2 秒/脸",
               version="GFPGAN 1.4 ONNX · NAFNet SIDD-w32（可选）",
               fallback="NAFNet 缺失/失败时不降噪（保留原图）；GFPGAN 失败时单脸降级为 USM 锐化，并在结果里标注",
               model_key="gfpgan", hot_swap=True,
               hardware="cpu+gpu", memory_mb=1100, timeout_s=0.0, cancellable=True,
               recoverable=True),
    _restore, _restore_ready))

register(FuncEngine(
    EngineSpec("blend_fusion", "画面融合", "blend", "自研颜色/光照匹配 + 羽化",
               "本项目自有实现", "让换上去的脸和原画面肤色、亮度一致",
               ["换脸前的画面或帧列表", "换脸后的画面", "人脸框", "可选帧下标"], ["融合后的画面"], "很快",
               hardware="cpu", memory_mb=120, timeout_s=10.0, cancellable=False,
               recoverable=True),
    _blend))


def _background_ready() -> tuple[bool, str]:
    try:
        tiers = sam2_segmenter.status().get("tiers") or []
        label = " → ".join(str(t) for t in tiers)
    except Exception:
        label = "GrabCut"
    return True, f"背景处理就绪（人像分割：{label}，缺模型时逐级回退，不需要额外模型即可用）"


register(FuncEngine(
    EngineSpec("replace_background", "背景替换", "background",
               "MODNet / SAM 2 / GrabCut 分层人像分割 + 背景合成",
               "本项目自有实现",
               "按需求更换背景：模糊虚化 / 纯色 / 渐变棚拍，只改人像以外的区域",
               ["画面", "模式", "颜色", "强度"], ["换好背景的画面", "处理说明"], "较快",
               version="bg-1.1",
               fallback="人像分割失败时逐级回退 GrabCut / 头肩椭圆近似，并在结果里标注",
               hardware="cpu", memory_mb=300, timeout_s=60.0, cancellable=False,
               recoverable=True),
    _background, _background_ready))

register(FuncEngine(
    EngineSpec("track_faces", "视频追踪", "track", "自研 IoU/中心距关联",
               "本项目自有实现", "把跨帧的同一张脸串成同一个人",
               ["逐帧人脸框"], ["人物轨迹", "人数"], "很快",
               hardware="cpu", memory_mb=30, timeout_s=10.0, cancellable=False,
               recoverable=True),
    _track))

register(FuncEngine(
    EngineSpec("evaluate_quality", "质量评估", "evaluate", "自研：ArcFace 相似度 + 清晰度",
               "本项目自有实现", "判断换脸结果是否达标，不合格建议返工",
               ["换脸后的画面", "来源照片"], ["相似度", "清晰度", "结论"], "快",
               model_key="arcface", hot_swap=True,
               hardware="cpu+gpu", memory_mb=600, timeout_s=30.0, cancellable=False,
               recoverable=True),
    _evaluate, _evaluate_ready))


def register_external_plugins(path=None) -> list[str]:
    """按配置注册外部插件；不修改核心代码，也不会覆盖同名内置插件。

    配置不存在/为空时返回空列表，内置插件照常工作。
    """
    added = []
    for e in load_external_plugins(path):
        if not e.spec.id or e.spec.id in _REGISTRY:
            continue
        register(e)
        added.append(e.spec.id)
    return added


# 启动时尝试加载 Models/external/plugins.json；默认没有启用的外部插件。
EXTERNAL_ENGINES = register_external_plugins()


def all_engines() -> list[Engine]:
    return list(_REGISTRY.values())


def get(engine_id: str) -> Engine:
    if engine_id not in _REGISTRY:
        raise KeyError(f"未知引擎：{engine_id}")
    return _REGISTRY[engine_id]


def describe_all() -> list[dict]:
    return [e.describe() for e in all_engines()]


def health_report() -> list[dict]:
    """插件健康卡：可用性、版本、许可、失败备选，供界面/报告展示。"""
    cards = []
    for e in all_engines():
        d = e.describe()
        cards.append({"id": d["id"], "name": d["name"], "version": d["version"],
                      "license": d["license"], "license_status": d.get("license_status", ""),
                      "license_detail": d.get("license_detail", ""),
                      "commercial_allowed": bool(d.get("commercial_allowed")),
                      "blocked": bool(d.get("blocked")),
                      "block_reason": d.get("block_reason", ""),
                      "available": d["available"],
                      "reason": d["reason"], "fallback": d["fallback"],
                      "cost": d["cost"], "model_key": d.get("model_key", ""),
                      "model_version": d.get("model_version", ""),
                      "sha256": d.get("sha256", ""),
                      "hot_swap": bool(d.get("hot_swap")),
                      "model_versions": d.get("model_versions", [])})
    return cards


def catalog_text() -> str:
    """给 AI 提示词用的能力清单，只写调度需要的信息。"""
    lines = []
    for e in all_engines():
        d = e.describe()
        mark = "" if d["available"] else f"（当前不可用：{d['reason']}）"
        lines.append(f"- {d['id']}｜{d['name']}｜能力={d['capability']}｜"
                     f"说明={d['desc']}｜开销={d['cost']}｜输入={','.join(d['inputs'])}"
                     f"｜输出={','.join(d['outputs'])}{mark}")
    return "\n".join(lines)


