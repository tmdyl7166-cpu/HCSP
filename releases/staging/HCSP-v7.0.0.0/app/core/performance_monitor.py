"""帧级性能监控：只记录，不阻塞推理线程。

设计边界：
- 推理线程只做 ``perf_counter`` 与内存 deque 追加，不触碰磁盘；
- 后台线程按固定间隔把待写样本批量落到 ``Logs/perf_<task>_<stamp>.json``；
- 缓存有上限，溢出丢弃最旧样本，长时间运行不会无限涨内存；
- 与 ``app/pipeline/ledger.py`` 互补：Ledger 记任务级阶段，本模块记帧级/推理级拆解。
"""
from __future__ import annotations

import json
import shutil
import subprocess

from .subprocess_win import run as _run_win
import threading
import time
import atexit
import ctypes
import os
from collections import deque
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Iterator

import numpy as np

from .paths import LOGS_DIR
from .error_log import note_swallowed


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_ulong),
                ("dwHighDateTime", ctypes.c_ulong)]


def _filetime_seconds(ft: _FILETIME) -> float:
    return ((int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)) / 1e7


class _ResourceProbe:
    """轻量资源采样：CPU 用系统时间差，显存/进程内存放慢采样，绝不阻塞单帧。"""

    def __init__(self) -> None:
        self._cpu_last: tuple[float, float] | None = None
        self._cpu_pct = 0.0
        self._gpu_mb = 0.0
        self._rss_mb = 0.0
        self._slow_at = 0.0
        self._kernel32 = None
        # nvidia-smi 在无 GPU 环境下不存在；只探测一次，避免每 4 秒重复启动子进程
        self._nvidia_smi = shutil.which("nvidia-smi") is not None
        if os.name == "nt":
            try:
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.GetSystemTimes.argtypes = [ctypes.POINTER(_FILETIME),
                                               ctypes.POINTER(_FILETIME),
                                               ctypes.POINTER(_FILETIME)]
                k32.GetSystemTimes.restype = ctypes.c_bool
                self._kernel32 = k32
            except Exception:
                self._kernel32 = None

    def cpu_percent(self) -> float:
        if self._kernel32 is None:
            return 0.0
        try:
            idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
            if not self._kernel32.GetSystemTimes(
                    ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                return self._cpu_pct
            idle_s = _filetime_seconds(idle)
            total_s = _filetime_seconds(kernel) + _filetime_seconds(user)
            if self._cpu_last is not None:
                d_idle = idle_s - self._cpu_last[0]
                d_total = total_s - self._cpu_last[1]
                if d_total > 0:
                    self._cpu_pct = max(0.0, min(100.0, (d_total - d_idle) / d_total * 100.0))
            self._cpu_last = (idle_s, total_s)
        except Exception as exc:
            note_swallowed('app/core/performance_monitor.py:82 _ResourceProbe.cpu_percent', exc)
        return self._cpu_pct

    def process_rss_mb(self) -> float:
        """进程工作集；失败时保留上次值，不影响推理。"""
        try:
            import ctypes.wintypes as wt

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]

            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                self._rss_mb = float(pmc.WorkingSetSize) / (1024.0 * 1024.0)
        except Exception as exc:
            note_swallowed('app/core/performance_monitor.py:108 _ResourceProbe.process_rss_mb', exc)
        return self._rss_mb

    def gpu_memory_mb(self) -> float:
        if not self._nvidia_smi:
            return self._gpu_mb
        try:
            out = _run_win(
                ["nvidia-smi", "--query-gpu=memory.used",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2)
            if out.returncode == 0 and out.stdout.strip():
                self._gpu_mb = float(out.stdout.strip().splitlines()[0])
        except Exception as exc:
            note_swallowed('app/core/performance_monitor.py:122 _ResourceProbe.gpu_memory_mb', exc)
        return self._gpu_mb

    def slow_refresh(self) -> None:
        """每 5 秒刷新一次 CPU/显存/进程内存；单帧路径只读缓存。"""
        now = time.time()
        if now - self._slow_at < 4.0:
            return
        self._slow_at = now
        self.cpu_percent()
        self.process_rss_mb()
        self.gpu_memory_mb()

    def fill(self, metric: "FrameMetric") -> None:
        # 推理线程只读缓存：CPU/RSS/GPU 的系统调用全部放到后台 writer，
        # 避免高负载时 GetSystemTimes/nvidia-smi 把单帧 record 拖到几百微秒。
        if metric.cpu_percent <= 0:
            metric.cpu_percent = round(self._cpu_pct, 1)
        if metric.gpu_memory_mb <= 0:
            metric.gpu_memory_mb = round(self._gpu_mb, 1)
        if metric.rss_mb <= 0:
            metric.rss_mb = round(self._rss_mb, 1)


class ProcessingMode(str, Enum):
    REALTIME = "realtime"
    OFFLINE = "offline"

    @classmethod
    def normalize(cls, value: "ProcessingMode | str") -> "ProcessingMode":
        if isinstance(value, cls):
            return value
        try:
            return cls(str(value).lower())
        except ValueError:
            return cls.OFFLINE


@dataclass
class FrameMetric:
    """一帧的耗时拆解与资源占用；字段全部有默认值，便于逐步埋点。"""

    mode: str = ProcessingMode.OFFLINE.value
    task_id: str = "default"
    frame_index: int = -1
    detect_ms: float = 0.0
    track_ms: float = 0.0
    align_ms: float = 0.0
    swap_ms: float = 0.0
    blend_ms: float = 0.0
    restore_ms: float = 0.0
    total_ms: float = 0.0
    gpu_memory_mb: float = 0.0
    cpu_percent: float = 0.0
    rss_mb: float = 0.0
    queue_wait_ms: float = 0.0
    faces: int = 0
    restore_skipped: int = 0
    restore_failed: int = 0
    occlusion_skipped: int = 0
    timestamp: float = field(default_factory=time.time)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


def _stage_summary(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0, "avg": 0.0, "max": 0.0}
    return {
        "p50": round(_percentile(values, 50), 2),
        "p95": round(_percentile(values, 95), 2),
        "p99": round(_percentile(values, 99), 2),
        "avg": round(float(np.mean(values)), 2),
        "max": round(float(np.max(values)), 2),
    }


class PerformanceMonitor:
    """线程安全的环形指标缓存 + 后台批量写入。

    参数：
    - ``max_samples``：内存中最多保留多少条，超过丢最旧；
    - ``flush_interval_s``：后台写盘间隔，默认 5 秒；
    - ``task_id``：写入文件名的一部分，便于按任务定位；
    - ``auto_start``：首次 record 时自动启动后台线程（测试可关闭后手动 flush）。
    """

    STAGES = ("detect_ms", "track_ms", "align_ms", "swap_ms", "blend_ms",
              "restore_ms", "total_ms", "queue_wait_ms")

    def __init__(self, max_samples: int = 2000, flush_interval_s: float = 5.0,
                 task_id: str = "default", log_dir: Path | None = None,
                 auto_start: bool = True) -> None:
        self.max_samples = max(1, int(max_samples))
        self.flush_interval_s = max(0.2, float(flush_interval_s))
        self.task_id = str(task_id or "default")
        self.log_dir = Path(log_dir or LOGS_DIR)
        self._lock = threading.RLock()
        self._samples: deque[FrameMetric] = deque(maxlen=self.max_samples)
        self._pending: deque[FrameMetric] = deque(maxlen=max(64, self.max_samples * 4))
        self._stage_start: dict[str, float] = {}
        self._active: dict[str, float] = {}
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._auto_start = bool(auto_start)
        self.enabled = True
        self._last_flush = time.time()
        self._probe = _ResourceProbe()

    # ------------------------------------------------------------------
    # 阶段计时
    # ------------------------------------------------------------------
    def start_stage(self, name: str) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._stage_start[name] = time.perf_counter()

    def end_stage(self, name: str) -> float:
        if not self.enabled:
            return 0.0
        with self._lock:
            started = self._stage_start.pop(name, None)
            if started is None:
                return 0.0
            ms = (time.perf_counter() - started) * 1000.0
            self._active[name] = self._active.get(name, 0.0) + ms
            return ms

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        self.start_stage(name)
        try:
            yield
        finally:
            self.end_stage(name)

    def stage_ms(self, name: str) -> float:
        with self._lock:
            return float(self._active.get(name, 0.0))

    def reset_stages(self) -> None:
        with self._lock:
            self._stage_start.clear()
            self._active.clear()

    def consume_stages(self) -> dict[str, float]:
        with self._lock:
            out = dict(self._active)
            self._active.clear()
            self._stage_start.clear()
        return out

    # ------------------------------------------------------------------
    # 记录
    # ------------------------------------------------------------------
    def record(self, metric: FrameMetric) -> None:
        if not self.enabled:
            return
        self._probe.fill(metric)
        with self._lock:
            self._samples.append(metric)
            self._pending.append(metric)
            need_start = self._auto_start and self._thread is None
        if need_start:
            self._start_writer()
        if len(self._pending) >= max(32, self.max_samples // 4):
            self._wake.set()

    def _start_writer(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._writer_loop,
                                           name="hcsp-perf-writer", daemon=True)
            self._thread.start()

    def _writer_loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(timeout=self.flush_interval_s)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                self._probe.slow_refresh()
                self.flush()
            except Exception:
                # 监控自身不能影响主流程；失败只丢本批，不向调用方抛出。
                with self._lock:
                    self._pending.clear()

    def stop(self, flush: bool = True) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        if flush:
            try:
                self.flush()
            except Exception as exc:
                note_swallowed('app/core/performance_monitor.py:332 PerformanceMonitor.stop', exc)
        self._thread = None

    # ------------------------------------------------------------------
    # 统计 / 写盘
    # ------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            samples = list(self._samples)
            pending = len(self._pending)
        by_mode: dict[str, list[FrameMetric]] = {}
        for s in samples:
            by_mode.setdefault(s.mode, []).append(s)
        summary: dict[str, Any] = {
            "count": len(samples),
            "pending": pending,
            "max_samples": self.max_samples,
            "task_id": self.task_id,
            "updated": datetime.now().isoformat(timespec="seconds"),
        }
        for mode, items in by_mode.items():
            block = {"count": len(items)}
            for stage in self.STAGES:
                block[stage] = _stage_summary([float(getattr(x, stage, 0.0)) for x in items])
            block["faces_avg"] = round(float(np.mean([x.faces for x in items])), 2) if items else 0.0
            block["cpu_percent_avg"] = round(float(np.mean([x.cpu_percent for x in items])), 2) if items else 0.0
            block["gpu_memory_mb_max"] = round(float(np.max([x.gpu_memory_mb for x in items])), 1) if items else 0.0
            block["rss_mb_max"] = round(float(np.max([x.rss_mb for x in items])), 1) if items else 0.0
            block["restore_skipped"] = int(sum(x.restore_skipped for x in items))
            block["restore_failed"] = int(sum(x.restore_failed for x in items))
            block["occlusion_skipped"] = int(sum(getattr(x, "occlusion_skipped", 0) for x in items))
            summary[mode] = block
        return summary

    def flush(self, path: str | Path | None = None) -> Path | None:
        """批量写盘；返回写入路径。没有待写样本时返回 None。"""
        with self._lock:
            if not self._pending:
                return None
            batch, self._pending = list(self._pending), deque(maxlen=self._pending.maxlen)
        summary = self.snapshot()
        self.log_dir.mkdir(parents=True, exist_ok=True)
        if path is None:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            path = self.log_dir / f"perf_{self.task_id}_{stamp}.json"
        path = Path(path)
        payload = {
            "version": 1,
            "created": datetime.now().isoformat(timespec="milliseconds"),
            "summary": summary,
            "samples": [x.as_dict() for x in batch],
        }
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(path)
        self._last_flush = time.time()
        return path

    def clear(self) -> None:
        with self._lock:
            self._samples.clear()
            self._pending.clear()
            self._stage_start.clear()
            self._active.clear()


monitor = PerformanceMonitor()
atexit.register(monitor.stop)
