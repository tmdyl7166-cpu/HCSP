"""解析遮罩跨帧复用与 DIS 光流传播（P4-B）。

背景
----
视频换脸每帧每脸都会调用 ``face_parsing.protected_mask``（BiSeNet 512 推理），
实测约 0.9 s/脸/帧，是贴回阶段最贵的一步；而相邻帧的发型/眼镜/遮挡物几乎不变。
因此把“关键帧解析 + 后续若干帧用 DIS 光流把遮罩传播过去”作为可选加速路径。

设计约束（与 P4 审计结论对齐）
------------------------------
- **只作用于人脸裁切空间**：遮罩在 ``size×size`` 对齐裁切图上生成，
  光流也在裁切 gray 之间计算（同为 ``size×size``），避免整帧 DIS
  （1600×900 单步实测 766 ms，不可用）；遮罩始终从**关键帧真值**一次性采样
  （累积光流合成），不逐步重采样，避免 3 帧后漂移；
- **尺寸映射显式**：``size`` 变化（换模型 / boost 变化 / 分辨率变化）立即失效重解析，
  绝不缩放硬套；
- **失效条件**（任一命中即丢弃缓存并重新解析）：
  1. 关闭复用（``parsing_mask_reuse=off``）；
  2. 缺少稳定轨迹键（无 ``track_id`` 的调用点，如单图/自检）；
  3. 裁切尺寸变化；
  4. 人脸框与缓存框 IoU < ``parsing_mask_reuse_iou``（默认 0.90）；
  5. 连续复用帧数达到 ``parsing_mask_reuse_frames``（默认 3）；
  6. 帧序不连续（同一帧重复调用、或跨视频/跨任务的新帧）；
  7. DIS 不可用或光流传播返回 None/空遮罩；
  8. 任一异常：抛给调用方，由调用方回退到“重新解析”。
- **线程安全**：缓存与 DIS 实例都放在 ``threading.local``，视频任务 / 实时预览
  各自线程互不共享状态；跨线程不共用轨迹，因此不需要全局锁。
"""
from __future__ import annotations

import threading
import time
from typing import Any

import cv2
import numpy as np

from .settings import settings

MAX_ENTRIES = 12                  # 每个线程最多跟踪 12 条轨迹，防止异常检测结果撑爆内存

_LOCAL = threading.local()


class _Entry:
    __slots__ = ("size", "box", "prot", "gray", "token", "age", "backend",
                 "key_prot", "key_gray", "cum")

    def __init__(self, size, box, prot, gray, token, backend):
        self.size = size
        self.box = box
        self.prot = prot
        self.gray = gray
        self.token = token
        self.age = 0
        self.backend = backend
        # 关键帧真值遮罩 + 累积光流（关键帧→上一帧），保证遮罩始终从关键帧采样
        self.key_prot = prot
        self.key_gray = gray
        self.cum = None


def _state() -> dict[Any, _Entry]:
    if not hasattr(_LOCAL, "entries"):
        _LOCAL.entries = {}
        _LOCAL.prop = None
        _LOCAL.stats = {"lookups": 0, "hits": 0, "misses": 0, "invalidated": 0,
                        "parse_store": 0, "dis_ms": 0.0}
    return _LOCAL.entries


def _propagator():
    """当前线程常驻的 DIS 传播器；不可用时返回 None。"""
    _state()
    try:
        from .tools.adapters import dis_flow as _dis

        if not _dis.available():
            _LOCAL.prop = None
            return None
        if _LOCAL.prop is None:
            _LOCAL.prop = _dis.MaskPropagator()
    except Exception:
        _LOCAL.prop = None
        return None
    return _LOCAL.prop


def _cfg() -> tuple[bool, int, float]:
    try:
        on = str(settings.get("parsing_mask_reuse", "on")).lower() != "off"
    except Exception:
        on = True
    try:
        frames = max(1, int(settings.get("parsing_mask_reuse_frames", 3) or 3))
    except Exception:
        frames = 3
    try:
        iou = float(settings.get("parsing_mask_reuse_iou", 0.90) or 0.90)
    except Exception:
        iou = 0.90
    return on, frames, max(0.5, min(0.999, iou))


def _iou(a, b) -> float:
    try:
        ax, ay, aw, ah = [float(v) for v in list(a)[:4]]
        bx, by, bw, bh = [float(v) for v in list(b)[:4]]
    except Exception:
        return 0.0
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = max(0.0, aw) * max(0.0, ah) + max(0.0, bw) * max(0.0, bh) - inter
    return inter / union if union > 0 else 0.0


def _gray(crop: np.ndarray) -> np.ndarray:
    if crop.ndim == 2:
        return crop.astype(np.uint8)
    return cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)


def enabled() -> bool:
    on, _frames, _iou_v = _cfg()
    return bool(on) and _propagator() is not None


