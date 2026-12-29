"""工具状态唯一事实源：状态持久化 + 事件日志。

UI / 任务预检 / 报告只读这里的状态，不允许各模块各自判断"是否已安装"。
状态语义（只有真推理通过才 READY）：
NOT_INSTALLED / QUEUED / DOWNLOADING / VERIFYING / INSTALLING / PROBING / READY
DEGRADED（可用但走回退）/ FAILED / BLOCKED_LICENSE / INCOMPATIBLE
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from ..atomic import replace_with_retry
from ..paths import (TOOL_HEALTH_LOG, TOOL_INSTALL_LOG, TOOL_LOG_DIR,
                     TOOL_RUNTIME_LOG, TOOL_STATE_FILE, TOOL_UPGRADE_LOG)
from ..error_log import note_swallowed

NOT_INSTALLED = "NOT_INSTALLED"
QUEUED = "QUEUED"
DOWNLOADING = "DOWNLOADING"
VERIFYING = "VERIFYING"
INSTALLING = "INSTALLING"
PROBING = "PROBING"
READY = "READY"
DEGRADED = "DEGRADED"
FAILED = "FAILED"
BLOCKED_LICENSE = "BLOCKED_LICENSE"
INCOMPATIBLE = "INCOMPATIBLE"

ALL_STATES = (NOT_INSTALLED, QUEUED, DOWNLOADING, VERIFYING, INSTALLING, PROBING,
              READY, DEGRADED, FAILED, BLOCKED_LICENSE, INCOMPATIBLE)
USABLE_STATES = (READY, DEGRADED)

STATE_LABELS: dict[str, str] = {
    NOT_INSTALLED: "未安装",
    QUEUED: "排队中",
    DOWNLOADING: "下载中",
    VERIFYING: "校验中",
    INSTALLING: "安装中",
    PROBING: "探活中",
    READY: "已就绪",
    DEGRADED: "降级可用",
    FAILED: "安装失败",
    BLOCKED_LICENSE: "授权受限",
    INCOMPATIBLE: "环境不兼容",
}

LOG_FILES = {
    "install": TOOL_INSTALL_LOG,
    "runtime": TOOL_RUNTIME_LOG,
    "health": TOOL_HEALTH_LOG,
    "upgrade": TOOL_UPGRADE_LOG,
}


def state_label(state: str) -> str:
    return STATE_LABELS.get(state, state)


class ToolRegistry:
    def __init__(self, path: Path | None = None, log_dir: Path | None = None) -> None:
        self._path = Path(path or TOOL_STATE_FILE)
        self._log_dir = Path(log_dir or TOOL_LOG_DIR)
        self._lock = threading.RLock()
        self._records: dict[str, dict] = {}

    # ---------------- 持久化 ----------------
    @property
    def state_path(self) -> Path:
        return self._path

    def load(self) -> dict[str, dict]:
        with self._lock:
            self._records = {}
            try:
                raw = self._path.read_text("utf-8")
                data = json.loads(raw) if raw.strip() else {}
            except FileNotFoundError:
                return self._records
            except (OSError, ValueError) as exc:
                note_swallowed("app/core/tools/tool_registry.py:load", exc)
                return self._records
            items = data.get("tools") if isinstance(data, dict) else None
            if isinstance(items, dict):
                for tool_id, record in items.items():
                    if isinstance(record, dict):
                        self._records[str(tool_id)] = record
            return self._records

    def save(self) -> None:
        with self._lock:
            payload = {"schema": 1, "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "tools": self._records}
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_name(self._path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
            replace_with_retry(str(tmp), str(self._path))

    # ---------------- 读写状态 ----------------
    def get(self, tool_id: str) -> dict:
        with self._lock:
            if tool_id not in self._records:
                self.load()
            return dict(self._records.get(tool_id) or {})

    def state(self, tool_id: str) -> str:
        return str(self.get(tool_id).get("state") or NOT_INSTALLED)

    def set_state(self, tool_id: str, state: str, message: str = "", **extra) -> dict:
        if state not in ALL_STATES:
            raise ValueError(f"非法工具状态：{state}")
        with self._lock:
            if not self._records:
                self.load()
            record = dict(self._records.get(tool_id) or {"tool_id": tool_id})
            record["state"] = state
            record["message"] = str(message or "")
            record["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            record.update({k: v for k, v in extra.items() if v is not None})
            self._records[tool_id] = record
            self.save()
        return record

    def record_files(self, tool_id: str, files: dict[str, dict]) -> None:
        with self._lock:
            if not self._records:
                self.load()
            record = dict(self._records.get(tool_id) or {"tool_id": tool_id})
            record["files"] = files
            self._records[tool_id] = record
            self.save()

    def snapshot(self, status_fn=None) -> list[dict]:
        """给 UI 用的快照；``status_fn(tool_id)`` 可注入实时状态覆盖（预检/探活结果）。"""
        with self._lock:
            if not self._records:
                self.load()
            ids = list(self._records.keys())
        rows: list[dict] = []
        for tool_id in ids:
            record = self.get(tool_id)
            state = str(record.get("state") or NOT_INSTALLED)
            if callable(status_fn):
                try:
                    override = status_fn(tool_id) or {}
                except Exception as exc:
                    note_swallowed("app/core/tools/tool_registry.py:snapshot", exc)
                    override = {}
                if override.get("state"):
                    state = str(override["state"])
                record = {**record, **{k: v for k, v in override.items() if v is not None}}
            rows.append({"tool_id": tool_id, **record,
                         "state": state, "state_label": state_label(state)})
        return sorted(rows, key=lambda r: (r.get("batch") or 99, r["tool_id"]))

    def counts(self) -> dict[str, int]:
        with self._lock:
            if not self._records:
                self.load()
            values = [str(r.get("state") or NOT_INSTALLED) for r in self._records.values()]
        out = {state: values.count(state) for state in ALL_STATES}
        out["total"] = len(values)
        return out

    def usable(self, tool_id: str) -> bool:
        return self.state(tool_id) in USABLE_STATES

    def reset(self, tool_id: str) -> None:
        with self._lock:
            if not self._records:
                self.load()
            self._records[tool_id] = {"tool_id": tool_id, "state": NOT_INSTALLED,
                                      "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
            self.save()

    # ---------------- 日志 ----------------
    def log(self, channel: str, tool_id: str, message: str) -> None:
        path = LOG_FILES.get(channel) or TOOL_INSTALL_LOG
        line = (f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {tool_id} "
                f"{message}\n")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError as exc:
            note_swallowed("app/core/tools/tool_registry.py:log", exc)


_REGISTRY: ToolRegistry | None = None
_REGISTRY_LOCK = threading.Lock()


def registry() -> ToolRegistry:
    global _REGISTRY
    with _REGISTRY_LOCK:
        if _REGISTRY is None:
            _REGISTRY = ToolRegistry()
        return _REGISTRY


def reset_singleton() -> None:
    """测试用：丢弃缓存实例，下次按当前环境变量（HCSP_USER_DATA）重新解析路径。"""
    global _REGISTRY
    with _REGISTRY_LOCK:
        _REGISTRY = None


def state_file_exists() -> bool:
    return os.path.exists(TOOL_STATE_FILE)
