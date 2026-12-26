"""实时跟踪自检：快速运动、遮挡、场景切换、TrackedDetector 接入 LiveSwapper。

用真实 YuNet 检测器 + 合成视频（不是假检测函数），记录全图/跟踪帧数、
恢复时间、身份跳变和实时链路单帧结果。输出 docs/performance/realtime_tracking.json。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402

from app.core.faces import TrackedDetector  # noqa: E402
from app.core.realtime import LiveSwapper  # noqa: E402
from app.engines import registry  # noqa: E402

OUT = ROOT / "Cache" / "m1_regression" / "realtime_tracking.json"
CACHE = ROOT / "Cache" / "selftest_realtime_tracking"
RESULT: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULT.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))


def paste(canvas: np.ndarray, face: np.ndarray, x: int, y: int) -> None:
    h, w = face.shape[:2]
    if y + h > canvas.shape[0] or x + w > canvas.shape[1]:
        return
    canvas[y:y + h, x:x + w] = face


def make_frames(face: np.ndarray) -> list[np.ndarray]:
    frames = []
    h, w = 480, 640
    for i in range(60):
        if i < 40:
            canvas = np.full((h, w, 3), (36 + i % 8, 32, 34), np.uint8)
            x, y = 90 + i * 3, 150
        else:
            # 场景切换：背景亮度、纹理、脸位置同时变化
            canvas = np.full((h, w, 3), (152, 138, 126), np.uint8)
            cv2.rectangle(canvas, (0, 300), (w, h), (90, 80, 74), -1)
            x, y = 330, 90
        paste(canvas, face, x, y)
        if 25 <= i < 35:
            # 下半脸遮挡，模拟口罩/手挡
            cv2.rectangle(canvas, (x + 15, y + 55), (x + 120, y + 130), (20, 20, 20), -1)
        frames.append(canvas)
    return frames


def main() -> int:
    CACHE.mkdir(parents=True, exist_ok=True)
    eng = registry.engine()
    if not eng.prewarm():
        print("引擎预热失败：" + (eng.status.detail or eng._last_error))
        return 2
    src = cv2.imread(str(ROOT / "assets" / "demo" / "source_face.jpg"))
    if src is None:
        print("缺少来源人脸素材")
        return 2
    face = cv2.resize(src, (150, 150), interpolation=cv2.INTER_AREA)
    frames = make_frames(face)
    for i in (0, 25, 40, 50):
        cv2.imwrite(str(CACHE / f"frame_{i:02d}.jpg"), frames[i])

    tracker = TrackedDetector(lambda f: eng.detect(f), key_every=0, max_missed=2)
    per_frame = []
    lat = []
    prev_id = None
    jumps = 0
    last_full = 0
    for i, frame in enumerate(frames):
        t0 = time.perf_counter()
        faces = tracker.detect(frame)
        dt = (time.perf_counter() - t0) * 1000
        # prewarm 后的第一次真实检测仍可能包含跟踪器首帧初始化；只计后续正式帧。
        if i > 0:
            lat.append(dt)
        largest = max(faces, key=lambda f: f.area) if faces else None
        cur_id = int(largest.track_id) if largest else None
        if (prev_id is not None and cur_id is not None and cur_id != prev_id
                and not (i == 40)):
            jumps += 1
        prev_id = cur_id
        per_frame.append({"frame": i, "faces": len(faces), "id": cur_id,
                          "full_detections": tracker.stats["full_detections"],
                          "recoveries": tracker.stats["recoveries"],
                          "ms": round(dt, 2)})

    full = tracker.stats["full_detections"]
    ratio = full / len(frames)
    p95 = float(np.percentile(lat, 95))
    check("跟踪覆盖 60 帧", tracker.stats["frames"] == 60, str(tracker.stats["frames"]))
    check("全图检测占比 ≤40%", ratio <= 0.40, f"full={full}/60={ratio:.1%}")
    check("跟踪帧存在", tracker.stats["tracked_frames"] > 0,
          str(tracker.stats["tracked_frames"]))
    check("单帧检测/跟踪 P95 <120ms", p95 < 120, f"{p95:.1f}ms")
    # 遮挡结束后 3 帧内应恢复出脸
    recover = None
    for p in per_frame[35:40]:
        if p["faces"]:
            recover = p["frame"] - 34
            break
    check("遮挡后 3 帧内恢复", recover is not None and recover <= 3, str(recover))
    # 场景切换一定会触发全图检测
    scene_full = per_frame[40]["full_detections"] > per_frame[39]["full_detections"]
    check("场景切换触发重检", scene_full, f"full {per_frame[39]['full_detections']}→{per_frame[40]['full_detections']}")
    check("身份跳变 ≤2 次", jumps <= 2, f"jumps={jumps}")

    # 接入 LiveSwapper：真实链路只跑 4 帧，确认 mode/预热/跟踪/时域融合都走通
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    source = eng.prepare_source(str(ROOT / "assets" / "demo" / "source_face.jpg"))
    live = LiveSwapper(eng)
    live.set_source(source)
    live.set_options(only_largest=True, max_side=720, temporal=True)
    live.start()
    got = 0
    deadline = time.time() + 30
    for i in range(4):
        live.submit(frames[0].copy())
        while time.time() < deadline:
            app.processEvents()
            item = live.poll()
            if item is not None:
                got += 1
                break
            time.sleep(0.03)
    live.stop()
    err = live.pop_error()
    check("实时链路 mode=realtime", live.mode.value == "realtime", live.mode.value)
    check("实时链路 4 帧全部产出", got == 4, str(got))
    check("实时链路无异常", not err, err)
    check("TrackedDetector 已接入实时链路", live._tracker.stats["frames"] > 0,
          str(live._tracker.stats["frames"]))
    check("实时模式强制关闭修复", live._restore is False, str(live._restore))

    status = "PASS" if all(x["ok"] for x in RESULT) else "FAIL"
    payload = {
        "status": status,
        "checks": RESULT,
        "tracking": {**tracker.stats, "full_ratio": round(ratio, 3),
                     "timed_frames": len(lat), "first_frame_excluded_from_latency": True,
                     "p95_ms": round(p95, 2), "identity_jumps": jumps,
                     "recover_after_occlusion": recover},
        "live": {"got": got, "frames": live._tracker.stats["frames"],
                 "fused_frames": live._fuser.fused_frames,
                 "last_ms": round(live.last_ms, 2), "error": err},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
    ok_n = sum(1 for x in RESULT if x["ok"])
    print(f"\n结果：{ok_n}/{len(RESULT)} 通过；输出 {OUT}")
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
