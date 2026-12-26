"""问题 7 微片返工专项自检：帧级质量图、连续微片、定向重跑、无提升停止、音轨同步。

受控素材：把 50 帧单脸短片循环成 100 帧，其中第 91-95 帧（0 基 90-94）涂黑，
模拟“只有 5% 帧不合格”；另建一份全脸 100 帧用于微片/整片耗时对比。
"""
from __future__ import annotations

import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time
from pathlib import Path

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.ai import assistant  # noqa: E402
from app.ai.planner import Plan  # noqa: E402
from app.core import audio  # noqa: E402
from app.engines import registry  # noqa: E402
from app.pipeline.ledger import Ledger  # noqa: E402

SRC_FACE = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
CLIP = os.path.join(ROOT, "Cache", "resume_test", "clip_single_face.mp4")
OUT = os.path.join(ROOT, "Cache", "micro_test")
RESULTS = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))


def build_clip(dst: str, bad_frames: tuple[int, int] = ()) -> None:
    cap = cv2.VideoCapture(CLIP)
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    if not frames:
        raise RuntimeError("测试短片为空")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    w = cv2.VideoWriter(dst, fourcc, 25.0, (frames[0].shape[1], frames[0].shape[0]))
    for i in range(100):
        f = frames[i % len(frames)].copy()
        if bad_frames and bad_frames[0] <= i < bad_frames[1]:
            f[:] = 0
        w.write(f)
    w.release()


def add_tone(src: str, dst: str, seconds: float = 4.0) -> None:
    import subprocess
    cmd = [audio.ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-i", src,
           "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
           "-c:v", "copy", "-c:a", "aac", "-shortest", dst]
    subprocess.run(cmd, check=True)


def probe(path: str) -> dict:
    return audio.probe(path)


