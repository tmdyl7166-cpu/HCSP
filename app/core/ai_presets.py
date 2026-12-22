"""基础分析 AI 预设：llama.cpp + Qwen3-VL-2B（v6.0.0）。

v6.0.0 起彻底移除 Ollama：基础分析 AI 固定为 llama.cpp 本地推理的
Qwen3-VL-2B（GGUF 量化模型），首次启动自动安装到 ``Models/llama/``。
本模块只登记这个预设的体积、硬件门槛与兼容判定，界面据此展示
「是否已安装 / 能否安装 / 可用性」，不触发真实下载。

注意：
- 模型不随安装包内置（约 1.11 GB），由程序内置下载器按需下载；
- 下载失败不影响程序启动，AI 自动工作台会提示「基础分析 AI 未就绪」；
- 所有下载与推理都在本机完成，不上传素材到云端。
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from .hardware import HardwareProfile, detect
from .paths import MODELS_DIR

# 1 GB = 1024^3，界面与磁盘检查使用同一口径
GB = 1073741824

# llama.cpp 模型目录（与 app/ai/llama_cpp_client.py 保持一致）
LLAMA_MODELS_DIR = MODELS_DIR / "llama"
QWEN3_VL_2B_FILENAME = "Qwen3VL-2B-Instruct-Q4_K_M.gguf"


@dataclass(frozen=True)
class LocalModelPreset:
    key: str
    name: str
    tier: str
    tag: str
    size_min_gb: float
    size_max_gb: float
    context: str
    capabilities: str
    min_ram_gb: float
    note: str
    platforms: tuple[str, ...] = ("windows", "macos", "linux")

    @property
    def size_text(self) -> str:
        if abs(self.size_max_gb - self.size_min_gb) < 0.05:
            return f"{self.size_max_gb:.1f} GB"
        return f"{self.size_min_gb:.1f}–{self.size_max_gb:.1f} GB"

    @property
    def required_free_gb(self) -> float:
        """下载前至少要留出的空间：模型体积上限 + 25%（临时文件与解包余量）。"""
        return round(self.size_max_gb * 1.25, 1)

    @property
    def windows_supported(self) -> bool:
        return "windows" in self.platforms

    @property
    def config_label(self) -> str:
        """界面展示名（不暴露底层文件名）。"""
        return f"基础分析 AI（{self.name} · llama.cpp）"


# v6.0.0：基础分析 AI 只有一个预设，顺序即界面顺序。
PRESETS: tuple[LocalModelPreset, ...] = (
    LocalModelPreset(
        key="qwen3vl_2b",
        name="Qwen3-VL-2B",
        tier="基础款",
        tag="qwen3-vl-2b",
        size_min_gb=1.1,
        size_max_gb=1.2,
        context="8K",
        capabilities="文字 + 图片",
        min_ram_gb=8,
        note="llama.cpp 本地推理；首次启动自动安装，用于需求理解、参考图片分析与方案生成。模型约 1.11 GB。",
    ),
)


def get(key: str) -> LocalModelPreset | None:
    for item in PRESETS:
        if item.key == key or item.tag == key:
            return item
    return None


def by_tag(tag: str) -> LocalModelPreset | None:
    norm = str(tag or "").strip().lower()
    for item in PRESETS:
        if item.tag.lower() == norm:
            return item
    return None


def installed(tag: str, names: list[str] | None) -> bool:
    """已安装判断：完全同名，或同名带量化后缀（如 -q4_K_M）。"""
    norm = str(tag or "").strip().lower()
    for name in names or []:
        candidate = str(name or "").strip().lower()
        if candidate == norm:
            return True
        if candidate.startswith(norm + "-"):
            return True
    return False


def models_dir() -> Path:
    """llama.cpp 模型目录。"""
    return LLAMA_MODELS_DIR


def model_file() -> Path:
    return models_dir() / QWEN3_VL_2B_FILENAME


def free_disk_gb(path: Path | None = None) -> float:
    """模型存储盘剩余空间；目录不存在时向上找最近的可读目录。"""
    target = Path(path) if path else models_dir()
    probe = target
    for _ in range(6):
        if probe.exists():
            break
        probe = probe.parent
    try:
        return round(shutil.disk_usage(str(probe)).free / GB, 1)
    except Exception:
        return 0.0


@dataclass(frozen=True)
class Assessment:
    installable: bool
    usable: bool
    level: str          # ok / warn / err
    title: str
    detail: str


def _platform_key(os_name: str) -> str:
    current = (os_name or "").lower()
    if "win" in current:
        return "windows"
    if "darwin" in current or "mac" in current:
        return "macos"
    return "linux"


def assess(preset: LocalModelPreset, profile: HardwareProfile | None = None,
           free_gb: float | None = None, is_installed: bool = False,
           os_name: str | None = None) -> Assessment:
    """判断这台电脑能不能装、能不能用；不替用户做“偷偷下载”的决定。"""
    p = profile or detect()
    if os_name is None:
        os_name = p.os_name or ""
    if _platform_key(os_name) not in preset.platforms:
        return Assessment(
            False, False, "err", "当前系统不支持",
            f"{preset.name} 不支持当前系统；请改用 Windows 10/11 x64。")

    if free_gb is None:
        free_gb = free_disk_gb()
    if free_gb and free_gb < preset.required_free_gb:
        return Assessment(
            False, is_installed, "err", "磁盘空间不足",
            f"需要约 {preset.required_free_gb:.1f} GB 可用空间，当前只有 "
            f"{free_gb:.1f} GB。请先清理磁盘，或稍后再安装。")

    ram = float(p.ram_gb or 0)
    if ram and ram < preset.min_ram_gb:
        if is_installed:
            return Assessment(
                False, True, "warn", "内存低于建议",
                f"这个模型建议 {preset.min_ram_gb:.0f} GB 内存，当前 {ram:.1f} GB。"
                "已经安装，可以使用，但处理大素材时可能变慢或不足。")
        return Assessment(
            False, False, "err", "内存不足",
            f"这个模型建议 {preset.min_ram_gb:.0f} GB 内存，当前 {ram:.1f} GB。"
            "低配电脑可先只使用本地换脸流程，或关闭其他大型程序后再安装。")

    if p.tier == "low":
        return Assessment(
            True, True, "warn", "低配可用",
            f"可以安装（约 {preset.size_text}）；轻量配置下本地分析会偏慢，"
            "处理视频时建议先关闭其他大型程序。")
    return Assessment(
        True, True, "ok", "适配这台电脑",
        f"约 {preset.size_text}，运行门槛 {preset.min_ram_gb:.0f} GB 内存，当前配置满足。"
        "模型在本机推理，不上传素材到云端。")


def recommend(profile: HardwareProfile | None = None) -> LocalModelPreset:
    """v6.0.0 只有 Qwen3-VL-2B 一个基础分析 AI 预设。"""
    return PRESETS[0]
