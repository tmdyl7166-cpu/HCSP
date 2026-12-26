"""音轨探测与合并。

优先级：随包依赖 imageio-ffmpeg 自带的静态 ffmpeg → 系统 PATH 中的 ffmpeg。
发布版必须只依赖前者，保证用户无需另装 ffmpeg，也不会误用机器上的旧版本；
源码运行且 imageio-ffmpeg 缺失时才回退到 PATH。找不到可执行文件时所有接口
返回“不可用”，由调用方降级为无声输出，不抛异常。
"""
from __future__ import annotations

import os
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
    # 先确认临时文件可读，再原子替换正式输出；失败不得破坏旧成片。
    replace_with_retry(tmp, out_path)
    return True, "ffmpeg 无损拼接"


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
    cmd = [exe, "-y", "-hide_banner", "-loglevel", "error",
           "-i", video_path, "-i", source_path,
           "-map", "0:v:0", "-map", "1:a:0",
           "-c:v", "copy", "-c:a", codec, "-ar", "48000", "-ac", "2",
           "-b:a", "192k", "-shortest", "-movflags", "+faststart", tmp]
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
    if before["duration"] and got["duration"]:
        drift = abs(got["duration"] - before["duration"])
        if drift > 0.2:
            try:
                os.remove(tmp)
            except OSError as exc:
                note_swallowed("app/core/audio.py:mux_audio.invalid_tmp", exc)
            return False, (f"输出时长与原片不一致（{got['duration']:.2f}s vs "
                           f"{before['duration']:.2f}s），未替换正式输出")
    replace_with_retry(tmp, out_path)
    return True, f"已保留原视频音轨（48kHz 立体声，{got['duration']:.2f}s）"
