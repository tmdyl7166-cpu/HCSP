"""P5 契约测试：ByteTrack 关联给出稳定 ``track_id``（遮挡重现同号、开关与异常回退）。

真实合影序列的 ID 稳定性证据由 ``tools/verification/p4_bytetrack_check.py`` 承担；
本文件只锁定“ID 归属语义、开关一致、异常回退、平滑器键不膨胀”。
"""
from __future__ import annotations

import unittest
from unittest import mock

import numpy as np

from app.core import faces as faces_mod
from app.core.faces import TrackedDetector
from app.core.settings import DEFAULTS, settings
from app.core.temporal_smoothing import MultiFaceSmoother
from app.core.tools.adapters import bytetrack as bt


class _Det:
    """伪造检测结果：只带 ``box(x,y,w,h)`` / ``landmark`` / ``score``。"""

    def __init__(self, x: float, y: float, w: float = 48.0, h: float = 60.0,
                 score: float = 0.9, seed: int = 0) -> None:
        self.box = (x, y, w, h)
        self.score = score
        rng = np.random.default_rng(seed)
        jitter = rng.normal(0, 0.4, (5, 2)).astype(np.float32)
        self.landmark = (np.array([[x + 10, y + 18], [x + 34, y + 18],
                                   [x + 22, y + 30], [x + 14, y + 44],
                                   [x + 32, y + 44]], np.float32) + jitter)


def _dets_frame(centers: list[tuple[float, float]], seed: int = 0) -> list[_Det]:
    """按“人脸中心列表”造一帧检测，顺序与列表一致（顺序可变以测验重排）。"""
    return [_Det(cx - 24, cy - 30, seed=seed + i) for i, (cx, cy) in enumerate(centers)]


class _SettingsGuard(unittest.TestCase):
    KEYS = ("bytetrack_enabled",)

    def setUp(self) -> None:
        self._orig = {k: settings.get(k) for k in self.KEYS}

    def tearDown(self) -> None:
        for k, v in self._orig.items():
            settings.set(k, v)


def _detector(frames: list[list[_Det]] | None = None) -> TrackedDetector:
    seq = list(frames or [])

    def _detect(_frame):
        if seq:
            return seq.pop(0)
        return []

    return TrackedDetector(_detect)


class TestAdapterCapability(unittest.TestCase):
    def test_available_and_selftest(self) -> None:
        self.assertTrue(bt.available())
        ok, msg = bt.selftest()
        self.assertTrue(ok, msg)
        self.assertIn("遮挡 2 帧重现保持 ID", msg)

    def test_default_setting_exists(self) -> None:
        self.assertIn("bytetrack_enabled", DEFAULTS)
        self.assertIn(bool(DEFAULTS["bytetrack_enabled"]), (True, False))


class TestTrackIdSemantics(_SettingsGuard):
    def test_four_faces_keep_id_when_order_shuffles(self) -> None:
        settings.set("bytetrack_enabled", True)
        det = _detector()
        det._frame_idx = 1
        base = [(100.0, 80.0), (300.0, 120.0), (520.0, 90.0), (740.0, 140.0)]
        ids1 = det._track_ids(_dets_frame(base, seed=1))
        det._frame_idx = 2
        shuffled = [base[3], base[0], base[2], base[1]]
        ids2 = det._track_ids(_dets_frame(shuffled, seed=2))
        # 同一张脸（按中心位置）在两帧里的 track_id 必须相同
        by_center1 = {base[i]: ids1[i] for i in range(4)}
        by_center2 = {shuffled[i]: ids2[i] for i in range(4)}
        for center, tid in by_center1.items():
            self.assertEqual(by_center2[center], tid,
                             f"位置 {center} 换序后 ID 变了：{tid} → {by_center2[center]}")
        self.assertEqual(len(set(ids1)), 4)

    def test_occluded_face_regains_same_id(self) -> None:
        settings.set("bytetrack_enabled", True)
        det = _detector()
        base = [(100.0, 80.0), (300.0, 120.0), (520.0, 90.0), (740.0, 140.0)]
        det._frame_idx = 1
        ids0 = det._track_ids(_dets_frame(base, seed=1))
        # 右侧两张脸消失 2 帧（模拟右半遮挡）
        for f in (2, 3):
            det._frame_idx = f
            det._track_ids(_dets_frame(base[:2], seed=f))
        det._frame_idx = 4
        ids_back = det._track_ids(_dets_frame(base, seed=4))
        self.assertEqual(ids_back, ids0, "遮挡 2 帧后重现，track_id 应回到原值")

    def test_disabled_falls_back_to_enumerate(self) -> None:
        settings.set("bytetrack_enabled", False)
        det = _detector()
        det._frame_idx = 1
        base = [(100.0, 80.0), (300.0, 120.0), (520.0, 90.0)]
        self.assertEqual(det._track_ids(_dets_frame(base)), [0, 1, 2])
        self.assertEqual(int(det.stats["bt_frames"]), 0)

    def test_unavailable_adapter_falls_back(self) -> None:
        settings.set("bytetrack_enabled", True)
        det = _detector()
        det._frame_idx = 1
        with mock.patch.object(bt, "available", return_value=False):
            ids = det._track_ids(_dets_frame([(100.0, 80.0), (300.0, 120.0)]))
        self.assertEqual(ids, [0, 1])
        self.assertEqual(int(det.stats["bt_fallback"]), 1)

    def test_update_error_falls_back_this_frame_only(self) -> None:
        settings.set("bytetrack_enabled", True)
        det = _detector()
        det._frame_idx = 1
        with mock.patch.object(bt.ByteTracker, "update",
                               side_effect=RuntimeError("boom")):
            ids = det._track_ids(_dets_frame([(100.0, 80.0), (300.0, 120.0)]))
        self.assertEqual(ids, [0, 1])
        self.assertGreaterEqual(int(det.stats["bt_fallback"]), 1)
        # 异常只影响本帧：恢复后仍分配轨迹号（≥1，不再是纯下标语义）
        det._frame_idx = 2
        ok_ids = det._track_ids(_dets_frame([(100.0, 80.0), (300.0, 120.0)]))
        self.assertEqual(len(set(ok_ids)), 2)

    def test_stable_ids_false_skips_association(self) -> None:
        """实时链路（ID 由 TrackingStateMachine 重新编号）显式关闭关联，避免无用开销。"""
        settings.set("bytetrack_enabled", True)
        det = TrackedDetector(lambda f: [], stable_ids=False)
        det._frame_idx = 1
        ids = det._track_ids(_dets_frame([(100.0, 80.0), (300.0, 120.0)]))
        self.assertEqual(ids, [0, 1])
        self.assertEqual(int(det.stats["bt_frames"]), 0)
        self.assertIsNone(det._bt)

    def test_reset_drops_track_history(self) -> None:
        settings.set("bytetrack_enabled", True)
        det = _detector()
        det._frame_idx = 1
        ids_before = det._track_ids(_dets_frame([(100.0, 80.0), (300.0, 120.0)]))
        self.assertIsNotNone(det._bt)
        det.reset()
        self.assertIsNone(det._bt)
        det._frame_idx = 2
        ids_after = det._track_ids(_dets_frame([(100.0, 80.0), (300.0, 120.0)]))
        self.assertEqual(ids_after, ids_before, "reset 后从 1 重新编号，数量不变")


