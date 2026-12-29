"""工具权重 → 既有模型族的登记桥。

为什么要桥：修复/超分等能力只在 ``model_manager``（``%LOCALAPPDATA%`` 之上的
``Tools`` 前缀）里登记成版本后才能被引擎按版本加载。工具层负责下载/校验/探活，
登记这一步单独放这里，避免 tool_installer 直接依赖 model_manager 的事务细节。

幂等约定：
- 只有注册表状态在 ``USABLE_STATES`` 且运行期文件真实存在时才登记；
- 同一 ``model_version`` 已登记且路径一致 → 不动；
- 默认 ``set_current=False``，不抢用户当前选择的修复模型；用户显式切换才生效。
"""
from __future__ import annotations

from pathlib import Path

from ..error_log import note_swallowed
from . import tool_paths
from .tool_manifest import ToolSpec, all_specs, get as get_spec
from .tool_registry import registry


def _version_path(spec: ToolSpec) -> Path | None:
    for item in spec.files:
        if item.kind == "model":
            path = tool_paths.runtime_target(spec, item)
            if path.is_file():
                return path
    return None


def sync_spec(spec: ToolSpec, *, set_current: bool = False) -> dict:
    """把单个工具的权重登记进模型族；返回 {ok, version, message}。"""
    if not spec.model_key or not spec.model_version:
        return {"ok": False, "version": "", "message": "该工具未声明接入模型族"}
    reg = registry()
    if not reg.usable(spec.tool_id):
        return {"ok": False, "version": "", "message": f"工具状态不可用：{reg.state(spec.tool_id)}"}
    path = _version_path(spec)
    if path is None:
        return {"ok": False, "version": "", "message": "工具权重文件缺失"}
    try:
        from ..model_manager import manager
    except Exception as exc:
        return {"ok": False, "version": "", "message": f"模型管理器不可用：{exc}"}
    version = str(spec.model_version)
    try:
        versions = manager.versions(spec.model_key)
    except Exception as exc:
        return {"ok": False, "version": "", "message": f"读取版本清单失败：{exc}"}
    existing = next((v for v in versions if str(v.get("version")) == version), None)
    if existing is not None:
        entry_path = Path(str(existing.get("path") or ""))
        try:
            same = entry_path.resolve() == path.resolve()
        except OSError as exc:
            note_swallowed("app/core/tools/tool_model_bridge.py:resolve", exc)
            same = False
        if same and str(existing.get("family") or "") == str(spec.model_family or ""):
            if set_current:
                try:
                    manager.swap_model(spec.model_key, version)
                except Exception as exc:
                    note_swallowed("app/core/tools/tool_model_bridge.py:swap", exc)
            return {"ok": True, "version": version, "message": f"已登记（{path.name}）"}
    try:
        manager.register_version(
            spec.model_key, version, path,
            size=path.stat().st_size, family=spec.model_family,
            notes=f"来自工具 {spec.tool_id}（{spec.name_zh}），授权：{spec.license_id}",
            set_current=bool(set_current))
    except Exception as exc:
        return {"ok": False, "version": version,
                "message": f"登记失败：{type(exc).__name__}: {exc}"}
    return {"ok": True, "version": version, "message": f"已登记为 {spec.model_key}/{version}"}


def sync_all(*, set_current: bool = False) -> dict[str, dict]:
    """把当前所有可用且声明了模型族的工具登记一遍（首启/安装后调用）。"""
    out: dict[str, dict] = {}
    for spec in all_specs():
        if spec.model_key:
            out[spec.tool_id] = sync_spec(spec, set_current=set_current)
    return out


def active_for(tool_id: str) -> dict:
    """查询某工具在当前模型族里的登记情况（供 UI 显示“已接入/未接入”）。"""
    spec = get_spec(tool_id)
    if spec is None or not spec.model_key:
        return {"supported": False, "version": "", "current": False, "path": ""}
    try:
        from ..model_manager import manager
        versions = manager.versions(spec.model_key)
        current = str(manager.current(spec.model_key) or "")
    except Exception as exc:
        note_swallowed("app/core/tools/tool_model_bridge.py:active_for", exc)
        return {"supported": True, "version": "", "current": False, "path": "",
                "error": f"{type(exc).__name__}: {exc}"}
    row = next((v for v in versions if str(v.get("version")) == str(spec.model_version)), None)
    return {"supported": True, "version": str(spec.model_version),
            "registered": row is not None,
            "current": str(spec.model_version) == current,
            "path": str((row or {}).get("path") or "")}
