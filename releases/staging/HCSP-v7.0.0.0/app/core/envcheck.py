"""运行环境自检：把技术状态翻译成普通用户能看懂的中文结论。

界面（设置页）、安装脚本、崩溃提示都复用这里的结论，避免多套说法不一致。
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass

from . import models
from .gpu import probe as gpu_probe
from .hardware import recommendation, total_memory_gb
from .paths import APP_ROOT, APP_VERSION, LOGS_DIR

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


@dataclass
class Check:
    level: str      # ok / warn / err
    title: str
    value: str
    advice: str = ""


def _mem_total_gb() -> float:
    return total_memory_gb()


def _cameras() -> list[str]:
    if os.name != "nt":
        return []
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_PnPEntity | Where-Object {$_.PNPClass -eq 'Camera'}).Name"],
            capture_output=True, text=True, timeout=15, creationflags=CREATE_NO_WINDOW)
        return [x.strip() for x in (p.stdout or "").splitlines() if x.strip()]
    except Exception:
        return []


def _win_release() -> str:
    try:
        return f"Windows {platform.release()} ({platform.version()})"
    except Exception:
        return platform.platform()


def collect(with_camera: bool = True) -> list[Check]:
    out: list[Check] = []

    # 系统
    ver = platform.version()
    try:
        build = int(ver.split(".")[-1])
    except Exception:
        build = 0
    out.append(Check("ok" if build >= 17763 else "warn", "操作系统", _win_release(),
                     "" if build >= 17763 else "建议升级到 Windows 10 1809 或更高版本"))

    # 内存 / CPU
    ram = _mem_total_gb()
    out.append(Check("ok" if ram >= 8 else "warn", "内存",
                     f"{ram} GB · {os.cpu_count()} 核" if ram else f"{os.cpu_count()} 核",
                     "" if ram >= 8 else "8 GB 以下处理 1080p 视频会比较吃力，建议先用 720p"))

    # AI 使用方式：硬件只决定“语言模型放哪”，不改变换脸仍在本机执行的事实
    try:
        from .settings import settings
        rec = recommendation(bool(settings.get("ai_api_key", "")))
        out.append(Check("warn" if rec.needs_cloud_key else "ok", "AI 使用方式",
                         f"{rec.title} · {rec.profile.tier_label}配置",
                         rec.detail))
    except Exception as exc:
        out.append(Check("warn", "AI 使用方式", "自动推荐暂不可用",
                         f"不影响已有功能；可在模型中心手动选择（{exc}）"))

    # 磁盘
    try:
        free_gb = round(shutil.disk_usage(str(APP_ROOT)).free / 1073741824, 1)
    except Exception:
        free_gb = 0
    out.append(Check("ok" if free_gb >= 3 else "warn", "可用磁盘空间", f"{free_gb} GB",
                     "" if free_gb >= 3 else "建议至少保留 3 GB 空间用于模型与输出"))

    # 运行环境
    out.append(Check("ok", "运行环境", f"内置 Python {platform.python_version()}"))

    try:
        import PySide6  # noqa: F401
        out.append(Check("ok", "界面组件", f"PySide6 {PySide6.__version__}"))
    except Exception as exc:
        out.append(Check("err", "界面组件", "不可用", f"请重新运行 setup.bat 修复：{exc}"))

    try:
        import cv2
        out.append(Check("ok", "图像处理", f"OpenCV {cv2.__version__}"))
    except Exception:
        out.append(Check("err", "图像处理", "不可用", "请重新运行 setup.bat 修复"))

    # 加速与显卡
    info = gpu_probe()
    if info.get("ort_ok"):
        dev = "显卡加速" if "CUDAExecutionProvider" in info.get("ort_providers", []) else "处理器模式"
        out.append(Check("ok" if dev == "显卡加速" else "warn", "AI 运算",
                         dev, "" if dev == "显卡加速" else "未检测到 NVIDIA 显卡，换脸会用 CPU，速度较慢但可用"))
    else:
        out.append(Check("err", "AI 运算", "不可用",
                         "缺少 Microsoft VC++ 运行库或安装包不完整，请运行 setup.bat 修复"))

    gpu = info.get("gpu_name") or "未检测到"
    vram = f" · {info.get('vram_gb')} GB 显存" if info.get("vram_gb") else ""
    out.append(Check("ok" if info.get("vram_gb") else "warn", "显卡", f"{gpu}{vram}",
                     "" if info.get("vram_gb") else "没有独立显卡时仍可换脸，建议把处理尺寸设为 720p"))

    # 模型
    inv = models.inventory()
    ready = [m["name"] for m in inv if m["ready"]]
    missing = [m["name"] for m in inv if not m["ready"] and m["required"]]
    if not missing:
        out.append(Check("ok", "AI 模型", "换脸模型齐全" + ("（含修复模型）" if all(m['ready'] for m in inv) else "")))
    else:
        out.append(Check("warn", "AI 模型", "缺少 " + "、".join(missing),
                         "在「设置 → 模型管理」点“检查随包模型”；仍缺失请重新运行安装程序修复（无需联网下载）"))
    if ready:
        out[-1].advice = (out[-1].advice + "；已就绪：" + "、".join(ready)).strip("；")

    # 音轨
    out.append(Check("ok" if info.get("ffmpeg") else "warn", "视频音轨", "可保留原声" if info.get("ffmpeg") else "导出为无声",
                     "" if info.get("ffmpeg") else "随包 ffmpeg 未找到，请重新运行安装程序修复；不影响换脸主流程"))

    # 摄像头
    if with_camera:
        cams = _cameras()
        out.append(Check("ok" if cams else "warn", "摄像头", "、".join(cams) if cams else "未检测到",
                         "" if cams else "笔记本内置摄像头或 USB 摄像头未就绪，实时功能暂不可用"))

    return out


def camera_status() -> str:
    """给设置页用的一句话摄像头结论（只查一次，避免每次刷新都等 PowerShell）。"""
    cams = _cameras()
    if cams:
        return "、".join(cams)
    return "未检测到（接上摄像头后点“刷新状态”即可）"


def worst_level(checks: list[Check]) -> str:
    if any(c.level == "err" for c in checks):
        return "err"
    if any(c.level == "warn" for c in checks):
        return "warn"
    return "ok"


def summary_line(checks: list[Check]) -> str:
    err = sum(1 for c in checks if c.level == "err")
    warn = sum(1 for c in checks if c.level == "warn")
    if err:
        return f"发现 {err} 项必须修复的问题"
    if warn:
        return f"可以运行，有 {warn} 项建议优化"
    return "环境状态良好"


def write_report(checks: list[Check] | None = None, path=None) -> str:
    checks = checks or collect()
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    target = path or (LOGS_DIR / "环境检测报告.txt")
    lines = [
        "夜灵 AI Face Studio 环境检测报告",
        f"版本：{APP_VERSION}    时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"结论：{summary_line(checks)}",
        "",
    ]
    icon = {"ok": "[正常]", "warn": "[建议]", "err": "[必须修复]"}
    for c in checks:
        lines.append(f"{icon.get(c.level, '[信息]')} {c.title}：{c.value}")
        if c.advice:
            lines.append(f"        {c.advice}")
    lines += ["", "如需技术支持，请把本文件与 Logs 文件夹一并提供。"]
    text = "\n".join(lines)
    with open(target, "w", encoding="utf-8") as f:
        f.write(text)
    return str(target)
