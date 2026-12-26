"""统一任务管理测试（v6.3.0 §5.6）。

覆盖：统一状态定义与别名归一化、任务优先级排队、暂停/恢复/取消、
运行中任务不允许抢占式暂停、重试保留优先级、状态持久化包含优先级。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal  # noqa: E402

from app.core import task_status as TS  # noqa: E402
from app.core.job_scheduler import JobScheduler  # noqa: E402
from app.core.jobs import Job, JobOptions  # noqa: E402
from app.core.task_state import JobStateStore, job_from_record, job_to_record  # noqa: E402


class FakeWorker(QObject):
    tick = Signal(str, int, str)
    done = Signal(str, dict)
    fail = Signal(str, str)

    def __init__(self, job, delay_ms=60, log=None):
        super().__init__()
        self.job = job
        self.delay_ms = delay_ms
        self.log = log
        self._cancel = False

    def start(self):
        if self.log is not None:
            self.log.append(self.job.title)
        QTimer.singleShot(self.delay_ms, self._finish)

    def _finish(self):
        if self._cancel:
            self.fail.emit(self.job.id, "已取消")
        else:
            self.done.emit(self.job.id, {"output": "out.mp4", "note": "ok"})

    def cancel(self):
        self._cancel = True

    def isRunning(self):
        return False


def wait(app, predicate, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


class TaskStatusTest(unittest.TestCase):
    def test_constants_and_aliases(self):
        self.assertEqual(TS.normalize("排队中"), TS.QUEUED)
        self.assertEqual(TS.normalize("running"), TS.RUNNING)
        self.assertEqual(TS.normalize("completed"), TS.DONE)
        self.assertEqual(TS.normalize("error"), TS.FAILED)
        self.assertEqual(TS.normalize("canceled"), TS.CANCELLED)
        self.assertEqual(TS.normalize("paused"), TS.PAUSED)
        self.assertEqual(TS.normalize("未知状态"), TS.QUEUED)
        self.assertEqual(TS.key_of("已完成"), "done")

    def test_predicates(self):
        self.assertTrue(TS.is_active(TS.RUNNING))
        self.assertTrue(TS.is_active("retrying"))
        self.assertFalse(TS.is_active(TS.QUEUED))
        self.assertTrue(TS.is_pending(TS.PAUSED))
        self.assertTrue(TS.is_terminal(TS.DONE))
        self.assertFalse(TS.is_terminal(TS.RUNNING))
        self.assertTrue(TS.is_retryable(TS.FAILED))
        self.assertFalse(TS.is_retryable(TS.DONE))
        self.assertTrue(TS.is_cancellable(TS.RUNNING))
        self.assertTrue(TS.is_pausable(TS.QUEUED))
        self.assertFalse(TS.is_pausable(TS.RUNNING),
                         "运行中的任务不做抢占式暂停")

    def test_stage_mapping(self):
        self.assertEqual(TS.from_stage("process"), TS.RUNNING)
        self.assertEqual(TS.from_stage("done"), TS.DONE)
        self.assertEqual(TS.from_stage("failed"), TS.FAILED)
        self.assertEqual(TS.from_stage("cancelled"), TS.CANCELLED)
        self.assertEqual(TS.from_stage("unknown"), TS.RUNNING)

    def test_job_record_roundtrip_keeps_priority(self):
        job = Job(id="j1", title="t", kind="image", status=TS.QUEUED, priority=7)
        record = job_to_record(job, JobOptions())
        self.assertEqual(record["priority"], 7)
        loaded, opts = job_from_record(record)
        self.assertEqual(loaded.priority, 7)
        self.assertEqual(loaded.status, TS.QUEUED)
        self.assertIsInstance(opts, JobOptions)


class TaskStateFailureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_task_state_fail_"))

    def test_corrupt_state_is_preserved_before_next_successful_save(self):
        path = self.tmp / "state.json"
        original = b'{"jobs": [ this is damaged data '
        path.write_bytes(original)
        store = JobStateStore(path)
        self.assertEqual(store.load(), [])
        self.assertTrue(store.load_error)
        job = Job(id="new", title="new task", kind="image", status=TS.QUEUED)
        self.assertTrue(store.save([job], {job.id: JobOptions()}))
        backups = list(self.tmp.glob("state.json.corrupt_*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        self.assertEqual(store.load()[0]["id"], "new")

    def test_serialization_failure_keeps_previous_state_file(self):
        path = self.tmp / "state.json"
        path.write_text('{"jobs": []}', "utf-8")
        before = path.read_bytes()
        store = JobStateStore(path)
        job = Job(id="bad", title="temporary", kind="image", status=TS.QUEUED)
        job.title = object()  # JSON 不支持：写入必须失败，旧状态不得被覆盖
        self.assertFalse(store.save([job], {}))
        self.assertEqual(path.read_bytes(), before)


class SchedulerOrderTest(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_task_"))

    def _scheduler(self, log=None, delay=60):
        return JobScheduler(
            state_path=self.tmp / "state.json",
            probe=lambda: {"available_mb": 9000, "cuda": False, "vram": {}},
            worker_factory=lambda job, opts: FakeWorker(job, delay, log))

    def test_priority_ordering(self):
        order: list[str] = []
        sch = self._scheduler(order, delay=40)
        a = sch.submit("低优先级A", "image", {"target": "a"}, JobOptions())
        b = sch.submit("低优先级B", "image", {"target": "b"}, JobOptions())
        c = sch.submit("高优先级C", "image", {"target": "c"}, JobOptions(),
                       priority=10)
        # A 已经在跑；队列里 C 应该排在 B 前面
        self.assertEqual(sch._queue[0], c.id)
        ok = wait(self.app, lambda: all(j.status == TS.DONE for j in sch.jobs))
        self.assertTrue(ok, [j.status for j in sch.jobs])
        self.assertEqual(order[0], "低优先级A")
        self.assertEqual(order[1], "高优先级C")
        self.assertEqual(order[2], "低优先级B")
        self.assertEqual([a.id, b.id, c.id], [j.id for j in sch.jobs])
        sch.shutdown()

    def test_pause_resume_cancel(self):
        order: list[str] = []
        sch = self._scheduler(order, delay=40)
        running = sch.submit("运行中", "image", {"target": "r"}, JobOptions())
        queued = sch.submit("排队中", "image", {"target": "q"}, JobOptions())
        # 运行中的任务不支持抢占式暂停
        self.assertFalse(sch.pause(running.id))
        self.assertIn("不支持暂停", running.message)
        # 排队中的任务可以暂停与恢复
        self.assertTrue(sch.pause(queued.id))
        self.assertEqual(queued.status, TS.PAUSED)
        self.assertNotIn(queued.id, sch._queue)
        self.assertEqual(sch.health()["paused"], 1)
        self.assertTrue(sch.resume(queued.id))
        self.assertEqual(queued.status, TS.QUEUED)
        ok = wait(self.app, lambda: all(j.status == TS.DONE for j in sch.jobs))
        self.assertTrue(ok, [j.status for j in sch.jobs])
        sch.shutdown()

    def test_cancel_paused_job(self):
        order: list[str] = []
        sch = self._scheduler(order, delay=40)
        sch.submit("运行中", "image", {"target": "r"}, JobOptions())
        queued = sch.submit("排队中", "image", {"target": "q"}, JobOptions())
        self.assertTrue(sch.pause(queued.id))
        sch.cancel(queued.id)
        self.assertEqual(queued.status, TS.CANCELLED)
        self.assertTrue(TS.is_terminal(queued.status))
        wait(self.app, lambda: all(TS.is_terminal(j.status) for j in sch.jobs))
        sch.shutdown()

    def test_prioritize_reorders_queue(self):
        order: list[str] = []
        sch = self._scheduler(order, delay=40)
        sch.submit("A", "image", {"target": "a"}, JobOptions())
        sch.submit("B", "image", {"target": "b"}, JobOptions())
        c = sch.submit("C", "image", {"target": "c"}, JobOptions())
        self.assertTrue(sch.prioritize(c.id, 5))
        self.assertEqual(sch._queue[0], c.id)
        self.assertEqual(c.priority, 5)
        wait(self.app, lambda: all(j.status == TS.DONE for j in sch.jobs))
        sch.shutdown()

    def test_state_store_persists_priority(self):
        store = JobStateStore(self.tmp / "persist.json")
        job = Job(id="j", title="t", kind="image", status=TS.QUEUED, priority=3)
        self.assertTrue(store.save([job], {job.id: JobOptions()}))
        rows = store.load()
        self.assertEqual(rows[0]["priority"], 3)

    def test_state_store_persists_duration_and_history(self):
        store = JobStateStore(self.tmp / "persist2.json")
        job = Job(id="j", title="t", kind="video", status=TS.DONE, priority=1,
                  duration=12.5, started_ts=100.0, finished_ts=112.5,
                  history=[{"time": "10:00:00", "status": TS.QUEUED, "message": "入队"},
                           {"time": "10:00:12", "status": TS.DONE, "message": "完成"}])
        self.assertTrue(store.save([job], {job.id: JobOptions()}))
        loaded, _opts = job_from_record(store.load()[0])
        self.assertAlmostEqual(loaded.duration, 12.5)
        self.assertAlmostEqual(loaded.finished_ts, 112.5)
        self.assertEqual(len(loaded.history), 2)
        self.assertEqual(loaded.history[1]["status"], TS.DONE)

    def test_scheduler_records_duration_and_history(self):
        order: list[str] = []
        sch = self._scheduler(order, delay=40)
        job = sch.submit("A", "image", {"target": "a"}, JobOptions())
        self.assertTrue(wait(self.app, lambda: job.status == TS.DONE))
        self.assertGreaterEqual(job.duration, 0.0)
        self.assertGreater(job.finished_ts, 0.0)
        statuses = [h["status"] for h in job.history]
        self.assertIn(TS.QUEUED, statuses)
        self.assertIn(TS.RUNNING, statuses)
        self.assertIn(TS.DONE, statuses)
        self.assertGreaterEqual(sch.job_duration(job.id), 0.0)
        sch.shutdown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
