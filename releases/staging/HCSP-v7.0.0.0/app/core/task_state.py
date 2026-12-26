"""任务队列持久化：只保存可序列化的任务描述，不保存引擎会话/线程。

用途：
- 程序异常退出后，下次启动能识别“处理中/排队中”的未完成任务；
- 恢复任务一律标为“已中断”，由用户点“重试”再入队，绝不静默重复执行；
- 已完成/失败/已取消记录保留，供任务页查看。

边界：
- 外部 AI 任务计划、预览帧等上下文可能较大，只保留重试所需字段；
- 引擎对象、QThread、ONNX 会话一律不写入磁盘。
"""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

from .atomic import replace_with_retry
from .jobs import Job, JobOptions
from .paths import TASK_STATE_FILE
from .task_status import ACTIVE, TERMINAL  # noqa: F401  （统一状态定义，保留旧导出）
from .error_log import note_swallowed

_ACTIVE_SET = set(ACTIVE)
_TERMINAL_SET = set(TERMINAL)


def _json_safe(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()
                if str(k) not in {"engine", "_runner", "_callbacks"}}
    return str(value)


def options_to_dict(opts: JobOptions) -> dict:
    return asdict(opts)


def options_from_dict(data: dict | None) -> JobOptions:
    names = {f.name for f in fields(JobOptions)}
    return JobOptions(**{k: v for k, v in (data or {}).items() if k in names})


def job_to_record(job: Job, opts: JobOptions | None = None) -> dict:
    record = {
        "id": job.id, "title": job.title, "kind": job.kind,
        "scene_id": job.scene_id, "status": job.status, "progress": job.progress,
        "message": job.message, "output": job.output, "error": job.error,
        "started": job.started, "finished": job.finished,
        "payload": _json_safe(job.payload), "note": job.note,
        # v6.3.0：优先级随任务一起持久化，重启后仍按原优先级排队
        "priority": int(getattr(job, "priority", 0) or 0),
        # v6.3.1：耗时与历史记录随任务保存，重启后任务页仍可查看
        "duration": round(float(getattr(job, "duration", 0.0) or 0.0), 3),
        "started_ts": float(getattr(job, "started_ts", 0.0) or 0.0),
        "finished_ts": float(getattr(job, "finished_ts", 0.0) or 0.0),
        "history": _json_safe((getattr(job, "history", None) or [])[-50:]),
        # v6.3.2：任务中心与 AI 工作台项目/镜头的关联随任务持久化
        "project_id": str(getattr(job, "project_id", "") or ""),
        "project_path": str(getattr(job, "project_path", "") or ""),
        "shot_ids": [str(x) for x in (getattr(job, "shot_ids", None) or [])][:64],
        "stage": str(getattr(job, "stage", "") or ""),
        "engine": str(getattr(job, "engine", "") or ""),
        "retries": int(getattr(job, "retries", 0) or 0),
    }
    if opts is not None:
        record["options"] = options_to_dict(opts)
    return record


def job_from_record(record: dict) -> tuple[Job, JobOptions]:
    history = record.get("history") or []
    job = Job(
        id=str(record.get("id") or ""), title=str(record.get("title") or ""),
        kind=str(record.get("kind") or "image"), scene_id=str(record.get("scene_id") or ""),
        status=str(record.get("status") or "排队中"), progress=int(record.get("progress") or 0),
        message=str(record.get("message") or ""), output=str(record.get("output") or ""),
        error=str(record.get("error") or ""), started=str(record.get("started") or ""),
        finished=str(record.get("finished") or ""), payload=dict(record.get("payload") or {}),
        note=str(record.get("note") or ""),
        priority=int(record.get("priority") or 0),
        duration=float(record.get("duration") or 0.0),
        started_ts=float(record.get("started_ts") or 0.0),
        finished_ts=float(record.get("finished_ts") or 0.0),
        history=[dict(x) for x in history if isinstance(x, dict)],
        project_id=str(record.get("project_id") or ""),
        project_path=str(record.get("project_path") or ""),
        shot_ids=[str(x) for x in (record.get("shot_ids") or [])],
        stage=str(record.get("stage") or ""),
        engine=str(record.get("engine") or ""),
        retries=int(record.get("retries") or 0))
    return job, options_from_dict(record.get("options") or {})


