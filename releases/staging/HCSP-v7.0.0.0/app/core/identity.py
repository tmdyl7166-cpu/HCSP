"""身份校验的多因子证据，不把单一余弦阈值当成“换脸失败”判决。

真正决定“像不像目标人物”的是 ArcFace 余弦；但低余弦可能来自侧脸、遮挡、
对齐误差或脸太小，而不是换脸失败。因此这里把余弦与姿态、遮挡、对齐误差
一起评估，只输出“疑似身份丢失”，是否触发返工由上层按证据强度决定。

推荐的余弦相似度阈值（可通过 settings.identity_cosine_threshold 覆盖）：
- 相似度 >= 0.5 判定为同一人
- 相似度 < 0.3 判定为不同人
- 默认阈值 0.45 在两者之间，由多因子证据共同判定。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# -- 推荐阈值（均可在 settings 里通过 identity_cosine_threshold 覆盖） --
IDENTITY_COSINE_THRESHOLD: float = 0.45
# 高质量证据下，即使低于此阈值也被视为“强证据”而非直接失败的缩减量
IDENTITY_STRONG_EVIDENCE_DELTA: float = 0.10

# 与 swap.py 的 ArcFace 112 模板一致；单独放一份避免循环导入。
_ARCFACE_112 = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                         [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)


@dataclass
class IdentityEvidence:
    cosine: float
    threshold: float
    yaw: float = 0.0
    pitch: float = 0.0
    roll_deg: float = 0.0
    pose_score: float = 0.0
    alignment_error: float = 0.0
    occlusion: float = 0.0
    face_size: float = 0.0
    evidence_score: float = 0.0
    verdict: str = "ok"           # ok | suspect_loss
    strong: bool = False          # 高质量证据下仍明显低相似度，才允许触发返工
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "cosine": round(float(self.cosine), 3),
            "threshold": round(float(self.threshold), 3),
            "yaw": round(float(self.yaw), 3),
            "pitch": round(float(self.pitch), 3),
            "roll_deg": round(float(self.roll_deg), 2),
            "pose_score": round(float(self.pose_score), 3),
            "alignment_error": round(float(self.alignment_error), 4),
            "occlusion": round(float(self.occlusion), 3),
            "face_size": round(float(self.face_size), 1),
            "evidence_score": round(float(self.evidence_score), 3),
            "verdict": self.verdict,
            "strong": bool(self.strong),
            "reasons": list(self.reasons),
        }


def face_pose(box, landmark) -> tuple[float, float, float, float]:
    """由五点估计偏航/俯仰/滚转与 0~1 姿态质量损失（越大越不可靠）。"""
    lm = np.asarray(landmark if landmark is not None else [], dtype=np.float32)
    if lm.shape != (5, 2):
        return 0.0, 0.0, 0.0, 0.5
    h, w = max(1.0, float(box[3])), max(1.0, float(box[2]))
    eye_dx = float(lm[1][0] - lm[0][0])
    eye_dy = float(lm[1][1] - lm[0][1])
    eye_dist = max(1.0, float(np.hypot(eye_dx, eye_dy)))
    eye_mid = (lm[0] + lm[1]) / 2.0
    # 鼻尖相对双眼中点偏移 / 眼距：偏航的几何代理
    yaw = float((lm[2][0] - eye_mid[0]) / eye_dist)
    mouth_mid = (lm[3] + lm[4]) / 2.0
    # 鼻尖在眼-嘴中线的上下位置：俯仰的几何代理
    pitch = float((lm[2][1] - eye_mid[1]) / max(1.0, mouth_mid[1] - eye_mid[1]) - 0.5)
    roll = float(np.degrees(np.arctan2(eye_dy, eye_dx)))
    pose = (max(0.0, abs(yaw) - 0.14) / 0.26
            + max(0.0, abs(pitch) - 0.12) / 0.30
            + max(0.0, abs(roll) - 18.0) / 35.0)
    return yaw, pitch, roll, min(1.0, pose)


def alignment_error(landmark, box=None, size: int = 112) -> float:
    """五点对齐残差（像素/眼距）；只用于判断证据是否可靠，不作为换脸判决。"""
    import cv2
    lm = np.asarray(landmark if landmark is not None else [], dtype=np.float32)
    if lm.shape != (5, 2):
        return 1.0
    dst = _ARCFACE_112 * (float(size) / 112.0)
    mat, _ = cv2.estimateAffinePartial2D(lm, dst.astype(np.float32), method=cv2.LMEDS)
    if mat is None:
        return 1.0
    pts = cv2.transform(lm.reshape(1, -1, 2), mat).reshape(-1, 2)
    eye_dist = max(1.0, float(np.linalg.norm(lm[1] - lm[0])))
    # 归一化到眼距；0.04 约等于 4% 眼距的平均偏差
    return float(np.mean(np.linalg.norm(pts - dst, axis=1)) / eye_dist)


def assess_identity(cosine: float, box, landmark, *,
                    threshold: float = 0.45, occlusion: float = 0.0,
                    face_size: float | None = None) -> IdentityEvidence:
    """综合余弦、姿态、遮挡、对齐误差，输出“ok / 疑似身份丢失”。"""
    yaw, pitch, roll, pose = face_pose(box, landmark)
    align = alignment_error(landmark, box, 112)
    size = float(face_size if face_size is not None else min(box[2], box[3]))
    occ = max(0.0, min(1.0, float(occlusion or 0.0)))
    small_penalty = max(0.0, (48.0 - size) / 48.0) * 0.35
    # 只解释低分的来源；不把“姿态差”当成换脸成功，也不把“低分”直接判失败。
    evidence = (float(cosine) - 0.12 * pose - 0.10 * occ
                - 0.08 * min(1.0, align * 8.0) - small_penalty)
    reasons: list[str] = []
    if pose > 0.25:
        reasons.append(f"姿态偏转（偏航 {yaw:+.2f}，滚转 {roll:+.1f}°）")
    if occ >= 0.30:
        reasons.append(f"遮挡证据 {occ:.0%}")
    if align > 0.04:
        reasons.append(f"五点对齐残差 {align:.3f}")
    if size < 48:
        reasons.append(f"人脸偏小（{size:.0f}px）")
    if cosine >= threshold:
        return IdentityEvidence(cosine, threshold, yaw, pitch, roll, pose,
                                align, occ, size, evidence, "ok", False, reasons)
    # 高质量证据（姿态正、无遮挡、对齐好、脸够大）下仍低分，才允许上层触发返工。
    strong = (pose < 0.22 and occ < 0.30 and align < 0.045 and size >= 56
              and cosine < threshold - 0.10)
    reasons.append(f"身份相似度 {cosine:.3f} 低于阈值 {threshold:.2f}")
    return IdentityEvidence(cosine, threshold, yaw, pitch, roll, pose,
                            align, occ, size, evidence, "suspect_loss",
                            bool(strong), reasons)
