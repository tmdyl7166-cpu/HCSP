"""P7A-TAIL-001 单测：复核窗口必须沿用首轮锚点锁定的那张脸。

背景（V4 实测）：`registry.evaluate_sequence` 没有跟踪种子时，用"本段第一帧里
最大的脸"起步。复核窗口从视频中段开始，于是锁到另一个人，真实的连续异常
（同一张脸 22→23 帧表情突变 0.83）被判成"未复现"（0.414），返工被挡。

本文件用桩引擎（无模型、无 Mock 结果拼凑）验证三件事：
1. 传种子 → 窗口跟住锚点那张脸，即使它不是画面最大脸；
2. 不传种子（默认 None）→ 行为与改动前完全一致（仍锁最大脸），老调用不受影响；
3. 复核决策确实把首轮锚点框当种子里传，且框来自锚点帧而不是窗口重新检测的结果。
"""
from __future__ import annotations

import types
import unittest
from unittest import mock

import numpy as np

from app.ai import assistant
from app.engines import registry

TARGET_BOX = [200.0, 50.0, 60.0, 60.0]      # 目标脸：小脸，靠左
OTHER_BOX = [600.0, 50.0, 120.0, 120.0]     # 另一个人：大脸，靠右
JUMP_FRAME = 5                               # 目标脸在第 5 帧发生表情突变


class FakeFace:
    """`_track_face` 需要 .box 与 .area；额外挂 fid/jump 供桩 _evaluate 用。"""

    def __init__(self, box, fid: str, jump: bool = False):
        self.box = list(box)
        self.fid = fid
        self.jump = jump

    @property
    def area(self) -> float:
        return float(self.box[2] * self.box[3])


class FakeEngine:
    def __init__(self):
        self.prepare_source = lambda *a, **k: None   # 让 _source_ref 走不到，纯桩

    @staticmethod
    def detect(frame):
        n = int(frame[0, 0, 0])
        return [FakeFace(TARGET_BOX, "target", jump=(n == JUMP_FRAME)),
                FakeFace(OTHER_BOX, "other")]


def _frame(n: int) -> np.ndarray:
    f = np.zeros((760, 800, 3), np.uint8)
    f[0, 0, 0] = n
    return f


def _frames(seq) -> list:
    return [_frame(n) for n in seq]


def _stub_evaluate(image, source_path, source_box, threshold, face=None, ref=None,
                   faces=None, focus=None):
    """按当前锁定的脸返回质量字典；focus_box 决定这是谁。"""
    box = list(focus.box) if focus is not None else [0.0, 0.0, 10.0, 10.0]
    fid = getattr(focus, "fid", "none")
    jump = bool(getattr(focus, "jump", False))
    return {"identity_best": 0.80, "identity_avg": 0.80, "sharpness": 90.0,
            "face_sharpness": 90.0, "background_sharpness": 80.0, "sharpness_soft_used": 0.0,
            "faces": len(faces or []), "min_face": 60.0, "verdict": "pass", "defect": "",
            "reason": "质量达标", "identity_verdict": "pass",
            "identity_evidence": {"pose_score": 0.9},
            "seam_index": 1.0, "color_step": 0.02, "blended_ratio": 0.0, "edge_stop": 0.0,
            "occlusion_ratio": 0.0, "occlusion_types": [], "occlusion_boxes": [],
            "expression": {"valid": True, "fid": fid, "jump": jump},
            "color_delta_e": 0.0, "color_score": 1.0,
            "quality_report": {"overall": 90, "grade": "A", "scores": {}, "suggestions": []},
            "quality_overall": 90, "quality_grade": "A", "quality_scores": {},
            "suggestions": [], "focus_box": [float(v) for v in box], "threshold": threshold}


def _stub_compare(prev, cur):
    """同一张脸才比表情；换脸时给一个无关的小值（与实测 0.045/0.050 同量级）。"""
    if prev.get("fid") != cur.get("fid"):
        change = 0.05
    elif cur.get("jump"):
        change = 0.90
    else:
        change = 0.02
    return {"change": change, "consistency": round(max(0.0, 1.0 - change), 3), "parts": {}}


def _plan():
    return types.SimpleNamespace(threshold=0.45)


