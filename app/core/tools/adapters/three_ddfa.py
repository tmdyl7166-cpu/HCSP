"""3DDFA_V2：人脸 62 维参数回归 + BFM 顶点重建（用于遮挡/大角度姿态判定）。

官方 TDDFA_ONNX 的口径（本文件按此实现，P6 修复 D1–D5）：
- 预处理：``img = (img - 127.5) / 128``（BGR→RGB 后按此缩放，不是 ImageNet 均值方差）；
- 输出：网络原始 62 维需 ``raw * param_std + param_mean`` 还原为物理参数；
- 参数布局：``param[0:12]`` 是 3×4 位姿矩阵（``R = [:, :3]``、``offset = [:, -1]``），
  ``param[12:52]`` 是 40 维形状系数，``param[52:62]`` 是 10 维表情系数；
- 顶点：``mean + shapedirs @ alpha_shp + expdirs @ alpha_exp`` 再施加 ``R``/``offset``；
- 姿态：由 ``R`` 矩阵解算 Euler 角（yaw 为头部左右转，roll 为画面内倾斜），
  不是把 ``param[0:3]`` 当弧度。

权重与 BFM 系数均为可选下载资产；缺失或未 READY 时调用方必须回退到 2D 关键点。
"""
from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

from .. import tool_paths
from ..tool_manifest import get as get_spec
from ._runtime import model_path, session, tool_ready

_LOCK = threading.Lock()
_SESS = None
_INPUT = ""
_STATS: tuple[np.ndarray, np.ndarray] | None | bool = False   # False=未查, None=缺失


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


# ---------------------------------------------------------------- 资产定位
def _find_file(spec, token: str) -> Path | None:
    """按文件名关键字找运行期文件（``pkl_to_npz`` 类自动取 ``.npz``）。"""
    if spec is None:
        return None
    for item in spec.files:
        name = Path(item.rel).name.lower()
        if token in name:
            path = tool_paths.runtime_target(spec, item)
            if path.is_file():
                return path
    return None


def bfm_file() -> Path | None:
    """BFM 系数（安装期 ``.pkl → .npz`` 转换后的运行期文件）。"""
    return _find_file(get_spec("three_ddfa"), "bfm")


def param_stats_file() -> Path | None:
    return _find_file(get_spec("three_ddfa"), "param_mean_std")


def _stats_from(npz) -> tuple[np.ndarray, np.ndarray] | None:
    """从 npz 里取 62 维 mean/std（键名兼容 param_mean/param_std、mean/std）。"""
    vectors = {}
    for key in npz.files:
        arr = np.asarray(npz[key])
        if arr.dtype == object:
            continue
        flat = arr.ravel()
        if flat.size == 62:
            vectors[key.lower()] = flat.astype(np.float32)
    if len(vectors) < 2:
        return None

    def pick(token: str) -> np.ndarray | None:
        for key, val in vectors.items():
            if token in key:
                return val
        return None

    mean, std = pick("mean"), pick("std")
    if mean is None or std is None:
        keys = sorted(vectors)
        mean, std = vectors[keys[0]], vectors[keys[1]]
    if float(np.mean(np.abs(std))) < 1e-6:
        return None
    return mean.astype(np.float32), std.astype(np.float32)


def param_stats() -> tuple[np.ndarray, np.ndarray]:
    """62 维参数的 mean/std（缺失时抛 ToolNotReady，绝不返回“看起来能用”的假值）。"""
    global _STATS
    path = param_stats_file()
    if path is None:
        raise ToolNotReady("param_mean_std 缺失（param_mean_std_62d_120x120.npz）")
    if _STATS is not False:
        if _STATS is None:
            raise ToolNotReady("param_mean_std 内容无法解析")
        return _STATS
    with np.load(path) as npz:
        got = _stats_from(npz)
    _STATS = got
    if got is None:
        raise ToolNotReady("param_mean_std 内容无法解析")
    return got


