"""本地处理任务队列：图片导出 / 视频导出，带进度、取消与结果记录。"""
from __future__ import annotations

import json
import shutil
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
from PySide6.QtCore import QThread, Signal

from .media import imread_unicode, imwrite_unicode, probe
from .paths import APP_ROOT, LOGS_DIR
from . import audio, video_write

FFMPEG = audio.ffmpeg_exe()


def _now() -> str:
    return time.strftime("%H:%M:%S")


@dataclass
class Job:
    id: str
    title: str
    kind: str                       # image | video | camera
    scene_id: str = ""
    status: str = "排队中"
    progress: int = 0
    message: str = "等待开始"
    output: str = ""
    error: str = ""
    started: str = ""
    finished: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    note: str = ""

    def to_row(self) -> list[str]:
        return [self.title, self.kind_label, self.status, f"{self.progress}%",
                self.message, self.started]


@dataclass
class JobOptions:
    start: float = 0.0
    end: float = 0.0
    resolution: str = "source"
    fps_mode: str = "source"
    fps: float = 0.0
    keep_audio: bool = True
    image_format: str = "jpg"
    quality: int = 95
    max_size: int = 0
    engine_mode: str = "passthrough"
    label_note: str = ""
    restore: bool = False          # 合成后是否做人脸修复（较慢）
    swap_all: bool = True          # 视频里换所有人脸；False 只换最大的一张
    color: bool = True             # 色彩匹配：让换上去的脸跟随原画面光线
    feather: float = 0.22          # 贴边羽化强度，越大过渡越柔和


def _get_engine(payload: dict):
    return payload.get("engine")


def _prepare_source(engine, payload: dict):
    """把来源照片转成身份特征；失败时给出中文原因。"""
    path = payload.get("source")
    if not path:
        raise RuntimeError("还没有选择来源人物照片")
    face = engine.prepare_source(path, payload.get("source_box"))
    if face is None:
        if not engine.status.swap_ready:
            raise RuntimeError(engine.status.detail or "换脸引擎未就绪")
        raise RuntimeError("来源照片里没有检测到人脸，请换一张正脸清晰的照片")
    return face


