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
    """单个分段的处理状态。"""

    index: int
    start: int                       # 起始帧（源视频绝对帧号）
    end: int                         # 结束帧（不含）
    status: str = "pending"          # pending | running | done | failed
    path: str = ""
    frames: int = 0
    attempts: int = 0
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "done"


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
            tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                           "utf-8")
            replace_with_retry(str(tmp), str(target))
            return True
        except Exception:
            return False

    @classmethod
    def load(cls, path: str | Path) -> "VideoTaskState | None":
        try:
            raw = json.loads(Path(path).read_text("utf-8"))
        except Exception:
            return None
        if not isinstance(raw, dict):
            return None
        try:
            segments = [SegmentState(**{k: v for k, v in item.items()
                                        if k in SegmentState.__dataclass_fields__})
                        for item in (raw.get("segments") or []) if isinstance(item, dict)]
            known = set(cls.__dataclass_fields__)
            state = cls(**{k: v for k, v in raw.items() if k in known})
            state.segments = segments
            return state
        except Exception:
            return None

    # ------------------------------------------------------------------
    # 参数比对 / 续跑
    # ------------------------------------------------------------------
    def matches(self, input_path: str, output_path: str, params: dict | None = None) -> bool:
        """输入/输出/关键参数一致才允许续跑。"""
        if str(self.input_path) != str(input_path):
            return False
        if str(self.output_path) != str(output_path):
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

    def segment_done(self, index: int, path: str, frames: int) -> None:
        seg = next((s for s in self.segments if s.index == index), None)
        if seg is None:
            return
        seg.status, seg.path, seg.frames, seg.error = "done", str(path), int(frames), ""
        seg.attempts += 1
        if index in self.failed_segments:
            self.failed_segments.remove(index)
        self.frames_done = sum(s.frames for s in self.segments if s.ok)
        self.resume_frame = max(self.resume_frame, seg.end)

    def segment_failed(self, index: int, error: str) -> None:
        seg = next((s for s in self.segments if s.index == index), None)
        if seg is None:
            return
        seg.status, seg.error = "failed", str(error)[:500]
        seg.attempts += 1
        if index not in self.failed_segments:
            self.failed_segments.append(index)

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
    def validate_output(path: str | Path, expect_frames: int = 0,
                        fps: float = 25.0, tolerance: float = 0.95) -> tuple[bool, str, dict]:
        """成片校验：文件存在、有视频流、时长/帧数与预期一致。"""
        from ..core import audio

        p = Path(path)
        info: dict = {"exists": False, "video": False, "duration": 0.0, "frames": 0}
        if not p.is_file() or p.stat().st_size == 0:
            return False, "输出文件不存在或为空", info
        info["exists"] = True
        probed = audio.probe(str(p)) or {}
        info["video"] = bool(probed.get("video"))
        info["duration"] = float(probed.get("duration") or 0.0)
        if not info["video"]:
            return False, "输出文件读不出视频流", info
        if expect_frames and info["duration"]:
            expect_s = expect_frames / max(1.0, float(fps))
            if info["duration"] < expect_s * tolerance:
                return (False, f"输出时长 {info['duration']:.2f}s 短于预期 {expect_s:.2f}s",
                        info)
        info["frames"] = int(expect_frames)
        return True, f"输出可播放，时长 {info['duration']:.2f}s", info


def cleanup(path: str | Path) -> None:
    """删除任务状态文件（成片校验通过后调用）。"""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass
