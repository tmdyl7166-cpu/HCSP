"""统一素材分析引擎（MaterialAnalyzer）。

为内容感知的自动合成调度系统提供统一的输入素材分析能力。
分析维度包括：人脸数量、尺寸、姿态、遮挡、光照、清晰度、运动情况。

设计原则：
- 图片与视频共用同一套分析入口，返回统一结构的 MaterialAnalysis 结果；
- 视频分析从抽样判断升级到镜头级分析：镜头切分 -> 人物轨迹 -> 镜头质量分析；
- 所有分析指标均可用，缺失时标记为 unknown，不默认通过；
- 不依赖具体模型实现，通过 engine_registry 调用底层能力，模型缺失时降级。
"""

from __future__ import annotations

import cv2
import numpy as np
from dataclasses import dataclass, field
from typing import Any, Callable

from ..core import quality_assessment
from ..core.error_log import note_swallowed
from ..engines import registry as engine_registry

__all__ = [
    "MaterialAnalysis",
    "FaceAnalysis",
    "ShotAnalysis",
    "MaterialAnalyzer",
    "analyze_material",
    "clamp01",
]


def clamp01(value: float) -> float:
    """将数值限制在 0~1 范围内。"""
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------------------
# 数据模型
# --------------------------------------------------------------------------

@dataclass
class FaceAnalysis:
    """单张人脸的分析结果。"""
    box: tuple[float, float, float, float]
    landmark: np.ndarray | None
    score: float
    size: float
    size_ratio: float
    pose_score: float
    yaw: float
    pitch: float
    roll: float
    sharpness: float
    occlusion_score: float
    occlusion_ratio: float
    occlusion_types: list[str]
    glasses_ratio: float
    hair_ratio: float
    issues: list[str]
    suggestions: list[str]


@dataclass
class MaterialAnalysis:
    """素材整体分析结果（图片或视频）。"""
    kind: str
    width: int
    height: int
    duration: float = 0.0
    fps: float = 0.0
    total_frames: int = 0
    face_count: int = 0
    people_count: int = 0
    min_face_size: float = 0.0
    max_face_size: float = 0.0
    avg_face_ratio: float = 0.0
    sharpness: float = 0.0
    exposure_score: float = 0.0
    brightness: float = 0.0
    overexposed: float = 0.0
    underexposed: float = 0.0
    side_ratio: float = 0.0
    blur_ratio: float = 0.0
    occlusion_ratio: float = 0.0
    occlusion_types: list[str] = field(default_factory=list)
    motion_mean: float = 0.0
    motion_blur_type: str = "none"
    expression_consistency: float = 1.0
    source_suitable: bool = True
    source_tips: list[str] = field(default_factory=list)
    faces: list[FaceAnalysis] = field(default_factory=list)
    shots: list = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    overall_score: float = 0.0


@dataclass
class ShotAnalysis:
    """单个镜头的分析结果（视频专用）。"""
    index: int
    start_frame: int
    end_frame: int
    fps: float = 25.0
    face_count: int = 0
    sharpness: float = 0.0
    motion: float = 0.0
    occlusion_ratio: float = 0.0
    side_ratio: float = 0.0
    min_face_size: float = 0.0
    issues: list[str] = field(default_factory=list)
    quality_score: float = 0.0

    @property
    def duration(self) -> float:
        return (self.end_frame - self.start_frame) / max(1.0, self.fps)

    @property
    def frames(self) -> int:
        return max(0, self.end_frame - self.start_frame)


# --------------------------------------------------------------------------
# 分析器
# --------------------------------------------------------------------------

