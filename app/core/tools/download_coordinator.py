"""全局下载/安装队列：一次只跑一个大任务，与 AI 大模型安装互斥。

为什么需要它：
- 首启时如果"基础分析 AI 安装""工具补齐""本地生成模型下载"各自开线程，
  会同时拉多个 GB 级文件，把磁盘/带宽/内存打满（计划 §R6）；
- 因此所有重下载都必须经过本队列，并发上限 1（可配置上限 2 但不推荐）。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from ..error_log import note_swallowed

_SERIAL = threading.Semaphore(1)
_LOCK = threading.Lock()
_QUEUE_COND = threading.Condition(_LOCK)


@dataclass(order=True)
class _Job:
    priority: int
    key: str = field(compare=False)
    fn: Callable[[], object] = field(compare=False, default=lambda: None)
    on_done: Callable[[object, BaseException | None], None] | None = field(
        compare=False, default=None)
    cancelled: bool = field(compare=False, default=False)


class DownloadCoordinator:
    """极简串行队列：submit 后由单工作线程按优先级依次执行。"""

    def __init__(self, max_workers: int = 1) -> None:
        self._max = max(1, int(max_workers))
        self._queue: list[_Job] = []
        self._running: str = ""
        self._threads = 0
        self._stop = False

    def submit(self, key: str, fn: Callable[[], object], *,
               priority: int = 5, on_done=None) -> bool:
        with _QUEUE_COND:
            if any(job.key == key and not job.cancelled for job in self._queue):
                return False
            self._queue.append(_Job(priority=int(priority), key=str(key), fn=fn,
                                    on_done=on_done))
            self._queue.sort()
            if self._threads < self._max:
                self._threads += 1
                threading.Thread(target=self._work, name="download-coordinator",
                                 daemon=True).start()
            _QUEUE_COND.notify_all()
        return True

    def cancel(self, key: str) -> bool:
        with _QUEUE_COND:
            for job in self._queue:
                if job.key == key and not job.cancelled:
                    job.cancelled = True
                    return True
        return False

    def cancel_all(self) -> int:
        with _QUEUE_COND:
            removed = sum(1 for job in self._queue if not job.cancelled)
            for job in self._queue:
                job.cancelled = True
            return removed

    def pending(self) -> list[str]:
        with _QUEUE_COND:
            return [job.key for job in self._queue if not job.cancelled]

    def is_busy(self) -> bool:
        with _QUEUE_COND:
            return bool(self._running)

    def wait_idle(self, timeout: float = 30.0) -> bool:
        deadline = time.time() + max(0.0, timeout)
        while time.time() < deadline:
            with _QUEUE_COND:
                if not self._queue and not self._running and self._threads == 0:
                    return True
            time.sleep(0.1)
        return False

    def shutdown(self) -> None:
        with _QUEUE_COND:
            self._stop = True
            for job in self._queue:
                job.cancelled = True
            _QUEUE_COND.notify_all()

    def _work(self) -> None:
        while True:
            job: _Job | None = None
            with _QUEUE_COND:
                while not self._stop and not any(not j.cancelled for j in self._queue):
                    _QUEUE_COND.wait(timeout=1.0)
                if self._stop:
                    self._threads -= 1
                    if self._threads <= 0:
                        self._threads = 0
                    return
                for candidate in self._queue:
                    if not candidate.cancelled:
                        job = candidate
                        break
                if job is None:
                    continue
                self._queue.remove(job)
                self._running = job.key
            error: BaseException | None = None
            result: object = None
            with _SERIAL:
                try:
                    result = job.fn()
                except BaseException as exc:   # 交给 on_done 记录，队列本身不崩
                    error = exc
            with _QUEUE_COND:
                self._running = ""
                _QUEUE_COND.notify_all()
            if job.on_done is not None:
                try:
                    job.on_done(result, error)
                except Exception as exc:  # noqa: swallow - 回调异常不得终止队列线程
                    note_swallowed("app/core/tools/download_coordinator.py:on_done", exc)

    def run_exclusive(self, fn: Callable[[], object]):
        """把"非本队列的大任务"（如 AI 大模型安装）也串到同一把锁上。"""
        with _SERIAL:
            return fn()


_COORDINATOR: DownloadCoordinator | None = None
_COORDINATOR_LOCK = threading.Lock()


def coordinator() -> DownloadCoordinator:
    global _COORDINATOR
    with _COORDINATOR_LOCK:
        if _COORDINATOR is None:
            _COORDINATOR = DownloadCoordinator()
        return _COORDINATOR


def serial_slot():
    """给外部调用方的排他槽（上下文管理器风格返回 Semaphore）。"""
    return _SERIAL
