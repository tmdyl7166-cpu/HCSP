"""首次启动后台补齐：扫描 → 入队 → 下载/校验/安装/探活 → 状态回传。

约束：
- 不阻塞 UI：调用方在主窗口 show() 之后延时启动，本模块自己起线程/入队；
- 与 AI 大模型安装共用 ``download_coordinator`` 的同一把串行锁，避免首启同时拉多个 GB；
- 任一工具失败只影响自己，核心换脸链路在无网/缺工具时照常可用。
"""
from __future__ import annotations

import threading
import time

from ..error_log import note_swallowed
from ..paths import user_data_root_writable
from ..settings import settings
from . import tool_installer
from .download_coordinator import coordinator
from .tool_manifest import TOOL_SPECS, ToolSpec
from .tool_registry import (FAILED, QUEUED, READY, registry)

# tool_id → 设置开关（为空表示无开关、始终允许）
ENABLE_KEYS: dict[str, str] = {
    "bisenet": "",
    "mediapipe": "tools_mediapipe_enabled",
    "codeformer": "tools_codeformer_enabled",
    "modnet": "tools_modnet_enabled",
    "realesrgan": "tools_realesrgan_enabled",
    "nafnet": "tools_nafnet_enabled",
    "three_ddfa": "tools_three_ddfa_enabled",
    "pyramid_blender": "pyramid_blend",
    "dis_flow": "dis_flow_enabled",
    "bytetrack": "bytetrack_enabled",
}


def tool_enabled(spec: ToolSpec) -> bool:
    key = ENABLE_KEYS.get(spec.tool_id, "")
    if not key:
        return True
    try:
        value = settings.get(key, True)
    except Exception as exc:
        note_swallowed("app/core/tools/tool_bootstrap.py:tool_enabled", exc)
        return False
    if isinstance(value, str):
        return value.strip().lower() not in ("off", "false", "0", "no", "")
    return bool(value)


class ToolBootstrapService:
    def __init__(self, progress=None, on_change=None) -> None:
        self._progress = progress
        self._on_change = on_change
        self._lock = threading.Lock()
        self._started = False
        self._queue: list[str] = []
        self._done: dict[str, str] = {}

    # ---------------- 对外 ----------------
    def pending(self) -> list[str]:
        return list(self._queue)

    def results(self) -> dict[str, str]:
        return dict(self._done)

    def plan(self) -> list[ToolSpec]:
        """按批次给出本次需要补齐的工具（跳过内嵌、纯算法、被关闭、授权受限）。"""
        out: list[ToolSpec] = []
        for spec in TOOL_SPECS:
            if not tool_enabled(spec):
                continue
            if spec.bundled or not spec.files:
                continue
            out.append(spec)
        return sorted(out, key=lambda s: (s.batch, TOOL_SPECS.index(s)))

    def start(self, delay: float = 0.0) -> list[str]:
        """入队并返回队列（立即返回，不阻塞调用线程）。"""
        with self._lock:
            if self._started:
                return list(self._queue)
            self._started = True
        if delay > 0:
            time.sleep(delay)
        if not self._should_auto():
            return []
        if not user_data_root_writable():
            registry().log("install", "bootstrap", "用户数据目录不可写，跳过自动补齐")
            return []
        queued: list[str] = []
        for spec in self.plan():
            key = f"tool:{spec.tool_id}"
            accepted = coordinator().submit(
                key, (lambda s=spec: self._run_one(s)), priority=spec.batch,
                on_done=(lambda result, error, s=spec: self._finish(s, result, error)))
            if accepted:
                queued.append(spec.tool_id)
                registry().set_state(spec.tool_id, QUEUED, "已入队等待补齐")
        self._queue = queued
        registry().log("install", "bootstrap",
                       f"自动补齐入队 {len(queued)} 项：{', '.join(queued) or '无'}")
        return queued

    def ensure_all_missing(self) -> dict[str, str]:
        """阻塞式补齐（测试/手动修复用）；返回 tool_id → 结束状态。"""
        out: dict[str, str] = {}
        for spec in self.plan():
            state, message = tool_installer.ensure(spec, progress=self._progress)
            out[spec.tool_id] = state
            if self._on_change is not None:
                self._safe_change(spec.tool_id, state, message)
        return out

    # ---------------- 内部 ----------------
    def _should_auto(self) -> bool:
        try:
            return bool(settings.get("tools_auto_install", True))
        except Exception as exc:
            note_swallowed("app/core/tools/tool_bootstrap.py:_should_auto", exc)
            return False

    def _run_one(self, spec: ToolSpec) -> tuple[str, str]:
        # 队列工作线程持有全局串行锁，此处不得再取锁（Semaphore 不可重入）
        return tool_installer.ensure(spec, progress=self._progress)

    def _finish(self, spec: ToolSpec, result, error: BaseException | None) -> None:
        if error is not None:
            state, message = FAILED, f"{type(error).__name__}: {error}"
            registry().set_state(spec.tool_id, state, message)
        elif isinstance(result, tuple) and len(result) == 2:
            state, message = str(result[0]), str(result[1])
        else:
            state, message = registry().state(spec.tool_id), "补齐结束"
        self._done[spec.tool_id] = state
        self._safe_change(spec.tool_id, state, message)
        registry().log("install", spec.tool_id, f"补齐结束 state={state} {message}")

    def _safe_change(self, tool_id: str, state: str, message: str) -> None:
        if self._on_change is None:
            return
        try:
            self._on_change(tool_id, state, message)
        except Exception as exc:
            note_swallowed("app/core/tools/tool_bootstrap.py:_safe_change", exc)


_SERVICE: ToolBootstrapService | None = None
_SERVICE_LOCK = threading.Lock()


def service(progress=None, on_change=None) -> ToolBootstrapService:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None or (on_change is not None and _SERVICE._on_change is None):
            _SERVICE = ToolBootstrapService(progress=progress, on_change=on_change)
        return _SERVICE


def reset_singleton() -> None:
    global _SERVICE
    with _SERVICE_LOCK:
        _SERVICE = None


def status_summary() -> dict:
    reg = registry()
    return {"counts": reg.counts(), "states": {
        spec.tool_id: reg.state(spec.tool_id) for spec in TOOL_SPECS},
        "ready": sum(1 for s in TOOL_SPECS if reg.state(s.tool_id) == READY)}