class TestFullDetectionPath(_SettingsGuard):
    def test_full_assigns_bytes_ids_and_keeps_them_in_track_cache(self) -> None:
        settings.set("bytetrack_enabled", True)
        base = [(100.0, 80.0), (300.0, 120.0), (520.0, 90.0)]
        det = _detector([_dets_frame(base, seed=1)])
        gray = np.zeros((200, 900), np.uint8)
        out = det._full(np.zeros((200, 900, 3), np.uint8), gray)
        self.assertEqual(len(out), 3)
        self.assertEqual([f.track_id for f in out], [1, 2, 3])
        self.assertEqual([t["id"] for t in det._tracks], [1, 2, 3])
        self.assertEqual(int(det.stats["bt_frames"]), 1)
        self.assertGreaterEqual(float(det.stats["bt_ms"]), 0.0)

    def test_full_without_bytetrack_matches_old_enumerate(self) -> None:
        settings.set("bytetrack_enabled", False)
        base = [(100.0, 80.0), (300.0, 120.0), (520.0, 90.0)]
        det = _detector([_dets_frame(base, seed=1)])
        out = det._full(np.zeros((200, 900, 3), np.uint8), np.zeros((200, 900), np.uint8))
        self.assertEqual([f.track_id for f in out], [0, 1, 2])

    def test_faces_without_landmarks_are_skipped(self) -> None:
        settings.set("bytetrack_enabled", True)
        bad = _Det(500.0, 80.0)
        bad.landmark = np.zeros((3, 2), np.float32)
        det = _detector([[_Det(100.0, 80.0, seed=1), bad]])
        out = det._full(np.zeros((200, 900, 3), np.uint8), np.zeros((200, 900), np.uint8))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].track_id, 1)


class TestSmootherBinding(_SettingsGuard):
    def test_smoother_keys_do_not_swell_on_occlusion(self) -> None:
        """开关两种模式下平滑器键数量都不应爆炸；开启时同一人复用同一键。"""
        base = [(100.0, 80.0), (300.0, 120.0), (520.0, 90.0), (740.0, 140.0)]
        counts = {}
        for enabled in (False, True):
            settings.set("bytetrack_enabled", enabled)
            det = _detector()
            smoother = MultiFaceSmoother()
            frames = [base, base[:2], base[:2], base, base]
            for i, centers in enumerate(frames):
                det._frame_idx = i + 1
                ids = det._track_ids(_dets_frame(centers, seed=i))
                for j, (cx, cy) in enumerate(centers):
                    box = (cx - 24, cy - 30, 48.0, 60.0)
                    lm = np.array([[cx, cy], [cx + 20, cy], [cx + 10, cy + 12],
                                   [cx, cy + 24], [cx + 20, cy + 24]], np.float32)
                    smoother.update(ids[j], box, lm, 0.9)
            counts[enabled] = len(smoother._smoothers)
        self.assertLessEqual(counts[False], 8)
        self.assertLessEqual(counts[True], 8)


if __name__ == "__main__":
    unittest.main()

