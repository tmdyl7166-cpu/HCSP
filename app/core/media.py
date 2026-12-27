"""媒体探测、缩略图与帧读取（全部本地处理，无网络依赖）。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from .error_log import note_swallowed

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".wmv", ".flv", ".m4v", ".mpg", ".mpeg", ".webm"}


def imread_unicode(path: str | Path, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """cv2.imread 不支持中文路径，这里统一用 imdecode。"""
    try:
        buf = np.fromfile(str(path), dtype=np.uint8)
        if buf.size == 0:
            return None
        return cv2.imdecode(buf, flags)
    except Exception:
        return None


class MediaWriteError(RuntimeError):
    """图片写入/校验失败；``reason`` 为可识别的错误类型。"""

    def __init__(self, message: str, reason: str = "write_failed"):
        super().__init__(message)
        self.reason = reason


def imwrite_unicode(path: str | Path, image: np.ndarray, quality: int | None = None) -> bool:
    """统一的中文路径图片写入（不校验写后文件，需要严格校验用 write_image_verified）。"""
    try:
        p = Path(path)
        if p.parent and not p.parent.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
        ext = p.suffix or ".jpg"
        if image is None or getattr(image, "size", 0) == 0:
            return False
        params = [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)] if quality else []
        ok, buf = cv2.imencode(ext, image, params)
        if not ok:
            return False
        buf.tofile(str(p))
        return True
    except Exception:
        return False


def write_image_verified(path: str | Path, image: np.ndarray,
                         quality: int | None = None) -> Path:
    """写入图片并做真实校验：目录创建 → 编码 → 落盘 → 大小>0 → 重新解码。

    任何一步失败都抛出 :class:`MediaWriteError`（含明确 reason），
    不把 ``cv2.imencode`` 成功当作文件写入成功。兼容 Windows 中文路径。
    """
    p = Path(path)
    if image is None or getattr(image, "size", 0) == 0:
        raise MediaWriteError(f"没有可写入的图片数据：{p}", "empty_image")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise MediaWriteError(f"无法创建输出目录 {p.parent}：{exc}", "permission") from exc
    ext = p.suffix or ".jpg"
    params = [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)] if quality and ext.lower() in (
        ".jpg", ".jpeg") else []
    try:
        ok, buf = cv2.imencode(ext, image, params)
    except Exception as exc:
        raise MediaWriteError(f"图片编码失败（{ext}）：{exc}", "encode_failed") from exc
    if not ok or buf is None or buf.size == 0:
        raise MediaWriteError(f"图片编码失败（{ext}）：编码结果为空", "encode_failed")
    try:
        buf.tofile(str(p))
    except PermissionError as exc:
        raise MediaWriteError(f"输出目录无写权限：{p.parent}（{exc}）", "permission") from exc
    except OSError as exc:
        raise MediaWriteError(f"图片写入磁盘失败：{p}（{exc}）", "write_failed") from exc
    try:
        if not p.is_file():
            raise MediaWriteError(f"写入后文件不存在：{p}", "missing")
        size = p.stat().st_size
    except MediaWriteError:
        raise
    except OSError as exc:
        raise MediaWriteError(f"写入后无法检查文件：{p}（{exc}）", "permission") from exc
    if size <= 0:
        raise MediaWriteError(f"写入后文件为空（0 字节）：{p}", "empty")
    decoded = imread_unicode(p, cv2.IMREAD_UNCHANGED)
    if decoded is None or getattr(decoded, "size", 0) == 0:
        raise MediaWriteError(f"写入后重新解码失败，文件已损坏：{p}", "decode_failed")
    return p


def verify_image_file(path: str | Path) -> tuple[bool, str, str]:
    """校验一个已存在的图片文件；返回 (是否可用, 中文原因, 错误类型)。

    错误类型：``ok / missing / empty / permission / format``。
    """
    p = Path(path)
    try:
        if not p.exists():
            return False, f"路径不存在：{p}", "missing"
        if p.is_dir():
            return False, f"路径是目录而不是图片：{p}", "format"
        if not os.access(str(p), os.R_OK):
            return False, f"权限错误：无法读取 {p}", "permission"
        size = p.stat().st_size
    except PermissionError as exc:
        return False, f"权限错误：无法访问 {p}（{exc}）", "permission"
    except OSError as exc:
        return False, f"无法访问文件 {p}：{exc}", "permission"
    if size <= 0:
        return False, f"文件为空（0 字节）：{p}", "empty"
    try:
        img = imread_unicode(p, cv2.IMREAD_UNCHANGED)
    except Exception as exc:
        return False, f"图片解码异常：{exc}", "format"
    if img is None or getattr(img, "size", 0) == 0:
        return False, f"图片无法解码（格式错误或文件损坏）：{p}", "format"
    return True, f"{img.shape[1]}×{img.shape[0]}", "ok"


def validate_output_file(path: str | Path, kind: str = "auto",
                         min_width: int = 0, min_height: int = 0,
                         min_frames: int = 0) -> dict:
    """统一输出文件有效性断言（供质量门禁与交付链路共用）。

    校验：文件存在 → 可读 → 非空 → 可重新解码/打开 → 格式可识别 → 尺寸/帧数达标。
    返回结构：``{kind, passed, exists, readable, format_ok, dimensions_ok,
    size_ok, size_bytes, width, height, frames, reasons}``。任何一项失败都给出
    中文原因，不把“文件已写出”当作有效成品。

    ``kind``: ``auto / image / video``；``min_width/min_height`` 为图片最小边长，
    ``min_frames`` 为视频最小帧数。
    """
    p = Path(path)
    result: dict = {
        "kind": "unknown", "passed": False, "exists": False, "readable": False,
        "format_ok": False, "dimensions_ok": False, "size_ok": False,
        "size_bytes": 0, "width": 0, "height": 0, "frames": 0, "reasons": [],
    }

    def _fail(msg: str) -> dict:
        result["reasons"].append(msg)
        return result

    if not p.exists():
        return _fail(f"输出文件不存在：{p}")
    result["exists"] = True
    if p.is_dir():
        return _fail(f"输出路径是目录而不是文件：{p}")
    try:
        if not os.access(str(p), os.R_OK):
            return _fail(f"权限错误：无法读取 {p}")
        result["size_bytes"] = p.stat().st_size
    except OSError as exc:
        return _fail(f"无法访问文件 {p}：{exc}")
    if result["size_bytes"] <= 0:
        return _fail("输出文件为空（0 字节）")
    result["size_ok"] = True

    if kind == "auto":
        kind = "video" if is_video(p) else ("image" if is_image(p) else "unknown")
    result["kind"] = kind

    if kind == "image":
        ok, dims, code = verify_image_file(p)
        if not ok:
            return _fail(f"图片无法重读：{dims}（{code}）")
        result["readable"] = True
        result["format_ok"] = True
        try:
            w, h = (int(x) for x in dims.split("×"))
        except Exception:
            w, h = 0, 0
        result["width"], result["height"] = w, h
        if w < min_width or h < min_height:
            return _fail(f"图片尺寸 {w}×{h} 低于要求 {min_width}×{min_height}")
        result["dimensions_ok"] = True
    elif kind == "video":
        info = probe(p)
        if info is None:
            return _fail("视频无法打开或读不出视频流")
        result["readable"] = True
        result["format_ok"] = True
        result["width"], result["height"] = info.width, info.height
        result["frames"] = info.frames
        if info.width <= 0 or info.height <= 0:
            return _fail("视频缺少有效宽高信息")
        if min_frames and info.frames < min_frames:
            return _fail(f"视频帧数 {info.frames} 少于要求 {min_frames}")
        result["dimensions_ok"] = True
    else:
        return _fail(f"无法识别的输出格式：{p.suffix}")

    result["passed"] = True
    return result


@dataclass
class MediaInfo:
    kind: str                 # image | video
    path: str
    width: int = 0
    height: int = 0
    fps: float = 0.0
    frames: int = 0
    duration: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "path": self.path, "width": self.width,
                "height": self.height, "fps": round(self.fps, 3),
                "frames": self.frames, "duration": round(self.duration, 2)}


def file_fingerprint(path: str | Path) -> str | None:
    """素材缓存指纹：规范化绝对路径 + 大小 + 修改时间（ns）。

    - 同一文件的不同相对路径写法命中同一缓存；
    - 文件被替换（大小/mtime 变化）或同名不同目录时不复用旧缓存；
    - 文件不存在或不可访问返回 ``None``，调用方不得命中陈旧缓存。
    """
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return None
    if not p.is_file():
        return None
    norm = os.path.normcase(os.path.abspath(str(p)))
    return f"{norm}|{st.st_size}|{st.st_mtime_ns}"


def is_image(path: str | Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXT


def is_video(path: str | Path) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXT


def probe(path: str | Path) -> MediaInfo | None:
    p = Path(path)
    if not p.exists():
        return None
    if is_image(p):
        img = imread_unicode(p)
        if img is None:
            return None
        h, w = img.shape[:2]
        return MediaInfo("image", str(p), w, h, 0.0, 1, 0.0)
    if is_video(p):
        cap = cv2.VideoCapture(str(p))
        if not cap.isOpened():
            cap.release()
            return None
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = frames / fps if fps > 0 else 0.0
        cap.release()
        return MediaInfo("video", str(p), w, h, fps, frames, duration)
    return None


def make_thumbnail(src: str | Path, dst: str | Path, at_ratio: float = 0.12,
                   max_w: int = 480) -> str | None:
    """取图片整体或视频约 12% 处的帧做缩略图。"""
    info = probe(src)
    if info is None:
        return None
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    frame = None
    if info.kind == "image":
        frame = imread_unicode(src)
    else:
        cap = cv2.VideoCapture(str(src))
        if cap.isOpened():
            idx = max(0, int(info.frames * at_ratio)) if info.frames else 0
            if idx:
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, f = cap.read()
            frame = f if ok else None
            if frame is None and info.frames:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, f = cap.read()
                frame = f if ok else None
        cap.release()
    if frame is None:
        return None
    h, w = frame.shape[:2]
    if w > max_w:
        frame = cv2.resize(frame, (max_w, int(h * max_w / w)), interpolation=cv2.INTER_AREA)
    imwrite_unicode(dst, frame, quality=88)
    return str(dst)


def fit_frame(frame: np.ndarray | None, width: int, height: int,
              mode: str = "fill") -> np.ndarray | None:
    """把任意比例的画面装进固定尺寸的画框。

    mode="fill"：等比放大到覆盖整个画框，多余部分居中裁切（填满窗口）；
    mode="fit" ：等比缩放到完整可见，空白处补黑边（不丢画面内容）。

    用于「所有窗口统一 720×1080 呈现」：预览、虚拟摄像头推送、录制使用同一份画面，
    保证屏幕上看到的内容与推送给别人的内容完全一致。
    """
    if frame is None or getattr(frame, "size", 0) == 0:
        return frame
    width, height = max(2, int(width)), max(2, int(height))
    h, w = frame.shape[:2]
    if w <= 0 or h <= 0:
        return frame
    interp = cv2.INTER_AREA
    if str(mode).lower() == "fit":
        scale = min(width / float(w), height / float(h))
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        if (nw, nh) != (w, h):
            frame = cv2.resize(frame, (nw, nh),
                               interpolation=interp if scale < 1 else cv2.INTER_LINEAR)
        if (nw, nh) == (width, height):
            return frame
        if frame.ndim == 2:
            canvas = np.zeros((height, width), np.uint8)
        else:
            canvas = np.zeros((height, width, frame.shape[2]), np.uint8)
        x0, y0 = (width - nw) // 2, (height - nh) // 2
        canvas[y0:y0 + nh, x0:x0 + nw] = frame
        return canvas
    scale = max(width / float(w), height / float(h))
    nw, nh = max(width, int(round(w * scale))), max(height, int(round(h * scale)))
    if (nw, nh) != (w, h):
        frame = cv2.resize(frame, (nw, nh),
                           interpolation=interp if scale < 1 else cv2.INTER_LINEAR)
    x0, y0 = (nw - width) // 2, (nh - height) // 2
    return frame[y0:y0 + height, x0:x0 + width].copy()


def sample_frames(src: str | Path, count: int = 12) -> list[tuple[float, np.ndarray]]:
    """按时间均匀抽样若干帧，用于人物聚类。返回 [(秒, frame)]。"""
    info = probe(src)
    if info is None:
        return []
    out: list[tuple[float, np.ndarray]] = []
    if info.kind == "image":
        img = imread_unicode(src)
        if img is not None:
            out.append((0.0, img))
        return out
    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        return out
    total = info.frames
    n = max(1, min(count, total if total else count))
    for i in range(n):
        idx = int(total * (i + 0.5) / n) if total else i
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        ts = idx / info.fps if info.fps else 0.0
        out.append((ts, frame))
    cap.release()
    return out


class FrameReader:
    """顺序播放 + 定点跳帧的视频读取器。"""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self.info = probe(path)
        self.cap = cv2.VideoCapture(self.path)
        self._idx = 0
        self._pos_frames = int(self.info.frames) if self.info else 0

    @property
    def is_open(self) -> bool:
        return bool(self.cap and self.cap.isOpened())

    @property
    def fps(self) -> float:
        return self.info.fps if self.info and self.info.fps else 25.0

    @property
    def frame_count(self) -> int:
        if self.info and self.info.frames:
            return self.info.frames
        return max(0, int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0))

    @property
    def index(self) -> int:
        return self._idx

    def duration(self) -> float:
        return self.info.duration if self.info else 0.0

    def read_at(self, idx: int) -> np.ndarray | None:
        idx = max(0, min(idx, max(0, self.frame_count - 1)))
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = self.cap.read()
        if not ok:
            return None
        self._idx = idx
        return frame

    def read_next(self) -> np.ndarray | None:
        ok, frame = self.cap.read()
        if not ok:
            return None
        self._idx += 1
        return frame

    def release(self) -> None:
        try:
            self.cap.release()
        except Exception as exc:
            note_swallowed('app/core/media.py:240 FrameReader.release', exc)
