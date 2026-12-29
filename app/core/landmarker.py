"""人脸关键点与姿态分析（v6.1 / v7.0 Sidecar）。

优先使用 MediaPipe Face Landmarker（478 个三维关键点 + 52 个表情系数）。从 v7.0 起
MediaPipe 不再装进主程序 venv（它的 NumPy/Protobuf ABI 与主程序 OpenCV 4.14 /
NumPy 2.5.5 / onnxruntime 1.32 冲突），改为通过 ``app.core.mediapipe_sidecar``
与独立子进程 ``MediaPipeWorker`` 通信；Worker 或模型缺失时自动降级到“五点几何估计”：

- 姿态（偏航 / 俯仰 / 滚转）由双眼、鼻尖、嘴角的几何关系估计，与
  ``identity.face_pose`` 同源，保证离线环境仍能给出可解释的角度；
- 表情系数只给出能由五点/局部纹理可靠推出的少量指标，其余保持 0，
  并显式标注 ``blendshape_source="heuristic"``，不冒充 MediaPipe 输出；
- 不伪造 478 点：降级时 ``landmark_count=5``、``landmarks_3d=False``。

模型文件由工具层管理（``%LOCALAPPDATA%\\HCSP\\Tools\\mediapipe\\face_landmarker.task``，
首启按需下载），不再从 ``Models/mediapipe`` 读取。
"""
from __future__ import annotations

import threading
import time

import numpy as np

from .error_log import note_swallowed
from . import mediapipe_sidecar

# MediaPipe Face Landmarker 的 52 个表情系数（ARKit 命名，顺序与模型输出一致）
BLENDSHAPES: tuple[str, ...] = (
    "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft",
    "browOuterUpRight", "cheekPuff", "cheekSquintLeft", "cheekSquintRight",
    "eyeBlinkLeft", "eyeBlinkRight", "eyeLookDownLeft", "eyeLookDownRight",
    "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft", "eyeLookOutRight",
    "eyeLookUpLeft", "eyeLookUpRight", "eyeSquintLeft", "eyeSquintRight",
    "eyeWideLeft", "eyeWideRight", "jawForward", "jawLeft", "jawOpen",
    "jawRight", "mouthClose", "mouthDimpleLeft", "mouthDimpleRight",
    "mouthFrownLeft", "mouthFrownRight", "mouthFunnel", "mouthLeft",
    "mouthLowerDownLeft", "mouthLowerDownRight", "mouthPressLeft",
    "mouthPressRight", "mouthPucker", "mouthRight", "mouthRollLower",
    "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper", "mouthSmileLeft",
    "mouthSmileRight", "mouthStretchLeft", "mouthStretchRight",
    "mouthUpperUpLeft", "mouthUpperUpRight", "noseSneerLeft", "noseSneerRight",
    "tongueOut",
)

# MediaPipe 关键点索引（用于 3D 姿态估计）
_IDX_LEFT_EYE = (33, 133)
_IDX_RIGHT_EYE = (362, 263)
_IDX_NOSE_TIP = 1
_IDX_CHIN = 152
_IDX_FOREHEAD = 10

_LOCK = threading.Lock()
_IMPL: "_SidecarBackend | None" = None
_IMPL_ERROR = ""
_IMPL_CHECKED = False


class _SidecarBackend:
    """把 MediaPipeWorker 的 JSON 应答包装成原有 ``impl.detect(image)`` 语义。"""

    name = "mediapipe-sidecar"

    def __init__(self) -> None:
        self._ts = 0

    def next_ts(self) -> int:
        # Worker 用 VIDEO 模式，时间戳必须严格递增
        self._ts = max(self._ts + 33, int(time.monotonic() * 1000))
        return self._ts

    def detect(self, frame) -> dict:
        return mediapipe_sidecar.detect(frame, self.next_ts())

    def close(self) -> None:
        mediapipe_sidecar.shutdown()


