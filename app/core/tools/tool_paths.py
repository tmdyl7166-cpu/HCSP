"""工具文件落位解析（唯一实现，安装器/探活/UI 共用）。

规则：
- 内嵌资产（``bundled=True``）：``MODELS_DIR/<files_root>/<rel>``，只读、随包；
- 运行时补齐资产：``TOOLS_DIR/<tool_id>/<rel>``（%LOCALAPPDATA%\\HCSP\\Tools）；
- ``transform="pkl_to_npz"`` 的文件：安装后正式文件是 ``<rel>.npz``，原始 pkl 落
  ``Cache/downloads/<tool_id>/`` 仅作来源留档，不参与运行。
"""
from __future__ import annotations

from pathlib import Path

from ..paths import MODELS_DIR, TOOL_DOWNLOAD_DIR, TOOLS_DIR
from .tool_manifest import ToolFile, ToolSpec


def root_for(spec: ToolSpec) -> Path:
    """内嵌资产落 ``Models/<files_root>``；运行时补齐资产落 ``Tools``（rel 自带子目录）。"""
    if spec.bundled:
        return MODELS_DIR / spec.files_root if spec.files_root else MODELS_DIR
    return TOOLS_DIR


def raw_dir(spec: ToolSpec) -> Path:
    """下载临时区（.part/来源 pkl），统一在用户数据目录 Cache/downloads。"""
    return TOOL_DOWNLOAD_DIR / spec.tool_id


def download_target(spec: ToolSpec, item: ToolFile) -> Path:
    """下载/校验用的落盘路径（pkl 转换类先落 raw 区）。"""
    if item.transform:
        return raw_dir(spec) / Path(item.rel).name
    return root_for(spec) / Path(item.rel)


def runtime_target(spec: ToolSpec, item: ToolFile) -> Path:
    """运行期真正加载的文件路径（pkl 转换类为 .npz）。"""
    path = root_for(spec) / Path(item.rel)
    if item.transform == "pkl_to_npz":
        return path.with_suffix(".npz")
    return path


def primary_model(spec: ToolSpec) -> Path | None:
    """第一个 kind=model 的运行期文件；纯算法工具返回 None。"""
    for item in spec.files:
        if item.kind == "model":
            return runtime_target(spec, item)
    return None


def resolved_files(spec: ToolSpec) -> list[tuple[ToolFile, Path]]:
    return [(item, runtime_target(spec, item)) for item in spec.files]
