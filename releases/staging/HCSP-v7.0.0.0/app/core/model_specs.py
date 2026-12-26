"""解析"当前实际生效"的模型规格（单一事实来源）。

``SwapEngine.active_spec()`` / ``restore_spec()`` 与耗时估算都从这里取，
避免引擎、设置页、估算器各写一份判断逻辑而漂移。
"""
from __future__ import annotations

from pathlib import Path

from . import models, restore_models, swap_models
from .error_log import note_swallowed


def _entry_family(key: str) -> str:
    try:
        from .model_manager import manager
        return str(manager.entry(key).get("family") or "")
    except Exception:
        return ""


def _active_name(key: str, default_name: str) -> str:
    try:
        from .model_manager import manager
        path = manager.active_path(key)
        if path:
            return Path(path).name
    except Exception as exc:
        note_swallowed('app/core/model_specs.py:27 _active_name', exc)
    item = models.item_by_key(key)
    return item.path.name if item else default_name


def active_swap_spec() -> swap_models.SwapModelSpec | None:
    """当前换脸模型规格；无法识别返回 None（引擎会明确报错）。"""
    return swap_models.spec_for(_active_name("inswapper", "inswapper_128.onnx"),
                               _entry_family("inswapper"))


def active_restore_spec() -> restore_models.RestoreModelSpec | None:
    """当前人脸修复模型规格；无法识别返回 None。"""
    return restore_models.spec_for(_active_name("gfpgan", "gfpgan_1.4.onnx"),
                                   _entry_family("gfpgan"))