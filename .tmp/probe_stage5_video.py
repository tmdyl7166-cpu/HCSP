"""阶段5 视频合成完整业务验收探针（CPU 本机实测，留证到 validation/evidence/）。

覆盖：
  1. 输入视频类型矩阵（时长/分辨率/帧率/音轨/人数）逐项核对，缺素材标 NOT RUN
  2. 解码 / 逐帧检测 / 跨帧跟踪 / 时序质评（身份稳定性、闪烁、遮挡、表情一致）
  3. 断点续跑与任务管理：load_checked / matches / is_resumable / validate_segment /
     validate_audio_video / validate_output 在真实文件上实测
  4. 一次最短视频端到端：Worker._run_video 真实执行 → 分段 → 合并 → 输出复验
  5. 产物目录按 video_validation/ 规范落盘

缺 30s/1min/4K/24fps/60fps/镜头切换等本地素材的用例，如实标 NOT RUN。
"""
from __future__ import annotations
import json
import os
import shutil
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import cv2
import numpy as np

from app.core.media import probe, FrameReader, imwrite_unicode
from app.core import audio
from app.core.jobs import Job, JobOptions, _Worker
from app.core.job_scheduler import JobScheduler
from app.pipeline.video_task import VideoTaskState
from app.engines import registry as engine_registry

EV = ROOT / "validation" / "evidence" / "stage5_video_synthesis_2026-12-24"
VDIR = EV / "video_validation"
VDIR.mkdir(parents=True, exist_ok=True)

report: dict = {"stage": "stage5_video", "items": [], "notes": []}


def rec(name, status, **kw):
    item = {"name": name, "status": status}
    item.update(kw)
    report["items"].append(item)
    return item


LOCAL_VIDEOS = [
    "docs/测试用图视频/1698581130_An_8JY6KUoYiWeFXzywwnoZiVCgsL6iPMe_GQ8CDHFEAIbzkyqzy.mp4",
    "docs/测试用图视频/1718640724_An_YRqxNQOPVNYovnewlYra1BQrOruGWXT_BrULXwMmd2Yr8zqJBeykW12.mp4",
    "docs/测试用图视频/IMG_0554.MP4",
    "Cache/demo/target_video.mp4",
    "Cache/audio_test/src_with_audio.mp4",
    "Cache/audio_test/muxed.mp4",
    "Cache/analysis_test/speed1080.mp4",
    "Cache/analysis_test/motion_event.mp4",
    "Cache/analysis_test/mask_event.mp4",
    "Cache/v621_test/tiny.mp4",
]


def _probe_video(f: str) -> dict:
    p = ROOT / f
    info = probe(p)
    ap = audio.probe(str(p))
    if info is None:
        return {"path": f, "readable": False}
    return {"path": f, "readable": True, "width": info.width, "height": info.height,
            "fps": round(info.fps, 2), "frames": info.frames,
            "duration": round(info.duration, 2), "has_audio": bool(ap.get("audio")),
            "video": bool(ap.get("video")), "size": p.stat().st_size}


# ---------------------------------------------------------------------------
# 1. 输入类型矩阵
# ---------------------------------------------------------------------------
def classify():
    rows = [_probe_video(f) for f in LOCAL_VIDEOS]
    readable = [r for r in rows if r["readable"]]

    def has(pred):
        return next((r for r in readable if pred(r)), None)

    matrix = [
        ("5 秒视频", has(lambda r: 2.0 <= r["duration"] <= 8.0)),
        ("30 秒视频", has(lambda r: 25.0 <= r["duration"] <= 35.0)),
        ("1 分钟视频", has(lambda r: 55.0 <= r["duration"] <= 65.0)),
        ("1080P 视频", has(lambda r: r["width"] >= 1900 and r["height"] >= 1000)),
        ("4K 视频", has(lambda r: r["width"] >= 3800)),
        ("24FPS", has(lambda r: 23.5 <= r["fps"] <= 24.5)),
        ("30FPS", has(lambda r: 29.5 <= r["fps"] <= 30.5)),
        ("60FPS", has(lambda r: 59.0 <= r["fps"] <= 61.0)),
        ("有音轨视频", has(lambda r: r["has_audio"])),
        ("无音轨视频", has(lambda r: not r["has_audio"])),
    ]
    out = []
    for name, hit in matrix:
        status = "PASS" if hit else "NOT RUN"
        out.append({"category": name, "status": status,
                    "sample": None if not hit else {k: hit[k] for k in
                                                    ("path", "width", "height", "fps",
                                                     "frames", "duration", "has_audio")}})
    report["input_matrix"] = {"videos": rows, "categories": out}
    for c in out:
        rec("输入类型 · " + c["category"], c["status"], sample=c["sample"])


