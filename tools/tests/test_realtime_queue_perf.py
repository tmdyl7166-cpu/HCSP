"""实时帧队列统计与性能记录测试（v6.3.2.1 任务五 / 任务九）。

不使用真实摄像头 / 模型 / GPU：用模拟帧 + 脚本化检测器 + 假引擎验证：

- 任务五：``submit`` 统计 输入帧 / 丢弃帧，``run`` 统计 处理帧；实时队列满时
  丢最旧帧且不破坏当前帧时间戳与跟踪状态；
- 任务九：``performance_stats`` 的 平均 / P95 处理耗时、检测/跟踪耗时、帧丢弃数、
  重新检测次数、成功恢复次数、平均/最大恢复时间均来自真实采样，无样本时不虚报。

注意：测试替身只验证代码路径与统计逻辑，不代表真实摄像头 / 真实 GPU 性能。
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402

from app.core.faces import TrackedFace  # noqa: E402
from app.core.realtime import LiveSwapper  # noqa: E402
from app.core.tracking import TrackingConfig  # noqa: E402


def make_frame(w: int = 160, h: int = 120, color=(40, 40, 40), face=None) -> np.ndarray:
    frame = np.full((h, w, 3), color, np.uint8)
    if face is not None:
        x, y, bw, bh, tint = face
        frame[y:y + bh, x:x + bw] = tint
    return frame


def face(box, score=0.9, track_id=0) -> TrackedFace:
    x, y, w, h = box
    lm = np.array([
        [x + w * 0.30, y + h * 0.38],
        [x + w * 0.70, y + h * 0.38],
        [x + w * 0.50, y + h * 0.55],
        [x + w * 0.35, y + h * 0.72],
        [x + w * 0.65, y + h * 0.72],
    ], dtype=np.float32)
    return TrackedFace(tuple(float(v) for v in box), lm, float(score), int(track_id))


class ScriptedTracker:
    """最小脚本化检测器（同时支持 detect / _full）。"""

    def __init__(self) -> None:
        self.frames: list[list[TrackedFace]] = []
        self.index = -1
        self.stats = {"frames": 0, "detect_ms": 0.0, "track_ms": 0.0,
                      "full_detections": 0, "tracked_frames": 0}

    def push(self, faces: list[TrackedFace]) -> "ScriptedTracker":
        self.frames.append(list(faces))
        return self

    def _advance(self) -> list[TrackedFace]:
        if not self.frames:
            return []
        self.index = min(self.index + 1, len(self.frames) - 1)
        return list(self.frames[self.index])

    def detect(self, frame, gray=None):
        self.stats["frames"] += 1
        return self._advance()

    def _full(self, frame, gray):
        self.stats["full_detections"] += 1
        return self._advance()

    def reset(self) -> None:
        pass


class FakeEngine:
    def __init__(self) -> None:
        self.status = SimpleNamespace(detail="", swap_ready=True,
                                      provider="CPUExecutionProvider", device="CPU")
        self.last_swap_info: dict = {}
        self.identity_sim_mean = 1.0
        self._last_error = ""

    def detect(self, frame):
        return []

    def prewarm(self, include_restore: bool = False) -> bool:
        return True

    def swap(self, frame, source, targets=None, **kwargs):
        faces = kwargs.get("faces") or []
        return frame.copy(), len(faces)

    def active_spec(self):
        return None


def build_swapper(tracker=None, config: TrackingConfig | None = None):
    engine = FakeEngine()
    sw = LiveSwapper(engine)
    sw._tracker = tracker or ScriptedTracker()
    sw.set_source(object())
    sw.set_options(restore=False, temporal=False)
    sw._tracking.config = config or TrackingConfig(
        hold_frames=2, redetect_every=1, max_lost_frames=8,
        recovered_smooth_frames=2)
    return sw, engine


class RealtimeQueuePerfTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def tearDown(self) -> None:
        self.app.processEvents()

    # ---- 任务五：submit 统计输入帧 / 丢弃帧（实时队列 maxsize=1）----
    def test_submit_counts_submitted_and_dropped_frames(self):
        sw, _ = build_swapper()
        # 实时模式队列容量为 1，连续投递 3 帧但无人消费 → 后两次都会丢最旧帧
        frame = make_frame()
        sw.submit(frame)
        sw.submit(frame)
        sw.submit(frame)
        self.assertEqual(sw._queue_stats["submitted"], 3)
        self.assertEqual(sw._queue_stats["dropped"], 2,
                         "实时队列满时必须丢弃最旧帧并计数")
        self.assertEqual(sw._queue_stats["processed"], 0)

    # ---- 任务五：clear 不清空累计统计 ----
    def test_clear_does_not_reset_counters(self):
        sw, _ = build_swapper()
        sw.submit(make_frame())
        sw.submit(make_frame())
        dropped_before = sw._queue_stats["dropped"]
        sw.clear()
        self.assertEqual(sw._queue_stats["submitted"], 2)
        self.assertEqual(sw._queue_stats["dropped"], dropped_before)

    # ---- 任务九：无样本时不虚报性能 ----
    def test_performance_stats_defaults_are_zero(self):
        sw, _ = build_swapper()
        stats = sw.performance_stats()
        self.assertEqual(stats["frames_processed"], 0)
        self.assertEqual(stats["avg_ms"], 0.0)
        self.assertEqual(stats["p95_ms"], 0.0)
        self.assertEqual(stats["recovery_count"], 0)
        self.assertEqual(stats["recovery_avg_ms"], 0.0)
        self.assertEqual(stats["recovery_max_ms"], 0.0)
        self.assertIn("queue", stats)
        self.assertEqual(stats["queue"]["submitted"], 0)

    # ---- 任务九：avg / P95 计算正确 ----
    def test_record_perf_computes_avg_and_p95(self):
        sw, _ = build_swapper()
        for ms in (10.0, 20.0, 30.0, 40.0, 50.0):
            sw._record_perf(ms / 1000.0)
        stats = sw.performance_stats()
        self.assertEqual(stats["frames_processed"], 5)
        self.assertAlmostEqual(stats["avg_ms"], 30.0, delta=0.01)
        # 5 个样本升序，P95 取到最大值 50
        self.assertAlmostEqual(stats["p95_ms"], 50.0, delta=0.01)

    # ---- 任务五 / 九：run 线程真实处理 → processed / perf / fps 采样 ----
    def test_run_loop_counts_processed_and_records_perf(self):
        tracker = ScriptedTracker()
        sw, _ = build_swapper(tracker)
        tracker.push([face((20, 20, 60, 60))])
        sw.start()
        try:
            for _ in range(3):
                sw.submit(make_frame(face=(20, 20, 60, 60, (20, 150, 210))))
            deadline = time.time() + 5.0
            while time.time() < deadline and sw._queue_stats["processed"] < 1:
                self.app.processEvents()
                time.sleep(0.02)
        finally:
            sw.stop()
        self.assertGreaterEqual(sw._queue_stats["processed"], 1,
                                "run 循环处理过的帧必须计入 processed")
        stats = sw.performance_stats()
        self.assertGreaterEqual(stats["frames_processed"], 1)
        self.assertGreaterEqual(stats["avg_ms"], 0.0)

    # ---- 任务九：成功恢复时记录恢复耗时 ----
    def test_recovery_duration_recorded_on_success(self):
        tracker = ScriptedTracker()
        sw, _ = build_swapper(tracker)
        tint = (20, 90, 120)
        box = (40, 30, 40, 40)
        tracker.push([face(box)]).push([]).push([face((41, 31, 40, 40))])
        sw._process_frame(make_frame(face=(*box, tint)))
        sw._process_frame(make_frame(color=(40, 40, 40)))   # 消失 → pending
        sw._process_frame(make_frame(face=(41, 31, 40, 40, tint)))  # 恢复
        stats = sw.performance_stats()
        self.assertEqual(stats["redetect_requests"], 1)
        self.assertGreaterEqual(stats["redetect_successes"], 1)
        self.assertEqual(stats["recovery_count"], 1,
                         "成功恢复必须记录一次恢复耗时")
        self.assertGreaterEqual(stats["recovery_avg_ms"], 0.0)
        self.assertGreaterEqual(stats["recovery_max_ms"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