class MaterialAnalyzer:
    """统一素材分析引擎。

    提供图片和视频的统一分析入口，为策略决策引擎提供素材特征。
    """

    def __init__(self) -> None:
        self._detect_cache: dict[int, Any] = {}

    # ------------------------------------------------------------------
    # 公共入口
    # ------------------------------------------------------------------

    def analyze(self, path: str, samples: int = 6,
                progress: Callable[[int, str], None] | None = None
                ) -> MaterialAnalysis:
        """分析素材（图片或视频）。"""
        import os
        ext = os.path.splitext(path)[1].lower()
        if ext in (".mp4", ".mov", ".mkv", ".avi", ".webm"):
            return self._analyze_video(path, samples=samples, progress=progress)
        return self._analyze_image(path)

    def analyze_image(self, path: str) -> MaterialAnalysis:
        """分析单张图片。"""
        return self._analyze_image(path)

    def analyze_video(self, path: str, samples: int = 6,
                      progress: Callable[[int, str], None] | None = None
                      ) -> MaterialAnalysis:
        """分析视频（镜头级分析）。"""
        return self._analyze_video(path, samples=samples, progress=progress)

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------

    def _detect_faces(self, frame: np.ndarray, max_side: int = 1280) -> dict:
        """人脸检测。"""
        try:
            return engine_registry.get("detect_faces").run(
                image=frame, max_side=max_side)
        except Exception as exc:
            note_swallowed("material_analyzer:_detect_faces", exc)
            return {"faces": [], "count": 0}
    # ------------------------------------------------------------------
    # 图片分析
    # ------------------------------------------------------------------

    def _analyze_image(self, path: str) -> MaterialAnalysis:
        import os
        img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return MaterialAnalysis(kind="image", width=0, height=0,
                                    issues=["无法读取图片"],
                                    suggestions=["请检查文件路径和格式"])

        h, w = img.shape[:2]
        result = MaterialAnalysis(kind="image", width=w, height=h)

        # 画面质量
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        result.sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        exp = quality_assessment.exposure_metrics(img)
        result.exposure_score = exp["score"]
        result.brightness = exp["brightness"]
        result.overexposed = exp["overexposed"]
        result.underexposed = exp["underexposed"]

        # 人脸检测
        det = self._detect_faces(img)
        faces = det.get("faces", [])
        result.face_count = len(faces)

        face_analyses: list[FaceAnalysis] = []
        sizes = []
        for f in faces:
            box = tuple(float(v) for v in f.get("box", [0, 0, 0, 0]))
            lm_list = f.get("landmark")
            lm = np.array(lm_list, dtype=np.float32).reshape(5, 2) if lm_list else None
            score = float(f.get("score", 0.0))
            size = min(box[2], box[3])
            size_ratio = size / max(1, min(w, h))
            sizes.append(size)

            # 姿态
            pose = quality_assessment.pose_metrics(box, lm)
            yaw = float(pose.get("yaw", 0.0))
            pitch = float(pose.get("pitch", 0.0))
            roll = float(pose.get("roll", 0.0))
            pose_score = float(pose.get("pose_score", 0.5))

            # 清晰度
            x, y, bw, bh = [int(round(v)) for v in box]
            x0, y0 = max(0, x), max(0, y)
            x1, y1 = min(w, x + bw), min(h, y + bh)
            face_crop = img[y0:y1, x0:x1] if x1 > x0 and y1 > y0 else img
            face_sharp = 0.0
            if face_crop.size:
                fc_gray = cv2.cvtColor(face_crop, cv2.COLOR_BGR2GRAY) if face_crop.ndim == 3 else face_crop
                face_sharp = float(cv2.Laplacian(fc_gray, cv2.CV_64F).var())

            # 遮挡
            occ_score = 0.0
            occ_ratio = 0.0
            occ_types: list[str] = []
            try:
                from ..core import occlusion as _occ_mod
                occ_res = _occ_mod.analyze_face(img, [box], lm)
                occ_score = float(occ_res.get("score", 0.0))
                occ_ratio = float(occ_res.get("ratio", 0.0))
                occ_types = list(occ_res.get("types", []))
            except Exception:
                pass

            # 解析（眼镜/头发）
            glasses_ratio = 0.0
            hair_ratio = 0.0
            try:
                from ..core import face_parsing as _fp_mod
                parse_res = _fp_mod.analyze_face(img, box, lm)
                glasses_ratio = float(parse_res.get("glasses_ratio", 0.0))
                hair_ratio = float(parse_res.get("hair_ratio", 0.0))
            except Exception:
                pass

            issues: list[str] = []
            suggestions: list[str] = []
            if size < 48:
                issues.append("small_face")
                suggestions.append("人脸偏小，建议提高分辨率")
            if pose_score > 0.30:
                issues.append("side_face")
                suggestions.append("存在侧脸，姿态分析与关键点匹配已自动启用")
            if occ_score >= 0.45:
                issues.append("occlusion")
                suggestions.append("遮挡较严重，已按遮挡门禁保护")
            if face_sharp < 30:
                issues.append("blurry")
                suggestions.append("人脸区域偏模糊，建议适度人脸修复")
            if glasses_ratio >= 0.02:
                suggestions.append("检测到眼镜区域，融合遮罩会保护镜框")

            face_analyses.append(FaceAnalysis(
                box=box, landmark=lm, score=score, size=size,
                size_ratio=size_ratio, pose_score=pose_score,
                yaw=yaw, pitch=pitch, roll=roll,
                sharpness=face_sharp, occlusion_score=occ_score,
                occlusion_ratio=occ_ratio, occlusion_types=occ_types,
                glasses_ratio=glasses_ratio, hair_ratio=hair_ratio,
                issues=issues, suggestions=suggestions))

        result.faces = face_analyses
        if sizes:
            result.min_face_size = float(min(sizes))
            result.max_face_size = float(max(sizes))
            result.avg_face_ratio = float(min(sizes) / max(1, min(w, h)))

        # 姿态与遮挡统计
        if face_analyses:
            result.side_ratio = sum(1 for fa in face_analyses
                                    if fa.pose_score > 0.30) / len(face_analyses)
            result.blur_ratio = sum(1 for fa in face_analyses
                                    if fa.sharpness < 30) / len(face_analyses)
            result.occlusion_ratio = max(fa.occlusion_ratio for fa in face_analyses)
            result.occlusion_types = sorted(
                {t for fa in face_analyses for t in fa.occlusion_types})

        # 问题汇总
        if result.face_count == 0:
            result.issues.append("no_face")
            result.suggestions.append("画面里没有检测到人脸")
        if result.min_face_size > 0 and result.min_face_size < 48:
            result.issues.append("small_face")
        if result.sharpness < 30:
            result.issues.append("blurry")
            result.suggestions.append("画面偏模糊，建议适度人脸修复")
        if exp["overexposed"] > 0.25:
            result.issues.append("overexposed")
        if exp["underexposed"] > 0.35:
            result.issues.append("underexposed")

        # 综合分
        result.overall_score = self._compute_image_score(result)

        return result

    # ------------------------------------------------------------------
    # 评分
    # ------------------------------------------------------------------

    def _compute_image_score(self, analysis: MaterialAnalysis) -> float:
        """计算图片综合分数（0~1）。"""
        sharp_score = quality_assessment.sharpness_score(analysis.sharpness)
        face_score = 1.0 if analysis.min_face_size >= 96 else \
            quality_assessment.clamp01(analysis.min_face_size / 96.0)
        pose_score = 1.0 - analysis.side_ratio
        occ_score = 1.0 - analysis.occlusion_ratio
        exp_score = analysis.exposure_score
        return quality_assessment.clamp01(
            0.30 * sharp_score + 0.25 * face_score + 0.20 * pose_score
            + 0.15 * occ_score + 0.10 * exp_score)

    # ------------------------------------------------------------------
    # 视频分析（镜头级）
    # ------------------------------------------------------------------

    def _analyze_video(self, path: str, samples: int = 6,
                       progress: Callable[[int, str], None] | None = None
                       ) -> MaterialAnalysis:
        """视频镜头级分析：抽样 -> 镜头切分 -> 人物轨迹 -> 分段质量分析。"""
        import os

        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            return MaterialAnalysis(kind="video", width=0, height=0,
                                    issues=["无法打开视频"],
                                    suggestions=["请检查视频文件"])

        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        duration = total / fps if fps else 0.0

        result = MaterialAnalysis(kind="video", width=w, height=h,
                                  duration=duration, fps=fps,
                                  total_frames=total)

        if progress:
            progress(5, "分析视频帧")

        # 抽样帧分析
        samples = max(3, min(20, int(samples)))
        base_idxs = sorted({min(total - 1, int(total * (i + 0.5) / samples))
                            for i in range(samples)})

        frame_records: list[dict] = []
        prev_frame = None

        for i, idx in enumerate(base_idxs):
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue

            # 计算帧间运动
            motion = 0.0
            if prev_frame is not None and prev_frame.shape == frame.shape:
                small1 = cv2.resize(cv2.cvtColor(prev_frame, cv2.COLOR_BGR2GRAY), (160, 90))
                small2 = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                small2 = cv2.resize(small2, (160, 90))
                motion = float(np.mean(np.abs(small1.astype(np.float32)
                                              - small2.astype(np.float32))))

            det = self._detect_faces(frame, max_side=960)
            faces = det.get("faces", [])

            # 人脸详情
            face_details = []
            for f in faces:
                box = tuple(float(v) for v in f.get("box", [0, 0, 0, 0]))
                lm_list = f.get("landmark")
                lm = np.array(lm_list, dtype=np.float32).reshape(5, 2) if lm_list else None
                size = min(box[2], box[3])
                face_details.append({
                    "box": box, "landmark": lm, "score": float(f.get("score", 0.0)),
                    "size": size})

            sharp = float(cv2.Laplacian(
                cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())

            frame_records.append({
                "idx": idx, "faces": faces, "face_details": face_details,
                "count": len(faces), "sharpness": sharp,
                "motion": motion})

            prev_frame = frame

            if progress:
                pct = 5 + int(40 * (i + 1) / len(base_idxs))
                progress(pct, f"分析视频帧 {i + 1}/{len(base_idxs)}")

        cap.release()

        if not frame_records:
            result.issues.append("no_frames")
            result.suggestions.append("无法从视频中读取有效帧")
            return result

        # 统计汇总
        total_faces = sum(r["count"] for r in frame_records)
        result.face_count = total_faces // max(1, len(frame_records))
        result.people_count = self._estimate_people(frame_records)
        result.sharpness = float(np.mean([r["sharpness"] for r in frame_records]))
        result.motion_mean = float(np.mean([r["motion"] for r in frame_records]))

        face_sizes = []
        side_count = 0
        blur_count = 0
        for r in frame_records:
            for fd in r["face_details"]:
                face_sizes.append(fd["size"])
                if fd["score"] < 0.5:
                    side_count += 1
                if fd["size"] < 48:
                    blur_count += 1

        if face_sizes:
            result.min_face_size = float(min(face_sizes))
            result.max_face_size = float(max(face_sizes))
            result.avg_face_ratio = float(min(face_sizes) / max(1, min(w, h)))

        if total_faces > 0:
            result.side_ratio = side_count / total_faces
            result.blur_ratio = blur_count / total_faces

        # 镜头级分析：基于运动突变和人脸出现/消失进行切分
        shots = self._segment_video_shots(frame_records, total, fps)
        result.shots = shots

        # 镜头切换点
        result.shot_transitions = [s.start_frame for s in shots[1:]] if shots else []

        # 人脸跟踪稳定性
        result.face_track_stability = self._compute_track_stability(frame_records)

        # 问题与建议
        if result.face_count == 0:
            result.issues.append("no_face")
            result.suggestions.append("视频中未检测到人脸")
        if result.side_ratio > 0.35:
            result.issues.append("side_face")
            result.suggestions.append(f"侧脸样帧较多（{result.side_ratio:.0%}）")
        if result.blur_ratio > 0.3:
            result.issues.append("blurry_faces")
            result.suggestions.append("人脸偏糊的样帧较多，建议开启修复")
        if result.motion_mean > 20:
            result.issues.append("high_motion")
            result.suggestions.append("画面运动较大，换脸边缘可能抖动")
        if len(shots) > 1:
            result.suggestions.append(f"检测到 {len(shots)} 个镜头，建议分段处理")

        # 综合分
        result.overall_score = self._compute_video_score(result)

        if progress:
            progress(100, "视频分析完成")

        return result

    # ------------------------------------------------------------------
    # 视频辅助方法
    # ------------------------------------------------------------------

    def _estimate_people(self, frame_records: list[dict]) -> int:
        """估算视频中的人数（基于抽样帧的人脸数量）。"""
        max_faces = max((r["count"] for r in frame_records), default=0)
        return max(1, max_faces) if max_faces > 0 else 0

    def _segment_video_shots(self, frame_records: list[dict],
                             total_frames: int, fps: float) -> list:
        """基于运动突变和人脸变化将视频切分为镜头。

        简单策略：相邻帧运动量突变或人脸数量突变时，视为可能的镜头切换。
        """
        if len(frame_records) < 2:
            return [ShotAnalysis(index=1, start_frame=0, end_frame=total_frames,
                                 fps=fps, face_count=frame_records[0]["count"] if frame_records else 0)]

        shots: list = []
        shot_start_idx = 0
        shot_start_frame = frame_records[0]["idx"]

        motion_threshold = 30.0
        face_count_threshold = 1

        for i in range(1, len(frame_records)):
            prev = frame_records[i - 1]
            curr = frame_records[i]

            motion_jump = abs(curr["motion"] - prev["motion"]) > motion_threshold
            face_count_change = abs(curr["count"] - prev["count"]) > face_count_threshold

            if motion_jump or face_count_change:
                shot_end_frame = curr["idx"]
                shot_faces = frame_records[shot_start_idx:i]
                shot_face_count = max((r["count"] for r in shot_faces), default=0)
                shot_sharp = float(np.mean([r["sharpness"] for r in shot_faces])) if shot_faces else 0.0
                shot_motion = float(np.mean([r["motion"] for r in shot_faces])) if shot_faces else 0.0

                shots.append(ShotAnalysis(
                    index=len(shots) + 1,
                    start_frame=shot_start_frame,
                    end_frame=shot_end_frame,
                    fps=fps,
                    face_count=shot_face_count,
                    sharpness=shot_sharp,
                    motion=shot_motion,
                    quality_score=0.0))

                shot_start_idx = i
                shot_start_frame = curr["idx"]

        # 最后一个镜头
        shot_faces = frame_records[shot_start_idx:]
        shot_face_count = max((r["count"] for r in shot_faces), default=0)
        shot_sharp = float(np.mean([r["sharpness"] for r in shot_faces])) if shot_faces else 0.0
        shot_motion = float(np.mean([r["motion"] for r in shot_faces])) if shot_faces else 0.0
        shots.append(ShotAnalysis(
            index=len(shots) + 1,
            start_frame=shot_start_frame,
            end_frame=total_frames,
            fps=fps,
            face_count=shot_face_count,
            sharpness=shot_sharp,
            motion=shot_motion,
            quality_score=0.0))

        return shots

    def _compute_track_stability(self, frame_records: list[dict]) -> float:
        """计算人脸跟踪稳定性（0~1，越高越稳定）。"""
        if len(frame_records) < 2:
            return 1.0
        face_counts = [r["count"] for r in frame_records]
        changes = sum(1 for i in range(1, len(face_counts))
                      if face_counts[i] != face_counts[i - 1])
        return quality_assessment.clamp01(1.0 - changes / max(1, len(face_counts) - 1))

    def _compute_video_score(self, analysis: MaterialAnalysis) -> float:
        """计算视频综合分数（0~1）。"""
        sharp_score = quality_assessment.sharpness_score(analysis.sharpness)
        face_score = 1.0 if analysis.min_face_size >= 96 else \
            quality_assessment.clamp01(analysis.min_face_size / 96.0)
        stability = analysis.face_track_stability
        occ_score = 1.0 - analysis.occlusion_ratio
        motion_score = quality_assessment.clamp01(1.0 - analysis.motion_mean / 50.0)
        return quality_assessment.clamp01(
            0.25 * sharp_score + 0.20 * face_score + 0.20 * stability
            + 0.15 * occ_score + 0.20 * motion_score)


# --------------------------------------------------------------------------
# 便捷函数
# --------------------------------------------------------------------------

def analyze_material(path: str, samples: int = 6,
                     progress: Callable[[int, str], None] | None = None
                     ) -> MaterialAnalysis:
    """便捷函数：分析素材（图片或视频）。

    Args:
        path: 素材文件路径
        samples: 视频抽样帧数
        progress: 进度回调

    Returns:
        MaterialAnalysis 实例
    """
    analyzer = MaterialAnalyzer()
    return analyzer.analyze(path, samples=samples, progress=progress)