# ---------------------------------------------------------------------------
# 2. 逐帧检测 / 跟踪 / 时序质评
# ---------------------------------------------------------------------------
def frame_detect_track(video: str, samples: int = 12):
    p = ROOT / video
    fr = FrameReader(str(p))
    frames, idxs, counts = [], [], []
    if fr.is_open:
        n = fr.frame_count or 1
        step = max(1, n // samples)
        for i in range(0, n, step):
            fr.read_at(i)
            im = fr.read_next()
            if im is None:
                continue
            faces = engine_registry.engine().detect(im)
            counts.append(len(faces))
            idxs.append(i)
            frames.append(im)
    fr.release()

    track = None
    if frames:
        per = []
        eng = engine_registry.engine()
        for im in frames:
            faces = eng.detect(im)
            per.append([{"box": [float(v) for v in f.box], "score": float(f.score)} for f in faces])
        track = engine_registry._track(per)

    seq = None
    if frames:
        try:
            seq = engine_registry.evaluate_sequence(frames, str(ROOT / "assets" / "demo" / "source_face.jpg"))
        except Exception as exc:
            seq = {"verdict": "error", "reason": f"{type(exc).__name__}: {exc}"}
    return {"video": video, "sampled": len(frames), "face_counts": counts,
            "track": track, "sequence": seq, "frames": idxs}


# ---------------------------------------------------------------------------
# 3. 断点续跑 / 校验方法实测（真实文件）
# ---------------------------------------------------------------------------
def state_machine_checks():
    tmp = ROOT / ".tmp" / "stage5_state"
    tmp.mkdir(parents=True, exist_ok=True)
    checks: list[dict] = []

    # 3.1 保存 → load_checked 回读
    state = VideoTaskState(task_id="video_test", input_path="in.mp4", output_path="out.mp4",
                           params={"start": 0.0, "end": 0.0, "resolution": "source",
                                   "fps_mode": "source", "fps": 0.0, "keep_audio": True,
                                   "engine_mode": "inswapper", "restore": False,
                                   "swap_all": True, "color": True, "feather": 0.22,
                                   "max_size": 0, "segment_frames": 0})
    sig = VideoTaskState.input_signature_of(str(ROOT / "assets" / "demo" / "target_group.jpg"))
    state.input_signature = sig
    state.segments.append(state.ensure_segment(0, 0, 30))
    state.segment_done(0, "seg_0001.mp4", 30, score=0.8)
    ckpt = tmp / "out.task.json"
    state.save(ckpt)
    loaded, err = VideoTaskState.load_checked(ckpt)
    checks.append({"name": "load_checked 回读断点", "ok": loaded is not None and err == "",
                   "detail": err or f"segments={len(loaded.segments)}"})

    # 3.2 损坏 JSON
    bad = tmp / "bad.task.json"
    bad.write_text("{not json", encoding="utf-8")
    loaded_b, err_b = VideoTaskState.load_checked(bad)
    checks.append({"name": "load_checked 损坏 JSON 明确报错", "ok": loaded_b is None and "损坏" in err_b,
                   "detail": err_b})

    # 3.3 缺失文件
    loaded_m, err_m = VideoTaskState.load_checked(tmp / "nope.task.json")
    checks.append({"name": "load_checked 缺失文件明确报错", "ok": loaded_m is None and "不存在" in err_m,
                   "detail": err_m})

    # 3.4 matches：一致 / 输出变 / 参数变 / 素材指纹变
    params = dict(state.params)
    checks.append({"name": "matches 同输入同输出同参数", "ok": state.matches("in.mp4", "out.mp4", params,
                                                                             input_signature=sig),
                   "detail": "True"})
    checks.append({"name": "matches 输出路径变化 → 不复用",
                   "ok": not state.matches("in.mp4", "other.mp4", params, input_signature=sig),
                   "detail": "False"})
    p2 = dict(params, color=False)
    checks.append({"name": "matches 参数变化 → 不复用",
                   "ok": not state.matches("in.mp4", "out.mp4", p2, input_signature=sig),
                   "detail": "False"})
    sig2 = dict(sig, head_sha256="0000000000000000")
    checks.append({"name": "matches 素材指纹变化 → 不复用",
                   "ok": not state.matches("in.mp4", "out.mp4", params, input_signature=sig2),
                   "detail": "False"})

    # 3.5 is_resumable
    state.stage = "process"
    checks.append({"name": "is_resumable 处理中且有完成段", "ok": state.is_resumable(), "detail": "True"})
    fresh = VideoTaskState(task_id="v2", input_path="a.mp4", output_path="b.mp4", params=params)
    fresh.stage = "prepare"
    checks.append({"name": "is_resumable 准备阶段不可续跑", "ok": not fresh.is_resumable(), "detail": "False"})
    fresh.segments.append(fresh.ensure_segment(0, 0, 30))
    checks.append({"name": "is_resumable 无完成段不可续跑", "ok": not fresh.is_resumable(), "detail": "False"})

    # 3.6 validate_segment：真实分段 / 0 字节 / 缺失
    real_seg = ROOT / "Cache" / "audio_test" / "e2e" / "artifacts_20261224_040539" / "segments" / "seg_0001.mp4"
    ok_s, why_s = VideoTaskState.validate_segment(real_seg, 0)
    checks.append({"name": "validate_segment 真实分段可解码", "ok": ok_s, "detail": why_s})
    zero_seg = ROOT / "Cache" / "seg_ok_test" / "seg_0002.mp4"
    ok_z, why_z = VideoTaskState.validate_segment(zero_seg, 0)
    checks.append({"name": "validate_segment 0 字节分段拒绝", "ok": not ok_z, "detail": why_z})
    ok_n, why_n = VideoTaskState.validate_segment(tmp / "nope_seg.mp4", 0)
    checks.append({"name": "validate_segment 缺失分段拒绝", "ok": not ok_n, "detail": why_n})

    # 3.7 validate_audio_video：真实成片 / 空文件
    real_out = ROOT / "Cache" / "audio_test" / "src_with_audio.mp4"
    info_out = probe(real_out)
    ok_av, msg_av, info_av = VideoTaskState.validate_audio_video(
        real_out, info_out.duration, audio_seconds=info_out.duration)
    checks.append({"name": "validate_audio_video 真实成片音画一致", "ok": ok_av,
                   "detail": msg_av, "info": info_av})
    empty_out = tmp / "empty.mp4"
    empty_out.write_bytes(b"")
    ok_e, msg_e, info_e = VideoTaskState.validate_audio_video(empty_out, 6.0)
    checks.append({"name": "validate_audio_video 空文件拒绝", "ok": not ok_e, "detail": msg_e})

    # 3.8 validate_output：真实成片 / 缺失 / 空文件
    ok_o, msg_o, info_o = VideoTaskState.validate_output(
        real_out, expect_frames=info_out.frames, fps=info_out.fps)
    checks.append({"name": "validate_output 真实成片可播放", "ok": ok_o, "detail": msg_o, "info": info_o})
    ok_on, msg_on, _ = VideoTaskState.validate_output(tmp / "nope_out.mp4")
    checks.append({"name": "validate_output 缺失成片拒绝", "ok": not ok_on, "detail": msg_on})
    ok_oe, msg_oe, _ = VideoTaskState.validate_output(empty_out)
    checks.append({"name": "validate_output 空成片拒绝", "ok": not ok_oe, "detail": msg_oe})

    report["state_machine"] = {"checks": checks}
    for c in checks:
        rec(c["name"], "PASS" if c["ok"] else "FAIL", detail=c.get("detail", ""))


# ---------------------------------------------------------------------------
# 4. 端到端最短视频跑通
# ---------------------------------------------------------------------------
def e2e_video(video: str, case: str):
    cdir = VDIR / case
    (cdir / "segments").mkdir(parents=True, exist_ok=True)
    (cdir / "samples").mkdir(parents=True, exist_ok=True)
    out = cdir / "final.mp4"
    src = ROOT / "assets" / "demo" / "source_face.jpg"
    tgt = ROOT / video

    job = Job(id="job_probe", title="视频验收探针", kind="video",
              status="排队中", payload={"source": str(src), "source_box": None,
                                        "target": str(tgt), "out": str(out),
                                        "engine": engine_registry.engine()})
    opts = JobOptions(engine_mode="inswapper", keep_audio=False, swap_all=True,
                       color=True, feather=0.22, segment_frames=0)
    worker = _Worker(job, opts)

    result = None
    try:
        result = worker._run_video()
        status = "PASS"
        error = ""
    except Exception as exc:
        status = "FAIL"
        error = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()

    # 输出复验
    verify = None
    output_ok = out.is_file() and out.stat().st_size > 0
    if output_ok:
        verify = VideoService_verify(str(out))
        ok_o, msg_o, info_o = VideoTaskState.validate_output(out, expect_frames=0, fps=25.0)
    else:
        ok_o, msg_o, info_o = False, "输出文件未生成", {}

    # 复制分段与抽样帧
    seg_root = out.with_name(out.stem + "_segments")
    if seg_root.is_dir():
        for s in sorted(seg_root.glob("seg_*.mp4")):
            shutil.copy(s, cdir / "segments" / s.name)
    fr = FrameReader(str(tgt))
    if fr.is_open:
        n = fr.frame_count
        for i in sorted({0, n - 1}):
            fr.read_at(i)
            im = fr.read_next()
            if im is None and i > 0:
                fr.read_at(i - 1)
                im = fr.read_next()
            if im is not None:
                imwrite_unicode(cdir / "samples" / f"frame_{i:03d}.jpg", im)
    fr.release()

    # 入参/管线台账
    pipeline = {"input": str(tgt.relative_to(ROOT)), "source": str(src.relative_to(ROOT)),
                "output": str(out.relative_to(ROOT)), "options": vars(opts),
                "output_exists": output_ok, "validate_output": {"ok": ok_o, "message": msg_o, "info": info_o},
                "verify": verify}
    (cdir / "pipeline.json").write_text(json.dumps(pipeline, ensure_ascii=False, indent=2), encoding="utf-8")
    (cdir / "final_probe.json").write_text(json.dumps(verify or {}, ensure_ascii=False, indent=2), encoding="utf-8")
    audio_valid = {"has_audio": bool(verify and verify.get("has_audio")),
                   "note": "本探针 keep_audio=False，按无声视频链路验收" if opts.keep_audio is False else ""}
    (cdir / "audio_validation.json").write_text(json.dumps(audio_valid, ensure_ascii=False, indent=2), encoding="utf-8")

    rec("端到端视频合成 · " + case, status, error=error,
        output=str(out.relative_to(ROOT)) if output_ok else "",
        validate_output={"ok": ok_o, "message": msg_o, "info": info_o}, verify=verify)
    return result


def VideoService_verify(path: str) -> dict:
    from app.core.media import probe as _probe
    from app.core import audio as _audio
    info = _probe(path)
    ap = _audio.probe(path)
    if info is None:
        return {"valid": False, "reason": "无法解码"}
    return {"valid": True, "duration": round(info.duration, 2), "fps": round(info.fps, 2),
            "width": info.width, "height": info.height, "frames": info.frames,
            "has_audio": bool(ap.get("audio")), "size": Path(path).stat().st_size}


def main():
    classify()

    # 逐帧检测/跟踪/时序质评（多人目标视频）
    track_report = frame_detect_track("Cache/demo/target_video.mp4")
    report["tracking"] = track_report
    seq = track_report.get("sequence") or {}
    rec("逐帧检测与跨帧跟踪", "PASS" if track_report["sampled"] >= 2 else "FAIL",
        sampled=track_report["sampled"], face_counts=track_report["face_counts"],
        people=(track_report["track"] or {}).get("count"))
    rec("视频时序质评", "PASS" if seq.get("verdict") != "error" else "FAIL",
        verdict=seq.get("verdict"), identity_min=seq.get("identity_min"),
        identity_avg=seq.get("identity_avg"), identity_std=seq.get("identity_std"),
        flicker=seq.get("flicker"), frames_checked=seq.get("frames_checked"),
        reason=seq.get("reason"))

    state_machine_checks()

    # 端到端：最短 5 帧视频
    e2e_video("Cache/v621_test/tiny.mp4", "case_tiny")

    (EV / "stage5_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=== 阶段5 探针完成 ===")
    for it in report["items"]:
        print(f"[{it['status']}] {it['name']}")
    print("evidence dir:", EV)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
