"""运行资源预检：任务开始前判断可用内存/显存是否够，避免跑到一半被系统杀掉。"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from .error_log import note_swallowed


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def available_mb() -> float:
    """当前可用物理内存（MB）；取不到时返回 0 表示“未知”。

    Windows 用 GlobalMemoryStatusEx；Linux 读取 /proc/meminfo 的 MemAvailable
    （v6.3.1：便于在 Linux 环境跑资源预检自测与 CI）。其它平台返回 0。
    """
    if os.name != "nt":
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        return round(int(line.split()[1]) / 1024.0, 0)
        except (OSError, ValueError, IndexError):
            return 0.0
        return 0.0
    try:
        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return round(st.ullAvailPhys / 1048576, 0)
    except Exception:
        return 0.0
    return 0.0


def video_need_mb(width: int, height: int) -> float:
    """按分辨率估算视频任务的内存需求：720p 约 750 MB，4K 封顶约 1.2 GB。"""
    mp = max(0, int(width)) * max(0, int(height)) / 1_000_000
    return round(700 + min(500, mp * 60), 0)


def check_capacity(need_mb: float = 1200) -> tuple[bool, str]:
    """（是否够用，中文说明）。取不到内存信息时不拦截，避免误伤。"""
    avail = available_mb()
    if avail <= 0:
        return True, "内存信息不可用，跳过预检"
    if avail < need_mb:
        return (False,
                f"可用内存 {avail:.0f} MB，低于本次任务建议的 {need_mb:.0f} MB；"
                "请关闭其他占内存的程序后重试，或把视频截短再处理")
    return True, f"可用内存 {avail:.0f} MB，满足 {need_mb:.0f} MB 预检"


def _mb(value: str | float | int) -> float:
    """把 nvidia-smi 的 '8192'、'8192 MiB'、'8 GiB'、'N/A' 统一成 MB。"""
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace("\u00a0", " ")
    if not s or "N/A" in s.upper() or s.startswith("["):
        return 0.0
    low = s.lower()
    num = ""
    for ch in low:
        if ch.isdigit() or ch in ".-":
            num += ch
        elif num:
            break
    try:
        n = float(num)
    except ValueError:
        return 0.0
    if "gib" in low or "gb" in low:
        return round(n * 1024, 1)
    if "mib" in low or "mb" in low:
        return round(n, 1)
    return round(n, 1)


def parse_nvidia_smi(text: str) -> list[dict]:
    """解析多驱动版本的 nvidia-smi CSV；字段顺序兼容 3/4/5 列。

    兼容示例：
      3 列：GPU-xxx, 8192 MiB, 24576 MiB
      4 列：GPU-xxx, 8192, 24576, 550.54.14
      5 列：0, NVIDIA RTX 4090, 8192 MiB, 24576 MiB, 550.54.14
    """
    out = []
    for line in (text or "").replace("\r", "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 3:
            continue
        gpu: dict = {"index": len(out), "name": "", "driver": "",
                     "free_mb": 0.0, "total_mb": 0.0, "free_known": True}
        free_raw = parts[2] if len(parts) >= 5 else (parts[1] if len(parts) >= 3 else "")
        free_known = not ("N/A" in str(free_raw).upper() or str(free_raw).strip().startswith("["))
        if len(parts) >= 5:
            gpu.update(index=int(parts[0]) if parts[0].isdigit() else len(out),
                       name=parts[1], free_mb=_mb(parts[2]),
                       total_mb=_mb(parts[3]), driver=parts[4],
                       free_known=free_known)
        elif len(parts) == 4 and parts[0].isdigit():
            # 无驱动版本列：index, name, free, total
            gpu.update(index=int(parts[0]), name=parts[1], free_mb=_mb(parts[2]),
                       total_mb=_mb(parts[3]), free_known=free_known)
        elif len(parts) == 4:
            gpu.update(name=parts[0], free_mb=_mb(parts[1]),
                       total_mb=_mb(parts[2]), driver=parts[3], free_known=free_known)
        else:
            gpu.update(name=parts[0], free_mb=_mb(parts[1]), total_mb=_mb(parts[2]),
                       free_known=free_known)
        # 有的旧驱动把 memory.free 返回成 N/A，此时 total-free 也补不出可信值
        if gpu["total_mb"] <= 0 and gpu["free_mb"] <= 0:
            continue
        gpu["used_mb"] = round(max(0.0, gpu["total_mb"] - gpu["free_mb"]), 1)
        out.append(gpu)
    return out


def _smi_path() -> str:
    smi = shutil.which("nvidia-smi") or ""
    if smi:
        return smi
    if os.name == "nt":
        # v6.3.1：按系统环境变量定位，不写死盘符（兼容非 C 盘系统盘）
        for cand in _smi_candidates():
            if os.path.exists(cand):
                return cand
    return ""


def _smi_candidates() -> list[str]:
    roots: list[str] = []
    for key in ("SystemRoot", "windir"):
        value = os.environ.get(key, "").strip()
        if value:
            roots.append(value)
    program_files = os.environ.get("ProgramFiles", "").strip()
    out: list[str] = []
    for root in roots:
        out.append(os.path.join(root, "System32", "nvidia-smi.exe"))
    if program_files:
        out.append(os.path.join(program_files, "NVIDIA Corporation", "NVSMI",
                                "nvidia-smi.exe"))
    return out


def _run_smi(args: list[str], timeout: int = 6) -> tuple[int, str]:
    smi = _smi_path()
    if not smi:
        return 127, ""
    try:
        p = subprocess.run([smi] + args, capture_output=True, text=True, timeout=timeout,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        return int(p.returncode), (p.stdout or "").strip()
    except Exception:
        return 1, ""


def gpu_info() -> dict:
    """用 nvidia-smi 读显卡与显存；没有 NVIDIA 驱动时返回 available=False，不报错。"""
    if not _smi_path():
        return {"available": False, "name": "", "free_mb": 0.0, "total_mb": 0.0,
                "driver": "", "count": 0, "gpus": [], "source": "none"}
    query = ["--query-gpu=index,name,memory.free,memory.total,driver_version",
             "--format=csv,noheader,nounits"]
    rc, out = _run_smi(query)
    if rc != 0 or not out:
        # 部分老驱动不支持 index 字段，退回 3 列
        rc, out = _run_smi(["--query-gpu=name,memory.free,memory.total",
                            "--format=csv,noheader,nounits"])
    gpus = parse_nvidia_smi(out)
    if not gpus:
        return {"available": False, "name": "", "free_mb": 0.0, "total_mb": 0.0,
                "driver": "", "count": 0, "gpus": [], "source": "smi-unparsed"}
    first = gpus[0]
    return {"available": True, "name": first.get("name") or "NVIDIA GPU",
            "free_mb": first.get("free_mb", 0.0), "total_mb": first.get("total_mb", 0.0),
            "free_known": bool(first.get("free_known", True)),
            "driver": first.get("driver", ""), "count": len(gpus),
            "gpus": gpus, "source": "nvidia-smi"}


# 默认阈值来自 inswapper+ArcFace+可选 GFPGAN 的常驻会话估算；
# 真机校准由 tools/selftest_vram.py 输出实测峰值后回填这里。
VRAM_SWAP_MB = 2600.0
VRAM_RESTORE_EXTRA_MB = 600.0


def vram_need_mb(kind: str = "image", restore: bool = False) -> float:
    base = VRAM_SWAP_MB
    if kind == "video":
        base += 300.0  # 帧缓冲/解码器常驻
    if restore:
        base += VRAM_RESTORE_EXTRA_MB
    return round(base, 0)


def check_vram(need_mb: float = VRAM_SWAP_MB, cuda_active: bool = False,
               info: dict | None = None) -> tuple[bool, str]:
    """CUDA 推理时检查空闲显存；CPU 推理或读不到显卡时放行，避免误拦。"""
    if not cuda_active:
        return True, "CPU 推理，跳过显存预检"
    info = info or gpu_info()
    if not info.get("available"):
        return True, "读不到显卡信息，跳过显存预检"
    if not info.get("free_known", True):
        return True, "显卡空闲显存值不可读（老驱动返回 N/A），跳过显存预检"
    if float(info.get("free_mb") or 0) < need_mb:
        return (False,
                f"显卡 {info.get('name') or 'NVIDIA GPU'} 空闲显存 "
                f"{float(info.get('free_mb') or 0):.0f} MB，低于建议的 "
                f"{need_mb:.0f} MB；请关闭占用显存的程序，或在设置里改用 CPU 处理")
    return True, (f"{info.get('name') or 'NVIDIA GPU'} 空闲显存 "
                  f"{float(info.get('free_mb') or 0):.0f} MB，满足 {need_mb:.0f} MB 预检")


def vram_health(info: dict | None = None) -> str:
    info = info or gpu_info()
    if not info.get("available"):
        return "未检测到 NVIDIA 显卡，CPU 模式不监控显存"
    if not info.get("free_known", True):
        return f"{info.get('name') or 'NVIDIA GPU'} · 空闲显存不可读（驱动返回 N/A）"
    free = float(info.get("free_mb") or 0)
    total = float(info.get("total_mb") or 0)
    used = max(0.0, total - free)
    return f"{info.get('name') or 'NVIDIA GPU'} · 已用 {used:.0f}/{total:.0f} MB · 空闲 {free:.0f} MB"


class VramMonitor:
    """常驻显存探针：后台轮询 nvidia-smi，写 Logs/vram.log，并可回调实时状态。"""

    def __init__(self, interval: float = 2.0, reserve_mb: float = 512,
                 log_path: str | Path | None = None, callback=None) -> None:
        self.interval = max(0.5, float(interval))
        self.reserve_mb = float(reserve_mb)
        self.log_path = Path(log_path) if log_path else None
        self.callback = callback
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last: dict = {"available": False, "free_mb": 0.0, "total_mb": 0.0,
                            "used_mb": 0.0, "pressure": False, "time": ""}
        self._peak_used_mb = 0.0
        self._samples = 0
        self._lock = threading.Lock()

    def sample_once(self) -> dict:
        info = gpu_info()
        if info.get("available"):
            used = max(0.0, float(info.get("total_mb") or 0) - float(info.get("free_mb") or 0))
            known = bool(info.get("free_known", True))
            status = {"available": True, "name": info.get("name", ""),
                      "free_mb": float(info.get("free_mb") or 0),
                      "total_mb": float(info.get("total_mb") or 0),
                      "used_mb": used, "peak_used_mb": max(self._peak_used_mb, used),
                      "free_known": known,
                      "pressure": known and float(info.get("free_mb") or 0) < self.reserve_mb,
                      "time": datetime.now().isoformat(timespec="seconds")}
        else:
            status = {"available": False, "name": info.get("name", ""),
                      "free_mb": 0.0, "total_mb": 0.0, "used_mb": 0.0,
                      "peak_used_mb": self._peak_used_mb, "pressure": False,
                      "time": datetime.now().isoformat(timespec="seconds")}
        with self._lock:
            self._peak_used_mb = max(self._peak_used_mb, status["used_mb"])
            self._samples += 1
            self._last = status
        if self.log_path and status["available"]:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"time": status["time"], "free_mb": status["free_mb"],
                                        "used_mb": status["used_mb"],
                                        "reserve_mb": self.reserve_mb,
                                        "pressure": status["pressure"]},
                                       ensure_ascii=False) + "\n")
            except Exception as exc:
                note_swallowed('app/core/resources.py:295 VramMonitor.sample_once', exc)
        if self.callback:
            try:
                self.callback(status)
            except Exception as exc:
                note_swallowed('app/core/resources.py:300 VramMonitor.sample_once', exc)
        return status

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.sample_once()
            except Exception as exc:
                note_swallowed('app/core/resources.py:308 VramMonitor._loop', exc)
            self._stop.wait(self.interval)

    def start(self) -> "VramMonitor":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="vram-monitor", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def status(self) -> dict:
        with self._lock:
            return dict(self._last, peak_used_mb=round(self._peak_used_mb, 1),
                        samples=self._samples)


def monitor_vram(duration: float = 0.0, interval: float = 2.0,
                 reserve_mb: float = 512, log_path: str | Path | None = None) -> dict:
    """同步轮询显存 duration 秒；duration<=0 时只采样一次，返回峰值/压力状态。"""
    mon = VramMonitor(interval=interval, reserve_mb=reserve_mb, log_path=log_path)
    if duration <= 0:
        return mon.sample_once()
    t0 = time.time()
    while time.time() - t0 < duration:
        mon.sample_once()
        time.sleep(min(interval, max(0.1, duration - (time.time() - t0))))
    return mon.status()


def free_disk_mb(path: str) -> float:
    """输出所在磁盘的剩余空间（MB）；路径还不存在时向上找最近的存在目录。"""
    p = os.path.abspath(path)
    while p and not os.path.exists(p):
        p = os.path.dirname(p)
    try:
        return round(shutil.disk_usage(p).free / 1048576, 0)
    except Exception:
        return 0.0


def check_disk(out_dir: str, need_mb: float = 500) -> tuple[bool, str]:
    """（是否够用，中文说明）。取不到时放行，避免把正常任务误拦。"""
    free = free_disk_mb(out_dir)
    if free <= 0:
        return True, "磁盘信息不可用，跳过预检"
    if free < need_mb:
        return (False,
                f"输出磁盘剩余 {free:.0f} MB，低于本次任务建议的 {need_mb:.0f} MB；"
                "请清理磁盘或换一个输出目录")
    return True, f"输出磁盘剩余 {free:.0f} MB，满足 {need_mb:.0f} MB 预检"