def _get_impl():
    """懒加载 Sidecar 后端；不可用时返回 (None, 中文原因)。"""
    global _IMPL, _IMPL_ERROR, _IMPL_CHECKED
    with _LOCK:
        if _IMPL_CHECKED:
            return _IMPL, _IMPL_ERROR
        _IMPL_CHECKED = True
        try:
            ok = mediapipe_sidecar.available()
        except Exception as exc:
            _IMPL_ERROR = f"Sidecar 状态检查失败（{type(exc).__name__}）"
            return None, _IMPL_ERROR
        if not ok:
            _IMPL_ERROR = "MediaPipe Worker 未就绪（组件或 face_landmarker.task 未安装）"
            return None, _IMPL_ERROR
        try:
            backend = _SidecarBackend()
            backend.detect  # noqa: B018 - 触发属性存在性检查，保持接口契约
            _IMPL = backend
            _IMPL_ERROR = ""
        except Exception as exc:
            _IMPL = None
            _IMPL_ERROR = f"MediaPipe Sidecar 初始化失败：{type(exc).__name__}: {exc}"
        return _IMPL, _IMPL_ERROR


def reset() -> None:
    """清空缓存（测试或切换模型后调用）。"""
    global _IMPL, _IMPL_ERROR, _IMPL_CHECKED
    with _LOCK:
        try:
            if _IMPL is not None:
                _IMPL.close()
        except Exception as exc:
            note_swallowed('app/core/landmarker.py:105 reset', exc)
        _IMPL = None
        _IMPL_ERROR = ""
        _IMPL_CHECKED = False


def status() -> dict:
    """当前关键点后端状态（供界面/报告展示）。"""
    impl, reason = _get_impl()
    if impl is not None:
        model = mediapipe_sidecar.model_file()
        return {"backend": "mediapipe-sidecar", "available": True,
                "landmark_count": 478, "model": str(model or ""),
                "reason": "MediaPipe Face Landmarker（独立 Worker）已就绪"}
    return {"backend": "geometry", "available": True,
            "landmark_count": 5, "model": "",
            "reason": f"使用五点几何估计（{reason}）"}


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _empty_blendshapes() -> dict[str, float]:
    return {name: 0.0 for name in BLENDSHAPES}


def _label(yaw: float, pitch: float, roll: float) -> str:
    yaw_abs, pitch_abs, roll_abs = abs(yaw), abs(pitch), abs(roll)
    if yaw_abs <= 12 and pitch_abs <= 12 and roll_abs <= 10:
        return "正面"
    if yaw_abs <= 28 and pitch_abs <= 22 and roll_abs <= 22:
        return "轻微侧脸"
    return "侧脸/大角度"


def pose_from_five(box, landmark) -> dict:
    """由五点关键点估计姿态角度（度）与 0~1 姿态损失。"""
    lm = np.asarray(landmark if landmark is not None else [], dtype=np.float32)
    if lm.shape != (5, 2):
        return {"yaw": 0.0, "pitch": 0.0, "roll": 0.0, "pose_score": 0.5,
                "yaw_norm": 0.0, "pitch_norm": 0.0, "label": "未知", "valid": False}
    from . import identity

    yaw_n, pitch_n, roll, pose = identity.face_pose(box, lm)
    yaw = _clamp(yaw_n * 85.0, -85.0, 85.0)
    pitch = _clamp(pitch_n * 70.0, -60.0, 60.0)
    return {"yaw": round(yaw, 1), "pitch": round(pitch, 1),
            "roll": round(float(roll), 1),
            "pose_score": round(_clamp(pose, 0.0, 1.0), 3),
            "yaw_norm": round(float(yaw_n), 3),
            "pitch_norm": round(float(pitch_n), 3),
            "label": _label(yaw, pitch, roll), "valid": True}


