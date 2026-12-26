"""跨设备硬件画像与 AI 使用方式推荐。

只回答两个问题：
1. 这台电脑的内存、CPU、显卡处于什么档位；
2. 语言模型更适合放在本机，还是走云端 API。

注意：这里推荐的是“语言模型/需求理解”的放置方式。换脸、修复等图像处理
必须在本机运行，云端 API 不能替代，推荐文案里必须说明这一点。
"""
from __future__ import annotations

import os
import platform
import subprocess
from dataclasses import dataclass
from functools import lru_cache

from .gpu import probe as gpu_probe
from .error_log import note_swallowed

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

TIER_LABELS = {
    "high": "高性能",
    "low": "轻量",
    "unknown": "未识别",
}


@lru_cache(maxsize=1)
def physical_cores() -> int:
    """物理核心数（无第三方依赖）；识别失败时回退为逻辑核数。

    Windows 用 GetLogicalProcessorInformationEx(RelationProcessorCore) 统计物理核；
    Linux 读 /proc/cpuinfo 的 (physical id, core id)；其他系统回退 os.cpu_count()。
    """
    logical = int(os.cpu_count() or 0)
    if logical <= 0:
        return 0
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            fn = ctypes.windll.kernel32.GetLogicalProcessorInformationEx
            fn.argtypes = [wintypes.DWORD, ctypes.c_void_p,
                           ctypes.POINTER(wintypes.DWORD)]
            fn.restype = wintypes.BOOL
            length = wintypes.DWORD(0)
            fn(0, None, ctypes.byref(length))
            if length.value > 0:
                buf = ctypes.create_string_buffer(length.value)
                if fn(0, buf, ctypes.byref(length)):
                    data = bytes(buf[:length.value])
                    offset, cores = 0, 0
                    while offset + 8 <= len(data):
                        rel = int.from_bytes(data[offset:offset + 4], "little")
                        size = int.from_bytes(data[offset + 4:offset + 8], "little")
                        if size <= 0:
                            break
                        if rel == 0:          # RelationProcessorCore
                            cores += 1
                        offset += size
                    if cores > 0:
                        return cores
        except Exception as exc:
            note_swallowed('app/core/hardware.py:65 physical_cores', exc)
    elif os.name == "posix":
        try:
            pairs: set[tuple[str, str]] = set()
            phys = core = None
            with open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    key, _, value = line.partition(":")
                    key = key.strip().lower()
                    if key == "physical id":
                        phys = value.strip()
                    elif key == "core id":
                        core = value.strip()
                    elif not line.strip():
                        if phys is not None and core is not None:
                            pairs.add((phys, core))
                        phys = core = None
            if phys is not None and core is not None:
                pairs.add((phys, core))
            if pairs:
                return len(pairs)
        except Exception as exc:
            note_swallowed('app/core/hardware.py:87 physical_cores', exc)
    return logical


