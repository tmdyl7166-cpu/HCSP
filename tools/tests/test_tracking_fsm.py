"""实时跟踪状态机单元测试（纯逻辑，不需要模型 / 摄像头 / GPU）。

覆盖 v6.3.0 §5.1 要求的全部行为：
检测→跟踪、短暂丢失保持、重新检测、身份再确认（接受/拒绝）、
多目标隔离、置信度动态管理、低置信度安全跳过、超时重置、
场景切换重置、恢复后平滑收敛、资源释放。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from app.core.faces import TrackedFace  # noqa: E402
from app.core.tracking import (  # noqa: E402
    TrackingConfig,
    TrackingState,
    TrackingStateMachine,
)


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


def machine(**kwargs) -> TrackingStateMachine:
    cfg = TrackingConfig(hold_frames=2, redetect_every=2, max_lost_frames=8,
                         recovered_smooth_frames=3, **kwargs)
    return TrackingStateMachine(cfg)


class TrackingStateMachineTest(unittest.TestCase):
    def test_detect_then_track(self):
        m = machine()
        self.assertIs(m.state, TrackingState.DETECTING)
        upd = m.update([face((10, 10, 100, 100))], frame_index=1)
        self.assertIs(upd.state, TrackingState.TRACKING)
        self.assertEqual(len(upd.active), 1)
        self.assertFalse(upd.active[0].held)
        self.assertEqual(upd.active[0].track_state, "TRACKING")
        upd2 = m.update([face((14, 12, 100, 100))], frame_index=2)
        self.assertEqual(upd2.active[0].track_id, upd.active[0].track_id)

    def test_temporarily_lost_then_redetect(self):
        m = machine()
        m.update([face((10, 10, 100, 100))], frame_index=1)
        upd = m.update([], frame_index=2)
        self.assertIs(upd.state, TrackingState.TEMPORARILY_LOST)
        self.assertEqual(upd.active, [])
        self.assertEqual(len(upd.held), 1)
        self.assertTrue(upd.held[0].held)
        m.update([], frame_index=3)
        upd3 = m.update([], frame_index=4)
        self.assertIs(upd3.state, TrackingState.REDETECTING)
        self.assertIs(m.tracks()[0].state, TrackingState.REDETECTING)

    def test_redetect_request_throttled(self):
        m = machine()
        m.update([face((10, 10, 100, 100))], frame_index=1)
        m.update([], frame_index=2)
        m.update([], frame_index=3)
        flags = [m.update([], frame_index=i).should_redetect for i in range(4, 9)]
        self.assertTrue(any(flags))
        self.assertFalse(all(flags), "重检请求必须按 redetect_every 节流")

    def test_identity_reject_prevents_stale_reuse(self):
        m = machine()
        m.matcher = lambda *a, **k: 0.2
        first = m.update([face((10, 10, 100, 100))], frame_index=1)
        old_id = first.active[0].track_id
        m.update([], frame_index=2)
        upd = m.update([face((12, 12, 100, 100))], frame_index=3)
        self.assertEqual(upd.identity_rejected, 1)
        self.assertEqual(m.stats["identity_rejected"], 1)
        self.assertNotIn(old_id, [f.track_id for f in upd.active])
        new_face = upd.active[0]
        self.assertEqual(new_face.track_id, old_id + 1)
        np.testing.assert_allclose(new_face.landmark[0], [12 + 30, 12 + 38], atol=1e-3)

    def test_identity_accept_marks_recovered_and_refreshes_landmarks(self):
        m = machine()
        m.matcher = lambda *a, **k: 0.93
        first = m.update([face((10, 10, 100, 100))], frame_index=1)
        tid = first.active[0].track_id
        m.update([], frame_index=2)
        upd = m.update([face((40, 10, 100, 100))], frame_index=3)
        self.assertIs(upd.state, TrackingState.RECOVERED)
        self.assertEqual(upd.fresh_ids, [tid])
        self.assertEqual(upd.active[0].track_id, tid)
        np.testing.assert_allclose(upd.active[0].landmark[0], [40 + 30, 10 + 38], atol=1e-3)
        self.assertIsNotNone(m.recovery_alpha(tid))
        for i in range(4, 4 + m.config.recovered_smooth_frames + 1):
            m.update([face((40, 10, 100, 100))], frame_index=i)
        self.assertIsNone(m.recovery_alpha(tid))
        self.assertIs(m.tracks()[0].state, TrackingState.TRACKING)

    def test_geometry_fallback_without_matcher(self):
        m = machine()
        m.update([face((10, 10, 100, 100))], frame_index=1)
        m.update([], frame_index=2)
        upd = m.update([face((11, 11, 100, 100))], frame_index=3)
        self.assertIs(upd.state, TrackingState.RECOVERED)
        self.assertEqual(len(upd.active), 1)

    def test_multi_target_isolation(self):
        m = machine()
        a = face((10, 10, 100, 100), score=0.9)
        b = face((300, 10, 80, 80), score=0.9)
        first = m.update([a, b], frame_index=1)
        self.assertEqual(len(first.active), 2)
        ids = sorted(f.track_id for f in first.active)
        upd = m.update([face((12, 10, 100, 100), score=0.9)], frame_index=2)
        self.assertIs(upd.state, TrackingState.TRACKING)
        self.assertEqual(len(upd.active), 1)
        self.assertEqual(upd.active[0].track_id, ids[0])
        self.assertEqual([f.track_id for f in upd.held], [ids[1]])
        states = {t.id: t.state for t in m.tracks()}
        self.assertIs(states[ids[0]], TrackingState.TRACKING)
        self.assertIs(states[ids[1]], TrackingState.TEMPORARILY_LOST)

    def test_confidence_decay_and_low_confidence_gate(self):
        m = machine()
        m.update([face((10, 10, 100, 100), score=0.9)], frame_index=1)
        for i in range(2, 12):
            upd = m.update([face((10, 10, 100, 100), score=0.12)], frame_index=i)
        self.assertLess(m.tracks()[0].confidence, m.config.min_confidence)
        self.assertEqual(upd.active, [], "低置信度轨迹不得进入换脸")
        self.assertGreaterEqual(upd.low_confidence_skipped, 1)
        self.assertGreaterEqual(m.stats["low_confidence_skipped"], 1)

    def test_timeout_resets_tracks(self):
        m = machine()
        m.update([face((10, 10, 100, 100))], frame_index=1)
        for i in range(2, 2 + m.config.max_lost_frames + 1):
            m.update([], frame_index=i)
        self.assertEqual(m.tracks(), [], "超时轨迹必须清空，避免保留过期身份")
        self.assertGreaterEqual(m.stats["timeouts"], 1)
        upd = m.update([face((10, 10, 100, 100))], frame_index=200)
        self.assertEqual(upd.active[0].track_id, 1)
        self.assertIs(upd.state, TrackingState.TRACKING)

    def test_scene_change_resets(self):
        m = machine()
        m.update([face((10, 10, 100, 100))], frame_index=1)
        upd = m.update([face((200, 200, 100, 100))], frame_index=2, scene_changed=True)
        self.assertEqual(m.stats["scene_resets"], 1)
        self.assertIs(upd.state, TrackingState.TRACKING)
        self.assertEqual(len(upd.active), 1)
        self.assertIsNotNone(upd.reason)

    def test_transitions_logged(self):
        m = machine()
        m.update([face((10, 10, 100, 100))], frame_index=1)
        m.update([], frame_index=2)
        kinds = {(e["from"], e["to"]) for e in m.transitions}
        self.assertIn(("DETECTING", "TRACKING"), kinds)
        self.assertIn(("TRACKING", "TEMPORARILY_LOST"), kinds)
        snap = m.snapshot()
        self.assertEqual(snap["state"], "TEMPORARILY_LOST")
        self.assertEqual(snap["label"], "短暂丢失保持")

    def test_release_clears_state(self):
        m = machine()
        m.update([face((10, 10, 100, 100))], frame_index=1)
        m.release()
        self.assertEqual(m.tracks(), [])
        upd = m.update([face((10, 10, 100, 100))], frame_index=2)
        self.assertIs(upd.state, TrackingState.FAILED)
        self.assertEqual(upd.active, [])

    def test_config_from_settings_is_safe(self):
        cfg = TrackingConfig.from_settings()
        self.assertGreaterEqual(cfg.hold_frames, 0)
        self.assertGreaterEqual(cfg.redetect_every, 1)
        self.assertTrue(0.05 <= cfg.min_confidence <= 0.95)
        self.assertGreater(cfg.max_lost_frames, cfg.hold_frames)


if __name__ == "__main__":
    unittest.main(verbosity=2)
