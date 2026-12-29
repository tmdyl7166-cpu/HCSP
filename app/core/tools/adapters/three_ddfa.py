"""3DDFA_V2：人脸 62 维参数回归 + BFM 顶点重建（用于遮挡/大角度姿态判定）。

权重与 BFM 系数均为可选下载资产；缺失或未 READY 时调用方必须回退到 2D 关键点。
"""
from __future__ import annotations

import threading

import cv2
import numpy as np

from ._runtime import model_path, session, tool_ready

_LOCK = threading.Lock()
_SESS = None
_INPUT = ""

_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class ToolNotReady(RuntimeError):
    pass


def available() -> bool:
    return tool_ready("three_ddfa") and model_path("three_ddfa") is not None


def _load():
    global _SESS, _INPUT
    with _LOCK:
        if _SESS is not None:
            return _SESS, _INPUT
        path = model_path("three_ddfa")
        if path is None or not path.is_file():
            raise ToolNotReady("3DDFA 权重缺失")
        sess = session(path)
        ins = sess.get_inputs()
        if len(ins) != 1:
            raise ToolNotReady(f"输入数量异常：{len(ins)}")
        _SESS, _INPUT = sess, ins[0].name
        return _SESS, _INPUT


def predict_params(face_bgr: np.ndarray, size: int = 120) -> np.ndarray:
    """输入人脸裁剪（BGR），返回 62 维参数（前 3 为位姿旋转，末 3 为平移）。"""
    if face_bgr is None or face_bgr.size == 0:
        raise ValueError("空人脸裁剪")
    sess, name = _load()
    rgb = cv2.cvtColor(cv2.resize(face_bgr, (size, size)), cv2.COLOR_BGR2RGB)
    x = rgb.astype(np.float32) / 255.0
    x = (x - _MEAN) / _STD
    x = np.transpose(x, (2, 0, 1))[None, ...]
    out = sess.run(None, {name: np.ascontiguousarray(x, dtype=np.float32)})[0]
    arr = np.asarray(out, dtype=np.float32).ravel()
    if arr.size < 62:
        raise ValueError(f"参数维度不足：{arr.size}")
    return arr[:62]


def bfm_file():
    from .. import tool_paths
    from ..tool_manifest import get as get_spec
    spec = get_spec("three_ddfa")
    if spec is None:
        return None
    for item in spec.files:
        if item.rel.endswith("bfm.npz") or item.rel.endswith("bfm_noneck_v3.npz"):
            p = tool_paths.runtime_target(spec, item)
            if p.is_file():
                return p
    return None


def vertices(params: np.ndarray) -> np.ndarray:
    """用 BFM 系数重建三维顶点；缺资产时抛 ToolNotReady 而不是返回假数据。"""
    path = bfm_file()
    if path is None:
        raise ToolNotReady("BFM 系数缺失（bfm_noneck_v3.npz）")
    with np.load(path) as npz:
        keys = set(npz.files)
        if "meanshape" not in keys:
            raise ToolNotReady(f"BFM 字段缺失：{sorted(keys)[:8]}")
        mean = npz["meanshape"].astype(np.float32).reshape(-1)
        shape_dirs = npz["shapedirs"].astype(np.float32) if "shapedirs" in keys else None
        exp_dirs = npz["expdirs"].astype(np.float32) if "expdirs" in keys else None
    p = np.asarray(params, dtype=np.float32).ravel()
    shape = mean.copy()
    if shape_dirs is not None and shape_dirs.size:
        shape += shape_dirs @ p[:min(40, shape_dirs.shape[1])]
    if exp_dirs is not None and exp_dirs.size and p.size >= 50:
        shade = exp_dirs @ p[40:min(50, exp_dirs.shape[1] + 40)]
        shape = shape + shade
    return shape.reshape(-1, 3)


def pose_angles(params: np.ndarray) -> tuple[float, float, float]:
    """位姿（度）：pitch/yaw/roll；用于判断大角度侧脸（>45° 时降级使用）。"""
    p = np.asarray(params, dtype=np.float32).ravel()
    rx, ry, rz = float(p[0]) * 180.0 / np.pi, float(p[1]) * 180.0 / np.pi, float(p[2]) * 180.0 / np.pi
    return rx, ry, rz
