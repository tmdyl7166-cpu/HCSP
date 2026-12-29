"""工具下载/校验/安装/回滚的唯一入口。

状态推进：QUEUED → DOWNLOADING → VERIFYING → INSTALLING → PROBING → READY
失败一律落 FAILED（带中文原因），授权不满足落 BLOCKED_LICENSE，环境不满足落 INCOMPATIBLE。
"""
from __future__ import annotations

import pickle
import time
from pathlib import Path

import numpy as np

from ..atomic import replace_with_retry
from ..error_log import note_swallowed
from ..paths import MODELS_DIR, TOOLS_DIR, sha256_file
from ..settings import settings
from . import net_download, tool_health_check, tool_paths
from .tool_manifest import LICENSE_OK, ToolFile, ToolSpec
from .tool_registry import (BLOCKED_LICENSE, DOWNLOADING, FAILED, INCOMPATIBLE,
                            INSTALLING, NOT_INSTALLED, PROBING, QUEUED, READY,
                            VERIFYING, registry)

# pkl 转换只允许 numpy 基础结构，避免反序列化任意代码
_ALLOWED_PICKLE = {
    ("numpy.core.multiarray", "_reconstruct"),
    ("numpy.core.multiarray", "scalar"),
    ("numpy", "ndarray"),
    ("numpy", "dtype"),
    ("builtins", "dict"),
    ("builtins", "list"),
    ("builtins", "tuple"),
    ("builtins", "set"),
    ("collections", "OrderedDict"),
}


class _SafeUnpickler(pickle.Unpickler):
    def find_class(self, module, name):  # noqa: D401 - 覆盖基类
        if (module, name) in _ALLOWED_PICKLE:
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"拒绝反序列化：{module}.{name}")


def _safe_load(path: Path):
    with path.open("rb") as fh:
        return _SafeUnpickler(fh).load()


def license_gate(spec: ToolSpec) -> tuple[bool, str]:
    """授权门禁：受限/禁止分发的权重必须由管理员手动解锁才下载。"""
    if spec.license_commercial == LICENSE_OK:
        return True, ""
    if not spec.unlock_setting:
        return True, ""
    try:
        enabled = bool(settings.get(spec.unlock_setting, False))
    except Exception as exc:
        note_swallowed("app/core/tools/tool_installer.py:license_gate", exc)
        enabled = False
    if enabled:
        return True, ""
    return False, (f"{spec.name_zh} 权重授权受限（{spec.license_id}），"
                   f"需在设置页手动开启“{spec.unlock_setting}”后才下载")


def _module_missing(spec: ToolSpec) -> list[str]:
    import importlib.util
    missing = []
    for name in spec.requires_modules:
        if importlib.util.find_spec(name) is None:
            missing.append(name)
    return missing


def component_dir(spec: ToolSpec) -> Path | None:
    if not spec.requires_component:
        return None
    from ..paths import BUNDLE_ROOT, APP_ROOT
    for root in (BUNDLE_ROOT, APP_ROOT):
        candidate = root / spec.requires_component
        if candidate.is_dir():
            return candidate
    return None


def inspect(spec: ToolSpec) -> dict:
    """只读检查：文件存在/体积/哈希/依赖/组件，不下载、不建 Session。"""
    result = {"tool_id": spec.tool_id, "files": [], "missing": [], "size_mismatch": [],
              "hash_mismatch": [], "missing_modules": _module_missing(spec),
              "component": "", "license_blocked": False, "ok": False}
    if spec.requires_component:
        comp = component_dir(spec)
        result["component"] = str(comp or "")
        if comp is None:
            result["missing"].append(f"组件 {spec.requires_component}")
    for item in spec.files:
        path = tool_paths.download_target(spec, item)
        run_path = tool_paths.runtime_target(spec, item)
        entry = {"rel": item.rel, "path": str(run_path), "exists": run_path.is_file()}
        if item.transform and run_path.is_file():
            entry["converted"] = True
        elif not run_path.is_file():
            result["missing"].append(item.rel)
            path = run_path
        result["files"].append(entry)
        if run_path.is_file() and item.size:
            size = run_path.stat().st_size
            entry["size"] = size
            if item.transform:
                # 转换后体积变化属正常，只校验来源 pkl
                raw = tool_paths.download_target(spec, item)
                if raw.is_file() and item.size and raw.stat().st_size != item.size:
                    result["size_mismatch"].append(item.rel)
            elif size != item.size:
                result["size_mismatch"].append(item.rel)
        for rel in result["size_mismatch"]:
            if rel == item.rel:
                entry["size_mismatch"] = True
    gate_ok, gate_msg = license_gate(spec)
    result["license_blocked"] = not gate_ok
    result["license_message"] = gate_msg
    result["ok"] = (not result["missing"] and not result["size_mismatch"]
                    and not result["missing_modules"] and gate_ok)
    return result