# ---------------------------------------------------------------- 推理
def crop_face(frame: np.ndarray, box, pad: float = 0.35, size: int = 120) -> np.ndarray:
    """按人脸框裁出正方形人脸（带 ``pad`` 外扩），返回 ``size×size×3`` BGR。

    3DDFA 的 120×120 输入是“人脸外接框略微外扩”的构图；这里统一实现，
    探针/调度/验收都走同一裁剪口径，避免各自采样导致姿态不可比。
    """
    if frame is None or frame.size == 0:
        raise ValueError("空帧")
    h, w = frame.shape[:2]
    x, y, bw, bh = [float(v) for v in box[:4]]
    cx, cy = x + bw / 2.0, y + bh / 2.0
    side = max(bw, bh) * (1.0 + 2.0 * max(0.0, float(pad)))
    x0, y0 = cx - side / 2.0, cy - side / 2.0
    x1, y1 = x0 + side, y0 + side
    pad_left = max(0, int(round(-x0)))
    pad_top = max(0, int(round(-y0)))
    pad_right = max(0, int(round(x1 - w)))
    pad_bottom = max(0, int(round(y1 - h)))
    src = frame
    if pad_left or pad_top or pad_right or pad_bottom:
        src = cv2.copyMakeBorder(frame, pad_top, pad_bottom, pad_left, pad_right,
                                 cv2.BORDER_REPLICATE)
    left, top = int(round(x0)) + pad_left, int(round(y0)) + pad_top
    right, bottom = left + int(round(side)), top + int(round(side))
    crop = src[max(0, top):bottom, max(0, left):right]
    if crop.size == 0:
        raise ValueError("人脸裁剪为空")
    return cv2.resize(crop, (int(size), int(size)), interpolation=cv2.INTER_LINEAR)


def predict_params(face_bgr: np.ndarray, size: int = 120) -> np.ndarray:
    """输入人脸裁剪（BGR），返回 62 维**物理参数**（已还原 mean/std）。

    前 12 维是 3×4 位姿矩阵，``[12:52]`` 形状系数，``[52:62]`` 表情系数。
    """
    if face_bgr is None or face_bgr.size == 0:
        raise ValueError("空人脸裁剪")
    sess, name = _load()
    rgb = cv2.cvtColor(cv2.resize(face_bgr, (size, size)), cv2.COLOR_BGR2RGB)
    x = (rgb.astype(np.float32) - 127.5) / 128.0      # D1：官方口径
    x = np.transpose(x, (2, 0, 1))[None, ...]
    out = sess.run(None, {name: np.ascontiguousarray(x, dtype=np.float32)})[0]
    raw = np.asarray(out, dtype=np.float32).ravel()
    if raw.size < 62:
        raise ValueError(f"参数维度不足：{raw.size}")
    mean, std = param_stats()                          # D2：还原物理参数
    return (raw[:62] * std + mean).astype(np.float32)


# ---------------------------------------------------------------- 顶点与姿态
def _dirs_matrix(arr: np.ndarray, target: int) -> np.ndarray:
    """把 shapedirs/expdirs 规整成 ``(target, k)``（兼容 (3N,k) / (N,3,k) / (3,N,k)）。"""
    arr = np.asarray(arr, dtype=np.float32)
    if arr.ndim == 1:
        return arr.reshape(-1, 1)
    k = int(arr.shape[-1])
    if arr.ndim == 2:
        if arr.shape[0] != target and arr.shape[1] == target:
            return arr.T
        return arr
    if arr.shape[0] * arr.shape[1] == target:
        return arr.reshape(target, k)
    for order in ((1, 0, 2), (0, 2, 1), (2, 0, 1)):
        perm = arr.transpose(order)
        if perm.shape[0] * perm.shape[1] == target:
            return perm.reshape(target, k)
    raise ValueError(f"系数矩阵形状无法规整：{arr.shape}（顶点 {target}）")


def _pick_array(npz, tokens: tuple[str, ...]) -> np.ndarray | None:
    for token in tokens:
        for key in npz.files:
            if token in key.lower():
                arr = np.asarray(npz[key])
                if arr.dtype != object and arr.size:
                    return arr
    return None


