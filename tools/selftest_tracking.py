"""问题 5 专项自检：关键帧检测+光流跟踪、20 帧微片、按帧区间续跑。

不依赖新素材：用现有 5 人 150 帧视频测跟踪，用合成小视频测续跑截断。
所有指标都是当前机器实测值，不打印“理论值”。
"""
from __future__ import annotations

import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.ai import assistant  # noqa: E402
from app.ai.planner import Plan  # noqa: E402
from app.core.faces import TrackedDetector  # noqa: E402
from app.engines import registry  # noqa: E402

VIDEO = os.path.join(ROOT, "Cache", "demo", "target_video.mp4")
CLIP = os.path.join(ROOT, "Cache", "resume_test", "clip_single_face.mp4")
SRC = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
OUT = os.path.join(ROOT, "Cache", "tracking_test")
RESULTS = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))


def finish() -> int:
    ok = sum(1 for r in RESULTS if r["ok"])
    print(f"\n结果：{ok}/{len(RESULTS)} 通过")
    return 0 if ok == len(RESULTS) else 1


def write_clip(path: str, frames: int, size=(320, 240)) -> None:
    w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 25.0, size)
    for i in range(frames):
        img = np.full((size[1], size[0], 3), 40 + i % 20, np.uint8)
        cv2.circle(img, (160, 120), 40, (180, 160, 140), -1)
        w.write(img)
    w.release()


def build_200(path: str) -> None:
    cap = cv2.VideoCapture(CLIP)
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(f)
    cap.release()
    if not frames:
        raise RuntimeError("测试短片为空")
    w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 25.0,
                        (frames[0].shape[1], frames[0].shape[0]))
    for i in range(200):
        w.write(frames[i % len(frames)])
    w.release()


def count_frames(path: str) -> int:
    cap = cv2.VideoCapture(path)
    n = 0
    while True:
        ok, f = cap.read()
        if not ok:
            break
        n += 1
    cap.release()
    return n