def _convert_pkl(item: ToolFile, raw: Path, dst: Path) -> str:
    """pkl → npz（安装期一次转换；只有哈希校验通过的来源才会走到这里）。"""
    try:
        payload = _safe_load(raw)
    except Exception as exc:
        return f"参数反序列化失败：{type(exc).__name__}: {exc}"
    arrays: dict[str, np.ndarray] = {}

    def put(key: str, value) -> None:
        try:
            arr = np.asarray(value)
        except Exception:
            return
        if arr.dtype == object:
            return
        arrays[str(key)] = arr

    if isinstance(payload, dict):
        for key, value in payload.items():
            if isinstance(value, dict):
                for k2, v2 in value.items():
                    put(f"{key}_{k2}", v2)
            else:
                put(key, value)
    elif isinstance(payload, (list, tuple)):
        for idx, value in enumerate(payload):
            put(idx, value)
    else:
        put("data", payload)
    if not arrays:
        return "转换后没有可保存的数值参数"
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp.npz")
    np.savez_compressed(tmp, **arrays)
    try:
        replace_with_retry(str(tmp), str(dst))
    except OSError as exc:
        return f"无法写入 npz：{exc}"
    return ""


def _verify(item: ToolFile, path: Path) -> tuple[bool, str]:
    if not path.is_file():
        return False, "文件不存在"
    if item.size and path.stat().st_size != item.size:
        return False, f"体积不符（期望 {item.size}，实际 {path.stat().st_size}）"
    if item.sha256:
        try:
            actual = sha256_file(path)
        except OSError as exc:
            return False, f"读取失败：{exc}"
        if actual.lower() != item.sha256.lower():
            return False, f"哈希不一致（期望 {item.sha256[:12]}…）"
        return True, "哈希一致"
    return True, "体积正确（未锁定哈希）"