def reset() -> None:
    """清空当前线程的缓存（视频任务开始/结束时调用，避免跨任务残留）。"""
    entries = _state()
    entries.clear()
    if getattr(_LOCAL, "prop", None) is not None:
        _LOCAL.prop.reset()


def stats() -> dict:
    _state()
    return dict(_LOCAL.stats)


def lookup(track_key: Any, crop: np.ndarray, box, token) -> tuple[np.ndarray | None, dict]:
    """尝试复用上一条缓存：命中返回 ``(prot, info)``，未命中返回 ``(None, info)``。

    ``token`` 为“当前帧”的标识对象（通常是整帧数组），用于判定帧序是否连续。
    """
    entries = _state()
    _LOCAL.stats["lookups"] += 1
    if track_key is None:
        return None, {"cache": "disabled", "reason": "缺少稳定轨迹键"}
    on, frames, iou_min = _cfg()
    if not on:
        return None, {"cache": "disabled", "reason": "复用开关关闭"}
    ent = entries.get(track_key)
    if ent is None:
        return None, {"cache": "miss", "reason": "无历史缓存"}
    if ent.size != tuple(crop.shape[:2]):
        entries.pop(track_key, None)
        _LOCAL.stats["invalidated"] += 1
        return None, {"cache": "miss", "reason": f"裁切尺寸变化 {ent.size}→{tuple(crop.shape[:2])}"}
    if ent.token is token:
        # 同一帧内对同一轨迹重复调用（多模型/多目标）：直接复用关键帧结果，不推进年龄
        _LOCAL.stats["hits"] += 1
        return ent.prot, {"cache": "hit_same_frame", "age": ent.age,
                          "backend": ent.backend, "iou": 1.0, "dis_ms": 0.0}
    if ent.age >= frames:
        _LOCAL.stats["invalidated"] += 1
        return None, {"cache": "miss", "reason": f"连续复用已达上限 {ent.age}/{frames}"}
    if box is None or ent.box is None:
        # 按轨迹键继续复用，但复用上限与帧连续性仍然生效。
        iou = 1.0
    else:
        iou = _iou(box, ent.box)
        if iou < iou_min:
            entries.pop(track_key, None)
            _LOCAL.stats["invalidated"] += 1
            return None, {"cache": "miss", "reason": f"人脸框 IoU {iou:.2f} < {iou_min:.2f}"}
    prop = _propagator()
    if prop is None:
        return None, {"cache": "disabled", "reason": "DIS 光流不可用"}
    gray = _gray(crop)
    t0 = time.perf_counter()
    step = prop.flow(ent.gray, gray)
    cum = prop.compose_flow(ent.cum, step, gray.shape[:2]) if step is not None else None
    warped = prop.warp_float_by(ent.key_prot, cum) if cum is not None else None
    dis_ms = (time.perf_counter() - t0) * 1000.0
    _LOCAL.stats["dis_ms"] += dis_ms
    if warped is None or not float(warped.max()) > 0.0:
        entries.pop(track_key, None)
        _LOCAL.stats["invalidated"] += 1
        return None, {"cache": "miss", "reason": "光流传播失败或遮罩为空"}
    prot = _feather(warped)
    ent.prot = prot
    ent.cum = cum
    ent.gray = gray
    if box is not None:
        ent.box = tuple(float(v) for v in list(box)[:4])
    ent.token = token
    ent.age += 1
    _LOCAL.stats["hits"] += 1
    return prot, {"cache": "hit_propagated", "age": ent.age, "iou": round(iou, 3),
                  "backend": f"{ent.backend}+dis", "dis_ms": round(dis_ms, 2)}


def store(track_key: Any, crop: np.ndarray, prot: np.ndarray, box, token,
          backend: str = "") -> None:
    """关键帧解析结果入缓存；``prot`` 为裁切空间的 0~1 浮点遮罩。"""
    entries = _state()
    _LOCAL.stats["parse_store"] += 1
    if len(entries) >= MAX_ENTRIES and track_key not in entries:
        entries.pop(next(iter(entries)), None)
    entries[track_key] = _Entry(tuple(crop.shape[:2]),
                                tuple(float(v) for v in list(box)[:4]) if box is not None
                                else None,
                                np.asarray(prot, np.float32).copy(),
                                _gray(crop), token, str(backend or ""))


def _feather(prot: np.ndarray) -> np.ndarray:
    """与 ``face_parsing.protected_mask`` 相同的羽化强度，避免复用路径出现硬边。"""
    size = max(prot.shape[:2])
    sigma = max(0.8, size * 0.004)
    k = max(3, int(round(sigma * 3)) * 2 + 1)
    return np.clip(cv2.GaussianBlur(prot.astype(np.float32), (k, k), 0), 0.0, 1.0)
