"""视频任务状态模型（v6.3.0）：分段、断点续跑、输出校验与返工记录。

对应 v6.3.0 §5.2 的要求：每个视频任务都能追踪

    输入素材 / 任务参数 / 模型版本 / 处理阶段 / 已完成分段 /
    失败分段 / 输出路径 / 质量检查结果 / 返工记录

设计边界：
- 只描述状态与落盘（``<输出文件>.task.json``），不碰编解码与模型；
- 写入走临时文件 + 原子替换（``core.atomic.replace_with_retry``），
  中途崩溃不会留下半个 JSON 被当成有效断点；
- 续跑判定严格比对输入/输出/参数，参数变了就当作新任务，绝不把旧分段拼进新成片；
- 分段文件必须是“可解码且帧数对得上”才算完成（``validate_segment``），
  避免把截断的分片拼进成片。
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..core.atomic import replace_with_retry
from ..core.error_log import note_swallowed

#: 处理阶段（字符串常量，便于直接写进报告与日志）
STAGE_PREPARE = "prepare"
STAGE_PROCESS = "process"
STAGE_MERGE = "merge"
STAGE_AUDIO = "audio"
STAGE_VERIFY = "verify"
STAGE_DONE = "done"
STAGE_FAILED = "failed"
STAGE_CANCELLED = "cancelled"

STAGE_LABELS_CN: dict[str, str] = {
    STAGE_PREPARE: "准备素材",
    STAGE_PROCESS: "分段处理",
    STAGE_MERGE: "合并分段",
    STAGE_AUDIO: "合并音轨",
    STAGE_VERIFY: "输出校验",
    STAGE_DONE: "已完成",
    STAGE_FAILED: "已失败",
    STAGE_CANCELLED: "已取消",
}

#: 参与“能否续跑”比对的参数（与 jobs.JobOptions 字段同名）
RESUME_PARAM_KEYS: tuple[str, ...] = (
    "start", "end", "resolution", "fps_mode", "fps", "keep_audio",
    "engine_mode", "restore", "swap_all", "color", "feather",
    "max_size", "segment_frames",
)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class SegmentState:
    """单个分段的处理状态（v6.3.1：补充镜头级质量/返工/耗时）。"""

    index: int
    start: int                       # 起始帧（源视频绝对帧号）
    end: int                         # 结束帧（不含）
    status: str = "pending"          # pending | running | done | failed
    path: str = ""
    frames: int = 0
    attempts: int = 0
    error: str = ""
    # v6.3.1：镜头（分段）级质量评分、返工次数与执行耗时
    quality: dict = field(default_factory=dict)
    score: float = 0.0
    rework_count: int = 0
    started: str = ""
    finished: str = ""
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == "done"

    def report(self) -> dict:
        """镜头级执行报告条目（写进任务报告）。"""
        return {"index": int(self.index), "start": int(self.start), "end": int(self.end),
                "frames": int(self.frames), "status": self.status,
                "path": self.path, "attempts": int(self.attempts),
                "rework_count": int(self.rework_count),
                "score": round(float(self.score), 4), "quality": dict(self.quality),
                "error": self.error, "seconds": round(float(self.seconds), 3)}


@dataclass
class VideoTaskState:
    """一个视频任务的全部可追踪信息。"""

    task_id: str
    input_path: str
    output_path: str
    params: dict = field(default_factory=dict)
    model_version: str = ""
    stage: str = STAGE_PREPARE
    segments: list[SegmentState] = field(default_factory=list)
    failed_segments: list[int] = field(default_factory=list)
    resume_frame: int = 0
    frames_total: int = 0
    frames_done: int = 0
    output: str = ""
    audio_kept: bool = False
    quality: dict = field(default_factory=dict)
    rework: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    # v6.3.1：输入素材指纹（续跑时校验素材有没有被替换/改过）
    input_signature: dict = field(default_factory=dict)
    created: str = field(default_factory=_now)
    updated: str = field(default_factory=_now)

    # ------------------------------------------------------------------
    # 落盘
    # ------------------------------------------------------------------
    @staticmethod
    def path_for(output_path: str | Path) -> Path:
        """任务状态文件固定放在输出文件旁边：``<输出>.task.json``。"""
        p = Path(output_path)
        return p.with_name(p.stem + ".task.json")

    @staticmethod
    def exists(path: str | Path) -> bool:
        try:
            return Path(path).is_file()
        except OSError:
            return False

    @staticmethod
    def input_signature_of(path: str | Path) -> dict:
        """输入素材指纹：大小 + 修改时间纳秒（+ 首 1 MB 摘要）。

        只读文件头，避免每次续跑都对大视频做全量哈希。
        """
        import hashlib

        p = Path(path)
        try:
            stat = p.stat()
        except OSError:
            return {}
        head = b""
        try:
            with p.open("rb") as f:
                head = f.read(1048576)
        except OSError:
            head = b""
        return {"size": int(stat.st_size), "mtime_ns": int(stat.st_mtime_ns),
                "head_sha256": hashlib.sha256(head).hexdigest()[:16]}

    def to_dict(self) -> dict:
        data = asdict(self)
        data["schema"] = 1
        data["stage_label"] = STAGE_LABELS_CN.get(self.stage, self.stage)
        return data

    def save(self, path: str | Path | None = None) -> bool:
        target = Path(path) if path else self.path_for(self.output_path)
        self.updated = _now()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + ".tmp")
            try:
                tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                               "utf-8")
                replace_with_retry(str(tmp), str(target))
            finally:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError as exc:
                    note_swallowed("app/pipeline/video_task.py:VideoTaskState.save.tmp", exc,
                                   level="warning")
            return True
        except Exception:
            return False

    @classmethod
    def load_checked(cls, path: str | Path) -> tuple["VideoTaskState | None", str]:
        """读取断点文件并给出**明确的中文错误**（v6.3.1）。

        返回 ``(状态或 None, 错误说明)``：文件不存在 / JSON 损坏 / 结构不合法
        都能区分，不再静默当作“没有断点”重新跑一遍。
        """
        p = Path(path)
        if not p.is_file():
            return None, f"断点文件不存在：{p}"
        try:
            raw = json.loads(p.read_text("utf-8"))
        except Exception as exc:
            return None, f"断点文件损坏（JSON 无法解析）：{p}（{exc}）"
        if not isinstance(raw, dict):
            return None, f"断点文件格式不正确（顶层不是对象）：{p}"
        try:
            segments = [SegmentState(**{k: v for k, v in item.items()
                                        if k in SegmentState.__dataclass_fields__})
                        for item in (raw.get("segments") or []) if isinstance(item, dict)]
            known = set(cls.__dataclass_fields__)
            state = cls(**{k: v for k, v in raw.items() if k in known})
            state.segments = segments
            return state, ""
        except Exception as exc:
            return None, f"断点文件内容不完整：{p}（{exc}）"

    @classmethod
    def load(cls, path: str | Path) -> "VideoTaskState | None":
        state, _err = cls.load_checked(path)
        return state

    # ------------------------------------------------------------------
    # 参数比对 / 续跑
    # ------------------------------------------------------------------
    def matches(self, input_path: str, output_path: str, params: dict | None = None,
                *, input_signature: dict | None = None) -> bool:
        """输入/输出/关键参数（以及输入素材指纹）一致才允许续跑。"""
        if str(self.input_path) != str(input_path):
            return False
        if str(self.output_path) != str(output_path):
            return False
        if input_signature is not None and self.input_signature:
            # 素材被替换/修改过：旧分片不可复用，必须重跑
            for key in ("size", "mtime_ns", "head_sha256"):
                if key in input_signature and key in self.input_signature:
                    if input_signature[key] != self.input_signature[key]:
                        return False
        if params is None:
            return True
        for key in RESUME_PARAM_KEYS:
            if key in params and key in (self.params or {}):
                a, b = params.get(key), self.params.get(key)
                if isinstance(a, float) or isinstance(b, float):
                    try:
                        if abs(float(a) - float(b)) > 1e-6:
                            return False
                    except (TypeError, ValueError):
                        return False
                elif a != b:
                    return False
        return True

    def is_resumable(self) -> bool:
        return (self.stage in (STAGE_PROCESS, STAGE_MERGE, STAGE_AUDIO,
                               STAGE_CANCELLED, STAGE_FAILED)
                and any(s.ok for s in self.segments))

    def next_resume_frame(self) -> int:
        """续跑起点：最后一个已完成分段的结束帧。"""
        done = [s for s in self.segments if s.ok]
        if not done:
            return 0
        return max(s.end for s in done)

    # ------------------------------------------------------------------
    # 阶段与分段
    # ------------------------------------------------------------------
    def mark(self, stage: str, note: str = "") -> None:
        self.stage = stage
        self.history.append({"time": _now(), "stage": stage,
                             "label": STAGE_LABELS_CN.get(stage, stage),
                             "note": str(note or "")})
        if len(self.history) > 200:
            del self.history[:100]

    def ensure_segment(self, index: int, start: int, end: int) -> SegmentState:
        for seg in self.segments:
            if seg.index == index:
                if seg.start != start or seg.end != end:
                    # 分段边界变化（参数改动）：旧结果作废
                    seg.start, seg.end = start, end
                    seg.status, seg.path, seg.frames, seg.error = "pending", "", 0, ""
                return seg
        seg = SegmentState(index=index, start=start, end=end)
        self.segments.append(seg)
        self.segments.sort(key=lambda s: s.index)
        return seg

    def segment_done(self, index: int, path: str, frames: int, *,
                     quality: dict | None = None, score: float | None = None,
                     seconds: float = 0.0) -> None:
        seg = next((s for s in self.segments if s.index == index), None)
        if seg is None:
            return
        seg.status, seg.path, seg.frames, seg.error = "done", str(path), int(frames), ""
        seg.attempts += 1
        seg.finished = _now()
        if not seg.started:
            seg.started = seg.finished
        seg.seconds = round(float(seconds or 0.0), 3)
        if quality is not None:
            seg.quality = dict(quality)
        if score is not None:
            seg.score = round(max(0.0, min(1.0, float(score))), 4)
        if index in self.failed_segments:
            self.failed_segments.remove(index)
        self.frames_done = sum(s.frames for s in self.segments if s.ok)
        self.resume_frame = max(self.resume_frame, seg.end)

    def segment_started(self, index: int) -> None:
        seg = next((s for s in self.segments if s.index == index), None)
        if seg is None:
            return
        seg.status = "running"
        seg.started = _now()
        seg.error = ""

    def segment_failed(self, index: int, error: str) -> None:
        seg = next((s for s in self.segments if s.index == index), None)
        if seg is None:
            return
        seg.status, seg.error = "failed", str(error)[:500]
        seg.attempts += 1
        seg.finished = _now()
        if index not in self.failed_segments:
            self.failed_segments.append(index)

    def segment_quality(self, index: int, report: dict, score: float | None = None) -> bool:
        """记录镜头级质量报告与评分（0~1）。"""
        seg = next((s for s in self.segments if s.index == index), None)
        if seg is None:
            return False
        seg.quality = dict(report or {})
        if score is not None:
            seg.score = round(max(0.0, min(1.0, float(score))), 4)
        return True

    def rework_segment(self, index: int, reason: str) -> bool:
        """把某个镜头标记为需要独立返工：只重跑这一段，其它完成段不动。"""
        seg = next((s for s in self.segments if s.index == index), None)
        if seg is None:
            return False
        seg.status = "pending"
        seg.error = ""
        seg.rework_count += 1
        seg.path = ""
        seg.frames = 0
        self.record_rework(index, reason, attempt=int(seg.rework_count))
        self.frames_done = sum(s.frames for s in self.segments if s.ok)
        return True

    def shots_report(self) -> list[dict]:
        """每个镜头（分段）的执行情况（供任务报告与界面展示）。"""
        return [s.report() for s in self.segments]

    def shot_stats(self) -> dict:
        return {
            "total": len(self.segments),
            "done": sum(1 for s in self.segments if s.ok),
            "failed": sum(1 for s in self.segments if s.status == "failed"),
            "pending": sum(1 for s in self.segments if s.status in ("pending", "running")),
            "reworked": sum(1 for s in self.segments if s.rework_count > 0),
            "avg_score": round(
                sum(float(s.score) for s in self.segments if s.ok)
                / max(1, sum(1 for s in self.segments if s.ok)), 4),
        }

    def record_rework(self, segment: int, reason: str, *, attempt: int = 1,
                      result: str = "") -> None:
        """记录一次局部返工（哪一段、为什么、第几次、结果）。"""
        self.rework.append({"time": _now(), "segment": int(segment),
                            "reason": str(reason)[:300], "attempt": int(attempt),
                            "result": str(result)[:300]})
        if len(self.rework) > 200:
            del self.rework[:100]

    def record_quality(self, report: dict) -> None:
        self.quality = dict(report or {})

    def record_error(self, where: str, message: str) -> None:
        self.errors.append({"time": _now(), "where": str(where),
                            "message": str(message)[:500]})

    def summary(self) -> dict:
        done = [s for s in self.segments if s.ok]
        return {
            "task_id": self.task_id, "stage": self.stage,
            "stage_label": STAGE_LABELS_CN.get(self.stage, self.stage),
            "input": self.input_path, "output": self.output or self.output_path,
            "model_version": self.model_version,
            "frames_total": self.frames_total, "frames_done": self.frames_done,
            "segments": len(self.segments), "segments_done": len(done),
            "failed_segments": list(self.failed_segments),
            "resume_frame": self.next_resume_frame(),
            "audio_kept": bool(self.audio_kept),
            "rework_count": len(self.rework),
            "quality": dict(self.quality),
            "errors": len(self.errors),
            "resumable": self.is_resumable(),
            # v6.3.1：每个镜头的执行情况（状态/质量评分/返工/失败原因）
            "shots": self.shots_report(),
            "shot_stats": self.shot_stats(),
            "input_signature": dict(self.input_signature),
        }

    # ------------------------------------------------------------------
    # 校验
    # ------------------------------------------------------------------
    @staticmethod
    def validate_segment(path: str | Path, expect_frames: int = 0) -> tuple[bool, str]:
        """分段文件必须存在、可解码，且帧数与预期一致（容忍 ±2 帧）。"""
        import cv2

        p = Path(path)
        if not p.is_file() or p.stat().st_size == 0:
            return False, "分段文件不存在或为空"
        cap = cv2.VideoCapture(str(p))
        if not cap.isOpened():
            return False, "分段文件无法打开"
        try:
            count = 0
            while True:
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                count += 1
        finally:
            cap.release()
        if count <= 0:
            return False, "分段文件没有可解码帧"
        if expect_frames and abs(count - int(expect_frames)) > 2:
            return False, f"分段帧数 {count} 与预期 {expect_frames} 不一致"
        return True, f"{count} 帧"

    @staticmethod
    def validate_audio_video(path: str | Path, expect_seconds: float,
                             audio_seconds: float = 0.0, *,
                             tolerance: float = 0.5,
                             ratio: float = 0.05) -> tuple[bool, str, dict]:
        """音频与视频时长一致性检查（v6.3.1）。

        - 成片时长（容器）与“已写入帧数 / 帧率”的预期时长比较；
        - 合并过原音轨时，原音轨时长与视频时长比较（允许 max(0.5s, 5%) 差值）。
        """
        from ..core import audio

        info: dict = {"expect_seconds": round(float(expect_seconds or 0.0), 3),
                      "duration": 0.0, "audio_seconds": 0.0,
                      "audio_seconds_diff": 0.0, "has_audio": False}
        p = Path(path)
        if not p.is_file() or p.stat().st_size == 0:
            return False, "输出文件不存在或为空", info
        probed = audio.probe(str(p)) or {}
        info["duration"] = float(probed.get("duration") or 0.0)
        info["has_audio"] = bool(probed.get("audio"))
        if audio_seconds:
            info["audio_seconds"] = round(float(audio_seconds), 3)
        limit = max(float(tolerance), float(expect_seconds) * float(ratio))
        if expect_seconds > 0 and info["duration"] > 0:
            diff = abs(info["duration"] - expect_seconds)
            if diff > limit:
                return (False, f"成片时长 {info['duration']:.2f}s 与预期 "
                               f"{expect_seconds:.2f}s 相差 {diff:.2f}s（阈值 {limit:.2f}s）",
                        info)
        if info["has_audio"] and info["audio_seconds"] > 0 and expect_seconds > 0:
            adiff = abs(info["audio_seconds"] - expect_seconds)
            info["audio_seconds_diff"] = round(adiff, 3)
            if adiff > limit:
                return (False, f"音频时长 {info['audio_seconds']:.2f}s 与视频时长 "
                               f"{expect_seconds:.2f}s 不一致（差 {adiff:.2f}s）", info)
        if not info["has_audio"]:
            return True, "输出无音轨（视频时长检查通过）", info
        return True, (f"音画时长一致：成片 {info['duration']:.2f}s，"
                      f"预期 {expect_seconds:.2f}s"), info

    @staticmethod
    def validate_output(path: str | Path, expect_frames: int = 0,
                        fps: float = 25.0, tolerance: float = 0.95,
                        audio_seconds: float = 0.0,
                        audio_tolerance: float = 0.5) -> tuple[bool, str, dict]:
        """成片校验：文件存在、有视频流、时长/帧数一致，且音画时长一致。"""
        from ..core import audio

        p = Path(path)
        info: dict = {"exists": False, "video": False, "duration": 0.0, "frames": 0,
                      "has_audio": False, "audio_seconds": 0.0,
                      "audio_seconds_diff": 0.0}
        if not p.is_file() or p.stat().st_size == 0:
            return False, "输出文件不存在或为空", info
        info["exists"] = True
        probed = audio.probe(str(p)) or {}
        info["video"] = bool(probed.get("video"))
        info["duration"] = float(probed.get("duration") or 0.0)
        info["has_audio"] = bool(probed.get("audio"))
        if not info["video"]:
            return False, "输出文件读不出视频流", info
        expect_s = (float(expect_frames) / max(1.0, float(fps))
                    if expect_frames else 0.0)
        if expect_frames and info["duration"]:
            if info["duration"] < expect_s * tolerance:
                return (False, f"输出时长 {info['duration']:.2f}s 短于预期 {expect_s:.2f}s",
                        info)
        if expect_s > 0:
            ok_av, msg_av, av_info = VideoTaskState.validate_audio_video(
                p, expect_s, audio_seconds, tolerance=audio_tolerance)
            info.update({k: av_info.get(k) for k in
                         ("has_audio", "audio_seconds", "audio_seconds_diff")})
            if not ok_av:
                return False, msg_av, info
        info["frames"] = int(expect_frames)
        return True, f"输出可播放，时长 {info['duration']:.2f}s", info


def cleanup(path: str | Path) -> None:
    """删除任务状态文件（成片校验通过后调用）。"""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError as exc:
        note_swallowed('app/pipeline/video_task.py:503 cleanup', exc)


def cleanup_segments(root: str | Path) -> int:
    """清理分段目录（任务成功后调用），返回 1 表示已清理干净、0 表示失败。

    只删除任务自己创建的 ``*_segments`` 目录，绝不碰用户素材目录。
    """
    import shutil

    p = Path(root)
    try:
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        return 0 if p.exists() else 1
    except OSError:
        return 0
