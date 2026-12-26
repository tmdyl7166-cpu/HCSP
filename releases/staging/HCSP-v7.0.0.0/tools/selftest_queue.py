"""资源预检 + 队列排队自测。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QObject, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core import job_scheduler, resources  # noqa: E402
from app.core.jobs import JobOptions  # noqa: E402

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


class FakeWorker(QObject):
    tick = Signal(str, int, str)
    done = Signal(str, dict)
    fail = Signal(str, str)

    def __init__(self, job, opts):
        super().__init__()
        self.job = job

    def start(self):
        QTimer.singleShot(120, lambda: self.done.emit(self.job.id, {"output": "out.mp4"}))

    def isRunning(self):
        return False


def main() -> int:
    print("资源预检 / 队列自测")
    print("-" * 56)
    avail = resources.available_mb()
    check("能读到可用内存", avail > 0, f"{avail:.0f} MB")
    ok, msg = resources.check_capacity(100)
    check("低需求通过预检", ok, msg)
    ok2, msg2 = resources.check_capacity(avail + 500)
    check("高需求被拦截并给出可操作提示", (not ok2) and "低于" in msg2, msg2)

    free = resources.free_disk_mb(ROOT)
    check("能读到输出磁盘剩余空间", free > 0, f"{free:.0f} MB")
    need_720 = resources.video_need_mb(1280, 720)
    check("720p 视频需求按分辨率估算", 700 <= need_720 <= 800, f"{need_720:.0f} MB")
    check("4K 需求不超过 1200", resources.video_need_mb(3840, 2160) <= 1200,
          f"{resources.video_need_mb(3840, 2160):.0f} MB")
    dok, dmsg = resources.check_disk(ROOT, 100)
    check("磁盘充足时通过", dok, dmsg)
    dok2, dmsg2 = resources.check_disk(ROOT, free + 500)
    check("磁盘不足时被拦截", (not dok2) and "低于" in dmsg2, dmsg2)

    app = QApplication.instance() or QApplication([])
    # 固定单任务串行：用假 Worker + 充裕资源探针验证排队/接力/ETA，
    # 不依赖真实模型与显卡。状态文件指向临时目录，避免污染用户任务记录。
    import tempfile
    from pathlib import Path

    state_dir = tempfile.mkdtemp(prefix="hcsp_queue_")
    sched = job_scheduler.JobScheduler(
        probe=lambda: {"available_mb": 32768.0, "vram": {"available": False},
                       "cuda": False},
        worker_factory=lambda job, opts: FakeWorker(job, opts),
        state_path=Path(state_dir) / "task_state.json")
    try:
        j1 = sched.submit("任务一", "image", {"target": "t1"}, JobOptions(), "")
        j2 = sched.submit("任务二", "image", {"target": "t2"}, JobOptions(), "")
        check("第一个任务立即开始", j1.status == "处理中", j1.status)
        check("第二个任务进入排队", j2.status == "排队中", j2.status)
        check("排队信息带位次", "排队第 1 位" in j2.message, j2.message)
        QTimer.singleShot(400, app.quit)
        app.exec()
        check("第一个任务完成", j1.status == "已完成", j1.status)
        check("队列自动接力", j2.status in ("处理中", "已完成"), j2.status)
        QTimer.singleShot(400, app.quit)
        app.exec()
        check("第二个任务最终完成", j2.status == "已完成", j2.status)

        # 有历史耗时后，排队信息应随前一个任务的进度刷新等待估算
        j3 = sched.submit("任务三", "image", {"target": "t3"}, JobOptions(), "")
        j4 = sched.submit("任务四", "image", {"target": "t4"}, JobOptions(), "")
        sched._on_tick(j3.id, 40, "处理中")
        check("排队等待估算随进度刷新", "预计等待约" in j4.message, j4.message)
        QTimer.singleShot(500, app.quit)
        app.exec()
        check("后续任务依次完成", j3.status == "已完成" and j4.status == "已完成",
              f"{j3.status}/{j4.status}")
        check("严格串行：任何时刻运行数不超过 1", sched.health()["max_concurrent"] == 1,
              sched.health()["max_concurrent"])
    finally:
        sched.shutdown()

    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
