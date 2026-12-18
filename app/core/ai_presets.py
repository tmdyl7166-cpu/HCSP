"""可选的本机 AI 模型预设：官方模型名、体积、硬件门槛与兼容判定。

程序不内置模型，只登记“可安装的选择”。所有模型名与体积都来自 Ollama 官方库；
界面只展示普通用户能理解的名字和档位，底层 tag 放在详情里，避免用户手抄命令。

注意：
- Molmo 3 官方页面明确写明“目前仅支持 Mac”，Windows 上不能假装可安装；
- 27B / 31B 不是“下载了就能跑”，必须同时满足内存与磁盘，低配电脑应优先云端；
- 体积取官方页面给出的上限，磁盘检查再额外留 25% 余量。
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from .hardware import HardwareProfile, detect

# 1 GB = 1024^3，界面与磁盘检查使用同一口径
GB = 1073741824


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
    min_ollama: str = ""

    @property
    def size_text(self) -> str:
        if abs(self.size_max_gb - self.size_min_gb) < 0.05:
            return f"{self.size_max_gb:.1f} GB"
        return f"{self.size_min_gb:.1f}–{self.size_max_gb:.1f} GB"

    @property
    def required_free_gb(self) -> float:
        """下载前至少要留出的空间：模型体积上限 + 25%（解包与临时文件）。"""
        return round(self.size_max_gb * 1.25, 1)

    @property
    def windows_supported(self) -> bool:
        return "windows" in self.platforms

    @property
    def config_label(self) -> str:
        """按基础硬件配置命名，供概览页选择模型时展示（不暴露模型名）。

        例如：i7 集成显卡 + 16G RAM（基础款模型）。
        """
        ram = int(self.min_ram_gb)
        if ram <= 8:
            hw = "集成显卡 + 8G RAM"
        elif ram <= 12:
            hw = "集成显卡 + 12G RAM"
        elif ram <= 16:
            hw = "i5/独显 + 16G RAM"
        else:
            hw = "i7/独显 + 32G RAM"
        tier_text = {
            "低配": "低配模型",
            "中低配": "中低配模型",
            "基础款": "基础款模型",
            "高配": "高配模型",
        }.get(self.tier, f"{self.tier}模型")
        return f"{hw}（{tier_text}）"


# 用户指定的 7 个档位，顺序即界面顺序。模型 tag 全部来自 Ollama 官方库。
PRESETS: tuple[LocalModelPreset, ...] = (
    LocalModelPreset(
        key="qwen35_2b",
        name="Qwen3.5 2B",
        tier="低配",
        tag="qwen3.5:2b",
        size_min_gb=2.7,
        size_max_gb=3.1,
        context="256K",
        capabilities="文字 + 图片",
        min_ram_gb=8,
        note="最轻量，适合 8 GB 以上内存；能读懂需求文字和图片，速度优先。",
    ),
    LocalModelPreset(
        key="qwen35_4b",
        name="Qwen3.5 4B",
        tier="中低配",
        tag="qwen3.5:4b",
        size_min_gb=3.3,
        size_max_gb=4.0,
        context="256K",
        capabilities="文字 + 图片",
        min_ram_gb=12,
        note="比 2B 更稳，适合 12 GB 以上内存；日常方案生成够用。",
    ),
    LocalModelPreset(
        key="qwen3vl_8b",
        name="Qwen3-VL 8B",
        tier="基础款",
        tag="qwen3-vl:8b",
        size_min_gb=6.2,
        size_max_gb=6.2,
        context="256K",
        capabilities="文字 + 图片",
        min_ram_gb=16,
        note="视觉理解更强，适合分析素材画面；需要 Ollama 0.12.7 以上。",
        min_ollama="0.12.7",
    ),
    LocalModelPreset(
        key="molmo3_8b",
        name="Molmo3 8B",
        tier="基础款",
        tag="molmo3:8b",
        size_min_gb=7.4,
        size_max_gb=7.4,
        context="16K",
        capabilities="文字 + 图片",
        min_ram_gb=16,
        note="官方说明目前仅支持 Mac，Windows 暂不能安装；保留为跨平台选项。",
        platforms=("macos",),
    ),
    LocalModelPreset(
        key="qwen35_9b",
        name="Qwen3.5 9B",
        tier="基础款",
        tag="qwen3.5:9b",
        size_min_gb=6.6,
        size_max_gb=7.6,
        context="256K",
        capabilities="文字 + 图片",
        min_ram_gb=16,
        note="效果与体积平衡，适合 16 GB 以上内存；基础款里的稳妥选择。",
    ),
    LocalModelPreset(
        key="qwen35_27b",
        name="Qwen3.5 27B",
        tier="高配",
        tag="qwen3.5:27b",
        size_min_gb=17.0,
        size_max_gb=20.0,
        context="256K",
        capabilities="文字 + 图片",
        min_ram_gb=32,
        note="需要 32 GB 以上内存；CPU 推理会偏慢，最好有独立显卡。",
    ),
    LocalModelPreset(
        key="gemma4_31b",
        name="Gemma 4 31B",
        tier="高配",
        tag="gemma4:31b",
        size_min_gb=19.0,
        size_max_gb=20.0,
        context="256K",
        capabilities="文字 + 图片",
        min_ram_gb=32,
        note="需要 32 GB 以上内存；31B 稠密模型，低配电脑不建议下载。",
    ),
)


def get(key: str) -> LocalModelPreset | None:
    for item in PRESETS:
        if item.key == key or item.tag == key:
            return item
    return None


def by_tag(tag: str) -> LocalModelPreset | None:
    norm = str(tag or "").strip()
    for item in PRESETS:
        if item.tag == norm:
            return item
    return None


def installed(tag: str, names: list[str] | None) -> bool:
    """已安装判断：完全同名，或同名带量化后缀（如 :q4_K_M）。"""
    norm = str(tag or "").strip()
    for name in names or []:
        candidate = str(name or "").strip()
        if candidate == norm:
            return True
        if candidate.startswith(norm + "-"):
            return True
    return False


def models_dir() -> Path:
    """Ollama 的模型目录；优先使用用户显式设置的 OLLAMA_MODELS。"""
    env = str(os.environ.get("OLLAMA_MODELS", "") or "").strip()
    if env:
        return Path(env).expanduser()
    return Path.home() / ".ollama" / "models"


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


def assess(preset: LocalModelPreset, profile: HardwareProfile | None = None,
           free_gb: float | None = None, is_installed: bool = False,
           os_name: str | None = None) -> Assessment:
    """判断这台电脑能不能装、能不能用；不替用户做“偷偷下载”的决定。"""
    p = profile or detect()
    current_os = (os_name or p.os_name or "").lower()
    # os_name 可能是 Windows-10-... / Linux / Darwin，按关键字识别
    if "win" in current_os:
        platform_key = "windows"
    elif "darwin" in current_os or "mac" in current_os:
        platform_key = "macos"
    else:
        platform_key = "linux"

    if platform_key not in preset.platforms:
        return Assessment(
            False, False, "err", "当前系统不支持",
            "官方说明 Molmo 3 目前仅支持 Mac；Windows 上无法安装这个模型，"
            "可以改用 Qwen3.5 或 Qwen3-VL。")

    if free_gb is None:
        free_gb = free_disk_gb()
    if free_gb and free_gb < preset.required_free_gb:
        return Assessment(
            False, is_installed, "err", "磁盘空间不足",
            f"需要约 {preset.required_free_gb:.1f} GB 可用空间，当前只有 "
            f"{free_gb:.1f} GB。请先清理磁盘，或改用更小的模型。")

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
            "低配电脑建议先用 Qwen3.5 2B，或改用云端 API。")

    if preset.min_ram_gb >= 32:
        return Assessment(
            True, True, "warn", "高配模型",
            f"下载后约占 {preset.size_max_gb:.0f} GB 磁盘和 {preset.min_ram_gb:.0f} GB 内存；"
            "运行时请关闭其他大型程序。")
    if p.tier == "low":
        return Assessment(
            True, True, "warn", "低配可用",
            f"可以安装，但会占用约 {preset.size_max_gb:.1f} GB 内存；"
            "如果同时处理视频，建议优先使用云端 API。")
    return Assessment(
        True, True, "ok", "适配这台电脑",
        f"约 {preset.size_text}，运行门槛 {preset.min_ram_gb:.0f} GB 内存，当前配置满足。")


def recommend(profile: HardwareProfile | None = None) -> LocalModelPreset:
    """按内存给一个“本机模型”建议；低配仍建议云端，这里只回答装哪个。"""
    p = profile or detect()
    ram = float(p.ram_gb or 0)
    if ram >= 32:
        return get("qwen35_27b") or PRESETS[-2]
    if ram >= 16:
        return get("qwen35_9b") or PRESETS[4]
    if ram >= 12:
        return get("qwen35_4b") or PRESETS[1]
    return PRESETS[0]