def _pose_from_mesh(landmarks: np.ndarray) -> dict:
    """从 478 点三维坐标估计姿态；landmarks 为 (N,3) 像素坐标。"""
    lm = np.asarray(landmarks, dtype=np.float32)
    if lm.ndim != 2 or lm.shape[0] < 468:
        return {"yaw": 0.0, "pitch": 0.0, "roll": 0.0, "pose_score": 0.5,
                "label": "未知", "valid": False}
    left = lm[list(_IDX_LEFT_EYE)].mean(axis=0)
    right = lm[list(_IDX_RIGHT_EYE)].mean(axis=0)
    nose = lm[_IDX_NOSE_TIP]
    chin = lm[_IDX_CHIN]
    forehead = lm[_IDX_FOREHEAD]
    eye_vec = right - left
    eye_d = float(np.linalg.norm(eye_vec[:2])) or 1.0
    roll = float(np.degrees(np.arctan2(eye_vec[1], eye_vec[0])))
    eye_mid = (left + right) / 2.0
    # 偏航：鼻尖相对双眼中点的水平偏移 / 眼距；45° 侧脸约偏移 0.7 眼距
    yaw_n = float((nose[0] - eye_mid[0]) / eye_d)
    yaw = _clamp(float(np.degrees(np.arctan2(yaw_n, 0.75))), -85.0, 85.0)
    # 俯仰：鼻尖在额头-下巴连线上的位置偏移
    face_h = float(np.linalg.norm(chin[:2] - forehead[:2])) or 1.0
    pitch_n = float((nose[1] - eye_mid[1]) / face_h - 0.38)
    pitch = _clamp(pitch_n * 120.0, -60.0, 60.0)
    pose = (max(0.0, abs(yaw) - 12.0) / 26.0
            + max(0.0, abs(pitch) - 12.0) / 30.0
            + max(0.0, abs(roll) - 18.0) / 35.0)
    pose_score = _clamp(pose, 0.0, 1.0)
    return {"yaw": round(yaw, 1), "pitch": round(pitch, 1),
            "roll": round(roll, 1), "pose_score": round(pose_score, 3),
            "yaw_norm": round(yaw_n, 3), "pitch_norm": round(pitch_n, 3),
            "label": _label(yaw, pitch, roll), "valid": True}


def _analyze_mediapipe(impl, frame, box=None) -> dict | None:
    """调用 MediaPipe Worker；失败或未检出返回 None 由调用方降级。

    Worker 返回归一化坐标（x/y∈[0,1]，z 以图像宽度为单位），这里换算成像素，
    与 ``_pose_from_mesh`` 的像素口径保持一致。
    """
    reply = impl.detect(frame)
    faces = [f for f in (reply.get("faces") or []) if f.get("landmarks")]
    if not faces:
        return None
    h, w = frame.shape[:2]
    picked = faces[0]
    if box is not None and len(box) >= 4:
        bx, by, bw, bh = [float(v) for v in box[:4]]
        cx, cy = bx + bw / 2.0, by + bh / 2.0
        best_d = 1e18
        for item in faces:
            pts0 = np.asarray(item["landmarks"], dtype=np.float32)
            px, py = float(pts0[:, 0].mean()) * w, float(pts0[:, 1].mean()) * h
            d = (px - cx) ** 2 + (py - cy) ** 2
            if d < best_d:
                picked, best_d = item, d
    raw = np.asarray(picked["landmarks"], dtype=np.float32)
    if raw.ndim != 2 or raw.shape[0] < 400:
        return None
    pts = np.column_stack([raw[:, 0] * w, raw[:, 1] * h, raw[:, 2] * w]).astype(np.float32)
    pose = _pose_from_mesh(pts)
    blendshapes = _empty_blendshapes()
    for name, score in (picked.get("blendshapes") or {}).items():
        if name in blendshapes:
            blendshapes[name] = round(_clamp(float(score), 0.0, 1.0), 4)
    return {"backend": "mediapipe-sidecar", "valid": True,
            "landmarks": pts.tolist(), "landmark_count": int(pts.shape[0]),
            "landmarks_3d": True, "pose": pose, "blendshapes": blendshapes,
            "blendshape_source": "mediapipe",
            "expression": _expression_from_blendshapes(blendshapes),
            "notes": []}


