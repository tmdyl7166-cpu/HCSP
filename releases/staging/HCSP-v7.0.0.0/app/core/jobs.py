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

from .media import imread_unicode, imwrite_unicode, probe, write_image_verified
from .paths import APP_ROOT, LOGS_DIR
from .atomic import replace_with_retry
from . import audio, result_log, video_write
from ..pipeline.video_task import (
    RESUME_PARAM_KEYS,
    STAGE_AUDIO,
    STAGE_CANCELLED,
    STAGE_DONE,
    STAGE_FAILED,
    STAGE_MERGE,
    STAGE_PROCESS,
    STAGE_VERIFY,
    VideoTaskState,
)
from ..pipeline.video_task import cleanup as cleanup_task_state
from ..pipeline.video_task import cleanup_segments as cleanup_segment_files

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
    priority: int = 0               # v6.3.0：数值越大越先执行（同优先级保持 FIFO）
    # v6.3.1：任务耗时与历史记录（任务页展示 / 通用任务管理）
    duration: float = 0.0           # 已完成任务的耗时（秒）
    started_ts: float = 0.0         # 开始执行的 unix 时间戳
    finished_ts: float = 0.0
    history: list[dict[str, Any]] = field(default_factory=list)
    # v6.3.2：统一任务中心关联（AI 工作台项目 / 镜头 / 阶段 / 执行引擎）
    project_id: str = ""
    project_path: str = ""
    shot_ids: list[str] = field(default_factory=list)
    stage: str = ""
    engine: str = ""
    retries: int = 0

    @property
    def kind_label(self) -> str:
        return {"image": "图片", "video": "视频", "camera": "摄像头",
                "ai_image": "AI 图片", "ai_video": "AI 视频",
                "ai_workbench": "AI 工作台"}.get(self.kind, self.kind)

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
    # v6.3.0：视频分段与断点续跑（默认 0 = 按分辨率自动，resume 默认关闭保持旧行为）
    segment_frames: int = 0
    resume: bool = False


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
        self._last_ckpt = 0.0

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
            result_log.log_stage(self.job.id, "synthesis_finished",
                                 status="failed", error=str(exc))
            log_note = ""
            try:
                LOGS_DIR.mkdir(parents=True, exist_ok=True)
                with open(LOGS_DIR / "jobs.log", "a", encoding="utf-8") as f:
                    f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {self.job.title}\n")
                    f.write(traceback.format_exc())
            except Exception as log_exc:  # 日志写不进去不能掩盖真正的任务错误
                log_note = f"（写 jobs.log 失败：{type(log_exc).__name__}）"
            self.fail.emit(self.job.id, str(exc) + log_note)

    # ---------- 图片 ----------
    def _run_image(self) -> dict:
        p = self.job.payload
        src = p["target"]
        out_path = Path(p["out"])
        task_id = str(self.job.id or "")
        result_log.log_stage(task_id, "task_started", output_path=str(out_path),
                             status="started")
        result_log.log_stage(task_id, "synthesis_started", output_path=str(out_path),
                             status="running")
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
        try:
            saved = write_image_verified(out_path, img, quality=self.opts.quality)
        except Exception as exc:
            raise RuntimeError(f"写入输出图片失败：{exc}") from exc
        result_log.log_stage(task_id, "synthesis_finished", output_path=str(saved),
                             file_size=saved.stat().st_size,
                             width=int(img.shape[1]), height=int(img.shape[0]),
                             status="ok")
        self.tick.emit(self.job.id, 100, "完成")
        return {"output": str(saved), "kind": "image",
                "sizes": f"{img.shape[1]}×{img.shape[0]}", "swap": bool(swap_note),
                "note": swap_note or ("直通输出：画面未做替换" if self.opts.label_note else "")}

    # ---------- 视频 ----------
    def _model_version(self) -> str:
        """当前换脸模型显示名，写进视频任务台账（便于回溯用的是哪个模型）。"""
        engine = _get_engine(self.job.payload)
        try:
            spec = engine.active_spec() if engine is not None else None
            return str(getattr(spec, "display", "") or getattr(spec, "name", "") or "")
        except Exception:
            return ""

    @staticmethod
    def _save_checkpoint(task: VideoTaskState, path: Path) -> None:
        if not task.save(path):
            raise RuntimeError(f"无法保存视频续跑断点：{path}；请检查磁盘空间和写入权限")

    def _open_at(self, src: str, target: int):
        """打开视频并定位到指定帧；seek 不精确时退回顺序读取，保证分段边界不丢帧。"""
        cap = cv2.VideoCapture(str(src))
        if not cap.isOpened():
            raise RuntimeError("无法打开目标视频")
        if target <= 0:
            return cap, 0
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, target - 2))
        try:
            pos = int(round(cap.get(cv2.CAP_PROP_POS_FRAMES) or 0))
        except Exception:
            pos = 0
        if pos > target:
            cap.release()
            cap = cv2.VideoCapture(str(src))
            pos = 0
        return cap, pos

    def _concat_segments(self, paths: list[str], out_path: Path, fps: float,
                         size: tuple[int, int]) -> tuple[bool, str]:
        """把分段合并成一条视频：优先 ffmpeg 无重编码拼接，失败再逐帧重编码。"""
        if not paths:
            return False, "没有可合并的分段"
        if audio.available():
            ok, note = audio.concat_videos(paths, str(out_path))
            if ok and out_path.exists() and out_path.stat().st_size > 0:
                return True, f"{note}（{len(paths)} 段）"
        try:
            writer = video_write.open_writer(str(out_path), max(1.0, float(fps)), size)
        except Exception as exc:
            return False, f"分段合并失败：{exc}"
        n = 0
        try:
            for path in paths:
                cap = cv2.VideoCapture(str(path))
                try:
                    while True:
                        ok, frame = cap.read()
                        if not ok or frame is None:
                            break
                        writer.write(frame)
                        n += 1
                finally:
                    cap.release()
        finally:
            writer.release()
        if n <= 0:
            return False, "分段合并失败：没有可写入的帧"
        return True, f"逐帧重编码合并 {n} 帧（{len(paths)} 段）"

    def _encode_segment(self, src: str, seg_path: Path, seg_start: int, seg_end: int,
                        f0: int, step: int, size: tuple[int, int], out_fps: float,
                        task: VideoTaskState, ckpt_path: Path, src_face,
                        engine, t_start: float, total: int) -> tuple[int, int]:
        """编码单个分段（续跑/局部返工的最小单位），返回 (写入帧数, 换脸帧数)。"""
        w, h = size
        cap, read_idx = self._open_at(str(src), seg_start)
        try:
            writer = video_write.open_writer(str(seg_path), out_fps, size)
        except Exception:
            cap.release()
            raise
        if not writer.isOpened():
            cap.release()
            writer.release()
            raise RuntimeError("视频编码器初始化失败")
        seg_written = 0
        swapped = 0
        try:
            while read_idx < seg_end and not self._cancel:
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                if read_idx >= seg_start and (read_idx - f0) % step == 0:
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
                        swapped += 1 if n else 0
                    writer.write(frame)
                    seg_written += 1
                read_idx += 1
                if seg_written and seg_written % 5 == 0:
                    done_total = task.frames_done + seg_written
                    pct = int(done_total * 90 / max(1, total))
                    spent = time.time() - t_start
                    eta = spent / max(1, done_total) * max(0, total - done_total)
                    extra = f" · 预计剩余 {eta:.0f}s" if src_face is not None else ""
                    self.tick.emit(self.job.id, min(92, pct),
                                   f"已处理 {done_total}/{total} 帧{extra}")
                    now = time.time()
                    if now - self._last_ckpt > 2.0:
                        self._last_ckpt = now
                        self._save_checkpoint(task, ckpt_path)
        finally:
            writer.release()
            cap.release()
        return seg_written, swapped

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
        # v6.3.0：分段处理 + 断点续跑 + 输出校验（状态见 pipeline.video_task）
        seg_frames = int(getattr(self.opts, "segment_frames", 0) or 0)
        if seg_frames <= 0:
            seg_frames = 300 if h <= 720 else 200
        seg_root = out_path.with_name(out_path.stem + "_segments")
        seg_root.mkdir(parents=True, exist_ok=True)
        params = {k: getattr(self.opts, k, None) for k in RESUME_PARAM_KEYS}
        ckpt_path = VideoTaskState.path_for(out_path)
        input_sig = VideoTaskState.input_signature_of(src)
        task: VideoTaskState | None = None
        checkpoint_note = ""
        if bool(getattr(self.opts, "resume", False)) and VideoTaskState.exists(ckpt_path):
            loaded, ckpt_err = VideoTaskState.load_checked(ckpt_path)
            if loaded is None:
                # 断点文件损坏：明确报错，绝不静默覆盖或假装能续跑
                raise RuntimeError(f"续跑失败：{ckpt_err}。请删除该断点文件后重新开始任务")
            if loaded.matches(str(src), str(out_path), params,
                              input_signature=input_sig):
                task = loaded
            else:
                # 输入素材或任务参数已变化：旧断点作废，清掉旧分段避免拼进新成片
                checkpoint_note = "输入素材或任务参数已变化，旧断点已作废并重新开始"
                cleanup_segment_files(seg_root)
                seg_root.mkdir(parents=True, exist_ok=True)
                cleanup_task_state(ckpt_path)
        resumed = task is not None
        if task is None:
            task = VideoTaskState(task_id=f"video_{uuid.uuid4().hex[:8]}",
                                  input_path=str(src), output_path=str(out_path),
                                  params=params, model_version=self._model_version())
        task.input_signature = input_sig
        if checkpoint_note:
            task.record_error("checkpoint", checkpoint_note)
        task.frames_total = total
        task.mark(STAGE_PROCESS, "按已完成分段续跑" if resumed else
                  (checkpoint_note or "开始分段处理"))
        self._save_checkpoint(task, ckpt_path)

        engine = _get_engine(p)
        src_face = None
        if self.opts.engine_mode == "inswapper" and engine is not None:
            self.tick.emit(self.job.id, 3, "提取来源人脸特征")
            src_face = _prepare_source(engine, p)
            self.tick.emit(self.job.id, 5, "开始换脸处理")

        written = 0
        swapped_frames = 0
        n_seg = max(1, (total + seg_frames - 1) // seg_frames)
        seg_paths: list[str] = []
        t_start = time.time()
        self._last_ckpt = 0.0
        try:
            max_seg_attempts = 2      # 镜头级独立返工：失败段最多重跑 1 次
            for si in range(n_seg):
                seg_start = f0 + si * seg_frames
                seg_end = min(f1, seg_start + seg_frames)
                seg_path = seg_root / f"seg_{si:04d}.mp4"
                seg = task.ensure_segment(si, seg_start, seg_end)
                if resumed and seg.ok and seg.path and Path(seg.path).exists():
                    ok_seg, _why = VideoTaskState.validate_segment(seg.path, 0)
                    if ok_seg:
                        seg_paths.append(seg.path)
                        written += int(seg.frames or 0)
                        continue
                    task.record_error("segment",
                                      f"第 {si + 1} 段复用校验失败，改为重新处理")
                if self._cancel:
                    break
                seg_t0 = time.time()
                seg_written = 0
                seg_swapped = 0
                ok_seg = False
                why = ""
                attempt = 0
                for attempt in range(1, max_seg_attempts + 1):
                    task.segment_started(si)
                    try:
                        seg_written, seg_swapped = self._encode_segment(
                            str(src), seg_path, seg_start, seg_end, f0, step, (w, h),
                            out_fps, task, ckpt_path, src_face, engine, t_start, total)
                    except RuntimeError as exc:
                        task.segment_failed(si, str(exc))
                        self._save_checkpoint(task, ckpt_path)
                        raise
                    if self._cancel:
                        break
                    if seg_written <= 0:
                        ok_seg, why = False, "没有可输出的视频帧"
                    else:
                        ok_seg, why = VideoTaskState.validate_segment(seg_path, seg_written)
                    if ok_seg:
                        break
                    task.segment_failed(si, why)
                    task.record_error("segment", f"第 {si + 1} 段：{why}")
                    self._save_checkpoint(task, ckpt_path)
                    if attempt < max_seg_attempts:
                        # 只重跑这一段（其它已完成分段不动），并记录镜头级返工
                        task.rework_segment(si, f"分段校验未通过：{why}")
                        self._save_checkpoint(task, ckpt_path)
                        continue
                    raise RuntimeError(f"第 {si + 1} 段校验未通过：{why}")
                if self._cancel:
                    break
                swapped_frames += seg_swapped
                seg_seconds = time.time() - seg_t0
                expected = max(1, int(round((seg_end - seg_start) / max(1, step))))
                quality = {
                    "frames": int(seg_written),
                    "expected_frames": expected,
                    "fps": round(float(out_fps), 2),
                    "duration_s": round(float(seg_written) / max(1.0, float(out_fps)), 3),
                    "attempt": int(attempt),
                }
                try:
                    quality["file_size"] = int(seg_path.stat().st_size)
                except OSError:
                    quality["file_size"] = 0
                coverage = min(1.0, float(seg_written) / float(expected))
                score = round(0.6 * coverage
                              + 0.4 * (1.0 if quality["file_size"] > 0 else 0.0), 4)
                task.segment_done(si, str(seg_path), seg_written, quality=quality,
                                  score=score, seconds=seg_seconds)
                self._save_checkpoint(task, ckpt_path)
                seg_paths.append(str(seg_path))
                written += seg_written
        finally:
            cap.release()

        if self._cancel:
            # 取消也保存断点：已完成分段保留，下次带 resume=True 可继续
            task.mark(STAGE_CANCELLED, "任务被取消，已完成分段已保留")
            task.record_error("cancel", "任务被用户取消；已完成分段与断点已保留")
            self._save_checkpoint(task, ckpt_path)
            raise RuntimeError("任务已取消")
        if written == 0 or not seg_paths:
            task.mark(STAGE_FAILED, "没有可输出的视频帧")
            task.record_error("process", "没有可输出的视频帧")
            self._save_checkpoint(task, ckpt_path)
            raise RuntimeError("没有可输出的视频帧")

        task.mark(STAGE_MERGE, f"合并 {len(seg_paths)} 个分段")
        self._save_checkpoint(task, ckpt_path)
        self.tick.emit(self.job.id, 94, "合并分段")
        tmp = out_path.with_name(out_path.stem + "_video_only.mp4")
        merged_ok, merge_note = self._concat_segments(seg_paths, tmp, out_fps, (w, h))
        if not merged_ok:
            task.mark(STAGE_FAILED, merge_note)
            task.record_error("merge", merge_note)
            self._save_checkpoint(task, ckpt_path)
            raise RuntimeError(f"分段合并失败：{merge_note}")

        # 音频保留（ffmpeg 来自系统 PATH 或随包 imageio-ffmpeg）
        audio_note = "音频未合并：未检测到 ffmpeg"
        if self.opts.keep_audio and FFMPEG:
            self.tick.emit(self.job.id, 96, "合并原音轨")
            task.mark(STAGE_AUDIO, "合并原音轨")
            self._save_checkpoint(task, ckpt_path)
            merged, detail = audio.mux_audio(str(tmp), str(src), str(out_path))
            if merged:
                tmp.unlink(missing_ok=True)
                audio_note = detail
                task.audio_kept = True
            else:
                ok_video, video_note, _video_info = VideoTaskState.validate_output(
                    tmp, written, out_fps)
                if not ok_video:
                    raise RuntimeError(f"音轨合并失败且无效视频临时输出不能发布：{video_note}")
                replace_with_retry(str(tmp), str(out_path))
                audio_note = f"{detail}，已输出无声视频"
        else:
            ok_video, video_note, _video_info = VideoTaskState.validate_output(
                tmp, written, out_fps)
            if not ok_video:
                raise RuntimeError(f"视频合并输出校验失败：{video_note}")
            replace_with_retry(str(tmp), str(out_path))

        task.mark(STAGE_VERIFY, "输出校验")
        self.tick.emit(self.job.id, 98, "输出校验")
        # 全片处理且合并了原音轨时，把原片时长作为音频时长参与音画一致性校验
        audio_seconds = 0.0
        if task.audio_kept and start_s <= 0.01 and abs(end_s - float(info.duration)) <= 0.05:
            audio_seconds = float(info.duration)
        ok_out, msg_out, out_info = VideoTaskState.validate_output(
            out_path, written, out_fps, audio_seconds=audio_seconds)
        task.record_quality({"output_valid": ok_out, "output_message": msg_out,
                             **out_info})
        task.output = str(out_path)
        if not ok_out:
            task.mark(STAGE_FAILED, msg_out)
            task.record_error("verify", msg_out)
            self._save_checkpoint(task, ckpt_path)
            # 失败保留分段与断点，便于排查/续跑；不删除任何中间产物
            raise RuntimeError(f"输出校验未通过：{msg_out}")
        task.mark(STAGE_DONE, msg_out)
        self._save_checkpoint(task, ckpt_path)
        # 成片已校验通过：清理分段与断点，避免 Outputs 目录堆积中间文件
        cleaned = cleanup_segment_files(seg_root)
        cleanup_task_state(ckpt_path)
        if not cleaned:
            task.record_error("cleanup", f"分段目录未能完全清理：{seg_root}")

        self.tick.emit(self.job.id, 100, "完成")
        swap_note = ""
        if src_face is not None:
            swap_note = f"已换脸 {swapped_frames}/{written} 帧"
            if self.opts.restore:
                swap_note += " · 已做人脸修复"
        return {"output": str(out_path), "kind": "video", "frames": written,
                "resolution": f"{w}×{h}", "fps": round(out_fps, 2),
                "swap": bool(src_face is not None),
                "note": (swap_note + "；" if swap_note else "") + audio_note,
                # v6.3.1：镜头级执行报告 + 断点说明（供任务页与报告展示）
                "shots": task.shots_report(),
                "shot_stats": task.shot_stats(),
                "checkpoint_note": checkpoint_note,
                "task": task.summary()}



def write_sidecar(out_dir: Path, name: str, data: dict) -> str:
    """每个输出都写一份参数快照，便于回溯。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"{name}.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    return str(p)
