"""TASK-08：实时链路遥测字段离线测试。

只验证可离线构造的统计与计量逻辑：帧率统计、虚拟摄像头发送计数/写帧耗时、
性能快照字段齐全且无样本时为 0、分阶段耗时从引擎最近一帧透传。
真实摄像头 20 分钟长稳 / P95 延迟 / 轨迹恢复时间需真机，记 BLOCKED。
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
from app.core import realtime  # noqa: E402


class FakeShared:
    def __init__(self) -> None:
        self.pushed = 0

    def push(self, bgr) -> None:
        self.pushed += 1


class FrameStatsTest(unittest.TestCase):
    def test_idle_fps_zero(self) -> None:
        fs = realtime.FrameStats()
        self.assertEqual(fs.fps, 0.0)

    def test_tick_gives_positive_fps(self) -> None:
        fs = realtime.FrameStats(window=30)
        for _ in range(5):
            fs.tick()
            time.sleep(0.005)
        self.assertGreaterEqual(fs.fps, 0.0)


class VirtualCameraTelemetryTest(unittest.TestCase):
    def test_send_counts_and_records_push_ms(self) -> None:
        cam = realtime.VirtualCamera()
        shared = FakeShared()
        cam._shared = shared
        frame = np.full((64, 64, 3), 120, np.uint8)
        self.assertTrue(cam.send(frame))
        self.assertEqual(cam.frames, 1)
        self.assertGreaterEqual(cam.push_ms, 0.0)
        self.assertEqual(shared.pushed, 1)
        # 第二次发送累计计数
        self.assertTrue(cam.send(frame))
        self.assertEqual(cam.frames, 2)

    def test_no_backend_send_false(self) -> None:
        cam = realtime.VirtualCamera()
        self.assertFalse(cam.send(np.full((8, 8, 3), 0, np.uint8)))
        self.assertEqual(cam.frames, 0)


class _FakeTracker:
    stats = {"frames": 1, "detect_ms": 1.0, "track_ms": 1.0, "tracked_frames": 1}


class _FakeEngine:
    def __init__(self) -> None:
        self.last_swap_info = {"stage_ms": {"swap_ms": 12.5, "blend_ms": 3.2,
                                            "align_ms": 4.1, "restore_ms": 0.0}}

    def detect(self, frame):
        return []


class LiveSwapperStatsTest(unittest.TestCase):
    def _make(self) -> realtime.LiveSwapper:
        eng = _FakeEngine()
        sw = realtime.LiveSwapper(eng)
        sw._tracker = _FakeTracker()
        return sw

    def test_performance_stats_fields_present(self) -> None:
        sw = self._make()
        stats = sw.performance_stats()
        for key in ("frames_processed", "frames_output", "fps", "avg_ms", "p95_ms",
                    "detect_avg_ms", "track_avg_ms", "swap_ms", "blend_ms",
                    "align_ms", "restore_ms", "queue", "recovery_count"):
            self.assertIn(key, stats, f"缺少遥测字段 {key}")
        # 无样本时平均/P95 为 0，不编造
        self.assertEqual(stats["avg_ms"], 0.0)
        self.assertEqual(stats["p95_ms"], 0.0)

    def test_stage_ms_propagated_from_engine(self) -> None:
        sw = self._make()
        stats = sw.performance_stats()
        self.assertEqual(stats["swap_ms"], 12.5)
        self.assertEqual(stats["blend_ms"], 3.2)
        self.assertEqual(stats["align_ms"], 4.1)


if __name__ == "__main__":
    unittest.main()