def _expression_from_blendshapes(bs: dict[str, float]) -> dict:
    return {
        "mouth_open": round(float(bs.get("jawOpen", 0.0)), 3),
        "smile": round((float(bs.get("mouthSmileLeft", 0.0))
                        + float(bs.get("mouthSmileRight", 0.0))) / 2.0, 3),
        "eye_blink": round((float(bs.get("eyeBlinkLeft", 0.0))
                            + float(bs.get("eyeBlinkRight", 0.0))) / 2.0, 3),
        "brow_up": round(float(bs.get("browInnerUp", 0.0)), 3),
    }


def _heuristic_blendshapes(frame, box, landmark) -> tuple[dict, dict]:
    """五点 + 局部纹理的表情代理；只填充可解释的少量系数。"""
    bs = _empty_blendshapes()
    expr = {"mouth_open": 0.0, "smile": 0.0, "eye_blink": 0.0, "brow_up": 0.0}
    if frame is None or landmark is None:
        return bs, expr
    try:
        from . import quality_expression

        m = quality_expression.metrics(frame, list(box or [0, 0, 0, 0]), landmark)
    except Exception:
        m = {"valid": False}
    if not m.get("valid"):
        return bs, expr
    # 五点口径：mouth_open 约 0.4~0.8；mouth_width/眼距 约 0.7~1.2
    jaw = _clamp((float(m.get("mouth_open", 0.0)) - 0.45) / 0.35, 0.0, 1.0)
    smile = _clamp((float(m.get("mouth_width", 0.0)) - 0.90) / 0.40, 0.0, 1.0)
    bs["jawOpen"] = round(jaw, 4)
    bs["mouthSmileLeft"] = bs["mouthSmileRight"] = round(smile, 4)
    bs["mouthClose"] = round(_clamp(1.0 - jaw, 0.0, 1.0), 4)
    expr.update(mouth_open=round(jaw, 3), smile=round(smile, 3))
    return bs, expr


def analyze(frame, box=None, landmark=None, *, prefer_mediapipe: bool | None = None,
            use_landmarker: bool | None = None) -> dict:
    """分析单张人脸的关键点/姿态/表情。

    返回字典始终包含 ``backend`` / ``valid`` / ``pose`` / ``blendshapes`` /
    ``expression`` / ``landmark_count``；MediaPipe 不可用时自动降级且不抛错。
    """
    empty = {"backend": "geometry", "valid": False, "landmarks": None,
             "landmark_count": 0, "landmarks_3d": False,
             "pose": pose_from_five(box, landmark),
             "blendshapes": _empty_blendshapes(),
             "blendshape_source": "heuristic", "expression": {},
             "notes": []}
    if frame is None or getattr(frame, "size", 0) == 0:
        empty["notes"] = ["没有可分析的画面"]
        return empty
    if use_landmarker is None:
        try:
            from .settings import settings

            use_landmarker = str(settings.get("landmarker_backend", "auto")).lower() != "geometry"
        except Exception:
            use_landmarker = True
    want_mp = bool(use_landmarker) if prefer_mediapipe is None else bool(prefer_mediapipe)
    notes: list[str] = []
    if want_mp:
        impl, reason = _get_impl()
        if impl is not None:
            try:
                got = _analyze_mediapipe(impl, frame, box)
                if got is not None:
                    return got
                notes.append("MediaPipe 未检测到人脸，使用五点几何估计")
            except Exception as exc:
                notes.append(f"MediaPipe 分析失败，已降级：{type(exc).__name__}")
        else:
            notes.append(reason)
    lm = np.asarray(landmark if landmark is not None else [], dtype=np.float32)
    pose = pose_from_five(box, lm)
    bs, expr = _heuristic_blendshapes(frame, box, lm)
    valid = bool(pose.get("valid"))
    return {"backend": "geometry", "valid": valid,
            "landmarks": lm.tolist() if lm.shape == (5, 2) else None,
            "landmark_count": 5 if valid else 0, "landmarks_3d": False,
            "pose": pose, "blendshapes": bs,
            "blendshape_source": "heuristic", "expression": expr,
            "notes": notes}
