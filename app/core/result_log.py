"""AI 合成结果链路诊断日志（v6.3.2.1）。

每次合成任务使用一个 ``task_id``，把链路各阶段写入
``Logs/result_chain.log``（每行一条 JSON），用于区分：

- 合成没有成功（只有 task_started / synthesis_started，没有 finished）；
- 合成成功但文件没有写入（finished 有 output_path，但 output_file_verified 失败）；
- 文件存在但无法读取（output_image_decoded 失败）；
- 文件可以读取但 Qt 画布没有更新（decoded 成功但 preview_updated 缺失）。

日志字段固定为：``time / task_id / stage / output_path / file_size /
width / height / status / error``，不记录 API Key、密码等秘密信息。
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from .error_log import note_swallowed
from .paths import LOGS_DIR


def new_task_id(prefix: str = "task") -> str:
    """生成一次合成任务的唯一 task_id。"""
    return f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"


def _sanitize(value: object) -> str:
    text = str(value or "")
    try:
        from .secret_store import redact_secrets
        return redact_secrets(text)
    except Exception:
        return text


def log_stage(task_id: str, stage: str, *, output_path: str = "",
              file_size: int = 0, width: int = 0, height: int = 0,
              status: str = "", error: str = "",
              log_path: Path | None = None) -> None:
    """记录结果链路的一个阶段；写日志失败不影响主流程。"""
    record = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "task_id": _sanitize(task_id),
        "stage": str(stage or ""),
        "output_path": _sanitize(output_path),
        "file_size": int(file_size or 0),
        "width": int(width or 0),
        "height": int(height or 0),
        "status": str(status or ""),
        "error": _sanitize(error)[:400],
    }
    try:
        path = Path(log_path) if log_path is not None else (LOGS_DIR / "result_chain.log")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:
        note_swallowed("app/core/result_log.py:log_stage", exc)


def read_stages(task_id: str, log_path: Path | None = None) -> list[dict]:
    """读取某个 task_id 的全部阶段记录（供测试与排障使用）。"""
    path = Path(log_path) if log_path is not None else (LOGS_DIR / "result_chain.log")
    out: list[dict] = []
    try:
        if not path.is_file():
            return out
        for line in path.read_text("utf-8", "ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except Exception:
                continue
            if str(item.get("task_id") or "") == str(task_id or ""):
                out.append(item)
    except Exception as exc:
        note_swallowed("app/core/result_log.py:read_stages", exc)
    return out
