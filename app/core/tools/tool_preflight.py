"""任务预检：执行前确认本次计划需要的工具是否可用，给出 ready/fallback/waiting。

用法（图片/视频任务入口）：
    plan_tools = ["bisenet", "mediapipe"]
    pre = tool_preflight.check(plan_tools)
    if pre["waiting"]:
        # 记 WAITING_TOOLS，任务可恢复；不要硬跑
        ...
"""
from __future__ import annotations

from ..error_log import note_swallowed
from . import tool_installer
from .tool_manifest import get as get_spec
from .tool_registry import FAILED, NOT_INSTALLED, QUEUED, registry


def check(tool_ids) -> dict:
    reg = registry()
    ready: list[str] = []
    fallback: list[str] = []
    waiting: list[str] = []
    unknown: list[str] = []
    details: dict[str, str] = {}
    for tool_id in tool_ids:
        spec = get_spec(tool_id)
        if spec is None:
            unknown.append(str(tool_id))
            continue
        state = reg.state(tool_id)
        if reg.usable(tool_id):
            ready.append(tool_id)
            details[tool_id] = state
            continue
        if spec.fallback:
            fallback.append(tool_id)
            details[tool_id] = f"{state} → 回退：{spec.fallback}"
        else:
            waiting.append(tool_id)
            details[tool_id] = state
    return {"ready": ready, "fallback": fallback, "waiting": waiting,
            "unknown": unknown, "details": details,
            "ok": not waiting and not unknown}


def ensure_async(tool_ids) -> list[str]:
    """把缺失且允许自动安装的工具入队（不阻塞）；返回已入队的工具。"""
    from .download_coordinator import coordinator
    from .tool_bootstrap import tool_enabled

    accepted: list[str] = []
    for tool_id in tool_ids:
        spec = get_spec(tool_id)
        if spec is None or spec.bundled or not spec.files:
            continue
        if registry().usable(tool_id):
            continue
        if not tool_enabled(spec):
            continue
        key = f"tool:{tool_id}"
        if coordinator().submit(key, (lambda s=spec: tool_installer.ensure(s)),
                                priority=spec.batch):
            registry().set_state(tool_id, QUEUED, "任务预检触发入队")
            accepted.append(tool_id)
    return accepted


def waiting_state() -> dict:
    """给任务状态机用的最小描述（WAITING_TOOLS / RESUMABLE 由调用方落盘）。"""
    reg = registry()
    ids = _ids()
    return {"pending": [sid for sid in ids
                        if reg.state(sid) in (QUEUED, NOT_INSTALLED)],
            "failed": [sid for sid in ids if reg.state(sid) == FAILED]}


def _ids() -> list[str]:
    try:
        from .tool_manifest import TOOL_SPECS
        return [spec.tool_id for spec in TOOL_SPECS]
    except Exception as exc:
        note_swallowed("app/core/tools/tool_preflight.py:_ids", exc)
        return []


def describe(tool_id: str) -> str:
    reg = registry()
    spec = get_spec(tool_id)
    if spec is None:
        return f"{tool_id}: 未注册"
    state = reg.state(tool_id)
    if state == NOT_INSTALLED:
        return f"{spec.name_zh}: 未安装（回退：{spec.fallback or '无'}）"
    return f"{spec.name_zh}: {state}"
