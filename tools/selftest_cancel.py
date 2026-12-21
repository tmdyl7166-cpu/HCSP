"""安全取消专项：AI QThread、统一队列、重规划循环三处都必须尊重取消。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core.error_log import note_swallowed

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ai import assistant  # noqa: E402
from app.core.job_scheduler import JobScheduler  # noqa: E402
from app.core.jobs import JobOptions  # noqa: E402
from app.ui.ai_page import _AiJobAdapter, _Worker  # noqa: E402

RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def wait_until(fn, timeout=8.0):
    app = QApplication.instance()
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if fn():
            return True
        time.sleep(0.05)
    return False


def main() -> int:
    app = QApplication.instance() or QApplication([])
    orig_run = assistant.run_image
    state = {"calls": 0, "done": []}

    def fake_run(source, target, request, out_dir, progress=None, **kw):
        for i in range(30):
            time.sleep(0.08)
            if progress:
                progress(min(95, i * 3 + 2), f"测试推理 {i}")
        return {"output": "", "quality": {"verdict": "pass"}, "seconds": 2.4}

    assistant.run_image = fake_run

    try:
        # 1) QThread 层：cancel 后下一次进度检查抛 Cancelled，不再出结果
        w = _Worker("s.jpg", "t.jpg", "测试取消", str(ROOT / "Cache" / "cancel_test"),
                    False, parent=None)
        w.failed.connect(lambda msg: state["done"].append(("failed", msg)))
        w.done.connect(lambda res: state["done"].append(("done", res)))
        w.start()
        check("测试任务已启动", wait_until(lambda: w.isRunning(), 2.0), w.isRunning())
        w.cancel()
        ok = wait_until(lambda: bool(state["done"]) and not w.isRunning(), 8.0)
        w.wait(2000)
        kinds = [x[0] for x in state["done"]]
        check("取消后有终态", ok and kinds == ["failed"], kinds)
        check("取消原因明确", "取消" in str(state["done"][0][1] if state["done"] else ""),
              state["done"][0][1] if state["done"] else "")

        # 2) 队列层：运行中取消 -> 已取消；排队中取消 -> 立即移出且不执行
        tmp = Path(tempfile.gettempdir()) / "hcsp_cancel_state.json"
        try:
            tmp.unlink()
        except FileNotFoundError as exc:
            note_swallowed('tools/selftest_cancel.py:75 main', exc)
        sched = JobScheduler(probe=lambda: {"available_mb": 1e9, "vram": {}, "cuda": False},
                             state_path=tmp)
        jobs = []

        def launch(job):
            jobs.append(job)
            inner = _Worker("s.jpg", "t.jpg", "队列取消测试",
                            str(ROOT / "Cache" / "cancel_test"), False, parent=sched)
            return _AiJobAdapter(job, inner, lambda *_: None, lambda *_: None,
                                 lambda *_: None, sched)

        j1 = sched.submit_task("取消测试 1", "ai_image", {"target": "a.jpg"}, JobOptions(),
                               launcher=launch)
        check("第一个任务进入运行", wait_until(lambda: j1.status == "处理中", 3.0),
              j1.status)
        j2 = sched.submit_task("取消测试 2", "ai_image", {"target": "b.jpg"}, JobOptions(),
                               launcher=launch)
        check("第二个任务排队", wait_until(lambda: j2.status == "排队中", 2.0),
              j2.status)
        sched.cancel(j2.id)
        check("排队任务立即取消", j2.status == "已取消", j2.status)
        sched.cancel(j1.id)
        check("运行任务取消后停止",
              wait_until(lambda: j1.status == "已取消" and not sched._active, 8.0),
              f"{j1.status} active={sched._active}")
        check("排队任务没有被启动", len(jobs) == 1, len(jobs))
        sched.shutdown()
        try:
            tmp.unlink()
        except FileNotFoundError as exc:
            note_swallowed('tools/selftest_cancel.py:106 main', exc)

        # 3) 重规划循环：Cancelled 不能当失败去 replan，也不能写失败报告
        calls = {"n": 0}

        def cancel_run(*_a, **_kw):
            calls["n"] += 1
            raise assistant.Cancelled("用户取消")

        cancelled = False
        try:
            assistant._run_with_replan("image", cancel_run, (), {}, max_replans=2)
        except assistant.Cancelled:
            cancelled = True
        check("重规划循环向外抛取消", cancelled, "")
        check("取消不触发重规划", calls["n"] == 1, calls["n"])
    finally:
        assistant.run_image = orig_run

    total = sum(1 for r in RESULTS if r["ok"])
    print(f"\n{total}/{len(RESULTS)} 项通过")
    return 0 if total == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
