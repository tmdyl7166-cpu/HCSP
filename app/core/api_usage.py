"""API 用量统计（Phase D）：请求量 / Token / 任务量，持久化到 ``Logs/api_usage.json``。

- 只记录计数与脱敏后的最后错误摘要，**绝不记录密钥原文**；
- 写入使用临时文件 + 原子替换，读取失败时返回空快照，不影响主流程；
- 按供应商 key（YL1API…YL5API）汇总，并提供文字摘要给界面/工具展示。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

from .paths import LOGS_DIR

FILE_NAME = "api_usage.json"
_LOCK = threading.Lock()
_SECRET_RE = re.compile(r"(?i)(bearer|token|api[_-]?key|key)\s*[=:]?\s*[A-Za-z0-9\-_.]{6,}")
_EMPTY = {"requests": 0, "ok": 0, "failed": 0, "tokens_in": 0, "tokens_out": 0,
          "tasks": 0, "last_error": "", "last_at": ""}


def usage_path():
    return LOGS_DIR / FILE_NAME


def _sanitize(text: str) -> str:
    value = _SECRET_RE.sub(r"\1 ***", str(text or ""))
    return re.sub(r"\s+", " ", value).strip()[:200]


def _load() -> dict:
    path = usage_path()
    try:
        if not path.is_file():
            return {"schema": 1, "updated": "", "providers": {}}
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("providers"), dict):
            return data
    except Exception:
        pass
    return {"schema": 1, "updated": "", "providers": {}}


def _save(data: dict) -> None:
    path = usage_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def _num(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def record(provider_key: str, *, kind: str = "request", ok: bool = True,
           prompt_tokens: int = 0, completion_tokens: int = 0,
           task: bool = False, error: str = "") -> dict:
    """记录一次 API 调用；返回该供应商的最新计数快照。"""
    key = str(provider_key or "").strip() or "unknown"
    with _LOCK:
        data = _load()
        providers = data.setdefault("providers", {})
        row = dict(_EMPTY)
        row.update(providers.get(key) or {})
        row["requests"] = _num(row.get("requests")) + 1
        if ok:
            row["ok"] = _num(row.get("ok")) + 1
        else:
            row["failed"] = _num(row.get("failed")) + 1
            row["last_error"] = _sanitize(error)
        row["tokens_in"] = _num(row.get("tokens_in")) + _num(prompt_tokens)
        row["tokens_out"] = _num(row.get("tokens_out")) + _num(completion_tokens)
        if task:
            row["tasks"] = _num(row.get("tasks")) + 1
        row["last_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        row["last_kind"] = str(kind or "request")
        providers[key] = row
        data["updated"] = row["last_at"]
        _save(data)
        return dict(row)


def snapshot() -> dict:
    """全部供应商用量快照（含合计）。"""
    with _LOCK:
        data = _load()
    providers = {}
    totals = dict(_EMPTY)
    for key, row in (data.get("providers") or {}).items():
        clean = dict(_EMPTY)
        for field in ("requests", "ok", "failed", "tokens_in", "tokens_out", "tasks"):
            clean[field] = _num((row or {}).get(field))
        clean["last_error"] = str((row or {}).get("last_error") or "")
        clean["last_at"] = str((row or {}).get("last_at") or "")
        clean["last_kind"] = str((row or {}).get("last_kind") or "")
        providers[key] = clean
        for field in ("requests", "ok", "failed", "tokens_in", "tokens_out", "tasks"):
            totals[field] += clean[field]
    return {"schema": 1, "updated": str(data.get("updated") or ""),
            "providers": providers, "totals": totals}


def provider_usage(provider_key: str) -> dict:
    row = snapshot()["providers"].get(str(provider_key or ""))
    return row if row else dict(_EMPTY)


def reset(provider_key: str = "") -> None:
    """清空某个供应商或全部用量记录。"""
    with _LOCK:
        data = _load()
        if provider_key:
            (data.get("providers") or {}).pop(provider_key, None)
            data["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        else:
            data = {"schema": 1, "updated": time.strftime("%Y-%m-%dT%H:%M:%S"), "providers": {}}
        _save(data)


def summary_line(provider_key: str) -> str:
    row = provider_usage(provider_key)
    if not row.get("requests"):
        return "尚无调用记录"
    text = (f"请求 {row['requests']} 次（成功 {row['ok']} / 失败 {row['failed']}）· "
            f"Token 输入 {row['tokens_in']} / 输出 {row['tokens_out']} · 任务 {row['tasks']}")
    if row.get("last_error"):
        text += f" · 最近错误：{row['last_error']}"
    return text


def reset_cache_for_tests() -> None:
    """兼容测试清理的别名。"""
    reset()