def total_memory_gb() -> float:
    """读取物理内存，Windows/Linux/macOS 都可回退，不依赖第三方库。"""
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return round(st.ullTotalPhys / 1073741824, 1)
        except Exception as exc:
            note_swallowed('app/core/hardware.py:115 total_memory_gb', exc)
    if sys_platform() == "linux":
        try:
            for line in open("/proc/meminfo", "r", encoding="utf-8"):
                if line.startswith("MemTotal:"):
                    return round(int(line.split()[1]) / 1048576, 1)
        except Exception as exc:
            note_swallowed('app/core/hardware.py:122 total_memory_gb', exc)
    if sys_platform() == "darwin":
        try:
            out = subprocess.run(
                ["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                timeout=2, creationflags=_CREATE_NO_WINDOW)
            return round(int((out.stdout or "0").strip()) / 1073741824, 1)
        except Exception as exc:
            note_swallowed('app/core/hardware.py:130 total_memory_gb', exc)
    return 0.0


def sys_platform() -> str:
    return "windows" if os.name == "nt" else ("macos" if platform.system() == "Darwin"
                                               else "linux")


def _cpu_name() -> str:
    text = (platform.processor() or platform.machine() or "").strip()
    return text[:80]


@dataclass(frozen=True)
class HardwareProfile:
    ram_gb: float
    cpu_cores: int
    cpu_name: str
    gpu_name: str
    vram_gb: float
    cuda: bool
    os_name: str
    tier: str

    @property
    def tier_label(self) -> str:
        return TIER_LABELS.get(self.tier, "未识别")

    @property
    def summary(self) -> str:
        parts: list[str] = []
        if self.ram_gb:
            parts.append(f"{self.ram_gb:.1f} GB 内存")
        else:
            parts.append("内存大小未知")
        if self.cpu_cores:
            parts.append(f"{self.cpu_cores} 核 CPU")
        if self.cuda:
            gpu = self.gpu_name or "NVIDIA 显卡"
            vram = f"{self.vram_gb:.1f} GB 显存" if self.vram_gb else "显存未知"
            parts.append(f"{gpu} · {vram} · 显卡加速")
        elif self.gpu_name and self.gpu_name != "未知显卡":
            parts.append(f"{self.gpu_name} · 处理器模式")
        else:
            parts.append("未检测到显卡信息 · 处理器模式")
        return " · ".join(parts)

    @property
    def cpu_text(self) -> str:
        return f"{self.cpu_cores} 核" + (f" · {self.cpu_name}" if self.cpu_name else "")


def classify(ram_gb: float, cpu_cores: int, vram_gb: float = 0.0,
             cuda: bool = False) -> str:
    """纯函数：按“能否舒服地在本机跑语言模型”分档。

    high：16 GB 内存 + 8 核以上；或 12 GB 内存 + 6 核以上 + 6 GB 以上 NVIDIA 显存。
    low：其余可识别配置。无法读取内存或 CPU 时返回 unknown，不做武断推荐。
    """
    try:
        ram = float(ram_gb or 0)
        cores = int(cpu_cores or 0)
        vram = float(vram_gb or 0)
    except (TypeError, ValueError):
        return "unknown"
    if ram <= 0 or cores <= 0:
        return "unknown"
    if ram >= 16 and cores >= 8:
        return "high"
    if ram >= 12 and cores >= 6 and (vram >= 8 or (cuda and vram >= 6)):
        return "high"
    return "low"


@lru_cache(maxsize=1)
def detect() -> HardwareProfile:
    """探测当前电脑；结果缓存，换电脑或换显卡后重启程序即可重新识别。"""
    info = gpu_probe()
    try:
        vram = float(info.get("vram_gb") or 0)
    except (TypeError, ValueError):
        vram = 0.0
    cuda = str(info.get("device") or "").upper() == "CUDA"
    ram = total_memory_gb()
    cores = int(os.cpu_count() or 0)
    return HardwareProfile(
        ram_gb=ram,
        cpu_cores=cores,
        cpu_name=_cpu_name(),
        gpu_name=str(info.get("gpu_name") or ""),
        vram_gb=vram,
        cuda=cuda,
        os_name=platform.platform(terse=True),
        tier=classify(ram, cores, vram, cuda),
    )


def refresh() -> HardwareProfile:
    """显式重新探测（例如插上外置显卡后）。"""
    detect.cache_clear()
    gpu_probe.cache_clear()
    return detect()


@dataclass(frozen=True)
class Recommendation:
    profile: HardwareProfile
    provider: str          # 实际可用的 provider：local / cloud
    preferred: str         # 这台电脑更适合：local / cloud
    title: str
    detail: str
    needs_cloud_key: bool  # 推荐云端但还没配置 Key；此时自动模式会回退本机

    @property
    def using_cloud(self) -> bool:
        return self.provider == "cloud"

    @property
    def provider_label(self) -> str:
        return "云端 API" if self.using_cloud else "本机模型"


def recommendation(has_cloud_key: bool) -> Recommendation:
    """给“自动模式”和模型中心用的推荐结论。"""
    p = detect()

    if p.tier == "high":
        return Recommendation(
            profile=p,
            provider="local",
            preferred="local",
            title="建议使用本机模型",
            detail=(f"{p.summary}。这台电脑可以舒服地在本机运行语言模型，"
                    "需求理解和方案生成不依赖网络，素材也不出电脑。"
                    "换脸和修复仍在本机运行；如果同时处理视频觉得显卡吃紧，"
                    "可以临时切到云端，把显存让给图像处理。"),
            needs_cloud_key=False,
        )

    if p.tier == "low":
        if has_cloud_key:
            return Recommendation(
                profile=p,
                provider="cloud",
                preferred="cloud",
                title="建议使用云端 API",
                detail=(f"{p.summary}。这台电脑更适合把需求理解、方案生成和结果检查"
                        "交给云端，减少内存占用。换脸和修复仍在本机运行，"
                        "处理速度取决于本机 CPU/显卡。已检测到 API Key，"
                        "自动模式会使用云端。"),
                needs_cloud_key=False,
            )
        return Recommendation(
            profile=p,
            provider="local",
            preferred="cloud",
            title="建议使用云端 API（待配置）",
            detail=(f"{p.summary}。这台电脑更适合把需求理解、方案生成和结果检查"
                    "交给云端，减少内存占用。换脸和修复仍在本机运行。"
                    "目前还没有配置 API Key，自动模式会先临时使用本机模型；"
                    "配置好云端后会自动切过去。"),
            needs_cloud_key=True,
        )

    return Recommendation(
        profile=p,
        provider="local",
        preferred="local",
        title="暂时保持本机模式",
        detail=("没有读到完整的内存或 CPU 信息，先保持本机模式，不影响已有功能。"
                "可以在模型中心手动选择使用方式。"),
        needs_cloud_key=False,
    )


def short_line(has_cloud_key: bool) -> str:
    rec = recommendation(has_cloud_key)


def fits_generation(min_ram_gb: float, min_vram_gb: float, disk_free_gb: float = 0.0,
                    min_disk_gb: float = 0.0,
                    profile: HardwareProfile | None = None) -> dict:
    """v6.0.0：本地生成型模型（FLUX/Wan）的最低配置检测辅助。

    只回答“这台电脑是否达到最低运行配置”，不替用户决定是否下载；
    返回 ``{ok, title, detail, warnings, profile}``，界面据此给出中文提示。
    """
    p = profile or detect()
    warnings: list[str] = []
    ram = float(p.ram_gb or 0)
    vram = float(p.vram_gb or 0)
    if ram and ram < float(min_ram_gb or 0):
        warnings.append(f"内存 {ram:.1f} GB 低于最低要求 {min_ram_gb:.0f} GB")
    if vram and vram < float(min_vram_gb or 0):
        warnings.append(f"显存 {vram:.1f} GB 低于最低要求 {min_vram_gb:.0f} GB")
    if not p.cuda and vram <= 0 and float(min_vram_gb or 0) > 0:
        warnings.append("未检测到 NVIDIA 显卡加速，生成速度会很慢")
    if disk_free_gb and min_disk_gb and disk_free_gb < float(min_disk_gb):
        warnings.append(f"磁盘剩余 {disk_free_gb:.1f} GB 低于最低要求 {min_disk_gb:.0f} GB")
    ok = not warnings
    return {
        "ok": ok,
        "title": "满足最低配置" if ok else "配置不足（仍可自行决定）",
        "detail": (f"{p.summary}；当前磁盘剩余 {disk_free_gb:.1f} GB。"
                   f"最低要求：内存 {min_ram_gb:.0f} GB / 显存 {min_vram_gb:.0f} GB / "
                   f"磁盘 {min_disk_gb:.0f} GB。"),
        "warnings": warnings,
        "profile": p,
    }

    return f"{rec.title} · {rec.profile.tier_label}配置"
