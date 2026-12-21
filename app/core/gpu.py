"""设备与推理后端探测（只读，不修改系统）。

``probe()`` 会启动 ``nvidia-smi`` / ``powershell`` 子进程并导入 onnxruntime，
首次调用在 1~8 秒量级；**不要在界面线程直接调用**。界面热路径统一用
``snapshot()``（立即返回已知结果或占位值）配合 ``warm_async()`` 后台预热。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from functools import lru_cache

from . import audio
from .error_log import note_swallowed

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# 未完成探测时给界面的占位值：字段与 probe() 完全一致，界面不必做 None 判断
_PLACEHOLDER = {
    "gpu_name": "检测中…", "vram_gb": 0.0, "driver": "",
    "ort_ok": False, "ort_providers": [], "ort_error": "",
    "device": "CPU", "ffmpeg": False, "ready": False,
}

_ready_info: dict | None = None
_warm_lock = threading.Lock()
_warm_started = False


def _run(cmd: list[str], timeout: int = 8) -> str:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=_CREATE_NO_WINDOW)
        return (p.stdout or "").strip()
    except Exception:
        return ""


def _smi_candidates() -> list[str]:
    """nvidia-smi 的标准安装位置；由系统环境变量拼接，不写死盘符。"""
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


@lru_cache(maxsize=1)
def probe() -> dict:
    info = {
        "gpu_name": "", "vram_gb": 0.0, "driver": "",
        "ort_ok": False, "ort_providers": [], "ort_error": "",
        "device": "CPU", "ffmpeg": audio.available(),
    }

    smi = shutil.which("nvidia-smi") or ""
    if not smi:
        # v6.3.1：按系统环境变量定位，不写死盘符（兼容非 C 盘系统盘）
        for cand in _smi_candidates():
            if os.path.exists(cand):
                smi = cand
                break
    if smi:
        out = _run([smi, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"])
        if out:
            parts = [x.strip() for x in out.splitlines()[0].split(",")]
            info["gpu_name"] = parts[0] if parts else ""
            try:
                info["vram_gb"] = round(float(parts[1].replace("MiB", "").replace("MB", "").strip()) / 1024, 1)
            except Exception:
                info["vram_gb"] = 0.0
            info["driver"] = parts[2] if len(parts) > 2 else ""

    if not info["gpu_name"]:
        out = _run(["powershell", "-NoProfile", "-Command",
                    "(Get-CimInstance Win32_VideoController | Select-Object -First 1 -ExpandProperty Name)"])
        info["gpu_name"] = out.splitlines()[0].strip() if out else "未知显卡"

    try:
        # Windows 上 onnxruntime 依赖 VC++ 运行库；先导入 Qt 会加载随包运行库，
        # 避免在干净机器上把“缺少运行库”误判成“没有 GPU 加速”。
        try:
            import PySide6.QtCore  # noqa: F401
        except Exception as exc:
            note_swallowed('app/core/gpu.py:93 probe', exc)
        from .model_manager import _ensure_ort
        ort = _ensure_ort()
        info["ort_ok"] = True
        info["ort_providers"] = list(ort.get_available_providers())
        info["device"] = "CUDA" if "CUDAExecutionProvider" in info["ort_providers"] else "CPU"
    except Exception as exc:
        msg = str(exc).strip().splitlines()[-1] if str(exc).strip() else "onnxruntime 不可用"
        info["ort_error"] = msg

    # 记录结果供 snapshot() 非阻塞读取；lru_cache 命中时也会写回一次（幂等）
    global _ready_info
    info["ready"] = True
    _ready_info = info
    return info


def ready() -> bool:
    """探测是否已完成（界面据此决定是否需要“稍后自动刷新”）。"""
    return _ready_info is not None


def snapshot() -> dict:
    """界面线程专用：立即返回已知设备信息，绝不阻塞。

    未完成探测时返回占位值并顺手启动后台预热；调用方可用 ``ready()``
    判断是否为真实数据。
    """
    info = _ready_info
    if info is not None:
        # 浅拷贝：避免调用方误改 probe() 的 lru_cache 结果
        return dict(info)
    warm_async()
    return dict(_PLACEHOLDER)


def warm_async() -> None:
    """后台预热 probe()：把 nvidia-smi / powershell / ORT 导入挪出界面线程。

    只在第一次调用时起线程；失败不抛异常（snapshot 继续返回占位值）。
    """
    global _warm_started
    with _warm_lock:
        if _warm_started or _ready_info is not None:
            return
        _warm_started = True

    def _worker() -> None:
        try:
            probe()          # 结果由 probe() 自行写入 _ready_info
        except Exception as exc:
            note_swallowed('app/core/gpu.py:144 warm_async._worker', exc)

    threading.Thread(target=_worker, name="gpu-warm", daemon=True).start()


def summary(info: dict | None = None) -> str:
    """一句话设备摘要；传入 ``snapshot()`` 结果可避免阻塞。"""
    i = info if info is not None else probe()
    parts = [i["gpu_name"] or "未知显卡"]
    if i["vram_gb"]:
        parts.append(f"{i['vram_gb']}GB 显存")
    parts.append(f"设备 {i['device']}")
    if i["ort_ok"]:
        parts.append("ONNX Runtime 可用")
    elif i.get("ready") is False:
        parts.append("ONNX Runtime 检测中…")
    else:
        parts.append("ONNX Runtime 不可用")
    return " · ".join(parts)