def frame_at(path: str, idx: int):
    cap = cv2.VideoCapture(path)
    cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise RuntimeError(f"取帧失败：{path} #{idx}")
    return frame


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    clip_bad = os.path.join(OUT, "bad_5pct.mp4")
    clip_full = os.path.join(OUT, "full_100.mp4")
    clip_audio = os.path.join(OUT, "bad_5pct_audio.mp4")
    build_clip(clip_bad, (90, 95))
    build_clip(clip_full)
    add_tone(clip_bad, clip_audio)

    # 1. 帧级质量图 + 5% 不合格帧的微片区间
    run_dir = os.path.join(OUT, "run")
    t0 = time.time()
    # 本自检只验证“单次视频任务内”的帧级质量图与微片返工；黑帧是故意不可修复的，
    # 外层自动重规划会把同样的 100 帧再跑 2 轮（约 3 倍耗时），这里关闭以聚焦被测分支。
    res = assistant.run_video(SRC_FACE, clip_audio, "自然真实", run_dir, use_ai=False,
                              max_frames=100, threshold_override=0.45, quality_mode="full",
                              force_restore=False, max_replans=0)
    elapsed = time.time() - t0
    q = res["quality"]
    check("全帧质评覆盖 100 帧", q.get("frames_checked") == 100, str(q.get("frames_checked")))
    state_path = res.get("resume")
    state = json.loads(Path(state_path).read_text(encoding="utf-8"))
    fmap = state.get("frame_quality_map") or []
    check("帧级质量图 100 条", len(fmap) == 100, str(len(fmap)))
    bad = [r["frame"] for r in fmap if r["verdict"] != "pass"]
    check("只标出 5 个不合格帧", len(bad) == 5 and bad == list(range(90, 95)),
          str(bad))
    micro = state.get("micro_history") or []
    first = micro[0] if micro else {}
    start = first.get("start")
    end = first.get("end")
    window_frames = first.get("window_frames")
    check("连续帧落在 10 帧微片窗口内",
          isinstance(start, int) and isinstance(end, int)
          and start <= 90 and end >= 95
          and int(window_frames or 0) == 10,
          json.dumps(first, ensure_ascii=False))
    check("窗口覆盖 5 个不合格帧",
          int(first.get("frames") or 0) == 5
          and int(window_frames or 0) == 10,
          str(first.get("frames")))
    det = state.get("detection") or {}
    check("视频处理启用关键帧检测+跟踪",
          float(det.get("full_ratio") or 1.0) <= 0.40,
          json.dumps(det, ensure_ascii=False))
    check("单帧平均检测+跟踪 <60ms",
          float(det.get("avg_ms") or 999) < 60,
          str(det.get("avg_ms")))
    blocked = state.get("blocked_micro") or []
    check("两轮无提升后停止并建议换素材",
          bool(blocked) and "更换源素材" in str(blocked[0].get("reason")),
          json.dumps(blocked[:1], ensure_ascii=False))
    stage_names = {s.get("stage") for s in (res.get("stages") or []) if isinstance(s, dict)}
    check("微片台账阶段存在", "retry_micro" in stage_names, str(stage_names))
    check("报告写明微片与阻断", "micro" in Path(res["report"]).read_text(encoding="utf-8"),
          str(res["report"]))

    # 2. 音轨同步：输出时长与原片一致（容差 0.15s）
    out = res["output"]
    d_in, d_out = probe(clip_audio).get("duration"), probe(out).get("duration")
    check("音轨合并后时长不漂移", d_in and d_out and abs(d_in - d_out) <= 0.15,
          f"in={d_in} out={d_out}")

    # 3. 微片 vs 整片耗时：同一份 100 帧输出，只改 5 帧 vs 重跑整片
    eng = registry.engine()
    if not eng.ensure_loaded():
        check("换脸引擎可加载", False, eng.status.detail or "未就绪")
        return finish()
    face = assistant._prepare_face(eng, SRC_FACE)
    meta = assistant._video_meta(clip_full)
    plan = Plan(summary="micro-bench", steps=[], restore=False, swap_all=True,
                threshold=0.45)
    map5 = [{"frame": f, "verdict": "retry", "defect": "identity", "reason": "bench",
             "actions": ["swap", "blend"], "identity": 0.0, "sharpness": 60.0}
            for f in range(90, 95)]

    # 2.5 物理微片：只替换含坏帧的 10 帧文件，其余文件 SHA256 必须不变
    import hashlib
    import shutil
    sha_dir = os.path.join(OUT, "sha_check")
    shutil.rmtree(sha_dir, ignore_errors=True)
    os.makedirs(sha_dir, exist_ok=True)
    seg_copy = []
    for s in state.get("segments") or []:
        p = os.path.join(sha_dir, f"seg_{int(s['index']):04d}.mp4")
        shutil.copyfile(s["path"], p)
        seg_copy.append({"index": int(s["index"]), "path": p, "start": int(s["start"]),
                         "end": int(s["end"]), "frames": int(s["frames"])})
    before = {s["index"]: hashlib.sha256(Path(s["path"]).read_bytes()).hexdigest()
              for s in seg_copy}
    r_sha = assistant._rework_micro(clip_full, "", seg_copy, meta, face, {}, {}, plan,
                                    None, map5, assistant._noop, "sha bench", span=10)
    after = {s["index"]: hashlib.sha256(Path(s["path"]).read_bytes()).hexdigest()
             for s in seg_copy}
    hit = next((s["index"] for s in seg_copy if s["start"] <= 90 < s["end"]), None)
    unchanged = [i for i in before if i != hit]
    check("物理微片数量=10", len(seg_copy) == 10, str(len(seg_copy)))
    check("非问题微片 SHA256 全部不变",
          bool(unchanged) and all(before[i] == after[i] for i in unchanged),
          f"changed={[i for i in before if before[i] != after[i]]}")
    check("含问题帧的微片确实被替换", hit is not None and before.get(hit) != after.get(hit),
          f"hit={hit}")
    check("10 帧窗口返工帧数=10", r_sha["frames"] == 10, str(r_sha["frames"]))

    base = os.path.join(OUT, "base_segment.mp4")
    # 夹具：以本次端到端成片作为“已处理分片”，供微片/整片返工耗时对照
    shutil.copyfile(res["output"], base)
    seg_micro = [{"path": base + ".micro.mp4", "start": 0, "end": 100, "index": 0,
                  "frames": 100}]
    shutil.copyfile(base, seg_micro[0]["path"])
    t1 = time.time()
    r_micro = assistant._rework_micro(clip_full, "", seg_micro, meta, face, {}, {}, plan,
                                      None, map5, assistant._noop, "micro bench")
    t_micro = time.time() - t1
    seg_full = [{"path": base + ".full.mp4", "start": 0, "end": 100, "index": 0,
                 "frames": 100}]
    shutil.copyfile(base, seg_full[0]["path"])
    t2 = time.time()
    r_full = assistant._rework_segments(clip_full, seg_full, meta, face, {}, {}, plan,
                                        None, assistant._noop, "full bench")
    t_full = time.time() - t2
    check("微片返工帧数=5", r_micro["frames"] == 5, str(r_micro["frames"]))
    check("整片返工帧数=100", r_full["frames"] == 100, str(r_full["frames"]))
    check("微片耗时≤整片 50%", t_micro <= t_full * 0.5,
          f"micro={t_micro:.2f}s full={t_full:.2f}s ratio={t_micro / max(0.01, t_full):.2f}")

    # 4. 微片内选帧确实生效：第 92 帧身份应高于未换脸的基准
    frame_base = frame_at(clip_full, 92)
    frame_micro = frame_at(seg_micro[0]["path"], 92)
    qb = registry.evaluate_sequence([frame_base], SRC_FACE, threshold=0.45)
    qm = registry.evaluate_sequence([frame_micro], SRC_FACE, threshold=0.45)
    check("微片输出身份高于基准", float(qm.get("identity_best", 0)) > float(qb.get("identity_best", 0)),
          f"base={qb.get('identity_best')} micro={qm.get('identity_best')}")

    # 5. 引擎批量接口：swap_faces / blend_fusion 只处理指定帧下标
    batch = [frame_at(clip_full, i) for i in (0, 1, 2)]
    sw = registry.get("swap_faces").run(frames=batch, source_path=SRC_FACE,
                                         indices=[1], restore=False)
    check("swap_faces 批量只处理指定帧",
          len(sw.get("frames") or []) == 3 and sw.get("processed") == 1
          and sw["frames"][0] is batch[0], f"processed={sw.get('processed')}")
    bl = registry.get("blend_fusion").run(before=batch, after=sw["frames"], indices=[1])
    check("blend_fusion 批量只处理指定帧",
          len(bl.get("frames") or []) == 3 and bl.get("processed") == 1,
          f"processed={bl.get('processed')}")

    # 6. 台账 meta 承载帧图
    led = Ledger(os.path.join(OUT, "micro_ledger.json"), "video")
    led.meta["frame_quality_map"] = fmap
    led.meta["micro_segments"] = micro
    led.meta["blocked_micro"] = blocked
    led.save()
    meta_json = json.loads(Path(led.path).read_text(encoding="utf-8"))
    meta = meta_json.get("meta") or {}
    check("台账 meta 含帧图与微片",
          len(meta.get("frame_quality_map") or []) == 100
          and bool(meta.get("micro_segments")), led.path)

    print(f"\n端到端耗时 {elapsed:.2f}s；微片 {t_micro:.2f}s / 整片 {t_full:.2f}s")
    return finish()


def finish() -> int:
    ok = sum(1 for r in RESULTS if r["ok"])
    print(f"{ok}/{len(RESULTS)} 通过")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
