"""运行健康度：CPU/内存/显存、模型、队列、缓存、磁盘、输出完整性。

只做只读巡检，不启动/停止任务；异常以普通用户能懂的中文给出。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import time
from pathlib import Path

from . import cache, models, resources
from .paths import APP_ROOT, HEALTH_LOG, OUTPUTS_DIR
from .error_log import note_swallowed

_last_log = 0.0
_last_cpu = (0, 0, 0)


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _memory() -> dict:
    try:
        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            total = st.ullTotalPhys / 1048576
            avail = st.ullAvailPhys / 1048576
            return {"total_mb": round(total, 0), "available_mb": round(avail, 0),
                    "percent": float(st.dwMemoryLoad)}
    except Exception as exc:
        note_swallowed('app/core/health.py:41 _memory', exc)
    avail = resources.available_mb()
    return {"total_mb": 0.0, "available_mb": round(avail, 0),
            "percent": 0.0 if avail <= 0 else 100.0}


def _cpu_percent() -> float:
    """Windows GetSystemTimes 计算两次快照之间的占用率。"""
    global _last_cpu
    try:
        idle = ctypes.c_ulonglong()
        kernel = ctypes.c_ulonglong()
        user = ctypes.c_ulonglong()
        if not ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return 0.0
        i, k, u = idle.value, kernel.value, user.value
        pi, pk, pu = _last_cpu
        _last_cpu = (i, k, u)
        if pi == 0:
            return 0.0
        di, dk, du = i - pi, k - pk, u - pu
        total = dk + du
        return round(max(0.0, min(100.0, (total - di) * 100.0 / total)), 1) if total else 0.0
    except Exception:
        return 0.0


def snapshot(jobs=None, project=None) -> dict:
    mem = _memory()
    g = resources.gpu_info()
    cache_info = cache.scan()
    try:
        disk = shutil.disk_usage(str(APP_ROOT))
        disk_free_gb = round(disk.free / 1024 ** 3, 1)
    except Exception:
        disk_free_gb = 0.0
    jh = jobs.health() if jobs else {}
    inv = models.inventory()
    missing = [m for m in inv if m.get("required") and not m.get("ready")]
    blocked = [m for m in inv if m.get("blocked")]
    last = None
    if jobs and getattr(jobs, "jobs", None):
        done = [j for j in jobs.jobs if j.status == "已完成"]
        last = done[-1] if done else None
    output_ok = True
    output_note = ""
    if last and last.output:
        output_ok = Path(last.output).exists()
        output_note = "" if output_ok else "最近一次输出文件已被移动或删除"
    issues: list[dict] = []
    if mem.get("percent", 0) >= 92:
        issues.append({"level": "critical", "text": "内存占用过高，建议先关闭其他程序"})
    if 0 < mem.get("available_mb", 0) < 500:
        issues.append({"level": "warn", "text": "可用内存低于 500 MB，新任务会排队等待"})
    if disk_free_gb and disk_free_gb < 2:
        issues.append({"level": "critical", "text": f"磁盘仅剩 {disk_free_gb} GB，导出可能失败"})
    if missing:
        issues.append({"level": "warn", "text": f"还有 {len(missing)} 个换脸必需模型未安装"})
    if blocked:
        issues.append({"level": "critical",
                       "text": "模型被许可清单禁用：" + "；".join(
                           f"{m.get('name') or m.get('key')}（{m.get('block_reason') or '见许可清单'}）"
                           for m in blocked[:3])})
    if cache_info.get("mb", 0) > 2048:
        issues.append({"level": "warn", "text": "缓存超过 2 GB，建议清理临时文件"})
    if jh.get("interrupted"):
        issues.append({"level": "warn", "text": f"有 {jh['interrupted']} 个上次未完成任务，可在任务页重试"})
    if not output_ok:
        issues.append({"level": "critical", "text": output_note})
    level = "critical" if any(i["level"] == "critical" for i in issues) else (
        "warn" if issues else "ok")
    return {
        "time": time.strftime("%H:%M:%S"), "level": level, "issues": issues,
        "cpu_percent": _cpu_percent(), "cpu_count": os.cpu_count() or 1,
        "memory": mem, "gpu": g, "disk_free_gb": disk_free_gb,
        "cache": cache_info, "models": {"missing_required": len(missing),
                                        "blocked": len(blocked),
                                        "blocked_reasons": [
                                            f"{m.get('name') or m.get('key')}："
                                            f"{m.get('block_reason') or '见许可清单'}"
                                            for m in blocked[:3]],
                                        "ready": models.swap_stack_ready()},
        "queue": jh, "output_ok": output_ok, "output_note": output_note,
    }


def short_text(snap: dict | None = None) -> str:
    snap = snap or snapshot()
    level = snap.get("level")
    if level == "critical":
        return "运行异常：需处理"
    if level == "warn":
        return f"注意 {len(snap.get('issues') or [])} 项"
    return "运行正常"


def log(snap: dict, min_interval: float = 30.0) -> None:
    global _last_log
    now = time.time()
    if now - _last_log < min_interval:
        return
    _last_log = now
    try:
        HEALTH_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(HEALTH_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                                "level": snap.get("level"),
                                "issues": snap.get("issues"),
                                "cpu": snap.get("cpu_percent"),
                                "mem": (snap.get("memory") or {}).get("percent"),
                                "disk": snap.get("disk_free_gb"),
                                "queue": snap.get("queue")}, ensure_ascii=False) + "\n")
    except Exception as exc:
        note_swallowed('app/core/health.py:155 log', exc)


def latest() -> dict:
    """只读最近一次健康日志，任务页/技术支持用。"""
    try:
        lines = HEALTH_LOG.read_text("utf-8").strip().splitlines()
        return json.loads(lines[-1]) if lines else {}
    except Exception:
        return {}
