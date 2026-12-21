"""统一任务管理界面测试（v6.3.1，离屏 Qt）。

验证 TasksPage 的真实接入逻辑（不启动主窗口）：

- 任务列表展示优先级/状态/进度/耗时/错误详情/输出位置；
- 排队任务可暂停/恢复/取消/调优先级；
- 运行中的任务点击“暂停”必须给出明确提示（不显示虚假成功）；
- 失败/已完成任务进入历史记录并可重试；
- “清空已完成”只删终态任务，不动运行/排队任务。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QObject, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app.core import task_status as TS  # noqa: E402
from app.core.job_scheduler import JobScheduler  # noqa: E402
from app.core.jobs import JobOptions  # noqa: E402
from app.ui.pages_extra import TasksPage  # noqa: E402


class FakeWorker(QObject):
    tick = Signal(str, int, str)
    done = Signal(str, dict)
    fail = Signal(str, str)

    def __init__(self, job, delay_ms: int = 80) -> None:
        super().__init__()
        self.job = job
        self.delay_ms = delay_ms
        self._cancel = False

    def start(self) -> None:
        QTimer.singleShot(self.delay_ms, self._finish)

    def _finish(self) -> None:
        if self._cancel:
            self.fail.emit(self.job.id, "已取消")
        else:
            self.done.emit(self.job.id, {"output": f"/tmp/{self.job.id}.mp4",
                                         "note": "ok"})

    def cancel(self) -> None:
        self._cancel = True

    def isRunning(self) -> bool:
        return False

    def quit(self) -> None:
        return None

    def wait(self, ms: int = 0) -> bool:
        return True

    def deleteLater(self) -> None:  # noqa: N802
        return None


class FakeMainWindow:
    def __init__(self, scheduler: JobScheduler) -> None:
        self.jobs = scheduler
        self.job_logs: list[str] = ["[00:00:00] 测试日志"]
        self.messages: list[str] = []
        self.opened: list[str] = []

    def status_message(self, text: str) -> None:
        self.messages.append(str(text))

    def open_path(self, path: str) -> None:
        self.opened.append(str(path))


def wait(app, predicate, timeout: float = 8.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


class TasksPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_taskui_"))
        self.scheduler = JobScheduler(
            state_path=self.tmp / "state.json",
            probe=lambda: {"available_mb": 9000, "cuda": False, "vram": {}},
            worker_factory=lambda job, opts: FakeWorker(job, 60))
        self.mw = FakeMainWindow(self.scheduler)
        self.page = TasksPage(self.mw)

    def tearDown(self) -> None:
        try:
            self.scheduler.shutdown()
        finally:
            self.page.deleteLater()
            self.app.processEvents()

    def _select(self, job_id: str) -> None:
        for row in range(self.page.table.rowCount()):
            item = self.page.table.item(row, 0)
            if item is not None and item.data(0x0100) == job_id:
                self.page.table.selectRow(row)
                return
        raise AssertionError(f"表格里找不到任务 {job_id}")

    def test_table_columns_and_rows(self):
        self.page.refresh()
        self.assertEqual(self.page.table.columnCount(), len(TasksPage.COLUMNS))
        for name in ("优先级", "状态", "进度", "耗时", "错误详情", "输出位置"):
            self.assertIn(name, TasksPage.COLUMNS)
        self.assertEqual(self.page.history_table.columnCount(),
                         len(TasksPage.HISTORY_COLUMNS))
        job = self.scheduler.submit("导出 A", "video", {"target": "a.mp4"},
                                    JobOptions(), priority=3)
        self.page.refresh()
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertEqual(self.page.table.item(0, 2).text(), "3")
        self.assertEqual(self.page.table.item(0, 0).data(0x0100), job.id)
        self.page.table.selectRow(0)
        self.assertEqual(self.page._selected_job_id(), job.id)
        self.assertTrue(wait(self.app, lambda: job.status == TS.DONE))

    def test_pause_running_job_shows_explicit_message(self):
        running = self.scheduler.submit("运行中任务", "image", {"target": "r"},
                                        JobOptions())
        self.page.refresh()
        self._select(running.id)
        with mock.patch.object(QMessageBox, "information") as info:
            self.page._pause()
        self.assertTrue(info.called, "运行中任务暂停失败必须明确提示")
        args = info.call_args[0]
        self.assertIn("无法暂停运行中的任务", args[1])
        self.assertIn("不支持抢占式暂停", args[2])
        self.assertEqual(running.status, TS.RUNNING)
        self.assertIn("不支持暂停", running.message)
        self.assertFalse(any("已暂停" in m for m in self.mw.messages),
                         "不得显示虚假的暂停成功")
        self.assertTrue(wait(self.app, lambda: running.status == TS.DONE))

    def test_pause_resume_queued_job(self):
        running = self.scheduler.submit("运行中", "image", {"target": "r"}, JobOptions())
        queued = self.scheduler.submit("排队中", "image", {"target": "q"}, JobOptions())
        self.page.refresh()
        self._select(queued.id)
        self.page._pause()
        self.assertEqual(queued.status, TS.PAUSED)
        self.assertTrue(any("已暂停" in m for m in self.mw.messages))
        self.page.refresh()
        self._select(queued.id)
        self.page._resume()
        self.assertEqual(queued.status, TS.QUEUED)
        self.assertTrue(wait(self.app, lambda: all(j.status == TS.DONE
                                                   for j in self.scheduler.jobs)))
        self.assertTrue(running.status == TS.DONE)

    def test_prioritize_and_cancel_from_ui(self):
        running = self.scheduler.submit("运行中", "image", {"target": "r"}, JobOptions())
        queued = self.scheduler.submit("排队中", "image", {"target": "q"}, JobOptions())
        self.page.refresh()
        self._select(queued.id)
        self.page._prioritize(+5)
        self.assertEqual(queued.priority, 5)
        self.page._prioritize(-2)
        self.assertEqual(queued.priority, 3)
        self.page.refresh()
        self._select(queued.id)
        self.page._cancel()
        self.assertEqual(queued.status, TS.CANCELLED)
        self.assertTrue(wait(self.app, lambda: running.status == TS.DONE))

    def test_history_retry_and_clear(self):
        failed = self.scheduler.submit("会失败", "image", {"target": "f"}, JobOptions())
        self.scheduler._on_fail(failed.id, "模拟失败")
        done = self.scheduler.submit("会完成", "image", {"target": "d"}, JobOptions())
        self.assertTrue(wait(self.app, lambda: done.status == TS.DONE))
        self.page.refresh()
        self.assertEqual(self.page.history_table.rowCount(), 2)
        rows = [r for r in range(self.page.history_table.rowCount())
                if self.page.history_table.item(r, 2).text() == TS.FAILED]
        self.assertEqual(len(rows), 1)
        self.page.history_table.selectRow(rows[0])
        self.assertEqual(self.page._selected_job_id(self.page.history_table), failed.id)
        self.assertTrue(self.scheduler.retry(failed.id))
        self.assertIn(failed.status, (TS.QUEUED, TS.RUNNING),
                      "重试后任务回到队列并立即开始调度")
        wait(self.app, lambda: all(TS.is_terminal(j.status) for j in self.scheduler.jobs))
        self.page.refresh()
        self.page._clear()
        self.assertEqual(self.scheduler.jobs, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