class SequenceSeedTest(unittest.TestCase):
    """evaluate_sequence 的可选跟踪种子。"""

    def setUp(self):
        self.patches = [
            mock.patch.object(registry, "engine", lambda: FakeEngine()),
            mock.patch.object(registry, "_evaluate", _stub_evaluate),
            mock.patch.object(registry, "quality_expression",
                              types.SimpleNamespace(compare=_stub_compare)),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_sequence_without_seed_locks_largest_face(self):
        r = registry.evaluate_sequence(_frames(range(0, 7)), "src.jpg", None, 0.45)
        boxes = r["focus_boxes"]
        self.assertEqual(len(boxes), 7)
        for b in boxes:
            self.assertEqual([round(v, 1) for v in b], OTHER_BOX)
        self.assertLess(float(r["expression_worst_change"]), 0.55)

    def test_sequence_with_seed_keeps_target_face(self):
        r = registry.evaluate_sequence(_frames(range(0, 7)), "src.jpg", None, 0.45,
                                       track_box=TARGET_BOX)
        for b in r["focus_boxes"]:
            self.assertEqual([round(v, 1) for v in b], TARGET_BOX)
        self.assertGreaterEqual(float(r["expression_worst_change"]), 0.55)

    def test_default_none_equals_explicit_none(self):
        a = registry.evaluate_sequence(_frames(range(0, 7)), "src.jpg", None, 0.45)
        b = registry.evaluate_sequence(_frames(range(0, 7)), "src.jpg", None, 0.45,
                                       track_box=None)
        self.assertEqual(a["focus_boxes"], b["focus_boxes"])
        self.assertEqual(a["expression_worst_change"], b["expression_worst_change"])
        self.assertEqual(a["per_frame"], b["per_frame"])

    def test_seed_does_not_leak_into_next_call(self):
        registry.evaluate_sequence(_frames(range(0, 7)), "src.jpg", None, 0.45,
                                   track_box=TARGET_BOX)
        r = registry.evaluate_sequence(_frames(range(0, 7)), "src.jpg", None, 0.45)
        self.assertEqual([round(v, 1) for v in r["focus_boxes"][0]], OTHER_BOX)


class AnchorBoxTest(unittest.TestCase):
    """锚点框必须取自首轮锚点帧，而不是复核窗口的最大脸。"""

    def test_anchor_focus_box_uses_anchor_frame(self):
        quality = {"sample_frames": [0, 1, 2, 3],
                   "focus_boxes": [OTHER_BOX, OTHER_BOX, TARGET_BOX, TARGET_BOX],
                   "expression_worst_frame": 2}
        self.assertEqual(assistant._anchor_focus_box(quality), TARGET_BOX)

    def test_anchor_focus_box_falls_back_to_worst_frame(self):
        quality = {"sample_frames": [10, 20],
                   "focus_boxes": [TARGET_BOX, OTHER_BOX],
                   "expression_worst_frame": None, "worst_frame": 10}
        self.assertEqual(assistant._anchor_focus_box(quality), TARGET_BOX)

    def test_anchor_focus_box_none_when_unavailable(self):
        self.assertIsNone(assistant._anchor_focus_box({}))
        self.assertIsNone(assistant._anchor_focus_box(
            {"sample_frames": [1, 2], "focus_boxes": [None, None],
             "expression_worst_frame": 2}))


class DiagnoseSeedTest(unittest.TestCase):
    """_diagnose_retry_window：种子来源、放行/不放行、以及不传种子时的旧行为。"""

    def setUp(self):
        self.patches = [
            mock.patch.object(registry, "engine", lambda: FakeEngine()),
            mock.patch.object(registry, "_evaluate", _stub_evaluate),
            mock.patch.object(registry, "quality_expression",
                              types.SimpleNamespace(compare=_stub_compare)),
            mock.patch.object(assistant, "_read_frame_window",
                              lambda path, start, end: _frames(range(start, end + 1))),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def _quality(self, with_seed: bool) -> dict:
        q = {"expression_worst_frame": JUMP_FRAME, "sample_frames": list(range(0, 7))}
        if with_seed:
            q["focus_boxes"] = [TARGET_BOX] * 7
            q["anchor_focus_box"] = TARGET_BOX
        return q

    def test_diagnose_confirmed_with_seed(self):
        doc = assistant._diagnose_retry_window("out.mp4", self._quality(True),
                                              "src.jpg", _plan(), span=2)
        self.assertTrue(doc["confirmed"])
        self.assertEqual(doc["bad_frames"], [JUMP_FRAME - 1, JUMP_FRAME])
        self.assertEqual(doc["max_run"], 2)
        self.assertEqual(doc["track_seed"], TARGET_BOX)
        for b in doc["focus_boxes"]:
            self.assertEqual(b, TARGET_BOX)

    def test_diagnose_without_seed_misses(self):
        doc = assistant._diagnose_retry_window("out.mp4", self._quality(False),
                                              "src.jpg", _plan(), span=2)
        self.assertFalse(doc["confirmed"])
        self.assertEqual(doc["bad_frames"], [])
        self.assertIsNone(doc["track_seed"])
        for b in doc["focus_boxes"]:
            self.assertEqual(b, OTHER_BOX)

    def test_diagnose_forwards_seed_kwarg(self):
        captured = {}

        def fake_seq(frames, source_path, source_box=None, threshold=0.45, **kw):
            captured.update(kw)
            return {"per_frame": [], "focus_boxes": [], "expression_worst_change": 0.0}

        with mock.patch.object(registry, "evaluate_sequence", fake_seq):
            assistant._diagnose_retry_window("out.mp4", self._quality(True),
                                             "src.jpg", _plan(), span=2)
            self.assertEqual(captured.get("track_box"), TARGET_BOX)
            captured.clear()
            assistant._diagnose_retry_window("out.mp4", self._quality(False),
                                             "src.jpg", _plan(), span=2)
            self.assertIsNone(captured.get("track_box"))


if __name__ == "__main__":
    unittest.main()
