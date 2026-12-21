"""多镜头任务管理（v6.3.0 §5.3）：把视频拆成镜头并逐镜头追踪状态。

每个镜头记录：

    镜头 ID / 起止位置（帧与秒） / 素材来源 / 目标要求 /
    使用工具 / 执行状态 / 质量结果 / 返工次数

数据来源：AI 视频流水线已经把成片切成 ``segments``（每片含 index/start/end/frames/path），
本模块把它们映射成镜头表，并支持：
- 从分段表重建（``from_segments``）——与现有流水线零耦合，不改变执行逻辑；
- 状态流转（pending → running → done / failed / reworked）；
- 记录质量结果与返工原因；
- 落盘/读取（JSON），随任务状态一起保存，便于报告与断点恢复。
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

SHOT_STATUSES = ("pending", "running", "done", "failed", "reworked", "skipped")
STATUS_LABELS_CN = {
    "pending": "待处理",
    "running": "处理中",
    "done": "已完成",
    "failed": "失败",
    "reworked": "已返工",
    "skipped": "已跳过",
}


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class Shot:
    """一个镜头（视频分段）的全部追踪信息（v6.3.1 补充镜头级参数/评分/返工历史）。"""

    id: str
    index: int
    start_frame: int
    end_frame: int
    fps: float = 25.0
    source: str = ""
    requirement: str = ""
    tool: str = ""
    status: str = "pending"
    quality: dict = field(default_factory=dict)
    score: float = 0.0
    rework_count: int = 0
    attempts: int = 0
    output: str = ""
    error: str = ""
    # v6.3.1：每个镜头独立保存参数与返工历史（不互相覆盖）
    params: dict = field(default_factory=dict)
    rework_history: list[dict] = field(default_factory=list)
    updated: str = field(default_factory=_now)

    @property
    def frames(self) -> int:
        return max(0, int(self.end_frame) - int(self.start_frame))

    @property
    def start_s(self) -> float:
        return round(int(self.start_frame) / max(1.0, float(self.fps)), 3)

    @property
    def end_s(self) -> float:
        return round(int(self.end_frame) / max(1.0, float(self.fps)), 3)

    @property
    def ok(self) -> bool:
        return self.status in ("done", "reworked")

    @property
    def status_label(self) -> str:
        return STATUS_LABELS_CN.get(self.status, self.status)

    def as_dict(self) -> dict:
        data = asdict(self)
        data.update({"frames": self.frames, "start_s": self.start_s,
                     "end_s": self.end_s, "ok": self.ok,
                     "status_label": self.status_label})
        return data


class ShotPlan:
    """镜头表：按 index 有序，支持状态流转、质量/返工记录与落盘。"""

    def __init__(self, shots: list[Shot] | None = None, *, fps: float = 25.0,
                 total_frames: int = 0, source: str = "", requirement: str = "",
                 tool: str = "") -> None:
        self.shots: list[Shot] = sorted(list(shots or []), key=lambda s: s.index)
        self.fps = max(1.0, float(fps or 25.0))
        self.total_frames = int(total_frames or 0)
        self.source = str(source or "")
        self.requirement = str(requirement or "")
        self.tool = str(tool or "")
        self.updated = _now()

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    @classmethod
    def from_segments(cls, segments: list[dict], *, fps: float = 25.0,
                      source: str = "", requirement: str = "",
                      tool: str = "", total_frames: int = 0,
                      params: dict | None = None) -> "ShotPlan":
        """把流水线分段表转成镜头表（缺失字段按安全默认值处理）。

        v6.3.1：分段里带的镜头级字段（质量/评分/失败原因/返工次数/独立参数）
        会被保留下来，而不是在重建镜头表时被丢掉。
        """
        shots: list[Shot] = []
        for i, seg in enumerate(segments or [], start=1):
            if not isinstance(seg, dict):
                continue
            index = int(seg.get("index") or i)
            start = int(seg.get("start") or 0)
            end = int(seg.get("end") or (start + int(seg.get("frames") or 0)))
            path = str(seg.get("path") or "")
            status = "done" if path else "pending"
            if str(seg.get("status") or "") in ("failed", "pending", "running"):
                status = str(seg.get("status"))
            shots.append(Shot(
                id=f"shot_{index:04d}", index=index, start_frame=start,
                end_frame=end, fps=fps,
                source=str(seg.get("source") or source),
                requirement=str(seg.get("requirement") or requirement),
                tool=str(seg.get("tool") or tool), status=status, output=path,
                quality=dict(seg.get("quality") or {}),
                score=float(seg.get("score") or 0.0),
                rework_count=int(seg.get("rework_count") or 0),
                attempts=int(seg.get("attempts") or 0),
                error=str(seg.get("error") or ""),
                params=dict(seg.get("params") or (params or {}))))
        plan = cls(shots, fps=fps, total_frames=total_frames, source=source,
                   requirement=requirement, tool=tool)
        if plan.total_frames <= 0 and shots:
            plan.total_frames = max(s.end_frame for s in shots)
        return plan

    def preserve_from(self, previous: "ShotPlan | None") -> int:
        """把上一版镜头表里的质量/返工/参数按 index 回填到当前表。

        用于“分段表重建镜头表”时不丢失已有的返工记录与质量结论；
        返回被回填的镜头数。
        """
        if previous is None:
            return 0
        by_index = {int(s.index): s for s in previous.shots}
        merged = 0
        for shot in self.shots:
            old = by_index.get(int(shot.index))
            if old is None:
                continue
            if old.quality and not shot.quality:
                shot.quality = dict(old.quality)
            if old.score and not shot.score:
                shot.score = float(old.score)
            if old.rework_count:
                shot.rework_count = max(int(shot.rework_count), int(old.rework_count))
            if old.rework_history and not shot.rework_history:
                shot.rework_history = [dict(x) for x in old.rework_history]
            if old.params and not shot.params:
                shot.params = dict(old.params)
            if old.requirement and not shot.requirement:
                shot.requirement = old.requirement
            merged += 1
        return merged

    def add(self, start_frame: int, end_frame: int, **kwargs) -> Shot:
        index = (max((s.index for s in self.shots), default=0)) + 1
        shot = Shot(id=f"shot_{index:04d}", index=index, start_frame=start_frame,
                    end_frame=end_frame, fps=kwargs.pop("fps", self.fps),
                    source=kwargs.pop("source", self.source),
                    requirement=kwargs.pop("requirement", self.requirement),
                    tool=kwargs.pop("tool", self.tool), **kwargs)
        self.shots.append(shot)
        self.shots.sort(key=lambda s: s.index)
        return shot

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get(self, shot_id: str) -> Shot | None:
        return next((s for s in self.shots if s.id == shot_id), None)

    def by_index(self, index: int) -> Shot | None:
        return next((s for s in self.shots if s.index == int(index)), None)

    def pending(self) -> list[Shot]:
        return [s for s in self.shots if s.status in ("pending", "running")]

    def failed(self) -> list[Shot]:
        return [s for s in self.shots if s.status == "failed"]

    def shot_at_frame(self, frame: int) -> Shot | None:
        for s in self.shots:
            if s.start_frame <= frame < s.end_frame:
                return s
        return None

    def stats(self) -> dict:
        ok_shots = [s for s in self.shots if s.ok]
        return {
            "total": len(self.shots),
            "done": sum(1 for s in self.shots if s.status == "done"),
            "reworked": sum(1 for s in self.shots if s.status == "reworked"),
            "failed": sum(1 for s in self.shots if s.status == "failed"),
            "pending": sum(1 for s in self.shots if s.status in ("pending", "running")),
            "frames": sum(s.frames for s in self.shots),
            "rework_total": sum(s.rework_count for s in self.shots),
            "avg_score": round(sum(float(s.score) for s in ok_shots)
                               / max(1, len(ok_shots)), 4),
            "fps": self.fps,
            "total_frames": self.total_frames,
        }

    # ------------------------------------------------------------------
    # 状态流转
    # ------------------------------------------------------------------
    def _touch(self, shot: Shot) -> None:
        shot.updated = _now()
        self.updated = shot.updated

    def mark(self, shot_id: str, status: str, *, output: str = "",
             error: str = "") -> bool:
        shot = self.get(shot_id)
        if shot is None or status not in SHOT_STATUSES:
            return False
        shot.status = status
        shot.attempts += 1
        if output:
            shot.output = str(output)
        if error:
            shot.error = str(error)[:500]
        elif status in ("done", "reworked"):
            shot.error = ""
        self._touch(shot)
        return True

    def record_quality(self, shot_id: str, quality: dict,
                       score: float | None = None) -> bool:
        shot = self.get(shot_id)
        if shot is None:
            return False
        shot.quality = dict(quality or {})
        if score is not None:
            shot.score = round(max(0.0, min(1.0, float(score))), 4)
        self._touch(shot)
        return True

    def record_rework(self, shot_id: str, reason: str) -> bool:
        """记录一次返工：次数 +1，状态标为已返工，并写入返工历史。"""
        shot = self.get(shot_id)
        if shot is None:
            return False
        shot.rework_count += 1
        shot.status = "reworked"
        shot.error = ""
        shot.rework_history.append({"time": _now(), "attempt": int(shot.rework_count),
                                    "reason": str(reason)[:300]})
        if len(shot.rework_history) > 50:
            del shot.rework_history[:25]
        shot.quality = {**(shot.quality or {}), "last_rework_reason": str(reason)[:300]}
        self._touch(shot)
        return True

    def set_requirement(self, shot_id: str, requirement: str = "",
                        params: dict | None = None) -> bool:
        """给单个镜头单独保存需求与参数（不覆盖其它镜头）。"""
        shot = self.get(shot_id)
        if shot is None:
            return False
        if requirement:
            shot.requirement = str(requirement)[:500]
        if params is not None:
            shot.params = dict(params or {})
        self._touch(shot)
        return True

    def split(self, index: int, frame: int) -> list[Shot]:
        """把一个镜头在第 frame 帧处拆成两个镜头（多镜头任务最小编辑能力）。

        两个新镜头保留原镜头的需求/参数/来源；原镜头被替换，index 顺延重排。
        """
        shot = self.by_index(index)
        if shot is None or not (int(shot.start_frame) < int(frame) < int(shot.end_frame)):
            return []
        left = Shot(id=shot.id, index=shot.index, start_frame=shot.start_frame,
                    end_frame=int(frame), fps=shot.fps, source=shot.source,
                    requirement=shot.requirement, tool=shot.tool,
                    params=dict(shot.params), status="pending")
        right = Shot(id="", index=shot.index + 1, start_frame=int(frame),
                     end_frame=shot.end_frame, fps=shot.fps, source=shot.source,
                     requirement=shot.requirement, tool=shot.tool,
                     params=dict(shot.params), status="pending")
        rebuilt: list[Shot] = []
        for s in self.shots:
            if s.index == shot.index:
                rebuilt.extend([left, right])
            elif s.index > shot.index:
                s.index += 1
                rebuilt.append(s)
            else:
                rebuilt.append(s)
        rebuilt.sort(key=lambda s: s.index)
        for i, s in enumerate(rebuilt, start=1):
            s.index = i
            s.id = f"shot_{i:04d}"
        self.shots = rebuilt
        self.updated = _now()
        return [s for s in self.shots if s.start_frame == left.start_frame
                or s.start_frame == right.start_frame]

    # ------------------------------------------------------------------
    # 落盘
    # ------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {"schema": 1, "fps": self.fps, "total_frames": self.total_frames,
                "source": self.source, "requirement": self.requirement,
                "tool": self.tool, "updated": self.updated,
                "stats": self.stats(),
                "shots": [s.as_dict() for s in self.shots]}

    @classmethod
    def from_dict(cls, data: dict) -> "ShotPlan":
        if not isinstance(data, dict):
            data = {}
        known = set(Shot.__dataclass_fields__)
        shots: list[Shot] = []
        for item in data.get("shots") or []:
            if not isinstance(item, dict):
                continue
            try:
                shots.append(Shot(**{k: v for k, v in item.items() if k in known}))
            except Exception:
                continue

        def _num(value, default: float) -> float:
            try:
                return float(value)
            except (TypeError, ValueError):
                return default

        return cls(shots, fps=_num(data.get("fps"), 25.0),
                   total_frames=int(_num(data.get("total_frames"), 0)),
                   source=str(data.get("source") or ""),
                   requirement=str(data.get("requirement") or ""),
                   tool=str(data.get("tool") or ""))

    def save(self, path: str | Path) -> bool:
        try:
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                         "utf-8")
            return True
        except Exception:
            return False

    @classmethod
    def load(cls, path: str | Path) -> "ShotPlan | None":
        try:
            raw = json.loads(Path(path).read_text("utf-8"))
        except Exception:
            return None
        return cls.from_dict(raw) if isinstance(raw, dict) else None
