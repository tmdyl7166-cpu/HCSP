"""音轨探测与合并。

优先级：随包依赖 imageio-ffmpeg 自带的静态 ffmpeg → 系统 PATH 中的 ffmpeg。
发布版必须只依赖前者，保证用户无需另装 ffmpeg，也不会误用机器上的旧版本；
源码运行且 imageio-ffmpeg 缺失时才回退到 PATH。找不到可执行文件时所有接口
返回“不可用”，由调用方降级为无声输出，不抛异常。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess

from .atomic import replace_with_retry
from .error_log import note_swallowed

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_cache: dict[str, str] = {}


def ffmpeg_exe() -> str:
    """返回可用的 ffmpeg 路径，找不到返回空字符串（结果缓存）。"""
    if "exe" in _cache:
        return _cache["exe"]
    exe = ""
    try:
        import imageio_ffmpeg  # 随包携带静态 ffmpeg，发布版的唯一正式来源
        cand = imageio_ffmpeg.get_ffmpeg_exe()
        if cand and os.path.isfile(cand):
            exe = cand
    except Exception:
        exe = ""
    if not exe:
        # 源码运行或依赖缺失时的兜底；发布包不应走到这里。
        exe = shutil.which("ffmpeg") or ""
    _cache["exe"] = exe
    return exe


def available() -> bool:
    return bool(ffmpeg_exe())


def probe(path: str) -> dict:
    """解析 ffmpeg -i 的输出，得到时长与是否含音/视频流。

    只读探测，不写文件；失败时返回 {"audio": False, "video": False, "duration": 0.0}。
    """
    info = {"audio": False, "video": False, "duration": 0.0}
    exe = ffmpeg_exe()
    if not exe or not path or not os.path.exists(path):
        return info
    try:
        # ffmpeg 用 stderr 打印素材信息；不带输出参数时读完即退出（返回码非 0 属正常）
        p = subprocess.run([exe, "-hide_banner", "-i", path],
                           capture_output=True, text=True, timeout=20,
                           creationflags=_CREATE_NO_WINDOW)
        text = (p.stderr or "") + (p.stdout or "")
    except Exception:
        return info
    info["audio"] = "Audio:" in text
    info["video"] = "Video:" in text
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("Duration:"):
            raw = line.split("Duration:")[1].split(",")[0].strip()
            try:
                h, m, s = raw.split(":")
                info["duration"] = round(int(h) * 3600 + int(m) * 60 + float(s), 3)
            except Exception as exc:
                note_swallowed('app/core/audio.py:69 probe', exc)
            break
    return info


def count_decoded_frames(path: str) -> int:
    """用 OpenCV 实际逐帧解码计数（返回真实可解码帧数，而非容器声明帧数）。"""
    if not path or not os.path.exists(path):
        return 0
    try:
        import cv2
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            cap.release()
            return 0
        n = 0
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            n += 1
        cap.release()
        return n
    except Exception as exc:
        note_swallowed("app/core/audio.py:count_decoded_frames", exc)
        return 0


def video_stream_duration(path: str) -> float:
    """用实际帧数与帧率估算精确视频时长（秒）；读不到返回 0。"""
    if not path or not os.path.exists(path):
        return 0.0
    try:
        import cv2
        cap = cv2.VideoCapture(path)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        n_meta = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        cap.release()
        if fps > 0.01 and n_meta > 0:
            return round(n_meta / fps, 6)
    except Exception:
        pass
    return 0.0


def decode_audio_pcm(path: str, sample_rate: int = 48000, channels: int = 2) -> dict:
    """把音频流解码成 PCM 并统计时长/电平，验证可真实解码播放而非仅有音轨标记。"""
    info = {"ok": False, "sample_rate": sample_rate, "channels": channels,
            "samples_per_channel": 0, "seconds": 0.0, "peak": 0.0, "rms": 0.0,
            "error": ""}
    exe = ffmpeg_exe()
    if not exe or not path or not os.path.exists(path):
        info["error"] = "ffmpeg 或文件不可用"
        return info
    cmd = [exe, "-v", "error", "-i", path, "-map", "0:a:0", "-vn",
           "-ac", str(int(channels)), "-ar", str(int(sample_rate)),
           "-f", "f32le", "pipe:1"]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=180,
                           creationflags=_CREATE_NO_WINDOW)
    except Exception as exc:
        info["error"] = f"{type(exc).__name__}: {exc}"
        return info
    if p.returncode != 0 or not p.stdout:
        info["error"] = (p.stderr or b"").decode("utf-8", errors="replace")[-200:] or "PCM 解码为空"
        return info
    try:
        import numpy as np
        pcm = np.frombuffer(p.stdout, dtype=np.float32)
        if pcm.size == 0:
            info["error"] = "PCM 样本数为 0"
            return info
        mono_frames = int(pcm.size // max(1, int(channels)))
        info.update({"ok": True, "samples_per_channel": mono_frames,
                     "seconds": round(mono_frames / float(sample_rate), 4),
                     "peak": round(float(np.max(np.abs(pcm))), 5),
                     "rms": round(float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2))), 6)})
    except Exception as exc:
        info["error"] = f"PCM 解析失败：{type(exc).__name__}: {exc}"
    return info


def parse_audio_stream(text: str) -> dict:
    """从 `ffmpeg -i` 输出解析音轨编码、采样率与声道数（纯函数，可单测）。"""
    m = re.search(r"Audio:\s*([^,\n]+?)\s*(?:\([^)]*\))?\s*,\s*(\d+)\s*Hz,\s*([^,\n]+)",
                  str(text or ""))
    if not m:
        return {"available": False, "codec": "", "sample_rate": 0, "channels": 0}
    ch_raw = m.group(3).strip().lower()
    ch_map = {"mono": 1, "stereo": 2, "2.1": 3, "quad": 4, "4.0": 4,
              "5.0": 5, "5.1": 6, "7.1": 8}
    channels = ch_map.get(ch_raw, 0)
    if not channels and ch_raw.endswith(" channels"):
        num = ch_raw.split()[0]
        if num.isdigit():
            channels = int(num)
    return {"available": True, "codec": m.group(1).strip(),
            "sample_rate": int(m.group(2)), "channels": channels}


def probe_audio_stream(path: str) -> dict:
    """读取素材音轨编码、原始采样率与声道数。"""
    exe = ffmpeg_exe()
    if not exe or not path or not os.path.exists(path):
        return {"available": False, "codec": "", "sample_rate": 0, "channels": 0}
    try:
        p = subprocess.run([exe, "-hide_banner", "-i", path],
                           capture_output=True, text=True, timeout=20,
                           creationflags=_CREATE_NO_WINDOW)
        return parse_audio_stream((p.stderr or "") + (p.stdout or ""))
    except Exception:
        return {"available": False, "codec": "", "sample_rate": 0, "channels": 0}


def concat_videos(paths: list[str], out_path: str, timeout: int = 600) -> tuple[bool, str]:
    """用 concat demuxer 把同参数的分片无损拼成一个文件（不重编码）。"""
    exe = ffmpeg_exe()
    if not exe:
        return False, "未检测到 ffmpeg"
    paths = [p for p in paths if os.path.exists(p)]
    if not paths:
        return False, "没有可拼接的分片"
    lst = out_path + ".concat.txt"
    with open(lst, "w", encoding="utf-8") as f:
        for p in paths:
            # concat 列表里单引号需转义；Windows 反斜杠统一换成正斜杠
            safe = os.path.abspath(p).replace("\\", "/").replace("'", "'\\''")
            f.write(f"file '{safe}'\n")
    tmp = out_path + ".part.mp4"
    if os.path.exists(tmp):
        os.remove(tmp)
    cmd = [exe, "-y", "-hide_banner", "-loglevel", "error",
           "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", tmp]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=_CREATE_NO_WINDOW)
    except Exception as exc:
        try:
            os.remove(tmp)
        except OSError as cleanup_exc:
            note_swallowed("app/core/audio.py:concat_videos.cleanup", cleanup_exc)
        return False, f"拼接失败：{exc}"
    finally:
        if os.path.exists(lst):
            os.remove(lst)
    if p.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
        detail = (p.stderr or "").strip().splitlines()
        if os.path.exists(tmp):
            os.remove(tmp)
        return False, "拼接失败" + (f"：{detail[-1]}" if detail else "")
    if not probe(tmp)["video"]:
        try:
            os.remove(tmp)
        except OSError as exc:
            note_swallowed("app/core/audio.py:concat_videos.invalid_tmp", exc)
        return False, "拼接后无法读出画面"
    expect_frames = sum(count_decoded_frames(p) for p in paths)
    got_frames = count_decoded_frames(tmp)
    if expect_frames > 0 and got_frames != expect_frames:
        try:
            os.remove(tmp)
        except OSError as exc:
            note_swallowed("app/core/audio.py:concat_videos.frame_mismatch", exc)
        return False, (f"拼接后实际解码帧数不一致（{got_frames} vs 期望 {expect_frames}），"
                       "未替换正式输出，交由重编码拼接兜底")
    # 先确认临时文件可读，再原子替换正式输出；失败不得破坏旧成片。
    replace_with_retry(tmp, out_path)
    return True, f"ffmpeg 无损拼接（解码帧数 {got_frames}/{expect_frames} 一致）"


def mux_audio(video_path: str, source_path: str, out_path: str,
              codec: str = "aac", timeout: int = 600) -> tuple[bool, str]:
    """把 source_path 的音轨合并到 video_path，画面直接 copy 不重编码。

    返回 (是否成功, 说明)。失败时不留下半成品文件。
    """
    exe = ffmpeg_exe()
    if not exe:
        return False, "未检测到 ffmpeg（系统 PATH 与随包依赖均不可用）"
    if not os.path.exists(video_path):
        return False, "待合并的视频不存在"
    src = probe(source_path)
    if not src["audio"]:
        return False, "原视频没有音轨"
    tmp = out_path + ".part.mp4"
    if os.path.exists(tmp):
        os.remove(tmp)
    before = probe(video_path)
    expected_frames = count_decoded_frames(video_path)
    vdur = 0.0
    if expected_frames > 0:
        try:
            import cv2
            cap = cv2.VideoCapture(video_path)
            fps_v = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            cap.release()
            if fps_v > 0.01:
                vdur = expected_frames / fps_v
        except Exception:
            vdur = 0.0
    if vdur <= 0.0:
        vdur = before["duration"] or float(src.get("duration") or 0.0)
    # 修复（006）：去掉 `-shortest`——它会在 AAC 包边界截掉尾部视频包（S-03 曾 161 帧变 157）。
    # 改用精确视频时长 `-t` 限制输出，并在替换前核对真实解码帧数完全一致。
    cmd = [exe, "-y", "-hide_banner", "-loglevel", "error",
           "-i", video_path, "-i", source_path,
           "-map", "0:v:0", "-map", "1:a:0",
           "-c:v", "copy", "-c:a", codec, "-ar", "48000", "-ac", "2",
           "-b:a", "192k", "-movflags", "+faststart"]
    if vdur > 0.0:
        cmd += ["-t", f"{vdur:.6f}"]
    cmd += [tmp]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=_CREATE_NO_WINDOW)
    except Exception as exc:
        try:
            os.remove(tmp)
        except OSError as cleanup_exc:
            note_swallowed("app/core/audio.py:mux_audio.cleanup", cleanup_exc)
        return False, f"ffmpeg 调用失败：{exc}"
    if p.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
        detail = (p.stderr or "").strip().splitlines()
        if os.path.exists(tmp):
            os.remove(tmp)
        return False, "音频合并失败" + (f"：{detail[-1]}" if detail else "")
    got = probe(tmp)
    if not got["audio"]:
        try:
            os.remove(tmp)
        except OSError as exc:
            note_swallowed("app/core/audio.py:mux_audio.invalid_tmp", exc)
        return False, "合并后仍未检测到音轨"
    if not got["video"]:
        try:
            os.remove(tmp)
        except OSError as exc:
            note_swallowed("app/core/audio.py:mux_audio.invalid_tmp", exc)
        return False, "合并后读不到画面"
    if expected_frames > 0:
        got_frames = count_decoded_frames(tmp)
        if got_frames != expected_frames:
            try:
                os.remove(tmp)
            except OSError as exc:
                note_swallowed("app/core/audio.py:mux_audio.frame_mismatch", exc)
            return False, (f"合并后实际解码帧数不一致（{got_frames} vs {expected_frames}），"
                           "已拒绝替换正式输出")
    if before["duration"] and got["duration"]:
        drift = abs(got["duration"] - before["duration"])
        if drift > max(0.2, (2.0 / 25.0)):
            try:
                os.remove(tmp)
            except OSError as exc:
                note_swallowed("app/core/audio.py:mux_audio.invalid_tmp", exc)
            return False, (f"输出时长与原片不一致（{got['duration']:.2f}s vs "
                           f"{before['duration']:.2f}s），未替换正式输出")
    pcm = decode_audio_pcm(tmp, 48000, 2)
    if not pcm.get("ok") or int(pcm.get("samples_per_channel") or 0) <= 0:
        try:
            os.remove(tmp)
        except OSError as exc:
            note_swallowed("app/core/audio.py:mux_audio.pcm_empty", exc)
        return False, f"合并后音轨 PCM 解码失败：{pcm.get('error') or '无样本'}"
    replace_with_retry(tmp, out_path)
    return (True, f"已保留原视频音轨（48kHz 立体声，{got['duration']:.2f}s，"
                  f"视频解码帧数 {expected_frames or count_decoded_frames(out_path)} 一致，"
                  f"PCM 时长 {pcm['seconds']:.2f}s）")
