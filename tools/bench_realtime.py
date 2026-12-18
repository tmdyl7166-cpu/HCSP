"""实时换脸帧率基线：同一素材下对比 max_side=480/720/1080 的真实帧率。

用法（Windows 真机，模型需就绪）：
    .venv\\Scripts\\python.exe -m tools.bench_realtime --max-side 480 --max-side 720 --max-side 1080
    .venv\\Scripts\\python.exe -m tools.bench_realtime --frames 60 --publish

输出：
    Cache/perf_baseline/realtime_fps_<stamp>.json
    --publish 时同时写 docs/performance/realtime_fps.json（进版本库的基线）

口径：
- fps_processed ：实际换脸产出帧率（产出帧数 / 采集时长），这是能力口径
- fps_submit    ：投递速率（含排队等待），不是换脸能力
- p50/p95/p99_ms：LiveSwapper 返回的单帧换脸耗时分布
- wait_p*_ms    ：submit → 取到结果的墙钟时间（含队列等待）
模型不可用或来源人脸缺失时直接退出并说明，不输出伪造帧率。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.media import imread_unicode  # noqa: E402
from app.core.paths import CACHE_DIR  # noqa: E402
from app.core.performance_monitor import ProcessingMode  # noqa: E402
from app.core.realtime import LiveSwapper  # noqa: E402
from app.core.swap import SwapEngine  # noqa: E402

CACHE_BASELINE = CACHE_DIR / "perf_baseline"
DOCS_FPS = ROOT / "docs" / "performance" / "realtime_fps.json"


def _synthetic_frame(w: int = 1280, h: int = 720) -> np.ndarray:
    """无素材时的合成帧：只测端到端管线开销，不代表真实换脸负载。"""
    frame = np.full((h, w, 3), 40, dtype=np.uint8)
    cx, cy = w // 2, h // 2
    cv2.rectangle(frame, (cx - 80, cy - 80), (cx + 80, cy + 80), (200, 180, 160), -1)
    cv2.circle(frame, (cx - 30, cy - 20), 15, (50, 60, 70), -1)
    cv2.circle(frame, (cx + 30, cy - 20), 15, (50, 60, 70), -1)
    cv2.rectangle(frame, (cx - 20, cy + 10), (cx + 20, cy + 40), (120, 80, 60), -1)
    return frame


def _load_frame() -> tuple[np.ndarray, str]:
    demo = ROOT / "assets" / "demo" / "target_group.jpg"
    frame = imread_unicode(str(demo)) if demo.is_file() else None
    if frame is not None:
        return cv2.resize(frame, (1280, 720), interpolation=cv2.INTER_AREA), str(demo)
    return _synthetic_frame(), "synthetic"


def _stats(values: list[float]) -> dict:
    if not values:
        return {"p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0,
                "max_ms": 0.0, "mean_ms": 0.0}
    arr = np.asarray(values, dtype=np.float64)
    return {
        "p50_ms": round(float(np.percentile(arr, 50)), 2),
        "p95_ms": round(float(np.percentile(arr, 95)), 2),
        "p99_ms": round(float(np.percentile(arr, 99)), 2),
        "max_ms": round(float(arr.max()), 2),
        "mean_ms": round(float(arr.mean()), 2),
    }


def bench(engine: SwapEngine, source, frame: np.ndarray, max_side: int,
          frames: int, timeout_s: float = 60.0) -> dict:
    app = QApplication.instance()
    live = LiveSwapper(engine, mode=ProcessingMode.REALTIME)
    live.set_source(source)
    live.set_options(only_largest=True, max_side=max_side, temporal=True)
    live.start()

    def run_batch(count: int):
        got, lat, waits, faces_total = 0, [], [], 0
        for _ in range(count):
            t_submit = time.perf_counter()
            live.submit(frame.copy())
            deadline = time.perf_counter() + timeout_s
            while time.perf_counter() < deadline:
                if app is not None:
                    app.processEvents()
                item = live.poll()
                if item is not None:
                    _out, faces, dt = item
                    lat.append(float(dt) * 1000.0)
                    waits.append((time.perf_counter() - t_submit) * 1000.0)
                    got += 1
                    faces_total += int(faces)
                    break
                time.sleep(0.005)
        return got, lat, waits, faces_total

    # 预热：模型加载 / ORT session / 跟踪器首帧不计入统计
    warm_got, _, _, _ = run_batch(10)
    t0 = time.perf_counter()
    got, lat, waits, faces_total = run_batch(frames)
    total_s = time.perf_counter() - t0
    live.stop()

    result = {
        "max_side": max_side,
        "frames_requested": frames,
        "frames_processed": got,
        "warmup_frames": warm_got,
        "faces_per_frame": round(faces_total / got, 2) if got else 0.0,
        "total_s": round(total_s, 3),
        "fps_processed": round(got / total_s, 3) if total_s > 0 else 0.0,
        "fps_submit": round(frames / total_s, 3) if total_s > 0 else 0.0,
        "error": live.pop_error(),
    }
    result.update(_stats(lat))
    wait = _stats(waits)
    result["wait_p50_ms"] = wait["p50_ms"]
    result["wait_p95_ms"] = wait["p95_ms"]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="实时换脸帧率基线")
    parser.add_argument("--max-side", type=int, action="append",
                        help="实时最长边，可重复指定（默认 480/720/1080）")
    parser.add_argument("--frames", type=int, default=40, help="每档采集帧数")
    parser.add_argument("--publish", action="store_true",
                        help="同时写入 docs/performance/realtime_fps.json")
    args = parser.parse_args()
    sides = args.max_side or [480, 720, 1080]

    app = QApplication.instance() or QApplication(sys.argv)
    engine = SwapEngine()
    status = engine.refresh()
    print(f"引擎：{'可用' if status.swap_ready else '不可用'} · {status.device} · {status.backend}", flush=True)
    if not status.swap_ready:
        print(f"模型不可用（{status.detail or '缺少必需模型'}），无法采集真实换脸帧率；"
              "请先运行 tools.fetch_models --all", flush=True)
        return 3

    src_path = ROOT / "assets" / "demo" / "source_face.jpg"
    source = engine.prepare_source(str(src_path)) if src_path.is_file() else None
    if source is None:
        print(f"来源人脸缺失：{src_path}，无法采集换脸帧率", flush=True)
        return 3

    frame, frame_src = _load_frame()
    print(f"测试帧：{frame.shape[1]}x{frame.shape[0]} · {frame_src}", flush=True)

    results = []
    for side in sides:
        print(f"[bench] max_side={side} …", flush=True)
        r = bench(engine, source, frame, side, args.frames)
        results.append(r)
        print(f"      产出 {r['frames_processed']}/{r['frames_requested']} 帧 · "
              f"fps={r['fps_processed']} · p50={r['p50_ms']}ms · p95={r['p95_ms']}ms", flush=True)

    report = {
        "created": datetime.now().isoformat(timespec="seconds"),
        "device": status.device,
        "backend": status.backend,
        "frame_source": frame_src,
        "frames_per_side": args.frames,
        "results": results,
    }
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    CACHE_BASELINE.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_BASELINE / f"realtime_fps_{stamp}.json"
    cache_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print(f"[bench] 已写入 {cache_path}", flush=True)
    if args.publish:
        DOCS_FPS.parent.mkdir(parents=True, exist_ok=True)
        DOCS_FPS.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
        print(f"[bench] 已发布 {DOCS_FPS}", flush=True)
    assert app is not None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