def verify_200() -> None:
    """真实 200 帧：物理 20 帧微片，只有含第 150 帧的那 1 片变化，其他 9 片 180 帧不变。"""
    import hashlib
    import shutil
    clip200 = os.path.join(OUT, "clip_200.mp4")
    build_200(clip200)
    run_dir = os.path.join(OUT, "run200")
    shutil.rmtree(run_dir, ignore_errors=True)
    res = assistant.run_video(SRC, clip200, "基础换脸", run_dir, use_ai=False,
                              max_frames=200, threshold_override=0.35)
    state_path = res["resume"]
    import json
    state = json.loads(open(state_path, encoding="utf-8").read())
    check("200 帧成片帧数=200", count_frames(res["output"]) == 200,
          str(count_frames(res["output"])))
    segs = state.get("segments") or []
    check("200 帧落盘 10 个 20 帧微片",
          len(segs) == 10 and all(int(s["frames"]) == 20 for s in segs),
          str([int(s["frames"]) for s in segs]))
    eng = registry.engine()
    face = assistant._prepare_face(eng, SRC)
    meta = assistant._video_meta(clip200)
    plan = Plan(summary="200", steps=[], restore=False, swap_all=True, threshold=0.45)
    sha_dir = os.path.join(OUT, "sha200")
    shutil.rmtree(sha_dir, ignore_errors=True)
    os.makedirs(sha_dir, exist_ok=True)
    copies = []
    for s in segs:
        p = os.path.join(sha_dir, f"seg_{int(s['index']):04d}.mp4")
        shutil.copyfile(s["path"], p)
        copies.append({"index": int(s["index"]), "path": p, "start": int(s["start"]),
                       "end": int(s["end"]), "frames": int(s["frames"])})
    before = {s["index"]: hashlib.sha256(open(s["path"], "rb").read()).hexdigest()
              for s in copies}
    fmap = [{"frame": 149, "verdict": "retry", "defect": "identity", "reason": "200",
             "actions": ["swap", "blend"], "identity": 0.0, "sharpness": 60.0}]
    r = assistant._rework_micro(clip200, "", copies, meta, face, {}, {}, plan, None,
                                fmap, assistant._noop, "200 bench", span=20)
    after = {s["index"]: hashlib.sha256(open(s["path"], "rb").read()).hexdigest()
             for s in copies}
    hit = next((s["index"] for s in copies if s["start"] <= 149 < s["end"]), None)
    unchanged = [i for i in before if i != hit]
    check("第 150 帧落在 20 帧微片内",
          r["micro_segments"] and r["micro_segments"][0]["start"] <= 149
          < r["micro_segments"][0]["end"]
          and r["micro_segments"][0]["window_frames"] == 20,
          str(r.get("micro_segments")))
    check("返工窗口 20 帧", r["frames"] == 20, str(r["frames"]))
    check("其他 9 个微片/180 帧 SHA256 不变",
          len(unchanged) == 9 and all(before[i] == after[i] for i in unchanged)
          and before[hit] != after[hit],
          f"changed={[i for i in before if before[i] != after[i]]}")


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    eng = registry.engine()
    if not eng.ensure_loaded():
        check("换脸引擎可加载", False, eng.status.detail or "未就绪")
        return finish()

    # 1. 跟踪 vs 逐帧全图检测：同一段 150 帧，比较检测次数/耗时/人脸数
    cap = cv2.VideoCapture(VIDEO)
    tracker = TrackedDetector(lambda f: eng.detect(f), key_every=8)
    n = 0
    face_counts = []
    t0 = time.time()
    while n < 120:
        ok, frame = cap.read()
        if not ok:
            break
        faces = tracker.detect(frame)
        if n in (0, 20, 40, 60, 80, 100):
            face_counts.append(len(faces))
        n += 1
    cap.release()
    full = tracker.stats["full_detections"]
    ratio = full / max(1, n)
    avg = (tracker.stats["detect_ms"] + tracker.stats["track_ms"]) / max(1, n)
    full_avg = tracker.stats["detect_ms"] / max(1, full)
    check("跟踪覆盖 120 帧", n == 120, str(n))
    check("全图检测占比 ≤40%（目标减少≥60%）",
          ratio <= 0.40, f"full={full}/{n}={ratio:.1%}")
    check("单帧平均检测+跟踪 <60ms", avg < 60, f"{avg:.1f}ms")
    check("全图检测单次耗时记录", full_avg > 0, f"{full_avg:.1f}ms")
    check("抽样帧仍是 5 张脸", face_counts and all(c == 5 for c in face_counts),
          str(face_counts))

    # 2. 200 帧、第 150 帧坏：微片窗口 20 帧且一定覆盖 149
    fmap = [{"frame": i, "verdict": "pass", "defect": "", "actions": []}
            for i in range(200)]
    fmap[149] = {"frame": 149, "verdict": "retry", "defect": "identity",
                 "actions": ["swap", "blend"]}
    runs = assistant._micro_runs(fmap, segments=[{"start": 0, "end": 200}], span=20)
    check("200 帧只生成 1 个微片", len(runs) == 1, json.dumps(runs, ensure_ascii=False))
    run = runs[0] if runs else {}
    check("微片窗口=20 帧", run.get("window_frames") == 20,
          str(run.get("window_frames")))
    check("微片覆盖第 150 帧", run.get("start", 0) <= 149 < run.get("end", 0),
          f"{run.get('start')}-{run.get('end')}")
    check("微片只含 1 个不合格帧", run.get("frames") == [149], str(run.get("frames")))
    check("200 帧默认微片常量=20", assistant.MICRO_SEGMENT_FRAMES == 20,
          str(assistant.MICRO_SEGMENT_FRAMES))

    # 3. 续跑按帧区间回退：第三片只有 7/10 帧可解码，断点应为 27 而不是 20
    seg_dir = os.path.join(OUT, "segments")
    os.makedirs(seg_dir, exist_ok=True)
    segs = []
    for i, frames in enumerate((10, 10, 7)):
        p = os.path.join(seg_dir, f"seg_{i + 1:04d}.mp4")
        write_clip(p, frames)
        segs.append({"index": i + 1, "path": p, "start": i * 10, "end": i * 10 + 10,
                     "frames": 10})
    state = {"segments": [dict(s) for s in segs], "done_frames": 30}
    fixed = assistant._repair_state(state)
    check("坏片不整片丢弃，断点=27", fixed.get("done_frames") == 27,
          str(fixed.get("done_frames")))
    check("只回退 3 帧", fixed.get("repaired_frames") == 3,
          str(fixed.get("repaired_frames")))
    check("保留 3 个帧区间", fixed.get("valid_ranges") == [
        {"start": 0, "end": 10}, {"start": 10, "end": 20}, {"start": 20, "end": 27}],
        str(fixed.get("valid_ranges")))
    check("没有丢整片", fixed.get("repaired_segments") in (None, 0),
          str(fixed.get("repaired_segments")))

    (open(os.path.join(OUT, "result.json"), "w", encoding="utf-8")
     .write(json.dumps({"tracker": tracker.stats, "runs": runs, "repair": fixed,
                        "results": RESULTS}, ensure_ascii=False, indent=2)))
    if "--full200" in sys.argv:
        verify_200()
    return finish()


if __name__ == "__main__":
    raise SystemExit(main())
