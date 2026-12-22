"""Phase C 探针：输入质量预警 / 音轨完整性 / 资源分级（真实调用产品模块，输出证据）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
os.environ.pop("HCSP_HOME", None)

from app.core import audio, hardware, resources  # noqa: E402
from app.core.identity import assess_identity  # noqa: E402
from app.pipeline.video_task import VideoTaskState  # noqa: E402

OUT = os.path.join(ROOT, "Cache", "phaseC_probe")
os.makedirs(OUT, exist_ok=True)


def section(t: str) -> None:
    print("\n=== " + t + " ===")


def ff(args: list[str]) -> subprocess.CompletedProcess:
    exe = audio.ffmpeg_exe()
    return subprocess.run([exe, "-y", "-hide_banner", "-loglevel", "error"] + args,
                          capture_output=True, text=True, timeout=120)


def main() -> int:
    summary = {}
    section("C2 输入质量预警")
    from app.ai import assistant
    src = assistant.analyze_source(os.path.join(ROOT, "assets", "demo", "source_face.jpg"))
    print("analyze_source:", json.dumps({k: v for k, v in src.items() if k != "embedding"},
                                        ensure_ascii=False))
    vid = assistant.analyze_video(os.path.join(ROOT, "Cache", "demo", "target_video.mp4"), samples=6)
    keep = {k: vid[k] for k in ("faces", "people", "min_face", "side_ratio", "blur_ratio",
                                 "occlusion_ratio", "face_ratio", "motion_blur_type", "notes")}
    print("analyze_video:", json.dumps(keep, ensure_ascii=False))
    summary["source_suitable"] = src.get("suitable")
    summary["source_tips"] = src.get("tips")
    summary["video_notes"] = vid.get("notes")
    # 极端条件：低相似度 + 遮挡 + 小人脸 → 应给出中文原因且不判 strong
    ev = assess_identity(0.10, [0, 0, 30, 30], [[2, 8], [14, 8], [8, 14], [4, 20], [13, 20]],
                         threshold=0.45, occlusion=0.6)
    print("identity extreme:", json.dumps(ev.as_dict(), ensure_ascii=False))
    summary["identity_reasons"] = ev.reasons

    section("C3 音轨完整性与音画同步")
    silent = os.path.join(OUT, "silent.mp4")
    silent_src = os.path.join(OUT, "silent_video_only.mp4")
    p = ff(["-f", "lavfi", "-i", "color=c=blue:s=320x240:d=2:r=25",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", silent])
    if p.returncode != 0:
        print("libx264 不可用，改用 mpeg4:", p.stderr.strip()[-200:])
        p = ff(["-f", "lavfi", "-i", "color=c=blue:s=320x240:d=2:r=25",
                "-c:v", "mpeg4", "-pix_fmt", "yuv420p", "-an", silent])
    print("make silent rc=", p.returncode, "size=", os.path.getsize(silent) if os.path.exists(silent) else 0)
    p2 = ff(["-f", "lavfi", "-i", "sine=frequency=440:duration=2",
             "-c:a", "aac", "-b:a", "128k", os.path.join(OUT, "tone.m4a")])
    print("make tone rc=", p2.returncode)
    wav = os.path.join(OUT, "tone.wav")
    ff(["-f", "lavfi", "-i", "sine=frequency=440:duration=2", wav])
    with_audio = os.path.join(OUT, "with_audio.mp4")
    ff(["-i", silent, "-i", wav, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
        "-c:a", "aac", "-shortest", with_audio])
    probe_silent = audio.probe(silent)
    probe_with = audio.probe(with_audio)
    print("probe silent:", probe_silent)
    print("probe with_audio:", probe_with)
    # 合并：把 wav 的音轨合并到无声成片（与 _mux_audio_stage 同一路径：in-place）
    work = os.path.join(OUT, "mux_target.mp4")
    if os.path.exists(work):
        os.remove(work)
    with open(silent, "rb") as f1, open(work, "wb") as f2:
        f2.write(f1.read())
    merged, note = audio.mux_audio(work, wav, work)
    print("mux_audio:", merged, note)
    probe_merged = audio.probe(work)
    print("probe merged:", probe_merged)
    ok_av, msg_av, info_av = VideoTaskState.validate_audio_video(work, 2.0, audio_seconds=2.0)
    print("validate_audio_video(ok case):", ok_av, msg_av, json.dumps(info_av, ensure_ascii=False))
    ok_out, msg_out, info_out = VideoTaskState.validate_output(work, expect_frames=50, fps=25.0,
                                                                audio_seconds=2.0)
    print("validate_output(ok case):", ok_out, msg_out, json.dumps(info_out, ensure_ascii=False))
    ok_bad, msg_bad, info_bad = VideoTaskState.validate_audio_video(work, 2.0, audio_seconds=6.0)
    print("validate_audio_video(mismatch case):", ok_bad, msg_bad)
    ok_none, msg_none, info_none = VideoTaskState.validate_audio_video(silent, 2.0)
    print("validate_audio_video(no audio):", ok_none, msg_none)
    # 多音轨：mux_audio 只取源第 1 条音轨
    summary["audio"] = {
        "silent_probe": probe_silent, "with_audio_probe": probe_with,
        "mux_merged": merged, "mux_note": note, "merged_probe": probe_merged,
        "validate_ok": ok_av, "validate_output_ok": ok_out,
        "mismatch_detected": (not ok_bad), "mismatch_msg": msg_bad,
        "no_audio_branch": msg_none,
    }

    section("C5 资源分级")
    prof = hardware.detect()
    print("hardware tier:", prof.tier, prof.tier_label, "|", prof.summary)
    print("available_mb:", resources.available_mb(), "free_disk_mb:", resources.free_disk_mb(OUT))
    print("capacity(1200):", resources.check_capacity(1200))
    gpu_info = resources.gpu_info()
    print("gpu_info:", {k: gpu_info.get(k) for k in ("available", "name", "free_mb", "total_mb")})

    section("汇总")
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())