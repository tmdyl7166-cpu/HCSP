"""换脸/修复任务的耗时估算：给视频任务一个"画质档 → 预计耗时"的量级参考。

数据来源：本机 CPU（6 核、无独显）实测的单次推理耗时（``tools/_bench_infer_tmp`` 同法）：

| 推理 | 实测 |
|---|---|
| inswapper 128 单块 | ≈ 615 ms |
| hyperswap 256 单块 | ≈ 600 ms |
| GFPGAN 1.4 / 512 单次 | ≈ 1500 ms |

按"每张脸固定开销 + 块数 × 单块耗时 + 修复耗时"叠加，再乘帧数。
这些常数只用于**量级提示**（标注 ±40%），不是性能承诺；换机器/换后端会变。
"""
from __future__ import annotations

import math

from . import model_specs, restore_models, swap_models
from .settings import settings

# 单块推理耗时（毫秒）
TILE_MS: dict[int, float] = {64: 400.0, 128: 615.0, 256: 600.0, 512: 2400.0, 1024: 9000.0}
# 修复模型单次推理耗时（毫秒）：按 family + 尺寸
RESTORE_MS: dict[str, dict[int, float]] = {
    "gfpgan": {256: 700.0, 512: 1500.0, 1024: 6000.0},
    "codeformer": {512: 2600.0},
    "gpen": {256: 600.0, 512: 1400.0, 1024: 5200.0},
    "restoreformer": {512: 1700.0},
}
# 每张脸的固定开销：对齐、贴回、局部色彩匹配、身份校验（ArcFace 一次）
FACE_BASE_MS = 1300.0
# 每帧的检测开销（YuNet 全图或跟踪回退）
FRAME_DETECT_MS = 250.0
# 修复贴回的额外混合开销
RESTORE_OVERHEAD_MS = 400.0


def _boost_for(spec: swap_models.SwapModelSpec, mode: str = "offline") -> int:
    """与 ``swap._pixel_boost`` 保持一致；读键统一走 settings 的单一事实来源。

    自动档：实时取模型原生尺寸（不增强、保帧率），离线走
    ``swap_boost_auto`` 的设备建议（CPU 256 / 独显 512）。
    """
    selected = str(mode or "offline").lower()
    raw = settings.get_effective_boost(selected)
    if raw > 0:
        boost = raw
    elif selected == "realtime":
        boost = spec.size
    elif bool(settings.get("swap_boost_auto", True)):
        boost = max(spec.size, settings.get_recommended_boost())
    else:
        boost = spec.default_boost or spec.size
    boost = max(boost, spec.size)
    blocks = min(max(1, boost // spec.size), 4)
    return blocks * spec.size

# M31 自适应 boost：根据设备就绪状态和性能需求调整
# 如果系统负载持续高位，自动下调 boost 以保证帧率


def _tile_ms(size: int) -> float:
    if size in TILE_MS:
        return TILE_MS[size]
    return TILE_MS[256] * (size / 256.0) ** 2


def _restore_ms(spec: restore_models.RestoreModelSpec | None) -> float:
    if spec is None or not spec.supported:
        return 0.0
    table = RESTORE_MS.get(spec.family) or {}
    return table.get(spec.size, _tile_ms(spec.size) * 1.2)


def snapshot() -> dict:
    """当前生效的画质配置，供提示与报告使用。"""
    swap = model_specs.active_swap_spec()
    restore = model_specs.active_restore_spec()
    boost = _boost_for(swap) if swap else 0
    strength = float(settings.get("swap_restore_strength", 0.0) or 0.0)
    return {
        "swap": swap, "restore": restore, "boost": boost,
        "swap_text": (f"{swap.display} · 增强 {boost}px" if swap else "换脸模型未知"),
        "restore_text": (f"{restore.display}" if restore else "未安装修复模型"),
        "restore_strength": strength,
    }


def per_face_seconds(faces: int = 1, *, with_restore: bool = True) -> float:
    """单帧（含 frames 内所有脸）的估算耗时。"""
    snap = snapshot()
    swap = snap["swap"]
    restore = snap["restore"] if with_restore else None
    if swap is None or not swap.supported:
        return 0.0
    boost = snap["boost"] or swap.size
    tiles = max(1, (boost // swap.size) ** 2)
    ms = FACE_BASE_MS + tiles * _tile_ms(swap.size)
    if restore is not None:
        ms += _restore_ms(restore) + RESTORE_OVERHEAD_MS
    return ms / 1000.0


def video_estimate(frames: int, faces: int = 1, *, with_restore: bool = True) -> dict:
    """整段视频估算；faces 为"每帧需要处理的人脸数"。"""
    frames = max(0, int(frames))
    faces = max(1, int(faces))
    face_s = per_face_seconds(faces, with_restore=with_restore)
    if not frames or not face_s:
        return {"seconds": 0.0, "low": 0.0, "high": 0.0, "frames": frames, "faces": faces}
    seconds = frames * (FRAME_DETECT_MS / 1000.0 + faces * face_s)
    return {"seconds": seconds, "low": seconds * 0.7, "high": seconds * 1.5,
            "frames": frames, "faces": faces, "per_face": face_s}


def format_seconds(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{seconds:.0f} 秒"
    minutes = seconds / 60.0
    if minutes < 60:
        return f"{minutes:.1f} 分钟"
    return f"{minutes / 60.0:.1f} 小时"


def video_hint(frames: int, faces: int = 1, fps: float = 0.0,
               with_restore: bool = True, assume_all_faces: bool = False) -> str:
    """给界面用的中文提示；assume_all_faces=True 表示用户没勾人物，按画面全部人脸处理。"""
    snap = snapshot()
    if not frames:
        return "视频帧数读不出来，暂时无法估算耗时。"
    est = video_estimate(frames, faces, with_restore=with_restore)
    if not est["seconds"]:
        return "换脸模型未就绪，暂时无法估算耗时。"
    tail = "（按每帧 1 张脸估算；勾选人物后可更准）" if assume_all_faces else ""
    dur = f"{frames / fps:.0f} 秒片段" if fps and fps > 0 else f"{frames} 帧"
    return (f"预计 {format_seconds(est['low'])}–{format_seconds(est['high'])}："
            f"{dur} × {faces} 张脸 · {snap['swap_text']}"
            + (" · 含人脸修复" if with_restore and snap["restore"] else "")
            + f"；CPU 实测基线，±40%{tail}")


def image_hint(with_restore: bool = True) -> str:
    snap = snapshot()
    face_s = per_face_seconds(1, with_restore=with_restore)
    if not face_s:
        return "换脸模型未就绪，暂时无法估算耗时。"
    return (f"图片预计每张脸 {face_s:.1f} 秒 · {snap['swap_text']}"
            + (" · 含人脸修复" if with_restore and snap["restore"] else "")
            + "；CPU 实测基线，±40%")