class JobStateStore:
    """原子写 JSON；读失败返回空，不影响程序启动。"""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path or TASK_STATE_FILE)
        self.load_error = ""

    def mark_load_error(self, message: str) -> None:
        """记录合法 JSON 中存在无法恢复的任务记录，覆盖前需先保全原文件。"""
        self.load_error = str(message or "任务状态记录无法解析")

    def load(self) -> list[dict]:
        self.load_error = ""
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            self.load_error = f"任务状态文件无法读取：{type(exc).__name__}: {exc}"
            note_swallowed("app/core/task_state.py:JobStateStore.load", exc,
                           level="warning")
            return []
        if not isinstance(raw, (dict, list)):
            self.load_error = "任务状态文件顶层类型无效"
            return []
        if isinstance(raw, dict) and "jobs" not in raw:
            self.load_error = "任务状态文件缺少 jobs 字段"
            return []
        rows = raw.get("jobs") if isinstance(raw, dict) else raw
        if rows is None:
            return []
        if not isinstance(rows, list):
            self.load_error = "任务状态文件 jobs 字段不是列表"
            return []
        invalid = sum(not isinstance(row, dict) for row in rows)
        if invalid:
            self.load_error = f"任务状态文件含 {invalid} 条非对象记录"
            note_swallowed("app/core/task_state.py:JobStateStore.load", self.load_error,
                           level="warning")
        return [row for row in rows if isinstance(row, dict)]

    def save(self, jobs: list[Job], options: dict[str, JobOptions],
             keep: int = 120) -> bool:
        rows = []
        for job in (jobs[-keep:] if keep > 0 else []):
            try:
                rows.append(job_to_record(job, options.get(job.id)))
            except Exception as exc:
                note_swallowed("app/core/task_state.py:JobStateStore.save", exc,
                               level="warning")
                return False
        data = {"schema": 1, "jobs": rows}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.load_error and self.path.exists():
                backup = self.path.with_name(
                    f"{self.path.name}.corrupt_{time.strftime('%Y%m%d_%H%M%S')}.bak")
                suffix = 1
                while backup.exists():
                    backup = self.path.with_name(
                        f"{self.path.name}.corrupt_{time.strftime('%Y%m%d_%H%M%S')}_{suffix}.bak")
                    suffix += 1
                shutil.copy2(self.path, backup)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
            replace_with_retry(str(tmp), str(self.path))
            self.load_error = ""
            return True
        except Exception as exc:
            note_swallowed("app/core/task_state.py:JobStateStore.save", exc,
                           level="warning")
            return False

    def archive_interrupted(self) -> None:
        """把退出时仍在运行/排队的任务标成已中断，避免下次误判为正常。"""
        rows = self.load()
        changed = False
        for row in rows:
            if row.get("status") in _ACTIVE_SET:
                row["status"] = "已中断"
                row["message"] = "上次程序退出时未完成；可在任务页点“重试”"
                row["finished"] = row.get("finished") or ""
                changed = True
        if changed:
            try:
                self.save_records(rows)
            except Exception as exc:
                note_swallowed('app/core/task_state.py:146 JobStateStore.archive_interrupted', exc)

    def save_records(self, rows: list[dict]) -> bool:
        """原子保存已归档记录；保留损坏原文件后才允许覆盖。"""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.load_error and self.path.exists():
                backup = self.path.with_name(
                    f"{self.path.name}.corrupt_{time.strftime('%Y%m%d_%H%M%S')}.bak")
                shutil.copy2(self.path, backup)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps({"schema": 1, "jobs": rows},
                                      ensure_ascii=False, indent=2), "utf-8")
            replace_with_retry(str(tmp), str(self.path))
            self.load_error = ""
            return True
        except Exception as exc:
            note_swallowed("app/core/task_state.py:JobStateStore.save_records", exc,
                           level="warning")
            return False