def vertices(params: np.ndarray) -> np.ndarray:
    """用 BFM 系数重建三维顶点 ``(N,3)``；缺资产时抛 ToolNotReady 而不是返回假数据。"""
    path = bfm_file()
    if path is None:
        raise ToolNotReady("BFM 系数缺失（bfm_noneck_v3.npz）")
    with np.load(path) as npz:
        keys = set(npz.files)
        # 3DDFA_V2 的 BFM 系数布局：u=平均形状(3N,1)、w_shp=形状基(3N,40)、w_exp=表情基(3N,10)
        if "u" in keys:
            mean = np.asarray(npz["u"], dtype=np.float32).reshape(-1, 1)
        else:
            mean = _pick_array(npz, ("meanshape", "mean_shape", "shape_mean", "w_mean"))
        if mean is None:
            raise ToolNotReady(f"BFM 字段缺失：{sorted(keys)[:8]}")
        mean = np.asarray(mean, dtype=np.float32).reshape(-1, 3)
        shapedirs = _pick_array(npz, ("w_shp", "shapedirs", "shape_dirs"))
        expdirs = _pick_array(npz, ("w_exp", "expdirs", "exp_dirs"))
    p = np.asarray(params, dtype=np.float32).ravel()
    if p.size < 62:
        raise ValueError(f"参数维度不足：{p.size}")
    v = mean.copy()                                     # (N,3)
    target = v.reshape(-1).size
    if shapedirs is not None:
        w_shp = p[12:52]                                # D3：形状系数 12:52
        mat = _dirs_matrix(shapedirs, target)
        v = v + (mat @ w_shp[:mat.shape[1]]).reshape(-1, 3)
    if expdirs is not None:
        w_exp = p[52:62]                                # D3：表情系数 52:62
        mat = _dirs_matrix(expdirs, target)
        v = v + (mat @ w_exp[:mat.shape[1]]).reshape(-1, 3)
    pose = p[:12].reshape(3, 4)                         # 位姿矩阵 3×4
    R, offset = pose[:, :3], pose[:, 3]
    return (R @ v.T).T + offset[None, :]


def pose_angles(params: np.ndarray) -> tuple[float, float, float]:
    """姿态角（度）：``(pitch, yaw, roll)``，由 3×4 位姿矩阵解算（D5）。

    约定：yaw = 头部左右转（绕相机 Y 轴），pitch = 抬头/低头（绕 X 轴），
    roll = 画面内倾斜（绕 Z 轴）。
    """
    p = np.asarray(params, dtype=np.float32).ravel()
    if p.size < 12:
        raise ValueError(f"位姿参数不足 12 维：{p.size}")
    R = p[:12].reshape(3, 4)[:, :3].astype(np.float64)
    sy = float(np.hypot(R[0, 0], R[1, 0]))
    pitch = np.degrees(np.arctan2(R[2, 1], R[2, 2]) if sy > 1e-8
                       else np.arctan2(-R[1, 2], R[1, 1]))
    yaw = np.degrees(np.arctan2(-R[2, 0], sy))
    roll = np.degrees(np.arctan2(R[1, 0], R[0, 0]))
    return float(pitch), float(yaw), float(roll)


def selftest() -> tuple[bool, str]:
    """能力自检：用真实人脸资产跑一次语义推理（不构造全零假输入）。"""
    try:
        if not available():
            return False, "未安装或未 READY"
        frame, box = _probe_face()
        if frame is None:
            return False, "找不到真实人脸样本（assets/testset/portrait_probe.jpg）"
        crop = crop_face(frame, box, pad=0.35, size=120)
        params = predict_params(crop)
        pitch, yaw, roll = pose_angles(params)
        if not np.all(np.isfinite(params)):
            return False, "参数出现 NaN/Inf"
        if abs(yaw) > 45.0 or abs(pitch) > 45.0:
            return False, f"正脸样本姿态异常：pitch={pitch:.1f} yaw={yaw:.1f}"
        return True, (f"真实人像推理正常：62 维参数，pitch={pitch:.1f}° yaw={yaw:.1f}° "
                      f"roll={roll:.1f}°")
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _probe_face():
    """取真实人像 + 最大人脸框（探针与自检共用）。"""
    from ...faces import FaceDetector
    from ...media import imread_unicode
    from ...paths import APP_ROOT

    for rel in ("assets/testset/portrait_probe.jpg", "assets/demo/source_face.jpg"):
        path = APP_ROOT / rel
        if not path.is_file():
            continue
        frame = imread_unicode(str(path))
        if frame is None:
            continue
        try:
            boxes = FaceDetector().detect(frame)
        except Exception:
            boxes = None
        if not boxes:
            continue
        best = max(boxes, key=lambda b: float(b.w) * float(b.h))
        return frame, (best.x, best.y, best.w, best.h)
    return None, None
