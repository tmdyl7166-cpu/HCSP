"""可选工具适配器：统一 Session 构建与就绪判断。

所有适配器都不在导入期加载 onnxruntime / 权重，只在真正调用时惰性创建，
保证未安装、未下载、依赖缺失时主程序照常启动。
"""
from __future__ import annotations

from pathlib import Path

from .. import tool_paths
from ..tool_manifest import get as get_spec
from ..tool_registry import registry


def tool_ready(tool_id: str) -> bool:
    spec = get_spec(tool_id)
    return bool(spec) and registry().usable(tool_id)


def model_path(tool_id: str) -> Path | None:
    spec = get_spec(tool_id)
    if spec is None:
        return None
    return tool_paths.primary_model(spec)


def session(path: Path):
    import onnxruntime as ort

    from ...model_manager import build_session_options, runtime_from_settings
    so = build_session_options(runtime_from_settings())
    return ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
