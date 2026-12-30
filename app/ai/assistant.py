"""任务编排：素材分析 → AI 计划 → 插件执行 → 质量门禁 → 自动返工 → 报告。

图片与视频共用同一套计划结构；视频额外的追踪发生在“素材分析”阶段，
执行阶段只负责逐帧合成、修复与融合。
"""
from __future__ import annotations

import json
import os
import ctypes
import sys
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from ..core import (audio, models, motion_blur, occlusion, quality_assessment,
                    resources, sam2_segmenter, scheduler, upscaler, video_write)
from ..core.atomic import replace_with_retry
from ..core.faces import TrackedDetector
from ..core.media import file_fingerprint
from ..core.paths import MODELS_DIR
from ..core.settings import settings
from ..core.swap import SwapEngine
from ..pipeline import Ledger
from ..pipeline import ledger as ledger_mod
from ..engines import registry
from . import diagnose, llama_cpp_client as ollama_client, planner, policy, replanner
from .planner import MaterialFacts, Plan, PlanStep
from ..core.error_log import note_swallowed
from ..core.material_analyzer import MaterialAnalyzer, analyze_material, MaterialAnalysis
from ..core.processing_planner import ProcessingPlanner, plan_processing, ProcessingPlan
from ..core.model_capability import (
    ModelCapabilityRegistry, DeviceProfile, get_model_registry,
)

# 全局调度器实例（懒加载）
_scheduler_planner: ProcessingPlanner | None = None
_model_registry: ModelCapabilityRegistry | None = None


def _get_planner() -> ProcessingPlanner:
    global _scheduler_planner
    if _scheduler_planner is None:
        _scheduler_planner = ProcessingPlanner()
    return _scheduler_planner


def _get_model_registry() -> ModelCapabilityRegistry:
    global _model_registry
    if _model_registry is None:
        _model_registry = get_model_registry()
    return _model_registry

Progress = Callable[[int, str], None]
SEGMENT_FRAMES = 200   # 每 200 帧（25fps 约 8 秒）落一个分片，断点最坏丢一个分片
MICRO_SEGMENT_FRAMES = 20  # 微片上限：只重跑问题帧附近 10–20 帧，不整片重跑
RETRY_DIAG_SPAN = 5        # P7-A/R-3：返工前连续帧复核窗口（锚点 ±5 帧，共 11 帧）
RETRY_DIAG_MIN_RUN = 2     # P7-A/R-3：窗口内连续 ≥2 帧异常才算"真实异常"
SAMPLE_MIN = 3             # P7-A/D-3：抽样下限（短片）
SAMPLE_MAX = 12            # P7-A/D-3：抽样上限（原先 150 帧只抽 3 帧）


class Cancelled(RuntimeError):
    """用户请求安全取消；由进度回调抛出，外层不再重规划。"""



def _segment_frames_for(meta: dict, want: int = SEGMENT_FRAMES) -> int:
    """自适应分片：小片省内存/续跑粒度，大片少文件；显式传入的数值优先。"""
    if int(want or 0) != SEGMENT_FRAMES:
        return max(1, int(want))
    h = int(meta.get("height") or 0)
    if h >= 2160:      # 4K 单片体积大，缩短到约 100 帧
        return 100
    if h <= 720:       # 720p 及以下放宽到 300 帧，减少拼接文件
        return 300
    return SEGMENT_FRAMES


def _noop(pct: int, msg: str) -> None:
    pass


# --------------------------------------------------------------------------
# 素材分析
# --------------------------------------------------------------------------
def analyze_source(path: str) -> dict:
    """来源照片是否适合当“来源脸”：返回特征、清晰度、可用性建议。"""
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError(f"来源照片读不出来：{path}")
    res = registry.get("embed_identity").run(image=img)
    res.pop("embedding", None)
    return res


