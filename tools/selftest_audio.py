"""音轨链路自测：ffmpeg 解析 → 探测 → 合并 → 降级 → 端到端视频。

用法：.venv\\Scripts\\python.exe -m tools.selftest_audio
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import subprocess
import sys

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.core import audio  # noqa: E402
from app.ai import assistant  # noqa: E402

CACHE = os.path.join(ROOT, "Cache", "audio_test")
SOURCE_FACE = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
SILENT_VIDEO = os.path.join(ROOT, "Cache", "demo", "target_video.mp4")

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def ffmpeg_version() -> str:
    exe = audio.ffmpeg_exe()
    if not exe:
        return ""
    p = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=20)
    return (p.stdout or "").splitlines()[0] if p.stdout else ""


def add_tone(src: str, dst: str) -> bool:
    """给无声视频加一条 440Hz 正弦音轨，模拟“有原声的素材”。"""
    cmd = [audio.ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-i", src,
           "-f", "lavfi", "-i", "sine=frequency=440:duration=30",
           "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
           "-shortest", dst]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    return p.returncode == 0 and os.path.exists(dst) and os.path.getsize(dst) > 0


def main() -> int:
    os.makedirs(CACHE, exist_ok=True)
    print("音轨链路自测")
    print("-" * 56)

    # 1. ffmpeg 解析（系统优先，其次随包依赖）
    exe = audio.ffmpeg_exe()
    check("ffmpeg 可解析", bool(exe), exe or "未找到")
    check("ffmpeg 版本可读", bool(ffmpeg_version()), ffmpeg_version())

    # 2. 探测无声素材
    silent = audio.probe(SILENT_VIDEO)
    check("无声视频判定正确", silent["video"] and not silent["audio"],
          f"video={silent['video']} audio={silent['audio']} dur={silent['duration']}")

    # 3. 构造带音轨素材并探测
    with_audio = os.path.join(CACHE, "src_with_audio.mp4")
    check("构造带音轨素材", add_tone(SILENT_VIDEO, with_audio))
    wa = audio.probe(with_audio)
    check("带音轨视频判定正确", wa["audio"] and wa["video"],
          f"audio={wa['audio']} dur={wa['duration']}")

    # 4. 合并到无声成片
    muxed = os.path.join(CACHE, "muxed.mp4")
    ok, note = audio.mux_audio(SILENT_VIDEO, with_audio, muxed)
    got = audio.probe(muxed) if ok else {}
    check("音轨合并成功", ok and got.get("audio"), note)
    check("合并后时长不短于画面", got.get("duration", 0) >= silent["duration"] - 0.5,
          f"src={silent['duration']} out={got.get('duration')}")

    # 5. 源无音轨时不误报
    ok2, note2 = audio.mux_audio(SILENT_VIDEO, SILENT_VIDEO,
                                 os.path.join(CACHE, "should_fail.mp4"))
    check("无音轨素材被拒绝", not ok2, note2)

    # 6. 无 ffmpeg 时优雅降级
    saved = audio._cache.get("exe", "")
    audio._cache["exe"] = ""
    ok3, note3 = audio.mux_audio(SILENT_VIDEO, with_audio,
                                 os.path.join(CACHE, "no_ffmpeg.mp4"))
    audio._cache["exe"] = saved
    check("无 ffmpeg 时降级不抛异常", not ok3 and "ffmpeg" in note3.lower(), note3)

    # 7. 端到端：AI 视频链路输出带音轨
    out_dir = os.path.join(CACHE, "e2e")
    res = assistant.run_video(SOURCE_FACE, with_audio, "保留原声，只做基础换脸",
                              out_dir, use_ai=False, max_frames=6)
    out = res["output"]
    oinfo = audio.probe(out)
    check("端到端输出存在", os.path.exists(out) and os.path.getsize(out) > 0,
          f"{os.path.getsize(out)} B")
    check("端到端输出带音轨", oinfo["audio"], res.get("audio") or "无说明")
    check("台账记录 audio_mux",
          any(s.get("stage") == "audio_mux" for s in res.get("stages", [])),
          [s.get("stage") for s in res.get("stages", [])])
    fps = 25.0
    cap = cv2.VideoCapture(with_audio)
    if cap.isOpened():
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
    cap.release()
    check("音画时长对齐（±1s）", abs(oinfo["duration"] - res["frames"] / max(1.0, fps)) <= 1.0,
          f"frames={res['frames']} fps={fps:.1f} dur={oinfo['duration']}")

    # 8. 无声素材端到端：应明确说明保持无声
    res2 = assistant.run_video(SOURCE_FACE, SILENT_VIDEO, "基础换脸",
                               os.path.join(CACHE, "silent"), use_ai=False, max_frames=2)
    check("无声素材不谎报音轨",
          not audio.probe(res2["output"])["audio"] and "无音轨" in (res2.get("audio") or ""),
          res2.get("audio"))

    passed = sum(1 for _, ok, _ in _results if ok)
    total = len(_results)
    print("-" * 56)
    print(f"结果：{passed}/{total} 通过")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