def install(spec: ToolSpec, *, progress=None, cancel=None,
            verify_only: bool = False) -> tuple[bool, str]:
    """下载并安装；``verify_only=True`` 时只校验已有文件（内嵌资产/重装校验）。"""
    reg = registry()
    gate_ok, gate_msg = license_gate(spec)
    if not gate_ok:
        reg.set_state(spec.tool_id, BLOCKED_LICENSE, gate_msg)
        return False, gate_msg
    missing_mods = _module_missing(spec)
    if missing_mods:
        reg.set_state(spec.tool_id, INCOMPATIBLE,
                      f"缺少运行依赖：{', '.join(missing_mods)}")
        return False, f"缺少运行依赖：{', '.join(missing_mods)}"
    reg.set_state(spec.tool_id, QUEUED, "进入安装队列")
    problems: list[str] = []
    for item in spec.files:
        raw_path = tool_paths.download_target(spec, item)
        run_path = tool_paths.runtime_target(spec, item)
        target = run_path if item.transform else raw_path
        exists_ok = run_path.is_file() if item.transform else raw_path.is_file()
        if exists_ok and not item.transform:
            ok, msg = _verify(item, raw_path)
            if not ok:
                reg.set_state(spec.tool_id, VERIFYING, f"{item.rel} 校验失败：{msg}")
                if not verify_only:
                    net_download.quarantine(raw_path)
                else:
                    problems.append(f"{item.rel}: 随包资产校验失败（{msg}）")
                    continue
            else:
                reg.log("install", spec.tool_id, f"{item.rel} 已存在（{msg}）")
                continue
        elif exists_ok and item.transform:
            reg.log("install", spec.tool_id, f"{item.rel} 已转换（{target.name}）")
            continue
        if verify_only or spec.bundled:
            problems.append(f"{item.rel}: 文件缺失（随包资产应由安装器提供）")
            continue
        if reg.state(spec.tool_id) != VERIFYING:
            reg.set_state(spec.tool_id, DOWNLOADING, f"下载 {item.rel}")
        ok, msg = net_download.download_file(
            item.url, raw_path, expected_size=item.size, expected_sha256=item.sha256,
            label=f"{spec.name_zh}/{Path(item.rel).name}", progress=progress,
            cancel=cancel, mirrors=item.mirrors)
        if not ok:
            problems.append(f"{item.rel}: {msg}")
            continue
        if item.transform:
            reg.set_state(spec.tool_id, INSTALLING, f"转换 {item.rel} → npz")
            err = _convert_pkl(item, raw_path, run_path)
            if err:
                problems.append(f"{item.rel}: {err}")
    if problems:
        detail = "；".join(problems)
        reg.set_state(spec.tool_id, FAILED, detail)
        reg.log("install", spec.tool_id, f"安装失败：{detail}")
        return False, detail
    reg.set_state(spec.tool_id, INSTALLING, "文件就绪，开始探活")
    reg.record_files(spec.tool_id, {
        str(tool_paths.runtime_target(spec, item)): {
            "size": (tool_paths.runtime_target(spec, item).stat().st_size
                     if tool_paths.runtime_target(spec, item).is_file() else 0),
            "sha256": item.sha256,
        } for item in spec.files})
    ok, detail, elapsed = tool_health_check.run_probe(spec)
    if not ok:
        reg.set_state(spec.tool_id, FAILED, detail)
        return False, detail
    reg.set_state(spec.tool_id, READY,
                  detail, installed_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                  probe_seconds=elapsed)
    reg.log("install", spec.tool_id, f"安装完成：{detail}")
    if spec.model_key:
        # 权重就绪后登记进既有模型族（幂等，不抢当前选择）；失败不影响工具自身 READY
        try:
            from .tool_model_bridge import sync_spec
            bridged = sync_spec(spec)
            reg.log("install", spec.tool_id, f"模型族登记：{bridged.get('message', '')}")
        except Exception as exc:
            note_swallowed("app/core/tools/tool_installer.py:bridge", exc)
    return True, detail


def uninstall(spec: ToolSpec) -> tuple[bool, str]:
    """删除工具权重（绝不触碰 Models 内嵌资产与用户数据）。"""
    if spec.bundled or spec.files_root == "models":
        return False, "内嵌资产由安装包管理，不提供运行期卸载"
    removed = 0
    for item in spec.files:
        for path in {tool_paths.download_target(spec, item),
                     tool_paths.runtime_target(spec, item)}:
            try:
                if path.is_file() and path.is_relative_to(TOOLS_DIR):
                    path.unlink()
                    removed += 1
            except OSError as exc:
                note_swallowed("app/core/tools/tool_installer.py:uninstall", exc)
    registry().reset(spec.tool_id)
    registry().log("upgrade", spec.tool_id, f"已卸载，删除 {removed} 个文件")
    return True, f"已卸载（删除 {removed} 个文件），Models 内嵌资产与用户数据未改动"


def ensure(spec: ToolSpec, *, progress=None, cancel=None) -> tuple[str, str]:
    """幂等补齐：已 READY 直接返回；否则按 检查→安装→探活 推进。"""
    reg = registry()
    if reg.usable(spec.tool_id):
        return reg.state(spec.tool_id), "已就绪"
    info = inspect(spec)
    if info["license_blocked"]:
        reg.set_state(spec.tool_id, BLOCKED_LICENSE, info.get("license_message", ""))
        return BLOCKED_LICENSE, info.get("license_message", "")
    if not info["ok"] and (not spec.files or spec.bundled):
        # 内嵌资产缺失：只能提示重装，不联网偷补
        msg = "；".join(info["missing"] + info["size_mismatch"]) or "资产不完整"
        reg.set_state(spec.tool_id, FAILED, msg)
        return FAILED, msg
    ok, detail = install(spec, progress=progress, cancel=cancel)
    return (READY if ok else reg.state(spec.tool_id)), detail


def reset_state(spec: ToolSpec) -> None:
    registry().set_state(spec.tool_id, NOT_INSTALLED, "状态已重置")


def models_dir() -> Path:
    return MODELS_DIR