def _video_meta(path: str) -> dict:
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise RuntimeError(f"视频打不开：{path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    cap.release()
    return {"fps": fps, "frames": total, "width": w, "height": h,
            "duration": total / fps if fps else 0.0}


def analyze_video(path: str, samples: int = 6, progress: Progress = _noop) -> dict:
    """抽样 + 事件帧：人脸统计、清晰度、遮挡、全局/主体运动模糊与人物轨迹。"""
    meta = _video_meta(path)
    total = max(1, meta["frames"])
    samples = max(3, min(12, int(samples)))
    base_idxs = sorted({min(total - 1, int(total * (i + 0.5) / samples))
                        for i in range(samples)})
    cap = cv2.VideoCapture(path)
    records: list[dict] = []

    def probe(idx: int, label: str) -> None:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok:
            return
        cap.set(cv2.CAP_PROP_POS_FRAMES, min(total - 1, idx + 1))
        ok2, frame2 = cap.read()
        nxt = frame2 if ok2 and frame2 is not None and frame2.shape == frame.shape else None
        try:
            # 1080p 素材分析不需要原分辨率检测：960px 短边足够锁 5 张脸，
            # 检测坐标会按比例映射回原图，避免 6 帧分析卡在 5 秒外。
            det = registry.get("detect_faces").run(image=frame, max_side=960)
        except Exception:
            det = {"faces": [], "count": 0}
        faces = det.get("faces") or []
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        flow = motion_blur.flow_consistency(frame, nxt) if nxt is not None else 0.0
        occ = occlusion.analyze_frame(frame, faces)
        min_face, blur_faces, side, roll = 1e9, 0, 0, 0
        for f in faces:
            lm = np.array(f.get("landmark") or [], dtype=np.float32)
            box = f["box"]
            min_face = min(min_face, min(box[2], box[3]))
            if lm.shape != (5, 2) or min(box[2], box[3]) < 24:
                continue
            if abs(float(lm[0][0] - lm[1][0])) / max(1.0, box[2]) < 0.30:
                side += 1
            if abs(float(lm[0][1] - lm[1][1])) / max(1.0, box[2]) > 0.10:
                roll += 1
            x, y, w, h = [int(round(v)) for v in box]
            crop = frame[max(0, y):y + h, max(0, x):x + w]
            if crop.size and float(cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY),
                                                 cv2.CV_64F).var()) < 20:
                blur_faces += 1
        mb = {"type": "none", "reason": "无脸", "score": 0.0, "flow": round(flow, 3)}
        if faces:
            big = max(faces, key=lambda f: float(f["box"][2]) * float(f["box"][3]))
            mb = motion_blur.classify(frame, nxt, big["box"], flow=flow)
        motion = 0.0
        if nxt is not None:
            small = cv2.resize(gray, (160, 90))
            small2 = cv2.resize(cv2.cvtColor(nxt, cv2.COLOR_BGR2GRAY), (160, 90))
            motion = float(np.mean(np.abs(small.astype(np.float32)
                                          - small2.astype(np.float32))))
        records.append({
            "idx": idx, "faces": faces, "count": len(faces),
            "min_face": 0.0 if min_face > 1e8 else float(min_face),
            "sharpness": float(cv2.Laplacian(gray, cv2.CV_64F).var()),
            "motion": motion, "side": side, "roll": roll, "blur_faces": blur_faces,
            "occ": float(occ["score"]), "occ_types": list(occ["types"]),
            "mb": mb["type"], "mb_reason": mb.get("reason", ""),
            "mb_score": float(mb.get("score") or 0.0),
            "flow": float(mb.get("flow") or 0.0), "label": label,
        })
        progress(min(20, 5 + 15 * (len(records) / max(1, samples))),
                 f"分析视频画面 {label}")

    for i, idx in enumerate(base_idxs):
        probe(idx, f"{i + 1}/{len(base_idxs)}")

    # 事件触发：遮挡骤增或模糊类型变化时，在样帧前后补 1 帧细看，最多 12 帧
    max_frames = max(12, samples)
    extra: list[int] = []
    gap = max(1, total // max(1, samples * 4))
    prev = None
    for r in records:
        add = r["occ"] >= 0.5 or r["mb"] != "none"
        if prev is not None:
            add = add or (r["occ"] >= 0.40 and r["occ"] - prev["occ"] >= 0.20)
            add = add or (r["mb"] != "none" and r["mb"] != prev["mb"])
        if add:
            extra += [r["idx"] - gap, r["idx"] + gap]
        prev = r
    seen = {r["idx"] for r in records}
    for i, idx in enumerate(sorted(set(extra))):
        if len(records) >= max_frames:
            break
        if 0 <= idx < total and idx not in seen:
            probe(idx, f"事件帧 {i + 1}")
            seen.add(idx)
    cap.release()
    records.sort(key=lambda r: r["idx"])

    faces_per_frame = [r["faces"] for r in records]
    track = (registry.get("track_faces").run(faces_per_frame=faces_per_frame)
             if faces_per_frame else {"count": 0})
    tracks = [{"id": p.get("id"),
               "from_frame": records[int(p.get("from", 0))]["idx"] if records else 0,
               "to_frame": records[min(len(records) - 1, int(p.get("to", 0)))]["idx"]
               if records else 0,
               "samples": int(p.get("frames", 0))}
              for p in (track.get("people") or [])][:10]
    analyzed = max(1, len(records))
    total_faces = sum(r["count"] for r in records) or 1
    min_face = min((r["min_face"] for r in records if r["min_face"]), default=0.0)
    ratio = (float(min_face) / max(1, min(meta["width"], meta["height"]))
             if min_face else 0.0)
    side_ratio = sum(r["side"] for r in records) / total_faces
    blur_ratio = sum(r["blur_faces"] for r in records) / total_faces
    face_cover = sum(1 for r in records if r["count"] > 0) / analyzed
    occ_frames = [r["idx"] for r in records if r["occ"] >= 0.45]
    occ_types = sorted({t for r in records for t in r["occ_types"]})
    mb_kinds = {r["mb"] for r in records if r["mb"] != "none"}
    if "mixed" in mb_kinds or ("global" in mb_kinds and "subject" in mb_kinds):
        mb_type = "mixed"
    elif "global" in mb_kinds:
        mb_type = "global"
    elif "subject" in mb_kinds:
        mb_type = "subject"
    else:
        mb_type = "none"
    blur_frames = [r["idx"] for r in records if r["mb"] != "none"]
    notes = []
    motion_mean = float(np.mean([r["motion"] for r in records])) if records else 0.0
    if motion_mean > 20:
        notes.append("画面运动较大，换脸边缘可能抖动")
    if side_ratio > 0.35:
        notes.append(f"侧脸样帧较多（{side_ratio:.0%}），换脸效果可能打折")
    if blur_ratio > 0.3:
        notes.append(f"人脸偏糊的样帧较多（{blur_ratio:.0%}），建议开修复或换更清晰素材")
    if sum(r["roll"] for r in records) / total_faces > 0.3:
        notes.append("人脸倾斜样帧较多，融合边缘需重点检查")
    if face_cover < 0.5:
        notes.append(f"仅 {face_cover:.0%} 的样帧检到人脸，可能有遮挡或转身")
    if len(occ_frames) / analyzed >= 0.2:
        notes.append(f"约 {len(occ_frames) / analyzed:.0%} 样帧疑似遮挡"
                     + (f"（{'、'.join(occ_types)}）" if occ_types else ""))
    if mb_type != "none":
        cn = {"global": "相机抖动/整体失焦", "subject": "主体运动模糊",
              "mixed": "全局与主体运动模糊叠加"}.get(mb_type, mb_type)
        notes.append(f"检测到{cn}（{len(blur_frames)} 个样帧）")
    return {"faces": int(round(sum(r["count"] for r in records) / analyzed)),
            "people": track.get("count", 0),
            "min_face": float(min_face),
            "sharpness": float(np.mean([r["sharpness"] for r in records])) if records else 0.0,
            "motion": motion_mean,
            "face_ratio": round(ratio, 4),
            "face_frames": sum(1 for r in records if r["count"] > 0),
            "side_ratio": round(side_ratio, 3),
            "blur_ratio": round(blur_ratio, 3),
            "occlusion_ratio": round(len(occ_frames) / analyzed, 3),
            "occlusion_types": occ_types,
            "occluded_frames": occ_frames,
            "motion_blur_type": mb_type,
            "blur_frames": blur_frames,
            "analyzed_frames": analyzed,
            "notes": notes,
            "tracks": tracks,
            "samples": len(records)}


# 素材分析结果缓存：供 _prepare_schedule / _prepare_video_schedule 复用
_material_analysis_cache: dict[str, MaterialAnalysis] = {}


def _get_cached_material_analysis(path: str) -> MaterialAnalysis | None:
    fp = file_fingerprint(path)
    return _material_analysis_cache.get(fp) if fp else None


def _cache_material_analysis(path: str, analysis: MaterialAnalysis) -> None:
    fp = file_fingerprint(path)
    if fp:
        _material_analysis_cache[fp] = analysis


def analyze_target(path: str, source_path: str, progress: Progress = _noop) -> MaterialFacts:
    """目标素材分析：视频走抽样，图片直接检测。

    v7.0 增强：同时运行 MaterialAnalyzer 进行统一内容分析，
    结果缓存供后续智能调度使用。
    """
    size_mb = round(os.path.getsize(path) / 1048576, 2)
    src = analyze_source(source_path)
    if path.lower().endswith((".mp4", ".mov", ".mkv", ".avi", ".webm")):
        meta = _video_meta(path)
        stats = analyze_video(path, progress=progress)
        # v7.0：MaterialAnalyzer 统一内容分析（视频镜头级）
        try:
            ma = analyze_material(path, samples=6, progress=progress)
            _cache_material_analysis(path, ma)
        except Exception as exc:
            note_swallowed("assistant:analyze_target:material_analyzer_video", exc)
            ma = None
        return MaterialFacts(kind="video", width=meta["width"], height=meta["height"],
                             duration=meta["duration"], fps=meta["fps"],
                             faces=stats["faces"], people=stats["people"],
                             source_suitable=src["suitable"], source_tips=src["tips"],
                             sharpness=stats["sharpness"], min_face=stats["min_face"],
                             motion=stats["motion"], face_ratio=stats["face_ratio"],
                             face_frames=stats["face_frames"],
                             side_ratio=stats["side_ratio"], blur_ratio=stats["blur_ratio"],
                             occlusion_ratio=stats["occlusion_ratio"],
                             occlusion_types=stats["occlusion_types"],
                             occluded_frames=stats.get("occluded_frames") or [],
                             motion_blur_type=stats["motion_blur_type"],
                             blur_frames=stats["blur_frames"],
                             target_notes=stats["notes"], tracks=stats["tracks"],
                             size_mb=size_mb,
                             # v7.0：MaterialAnalysis 扩展字段
                             expression_consistency=(
                                 ma.expression_consistency if ma else 1.0),
                             occlusion_report=(
                                 [{"index": s.index, "occlusion_ratio": s.occlusion_ratio,
                                   "side_ratio": s.side_ratio,
                                   "issues": s.issues}
                                  for s in (ma.shots or [])] if ma else []))
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError(f"目标图片读不出来：{path}")
    det = registry.get("detect_faces").run(image=img)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    min_face = min((min(f["box"][2], f["box"][3]) for f in det["faces"]), default=0.0)
    # v7.0：MaterialAnalyzer 统一内容分析（图片）
    try:
        ma = analyze_material(path)
        _cache_material_analysis(path, ma)
    except Exception as exc:
        note_swallowed("assistant:analyze_target:material_analyzer_image", exc)
        ma = None
    return MaterialFacts(kind="image", width=img.shape[1], height=img.shape[0],
                         faces=det["count"], people=det["count"],
                         source_suitable=src["suitable"], source_tips=src["tips"],
                         sharpness=sharp, min_face=float(min_face),
                         face_ratio=round(float(min_face) / max(1, min(img.shape[:2]), 0)
                         if min_face else 0.0, 4),
                         size_mb=size_mb,
                         # v7.0：MaterialAnalysis 扩展字段
                         expression_consistency=(
                             ma.expression_consistency if ma else 1.0),
                         occlusion_report=(
                             [{"index": 0, "occlusion_ratio": fa.occlusion_ratio,
                               "side_ratio": fa.pose_score,
                               "issues": fa.issues}
                              for fa in (ma.faces or [])] if ma else []))


# --------------------------------------------------------------------------
# 执行：控制层固定的流水线骨架（AI 只决定“用不用修复、融合参数、阈值”）
# --------------------------------------------------------------------------
def _prepare_face(engine: SwapEngine, source_path: str):
    face = engine.prepare_source(source_path)
    if face is None:
        raise RuntimeError("来源照片里没有可用的人脸")
    return face


def _step_params(plan: Plan, engine_id: str) -> dict:
    for st in plan.steps:
        if st.engine == engine_id:
            return dict(st.params)
    return {}


def _outer_blend_enabled() -> bool:
    """F1：是否启用冗余的外层通用二次融合（图片/视频两路共用同一语义）。

    引擎内部 `_paste_back` 已完成遮罩 + 羽化 + 光照 + 颗粒贴回；外层通用椭圆二次
    融合为冗余步骤，侧脸/框偏移时会把原目标脸二次回填、稀释身份。默认 True 保留
    旧行为；False 时跳过该外层融合，直接采用引擎内部合成结果。
    """
    return bool(settings.get("redundant_outer_blend_enabled", True))


_LAST_OUTER_BLEND_INFO: dict = {}


def _outer_blend(before, after, blend_p: dict | None = None,
                 feather: float | None = None, color: bool | None = None,
                 illum_strength: float | None = None,
                 faces: list | None = None):
    """F1 统一外层融合入口（图片主路径 / 图片返工 / 视频主路径 / 视频返工共用）。

    受 `redundant_outer_blend_enabled` 开关控制：
    - 开关 OFF：旁路外层二次融合，直接返回引擎内部结果 ``after``（纯旁路）；
    - 开关 ON：执行 `blend_fusion` 外层接缝融合（默认内部实心保护 + 侧脸姿态保护 +
      光照匹配强度透传；引擎内部融合结果本身保持不变）。

    返回 ``(合成图, 是否执行了外层融合)``；最近一次融合详情写入 `_LAST_OUTER_BLEND_INFO`。
    """
    global _LAST_OUTER_BLEND_INFO
    _LAST_OUTER_BLEND_INFO = {}
    if not _outer_blend_enabled():
        _LAST_OUTER_BLEND_INFO = {"blend_mode": "bypassed_by_f1_flag", "faces": 0}
        return after, False
    blend_p = dict(blend_p or {})
    use_feather = float(blend_p.get("feather", 0.22)) if feather is None else float(feather)
    use_color = bool(blend_p.get("color", True)) if color is None else bool(color)
    extra: dict = {
        "preserve_interior": bool(settings.get("blend_preserve_interior", True)),
        "pose_guard": bool(settings.get("blend_pose_guard_enabled", True)),
    }
    if illum_strength is not None and float(illum_strength) > 0.0:
        extra["illumination_strength"] = float(illum_strength)
    if faces is not None:
        extra["faces"] = faces
    res = registry.get("blend_fusion").run(
        before=before, after=after, box=None,
        color=use_color, feather=use_feather, **extra)
    _LAST_OUTER_BLEND_INFO = {
        "blend_mode": res.get("blend_mode") or "outer_blend",
        "blend_faces": int(res.get("faces") or 0),
        "blend_skipped": res.get("skipped_faces") or [],
        "outer_illumination": res.get("illumination") or {},
    }
    return res["image"], True


def _persist_process_trace(out_dir: str, stamp: str, trace_doc: dict) -> str:
    """把任务级 process_trace 原子写入 out_dir/trace_<stamp>.json。"""
    p = os.path.join(out_dir, f"trace_{stamp}.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(trace_doc, f, ensure_ascii=False, indent=2, default=str)
    replace_with_retry(tmp, p)
    return p


def _only_largest(swap_p: dict, plan: Plan, embs: dict | None = None) -> bool:
    """统一“只换最大脸”的判定，避免计划参数与执行层各说各话。

    - 指定了人物（embs 非空）时只能换匹配到的人脸，不能再被
      ``only_largest`` 收窄成画面最大的一张；
    - ``plan.swap_all=True``（界面“不勾选人物”的默认语义）必须换全部脸；
    - 只有计划明确收窄范围（``swap_all=False``）才允许只换最大脸。
    """
    if embs:
        return False
    if bool(plan.swap_all):
        return False
    return bool(swap_p.get("only_largest", True))


def _person_embeddings(eng: SwapEngine, thumbs: dict[int, str] | None) -> dict[int, np.ndarray]:
    """把人物缩略图变成身份向量；匹配失败的人物直接跳过，不阻塞整条任务。"""
    out: dict[int, np.ndarray] = {}
    for pid, path in (thumbs or {}).items():
        try:
            img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                continue
            faces = eng.detect(img)
            if not faces:
                continue
            f = max(faces, key=lambda x: x.area)
            crop, _ = eng._align(img, f.landmark, 112)
            if crop is None:
                continue
            out[int(pid)] = eng._embedding(crop)
        except Exception:
            continue
    return out


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if na <= 0 or nb <= 0:
        return -1.0
    return float(np.dot(a, b) / (na * nb))


def _iou(a, b) -> float:
    ax, ay, aw, ah = [float(v) for v in a]
    bx, by, bw, bh = [float(v) for v in b]
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _person_targets(eng: SwapEngine, frame: np.ndarray, embs: dict[int, np.ndarray],
                    threshold: float = 0.50, cache: dict | None = None,
                    faces: list | None = None) -> tuple[list[tuple], list]:
    """返回（属于选中人物的脸框, 本帧检测到的全部人脸）。

    人物圈选只换“同一人”，阈值取 identity.py 的同一条带（余弦 ≥0.5），
    比“换得像不像”的返工判定阈值更严，避免把长相相近的另一张脸一并换掉。

    人脸框和上一帧几乎没动（IoU≥0.82）时复用身份向量，避免每帧重复 ArcFace；
    调用方再把 faces 传给 swap，避免第二次 YuNet 全图检测。
    """
    faces = eng.detect(frame) if faces is None else faces
    boxes: list[tuple] = []
    fresh: list[tuple] = []
    prev_boxes = (cache or {}).get("boxes") or []
    prev_embs = (cache or {}).get("embs") or []
    for f in faces:
        emb = None
        for pb, pe in zip(prev_boxes, prev_embs):
            if _iou(f.box, pb) >= 0.82:
                emb = pe
                break
        if emb is None:
            crop, _ = eng._align(frame, f.landmark, 112)
            if crop is None:
                continue
            emb = eng._embedding(crop)
        fresh.append((tuple(float(v) for v in f.box), emb))
        if any(_cosine(emb, pe) >= threshold for pe in embs.values()):
            boxes.append(tuple(float(v) for v in f.box))
    if cache is not None:
        cache["boxes"] = [b for b, _ in fresh]
        cache["embs"] = [e for _, e in fresh]
    return boxes, faces


def _adapt_threshold(base: float, facts: MaterialFacts) -> tuple[float, str]:
    """素材本身模糊/人脸很小时，适度放宽身份阈值，避免“换得没错却被判返工”。"""
    ratio = facts.min_face / max(1, min(facts.width or 1, facts.height or 1))
    weak = []
    if facts.sharpness and facts.sharpness < 40:
        weak.append(f"清晰度 {facts.sharpness:.0f}<40")
    if facts.min_face and ratio < 0.045:
        weak.append(f"最小脸占比 {ratio:.1%}<4.5%")
    if not weak or base <= 0.38:
        return base, ""
    new = max(0.30, round(base - 0.07, 2))
    return new, ("素材" + "、".join(weak) + f"，阈值 {base:.2f}→{new:.2f}（报告按放宽后的阈值判定）")


def _peak_mb() -> float:
    """当前进程峰值工作集（MB）；拿不到时返回 0，不影响报告生成。

    v6.3.1：非 Windows 用 ``resource.getrusage`` 读取（Linux 单位 KB，macOS 字节），
    便于在 Linux 环境跑报告相关自测；Windows 仍走 psapi。
    """
    if os.name != "nt":
        try:
            import resource

            usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            if sys.platform == "darwin":
                return round(float(usage) / 1048576, 0)
            return round(float(usage) / 1024.0, 0)
        except Exception:
            return 0.0
    try:
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        fn = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        if fn(handle, ctypes.byref(pmc), pmc.cb):
            return round(pmc.PeakWorkingSetSize / 1048576, 0)
    except Exception:
        return 0.0
    return 0.0


def _artifact_dir(out_dir: str, stamp: str) -> str:
    path = os.path.join(out_dir, f"artifacts_{stamp}")
    os.makedirs(path, exist_ok=True)
    return path


def _save_image(path: str, img: np.ndarray, quality: int = 95) -> str:
    """统一走 core.media 的 Unicode 路径写入 + 写后校验，兼容 Windows 中文路径。

    写入失败会抛出带原因的 RuntimeError；不再只根据 cv2.imencode() 成功
    就认定文件写入成功。
    """
    from ..core.media import write_image_verified
    try:
        saved = write_image_verified(path, img, quality=quality)
    except Exception as exc:
        raise RuntimeError(f"图片写不出去：{path}（{exc}）") from exc
    return str(saved)


def _retry_action(q: dict) -> str:
    """按质评缺陷定位要重跑的那一步；返回空串表示不再返工。"""
    if q.get("verdict") == "pass":
        return ""
    defect = q.get("defect") or ""
    if defect == "sharpness":
        return "restore"
    if defect == "seam":
        return "blend"
    if defect == "identity":
        return "swap"
    return ""


def _codeformer_installed() -> bool:
    """当前是否有可用的 CodeFormer 修复模型（用于调度建议）。"""
    try:
        from ..core import model_specs

        spec = model_specs.active_restore_spec()
        if spec is not None and spec.family == "codeformer":
            return True
    except Exception as exc:
        note_swallowed('app/ai/assistant.py:480 _codeformer_installed', exc)
    try:
        from ..core.model_manager import manager as mm

        for v in mm.versions("gfpgan"):
            if "codeformer" in str(v.get("family") or "").lower() \
                    or "codeformer" in str(v.get("path") or "").lower():
                return True
    except Exception as exc:
        note_swallowed('app/ai/assistant.py:489 _codeformer_installed', exc)
    try:
        for p in MODELS_DIR.glob("*codeformer*"):
            if p.is_file() and p.stat().st_size > 1024 * 1024:
                return True
    except Exception as exc:
        note_swallowed('app/ai/assistant.py:495 _codeformer_installed', exc)
    return False


def _restore_version_for(model_name: str) -> str | None:
    """v6.2.1：按调度器建议找到修复模型版本（codeformer / gfpgan）。

    当前 active 版本已经匹配时返回 None（不需要覆盖）；没有对应版本时也返回
    None，由调用方沿用当前修复模型。
    """
    want = ""
    low = str(model_name or "").lower()
    if "codeformer" in low:
        want = "codeformer"
    elif "gfpgan" in low:
        want = "gfpgan"
    if not want:
        return None
    try:
        from ..core.model_manager import manager as mm

        versions = mm.versions("gfpgan")
        active = str(mm.current("gfpgan") or "")
    except Exception:
        return None
    for v in versions:
        if str(v.get("version") or "") == active:
            if want in str(v.get("family") or "").lower() \
                    or want in str(v.get("path") or "").lower():
                return None
            break
    for v in versions:
        ver = str(v.get("version") or "")
        if want in str(v.get("family") or "").lower() \
                or want in str(v.get("path") or "").lower():
            return ver
    return None


@contextmanager
def _restore_model_for(eng, model_name: str):
    """v6.2.1：按调度器推荐临时覆盖修复模型版本；任务结束恢复旧值。"""
    version = _restore_version_for(model_name)
    old = getattr(eng, "_restore_version", None)
    if version is None or not hasattr(eng, "set_restore_version"):
        yield
        return
    try:
        eng.set_restore_version(version)
        yield
    finally:
        try:
            eng.set_restore_version(old)
        except Exception as exc:
            note_swallowed('app/ai/assistant.py:549 _restore_model_for', exc)


def _pose3d(img: np.ndarray, box) -> dict | None:
    """P6：3DDFA 三维姿态（真实推理）；不可用/失败返回 None，调用方回退 2D 姿态。"""
    if not box:
        return None
    try:
        from ..core.tools.adapters import three_ddfa as ddfa
        if not ddfa.available():
            return None
        params = ddfa.predict_params(ddfa.crop_face(img, box))
        pitch, yaw, roll = ddfa.pose_angles(params)
        return {"pitch": float(pitch), "yaw": float(yaw), "roll": float(roll)}
    except Exception as exc:
        note_swallowed("app/ai/assistant.py:_pose3d", exc)
        return None


def _prepare_schedule(img: np.ndarray, det: dict, src: dict, facts: MaterialFacts,
                      restore_requested: bool):
    """v6.1：阶段一输入分析 + 阶段二人脸区域分析 + 智能工具调度。"""
    faces = det.get("faces") or []
    input_report = quality_assessment.analyze_input(img, faces)
    region_report: dict = {}
    ctx = {
        "width": int(img.shape[1]), "height": int(img.shape[0]),
        "faces": int(det.get("count") or 0),
        "min_face": float(facts.min_face or 0.0),
        "sharpness": float(facts.sharpness or 0.0),
        "source_sharpness": float(src.get("sharpness") or 0.0),
        "source_issues": list(src.get("tips") or []),
        "restore_requested": bool(restore_requested),
    }
    if faces:
        main = max(faces, key=lambda f: (
            float((f.get("box") or [0, 0, 0, 0])[2])
            * float((f.get("box") or [0, 0, 0, 0])[3])))
        region_report = quality_assessment.analyze_regions(
            img, main.get("box"), main.get("landmark"))
        ctx["face_sharpness"] = float(region_report.get("face_sharpness") or ctx["sharpness"])
        occ = region_report.get("occlusion") or {}
        ctx["occlusion_ratio"] = float(occ.get("ratio") or 0.0)
        ctx["occlusion_score"] = float(occ.get("score") or 0.0)
        ctx["glasses_ratio"] = float(region_report.get("glasses_ratio") or 0.0)
        ctx["hair_ratio"] = float(region_report.get("hair_ratio") or 0.0)
        color = quality_assessment.color_consistency(img, main.get("box"))
        if color.get("available"):
            ctx["color_delta_e"] = float(color.get("delta_e") or 0.0)
            ctx["face_diff"] = abs(float(color.get("delta_l") or 0.0))
        seam = quality_assessment.seam_metrics(img, main.get("box"))
        ctx["seam_index"] = float(seam.get("seam_index") or 0.0)
        ctx["color_step"] = float(seam.get("color_step") or 0.0)
        ctx["edge_stop"] = 0.0
        poses = input_report.get("poses") or []
        if poses:
            ctx["pose_score"] = max(float(p.get("pose_score") or 0.0) for p in poses)
            ctx["yaw"] = max(abs(float(p.get("yaw") or 0.0)) for p in poses)
        p3d = _pose3d(img, main.get("box"))
        if p3d:
            ctx["pose3d_available"] = True
            ctx["yaw3d"] = abs(p3d["yaw"])
            ctx["pitch3d"] = abs(p3d["pitch"])
            ctx["roll3d"] = abs(p3d["roll"])
            input_report["pose3d"] = p3d
    restore_item = models.item_by_key("gfpgan")
    restore_available = bool(restore_item and models.is_installed(restore_item))
    ctx["restore_available"] = restore_available
    ctx["gfpgan_available"] = restore_available
    ctx["codeformer_available"] = _codeformer_installed()
    ctx["sam2_available"] = sam2_segmenter.available()
    ctx["upscaler_available"] = upscaler.available()
    try:
        ctx["device"] = ("CUDA" if "CUDA" in str(registry.engine().status.provider or "")
                         else "CPU")
    except Exception:
        ctx["device"] = "CPU"
    sched = scheduler.decide(ctx, mode="offline")
    return input_report, region_report, sched


def _prepare_video_schedule(target_path: str, stats: dict, facts: MaterialFacts,
                            src: dict, restore_requested: bool):
    """v6.2.1：视频任务同样走智能调度；取首帧有脸画面做区域/色差分析。"""
    ctx = {
        "width": int(facts.width or 0), "height": int(facts.height or 0),
        "faces": 1 if int(stats.get("faces") or 0) > 0 else 0,
        "min_face": float(stats.get("min_face") or 0.0),
        "sharpness": float(stats.get("sharpness") or 0.0),
        "source_sharpness": float(src.get("sharpness") or 0.0),
        "source_issues": list(src.get("tips") or []),
        "occlusion_ratio": float(stats.get("occlusion_ratio") or 0.0),
        "pose_score": float(stats.get("side_ratio") or 0.0) * 0.6,
        "yaw": float(stats.get("side_ratio") or 0.0) * 45.0,
        "restore_requested": bool(restore_requested),
    }
    input_report: dict = {}
    region_report: dict = {}
    ok, frame = False, None
    try:
        cap = cv2.VideoCapture(target_path)
        ok, frame = cap.read()
        cap.release()
    except Exception:
        ok, frame = False, None
    if ok and frame is not None:
        input_report = quality_assessment.analyze_input(frame, [])
        try:
            det = registry.get("detect_faces").run(image=frame)
            faces = det.get("faces") or []
        except Exception:
            faces = []
        if faces:
            main = max(faces, key=lambda f: (
                float((f.get("box") or [0, 0, 0, 0])[2])
                * float((f.get("box") or [0, 0, 0, 0])[3])))
            region_report = quality_assessment.analyze_regions(
                frame, main.get("box"), main.get("landmark"))
            ctx["face_sharpness"] = float(region_report.get("face_sharpness")
                                          or ctx["sharpness"])
            occ = region_report.get("occlusion") or {}
            ctx["occlusion_ratio"] = max(ctx["occlusion_ratio"],
                                         float(occ.get("ratio") or 0.0))
            ctx["occlusion_score"] = float(occ.get("score") or 0.0)
            ctx["glasses_ratio"] = float(region_report.get("glasses_ratio") or 0.0)
            ctx["hair_ratio"] = float(region_report.get("hair_ratio") or 0.0)
            color = quality_assessment.color_consistency(frame, main.get("box"))
            if color.get("available"):
                ctx["color_delta_e"] = float(color.get("delta_e") or 0.0)
                ctx["face_diff"] = abs(float(color.get("delta_l") or 0.0))
            seam = quality_assessment.seam_metrics(frame, main.get("box"))
            ctx["seam_index"] = float(seam.get("seam_index") or 0.0)
            ctx["color_step"] = float(seam.get("color_step") or 0.0)
            ctx["edge_stop"] = 0.0
    restore_item = models.item_by_key("gfpgan")
    ctx["restore_available"] = bool(restore_item and models.is_installed(restore_item))
    ctx["gfpgan_available"] = ctx["restore_available"]
    ctx["codeformer_available"] = _codeformer_installed()
    ctx["sam2_available"] = sam2_segmenter.available()
    ctx["upscaler_available"] = upscaler.available()
    try:
        ctx["device"] = ("CUDA" if "CUDA" in str(registry.engine().status.provider or "")
                         else "CPU")
    except Exception:
        ctx["device"] = "CPU"
    sched = scheduler.decide(ctx, mode="offline")
    return input_report, region_report, sched


def _sched_args_from(sched, restore_wanted: bool) -> dict:
    """把调度计划转成执行参数，供视频分片处理与返工复用。"""
    args: dict = {}
    if sched is None:
        return args
    pd = sched.get("face_parsing")
    args["face_parsing"] = bool(pd.run) if pd is not None else None
    idd = sched.get("illumination_match")
    args["illumination_strength"] = (
        float(idd.strength) if idd.run else 0.0) if idd is not None else None
    rmd = sched.get("restore_model")
    args["restore_model"] = (
        str((rmd.params or {}).get("model") or "")
        if (rmd is not None and rmd.run and restore_wanted) else "")
    rst = sched.get("restore")
    args["restore_strength"] = (
        round(float(rst.strength), 4)
        if (rst is not None and rst.run and float(rst.strength or 0.0) > 0.0)
        else (scheduler.RESTORE_LIGHT if restore_wanted else 0.0))
    return args


def _run_image_once(source_path: str, target_path: str, request: str, out_dir: str,
                    progress: Progress = _noop, use_ai: bool = True,
                    threshold_override: float | None = None,
                    person_thumbs: dict[int, str] | None = None,
                    plan_override: dict | None = None,
                    replan_history: list[dict] | None = None,
                    optimize: bool | None = None) -> dict:
    t_start = time.time()
    ok_cap, cap_msg = resources.check_capacity(900)
    if not ok_cap:
        raise RuntimeError(cap_msg)
    try:
        need_disk = max(200, os.path.getsize(target_path) / 1048576 * 4)
    except OSError:
        need_disk = 200
    ok_disk, disk_msg = resources.check_disk(out_dir, need_disk)
    if not ok_disk:
        raise RuntimeError(disk_msg)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs(out_dir, exist_ok=True)
    art = _artifact_dir(out_dir, stamp)
    ledger = Ledger(os.path.join(out_dir, f"pipeline_{stamp}.json"), "image")

    lead = ledger.start("analyze_source", path=source_path)
    progress(2, "分析来源照片")
    try:
        src = analyze_source(source_path)
    except Exception as exc:
        ledger.fail(lead, str(exc))
        raise
    ledger.ok(lead, suitable=src.get("suitable"), tips=src.get("tips"))

    lead = ledger.start("analyze_target", path=target_path)
    progress(6, "分析目标画面")
    img = cv2.imdecode(np.fromfile(target_path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        ledger.fail(lead, "目标图片读不出来")
        raise RuntimeError(f"目标图片读不出来：{target_path}")
    det = registry.get("detect_faces").run(image=img)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    facts = MaterialFacts(kind="image", width=img.shape[1], height=img.shape[0],
                          faces=det["count"], people=det["count"],
                          source_suitable=src["suitable"], source_tips=src["tips"],
                          sharpness=sharp,
                          min_face=float(min((min(f["box"][2], f["box"][3])
                                              for f in det["faces"]), default=0.0)),
                          size_mb=round(os.path.getsize(target_path) / 1048576, 2))
    ledger.ok(lead, faces=det["count"], shape=[img.shape[1], img.shape[0]], sharpness=round(sharp, 1))

    lead = ledger.start("plan", request=request, use_ai=use_ai,
                        override=bool(plan_override))
    progress(12, "让 AI 制定处理方案")
    if plan_override:
        plan = _plan_from_dict(plan_override)
        plan.source = str(plan_override.get("source") or "重规划")
    else:
        plan = planner.make_plan(request, facts, use_ai=use_ai,
                                 person_ids=sorted(person_thumbs or {}) or None)
    if threshold_override is not None:
        plan.threshold = threshold_override
    thr_note = ""
    if threshold_override is None and not plan_override:
        plan.threshold, thr_note = _adapt_threshold(plan.threshold, facts)
    policy.ensure_executable(plan.steps)
    ledger.ok(lead, source=plan.source, steps=plan.engine_ids(),
              policy=plan.policy, threshold=plan.threshold, threshold_note=thr_note or None)
    # v6.1：阶段一/二分析 + 智能工具调度（按素材条件决定增强模块是否执行）
    restore_requested = bool(plan.restore) or "restore_faces" in plan.engine_ids()
    input_report: dict = {}
    region_report: dict = {}
    sched = None
    schedule_doc: dict = {}
    if bool(settings.get("smart_scheduler_enabled", True)):
        lead_s = ledger.module("smart_schedule", "scheduler", mode="offline",
                               fallback="调度失败时保持原计划步骤继续执行")
        try:
            input_report, region_report, sched = _prepare_schedule(
                img, det, src, facts, restore_requested)
            schedule_doc = sched.as_dict() if sched is not None else {}
            ledger.ok(lead_s,
                      decisions=[{"name": d.get("name"), "run": d.get("run"),
                                  "reason": d.get("reason"),
                                  "strength": d.get("strength")}
                                 for d in schedule_doc.get("decisions", [])],
                      notes=schedule_doc.get("notes", []),
                      input_score=input_report.get("score"),
                      region_score=region_report.get("score"))
        except Exception as exc:
            ledger.fallback(lead_s, f"调度失败：{type(exc).__name__}",
                            "保持原计划步骤继续执行")
            sched = None
            schedule_doc = {}


    lead = ledger.start("engine_prepare")
    eng = registry.engine()
    if not eng.ensure_loaded():
        ledger.fail(lead, eng.status.detail or "换脸引擎未就绪")
        raise RuntimeError(eng.status.detail or "换脸引擎未就绪")
    face = _prepare_face(eng, source_path)
    embs = _person_embeddings(eng, person_thumbs)
    faces = eng.detect(img) if embs else None
    targets = _person_targets(eng, img, embs, faces=faces)[0] if embs else None
    if embs and not targets:
        raise RuntimeError("画面里没有匹配到选中的人物；请确认人物缩略图，或改为“全部人脸”")
    ledger.ok(lead, source_face="已提取", person_ids=sorted(embs))

    swap_p = _step_params(plan, "swap_faces")
    blend_p = _step_params(plan, "blend_fusion")
    restore_p = _step_params(plan, "restore_faces")
    restore_usm = bool(restore_p.get("usm"))
    restore_wanted = (bool(plan.restore) or "restore_faces" in plan.engine_ids()) and not restore_usm
    scheduler_restore_strength = float(restore_p.get("strength", 0.0) or 0.0)
    auto_restore = False
    parsing_arg = None
    illum_arg = None
    if sched is not None:
        pd = sched.get("face_parsing")
        if pd is not None:
            parsing_arg = bool(pd.run)
        idd = sched.get("illumination_match")
        if idd is not None:
            illum_arg = float(idd.strength) if idd.run else 0.0
        rd = sched.get("restore")
        if restore_wanted:
            if rd is not None and not rd.run:
                scheduler_restore_strength = scheduler_restore_strength or scheduler.RESTORE_LIGHT
            elif rd is not None:
                scheduler_restore_strength = (
                    scheduler_restore_strength or float(rd.strength or 0.0))
        elif (rd is not None and rd.run and not restore_usm
              and bool(settings.get("restore_auto_trigger", True))):
            # 素材模糊但方案没要求修复：调度器建议时自动补一次适度修复
            restore_wanted = True
            auto_restore = True
            scheduler_restore_strength = float(rd.strength or scheduler.RESTORE_MEDIUM)

    restore_model_name = ""
    if sched is not None and restore_wanted:
        rmd = sched.get("restore_model")
        if rmd is not None and rmd.run:
            restore_model_name = str((rmd.params or {}).get("model") or "")
    lead = ledger.start("swap", restore=restore_wanted, usm=restore_usm,
                        auto_restore=auto_restore, restore_model=restore_model_name,
                        restore_strength=round(scheduler_restore_strength, 3)
                        if restore_wanted else 0.0,
                        face_parsing=parsing_arg, illumination_strength=illum_arg)
    progress(30, "执行换脸")
    with _restore_model_for(eng, restore_model_name if restore_wanted else ""):
        raw, n = eng.swap(img, face, targets, restore=restore_wanted,
                          color=bool(swap_p.get("color", True)),
                          feather=float(swap_p.get("feather", 0.22)),
                          only_largest=_only_largest(swap_p, plan, embs),
                          faces=faces,
                          restore_strength=(scheduler_restore_strength
                                            if restore_wanted else 0.0),
                          face_parsing=parsing_arg,
                          illumination_strength=illum_arg)
    raw_path = _save_image(os.path.join(art, "01_swap.jpg"), raw)
    # 修复失败不拖垮换脸（swap 内部已降级），但必须在报告里说明，避免“静默变糊”。
    swap_info = dict(getattr(eng, "last_swap_info", {}) or {})
    restore_failed = int(swap_info.get("restore_failed") or 0)
    restore_skipped = int(swap_info.get("restore_skipped") or 0)
    degrade = ""
    if restore_wanted and restore_failed:
        degrade = (f"GFPGAN 修复失败 {restore_failed} 张脸，已保留换脸结果并继续输出"
                   f"（{swap_info.get('restore_error') or '原因未记录'}）；"
                   "建议重装修复模型，或把修复步骤改成 USM 锐化")
    elif restore_wanted and restore_skipped:
        degrade = (f"{restore_skipped} 张脸遮挡过多，已跳过 GFPGAN 修复"
                   "（避免把遮挡物修成五官）")
    ledger.ok(lead, faces=n, restore=restore_wanted, auto_restore=auto_restore,
              restore_strength=round(scheduler_restore_strength, 3) if restore_wanted else 0.0,
              artifact=raw_path,
              restore_failed=restore_failed, restore_skipped=restore_skipped,
              parsing=swap_info.get("parsing") or {},
              illumination=swap_info.get("illumination") or {},
              pose=swap_info.get("pose") or {},
              note=degrade)

    if _outer_blend_enabled():
        lead = ledger.start("blend", feather=float(blend_p.get("feather", 0.22)),
                            illumination_strength=illum_arg)
        blended, _ = _outer_blend(img, raw, blend_p, illum_strength=illum_arg)
        blend_path = _save_image(os.path.join(art, "02_blend.jpg"), blended)
        ledger.ok(lead, artifact=blend_path, **_LAST_OUTER_BLEND_INFO)
    else:
        # F1：旁路冗余外层二次融合，直接采用引擎内部合成结果（raw）。
        blended = raw
        blend_path = _save_image(os.path.join(art, "02_blend.jpg"), blended)
        rec = ledger.skip("blend", "外层二次融合已按设置旁路（redundant_outer_blend_enabled=False）")
        rec["outputs"]["artifact"] = blend_path
        rec["outputs"]["blend_mode"] = "bypassed_by_f1_flag"
        ledger.save()

    if restore_usm:
        lead = ledger.start("restore_usm", strength=float(restore_p.get("strength", 1.0)))
        progress(58, "GFPGAN 不可用，执行 USM 降级锐化")
        rr = registry.get("restore_faces").run(
            image=blended, strength=float(restore_p.get("strength", 1.0)), usm=True)
        blended = rr["image"]
        ledger.ok(lead, faces=rr.get("faces", 0), fallback=rr.get("fallback", 0),
                  note=rr.get("note") or "")

    lead = ledger.start("evaluate", threshold=plan.threshold)
    quality = registry.get("evaluate_quality").run(
        image=blended, source_path=source_path, source_box=None,
        threshold=plan.threshold, before=img)
    _sync_quality_facts(facts, quality)
    ledger.ok(lead, verdict=quality.get("verdict"), defect=quality.get("defect"),
              identity=quality.get("identity_best"), sharpness=quality.get("sharpness"),
              blended_ratio=quality.get("blended_ratio"), edge_stop=quality.get("edge_stop"))

    current, retries, attempts = blended, [], 1
    tried: set[str] = set()
    first_fail_reason = str(quality.get("reason") or "") if quality.get("verdict") != "pass" else ""
    first_fail_code = (ledger_mod.classify_error(first_fail_reason, "evaluate")
                       if first_fail_reason and first_fail_reason != "质量达标" else "")
    # 跟踪本轮已实际施加的 GFPGAN 强度（ROI 顺序线性混合的等效累计强度），防止二次全强度恢复
    cum_restore_s = (round(float(scheduler_restore_strength or scheduler.RESTORE_DEFAULT_STRENGTH), 4)
                     if (restore_wanted and not restore_usm and restore_failed == 0) else 0.0)
    for i in range(2):
        action = _retry_action(quality)
        if not action or action in tried:
            break
        tried.add(action)
        prev_identity = float(quality.get("identity_best") or 0.0)
        attempts += 1
        progress(66 + 8 * i, f"结果不达标，定向返工：{action}")
        skip_note = ""
        if action == "restore":
            pol = scheduler.adaptive_restore_strength(
                scheduler.retry_restore_base_strength(),
                already_restored_strength=cum_restore_s,
                apply_cap=True)
            if not pol["run"]:
                skip_note = pol["reason"]
        rec = ledger.start(f"retry_{action}", attempt=attempts, reason=quality.get("reason"),
                           error_code=first_fail_code)
        try:
            if action == "restore":
                if skip_note:
                    rec["status"] = "skipped"
                    rec["finished"] = datetime.now().strftime("%H:%M:%S")
                    rec["note"] = skip_note
                    ledger.save()
                else:
                    r = registry.get("restore_faces").run(image=current, strength=pol["strength"])
                    current = r["image"]
                    cum_restore_s = round(min(1.0, cum_restore_s + (1.0 - cum_restore_s) * pol["strength"]), 4)
                    ledger.ok(rec, faces=r.get("faces", 0), fallback=r.get("fallback", 0),
                              restore_strength=pol["strength"],
                              restore_details=r.get("restore_details") or [],
                              note=r.get("note") or pol["reason"])
            elif action == "blend":
                current, blended = _outer_blend(img, raw, {}, feather=0.38, color=True)
                ledger.ok(rec, feather=0.38, outer_blend=blended, **_LAST_OUTER_BLEND_INFO)
            else:  # identity：只重跑换脸这一步，参数更紧，不动后续
                with _restore_model_for(eng, restore_model_name):
                    current, n2 = eng.swap(img, face, targets, restore=True, color=True,
                                           feather=0.18,
                                           only_largest=_only_largest(swap_p, plan, embs),
                                           faces=faces,
                                           restore_strength=(scheduler_restore_strength
                                                             or scheduler.RESTORE_DEFAULT_STRENGTH),
                                           face_parsing=parsing_arg,
                                           illumination_strength=illum_arg)
                cum_restore_s = max(cum_restore_s, float(scheduler_restore_strength or 0.0))
                current, blended = _outer_blend(img, current, {}, feather=0.18,
                                                color=True, illum_strength=illum_arg)
                ledger.ok(rec, faces=n2, feather=0.18, outer_blend=blended,
                          **_LAST_OUTER_BLEND_INFO)
            if rec["status"] != "skipped":
                quality = registry.get("evaluate_quality").run(
                    image=current, source_path=source_path, source_box=None,
                    threshold=plan.threshold, before=img)
            ledger_mod.append_retry_trace(retries, {
                "action": action, "attempt": attempts,
                "verdict": quality.get("verdict"),
                "reason": skip_note or quality.get("reason"),
                "error_code": first_fail_code,
                "skipped": rec["status"] == "skipped",
                "seconds": rec.get("seconds", 0.0)}, action_key="action")
            if action == "swap" and float(quality.get("identity_best") or 0.0) < prev_identity + 0.02:
                break  # 换脸重跑没有带来实质提升，再跑一次只是浪费算力
        except Exception as exc:
            ledger.fail(rec, str(exc))
            ledger_mod.append_retry_trace(retries, {
                "action": action, "attempt": attempts, "error": str(exc),
                "error_code": rec.get("error_code") or ledger_mod.classify_error(exc, action)}, action_key="action")
            break

    # ---- 本地 AI 二次优化：在导出前再检查一遍，能更好就替换 ----
    opt_doc: dict = {}
    final_quality = quality
    want_optimize = (bool(settings.get("ai_auto_optimize", True))
                     if optimize is None else bool(optimize))
    if want_optimize:
        lead = ledger.start("ai_optimize", source="本地规则")
        progress(80, "本地 AI 检查合成效果")
        try:
            from . import agent as ai_agent
            opt = ai_agent.optimize_image(
                current, source_path=source_path, original=img, goal=request,
                use_ai=bool(settings.get("ai_optimize_use_model", False)),
                max_rounds=int(settings.get("ai_optimize_rounds", 2) or 2),
                progress=lambda m: progress(82, m))
            if opt.get("changed") and opt.get("image") is not None:
                current = opt["image"]
                ledger.ok(lead, actions=opt.get("actions"), notes=opt.get("notes"),
                          score=opt.get("score"), source=opt.get("source"))
            else:
                ledger.ok(lead, actions=[], notes=opt.get("notes") or ["无需额外优化"],
                          score=opt.get("score"), source=opt.get("source"))
            if isinstance(opt.get("quality"), dict) and opt.get("quality"):
                final_quality = opt["quality"]
            opt_doc = {"source": opt.get("source"), "actions": opt.get("actions") or [],
                       "notes": opt.get("notes") or [], "score": opt.get("score"),
                       "tool_calls": [{k: v for k, v in item.items() if k != "audit"}
                                      for item in (opt.get("tool_calls") or [])],
                       "ai_advice": opt.get("ai_advice") or ""}
        except Exception as exc:
            ledger.fail(lead, str(exc))
            opt_doc = {"error": str(exc)}

    # v6.1：输出超分（仅在调度器判断分辨率不足或用户要求时执行；模型缺失回退 Lanczos）
    upscale_doc: dict = {}
    if sched is not None and sched.enabled("upscaler"):
        lead_u = ledger.module("upscale", "upscaler",
                               fallback="Real-ESRGAN 不可用时回退 Lanczos 放大（非 AI 超分）")
        try:
            upd = sched.get("upscaler")
            scale = int((upd.params or {}).get("scale", 2) if upd else 2)
            res_u = upscaler.upscale(current, scale)
            if res_u.get("image") is not None and int(res_u.get("scale", 1)) > 1:
                current = res_u["image"]
                upscale_doc = {k: v for k, v in res_u.items() if k != "image"}
                ledger.ok(lead_u, **upscale_doc)
            else:
                ledger.fallback(lead_u, res_u.get("note") or "分辨率已足够，未执行超分",
                                "保持原分辨率")
        except Exception as exc:
            ledger.fallback(lead_u, f"超分失败：{type(exc).__name__}", "保持原分辨率")
            upscale_doc = {"error": str(exc)[:160]}

    # v6.1：多维质量报告（五阶段：输入 → 区域 → 合成 → 融合 → 最终质检）
    quality_report: dict = {}
    if bool(settings.get("quality_report_enabled", True)):
        lead_q = ledger.module("quality_report", "quality_assessment",
                               fallback="报告组装失败时保留基础质评结果")
        try:
            final_doc = final_quality.get("quality_report") or quality_assessment.assess_final({
                "faces": int(final_quality.get("faces", 0) or 0),
                "identity": final_quality.get("identity_best"),
                "threshold": plan.threshold,
                "sharpness": final_quality.get("sharpness"),
                "occlusion_ratio": final_quality.get("occlusion_ratio", 0.0),
                "color_step": final_quality.get("color_step"),
                "color_delta_e": final_quality.get("color_delta_e"),
                "edge_stop": final_quality.get("edge_stop"),
                "blended_ratio": final_quality.get("blended_ratio"),
                "seam_index": final_quality.get("seam_index"),
                "expression_valid": bool((final_quality.get("expression") or {}).get("valid")),
                "face_size": final_quality.get("min_face"),
            })
            synthesis_info = {
                "stage": "synthesis", "available": True,
                "plan_steps": plan.engine_ids(),
                "scheduled": schedule_doc.get("decisions", []),
                "auto_restore": auto_restore,
                "restore_strength": round(scheduler_restore_strength, 3)
                if restore_wanted else 0.0,
                "swap": {"faces": n, "restore": restore_wanted,
                         "parsing": swap_info.get("parsing") or {},
                         "illumination": swap_info.get("illumination") or {},
                         "pose": swap_info.get("pose") or {},
                         "landmarker": swap_info.get("landmarker", "")},
            }
            fusion_info = {
                "stage": "fusion", "available": True,
                "blend": {"feather": float(blend_p.get("feather", 0.22)),
                          "color": bool(blend_p.get("color", True))},
                "parsing": swap_info.get("parsing") or {},
                "illumination": swap_info.get("illumination") or {},
                "upscale": upscale_doc,
            }
            quality_report = quality_assessment.build_report(
                input_report, region_report, synthesis_info, fusion_info, final_doc)
            ledger.ok(lead_q, overall=quality_report.get("overall"),
                      grade=quality_report.get("grade"),
                      verdict=quality_report.get("verdict"),
                      scores=quality_report.get("scores"),
                      suggestions=quality_report.get("suggestions") or [])
            ledger.set_meta("quality_report", {
                "overall": quality_report.get("overall"),
                "overall_100": quality_report.get("overall_100"),
                "grade": quality_report.get("grade"),
                "verdict": quality_report.get("verdict"),
                "scores": quality_report.get("scores"),
                "defects": quality_report.get("defects"),
                "suggestions": quality_report.get("suggestions"),
            })
        except Exception as exc:
            ledger.fallback(lead_q, f"质量报告组装失败：{type(exc).__name__}",
                            "保留基础质评结果")
            quality_report = {}


    lead = ledger.start("export")
    progress(84, "保存结果")
    out_path = _save_image(os.path.join(out_dir, f"result_{stamp}.jpg"), current, 95)
    ledger.ok(lead, output=out_path)
    _rec_oc = ledger.start("output_check")
    ok_out = bool(os.path.isfile(out_path) and os.path.getsize(out_path) > 0)
    if ok_out:
        _dec_img = cv2.imread(out_path)
        ok_out = _dec_img is not None and tuple(_dec_img.shape[:2]) == tuple(current.shape[:2])
    out_check_msg = ("图片输出可解码且尺寸一致" if ok_out
                     else "图片输出不存在、不可解码或尺寸与处理结果不一致")
    if ok_out:
        ledger.ok(_rec_oc, note=out_check_msg)
    else:
        ledger.fail(_rec_oc, out_check_msg, code="image_read_failed")

    progress(88, "生成处理报告")
    compare = _comparison_sheet(out_dir, stamp, source_path,
                                os.path.join(art, "01_swap.jpg"), out_path)
    report_quality = dict(final_quality or quality)
    if not ok_out:
        report_quality["verdict"] = "fail"
        report_quality["reason"] = out_check_msg
    report = _write_report(out_dir, stamp, "image", request, facts, plan, ledger.stages,
                           report_quality, {"output": out_path, "attempts": attempts,
                                            "seconds": round(time.time() - t_start, 1),
                                            "peak_mb": _peak_mb(),
                                            "retries": retries, "compare": compare,
                                            "threshold_note": thr_note,
                                            "optimize": opt_doc,
                                            "degrade": degrade,
                                            "quality_report": quality_report,
                                            "scheduler": schedule_doc,
                                            "upscale": upscale_doc,
                                            "replan": replan_history or [],
                                            "restore_details": (((swap_info or {}).get("restore_details")
                                                                 if isinstance(swap_info, dict) else None) or []),
                                            "pipeline": ledger.path},
                           source_path, target_path)
    ledger.start("report", path=report)
    ledger.ok(ledger.stages[-1])
    trace_doc = ledger.finish_trace(
        source_material=source_path, output_file=out_path,
        fusion_status=(ledger.stages[5].get("status") if len(ledger.stages) > 5 else ""),
        restore_status=("degraded" if restore_failed else ("ok" if restore_wanted else "off")),
        lighting_status=("ok" if float(illum_arg or 0) > 0 else "off"),
        summary_extra={"output_check": out_check_msg, "quality_verdict": report_quality.get("verdict"),
                       "frames": 1,
                       "restore_details": (((swap_info or {}).get("restore_details")
                                            if isinstance(swap_info, dict) else None) or [])})
    trace_path = _persist_process_trace(out_dir, stamp, trace_doc)
    ledger.meta["process_trace_path"] = trace_path
    ledger.save()
    progress(100, "完成")
    return {"kind": "image", "output": out_path, "report": report,
            "quality": report_quality, "quality_report": quality_report,
            "scheduler": schedule_doc, "upscale": upscale_doc,
            "plan": planner.explain(plan), "attempts": attempts,
            "plan_doc": planner.plan_to_json(plan),
            "retries": retries, "pipeline": ledger.path, "stages": ledger.summary()["stages"],
            "policy": plan.policy, "optimize": opt_doc,
            "degrade": degrade,
            "output_check_ok": bool(ok_out),
            "final_status": ("fail" if not ok_out else str(quality.get("verdict") or "pass")),
            "process_trace": trace_doc, "process_trace_path": trace_path,
            "seconds": round(time.time() - t_start, 1)}


def _run_video_once(source_path: str, target_path: str, request: str, out_dir: str,
                    progress: Progress = _noop, use_ai: bool = True,
                    max_frames: int = 0, threshold_override: float | None = None,
                    segment_frames: int = SEGMENT_FRAMES,
                    force_restore: bool | None = None,
                    person_thumbs: dict[int, str] | None = None,
                    quality_mode: str = "sample",
                    plan_override: dict | None = None,
                    replan_history: list[dict] | None = None) -> dict:
    quality_mode = "full" if str(quality_mode).lower() in ("full", "all") else "sample"
    t_start = time.time()
    try:
        _cap = cv2.VideoCapture(target_path)
        vw = int(_cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        vh = int(_cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        _cap.release()
        need_mem = resources.video_need_mb(vw, vh) if (vw and vh) else 1200
    except Exception:
        need_mem = 1200
    ok_cap, cap_msg = resources.check_capacity(need_mem)
    if not ok_cap:
        raise RuntimeError(cap_msg)
    try:
        need_disk = max(500, os.path.getsize(target_path) / 1048576 * 4)
    except OSError:
        need_disk = 500
    ok_disk, disk_msg = resources.check_disk(out_dir, need_disk)
    if not ok_disk:
        raise RuntimeError(disk_msg)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs(out_dir, exist_ok=True)
    ledger = Ledger(os.path.join(out_dir, f"pipeline_{stamp}.json"), "video")

    lead = ledger.start("analyze_source", path=source_path)
    progress(3, "分析来源照片")
    try:
        src = analyze_source(source_path)
    except Exception as exc:
        ledger.fail(lead, str(exc))
        raise
    ledger.ok(lead, suitable=src.get("suitable"), tips=src.get("tips"))

    lead = ledger.start("analyze_video", path=target_path)
    meta = _video_meta(target_path)
    planned_frames = min(meta["frames"], max_frames) if max_frames else meta["frames"]
    if quality_mode == "full" and planned_frames > 600:
        raise RuntimeError(
            f"全帧质评最多 600 帧（当前 {planned_frames} 帧）；请先截短视频或设 max_frames")
    stats = analyze_video(target_path, progress=lambda p, m: progress(p, m))
    facts = MaterialFacts(kind="video", width=meta["width"], height=meta["height"],
                          duration=meta["duration"], fps=meta["fps"],
                          faces=stats["faces"], people=stats["people"],
                          source_suitable=src["suitable"], source_tips=src["tips"],
                          sharpness=stats["sharpness"], min_face=stats["min_face"],
                          motion=stats["motion"], face_ratio=stats["face_ratio"],
                          face_frames=stats["face_frames"],
                          side_ratio=stats["side_ratio"], blur_ratio=stats["blur_ratio"],
                          occlusion_ratio=stats["occlusion_ratio"],
                          occlusion_types=stats["occlusion_types"],
                          occluded_frames=stats.get("occluded_frames") or [],
                          motion_blur_type=stats["motion_blur_type"],
                          blur_frames=stats["blur_frames"],
                          target_notes=stats["notes"], tracks=stats["tracks"],
                          size_mb=round(os.path.getsize(target_path) / 1048576, 2))
    ledger.ok(lead, frames=meta["frames"], fps=round(meta["fps"], 1),
              people=stats["people"], samples=stats["samples"])
    try:
        aud_pre = audio.probe(target_path)
    except Exception:
        aud_pre = {"audio": False}
    rec = ledger.start("audio_precheck")
    ledger.ok(rec, note="原片有音轨，结尾合并" if aud_pre.get("audio") else "原片无音轨",
              audio=bool(aud_pre.get("audio")), duration=aud_pre.get("duration"))

    lead = ledger.start("plan", request=request, use_ai=use_ai,
                        override=bool(plan_override))
    progress(22, "让 AI 制定处理方案")
    if plan_override:
        plan = _plan_from_dict(plan_override)
        plan.source = str(plan_override.get("source") or "重规划")
    else:
        plan = planner.make_plan(request, facts, use_ai=use_ai,
                                 person_ids=sorted(person_thumbs or {}) or None)
    if threshold_override is not None:
        plan.threshold = threshold_override
    thr_note = ""
    if threshold_override is None and not plan_override:
        plan.threshold, thr_note = _adapt_threshold(plan.threshold, facts)
    policy.ensure_executable(plan.steps)
    ledger.ok(lead, source=plan.source, steps=plan.engine_ids(),
              policy=plan.policy, threshold=plan.threshold, threshold_note=thr_note or None)

    # v6.2.1：视频任务同样走智能调度（按首帧素材条件决定解析/光照/修复/超分）
    sched = None
    schedule_doc: dict = {}
    if bool(settings.get("smart_scheduler_enabled", True)):
        lead_s = ledger.module("smart_schedule", "scheduler", mode="offline",
                               fallback="调度失败时保持原计划步骤继续执行")
        try:
            _inp, _reg, sched = _prepare_video_schedule(
                target_path, stats, facts, src,
                bool(plan.restore) or "restore_faces" in plan.engine_ids())
            schedule_doc = sched.as_dict() if sched is not None else {}
            ledger.ok(lead_s,
                      decisions=[{"name": d.get("name"), "run": d.get("run"),
                                  "reason": d.get("reason"),
                                  "strength": d.get("strength")}
                                 for d in schedule_doc.get("decisions", [])],
                      notes=schedule_doc.get("notes", []),
                      input_score=_inp.get("score"),
                      region_score=_reg.get("score"))
        except Exception as exc:
            ledger.fallback(lead_s, f"调度失败：{type(exc).__name__}",
                            "保持原计划步骤继续执行")
            sched = None
            schedule_doc = {}

    lead = ledger.start("engine_prepare")
    eng = registry.engine()
    if not eng.ensure_loaded():
        ledger.fail(lead, eng.status.detail or "换脸引擎未就绪")
        raise RuntimeError(eng.status.detail or "换脸引擎未就绪")
    face = _prepare_face(eng, source_path)
    embs = _person_embeddings(eng, person_thumbs)
    ledger.ok(lead, source_face="已提取", person_ids=sorted(embs))
    ok_vram, vram_msg = resources.check_vram(
        2600, "CUDAExecutionProvider" in (eng.status.provider or ""))
    if not ok_vram:
        ledger.fail(lead, vram_msg)
        raise RuntimeError(vram_msg)

    swap_p = _step_params(plan, "swap_faces")
    blend_p = _step_params(plan, "blend_fusion")
    restore_p = _step_params(plan, "restore_faces")
    restore_usm = bool(restore_p.get("usm"))
    restore_wanted = (bool(plan.restore) or "restore_faces" in plan.engine_ids()) and not restore_usm
    if force_restore is not None:
        restore_wanted = bool(force_restore) and not restore_usm
    # 素材模糊但方案没要求修复：调度器建议时自动补一次适度修复（与图片链路一致）
    if (not restore_wanted and not restore_usm and force_restore is None
            and sched is not None and sched.enabled("restore")
            and bool(settings.get("restore_auto_trigger", True))):
        restore_wanted = True
    sched_args = _sched_args_from(sched, restore_wanted)

    state = {
        "stamp": stamp, "kind": "video", "status": "running",
        "source": os.path.abspath(source_path), "target": os.path.abspath(target_path),
        "request": request, "use_ai": bool(use_ai),
        "max_frames": int(max_frames), "threshold": plan.threshold,
        "segment_frames": _segment_frames_for(meta, segment_frames),
        "quality_mode": quality_mode,
        "total_frames": 0, "done_frames": 0, "segments": [], "samples": [],
        "frame_quality_map": [], "micro_attempts": {}, "micro_history": [],
        "blocked_micro": [],
        "facts": asdict(facts), "plan": planner.plan_to_json(plan),
        "restore": restore_wanted, "updated": datetime.now().isoformat(timespec="seconds"),
        "persons": {str(k): v for k, v in (person_thumbs or {}).items()},
        "scheduler": schedule_doc, "sched_args": sched_args,
    }
    state_path = _state_path(out_dir, stamp)
    _save_state(state_path, state)

    lead = ledger.start("process", restore=restore_wanted, selective=True,
                        segment_frames=state["segment_frames"],
                        face_parsing=sched_args.get("face_parsing"),
                        illumination_strength=sched_args.get("illumination_strength"),
                        restore_model=sched_args.get("restore_model"))
    progress(26, "开始逐帧处理")
    with _restore_model_for(eng, sched_args.get("restore_model") if restore_wanted else ""):
        res = _process_segments(target_path, out_dir, stamp, meta, face, swap_p, blend_p,
                                plan, restore_wanted, True, state, progress, embs,
                                sched_args=sched_args)
    out_path = os.path.join(out_dir, f"result_{stamp}.mp4")
    okx, concat_note = _concat_segments(state["segments"], out_path, meta)
    if not okx:
        ledger.fail(lead, concat_note)
        raise RuntimeError(concat_note)
    ledger.ok(lead, frames=res["frames"], face_swaps=res["face_swaps"],
              selective_restores=res["selective_restores"], segments=len(state["segments"]),
              detection=res.get("detection"), artifact=out_path, concat=concat_note)

    _augment_samples(out_path, state, facts)
    lead = ledger.start("evaluate", threshold=plan.threshold,
                        quality_mode=quality_mode, samples=len(state["samples"]))
    quality = _evaluate_samples(state, source_path, plan)
    _sync_quality_facts(facts, quality)
    frame_map, map_mode = _frame_quality_map(out_path, state, quality, source_path,
                                             plan.threshold)
    state["frame_quality_map"] = frame_map
    ledger.meta["frame_quality_map"] = frame_map
    map_rec = ledger.start("quality_map", mode=map_mode, frames=len(frame_map))
    ledger.ok(map_rec, bad=sum(1 for r in frame_map if r["verdict"] != "pass"),
              mode=map_mode)
    ledger.ok(lead, verdict=quality.get("verdict"), defect=quality.get("defect"),
              identity_min=quality.get("identity_min"),
              identity_std=quality.get("identity_std"), flicker=quality.get("flicker"))

    attempts, retries = 1, []
    retry_gate = ""          # R-3：连续帧复核未复现异常时，禁止进入返工
    rework_restore = {"restore": False, "defect": "undetermined", "reason": "未进入返工"}
    # R-5：返工是否发生不再取决于首轮是否开过修复（原先 restore_wanted=True 时整段返工分支
    # 一个都不执行，缺陷永远得不到针对性返工）；返工里是否修复则只看缺陷类型。
    if quality.get("verdict") != "pass" and 0 < res["frames"] <= 3000:
        attempts += 1
        rework_restore = _rework_restore_decision(quality)
        segs = state["segments"]
        bad = _bad_segments(quality, segs)
        alt_path = os.path.join(out_dir, f"result_{stamp}_retry.mp4")
        part_done = False
        micro_span = _micro_span(state.get("total_frames") or res["frames"])
        micro_runs = _micro_runs(state.get("frame_quality_map") or [],
                                 segments=segs, span=micro_span)
        micro_history = state.setdefault("micro_history", [])
        blocked = state.setdefault("blocked_micro", [])
        state.setdefault("micro_attempts", {})
        # R-3：样帧判不达标、但帧级质量图没有任何坏帧时，先用真实连续帧复核。
        # 单样帧异常（尤其抽样模式下相隔几十帧的样帧）不足以支撑整片重跑；
        # 只有窗口内连续 ≥2 帧异常才放行返工，否则只登记 warning（P7 实测误判返工 700.68 s）。
        if not micro_runs and _frame_map_bad_count(state.get("frame_quality_map")) == 0:
            anchor = (quality.get("expression_worst_frame")
                      if quality.get("expression_worst_frame") is not None
                      else quality.get("worst_frame"))
            rec = ledger.start("diagnose_window", span=RETRY_DIAG_SPAN, anchor=anchor,
                               reason=quality.get("reason"))
            diag = _diagnose_retry_window(out_path, quality, source_path, plan)
            state["retry_diagnosis"] = diag
            if diag.get("confirmed"):
                ledger.ok(rec, confirmed=True, window=[diag.get("start"), diag.get("end")],
                          checked=diag.get("checked"), max_run=diag.get("max_run"),
                          bad_frames=diag.get("bad_frames"), expr_worst=diag.get("expr_worst"),
                          verdict=diag.get("verdict"))
            else:
                retry_gate = str(diag.get("note") or "连续帧复核未复现异常")
                state.setdefault("retry_warnings", []).append(
                    {"reason": quality.get("reason"), "diagnosis": diag})
                ledger.ok(rec, confirmed=False, window=[diag.get("start"), diag.get("end")],
                          checked=diag.get("checked"), max_run=diag.get("max_run"),
                          bad_frames=diag.get("bad_frames"), note=retry_gate)
                progress(80, "连续帧复核未复现异常，本轮不返工（warning）")
            _save_state(state_path, state)
        if micro_runs:
            progress(82, "抽检不达标，按帧级质量图重跑微片："
                         + "、".join(f"{r['start'] + 1}-{r['end']}" for r in micro_runs[:5]))
            before_q = quality
            rework_total = 0
            for pass_no in (1, 2):
                runs_now = _micro_runs(state.get("frame_quality_map") or [],
                                       segments=segs, span=micro_span)
                if not runs_now:
                    break
                rec = ledger.start("retry_micro", attempt=pass_no,
                                   reason=quality.get("reason"),
                                   pass_no=pass_no,
                                   micro_segments=[{"start": r["start"], "end": r["end"],
                                                    "frames": r["count"],
                                                    "actions": r["actions"]}
                                                   for r in runs_now],
                                   total_frames=res["frames"])
                try:
                    res2 = _rework_micro(target_path, out_path, segs, meta, face, swap_p,
                                         blend_p, plan, embs, state.get("frame_quality_map") or [],
                                         progress, f"微片返工 {pass_no}/2",
                                         span=micro_span, sched_args=sched_args)
                    ok2, note2 = _concat_segments(segs, alt_path, meta)
                    if not ok2:
                        raise RuntimeError(note2)
                    out_path = alt_path
                    _refresh_samples(out_path, state)
                    _augment_samples(out_path, state, facts)
                    quality = _evaluate_samples(state, source_path, plan)
                    _sync_quality_facts(facts, quality)
                    frame_map, map_mode = _frame_quality_map(out_path, state, quality,
                                                             source_path, plan.threshold)
                    state["frame_quality_map"] = frame_map
                    ledger.meta["frame_quality_map"] = frame_map
                    for run in runs_now:
                        key = (f"{run['start']}-{run['end']}:"
                               + ",".join(run.get("actions") or []))
                        state["micro_attempts"][key] = pass_no
                        before = _micro_score(before_q, run)
                        after = _micro_score(quality, run)
                        history = {"start": run["start"], "end": run["end"],
                                   "frames": run["count"],
                                   "window_frames": run.get("window_frames") or run["count"],
                                   "actions": run["actions"],
                                   "attempt": pass_no, "before": round(before, 4),
                                   "after": round(after, 4),
                                   "delta": round(after - before, 4)}
                        micro_history.append(history)
                        if pass_no == 2 and abs(after - before) < 0.01:
                            blocked.append({**history,
                                            "reason": "同一微片返工 2 次指标无提升，建议更换源素材"})
                    rework_total += int(res2["frames"])
                    res["rework"] = res2
                    _record_shot_rework(
                        state, frames=[run["start"] for run in runs_now],
                        reason=str(quality.get("reason") or "微片返工"))
                    ledger.ok(rec, frames=res2["frames"], verdict=quality.get("verdict"),
                              concat=note2, micro_segments=res2["micro_segments"],
                              blocked=len(blocked))
                    retries.append({"action": "micro", "attempt": pass_no,
                                    "micro_segments": res2["micro_segments"],
                                    "verdict": quality.get("verdict"),
                                    "reason": quality.get("reason")})
                    part_done = True
                    if quality.get("verdict") == "pass":
                        break
                    before_q = quality
                except Exception as exc:
                    ledger.fail(rec, str(exc))
                    break
            if part_done:
                res["rework"] = {**(res.get("rework") or {}), "frames": rework_total}
        if not part_done and not retry_gate and len(segs) > 1 and 0 < len(bad) < len(segs):
            progress(82, f"抽检不达标，只重跑问题分片：第 "
                         f"{'、'.join(str(s['index']) for s in bad)} 片")
            rec = ledger.start("retry_segments", attempt=attempts,
                               reason=quality.get("reason"),
                               segments=[s["index"] for s in bad],
                               rework_restore=rework_restore["restore"],
                               restore_reason=rework_restore["reason"])
            try:
                with _restore_model_for(
                        eng, sched_args.get("restore_model") if rework_restore["restore"] else ""):
                    res2 = _rework_segments(target_path, bad, meta, face, swap_p, blend_p,
                                            plan, embs, progress, "局部返工",
                                            sched_args=sched_args,
                                            restore=rework_restore["restore"])
                ok2, note2 = _concat_segments(segs, alt_path, meta)
                if not ok2:
                    raise RuntimeError(note2)
                out_path = alt_path
                _refresh_samples(out_path, state)
                _augment_samples(out_path, state, facts)
                quality = _evaluate_samples(state, source_path, plan)
                _sync_quality_facts(facts, quality)
                frame_map, map_mode = _frame_quality_map(out_path, state, quality,
                                                         source_path, plan.threshold)
                state["frame_quality_map"] = frame_map
                ledger.meta["frame_quality_map"] = frame_map
                res["rework"] = res2
                _record_shot_rework(
                    state, indexes=[s["index"] for s in bad],
                    reason=str(quality.get("reason") or "分片返工"))
                restore_failed = int((res2 or {}).get("restore_failed") or 0)
                if _mark_rework_restore_failure(quality, restore_failed):
                    # 修复失败不能算“已修复”：台账降级 + 质量结论留痕，避免静默当成成功
                    ledger.fallback(
                        rec, f"返工修复失败 {restore_failed} 张脸",
                        "保留换脸结果继续输出，未计为已修复")
                ledger.ok(rec, frames=res2["frames"], verdict=quality.get("verdict"),
                          concat=note2, segments=res2["segments"],
                          rework_restore=bool(rework_restore["restore"]),
                          restore_failed=restore_failed,
                          restore_skipped=int((res2 or {}).get("restore_skipped") or 0))
                retries.append({"action": "restore_segments", "attempt": attempts,
                                "segments": res2["segments"],
                                "verdict": quality.get("verdict"),
                                "reason": quality.get("reason"),
                                "rework_restore": bool(rework_restore["restore"]),
                                "restore_reason": rework_restore["reason"],
                                "restore_failed": restore_failed})
                part_done = True
            except Exception as exc:
                ledger.fail(rec, str(exc))
        if not part_done and not retry_gate:
            progress(82, "抽检不达标，定向返工：带修复整段重跑一次")
            for s in segs:
                if os.path.exists(s["path"]):
                    os.remove(s["path"])
            state.update(segments=[], done_frames=0, samples=[], status="running")
            _save_state(state_path, state)
            rec = ledger.start("retry_restore", attempt=attempts, reason=quality.get("reason"),
                               error_code=ledger_mod.classify_error(quality.get("reason") or "restore"),
                               rework_restore=rework_restore["restore"],
                               restore_reason=rework_restore["reason"])
            retry_sched_args = dict(
                sched_args,
                restore_strength=(scheduler.retry_restore_base_strength()
                                  if rework_restore["restore"] else 0.0))
            with _restore_model_for(
                    eng, sched_args.get("restore_model") if rework_restore["restore"] else ""):
                res2 = _process_segments(target_path, out_dir, stamp + "_retry", meta, face,
                                         swap_p, blend_p, plan, rework_restore["restore"], False,
                                         state, progress, embs,
                                         sched_args=retry_sched_args)
            ok2, note2 = _concat_segments(state["segments"], alt_path, meta)
            if not ok2:
                ledger.fail(rec, note2)
                raise RuntimeError(note2)
            out_path = alt_path
            _augment_samples(out_path, state, facts)
            quality = _evaluate_samples(state, source_path, plan)
            _sync_quality_facts(facts, quality)
            res = res2
            ledger.ok(rec, frames=res2["frames"], verdict=quality.get("verdict"),
                      concat=note2)
            ledger_mod.append_retry_trace(retries, {
                "action": "restore_video", "attempt": attempts,
                "verdict": quality.get("verdict"), "reason": quality.get("reason"),
                "restore_strength": retry_sched_args["restore_strength"],
                "first_error": quality.get("reason")}, action_key="action")
        # 返工用的临时续跑文件不对外暴露，避免“继续上次任务”里出现重复入口
        tmp_state = _state_path(out_dir, stamp + "_retry")
        if os.path.exists(tmp_state):
            os.remove(tmp_state)

    if retry_gate:
        # 如实标注：质评仍判需返工，但连续帧复核未复现，本轮没有返工
        quality["retry_skipped"] = True
        quality["retry_gate"] = retry_gate
        quality["reason"] = (str(quality.get("reason") or "") + f"（连续帧复核未复现：{retry_gate}）").strip()

    audio_note = _mux_audio_stage(ledger, out_path, target_path, progress)
    ledger.meta["micro_segments"] = state.get("micro_history") or []
    ledger.meta["blocked_micro"] = state.get("blocked_micro") or []
    ledger.meta["retry_diagnosis"] = state.get("retry_diagnosis") or {}
    ledger.meta["retry_warnings"] = state.get("retry_warnings") or []
    ledger.meta["retry_gate"] = retry_gate
    ledger.meta["rework_restore"] = rework_restore
    quality["rework_restore"] = rework_restore
    ledger.meta["restore_summary"] = res.get("restore_summary") or state.get("restore_summary")
    rec = ledger.start("output_check")
    ok_out, out_msg = _output_check(out_path, res["frames"], meta)
    if ok_out:
        ledger.ok(rec, note=out_msg)
        quality["output_check_ok"] = True
    else:
        ledger.fail(rec, out_msg, code="video_decode_failed")
        quality["output_check_ok"] = False
        quality["verdict"] = "fail"
        quality["reason"] = f"输出检查未通过：{out_msg}" + (
            f"（原质评：{quality.get('reason')}）" if quality.get("reason") else "")
    progress(89, "成片自检：" + ("通过" if ok_out else "发现问题"))

    lead = ledger.start("report")
    progress(90, "生成处理报告")
    compare = _video_compare(out_dir, stamp, source_path, target_path, out_path,
                             state.get("samples"))
    report = _write_report(out_dir, stamp, "video", request, facts, plan, ledger.stages,
                           quality, {"output": out_path, "attempts": attempts,
                                     "audio": audio_note or "未处理",
                                     "output_check": out_msg,
                                     "frames": res["frames"],
                                     "quality_mode": quality_mode,
                                     "segments": len(state["segments"]),
                                     "frame_quality_map": len(state.get("frame_quality_map") or []),
                                     "micro_segments": state.get("micro_history") or [],
                                     "blocked_micro": state.get("blocked_micro") or [],
                                     "retry_diagnosis": state.get("retry_diagnosis") or {},
                                     "rework_restore": quality.get("rework_restore") or {},
                                     "rework_restore_failed": quality.get("rework_restore_failed") or 0,
                                     "retry_gate": retry_gate,
                                     "shots": state.get("shots") or [],
                                     "shots_stats": state.get("shots_stats") or {},
                                     "detection": res.get("detection"),
                                     "selective_restores": res["selective_restores"],
                                     "restore_summary": res.get("restore_summary") or {},
                                     "retries": retries, "compare": compare,
                                     "seconds": round(time.time() - t_start, 1),
                                     "replan": replan_history or [],
                                     "peak_mb": _peak_mb(),
                                     "threshold_note": thr_note,
                                     "runtime": f"{eng.status.device}（{eng.status.provider or '未知'}），{vram_msg}",
                                     "pipeline": ledger.path},
                           source_path, target_path)
    ledger.ok(lead, path=report)
    audio_stages = [s for s in ledger.stages if s.get("stage") == "audio_mux"]
    audio_mux_ok = bool(audio_stages and audio_stages[-1].get("status") == "ok")
    trace_doc = ledger.finish_trace(
        source_material=source_path, output_file=out_path,
        fusion_status=("off" if not _outer_blend_enabled() else "ok"),
        restore_status=("ok" if restore_wanted else "off"),
        lighting_status=("ok" if float(sched_args.get("illumination_strength") or 0) > 0 else "off"),
        frames=(res.get("frame_traces") or []),
        summary_extra={"output_check": out_msg, "output_check_ok": bool(ok_out),
                       "audio_mux_ok": audio_mux_ok, "audio": audio_note,
                       "quality_verdict": quality.get("verdict"),
                       "restore_summary": res.get("restore_summary") or {}})
    trace_path = _persist_process_trace(out_dir, stamp, trace_doc)
    ledger.meta["process_trace_path"] = trace_path
    ledger.save()
    # 成片自检未通过时任务整体不得标记为成功 done
    task_done = bool(ok_out)
    state.update(status=("done" if task_done else "failed"), output=out_path, report=report,
                 updated=datetime.now().isoformat(timespec="seconds"))
    _save_state(state_path, state)
    progress(100, "完成" if task_done else "成片自检未通过")
    return {"kind": "video", "output": out_path, "report": report,
            "quality": quality, "frames": res["frames"], "audio": audio_note,
            "plan": planner.explain(plan), "attempts": attempts, "retries": retries,
            "plan_doc": planner.plan_to_json(plan),
            "pipeline": ledger.path, "stages": ledger.summary()["stages"],
            "policy": plan.policy, "seconds": round(time.time() - t_start, 1),
            "output_check_ok": bool(ok_out), "audio_mux_ok": audio_mux_ok,
            "verdict": (str(quality.get("verdict") or "pass") if ok_out else "fail"),
            "final_status": ("done" if task_done else "failed"),
            "process_trace": trace_doc, "process_trace_path": trace_path,
            "restore_summary": res.get("restore_summary") or {},
            "resume": state_path, "segments": len(state["segments"])}


def resume_video(out_dir: str, stamp: str, progress: Progress = _noop) -> dict:
    """从 resume_<stamp>.json 续跑：已完成的片段不重算，只补剩余帧。

    续跑不重复“整段返工”，质评不达标时在报告里注明“续跑不自动重跑全片”。
    """
    t_start = time.time()
    path = _state_path(out_dir, stamp)
    if not os.path.exists(path):
        raise FileNotFoundError(f"找不到续跑记录：{path}")
    with open(path, "r", encoding="utf-8") as f:
        state = json.load(f)
    _validate_resume_paths(out_dir, stamp, state)
    if state.get("status") == "done":
        return {"kind": "video", "output": state.get("output"), "report": state.get("report"),
                "resumed": False, "frames": state.get("done_frames"), "pipeline": "",
                "note": "任务已完成，无需续跑"}

    target_path, source_path = state["target"], state["source"]
    if not os.path.exists(target_path) or not os.path.exists(source_path):
        raise RuntimeError("原始素材已被移动或删除，无法续跑")
    state = _repair_state(state)
    facts = MaterialFacts(**state["facts"])
    plan = _plan_from_dict(state["plan"])
    ledger = Ledger(os.path.join(out_dir, f"pipeline_{stamp}_resume.json"), "video")
    rec = ledger.start("resume", done_frames=state["done_frames"],
                       total_frames=state.get("total_frames"), segments=len(state["segments"]),
                       repaired_segments=state.get("repaired_segments", 0),
                       repaired_frames=state.get("repaired_frames", 0))
    meta = _video_meta(target_path)
    eng = registry.engine()
    if not eng.ensure_loaded():
        ledger.fail(rec, eng.status.detail or "换脸引擎未就绪")
        raise RuntimeError(eng.status.detail or "换脸引擎未就绪")
    face = _prepare_face(eng, source_path)
    embs = _person_embeddings(eng, {int(k): v for k, v in (state.get("persons") or {}).items()})
    ledger.ok(rec, resumed_from=state["done_frames"], person_ids=sorted(embs))
    swap_p = _step_params(plan, "swap_faces")
    blend_p = _step_params(plan, "blend_fusion")

    sched_args = dict(state.get("sched_args") or {})
    rec = ledger.start("process", resume=True, start=state["done_frames"],
                       face_parsing=sched_args.get("face_parsing"),
                       illumination_strength=sched_args.get("illumination_strength"))
    with _restore_model_for(
            eng, sched_args.get("restore_model") if bool(state.get("restore")) else ""):
        res = _process_segments(target_path, out_dir, stamp, meta, face, swap_p, blend_p,
                                plan, bool(state.get("restore")), True, state, progress, embs,
                                sched_args=sched_args)
    out_path = os.path.join(out_dir, f"result_{stamp}.mp4")
    okx, note = _concat_segments(state["segments"], out_path, meta)
    if not okx:
        ledger.fail(rec, note)
        raise RuntimeError(note)
    ledger.ok(rec, frames=res["frames"], segments=len(state["segments"]),
              detection=res.get("detection"), concat=note)

    _augment_samples(out_path, state, facts)
    rec = ledger.start("evaluate", threshold=plan.threshold,
                       quality_mode=state.get("quality_mode", "sample"))
    quality = _evaluate_samples(state, source_path, plan)
    _sync_quality_facts(facts, quality)
    frame_map, map_mode = _frame_quality_map(out_path, state, quality, source_path,
                                             plan.threshold)
    state["frame_quality_map"] = frame_map
    ledger.meta["frame_quality_map"] = frame_map
    quality["note"] = "续跑任务不自动整段返工，如需可重新发起"
    ledger.ok(rec, verdict=quality.get("verdict"), identity_min=quality.get("identity_min"),
              map_mode=map_mode, frame_map=len(frame_map))
    audio_note = _mux_audio_stage(ledger, out_path, target_path, progress)
    ledger.meta["micro_segments"] = state.get("micro_history") or []
    ledger.meta["blocked_micro"] = state.get("blocked_micro") or []

    rec = ledger.start("report")
    compare = _video_compare(out_dir, stamp, source_path, target_path, out_path,
                             state.get("samples"))
    report = _write_report(out_dir, stamp, "video", state.get("request", ""), facts, plan,
                           ledger.stages, quality,
                           {"output": out_path, "attempts": 1, "audio": audio_note,
                            "frames": res["frames"], "segments": len(state["segments"]),
                            "quality_mode": state.get("quality_mode", "sample"),
                            "frame_quality_map": len(state.get("frame_quality_map") or []),
                            "micro_segments": state.get("micro_history") or [],
                            "blocked_micro": state.get("blocked_micro") or [],
                            "shots": state.get("shots") or [],
                            "shots_stats": state.get("shots_stats") or {},
                            "retries": [], "compare": compare,
                            "repaired_segments": state.get("repaired_segments", 0),
                            "repaired_frames": state.get("repaired_frames", 0),
                            "valid_ranges": state.get("valid_ranges") or [],
                            "detection": res.get("detection"),
                            "seconds": round(time.time() - t_start, 1),
                            "pipeline": ledger.path, "resumed": True},
                           source_path, target_path)
    ledger.ok(rec, path=report)
    state.update(status="done", output=out_path, report=report,
                 updated=datetime.now().isoformat(timespec="seconds"))
    _save_state(path, state)
    progress(100, "续跑完成")
    return {"kind": "video", "output": out_path, "report": report, "quality": quality,
            "frames": res["frames"], "audio": audio_note, "plan": planner.explain(plan),
            "attempts": 1, "retries": [], "pipeline": ledger.path,
            "stages": ledger.summary()["stages"], "policy": plan.policy,
            "seconds": round(time.time() - t_start, 1), "resumed": True,
            "resume": path, "segments": len(state["segments"]),
            "repaired_segments": state.get("repaired_segments", 0),
            "repaired_frames": state.get("repaired_frames", 0)}


def find_resumable(out_dir: str) -> list[dict]:
    """列出该目录下未完成且素材仍在的续跑点，供界面“继续上次任务”使用。"""
    items = []
    if not os.path.isdir(out_dir):
        return items
    for name in sorted(os.listdir(out_dir)):
        if not (name.startswith("resume_") and name.endswith(".json")):
            continue
        try:
            with open(os.path.join(out_dir, name), "r", encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            continue
        if st.get("status") == "done":
            continue
        if not (os.path.exists(st.get("target", "")) and os.path.exists(st.get("source", ""))):
            continue
        segs = [s for s in st.get("segments", []) if os.path.exists(s.get("path", ""))]
        items.append({"stamp": st.get("stamp") or name[7:-5],
                      "done_frames": st.get("done_frames") or 0,
                      "total_frames": st.get("total_frames") or 0,
                      "segments": len(segs),
                      "target": os.path.basename(st.get("target", "")),
                      "updated": st.get("updated", "")})
    return items


# --------------------------------------------------------------------------
# 视频分片与续跑的内部实现
# --------------------------------------------------------------------------
def _state_path(out_dir: str, stamp: str) -> str:
    return os.path.join(out_dir, f"resume_{stamp}.json")


def _validate_resume_paths(out_dir: str, stamp: str, state: dict) -> None:
    """Fail closed on state-controlled paths before reading or deleting artifacts."""
    if not isinstance(state, dict):
        raise RuntimeError("续跑状态格式无效")
    out_root = Path(out_dir).expanduser().resolve()
    artifact_root = out_root / f"artifacts_{stamp}"
    segment_root = artifact_root / "segments"

    def require_inside(value: object, root: Path, field: str) -> None:
        raw = str(value or "").strip()
        if not raw:
            raise RuntimeError(f"续跑状态缺少{field}路径")
        try:
            resolved = Path(raw).expanduser().resolve()
            resolved.relative_to(root.resolve())
        except (OSError, ValueError, RuntimeError) as exc:
            raise RuntimeError(f"续跑{field}路径越出任务目录，已拒绝：{raw}") from exc

    segments = state.get("segments") or []
    if not isinstance(segments, list):
        raise RuntimeError("续跑状态的分片列表格式无效")
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            raise RuntimeError(f"续跑状态第 {index + 1} 个分片记录无效")
        require_inside(segment.get("path"), segment_root, "分片")
    samples = state.get("samples") or []
    if not isinstance(samples, list):
        raise RuntimeError("续跑状态的抽检帧列表格式无效")
    for index, sample in enumerate(samples):
        if not isinstance(sample, dict):
            raise RuntimeError(f"续跑状态第 {index + 1} 个抽检帧记录无效")
        require_inside(sample.get("path"), artifact_root, "抽检帧")
    if state.get("status") == "done":
        for field in ("output", "report"):
            value = state.get(field)
            if value:
                require_inside(value, out_root, field)


def _save_state(path: str, state: dict) -> None:
    state["updated"] = datetime.now().isoformat(timespec="seconds")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    replace_with_retry(tmp, path)


def _plan_doc(res: dict | None, fallback: dict | None = None) -> dict:
    if res and isinstance(res.get("plan_doc"), dict):
        return res["plan_doc"]
    return fallback or {}


def _tried_params(doc: dict) -> dict:
    out = {"threshold": doc.get("threshold"), "steps": []}
    for s in doc.get("steps") or []:
        out["steps"].append({"engine": s.get("engine"), "params": s.get("params") or {}})
    return out


def _failure_report(kind: str, out_dir: str, request: str, plan_doc: dict,
                    quality: dict, history: list[dict], seconds: float,
                    output: str = "", pipeline: str = "") -> str:
    """自动重规划仍未通过时，仍要留下可读报告，而不是只抛异常。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    plan = _plan_from_dict(plan_doc or {})
    facts = MaterialFacts(kind=kind)
    extra = {"output": output, "attempts": len(history) + 1, "seconds": round(seconds, 1),
             "replan": history, "pipeline": pipeline or "",
             "recommendations": (history[-1].get("recommendations") if history else [])}
    return _write_report(out_dir, stamp, kind, request, facts, plan,
                         [{"stage": "replan", "status": "failed" if history else "ok"}],
                         quality or {"verdict": "fail", "reason": "自动重规划未通过"},
                         extra, "", "")


def _run_with_replan(kind: str, run_once, args: tuple, kwargs: dict, *,
                     max_replans: int = 2, plan_override: dict | None = None,
                     request: str = "", out_dir: str = "") -> dict:
    """规划→执行→反思→重规划的外层循环。

    首次计划由 ``run_once`` 内部生成；一旦失败或质评未通过，就把失败证据交给
    ``planner.replan``，下一轮只执行修正计划。连续两次同一动作失败即停，避免
    无限循环。
    """
    attempts_allowed = max(0, int(max_replans)) + 1
    current = plan_override
    history: list[dict] = []
    attempted: list[dict] = []
    streak_action, streak = "", 0
    last = None
    t0 = time.time()
    progress = kwargs.get("progress") or _noop

    for idx in range(attempts_allowed):
        kw = dict(kwargs)
        kw["plan_override"] = current
        kw["replan_history"] = history
        try:
            res = run_once(*args, **kw)
            last = res
            quality = dict(res.get("quality") or {})
            doc = _plan_doc(res, current)
            if quality.get("verdict") == "pass":
                res["replan"] = {"attempts": idx + 1, "history": history,
                                 "attempted_plans": attempted, "stopped": False}
                return res
            failure = replanner.FailureFacts(
                kind=kind, attempt=idx + 1, stage="evaluate",
                reason=str(quality.get("reason") or quality.get("defect") or "质评未通过"),
                quality=quality, tried_params=_tried_params(doc),
                action=replanner.classify("evaluate", str(quality.get("reason") or ""), quality),
                previous_plan=doc)
            stages = res.get("stages") or []
        except Cancelled:
            raise
        except (NameError, TypeError, SyntaxError, AttributeError):
            # 编程级缺陷无法通过调整计划参数修复：立即抛出真实异常，避免多轮无效重规划掩盖根因
            raise
        except Exception as exc:
            last = None
            doc = _plan_doc(None, current) or planner.plan_to_json(
                planner.make_plan(request, MaterialFacts(kind=kind), use_ai=False))
            failure = replanner.FailureFacts(
                kind=kind, attempt=idx + 1, stage="执行", reason=str(exc),
                quality={}, tried_params=_tried_params(doc),
                action=replanner.classify("执行", str(exc), {}),
                error=str(exc), previous_plan=doc)
            stages = [{"stage": "执行", "status": "failed", "error": str(exc)}]

        history.append({"attempt": idx + 1, "stage": failure.stage,
                        "reason": failure.reason, "action": failure.action,
                        "quality": failure.quality, "tried_params": failure.tried_params,
                        "plan": doc,
                        "recommendations": replanner.recommendations(failure)})
        attempted.append({"attempt": idx + 1, "plan": doc})

        if failure.action == streak_action:
            streak += 1
        else:
            streak_action, streak = failure.action, 1
        if streak >= 2:
            history[-1]["stop_reason"] = "同一动作连续失败 2 次，停止自动重规划"
            break
        if idx >= attempts_allowed - 1:
            history[-1]["stop_reason"] = f"已达到最多 {max_replans} 轮重规划"
            break

        progress(min(95, 20 + 15 * (idx + 1)),
                 f"第 {idx + 1} 轮未通过（{failure.action}），正在重规划…")
        try:
            nxt = planner.replan(failure, doc, stages, failure.quality,
                                 use_ai=bool(kwargs.get("use_ai", True)))
            current = planner.plan_to_json(nxt)
        except Exception as exc:
            history[-1]["replan_error"] = str(exc)
            history[-1]["stop_reason"] = f"重规划失败：{exc}"
            break

    quality = dict((last or {}).get("quality") or {})
    doc = _plan_doc(last, current)
    report = _failure_report(kind, out_dir, request,
                             doc, quality, history, time.time() - t0,
                             output=(last or {}).get("output", ""),
                             pipeline=(last or {}).get("pipeline", ""))
    out = dict(last or {})
    out.update({"kind": kind, "output": out.get("output", ""),
                "report": report, "quality": quality or
                {"verdict": "fail", "reason": "自动重规划未通过"},
                "plan": planner.explain(_plan_from_dict(doc)),
                "stages": stages,
                "replan": {"attempts": len(history), "history": history,
                           "attempted_plans": attempted, "stopped": True,
                           "recommendations": history[-1].get("recommendations", []) if history else []},
                "seconds": round(time.time() - t0, 1)})
    return out


def run_image(source_path: str, target_path: str, request: str, out_dir: str,
              progress: Progress = _noop, use_ai: bool = True,
              threshold_override: float | None = None,
              person_thumbs: dict[int, str] | None = None,
              max_replans: int = 2, plan_override: dict | None = None,
              optimize: bool | None = None) -> dict:
    """图片任务入口。``optimize=None`` 跟随设置里的“AI 二次优化”开关。"""
    return _run_with_replan(
        "image", _run_image_once,
        (source_path, target_path, request, out_dir),
        {"progress": progress, "use_ai": use_ai, "threshold_override": threshold_override,
         "person_thumbs": person_thumbs, "optimize": optimize},
        max_replans=max_replans, plan_override=plan_override,
        request=request, out_dir=out_dir)


def run_video(source_path: str, target_path: str, request: str, out_dir: str,
              progress: Progress = _noop, use_ai: bool = True,
              max_frames: int = 0, threshold_override: float | None = None,
              segment_frames: int = SEGMENT_FRAMES,
              force_restore: bool | None = None,
              person_thumbs: dict[int, str] | None = None,
              quality_mode: str = "sample",
              max_replans: int = 2, plan_override: dict | None = None) -> dict:
    return _run_with_replan(
        "video", _run_video_once,
        (source_path, target_path, request, out_dir),
        {"progress": progress, "use_ai": use_ai, "max_frames": max_frames,
         "threshold_override": threshold_override, "segment_frames": segment_frames,
         "force_restore": force_restore, "person_thumbs": person_thumbs,
         "quality_mode": quality_mode},
        max_replans=max_replans, plan_override=plan_override,
        request=request, out_dir=out_dir)


def optimize_output(output_path: str, *, source_path: str = "", source_box=None,
                    original_path: str = "", goal: str = "", out_dir: str = "",
                    use_ai: bool = False, progress: Progress = _noop) -> dict:
    """对外入口：对一张已导出的合成结果做 AI 二次优化。

    AR 手动合成、成果页、AI 工作台的"深度优化"都走这里，行为一致：
    规则优化先跑（不依赖大模型），``use_ai=True`` 时再让大模型自己调工具。
    优化结果另存为新文件，绝不覆盖原输出。
    """
    from . import agent as ai_agent
    progress(5, "读取合成结果")
    res = ai_agent.optimize_file(output_path, source_path=source_path,
                                 source_box=source_box, original_path=original_path,
                                 goal=goal, out_dir=out_dir, use_ai=use_ai)
    progress(100, "优化完成")
    actions = list(res.get("actions") or [])
    notes = list(res.get("notes") or [])
    return {key: value for key, value in res.items() if key != "image"} | {
        "note": "；".join([*actions, *notes]) or "没有需要调整的地方",
        "actions": actions}


def preview_plan(source_path: str, target_path: str, request: str, *,
                 use_ai: bool = True, threshold_override: float | None = None,
                 person_thumbs: dict[int, str] | None = None,
                 max_frames: int = 0, quality_mode: str = "sample") -> dict:
    """只做分析+规划，不执行任何换脸/修复；供 GUI 预览与用户改参。"""
    request = (request or "").strip() or "自然真实地把来源照片里的脸换到目标画面里的人脸上"
    src = analyze_source(source_path)
    if os.path.splitext(target_path)[1].lower() in (".mp4", ".mov", ".mkv", ".avi", ".webm"):
        quality_mode = "full" if str(quality_mode).lower() in ("full", "all") else "sample"
        meta = _video_meta(target_path)
        planned = min(meta["frames"], max_frames) if max_frames else meta["frames"]
        if quality_mode == "full" and planned > 600:
            raise RuntimeError(
                f"全帧质评最多 600 帧（当前 {planned} 帧）；请先截短视频或设 max_frames")
        stats = analyze_video(target_path)
        facts = MaterialFacts(kind="video", width=meta["width"], height=meta["height"],
                              duration=meta["duration"], fps=meta["fps"],
                              faces=stats["faces"], people=stats["people"],
                              source_suitable=src["suitable"], source_tips=src["tips"],
                              sharpness=stats["sharpness"], min_face=stats["min_face"],
                              motion=stats["motion"], face_ratio=stats["face_ratio"],
                              face_frames=stats["face_frames"],
                              side_ratio=stats["side_ratio"], blur_ratio=stats["blur_ratio"],
                              occlusion_ratio=stats["occlusion_ratio"],
                              occlusion_types=stats["occlusion_types"],
                              occluded_frames=stats.get("occluded_frames") or [],
                              motion_blur_type=stats["motion_blur_type"],
                              blur_frames=stats["blur_frames"],
                              target_notes=stats["notes"], tracks=stats["tracks"],
                              size_mb=round(os.path.getsize(target_path) / 1048576, 2))
        kind = "video"
    else:
        img = cv2.imdecode(np.fromfile(target_path, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise RuntimeError(f"目标图片读不出来：{target_path}")
        det = registry.get("detect_faces").run(image=img)
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        facts = MaterialFacts(kind="image", width=img.shape[1], height=img.shape[0],
                              faces=det["count"], people=det["count"],
                              source_suitable=src["suitable"], source_tips=src["tips"],
                              sharpness=float(cv2.Laplacian(gray, cv2.CV_64F).var()),
                              min_face=float(min((min(f["box"][2], f["box"][3])
                                                  for f in det["faces"]), default=0.0)),
                              size_mb=round(os.path.getsize(target_path) / 1048576, 2))
        kind = "image"
    plan = planner.make_plan(request, facts, use_ai=use_ai,
                             person_ids=sorted(person_thumbs or {}) or None)
    if threshold_override is not None:
        plan.threshold = threshold_override
        thr_note = ""
    else:
        plan.threshold, thr_note = _adapt_threshold(plan.threshold, facts)
    policy.ensure_executable(plan.steps)
    understanding = plan.understanding or (
        f"把来源照片里的脸换到目标{'视频' if kind == 'video' else '图片'}中"
        + ("所有人物" if plan.swap_all else "主要人物") + "的脸上")
    analysis = plan.analysis or facts.as_text()
    expected = plan.expected or (
        f"输出一段 {facts.width}×{facts.height} 的换脸视频"
        if kind == "video" else f"输出一张 {facts.width}×{facts.height} 的换脸图片")
    risks = list(dict.fromkeys((plan.risks or []) + [t for t in facts.target_notes if t]))
    questions = plan.questions or []
    return {"kind": kind, "plan": planner.plan_to_json(plan),
            "plan_text": planner.explain(plan),
            "understanding": understanding, "analysis": analysis,
            "expected": expected, "risks": risks, "questions": questions,
            "ready": not questions,
            "facts": asdict(facts), "threshold_note": thr_note,
            "quality_mode": quality_mode}


def _plan_from_dict(d: dict) -> Plan:
    steps = [PlanStep(str(s.get("engine") or ""), str(s.get("why") or ""),
                      dict(s.get("params") or {})) for s in (d.get("steps") or [])]
    return planner.normalize_swap_scope(Plan(
        summary=str(d.get("summary") or ""), steps=steps,
        restore=bool(d.get("restore")), swap_all=bool(d.get("swap_all", True)),
        threshold=float(d.get("threshold") or 0.45),
        note=str(d.get("note") or ""), source=str(d.get("source") or "规则"),
        policy=dict(d.get("policy") or {}),
        target_person_ids=[int(x) for x in (d.get("target_person_ids") or [])],
        understanding=str(d.get("understanding") or ""),
        analysis=str(d.get("analysis") or ""),
        expected=str(d.get("expected") or ""),
        risks=[str(x) for x in (d.get("risks") or []) if str(x)][:6],
        questions=[str(x) for x in (d.get("questions") or []) if str(x)][:6]))


def _segment_ok(seg: dict) -> bool:
    """分片完整性：文件存在、能打开、帧数与记录对得上（防止半截文件被拼进成片）。"""
    path = seg.get("path", "")
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return False
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        return False
    try:
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        ok, frame = cap.read()
    finally:
        cap.release()
    expect = int(seg.get("frames") or 0)
    if not ok or frame is None or n <= 0:
        return False
    return abs(n - expect) <= 1 if expect else True


def _decoded_frames(path: str) -> int:
    """实际能解码出的帧数；文件存在但片尾截断时返回真实可读长度。"""
    if not path or not os.path.exists(path):
        return 0
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        return 0
    n = 0
    try:
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            n += 1
    finally:
        cap.release()
    return n


def _repair_state(state: dict) -> dict:
    """按帧区间修复续跑点：坏片只回退到最后可解码帧，不整片丢弃。

    - 完整片：保留；
    - 片尾截断：把该片 end 收缩到实际可解码帧，后续片丢弃（帧序不能跳）；
    - 完全坏片：该片及之后丢弃。
    """
    keep: list[dict] = []
    repaired_frames = 0
    originals = list(state.get("segments", []))
    for seg in originals:
        start = int(seg["start"])
        expect = int(seg.get("frames") or 0)
        got = _decoded_frames(seg.get("path", ""))
        if got >= max(1, expect - 1):
            if got != expect:
                seg["frames"] = got
                seg["end"] = start + got
                seg["repaired_frames"] = expect - got
                repaired_frames += expect - got
            keep.append(seg)
            continue
        if got > 0 and got < expect:
            # 片尾少数帧坏了：只回退这几帧，保留可解码区间
            seg["frames"] = got
            seg["end"] = start + got
            seg["repaired_frames"] = expect - got
            repaired_frames += expect - got
            keep.append(seg)
        break
    dropped = len(originals) - len(keep)
    state["segments"] = keep
    state["done_frames"] = keep[-1]["end"] if keep else 0
    if dropped:
        state["repaired_segments"] = dropped
    if repaired_frames:
        state["repaired_frames"] = repaired_frames
    state["valid_ranges"] = [{"start": int(s["start"]), "end": int(s["end"])}
                             for s in keep]
    return state


def _sync_shots(state: dict, meta: dict, target_path: str = "") -> None:
    """把分段表同步成镜头表（v6.3.1：保留已有镜头质量/返工/独立参数）。"""
    try:
        from ..pipeline.shot_plan import ShotPlan

        previous = None
        if state.get("shots"):
            previous = ShotPlan.from_dict({
                "shots": state.get("shots") or [],
                "fps": float(meta.get("fps") or 25.0),
                "total_frames": int(state.get("total_frames") or 0)})
        params = {"threshold": state.get("threshold"),
                  "restore": bool(state.get("restore")),
                  "quality_mode": state.get("quality_mode"),
                  "segment_frames": state.get("segment_frames")}
        plan = ShotPlan.from_segments(
            state.get("segments") or [], fps=float(meta.get("fps") or 25.0),
            source=str(target_path or ""), requirement=str(state.get("request") or ""),
            tool="swap_faces", total_frames=int(state.get("total_frames") or 0),
            params=params)
        plan.preserve_from(previous)
        state["shots"] = plan.to_dict()["shots"]
        state["shots_stats"] = plan.stats()
        state.pop("shots_error", None)
    except Exception as exc:
        # 镜头同步失败不能影响主流程，但原因必须留痕（不静默吞掉）
        state["shots_error"] = f"{type(exc).__name__}: {exc}"


def _record_shot_rework(state: dict, *, indexes=None, frames=None,
                        reason: str = "") -> None:
    """把返工事件写进镜头表：只改 state["shots"]，不影响执行逻辑。"""
    try:
        from ..pipeline.shot_plan import ShotPlan

        plan = ShotPlan.from_dict({"shots": state.get("shots") or [],
                                   "fps": state.get("fps") or 25.0,
                                   "total_frames": state.get("total_frames") or 0})
        if not plan.shots:
            return
        hit: set[str] = set()
        for idx in (indexes or []):
            shot = plan.by_index(int(idx))
            if shot is not None:
                hit.add(shot.id)
        for fr in (frames or []):
            shot = plan.shot_at_frame(int(fr))
            if shot is not None:
                hit.add(shot.id)
        for sid in sorted(hit):
            plan.record_rework(sid, reason or "质量返工")
        state["shots"] = plan.to_dict()["shots"]
        state["shots_stats"] = plan.stats()
        state.pop("shots_error", None)
    except Exception as exc:
        state["shots_error"] = f"{type(exc).__name__}: {exc}"


def _process_segments(target_path: str, out_dir: str, stamp: str, meta: dict,
                      face, swap_p: dict, blend_p: dict, plan: Plan, restore: bool,
                      selective: bool, state: dict, progress: Progress,
                      embs: dict[int, np.ndarray] | None = None,
                      sched_args: dict | None = None) -> dict:
    """按 segment_frames 分片写入；每片结束落盘一次状态，进程被杀也能续。"""
    eng = registry.engine()          # 整段只取一次，避免每帧查单例
    sched_args = dict(sched_args or {})
    key_every = (0 if bool(settings.get("perf_adaptive_tracking", True))
                 else max(1, int(settings.get("tracking_key_every", 8) or 8)))
    tracker = TrackedDetector(lambda f: eng.detect(f), key_every=key_every)
    emb_cache: dict = {}             # 相邻帧人脸框稳定时复用身份向量
    cap = cv2.VideoCapture(target_path)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    limit = state.get("total_frames") or (min(total, state["max_frames"])
                                          if state.get("max_frames") else total)
    limit = int(limit)
    state["total_frames"] = limit
    start = int(state.get("done_frames") or 0)
    # 逻辑分片仍按 segment_frames 记录，但物理落盘再切成 10–20 帧微片：
    # 返工时只替换含问题帧的那一个文件，其他微片字节不动，才能做到 SHA256 不变。
    seg_frames = min(int(state["segment_frames"]), _micro_span(limit))
    state["micro_frames"] = seg_frames
    # 全帧模式逐帧留样；抽样模式按"每 2 秒一帧 + 每个分片至少 1 帧"取，
    # 上限 12 帧（P7-A/D-3：原先 150 帧只抽 3 帧、10 片只看 3 片，覆盖面过低）。
    quality_mode = state.get("quality_mode", "sample")
    if quality_mode == "full":
        sample_k = max(1, limit)
        sample_at = set(range(1, limit + 1))
    else:
        # 真正落盘的分片长度是 min(分片配置, 微片窗口)，抽样必须按这个真实长度算，
        # 否则 150 帧 720p（配置 300 帧/片、实际 10 片）会被当成 1 片，抽样仍只有 3 帧。
        seg_len = min(max(1, int(state.get("segment_frames") or limit or 1)),
                      max(1, _micro_span(limit)))
        targets = _sample_targets(limit, float(meta.get("fps") or 25.0), seg_len)
        sample_k = len(targets)
        sample_at = set(targets)
    seg_dir = os.path.join(_artifact_dir(out_dir, stamp), "segments")
    os.makedirs(seg_dir, exist_ok=True)
    # P4-B：每个视频任务在所在线程内重置解析遮罩缓存，避免上一任务的轨迹/遮罩残留
    try:
        from app.core import parsing_mask_cache

        parsing_mask_cache.reset()
    except Exception as exc:
        note_swallowed("app/ai/assistant.py:_process_segments:parsing_cache_reset", exc)
    seg_idx = len(state["segments"])
    size = (int(meta["width"]), int(meta["height"]))
    fps = max(1.0, float(meta["fps"]))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start)

    frame_no, produced, swapped, fixed = start, 0, 0, 0
    restore_strengths: list[float] = []
    restore_trace_rows: list[dict] = []
    frame_trace_rows: list[dict] = []
    blend_m: dict = {}
    writer, seg = None, None
    while frame_no < limit:
        ok, frame = cap.read()
        if not ok:
            break
        t_frame_start = time.perf_counter()
        if writer is None:
            seg_idx += 1
            seg_path = os.path.join(seg_dir, f"seg_{seg_idx:04d}.mp4")
            writer = video_write.open_writer(seg_path, fps, size)
            if not writer.isOpened():
                cap.release()
                raise RuntimeError("视频写入失败（编码器不可用）")
            seg = {"index": seg_idx, "path": seg_path, "start": frame_no, "frames": 0}
        faces = tracker.detect(frame)
        if embs:
            targets, faces = _person_targets(eng, frame, embs, cache=emb_cache, faces=faces)
        else:
            targets = None
        swap_details: list = []
        eff_rs = 0.0
        if embs and not targets:
            # 这一帧没有出现选中人物：原样保留，不换、不融合、不修复
            out, n = frame, 0
        else:
            seg_rs = float(sched_args.get("restore_strength") or 0.0)
            out, n = eng.swap(frame, face, targets, restore=restore,
                              restore_strength=seg_rs,
                              color=bool(swap_p.get("color", True)),
                              feather=float(swap_p.get("feather", 0.22)),
                              only_largest=_only_largest(swap_p, plan, embs),
                              faces=faces,
                              face_parsing=sched_args.get("face_parsing"),
                              illumination_strength=sched_args.get("illumination_strength"))
            swap_details = (eng.last_swap_info or {}).get("restore_details") or []
            # F1：统一走 _outer_blend 助手；OFF 时保持引擎内部合成结果，不做外层回填
            out, _ = _outer_blend(frame, out, blend_p,
                                  illum_strength=sched_args.get("illumination_strength"),
                                  faces=faces)
            blend_m = dict(_LAST_OUTER_BLEND_INFO)
            eff_rs = 0.0
            if restore and seg_rs and float(seg_rs) > 0:
                # 调度开启 restore 时按调度给定强度执行（若 eng.swap 未产生 details 如 selective 分支，仍记录目标强度）
                eff_rs = float(seg_rs)
            elif restore:
                pol_def = scheduler.adaptive_restore_strength(scheduler.RESTORE_DEFAULT_STRENGTH)
                eff_rs = float(pol_def.get("strength") or 0.0) if pol_def.get("run") else 0.0
            if swap_details:
                real = [d.get("restore_strength") for d in swap_details if d.get("restore_status") == "restored"]
                if real:
                    eff_rs = sum(float(x) for x in real) / len(real)
            if eff_rs > 0 and n > 0:
                restore_strengths.append(round(eff_rs, 3))
                if len(restore_trace_rows) < 400 and (frame_no % 10 == 0 or swap_details):
                    restore_trace_rows.append({"frame": frame_no, "strength": round(eff_rs, 3),
                                               "details": swap_details[:3]})
            if bool((_step_params(plan, "restore_faces") or {}).get("usm")):
                out = registry.get("restore_faces").run(
                    image=out, strength=1.0, usm=True)["image"]
                fixed += 1
            elif selective and not restore:
                face_soft = (any(quality_assessment.region_laplacian_var(out, f.box, "face") < 25.0 for f in faces)
                             if faces else False)
                if face_soft:
                    out = registry.get("restore_faces").run(
                        image=out, strength=scheduler.retry_restore_base_strength())["image"]
                    fixed += 1
        writer.write(out)
        produced += 1
        swapped += n
        seg["frames"] += 1
        if len(frame_trace_rows) < 2000:
            _sharp_vals = [float(d["sharpness_after"]) for d in swap_details
                           if d.get("sharpness_after") is not None]
            frame_trace_rows.append({
                "frame": int(frame_no - 1), "detected": len(faces or []),
                "target_id": None, "identity": None,
                "box": [round(float(v), 1) for v in faces[0].box] if faces else None,
                "blend_status": "blended" if n > 0 else "bypassed",
                "swapped": int(n),
                "restore_status": ("restored" if eff_rs > 0 and n > 0 else ("off" if not restore else "skipped")),
                "illumination_status": ("on" if float(sched_args.get("illumination_strength") or 0) > 0 else "off"),
                "identity_before": None, "identity_after": None,
                "sharpness_face": round(sum(_sharp_vals) / len(_sharp_vals), 2) if _sharp_vals else None,
                "sharpness_background": None,
                "seconds": round(time.perf_counter() - t_frame_start, 4),
                "error_code": "", "retries": 0,
            })
        frame_no += 1
        if len(state["samples"]) < sample_k and frame_no in sample_at:
            sp = os.path.join(_artifact_dir(out_dir, stamp), f"sample_{len(state['samples']) + 1}.jpg")
            cv2.imencode(".jpg", out, [int(cv2.IMWRITE_JPEG_QUALITY), 92])[1].tofile(sp)
            state["samples"].append({"path": sp, "frame": max(0, frame_no - 1)})
        if seg["frames"] >= seg_frames or frame_no >= limit:
            writer.release()
            writer = None
            seg["end"] = frame_no
            state["segments"].append(seg)
            state["done_frames"] = frame_no
            _sync_shots(state, meta, target_path)
            _save_state(_state_path(out_dir, stamp), state)
            progress(30 + int(50 * frame_no / max(1, limit)),
                     f"已处理 {frame_no}/{limit} 帧（第 {seg['index']} 片已落盘）")
    cap.release()
    if writer is not None:
        writer.release()
        seg["end"] = frame_no
        state["segments"].append(seg)
        state["done_frames"] = frame_no
        _sync_shots(state, meta, target_path)
        _save_state(_state_path(out_dir, stamp), state)
    det = dict(tracker.stats)
    det["full_ratio"] = round(det["full_detections"] / max(1, det["frames"]), 3)
    det["detect_reduction"] = round(1.0 - det["full_ratio"], 3)
    det["avg_ms"] = round((det["detect_ms"] + det["track_ms"]) / max(1, det["frames"]), 2)
    state["detection"] = det
    restore_trace_path = ""
    if restore_trace_rows:
        restore_trace_path = os.path.join(_artifact_dir(out_dir, stamp),
                                          f"restore_trace_{stamp}_{len(state.get('segments') or [])}.json")
        tmp_rt = restore_trace_path + ".tmp"
        with open(tmp_rt, "w", encoding="utf-8") as f:
            json.dump(restore_trace_rows, f, ensure_ascii=False, default=str)
        replace_with_retry(tmp_rt, restore_trace_path)
    state["restore_summary"] = {
        "strength_used": round(float((sched_args or {}).get("restore_strength") or 0.0), 4),
        "restored_frames": len(restore_strengths),
        "avg_strength": round(sum(restore_strengths) / len(restore_strengths), 4) if restore_strengths else 0.0,
        "selective_restores": fixed,
    }
    return {"frames": produced, "face_swaps": swapped, "selective_restores": fixed,
            "detection": det, "restore_summary": state["restore_summary"],
            "restore_trace_path": restore_trace_path,
            "frame_traces": frame_trace_rows,
            "blend_mode": blend_m.get("blend_mode", "unknown")}


def _quality_actions(defect: str) -> list[str]:
    """把单帧缺陷映射到最小可执行步骤；一个帧可以同时需要多步。"""
    d = (defect or "").lower()
    if d in ("identity", "occlusion", "expression"):
        return ["swap", "blend"]
    if d == "sharpness":
        return ["restore"]
    if d in ("seam", "edge", "flicker"):
        return ["blend"]
    return ["swap", "blend"]


def _frame_map_from_quality(quality: dict) -> list[dict]:
    """把质评结果转成逐帧质量图；frame 优先用已映射的真实帧号。"""
    out = []
    sf = quality.get("sample_frames") or []
    for i, p in enumerate(quality.get("per_frame") or []):
        frame = p.get("frame")
        if frame is None and i < len(sf):
            frame = sf[i]
        if frame is None:
            continue
        defect = p.get("defect") or ""
        out.append({"frame": int(frame), "verdict": p.get("verdict") or "pass",
                    "defect": defect, "reason": p.get("reason") or "",
                    "actions": _quality_actions(defect) if p.get("verdict") != "pass" else [],
                    "identity": p.get("identity"), "sharpness": p.get("sharpness")})
    return sorted(out, key=lambda r: r["frame"])


def _frame_quality_map(out_path: str, state: dict, quality: dict,
                       source_path: str, threshold: float = 0.45) -> tuple[list[dict], str]:
    """生成帧级质量图。

    全帧模式下直接用质评结果；抽样模式只对出问题的分片补算整片逐帧，
    避免为了定位问题把整条长视频都重算一遍。
    """
    total = int(state.get("total_frames") or 0)
    if quality.get("frames_checked") == total and quality.get("per_frame"):
        return _frame_map_from_quality(quality), "full"
    rows = _frame_map_from_quality(quality)
    bad = [r for r in rows if r["verdict"] != "pass"]
    if not bad:
        return rows, "samples"
    bad_segs = _bad_segments(quality, state.get("segments") or [])
    if not bad_segs:
        return rows, "samples"
    for seg in bad_segs:
        cap = cv2.VideoCapture(seg["path"])

        def _stream(cap=cap):
            """逐帧产出，避免把整段坏分片（几百帧 1080p）读进内存。"""
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                yield frame

        try:
            q = registry.evaluate_sequence(_stream(), source_path, None, threshold)
        finally:
            cap.release()
        if not int(q.get("frames_checked") or 0):
            continue
        for p in _frame_map_from_quality(q):
            p["frame"] += int(seg["start"])
            # 用真实帧号覆盖样帧估算，避免同一帧两份结论
            rows = [r for r in rows if r["frame"] != p["frame"]] + [p]
    return sorted({r["frame"]: r for r in rows}.values(), key=lambda r: r["frame"]), "affected_segments"


def _sample_targets(limit: int, fps: float, seg_len: int) -> list[int]:
    """抽样模式的落点（1 基、按帧号）。

    P7-A/D-3：原实现是 ``3 if limit<=120 else min(6, max(3, limit//40))``，
    150 帧只抽 3 帧、10 个分片只看 3 片。现在按"每 2 秒一帧 + 每个分片至少一帧"取，
    上限 12、下限 3，并把最后一帧纳入（片尾最容易漏检）。
    """
    limit = max(0, int(limit))
    if not limit:
        return []
    seg_len = max(1, int(seg_len or limit))
    segs_n = max(1, int((limit + seg_len - 1) // seg_len))
    by_time = max(3, int(round((float(limit) / max(1.0, float(fps or 25.0))) / 2.0)))
    k = min(SAMPLE_MAX, max(SAMPLE_MIN, segs_n, by_time))
    targets = {max(1, min(limit, int(round(limit * (i + 0.5) / k)))) for i in range(k)}
    targets.add(limit)
    # 每个分片中心补一帧，直到用满 12 个名额（保证没有一整片从未被检查）
    for s in range(segs_n):
        if len(targets) >= SAMPLE_MAX:
            break
        targets.add(max(1, min(limit, int(round(s * seg_len + seg_len / 2.0)))))
    out = sorted(targets)
    return out[:SAMPLE_MAX]


def _micro_span(total_frames: int) -> int:
    """微片窗口：200 帧分片用 20 帧，短测试片按总长缩到 10 帧，避免动辄整片。"""
    total = max(1, int(total_frames or 1))
    return min(MICRO_SEGMENT_FRAMES, max(10 if total >= 20 else total, total // 10))


def _micro_runs(frame_map: list[dict], min_gap: int = 0,
                segments: list[dict] | None = None, span: int = 0) -> list[dict]:
    """把不通过帧按连续区间合并成微片；span>0 时扩成 10–20 帧窗口。

    - 只在不合格帧所在分片内扩窗，避免微片跨片去动别的分片；
    - 一个窗口最多 span 帧，长缺陷按 span 切段；
    - `frames` 仍只列真正不合格的帧，`window_frames` 是实际重跑窗口。
    """
    bad = sorted((r for r in frame_map if r["verdict"] != "pass"),
                 key=lambda r: int(r["frame"]))
    if not bad:
        return []
    groups: list[tuple[int, int, list[dict]]] = []
    if segments:
        for seg in segments:
            lo, hi = int(seg["start"]), int(seg["end"])
            rows = [r for r in bad if lo <= int(r["frame"]) < hi]
            if rows:
                groups.append((lo, hi, rows))
    else:
        lo = int(bad[0]["frame"])
        hi = int(bad[-1]["frame"]) + 1
        groups.append((lo, hi, bad))

    runs: list[dict] = []
    for lo, hi, rows in groups:
        raw: list[dict] = []
        for r in rows:
            f = int(r["frame"])
            if raw and f <= raw[-1]["end"] + min_gap:
                raw[-1]["end"] = max(raw[-1]["end"], f + 1)
                raw[-1]["frames"].append(f)
                raw[-1]["actions"] = sorted(set(raw[-1]["actions"])
                                            | set(r.get("actions") or []))
                raw[-1]["defects"] = sorted(set(raw[-1]["defects"])
                                             | {r.get("defect") or ""})
            else:
                raw.append({"start": f, "end": f + 1, "frames": [f],
                            "actions": list(r.get("actions") or []),
                            "defects": [r.get("defect") or ""]})
        for r in raw:
            if span <= 0:
                r["count"] = len(r["frames"])
                r["window_frames"] = len(r["frames"])
                runs.append(r)
                continue
            # 长缺陷按 span 切块；短缺陷围绕中心扩到 span，且不越过分片边界
            cur = r["start"]
            while cur < r["end"]:
                chunk_end = min(r["end"], cur + span)
                chunk_frames = [f for f in r["frames"] if cur <= f < chunk_end]
                if not chunk_frames:
                    cur = chunk_end
                    continue
                if chunk_end - cur < span:
                    center = (chunk_frames[0] + chunk_frames[-1] + 1) // 2
                    w0 = max(lo, center - span // 2)
                    w1 = min(hi, w0 + span)
                    if w1 < chunk_end:
                        w1 = chunk_end
                        w0 = max(lo, w1 - span)
                else:
                    w0, w1 = cur, chunk_end
                runs.append({"start": w0, "end": w1, "frames": chunk_frames,
                             "actions": list(r["actions"]),
                             "defects": list(r["defects"]), "count": len(chunk_frames),
                             "window_frames": w1 - w0})
                cur = chunk_end
    return runs


def _rework_micro(target_path: str, out_path: str, segments: list[dict], meta: dict, face,
                  swap_p: dict, blend_p: dict, plan: Plan, embs: dict | None,
                  frame_map: list[dict], progress: Progress, note: str,
                  span: int = 0, sched_args: dict | None = None) -> dict:
    """只对不通过帧执行对应步骤，未涉及帧原样复用；按分片原子替换。

    span>0 时重跑窗口 = 问题帧附近 10–20 帧；窗口内合格帧只复制不重算，
    这样既能把改动限制在微片，也不会把整片几百帧都送进换脸模型。
    """
    eng = registry.engine()
    sched_args = dict(sched_args or {})
    bad = {int(r["frame"]): r for r in frame_map if r["verdict"] != "pass"}
    if not bad:
        return {"frames": 0, "micro_segments": [], "face_swaps": 0, "segments": []}
    runs_all = _micro_runs(frame_map, segments=segments, span=span)
    selected = {f for run in runs_all for f in range(int(run["start"]), int(run["end"]))}
    cap_t = cv2.VideoCapture(target_path)
    if not cap_t.isOpened():
        raise RuntimeError("微片返工打不开原视频")
    fps = max(1.0, float(meta["fps"]))
    size = (int(meta["width"]), int(meta["height"]))
    done, micros, swapped, reworked = [], [], 0, 0
    try:
        for seg in segments:
            start, end = int(seg["start"]), int(seg["end"])
            seg_bad = [(f, r) for f, r in bad.items() if start <= f < end]
            if not seg_bad:
                continue
            # 每个分片只打开一次，未涉及帧直接从当前成片复制
            cap_o = cv2.VideoCapture(seg["path"])
            tmp = seg["path"] + ".micro.mp4"
            writer = video_write.open_writer(tmp, fps, size)
            if not writer.isOpened():
                cap_o.release()
                raise RuntimeError("微片返工写入失败（编码器不可用）")
            got = 0
            while got < end - start:
                ok_o, cur = cap_o.read()
                if not ok_o:
                    break
                f = start + got
                if f not in selected:
                    writer.write(cur)
                    got += 1
                    continue
                if f not in bad:
                    # 微片窗口内的合格帧：不重算，只复制当前成片，保证窗口连续
                    writer.write(cur)
                    reworked += 1
                    got += 1
                    continue
                cap_t.set(cv2.CAP_PROP_POS_FRAMES, f)
                ok_t, original = cap_t.read()
                if not ok_t:
                    writer.release()
                    cap_o.release()
                    if os.path.exists(tmp):
                        os.remove(tmp)
                    raise RuntimeError(f"微片返工读不到原片第 {f + 1} 帧")
                actions = set(bad[f].get("actions") or [])
                out, n = cur, 0
                if "swap" in actions:
                    if embs:
                        targets, faces = _person_targets(eng, original, embs)
                    else:
                        targets, faces = None, None
                    if not (embs and not targets):
                        out, n = eng.swap(original, face, targets, restore=False,
                                          color=bool(swap_p.get("color", True)),
                                          feather=float(swap_p.get("feather", 0.22)),
                                          only_largest=_only_largest(swap_p, plan, embs),
                                          faces=faces,
                                          face_parsing=sched_args.get("face_parsing"),
                                          illumination_strength=sched_args.get("illumination_strength"))
                    if "blend" not in actions:
                        out, _ = _outer_blend(original, out, blend_p)
                if "blend" in actions:
                    out, _ = _outer_blend(original, out, blend_p)
                if "restore" in actions:
                    out = registry.get("restore_faces").run(
                        image=out, strength=scheduler.retry_restore_base_strength())["image"]
                writer.write(out)
                reworked += 1
                swapped += n
                got += 1
            writer.release()
            cap_o.release()
            if got != end - start:
                if os.path.exists(tmp):
                    os.remove(tmp)
                raise RuntimeError(f"微片返工分片 {seg['index']} 只读到 {got}/{end - start} 帧")
            replace_with_retry(tmp, seg["path"])
            done.append(seg["index"])
            runs = _micro_runs(frame_map, segments=[seg], span=span)
            micros.extend([{"segment": seg["index"], "start": r["start"], "end": r["end"],
                            "frames": r["count"], "window_frames": r.get("window_frames"),
                            "actions": r["actions"]} for r in runs])
            progress(82, note + f"：第 {seg['index']} 片 {reworked} 帧微片完成")
    finally:
        cap_t.release()
    return {"frames": reworked, "face_swaps": swapped, "segments": done,
            "micro_segments": micros}


def _micro_score(quality: dict, run: dict) -> float:
    """取微片的主指标：换脸看身份，修复看清晰度，融合看颜色台阶（越低越好）。"""
    frames = set(run.get("frames") or [])
    rows = [p for p in (quality.get("per_frame") or []) if p.get("frame") in frames]
    if not rows:
        return 0.0
    actions = set(run.get("actions") or [])
    if actions == {"restore"}:
        vals = [float(p.get("sharpness") or 0.0) for p in rows]
    elif actions == {"blend"}:
        vals = [float(p.get("color_step") or 0.0) for p in rows]
    else:
        vals = [float(p.get("identity") or 0.0) for p in rows]
    return float(sum(vals) / len(vals))


def _bad_segments(quality: dict, segments: list[dict]) -> list[dict]:
    """把“不达标样帧”映射到它所在的分片，只返回需要重跑的分片。"""
    per = quality.get("per_frame") or []
    frames = quality.get("sample_frames") or []
    bad = [i for i, p in enumerate(per) if p.get("verdict") != "pass"]
    if not bad:
        wi = quality.get("worst_index")
        bad = [int(wi)] if isinstance(wi, int) else []
    idx = set()
    for i in bad:
        if 0 <= i < len(frames):
            for s in segments:
                if int(s["start"]) <= int(frames[i]) < int(s["end"]):
                    idx.add(s["index"])
                    break
    return [s for s in segments if s["index"] in idx]


REWORK_RESTORE_DEFECTS = ("sharpness",)   # R-5：只有“锐度不足”才允许在返工里启用修复


def _rework_restore_decision(quality: dict) -> dict:
    """R-5：返工是否执行修复，只由缺陷类型决定。

    审计 R-1 实测强制 restore 占返工墙钟 37.8%（+11.0 s/帧），而 expression / flicker /
    seam / color_step / identity / occlusion 这些缺陷修复无效。所以：
    - 样帧里存在判不达标的 sharpness 缺陷（或整体 defect=sharpness）→ 允许修复；
    - 其它缺陷（含多种缺陷并存但没有 sharpness）→ 返工不修复，只做换脸/融合。
    这里只回答“要不要修复”，不决定返工是否发生（返工触发仍走 verdict + R-3 复核门禁）。
    """
    per_frame = quality.get("per_frame") or []
    bad_defects = {str(p.get("defect") or "") for p in per_frame
                   if str(p.get("verdict") or "") != "pass"}
    defect = str(quality.get("defect") or "")
    if "sharpness" in bad_defects:
        return {"restore": True, "defect": defect or "sharpness",
                "reason": "样帧缺陷含锐度不足（sharpness）"}
    if defect in REWORK_RESTORE_DEFECTS:
        return {"restore": True, "defect": defect,
                "reason": f"缺陷类型={defect}"}
    return {"restore": False, "defect": defect or "undetermined",
            "reason": f"缺陷类型={defect or '未判定'}，修复对该类缺陷无效"}


def _rework_restore_params(restore: bool, sched_args: dict | None = None) -> tuple[bool, float]:
    """把“返工是否修复”换成 swap 的实参：不修复时强度必须是 0.0，避免引擎按默认强度偷跑。"""
    sched_args = dict(sched_args or {})
    if not restore:
        return False, 0.0
    strength = float(sched_args.get("restore_strength") or 0.0) or scheduler.retry_restore_base_strength()
    return True, strength


def _mark_rework_restore_failure(quality: dict, restore_failed: int) -> bool:
    """R-5：返工里修复失败要留痕，不能因为“返工跑完了”就说修复成功。"""
    n = int(restore_failed or 0)
    if n <= 0:
        return False
    quality["rework_restore_failed"] = n
    return True


def _frame_map_bad_count(frame_map: list[dict] | None) -> int:
    """帧级质量图里判不达标的帧数（R-3 判断是否需要连续帧复核的入口条件之一）。"""
    return sum(1 for r in (frame_map or []) if str(r.get("verdict") or "") != "pass")


def _read_frame_window(path: str, start: int, end: int) -> list:
    """顺序读出 [start, end] 的真实连续帧；用 grab 跳帧，避免二次 seek 读到错位帧。"""
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        return []
    frames = []
    try:
        cur = 0
        while cur < start:
            if not cap.grab():
                break
            cur += 1
        while cur <= end:
            ok, f = cap.read()
            if not ok:
                break
            frames.append(f)
            cur += 1
    finally:
        cap.release()
    return frames


def _anchor_focus_box(quality: dict) -> list | None:
    """P7A-TAIL-001：首轮评估里"锚点帧锁定的那张脸"的框，作为复核的跟踪种子。

    必须取首轮 ``evaluate_sequence`` 返回的 ``focus_boxes``（按样帧顺序），
    而不是复核窗口重新检测出来的最大脸——两者可能是不同的人（V4 实测：
    首轮锁 x≈205 的左脸、窗口从 f18 起锁到 x≈594 的右脸）。
    """
    boxes = quality.get("focus_boxes") or []
    frames = quality.get("sample_frames") or []
    anchor = quality.get("expression_worst_frame")
    if anchor is None:
        anchor = quality.get("worst_frame")
    try:
        idx = frames.index(int(anchor))
    except (TypeError, ValueError):
        return None
    if 0 <= idx < len(boxes) and boxes[idx]:
        try:
            return [float(v) for v in list(boxes[idx])[:4]]
        except (TypeError, ValueError):
            return None
    return None


def _diagnose_retry_window(out_path: str, quality: dict, source_path: str, plan: Plan,
                          span: int = RETRY_DIAG_SPAN) -> dict:
    """R-3：样帧判不达标时，用真实连续帧复核是否真有异常。

    复核窗口内帧号连续（gap==1），registry 的"相邻帧语义"在这里才成立；
    只有连续 ≥2 帧不合格（或表情变化 ≥0.55）才认定复核成立并放行返工，
    否则只登记 warning、不做整片重跑（P7 实测一次误判返工 700.68 s）。

    P7A-TAIL-001：复核必须沿用首轮锚点锁定的那张脸（``anchor_focus_box`` 作跟踪种子），
    否则窗口会从"本段第一帧里最大的脸"重新起步，可能换人（V4：0.833 → 0.414 假性未复现）。
    """
    doc = {"span": int(span), "confirmed": False, "anchor": None, "start": None, "end": None,
           "checked": 0, "max_run": 0, "bad_frames": [], "bad_runs": [],
           "expr_worst": 0.0, "flicker": None, "verdict": "", "reason": "", "note": "",
           "track_seed": None, "focus_boxes": []}
    anchor = quality.get("expression_worst_frame")
    if anchor is None:
        anchor = quality.get("worst_frame")
    try:
        anchor = int(anchor)
    except (TypeError, ValueError):
        anchor = None
    if anchor is None:
        doc["note"] = "没有可用的锚点样帧，无法复核"
        return doc
    start = max(0, anchor - doc["span"])
    end = anchor + doc["span"]
    frames = _read_frame_window(out_path, start, end)
    if len(frames) < 2:
        doc["note"] = "复核窗口读不出连续帧，未做判定"
        return doc
    seed = _anchor_focus_box(quality)
    r = registry.evaluate_sequence(frames, source_path, None, plan.threshold, track_box=seed)
    per = r.get("per_frame") or []
    bad: list[int] = []
    for i, p in enumerate(per):
        if p.get("verdict") != "pass":
            bad.append(start + i)
        elif float(p.get("expression_change") or 0.0) >= 0.55:
            # 相邻帧之间表情突变是"一对帧"的问题：前后两帧都算异常，
            # 否则一次真实跳变只会标出 1 帧，永远凑不够"连续 2 帧"。
            if i > 0:
                bad.append(start + i - 1)
            bad.append(start + i)
    bad = sorted(set(bad))
    runs: list[list[int]] = []
    for f in bad:
        if runs and f == runs[-1][1] + 1:
            runs[-1][1] = f
        else:
            runs.append([f, f])
    doc.update({"anchor": anchor, "start": start, "end": end, "checked": len(per),
                "bad_frames": bad, "bad_runs": runs,
                "max_run": max((b - a + 1 for a, b in runs), default=0),
                "expr_worst": round(float(r.get("expression_worst_change") or 0.0), 3),
                "flicker": r.get("flicker"), "verdict": r.get("verdict"),
                "reason": r.get("reason"),
                "track_seed": ([round(float(v), 1) for v in seed] if seed else None),
                "focus_boxes": [([round(float(v), 1) for v in b] if b else None)
                                for b in (r.get("focus_boxes") or [])]})
    doc["confirmed"] = int(doc["max_run"]) >= RETRY_DIAG_MIN_RUN
    if doc["confirmed"]:
        doc["note"] = (f"窗口第 {start + 1}–{end + 1} 帧连续 {doc['max_run']} 帧异常，"
                       "复核成立，允许返工")
    else:
        doc["note"] = (f"窗口第 {start + 1}–{end + 1} 帧最多连续 {doc['max_run']} 帧异常"
                       f"（要求 ≥{RETRY_DIAG_MIN_RUN} 帧），单样帧异常不足以返工")
    return doc


def _rework_segments(target_path: str, segments: list[dict], meta: dict, face,
                     swap_p: dict, blend_p: dict, plan: Plan, embs: dict | None,
                     progress: Progress, note: str,
                     sched_args: dict | None = None,
                     restore: bool = True) -> dict:
    """只重跑指定分片（按缺陷决定是否带修复），成功后原子替换该分片文件。

    R-5：修复不再无条件执行（原先硬编码 restore=True，审计 R-1 实测占返工墙钟 37.8%）；
    是否修复由调用方按缺陷类型判定后通过 ``restore`` 传入。修复失败会被如实统计，
    不视为“已修复”。
    """
    eng = registry.engine()
    sched_args = dict(sched_args or {})
    swap_restore, swap_restore_strength = _rework_restore_params(restore, sched_args)
    cap = cv2.VideoCapture(target_path)
    if not cap.isOpened():
        raise RuntimeError("返工时打不开目标视频")
    size = (int(meta["width"]), int(meta["height"]))
    fps = max(1.0, float(meta["fps"]))
    done, swapped = [], 0
    restore_failed, restore_skipped = 0, 0
    try:
        for seg in segments:
            start, end = int(seg["start"]), int(seg["end"])
            cap.set(cv2.CAP_PROP_POS_FRAMES, start)
            tmp = seg["path"] + ".rework.mp4"
            writer = video_write.open_writer(tmp, fps, size)
            if not writer.isOpened():
                raise RuntimeError("返工分片写入失败（编码器不可用）")
            got = 0
            while got < end - start:
                ok, frame = cap.read()
                if not ok:
                    break
                if embs:
                    targets, faces = _person_targets(eng, frame, embs)
                else:
                    targets, faces = None, None
                if embs and not targets:
                    out, n = frame, 0
                else:
                    out, n = eng.swap(frame, face, targets, restore=swap_restore,
                                      restore_strength=swap_restore_strength,
                                      color=bool(swap_p.get("color", True)),
                                      feather=float(swap_p.get("feather", 0.22)),
                                      only_largest=_only_largest(swap_p, plan, embs),
                                      faces=faces,
                                      face_parsing=sched_args.get("face_parsing"),
                                      illumination_strength=sched_args.get("illumination_strength"))
                    out, _ = _outer_blend(frame, out, blend_p,
                                          illum_strength=sched_args.get("illumination_strength"),
                                          faces=faces)
                    if swap_restore:
                        info = getattr(eng, "last_swap_info", {}) or {}
                        restore_failed += int(info.get("restore_failed") or 0)
                        restore_skipped += int(info.get("restore_skipped") or 0)
                writer.write(out)
                got += 1
                swapped += n
            writer.release()
            if got != end - start:
                if os.path.exists(tmp):
                    os.remove(tmp)
                raise RuntimeError(f"返工分片 {seg['index']} 只读到 {got}/{end - start} 帧，"
                                   "已放弃局部返工，原分片未改动")
            replace_with_retry(tmp, seg["path"])
            done.append(seg["index"])
            progress(82, note + f"：第 {seg['index']} 片完成")
    finally:
        cap.release()
    return {"frames": sum(int(s["end"]) - int(s["start"]) for s in segments),
            "face_swaps": swapped, "segments": done,
            "restore": bool(swap_restore), "restore_strength": swap_restore_strength,
            "restore_failed": restore_failed, "restore_skipped": restore_skipped}


def _refresh_samples(out_path: str, state: dict) -> None:
    """局部返工后，用新成片同一帧位置刷新抽样图，避免质评仍看旧画面。"""
    for s in state.get("samples", []):
        p = _sample_path(s)
        if p:
            _frame_at(out_path, _sample_frame(s), p)


def _output_check(out_path: str, frames: int, meta: dict) -> tuple[bool, str]:
    """成片自检：能不能读出视频流、实际解码帧数与容器时长是否对得上，避免交付丢帧文件。"""
    if not out_path or not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        return False, "输出文件不存在或为空"
    info = audio.probe(out_path)
    if not info["video"]:
        return False, "输出文件读不出视频流"
    fps = float(meta.get("fps") or 25.0)
    expect = frames / max(1.0, fps)
    decoded = audio.count_decoded_frames(out_path) if frames else 0
    if frames and decoded is not None and int(decoded) != int(frames):
        return False, (f"实际解码帧数 {decoded} 与预期帧数 {frames} 不一致（丢帧/多帧 "
                       f"{int(decoded) - int(frames):+d} 帧）")
    if info["duration"]:
        drift = abs(info["duration"] - expect)
        if drift > max(0.5, 3.0 / max(1.0, fps)):
            return False, (f"时长 {info['duration']:.2f}s 与预期 {expect:.2f}s 相差 "
                           f"{drift:.2f}s，可能丢帧")
    return True, f"可播放，时长 {info['duration']:.2f}s，解码帧数 {decoded or frames}"


def _concat_segments(segments: list[dict], out_path: str, meta: dict) -> tuple[bool, str]:
    paths = [s["path"] for s in segments if os.path.exists(s.get("path", ""))]
    if not paths:
        return False, "没有可拼接的分片"
    if audio.available():
        ok, note = audio.concat_videos(paths, out_path)
        if ok:
            return True, f"{note}（{len(paths)} 片）"
    # 没有 ffmpeg 时的保底：逐帧重编码拼接（编码器统一由 video_write 选择）
    writer = video_write.open_writer(out_path, max(1.0, float(meta["fps"])),
                                     (int(meta["width"]), int(meta["height"])))
    if not writer.isOpened():
        return False, "分片拼接失败（编码器不可用）"
    n = 0
    for p in paths:
        cap = cv2.VideoCapture(p)
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            writer.write(frame)
            n += 1
        cap.release()
    writer.release()
    if not os.path.exists(out_path) or n == 0:
        return False, "分片拼接失败"
    return True, f"OpenCV 重编码拼接 {n} 帧（{len(paths)} 片）"


def _sample_path(s) -> str:
    """样本早期只存路径字符串，后来存 {path, frame}；两种都要能读。"""
    if isinstance(s, dict):
        return str(s.get("path") or "")
    return str(s or "")


def _sample_frame(s) -> int:
    return int(s.get("frame") or 0) if isinstance(s, dict) else 0


def _augment_samples(out_path: str, state: dict, facts) -> None:
    """抽样模式的关键帧补充：从素材分析里已知的遮挡/模糊事件帧再取图，总数不超过 SAMPLE_MAX。"""
    if state.get("quality_mode", "sample") == "full":
        return
    limit = int(state.get("total_frames") or 0)
    existing = {_sample_frame(s) for s in state.get("samples", [])}
    if len(state.get("samples", [])) >= SAMPLE_MAX:
        return
    events = []
    for k in ("occluded_frames", "blur_frames"):
        for f in list(getattr(facts, k, []) or []):
            try:
                f = int(f)
            except (TypeError, ValueError):
                continue
            if 0 <= f < limit and f not in events:
                events.append(f)
    if not events:
        return
    art = _artifact_dir(os.path.dirname(out_path), state.get("stamp", ""))
    os.makedirs(art, exist_ok=True)
    for f in sorted(events):
        if len(state.get("samples", [])) >= SAMPLE_MAX:
            break
        if f in existing or not os.path.exists(out_path):
            continue
        sp = os.path.join(art, f"sample_event_{len(state['samples']) + 1}.jpg")
        if _frame_at(out_path, f, sp):
            state["samples"].append({"path": sp, "frame": f})
            existing.add(f)
            events_log = state.setdefault("quality_events", [])
            if f not in events_log:
                events_log.append(f)
    _save_state(_state_path(os.path.dirname(out_path), state["stamp"]), state)


def _sync_quality_facts(facts, quality: dict) -> None:
    """把逐帧质评结果回填到素材事实，报告和后续微片返工都能直接用。"""
    try:
        facts.expression_consistency = float(quality.get("expression_consistency") or 1.0)
    except (TypeError, ValueError):
        facts.expression_consistency = 1.0
    rows = []
    for p in quality.get("per_frame") or []:
        r = float(p.get("occlusion_ratio") or 0.0)
        if r > 0 or p.get("occlusion_types"):
            rows.append({"frame": p.get("frame"),
                         "ratio": round(r, 3),
                         "types": p.get("occlusion_types") or [],
                         "boxes": p.get("occlusion_boxes") or [],
                         "verdict": p.get("verdict")})
    facts.occlusion_report = rows


def _contiguous_sample_runs(sample_frames: list[int]) -> list[list[int]]:
    """按帧号连续性（gap==1）把样帧下标切成若干连续段；不相邻的样帧各自成段。"""
    runs: list[list[int]] = []
    nums = []
    for f in sample_frames:
        try:
            nums.append(int(f))
        except (TypeError, ValueError):
            nums.append(-10_000)
    for i, cur in enumerate(nums):
        if runs and cur == nums[runs[-1][-1]] + 1:
            runs[-1].append(i)
        else:
            runs.append([i])
    return runs


def _adjacency_metrics(q: dict, frames: list, sample_frames: list[int],
                       source_path: str, plan: Plan) -> dict:
    """R-2：把"相邻帧"语义收紧到真正连续的样帧对（gap==1）。

    抽样模式下样帧相隔几十帧，``registry.evaluate_sequence`` 仍按"上一张图"比较，
    会把真实运动算成表情突变/闪烁（P7 实测 700.68 s 无效返工的直接起点）。
    这里只对帧号连续的段重新评一次得到合法的相邻帧指标；没有连续对的素材，
    表情与闪烁一律不参与判决（原始值保留在 ``flicker`` 里供观察）。
    """
    runs = _contiguous_sample_runs(sample_frames)
    pairs = sum(max(0, len(r) - 1) for r in runs)
    out = {"pairs": pairs, "runs": len(runs), "segments": runs,
           "flicker": float(q.get("flicker") or 0.0), "flicker_valid": bool(pairs),
           "expr_worst": 0.0, "expr_worst_index": 0,
           "expr_jump_indices": [], "per_change": {}, "reevaluated": 0}
    if not pairs:
        return out
    # 单一连续段且覆盖全部样帧：q 本身就是合法相邻帧结果，直接复用，避免重复推理
    if len(runs) == 1 and len(runs[0]) == len(sample_frames):
        out["per_change"] = {i: float(p.get("expression_change") or 0.0)
                             for i, p in enumerate(q.get("per_frame") or [])}
        out["flicker"] = float(q.get("flicker") or 0.0)
        out["expr_worst"] = float(q.get("expression_worst_change") or 0.0)
        ww = q.get("expression_worst_index")
        out["expr_worst_index"] = int(ww) if isinstance(ww, int) else 0
        out["expr_jump_indices"] = [int(i) for i in (q.get("expression_jump_frames") or [])]
        return out
    diffs: list[float] = []
    changes: dict[int, float] = {}
    for run in runs:
        if len(run) < 2:
            continue
        sub = [frames[i] for i in run]
        r = registry.evaluate_sequence(sub, source_path, None, plan.threshold)
        out["reevaluated"] += 1
        for k, p in enumerate(r.get("per_frame") or []):
            changes[run[k]] = float(p.get("expression_change") or 0.0)
        diffs.extend([float(r.get("flicker") or 0.0)] * (len(run) - 1))
    out["per_change"] = changes
    out["flicker"] = round(float(np.mean(diffs)), 2) if diffs else 0.0
    if changes:
        worst_i = max(changes, key=lambda i: changes[i])
        out["expr_worst"] = round(float(changes[worst_i]), 3)
        out["expr_worst_index"] = int(worst_i)
        out["expr_jump_indices"] = [int(i) for i, c in sorted(changes.items()) if c >= 0.45]
    return out


def _rejudge_samples(q: dict, adj: dict) -> None:
    """R-2：只用合法指标重算序列判决（表情/闪烁仅在连续样帧对成立）。"""
    per = q.get("per_frame") or []
    valid = bool(adj.get("flicker_valid"))
    flicker = float(adj.get("flicker") or 0.0)
    expr_worst = float(adj.get("expr_worst") or 0.0)
    verdict = "pass" if all(p.get("verdict") == "pass" for p in per) else "retry"
    reasons = list(dict.fromkeys(str(p.get("reason") or "") for p in per
                                 if p.get("verdict") != "pass"))
    if valid and flicker > 28:
        verdict = "retry"
        reasons.append(f"相邻样帧闪烁偏高（{flicker:.1f}/255）")
    std = float(q.get("identity_std") or 0.0)
    if std > 0.10:
        reasons.append(f"身份在样帧间有漂移（标准差 {std:.3f}）")
    occ = list(q.get("occlusion_frames") or [])
    if occ:
        verdict = "retry"
        reasons.append(f"{len(occ)} 个样帧遮挡面积超过 30%")
    if valid and expr_worst >= 0.55:
        verdict = "retry"
        reasons.append(f"相邻样帧表情突变（变化 {expr_worst:.2f}）")
    if not valid:
        reasons.append(f"样帧之间不连续（{int(adj.get('runs') or 0)} 段），"
                       "表情突变/闪烁不参与判定")
    worst_defect = ""
    if per:
        worst = min(per, key=lambda p: float(p.get("identity") or 1.0))
        worst_defect = str(worst.get("defect") or "")
    defect = ("occlusion" if occ else
              ("expression" if (valid and expr_worst >= 0.55) else
               (worst_defect or ("flicker" if (valid and flicker > 28) else ""))))
    q["verdict"] = verdict
    q["defect"] = defect
    q["reason"] = "；".join([r for r in reasons if r]) or "逐帧质量达标"


def _evaluate_samples(state: dict, source_path: str, plan: Plan) -> dict:
    frames, used = [], []
    for s in state.get("samples", []):
        p = _sample_path(s)
        if p and os.path.exists(p):
            img = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                frames.append(img)
                used.append(s)
    if not frames:
        return {"verdict": "retry", "reason": "没有可用帧"}
    q = registry.evaluate_sequence(frames, source_path, None, plan.threshold)
    q["sample_frames"] = [_sample_frame(s) for s in used]
    sf = q["sample_frames"]
    # R-2：相邻帧指标只认 gap==1 的样帧对，其余一律不参与判决
    adj = _adjacency_metrics(q, frames, sf, source_path, plan)
    changes = adj.get("per_change") or {}
    for i, p in enumerate(q.get("per_frame") or []):
        p["expression_change"] = round(float(changes.get(i, 0.0)), 3)
    q["expression_consistency"] = (round(1.0 - float(np.mean(list(changes.values()))), 3)
                                   if changes else 1.0)
    q["expression_worst_change"] = round(float(adj.get("expr_worst") or 0.0), 3)
    q["expression_worst_index"] = int(adj.get("expr_worst_index") or 0)
    q["expression_jump_frames"] = [int(i) for i in (adj.get("expr_jump_indices") or [])]
    q["adjacency"] = {"pairs": int(adj.get("pairs") or 0), "runs": int(adj.get("runs") or 0),
                      "flicker_valid": bool(adj.get("flicker_valid")),
                      "flicker": adj.get("flicker"), "expr_worst": adj.get("expr_worst"),
                      "reevaluated": int(adj.get("reevaluated") or 0)}
    if q.get("worst_index") is not None and 0 <= q["worst_index"] < len(sf):
        q["worst_frame"] = sf[q["worst_index"]]
    q["occlusion_sample_indices"] = list(q.get("occlusion_frames") or [])
    q["occlusion_frames"] = [sf[i] for i in q["occlusion_sample_indices"]
                             if 0 <= i < len(sf)]
    q["expression_jump_indices"] = list(q.get("expression_jump_frames") or [])
    q["expression_jump_frames"] = [sf[i] for i in q["expression_jump_indices"]
                                   if 0 <= i < len(sf)]
    if float(q.get("expression_worst_change") or 0.0) > 0.0:
        i = int(q.get("expression_worst_index") or 0)
        q["expression_worst_frame"] = sf[i] if 0 <= i < len(sf) else None
    else:
        q["expression_worst_frame"] = None
    q["anchor_focus_box"] = _anchor_focus_box(q)      # P7A-TAIL-001：复核跟踪种子
    for i, p in enumerate(q.get("per_frame") or []):
        if i < len(sf):
            p["frame"] = sf[i]
    _rejudge_samples(q, adj)
    bad = sorted(int(p["frame"]) for p in (q.get("per_frame") or [])
                 if p.get("frame") is not None and p.get("verdict") != "pass")
    runs = []
    for f in bad:
        if runs and f == runs[-1][1] + 1:
            runs[-1][1] = f
        else:
            runs.append([f, f])
    q["bad_frames"] = bad
    q["bad_frame_runs"] = runs
    return q


def _mux_audio_stage(ledger: Ledger, out_path: str, target_path: str,
                     progress: Progress) -> str:
    progress(88, "合并原视频音轨")
    if not audio.available():
        note = "未检测到 ffmpeg，输出为无声视频"
        ledger.skip("audio_mux", note)
        return note
    if not audio.probe(target_path)["audio"]:
        note = "原视频无音轨，输出保持无声"
        ledger.skip("audio_mux", note)
        return note
    rec = ledger.start("audio_mux")
    merged, note = audio.mux_audio(out_path, target_path, out_path)
    if merged:
        ledger.ok(rec, note=note, merged=True, audio_ok=True)
    else:
        # F5：音轨合并失败不静默吞掉——登记结构化错误码，明确降级为保留无声成片
        ledger.fail(rec, note, code="audio_merge_failed", where="audio_mux")
        rec["degraded"] = True
        rec["note"] = f"{note}（已降级保留无声视频输出）"
        ledger.save()
    return note



# --------------------------------------------------------------------------
# 报告
# --------------------------------------------------------------------------
def _frame_at(video_path: str, frame_no: int, out_jpg: str) -> str:
    """取指定帧；frame_no<=0 时取第一帧。对比图必须同一帧，不能拿首帧凑数。"""
    cap = cv2.VideoCapture(video_path)
    if frame_no > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_no)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        return ""
    cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 92])[1].tofile(out_jpg)
    return out_jpg


def _comparison_sheet(out_dir: str, stamp: str, source_path: str,
                      before_path: str, after_path: str) -> str:
    """把「来源 / 处理前 / 处理后」拼成一张对比图，报告里直接能看。"""
    def load(p: str):
        if not p or not os.path.exists(p):
            return None
        img = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
        return img

    panels = [("SOURCE", load(source_path)), ("BEFORE", load(before_path)),
              ("AFTER", load(after_path))]
    if panels[2][1] is None:
        return ""
    h = 480
    gap, pad = 12, 16
    thumbs = []
    for title, img in panels:
        if img is None:
            tile = np.full((h, int(h * 1.2), 3), 28, np.uint8)
        else:
            scale = h / img.shape[0]
            tile = cv2.resize(img, (max(1, int(img.shape[1] * scale)), h))
        thumbs.append((title, tile))
    widths = [t.shape[1] for _, t in thumbs]
    total_w = sum(widths) + gap * (len(widths) - 1) + pad * 2
    canvas = np.full((h + 56 + pad * 2, total_w, 3), 18, np.uint8)
    x = pad
    for title, tile in thumbs:
        canvas[pad:pad + h, x:x + tile.shape[1]] = tile
        cv2.putText(canvas, title, (x + 6, pad + h + 34),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (235, 235, 235), 2, cv2.LINE_AA)
        x += tile.shape[1] + gap
    out = os.path.join(out_dir, f"compare_{stamp}.jpg")
    cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 92])[1].tofile(out)
    return out


def _video_compare(out_dir: str, stamp: str, source_path: str,
                   target_path: str, out_path: str, samples: list | None = None) -> str:
    """用质评抽到的同一帧做前后对比；没有样本才退回首帧。临时帧放进 artifacts。"""
    art = _artifact_dir(out_dir, stamp)
    os.makedirs(art, exist_ok=True)
    after_sample = _sample_path(samples[0]) if samples else ""
    frame_no = _sample_frame(samples[0]) if samples else 0
    if after_sample and os.path.exists(after_sample):
        after = after_sample
    else:
        after = _frame_at(out_path, frame_no, os.path.join(art, "compare_after.jpg"))
    before = _frame_at(target_path, frame_no, os.path.join(art, "compare_before.jpg"))
    if not before or not after:
        return ""
    return _comparison_sheet(out_dir, stamp, source_path, before, after)


def _write_report(out_dir: str, stamp: str, kind: str, request: str,
                  facts: MaterialFacts, plan: Plan, log: list[dict], quality: dict,
                  extra: dict, source_path: str, target_path: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    diag: dict = {}
    try:
        if extra.get("pipeline") and os.path.exists(str(extra["pipeline"])):
            diag = diagnose.explain(str(extra["pipeline"]), quality, use_ai=False)
    except Exception as exc:
        diag = {"summary": f"诊断生成失败：{exc}", "causes": [], "suggestions": [],
                "source": "规则"}
    payload = {
        "时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "任务类型": "视频" if kind == "video" else "图片",
        "用户需求": request,
        "素材": {"来源照片": os.path.abspath(source_path),
                 "目标素材": os.path.abspath(target_path),
                 "大小MB": facts.size_mb},
        "素材分析": asdict(facts),
        "AI计划": planner.plan_to_json(plan),
        "执行记录": [{k: v for k, v in r.items() if not str(k).startswith("_")}
                     if isinstance(r, dict) else r for r in log],
        "质量结果": quality,
        "详细质量报告": extra.get("quality_report") or {},
        "调度计划": extra.get("scheduler") or {},
        "自动诊断": diag,
        "产出": {k: (os.path.abspath(v) if isinstance(v, str) and os.path.exists(v) else v)
                 for k, v in extra.items()},
    }
    json_path = os.path.join(out_dir, f"report_{stamp}.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    md_path = os.path.join(out_dir, f"report_{stamp}.md")
    verdict_cn = {"pass": "通过", "retry": "需返工", "fail": "失败"}.get(
        quality.get("verdict", ""), quality.get("verdict", ""))
    lines = [f"# 夜灵 AI Face Studio 处理报告（{payload['时间']}）", "",
             f"- 需求：{request}", f"- 素材：{facts.as_text()}",
             f"- 方案来源：{plan.source}", f"- 方案：{plan.summary}"]
    if plan.target_person_ids:
        lines.append("- 只换指定人物：" + "、".join(str(i) for i in plan.target_person_ids))
    if facts.kind == "video" and facts.tracks:
        seen, bits = set(), []
        for t in facts.tracks[:8]:
            key = (t.get("from_frame"), t.get("to_frame"), t.get("samples"))
            if key in seen:
                continue
            seen.add(key)
            bits.append(f"样帧 {t['from_frame']}→{t['to_frame']}（命中 {t['samples']} 次）")
        lines.append("- 人物轨迹：" + "；".join(bits))
    if facts.kind == "video" and facts.occlusion_ratio:
        lines.append(f"- 疑似遮挡样帧：{facts.occlusion_ratio:.0%}"
                     + (f"（{'、'.join(facts.occlusion_types)}）" if facts.occlusion_types else ""))
    if facts.kind == "video" and facts.motion_blur_type != "none":
        cn = {"global": "全局/相机抖动", "subject": "主体运动",
              "mixed": "全局+主体"}.get(facts.motion_blur_type, facts.motion_blur_type)
        lines.append(f"- 运动模糊：{cn}；样帧 {facts.blur_frames[:8]}"
                     + ("…" if len(facts.blur_frames) > 8 else ""))
    if extra.get("runtime"):
        lines.append("- 运行环境：" + str(extra.get("runtime")))
    if extra.get("degrade"):
        lines.append("- 降级说明：" + str(extra.get("degrade")))
    lines += ["", "## 执行顺序"]
    for i, s in enumerate(plan.steps, 1):
        lines.append(f"{i}. **{s.engine}** —— {s.why}")
    lines += ["", "## 质量结果",
              f"- 身份相似度（最高）：{quality.get('identity_best')}",
              f"- 身份相似度（平均）：{quality.get('identity_avg')}",
              f"- 画面清晰度：{quality.get('sharpness')}",
              f"- 结论：**{verdict_cn}** —— {quality.get('reason')}", ""]
    if "identity_min" in quality:
        flicker_valid = bool((quality.get("adjacency") or {}).get("flicker_valid"))
        flicker_text = str(quality.get("flicker")) + (
            "" if flicker_valid or quality.get("adjacency") is None
            else "（样帧不连续，仅供观察，未参与判定）")
        lines += ["- 最差帧身份相似度：" + str(quality.get("identity_min")),
                  "- 帧间身份标准差：" + str(quality.get("identity_std")),
                  "- 帧间闪烁：" + flicker_text]
    if quality.get("adjacency") is not None:
        adj = quality.get("adjacency") or {}
        lines.append(f"- 相邻帧校验：连续样帧对 {adj.get('pairs')} 个 / {adj.get('runs')} 段；"
                     f"表情突变与闪烁"
                     f"{'参与判定' if adj.get('flicker_valid') else '不参与判定'}"
                     f"（复核重评 {adj.get('reevaluated')} 段）")
    if quality.get("worst_frame") is not None:
        lines.append(f"- 最差样帧位置：第 {int(quality['worst_frame']) + 1} 帧"
                     f"（该帧相似度 {quality.get('identity_min')}，优先检查这一帧的画面）")
    if quality.get("frames_checked"):
        mode = "全帧逐帧" if extra.get("quality_mode") == "full" else "抽样"
        lines.append(f"- 质评范围：{mode}，共 {quality.get('frames_checked')} 帧")
    if quality.get("expression_consistency") is not None:
        lines.append(f"- 表情一致性：{float(quality['expression_consistency']):.0%}"
                     + (f"；最差突变在第 {int(quality['expression_worst_frame']) + 1} 帧"
                        f"（变化 {float(quality.get('expression_worst_change') or 0):.0%}）"
                        if quality.get("expression_worst_frame") is not None else ""))
    if quality.get("occlusion_ratio"):
        lines.append(f"- 质评遮挡：最高 {float(quality['occlusion_ratio']):.0%}"
                     + (f"（{'、'.join(quality.get('occlusion_types') or [])}）"
                        if quality.get("occlusion_types") else "")
                     + (f"；受影响帧 {[int(x) + 1 for x in quality.get('occlusion_frames', [])[:8]]}"
                        if quality.get("occlusion_frames") else ""))
    if quality.get("bad_frame_runs"):
        def _run_text(a: int, b: int) -> str:
            return f"第 {a + 1} 帧" if a == b else f"第 {a + 1}–{b + 1} 帧"
        lines.append("- 不合格帧区间：" + "、".join(
            _run_text(int(a), int(b)) for a, b in quality["bad_frame_runs"][:8])
            + ("…" if len(quality["bad_frame_runs"]) > 8 else ""))
    if extra.get("frame_quality_map"):
        lines.append(f"- 帧级质量图：{extra['frame_quality_map']} 帧（逐帧 pass/retry 与 defect）")
    diagd = extra.get("retry_diagnosis") or {}
    if diagd and diagd.get("checked"):
        win = (f"第 {int(diagd['start']) + 1}–{int(diagd['end']) + 1} 帧"
               if diagd.get("start") is not None else "未取到窗口")
        verdict_txt = ("复核成立，已按问题分片返工" if diagd.get("confirmed")
                       else "未复现，本轮不返工（warning）")
        lines.append(f"- 返工前连续帧复核：{win}，检查 {diagd.get('checked')} 帧，"
                     f"最长连续异常 {diagd.get('max_run')} 帧"
                     f"（要求 ≥{RETRY_DIAG_MIN_RUN} 帧），窗口表情最大变化 "
                     f"{float(diagd.get('expr_worst') or 0):.2f}"
                     f" → {verdict_txt}；{diagd.get('note') or ''}")
    rw = extra.get("rework_restore") or {}
    if rw.get("restore") is not None and rw.get("defect"):
        action = "执行修复" if rw.get("restore") else "不执行修复"
        lines.append(f"- 返工修复决策：{action}（{rw.get('reason') or ''}）")
    if int(extra.get("rework_restore_failed") or 0):
        lines.append(f"- 返工修复失败：{int(extra['rework_restore_failed'])} 张脸未修复成功"
                     "（已保留换脸结果，未计为已修复）")
    micros = extra.get("micro_segments") or []
    if micros:
        shown = "；".join(
            f"第 {int(m['start']) + 1}–{int(m['end'])} 帧"
            f"（{m['frames']} 帧不合格，窗口 {int(m.get('window_frames') or m['frames'])} 帧，"
            f"{'/'.join(m.get('actions') or [])}，"
            f"第 {int(m.get('attempt') or 1)} 次，{float(m.get('delta') or 0):+.2f}）"
            for m in micros[:5])
        lines.append("- 微片返工记录：" + shown
                     + ("…" if len(micros) > 5 else ""))
    if extra.get("blocked_micro"):
        lines.append("- 无法通过：" + "；".join(
            f"第 {int(b['start']) + 1}–{int(b['end'])} 帧（{b.get('reason', '')}）"
            for b in extra["blocked_micro"][:5]))
    replan = extra.get("replan") or []
    if replan:
        lines += ["", "## 重规划记录"]
        for h in replan:
            p = h.get("plan") or {}
            lines.append(
                f"- 第 {h.get('attempt')} 轮：阶段 {h.get('stage')}；原因 {h.get('reason')}；"
                f"动作 {h.get('action')}；参数 {json.dumps(h.get('tried_params') or {}, ensure_ascii=False)}")
            if p.get("summary"):
                lines.append(f"  - 已尝试方案：{p.get('summary')}")
        lines.append("- 已尝试方案：" + "；".join(
            str((h.get("plan") or {}).get("summary") or "未记录") for h in replan[-3:]))
        recs = extra.get("recommendations") or (replan[-1].get("recommendations") if replan else [])
        if recs:
            lines.append("- 建议用户操作：" + "；".join(recs))
        stops = [h.get("stop_reason") for h in replan if h.get("stop_reason")]
        if stops:
            lines.append("- 停止原因：" + "；".join(stops))
    if extra.get("threshold_note"):
        lines.append("- 阈值调整：" + str(extra.get("threshold_note")))
    if quality.get("blended_ratio") is not None:
        lines += ["- 改动覆盖人脸框比例：" + str(quality.get("blended_ratio")),
                  "- 边缘突变指数：" + str(quality.get("edge_stop"))]
    qreport = extra.get("quality_report") or quality.get("quality_report") or {}
    if qreport:
        lines += ["", "## 详细质量报告（v6.1 多维度）",
                  f"- 综合评分：{qreport.get('overall_100', 0)} 分（等级 {qreport.get('grade', '-')}）",
                  f"- 结论：{qreport.get('verdict', '-')} —— {qreport.get('reason', '')}"]
        scores_cn = qreport.get("scores_100") or {
            k: int(round(float(v) * 100)) for k, v in (qreport.get("scores") or {}).items()}
        labels = quality_assessment.DIMENSION_LABELS
        if scores_cn:
            lines.append("- 分项评分：" + "；".join(
                f"{labels.get(k, k)} {v}" for k, v in scores_cn.items()))
        if qreport.get("defects"):
            lines.append("- 缺陷：" + "、".join(
                labels.get(d, d) for d in qreport["defects"]))
        if qreport.get("suggestions"):
            lines.append("- 改进建议：" + "；".join(qreport["suggestions"][:5]))
        stages = qreport.get("stages") or {}
        input_stage = stages.get("input") or {}
        if input_stage.get("available"):
            lines.append("- 输入分析：" + "；".join(input_stage.get("suggestions") or ["正常"])
                         + f"（输入评分 {int(round(float(input_stage.get('score') or 0) * 100))}）")
        region_stage = stages.get("region") or {}
        if region_stage.get("available"):
            lines.append("- 人脸区域：" + f"解析后端 {region_stage.get('backend', '-')}；"
                         f"眼镜 {float(region_stage.get('glasses_ratio') or 0):.1%}；"
                         f"头发 {float(region_stage.get('hair_ratio') or 0):.1%}")
        fusion_stage = stages.get("fusion") or {}
        if fusion_stage.get("available"):
            illum = fusion_stage.get("illumination") or {}
            if illum:
                lines.append("- 光照匹配：" + f"ΔE {illum.get('delta_e_before', '-')} → "
                             f"{illum.get('delta_e_after', '-')}")
    sched_doc = extra.get("scheduler") or {}
    if sched_doc.get("decisions"):
        lines += ["", "## 智能调度（按素材条件触发）"]
        for d in sched_doc["decisions"]:
            mark = "执行" if d.get("run") else "跳过"
            lines.append(f"- {d.get('name')}：{mark} —— {d.get('reason', '')}")
        for note in sched_doc.get("notes") or []:
            lines.append(f"- 说明：{note}")
    if extra.get("upscale"):
        up = extra["upscale"]
        lines.append(f"- 超分：{up.get('backend', '-')} ×{up.get('scale', 1)}"
                     + (f"（{up.get('note')}）" if up.get("note") else ""))
    lines += ["", "## 指标怎么看",
              "- 身份相似度：和来源照片比，越接近 1 越像；0.45–0.7 通常能认出是同一人，但不完全像。",
              "- 画面清晰度：越低越软；想要更清晰可开启「换脸后修复画质」。",
              "- 改动覆盖比例：换过的像素占人脸框的比例，太低通常意味着没真正换上。",
              "- 边缘突变指数：越低越自然，偏高说明脸和脖子衔接生硬，可加大羽化。",
              "- 视频时序（最差帧/标准差/闪烁）：看整段是否稳定，数值越差越容易“忽明忽暗”。"]
    lines += ["", "## 自动诊断"]
    if diag:
        lines += [f"- 结论：{diag.get('summary')}",
                  "- 原因：" + "；".join(diag.get("causes") or ["无"]),
                  "- 下一步：" + "；".join(diag.get("suggestions") or ["无"]),
                  f"- 诊断来源：{diag.get('source')}"]
    else:
        lines.append("- 本次未生成诊断")
    lines += ["", "## 流水线与返工"]
    executed = [r for r in log if isinstance(r, dict) and r.get("status")]
    for r in executed:
        mark = {"ok": "完成", "failed": "失败", "skipped": "跳过"}.get(r.get("status"), r.get("status"))
        extra_bit = f"（第 {r.get('attempt')} 次）" if r.get("attempt", 1) > 1 else ""
        lines.append(f"- {r.get('stage')}{extra_bit}：{mark}，{r.get('seconds')}s")
    retries = extra.get("retries") or []
    if retries:
        lines.append("- 定向返工：" + "；".join(
            f"{x.get('action')}（{x.get('verdict') or x.get('error')}）" for x in retries))
    else:
        lines.append("- 无需返工")
    timed = [r for r in log if isinstance(r, dict) and r.get("status") and r.get("seconds")]
    total_s = sum(float(r["seconds"]) for r in timed)
    if timed:
        lines += ["", "## 阶段耗时"]
        for r in timed:
            pct = 100 * float(r["seconds"]) / total_s if total_s else 0
            lines.append(f"- {r.get('stage')}：{float(r['seconds']):.1f}s（{pct:.0f}%）")
        if extra.get("peak_mb"):
            lines.append(f"- 进程峰值内存：{extra['peak_mb']} MB")
    lines += ["", "## 产出",
              f"- 结果文件：{extra.get('output')}"]
    if extra.get("audio"):
        lines.append(f"- 音轨：{extra.get('audio')}")
    if extra.get("repaired_segments"):
        lines.append(f"- 续跑前校验：丢弃 {extra['repaired_segments']} 个损坏分片，断点已回退")
    if extra.get("repaired_frames"):
        lines.append(f"- 续跑前校验：片尾截断 {extra['repaired_frames']} 帧，"
                     f"断点回退到最后可解码帧（不整片丢弃）")
    if extra.get("detection"):
        d = extra["detection"]
        lines.append(f"- 检测复用：全图检测 {d.get('full_detections')}/{d.get('frames')}"
                     f"（{float(d.get('full_ratio') or 0):.1%}），"
                     f"单帧平均 {d.get('avg_ms')} ms")
    if extra.get("output_check"):
        lines.append(f"- 成片自检：{extra.get('output_check')}")
    lines += [f"- 处理次数：{extra.get('attempts')}，耗时：{extra.get('seconds')} 秒"]
    if extra.get("pipeline"):
        lines.append(f"- 任务台账：{extra.get('pipeline')}")
    if extra.get("compare") and os.path.exists(str(extra["compare"])):
        lines += ["", "## 前后对比",
                  f"![来源 / 处理前 / 处理后]({os.path.basename(str(extra['compare']))})",
                  f"- 对比图路径：{extra.get('compare')}"]
    lines += ["", "## 权限边界",
              "- AI 只提交方案；插件、参数、阈值经程序策略层校验后才执行。",
              "- 路径、命令、脚本类字段不会进入执行层，原始素材不被修改。", ""]
    pol = plan.policy or {}
    if pol and any(pol.values()):
        lines.append("> 本次策略层裁决：" + "；".join(
            f"{k}={v}" for k, v in pol.items() if v))
    if plan.source == "规则":
        lines.append("> 本次由内置规则生成方案（本地大模型不可用或未启用）。")
    if plan.note:
        lines.append(f"> {plan.note}")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return md_path

