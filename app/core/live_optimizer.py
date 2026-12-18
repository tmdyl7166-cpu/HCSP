"""实时画面自动优化：把"看得见的画面问题"变成可执行的参数调整。

只做能测量的判断，不做审美臆断：
- 曝光（亮度均值、过曝/欠曝像素占比）
- 清晰度（人脸区域拉普拉斯方差）
- 运动量（相邻帧灰度差，用来抑制羽化造成的拖影）
- 人脸与周边的亮度差（决定要不要强制开颜色匹配）

输出是一组可直接喂给 ``LiveSwapper.set_options`` 的参数 + 一句中文原因，
界面上把它显示出来，用户永远知道"AI 为什么这么调"。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import cv2
import numpy as np

DEFAULT_FEATHER = 0.22
MOTION_FEATHER = 0.16
STILL_FEATHER = 0.26


@dataclass
class LiveMetrics:
    brightness: float = 0.0        # 0~255 灰度均值
    overexposed: float = 0.0       # 过曝像素占比（>=245）
    underexposed: float = 0.0      # 欠曝像素占比（<=10）
    sharpness: float = 0.0         # 人脸区域 Laplacian 方差
    motion: float = 0.0            # 相邻帧平均灰度差（0~255）
    face_diff: float = 0.0         # 人脸区域与周边亮度差（0~255）
    faces: int = 0

    def as_text(self) -> str:
        return (f"亮度 {self.brightness:.0f}/255，过曝 {self.overexposed:.0%}，"
                f"欠曝 {self.underexposed:.0%}，清晰度 {self.sharpness:.0f}，"
                f"运动 {self.motion:.0f}，人脸周边亮度差 {self.face_diff:.0f}，"
                f"人脸 {self.faces} 张")

    def as_dict(self) -> dict:
        return {"brightness": round(self.brightness, 1),
                "overexposed": round(self.overexposed, 3),
                "underexposed": round(self.underexposed, 3),
                "sharpness": round(self.sharpness, 1),
                "motion": round(self.motion, 1),
                "face_diff": round(self.face_diff, 1),
                "faces": int(self.faces)}


@dataclass
class LiveTuning:
    feather: float = DEFAULT_FEATHER
    color: bool = True
    only_largest: bool = True
    reasons: list[str] = field(default_factory=list)

    def as_text(self) -> str:
        return "；".join(self.reasons) or "画面稳定，保持默认参数"

    def as_dict(self) -> dict:
        return {"feather": round(self.feather, 3), "color": bool(self.color),
                "only_largest": bool(self.only_largest),
                "reasons": list(self.reasons)}


def measure(frame: np.ndarray | None, boxes: list[dict] | None = None,
            prev_gray: np.ndarray | None = None) -> LiveMetrics:
    """从一帧里算出全部指标；小图计算，耗时通常在 1~3ms。"""
    if frame is None or getattr(frame, "size", 0) == 0:
        return LiveMetrics()
    h, w = frame.shape[:2]
    scale = min(1.0, 320.0 / float(max(h, w)))
    small = cv2.resize(frame, (max(2, int(w * scale)), max(2, int(h * scale))),
                       interpolation=cv2.INTER_AREA) if scale < 1.0 else frame
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    metrics = LiveMetrics(brightness=float(gray.mean()),
                          overexposed=float((gray >= 245).mean()),
                          underexposed=float((gray <= 10).mean()),
                          sharpness=float(cv2.Laplacian(gray, cv2.CV_64F).var()),
                          faces=len(boxes or []))
    if prev_gray is not None and prev_gray.shape == gray.shape:
        metrics.motion = float(np.mean(np.abs(gray.astype(np.float32)
                                              - prev_gray.astype(np.float32))))
    if boxes:
        x, y, bw, bh = [float(v) * scale for v in boxes[0].get("bbox", [0, 0, 0, 0])[:4]]
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(gray.shape[1], int(x + bw)), min(gray.shape[0], int(y + bh))
        if x1 - x0 > 8 and y1 - y0 > 8:
            roi = gray[y0:y1, x0:x1]
            face_mean = float(roi.mean())
            ring = gray.copy()
            ring[y0:y1, x0:x1] = 0
            around = ring[ring > 0]
            if around.size:
                metrics.face_diff = abs(face_mean - float(around.mean()))
            metrics.sharpness = float(cv2.Laplacian(roi, cv2.CV_64F).var())
    return metrics


def recommend(metrics: LiveMetrics, only_largest: bool = True) -> LiveTuning:
    """按指标给出参数建议；规则全部可解释。"""
    tuning = LiveTuning(only_largest=only_largest)
    if metrics.motion >= 25:
        tuning.feather = MOTION_FEATHER
        tuning.reasons.append(f"画面运动较大（{metrics.motion:.0f}），收窄羽化避免拖影")
    elif metrics.motion <= 6 and metrics.faces > 0:
        tuning.feather = STILL_FEATHER
        tuning.reasons.append("画面稳定，放宽羽化让边缘更自然")
    if metrics.face_diff >= 18:
        tuning.color = True
        tuning.reasons.append(f"人脸与周边亮度差 {metrics.face_diff:.0f}，保持颜色匹配")
    if metrics.brightness < 55:
        tuning.reasons.append("画面偏暗，建议补光；颜色匹配保持开启")
        tuning.color = True
    if metrics.overexposed > 0.25:
        tuning.reasons.append("过曝明显，建议避开强光或降低曝光")
    if metrics.underexposed > 0.35:
        tuning.reasons.append("大面积欠曝，细节会丢失，建议补光后再开播")
    if metrics.faces > 1:
        tuning.reasons.append(f"画面里有 {metrics.faces} 张脸，按当前设置处理")
    if metrics.sharpness and metrics.sharpness < 30 and metrics.faces:
        tuning.reasons.append("人脸偏软，建议靠近镜头或提高分辨率")
    return tuning


class LiveOptimizer:
    """按时间间隔采样分析，避免每帧都测量拖慢采集。"""

    def __init__(self, interval_s: float = 6.0) -> None:
        self.interval_s = max(1.0, float(interval_s))
        self._prev_gray: np.ndarray | None = None
        self._last_at = 0.0
        self.metrics = LiveMetrics()
        self.tuning = LiveTuning()
        self.rounds = 0

    def reset(self) -> None:
        self._prev_gray = None
        self._last_at = 0.0
        self.metrics = LiveMetrics()
        self.tuning = LiveTuning()
        self.rounds = 0

    def due(self, now: float | None = None) -> bool:
        return (now or time.time()) - self._last_at >= self.interval_s

    def analyze(self, frame: np.ndarray | None, boxes: list[dict] | None = None,
                only_largest: bool = True, force: bool = False) -> LiveTuning | None:
        """到间隔（或 force=True）时分析一帧并返回新参数，否则返回 None。"""
        now = time.time()
        if not force and not self.due(now):
            return None
        gray = None
        if frame is not None:
            try:
                small = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            except Exception:
                gray = None
        self.metrics = measure(frame, boxes, self._prev_gray)
        self._prev_gray = gray
        self.tuning = recommend(self.metrics, only_largest=only_largest)
        self._last_at = now
        self.rounds += 1
        return self.tuning