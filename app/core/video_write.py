"""视频写入：优先走 ffmpeg/libx264 管道，不可用时退回 OpenCV 的 mp4v。

为什么要换编码器：``cv2.VideoWriter(..., "mp4v")`` 是 MPEG-4 Part 2，码率固定、
体积大、细粒度画质差；而分片最终由 ``core/audio.concat_videos`` 用 ``-c copy``
直接拼成成片，也就是**分片编码器决定了成片画质**。改成把 BGR 原始帧灌进随包
ffmpeg（imageio-ffmpeg 自带），由 libx264 以 CRF 18 编码，画质、体积、编码速度
三方面都更好，而拼接仍是无损 ``-c copy``。

约束与降级：
- 分片之间编码参数必须完全一致，否则 ``-c copy`` 拼接会失败 → 参数集中在本模块；
- libx264 + yuv420p 要求宽高为偶数，奇数尺寸（极少见）退回 mp4v；
- 首次使用前做一次小型探测编码，避免逐帧跑完才发现 ffmpeg 不可用；
- ffmpeg 中途失败（如磁盘写满）一律抛 ``RuntimeError`` 并删除半成品，
  绝不让截断的分片进入拼接流程。

用法与 ``cv2.VideoWriter`` 对齐::

    writer = open_writer(path, fps, (w, h))
    writer.write(frame)          # HxWx3 uint8 BGR
    writer.release()

``release()`` 之后的写入会抛异常，避免静默丢弃帧。
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
from functools import lru_cache

import numpy as np

from . import audio
from .paths import LOGS_DIR
from .error_log import note_swallowed

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# CRF 18 ≈ 视觉无损；veryfast 让 CPU 编码不成为新瓶颈
CRF = 18
PRESET = "veryfast"


def _video_params() -> tuple[int, str]:
    """F1：CRF/preset 改由设置决定（``qo_video_crf`` / ``qo_video_preset``）。

    默认值与模块常量一致，用户未改设置时命令与旧实现逐字节相同（不变量 I1）；
    设置在模块内每次取用，便于同一进程内 A/B 切换而不重启。
    """
    try:
        from .settings import qo_video_params

        return qo_video_params()
    except Exception as exc:                    # 设置读失败绝不能阻断编码
        note_swallowed('app/core/video_write.py _video_params', exc)
        return CRF, PRESET


def _log_path() -> str:
    """ffmpeg 的 stderr 写文件而不是管道（P3-13）。

    管道在长视频 + 连续报错时可能写满缓冲区导致子进程阻塞、主进程死等；
    落到 Logs 下既避免死锁，也方便用户反馈时直接取完整编码日志。
    """
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        return str(LOGS_DIR / f"ffmpeg_{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}.log")
    except OSError:
        return os.path.join(tempfile.gettempdir(), f"hcsp_ffmpeg_{os.getpid()}.log")


def available() -> bool:
    """是否有可用的 ffmpeg 可执行文件（不等于能编 x264）。"""
    return bool(audio.ffmpeg_exe())


@lru_cache(maxsize=1)
def usable() -> bool:
    """探测一次：ffmpeg 存在且能真的编出 libx264 文件。结果缓存。"""
    exe = audio.ffmpeg_exe()
    if not exe:
        return False
    tmp = os.path.join(tempfile.gettempdir(), f"hcsp_encode_probe_{os.getpid()}.mp4")
    err_path = os.path.join(tempfile.gettempdir(), f"hcsp_encode_probe_{os.getpid()}.log")
    proc = None
    try:
        proc = _popen(exe, "16x16", 5.0, tmp, err_path)
        raw = bytes(16 * 16 * 3)
        for _ in range(3):
            proc.stdin.write(raw)
        proc.stdin.close()
        proc.wait(timeout=30)
        return proc.returncode == 0 and os.path.getsize(tmp) > 0
    except Exception:
        return False
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
            _close_stderr(proc)
        for path in (tmp, err_path):
            try:
                os.remove(path)
            except OSError as exc:
                note_swallowed('app/core/video_write.py:89 usable', exc)


def _close_stderr(proc: subprocess.Popen) -> None:
    handle = getattr(proc, "_hcsp_stderr", None)
    if handle is not None:
        try:
            handle.close()
        except OSError as exc:
            note_swallowed('app/core/video_write.py:98 _close_stderr', exc)
        proc._hcsp_stderr = None


def _popen(exe: str, size: str, fps: float, path: str, err_path: str) -> subprocess.Popen:
    """启动 ffmpeg 管道；参数集中在这里，保证所有分片编码配置一致。

    stderr 指向文件而不是 ``PIPE``：避免长时间编码时管道写满导致双方互等，
    失败时由 ``_tail()`` 从文件读取最后一段原因。
    """
    crf, preset = _video_params()
    cmd = [
        exe, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", size,
        "-r", f"{max(1.0, float(fps)):.6f}", "-i", "-",
        "-an", "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", path,
    ]
    handle = open(err_path, "wb")
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                stdout=subprocess.DEVNULL,
                                stderr=handle,
                                creationflags=_CREATE_NO_WINDOW)
    except Exception:
        handle.close()
        raise
    proc._hcsp_stderr = handle          # type: ignore[attr-defined]
    proc._hcsp_stderr_path = err_path   # type: ignore[attr-defined]
    return proc
class FFmpegWriter:
    """把 BGR 帧灌进 ffmpeg 的写入器；接口是 ``cv2.VideoWriter`` 的常用子集。"""

    def __init__(self, path: str, fps: float, size: tuple[int, int]):
        self.path = str(path)
        self.fps = max(1.0, float(fps))
        self.size = (int(size[0]), int(size[1]))
        self._frames = 0
        self._closed = False
        self._err_path = _log_path()
        self.crf, self.preset = _video_params()   # 供报告/sidecar 回溯（I5、F4）
        self._proc = _popen(audio.ffmpeg_exe(), f"{self.size[0]}x{self.size[1]}",
                            self.fps, self.path, self._err_path)

    # ---- cv2.VideoWriter 兼容接口 ----
    def isOpened(self) -> bool:                 # noqa: N802 (对齐 OpenCV 命名)
        return self._proc is not None and self._proc.poll() is None

    def write(self, frame: np.ndarray) -> None:
        if self._closed:
            raise RuntimeError("视频写入器已关闭")
        data = np.ascontiguousarray(frame)
        if data.dtype != np.uint8 or data.ndim != 3 or data.shape[2] != 3:
            raise ValueError("帧必须是 HxWx3 的 uint8 BGR 图像")
        if (data.shape[1], data.shape[0]) != self.size:
            raise ValueError(f"帧尺寸 {data.shape[1]}x{data.shape[0]} 与写入器 "
                             f"{self.size[0]}x{self.size[1]} 不一致")
        try:
            self._proc.stdin.write(data.tobytes())
        except (BrokenPipeError, OSError) as exc:
            raise RuntimeError(f"ffmpeg 写入中断：{self._tail()}") from exc
        self._frames += 1
        if self._proc.poll() is not None:
            # 立刻暴露，别等 release() 才发现整段白跑
            raise RuntimeError(f"ffmpeg 提前退出：{self._tail()}")

    def release(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except OSError as exc:
            note_swallowed('app/core/video_write.py:171 FFmpegWriter.release', exc)
        rc = None
        try:
            rc = proc.wait(timeout=180)
        except subprocess.TimeoutExpired:
            proc.kill()
        _close_stderr(proc)
        tail = self._tail()
        ok = rc == 0 and os.path.exists(self.path) and os.path.getsize(self.path) > 0
        if not ok:
            # 半成品绝不能留下：否则会被当成有效分片拼进成片
            try:
                os.remove(self.path)
            except OSError as exc:
                note_swallowed('app/core/video_write.py:185 FFmpegWriter.release', exc)
            raise RuntimeError(f"视频编码失败（ffmpeg rc={rc}，已丢弃半成品）：{tail}")
        # 成功时删掉空/无用的 stderr 文件；失败时保留给用户反馈
        try:
            if os.path.getsize(self._err_path) == 0:
                os.remove(self._err_path)
        except OSError as exc:
            note_swallowed('app/core/video_write.py:192 FFmpegWriter.release', exc)

    # ---- 内部 ----
    def _tail(self, limit: int = 400) -> str:
        try:
            with open(self._err_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - limit * 4))
                data = f.read()
        except OSError:
            return ""
        return data.decode("utf-8", "replace").strip()[-limit:]

    def __del__(self):
        try:
            if not self._closed and self._proc and self._proc.poll() is None:
                self._proc.kill()
            if self._proc is not None:
                _close_stderr(self._proc)
        except Exception as exc:
            note_swallowed('app/core/video_write.py:213 FFmpegWriter.__del__', exc)


class CvWriter:
    """OpenCV mp4v 兜底写入器，接口与 ``FFmpegWriter`` 一致。"""

    def __init__(self, path: str, fps: float, size: tuple[int, int]):
        import cv2
        self.path = str(path)
        self.size = (int(size[0]), int(size[1]))
        self._w = cv2.VideoWriter(self.path, cv2.VideoWriter_fourcc(*"mp4v"),
                                  max(1.0, float(fps)), self.size)

    def isOpened(self) -> bool:                 # noqa: N802
        return bool(self._w.isOpened())

    def write(self, frame: np.ndarray) -> None:
        self._w.write(frame)

    def release(self) -> None:
        self._w.release()


def open_writer(path: str, fps: float, size: tuple[int, int]):
    """按当前环境挑编码器：条件满足用 ffmpeg/libx264，否则退回 mp4v。

    奇数宽高、fps 非法、ffmpeg 探测失败都会自动降级，调用方无需分支。
    """
    w, h = int(size[0]), int(size[1])
    fps = float(fps or 0.0)
    if w > 1 and h > 1 and w % 2 == 0 and h % 2 == 0 and fps > 0 and usable():
        try:
            writer = FFmpegWriter(path, fps, (w, h))
            if writer.isOpened():
                return writer
            writer.release()
        except Exception as exc:
            # 起不来就走兜底，不打断任务；但写一条日志，避免“画质变差”查不到原因。
            try:
                from .support import log
                log(f"ffmpeg 写入器启动失败，已改用 OpenCV/mp4v：{exc}")
            except Exception as exc:
                note_swallowed('app/core/video_write.py:255 open_writer', exc)
    writer = CvWriter(path, fps or 25.0, (w, h))
    if not writer.isOpened():
        raise RuntimeError("视频写入失败（编码器不可用）")
    return writer


def encoder_name() -> str:
    """当前会用的编码器名，用于报告与自检文案。"""
    return "ffmpeg/libx264" if usable() else "OpenCV/mp4v"