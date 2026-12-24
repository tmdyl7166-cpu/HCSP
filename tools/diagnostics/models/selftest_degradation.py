"""自动降级与新旧算法并存自测。

覆盖：
- TensorRT → CUDA → CPU 的候选链；
- CUDA 初始化失败时真实回退 CPU，并记录事件；
- GFPGAN 修复异常时保住已换脸结果，不抛到整帧；
- 时域融合质量不合格时回退到未融合帧；
- 关闭自适应跟踪后 key_every 真正生效；
- 设置页开关能改变时域融合默认值；
- 关闭监控后不写日志。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
import sys
sys.path.insert(0, str(ROOT))

from app.core import model_manager
from app.core.faces import TrackedDetector
from app.core.model_manager import ModelManager, RuntimeConfig, runtime_from_settings
from app.core.performance_monitor import FrameMetric, PerformanceMonitor
from app.core.realtime import LiveSwapper, TemporalFuser
from app.core.settings import settings
from app.core.swap import DetectedFace, SourceFace, SwapEngine
from app.core.performance_monitor import ProcessingMode

OUT = ROOT / "Cache" / "m1_regression" / "degradation.json"
PASS, FAIL = "PASS", "FAIL"
results: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append({"name": name, "status": PASS if ok else FAIL, "detail": detail})
    print(f"{PASS if ok else FAIL}  {name}  [{detail}]")


def _face(x=30, y=30, size=10) -> DetectedFace:
    lm = np.array([[x + size * 0.25, y + size * 0.35],
                   [x + size * 0.75, y + size * 0.35],
                   [x + size * 0.50, y + size * 0.55],
                   [x + size * 0.30, y + size * 0.75],
                   [x + size * 0.70, y + size * 0.75]], np.float32)
    return DetectedFace((x, y, size, size), lm, 0.95)


def test_provider_chain() -> None:
    m = ModelManager()
    original = m._providers
    try:
        m._providers = lambda: ["TensorrtExecutionProvider",
                                "CUDAExecutionProvider", "CPUExecutionProvider"]
        chain = m._provider_candidates()
        check("TensorRT→CUDA→CPU 候选链正确",
              chain == [["TensorrtExecutionProvider", "CUDAExecutionProvider",
                         "CPUExecutionProvider"],
                        ["CUDAExecutionProvider", "CPUExecutionProvider"],
                        ["CPUExecutionProvider"]], str(chain))
    finally:
        m._providers = original


def test_cuda_runtime_fallback() -> None:
    """把 CUDA 会话构造强制失败，确认同一进程里真实回退到 CPU。"""
    from app.core.model_manager import _ensure_ort
    ort = _ensure_ort()

    m = ModelManager(runtime=RuntimeConfig(
        providers=("CUDAExecutionProvider", "CPUExecutionProvider")))
    original_providers = m._providers
    original_session = ort.InferenceSession
    model_path = ROOT / "Models" / "insightface" / "arcface_w600k_r50.onnx"
    if not model_path.exists():
        check("CUDA 初始化失败回退 CPU", False, "缺少 arcface 模型")
        return
    calls = {"cuda": 0, "cpu": 0}

    def fake_session(path, sess_options=None, providers=None):
        if providers and providers[0] == "CUDAExecutionProvider":
            calls["cuda"] += 1
            raise RuntimeError("模拟 CUDA 初始化失败")
        calls["cpu"] += 1
        return original_session(path, sess_options=sess_options, providers=providers)

    try:
        m._providers = lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"]
        ort.InferenceSession = fake_session
        sess = m._build("arcface", model_path)
        actual = list(sess.get_providers())
        fb = m.last_provider_fallback or {}
        ok = actual == ["CPUExecutionProvider"] and calls["cuda"] == 1 and calls["cpu"] == 1
        check("CUDA 初始化失败回退 CPU", ok,
              f"cuda_calls={calls['cuda']} cpu_calls={calls['cpu']} actual={actual} "
              f"event={fb.get('reason', '')}")
        check("回退事件被记录", bool(m.provider_events), str(fb))
        del sess
    except Exception as exc:
        check("CUDA 初始化失败回退 CPU", False, f"{type(exc).__name__}: {exc}")
    finally:
        ort.InferenceSession = original_session
        m._providers = original_providers


def test_gfpgan_failure_keeps_swap() -> None:
    eng = SwapEngine()
    eng.ensure_loaded = lambda: True
    eng.detect = lambda frame, max_side=1280: [_face(20, 20, 64)]
    eng._swap_one = lambda frame, lm, source, spec, boost, color, feather, face_ratio=None: (
        frame.copy(), {"align_ms": 0.0, "swap_ms": 0.0, "blend_ms": 0.0})
    eng._restore_one = lambda frame, lm, strength=0.0: (
        _ for _ in ()).throw(RuntimeError("模拟 GFPGAN 显存不足"))
    with patch("app.core.swap.occlusion.analyze_face", return_value={"score": 0.0}):
        frame = np.zeros((100, 100, 3), np.uint8)
        out, done = eng.swap(frame, SourceFace(latent=np.zeros(512, np.float32)),
                             restore=True, mode=ProcessingMode.OFFLINE)
    info = eng.last_swap_info
    ok = (done == 1 and out.shape == frame.shape
          and info.get("restore_failed") == 1 and "模拟 GFPGAN" in info.get("restore_error", ""))
    check("GFPGAN 失败保住换脸结果", ok,
          f"done={done} restore_failed={info.get('restore_failed')} "
          f"error={info.get('restore_error', '')}")


def _fuse_case(max_delta: float, quality_gate: bool) -> tuple[np.ndarray, TemporalFuser]:
    fuser = TemporalFuser(alpha=0.10, quality_gate=quality_gate,
                          quality_max_delta=max_delta)
    face = _face(45, 45, 10)
    base = np.zeros((100, 100, 3), np.uint8)
    fuser.apply(base, [face])
    changed = base.copy()
    changed[47:57, 47:57] = 255
    out = fuser.apply(changed, [face])
    return out, fuser


def test_fusion_quality_fallback() -> None:
    out_fused, fuser = _fuse_case(40.0, True)
    check("融合正常时不平白回退", fuser.quality_fallbacks == 0,
          f"fused={fuser.fused_frames} fallbacks={fuser.quality_fallbacks}")

    out_bad, bad = _fuse_case(1.0, True)
    check("融合质量超限回退旧帧", bad.quality_fallbacks >= 1,
          f"fused={bad.fused_frames} fallbacks={bad.quality_fallbacks}")

    out_off, off = _fuse_case(1.0, False)
    check("关闭质量门禁后不强行回退", off.quality_fallbacks == 0,
          f"gate={off.quality_gate} fallbacks={off.quality_fallbacks}")


def test_key_every_fallback() -> None:
    td = TrackedDetector(lambda f: [_face()], key_every=0)
    full_calls = {"n": 0}
    fake_face = lambda: SimpleNamespace(box=(10, 10, 20, 20),
                                       landmark=_face().landmark,
                                       score=0.9, track_id=0)

    def fake_full(frame, gray):
        full_calls["n"] += 1
        td._last_full = td._frame_idx
        td._prev_gray = gray
        return [fake_face()]

    td._full = fake_full
    td._track = lambda gray: [fake_face()]
    frame = np.zeros((100, 100, 3), np.uint8)
    for _ in range(12):
        td.detect(frame)
    adaptive_full = full_calls["n"]
    td.key_every = 4
    full_calls["n"] = 0
    td._frame_idx = 0
    td._prev_gray = None
    td._last_full = -10**9
    for _ in range(12):
        td.detect(frame)
    fixed_full = full_calls["n"]
    ok = adaptive_full == 1 and fixed_full >= 3
    check("key_every 固定全图回退生效", ok,
          f"adaptive_full={adaptive_full} fixed_full={fixed_full}")


def test_temporal_setting() -> None:
    eng = SwapEngine()
    live = LiveSwapper(eng)
    original = settings.get("perf_temporal_fusion", True)
    try:
        settings.set("perf_temporal_fusion", False)
        live.set_options()
        check("关闭时域融合设置生效", live._temporal is False, f"temporal={live._temporal}")
        settings.set("perf_temporal_fusion", True)
        live.set_options()
        check("开启时域融合设置生效", live._temporal is True, f"temporal={live._temporal}")
    finally:
        settings.set("perf_temporal_fusion", original)


def test_monitor_off() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        mon = PerformanceMonitor(log_dir=Path(tmp), auto_start=False)
        mon.enabled = False
        mon.record(FrameMetric(frame_index=1, total_ms=1.0))
        path = mon.flush()
        files = list(Path(tmp).glob("*.json"))
        check("关闭监控后不写日志", path is None and not files,
              f"path={path} files={len(files)}")


def test_runtime_settings() -> None:
    original = {k: settings.get(k) for k in (
        "ort_provider", "ort_execution_mode", "ort_intra_op_threads",
        "ort_enable_mem_pattern")}
    try:
        settings.set("ort_provider", "tensorrt")
        settings.set("ort_execution_mode", "parallel")
        settings.set("ort_intra_op_threads", 4)
        settings.set("ort_enable_mem_pattern", True)
        cfg = runtime_from_settings()
        check("设置页 ORT 参数映射正确",
              cfg.providers[0] == "TensorrtExecutionProvider"
              and cfg.execution_mode == "parallel"
              and cfg.intra_op_threads == 4
              and cfg.enable_mem_pattern is True, str(cfg))
    finally:
        for k, v in original.items():
            settings.set(k, v)


def main() -> int:
    test_provider_chain()
    test_cuda_runtime_fallback()
    test_gfpgan_failure_keeps_swap()
    test_fusion_quality_fallback()
    test_key_every_fallback()
    test_temporal_setting()
    test_monitor_off()
    test_runtime_settings()
    passed = sum(1 for r in results if r["status"] == PASS)
    payload = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "status": PASS if passed == len(results) else FAIL,
               "passed": passed, "total": len(results), "tests": results}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
    print(f"\n结果：{passed}/{len(results)} 通过；输出 {OUT}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
