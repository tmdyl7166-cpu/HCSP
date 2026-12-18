"""严格单任务队列与失败重试的真实验收脚本（不依赖 GUI）。

覆盖：
1. 三个任务严格按提交顺序执行，运行区间不重叠，运行中 active 始终 <= 1；
2. 外部 launcher（AI 同路径）失败后 retry 会重新调用 launcher 并完成；
3. 状态文件里的“处理中/排队中”在重启后标记为“已中断”，不自动重跑。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QCoreApplication, QThread, Signal

from app.core.job_scheduler import JobScheduler
from app.core.jobs import JobOptions
from app.core.task_state import JobStateStore, job_from_record


class FakeWorker(QThread):
    tick = Signal(str, int, str)
    done = Signal(str, dict)
    fail = Signal(str, str)

    def __init__(self, job_id, seconds=0.25, fail=False, log=None):
        super().__init__()
        self.job_id, self.seconds, self.must_fail, self.log = job_id, seconds, fail, log
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        t0 = time.time()
        if self.log is not None:
            self.log.append(("start", self.job_id, t0))
        self.tick.emit(self.job_id, 20, "处理中")
        steps = 5
        for i in range(steps):
            if self._cancel or self.must_fail:
                break
            self.msleep(int(self.seconds * 1000 / steps))
            self.tick.emit(self.job_id, 20 + (i + 1) * 16, "处理中")
        t1 = time.time()
        if self.log is not None:
            self.log.append(("end", self.job_id, t1))
        if self._cancel:
            self.fail.emit(self.job_id, "已取消")
        elif self.must_fail:
            self.fail.emit(self.job_id, "模拟失败：测试用")
        else:
            self.done.emit(self.job_id, {"output": "", "note": "ok"})


def wait(app, predicate, timeout=12.0, sampler=None):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if sampler:
            sampler()
        if predicate():
            return True
        time.sleep(0.03)
    return False


def main() -> int:
    app = QCoreApplication([])
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_serial_"))
    results = {}

    # ---- 1) 严格串行 ----
    events: list[tuple[str, str, float]] = []
    sch = JobScheduler(state_path=tmp / "serial.json", probe=lambda: {
        "available_mb": 8000, "cuda": False, "vram": {}},
        worker_factory=lambda job, opts: FakeWorker(job.id, 0.2, log=events))
    sch._max_concurrent = 1
    for i in range(3):
        sch.submit(f"串行任务{i + 1}", "image", {"target": f"t{i}"},
                   JobOptions(), scene_id="")
    max_active = 0

    def sample():
        nonlocal max_active
        max_active = max(max_active, sch.health()["active"])

    ok = wait(app, lambda: all(j.status == "已完成" for j in sch.jobs),
              timeout=10, sampler=sample)
    spans: dict[str, list[float]] = {}
    for kind, job_id, t in events:
        spans.setdefault(job_id, [0.0, 0.0])[0 if kind == "start" else 1] = t
    ids = [j.id for j in sch.jobs]
    intervals = [(spans[i][0], spans[i][1]) for i in ids]
    overlaps = [i for i in range(len(intervals) - 1)
                if intervals[i + 1][0] < intervals[i][1] - 0.001]
    starts_order = sorted(ids, key=lambda i: spans[i][0])
    results["serial"] = {
        "ok": ok and len(intervals) == 3 and not overlaps and starts_order == ids
              and max_active <= 1,
        "order": starts_order, "expected": ids, "overlaps": overlaps,
        "statuses": [j.status for j in sch.jobs],
        "max_active_seen": max_active,
    }
    # retry 前先验空：已完成任务不可重试
    results["serial"]["retry_completed_rejected"] = not sch.retry(sch.jobs[0].id)
    sch.shutdown()

    # ---- 2) launcher 失败后重试 ----
    sch2 = JobScheduler(state_path=tmp / "retry.json", probe=lambda: {
        "available_mb": 8000, "cuda": False, "vram": {}})
    calls = {"n": 0}

    def launcher(job):
        calls["n"] += 1
        return FakeWorker(job.id, 0.15, fail=(calls["n"] == 1))

    job = sch2.submit_task("AI 模拟任务", "ai_image", {"out_dir": str(tmp)}, JobOptions(),
                           launcher=launcher)
    wait(app, lambda: job.status == "失败", timeout=5)
    failed_once = job.status == "失败"
    retried = sch2.retry(job.id) if failed_once else False
    completed = wait(app, lambda: job.status == "已完成", timeout=5)
    results["launcher_retry"] = {
        "ok": failed_once and retried and completed and calls["n"] == 2,
        "failed_once": failed_once, "retry_return": retried,
        "final": job.status, "launcher_calls": calls["n"],
    }
    sch2.shutdown()

    # ---- 3) 重启恢复为已中断，不自动重跑 ----
    state = JobStateStore(tmp / "restore.json")
    from app.core.jobs import Job
    j = Job(id="job_crash", title="崩溃前任务", kind="ai_video", status="处理中",
            started="2026-12-10 10:00:00", message="处理中", payload={"out_dir": str(tmp)})
    state.save([j], {j.id: JobOptions()})
    sch3 = JobScheduler(state_path=tmp / "restore.json", probe=lambda: {
        "available_mb": 8000, "cuda": False, "vram": {}})
    restored = sch3.jobs[0] if sch3.jobs else None
    results["restore"] = {
        "ok": bool(restored) and restored.status == "已中断"
              and sch3.health()["active"] == 0 and sch3.health()["queued"] == 0,
        "status": restored.status if restored else "missing",
        "message": restored.message if restored else "",
        "auto_restarted": sch3.health()["active"] > 0,
    }
    sch3.shutdown()

    print(json.dumps({"results": results, "tmp": str(tmp)}, ensure_ascii=False, indent=2))
    all_ok = all(v.get("ok") for v in results.values())
    return 0 if all_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