class _Worker(QThread):
    tick = Signal(str, int, str)
    done = Signal(str, dict)
    fail = Signal(str, str)

    def __init__(self, job: Job, opts: JobOptions) -> None:
        super().__init__()
        self.job = job
        self.opts = opts
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            if self.job.kind == "image":
                result = self._run_image()
            elif self.job.kind == "video":
                result = self._run_video()
            else:
                raise RuntimeError(f"未知任务类型 {self.job.kind}")
            if self._cancel:
                self.fail.emit(self.job.id, "任务已取消")
                return
            self.done.emit(self.job.id, result)
        except Exception as exc:
            try:
                LOGS_DIR.mkdir(parents=True, exist_ok=True)
                with open(LOGS_DIR / "jobs.log", "a", encoding="utf-8") as f:
                    f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {self.job.title}\n")
                    f.write(traceback.format_exc())
            except Exception:
                pass
            self.fail.emit(self.job.id, str(exc))

    # ---------- 图片 ----------
    def _run_image(self) -> dict:
        p = self.job.payload
        src = p["target"]
        out_path = Path(p["out"])
        img = imread_unicode(src)
        if img is None:
            raise RuntimeError("无法读取目标图片")
        self.tick.emit(self.job.id, 10, "读取素材")
        swap_note = ""
        engine = _get_engine(p)
        if self.opts.engine_mode == "inswapper" and engine is not None:
            self.tick.emit(self.job.id, 20, "提取来源人脸特征")
            face = _prepare_source(engine, p)
            targets = p.get("targets") or None
            self.tick.emit(self.job.id, 40, "换脸推理")
            img, n = engine.swap_image(img, face, targets, restore=self.opts.restore,
                                       color=self.opts.color)
            if n <= 0:
                raise RuntimeError("画面里没有检测到可换的人脸（太小或太模糊）")
            swap_note = f"已换脸 · {n} 张" + (" · 已做人脸修复" if self.opts.restore else "")
        if self.opts.max_size and max(img.shape[:2]) > self.opts.max_size:
            scale = self.opts.max_size / max(img.shape[:2])
            img = cv2.resize(img, (int(img.shape[1] * scale), int(img.shape[0] * scale)),
                             interpolation=cv2.INTER_AREA)
        self.tick.emit(self.job.id, 55, "编码输出")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        ok = imwrite_unicode(out_path, img, quality=self.opts.quality)
        if not ok:
            raise RuntimeError("写入输出图片失败")
        self.tick.emit(self.job.id, 100, "完成")
        return {"output": str(out_path), "kind": "image",
                "sizes": f"{img.shape[1]}×{img.shape[0]}", "swap": bool(swap_note),
                "note": swap_note or ("直通输出：画面未做替换" if self.opts.label_note else "")}

    # ---------- 视频 ----------
    def _run_video(self) -> dict:
        p = self.job.payload
        src = p["target"]
        out_path = Path(p["out"])
        info = probe(src)
        if info is None or info.kind != "video":
            raise RuntimeError("目标素材不是可用视频")
        cap = cv2.VideoCapture(str(src))
        if not cap.isOpened():
            raise RuntimeError("无法打开目标视频")

        src_fps = info.fps or 25.0
        start_s = max(0.0, float(self.opts.start or 0.0))
        end_s = float(self.opts.end or 0.0)
        if end_s <= 0 or end_s > info.duration:
            end_s = info.duration
        if end_s <= start_s:
            end_s = info.duration
        f0 = int(start_s * src_fps)
        f1 = int(end_s * src_fps)
        total = max(1, f1 - f0)

        # 输出尺寸
        w, h = info.width, info.height
        if self.opts.resolution != "source":
            target_h = {"480p": 480, "720p": 720, "1080p": 1080}.get(self.opts.resolution, h)
            target_w = int(round(w * target_h / h / 2) * 2)
            w, h = target_w, target_h

        # 输出帧率 / 抽帧步长
        out_fps = src_fps if self.opts.fps_mode == "source" else (self.opts.fps or src_fps)
        step = max(1, int(round(src_fps / out_fps))) if out_fps < src_fps else 1

        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_name(out_path.stem + "_video_only.mp4")
        writer = video_write.open_writer(str(tmp), out_fps, (w, h))
        if not writer.isOpened():
            raise RuntimeError("视频编码器初始化失败")

        cap.set(cv2.CAP_PROP_POS_FRAMES, f0)
        engine = _get_engine(p)
        src_face = None
        if self.opts.engine_mode == "inswapper" and engine is not None:
            self.tick.emit(self.job.id, 3, "提取来源人脸特征")
            src_face = _prepare_source(engine, p)
            self.tick.emit(self.job.id, 5, "开始换脸处理")

        written = 0
        swapped_frames = 0
        read_idx = f0
        t_start = time.time()
        while read_idx < f1 and not self._cancel:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if (read_idx - f0) % step == 0:
                if (frame.shape[1], frame.shape[0]) != (w, h):
                    frame = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
                if src_face is not None:
                    targets = None
                    if not self.opts.swap_all:
                        found = engine.detect(frame, max_side=960)
                        targets = [found[0].box] if found else []
                        if not targets:
                            targets = None
                    frame, n = engine.swap(frame, src_face, targets,
                                           restore=self.opts.restore,
                                           color=self.opts.color,
                                           feather=self.opts.feather)
                    swapped_frames += 1 if n else 0
                writer.write(frame)
                written += 1
            read_idx += 1
            if written and written % 5 == 0:
                pct = int((read_idx - f0) * 92 / total)
                spent = time.time() - t_start
                eta = spent / max(1, read_idx - f0) * max(0, total - (read_idx - f0))
                extra = f" · 预计剩余 {eta:.0f}s" if src_face is not None else ""
                self.tick.emit(self.job.id, min(94, pct),
                               f"已处理 {read_idx - f0}/{total} 帧{extra}")
        writer.release()
        cap.release()

        if self._cancel:
            tmp.unlink(missing_ok=True)
            raise RuntimeError("任务已取消")
        if written == 0:
            tmp.unlink(missing_ok=True)
            raise RuntimeError("没有可输出的视频帧")

        # 音频保留（ffmpeg 来自系统 PATH 或随包 imageio-ffmpeg）
        audio_note = "音频未合并：未检测到 ffmpeg"
        if self.opts.keep_audio and FFMPEG:
            self.tick.emit(self.job.id, 96, "合并原音轨")
            merged, detail = audio.mux_audio(str(tmp), str(src), str(out_path))
            if merged:
                tmp.unlink(missing_ok=True)
                audio_note = detail
            else:
                shutil.move(str(tmp), str(out_path))
                audio_note = f"{detail}，已输出无声视频"
        else:
            shutil.move(str(tmp), str(out_path))

        self.tick.emit(self.job.id, 100, "完成")
        swap_note = ""
        if src_face is not None:
            swap_note = f"已换脸 {swapped_frames}/{written} 帧"
            if self.opts.restore:
                swap_note += " · 已做人脸修复"
        return {"output": str(out_path), "kind": "video", "frames": written,
                "resolution": f"{w}×{h}", "fps": round(out_fps, 2),
                "swap": bool(src_face is not None),
                "note": (swap_note + "；" if swap_note else "") + audio_note}



def write_sidecar(out_dir: Path, name: str, data: dict) -> str:
    """每个输出都写一份参数快照，便于回溯。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"{name}.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    return str(p)
