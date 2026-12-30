"""P7-A / R-5：返工是否修复只由缺陷类型决定（单元契约）。

覆盖用户批准的验证矩阵：
- sharpness 缺陷 → 允许 restore；
- expression / flicker / seam / color_step / identity / occlusion → 不执行 restore；
- 多缺陷并存（含 sharpness）→ restore 决策正确；
- 不修复时 swap 强度必须是 0.0（不能按默认强度偷跑）；
- 返工修复失败要留痕（不得当成已修复）。
真实链路证据见 docs/operations/P7A_R5_RESTORE_EVIDENCE.md（V4/V5）。
"""
import os
import tempfile
import types
import unittest
from unittest import mock

import cv2
import numpy as np

from app.ai import assistant


class RestoreDecisionTests(unittest.TestCase):
    def test_sharpness_allows_restore(self):
        d = assistant._rework_restore_decision({"defect": "sharpness", "per_frame": []})
        self.assertTrue(d["restore"])
        self.assertIn("sharpness", d["reason"])

    def test_expression_blocks_restore(self):
        d = assistant._rework_restore_decision({
            "defect": "expression",
            "per_frame": [{"frame": 12, "verdict": "retry", "defect": "expression"}]})
        self.assertFalse(d["restore"])

    def test_other_defects_block_restore(self):
        for defect in ("flicker", "seam", "color_step", "identity", "occlusion"):
            with self.subTest(defect=defect):
                d = assistant._rework_restore_decision({
                    "defect": defect,
                    "per_frame": [{"frame": 1, "verdict": "retry", "defect": defect}]})
                self.assertFalse(d["restore"])

    def test_multi_defect_with_sharpness_allows_restore(self):
        d = assistant._rework_restore_decision({
            "defect": "expression",
            "per_frame": [{"frame": 3, "verdict": "retry", "defect": "sharpness"},
                          {"frame": 9, "verdict": "retry", "defect": "expression"}]})
        self.assertTrue(d["restore"])

    def test_pass_frames_do_not_enable_restore(self):
        d = assistant._rework_restore_decision({
            "defect": "seam",
            "per_frame": [{"frame": 3, "verdict": "pass", "defect": "sharpness"},
                          {"frame": 9, "verdict": "retry", "defect": "seam"}]})
        self.assertFalse(d["restore"], "只有判不达标的 sharpness 才允许修复")

    def test_undetermined_blocks_restore(self):
        d = assistant._rework_restore_decision({"defect": "", "per_frame": []})
        self.assertFalse(d["restore"])

    def test_params_zero_strength_when_no_restore(self):
        self.assertEqual(assistant._rework_restore_params(False, {"restore_strength": 0.55}),
                         (False, 0.0))

    def test_params_uses_sched_or_base_strength(self):
        self.assertEqual(assistant._rework_restore_params(True, {"restore_strength": 0.42}),
                         (True, 0.42))
        with mock.patch.object(assistant.scheduler, "retry_restore_base_strength",
                               return_value=0.55):
            self.assertEqual(assistant._rework_restore_params(True, {}), (True, 0.55))

    def test_failure_marks_quality(self):
        q = {}
        self.assertFalse(assistant._mark_rework_restore_failure(q, 0))
        self.assertNotIn("rework_restore_failed", q)
        self.assertTrue(assistant._mark_rework_restore_failure(q, 2))
        self.assertEqual(q["rework_restore_failed"], 2)


class ReworkSegmentsRestoreTests(unittest.TestCase):
    """直接跑 _rework_segments：确认 restore 实参真的进到 swap，失败被统计。"""

    class _StubEngine:
        def __init__(self, restore_failed=0):
            self.calls = []
            self.last_swap_info = {"restore_failed": restore_failed, "restore_skipped": 1}

        def swap(self, frame, face, targets, **kw):
            self.calls.append(dict(kw))
            return frame.copy(), 1

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="p7a_r5_")
        self.target = os.path.join(self.tmp, "target.mp4")
        self.seg_path = os.path.join(self.tmp, "seg_0001.mp4")
        for path in (self.target, self.seg_path):
            self._write_video(path, 4)

    @staticmethod
    def _write_video(path, frames):
        w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 25.0, (64, 48))
        for i in range(frames):
            w.write(np.full((48, 64, 3), 10 + i * 7, np.uint8))
        w.release()

    def _run(self, restore, stub):
        seg = {"index": 1, "start": 0, "end": 4, "path": self.seg_path}
        meta = {"width": 64, "height": 48, "fps": 25.0}
        plan = types.SimpleNamespace(swap_all=True)
        with mock.patch.object(assistant.registry, "engine", return_value=stub), \
                mock.patch.object(assistant, "_outer_blend",
                                  lambda before, after, blend_p=None, **kw: (after, {})), \
                mock.patch.object(assistant, "_only_largest", lambda *a, **kw: False):
            return assistant._rework_segments(
                self.target, [seg], meta, face=None, swap_p={}, blend_p={}, plan=plan,
                embs=None, progress=lambda *a, **k: None, note="t",
                sched_args={"restore_strength": 0.55}, restore=restore)

    def test_no_restore_sends_zero_strength(self):
        stub = self._StubEngine()
        out = self._run(False, stub)
        self.assertEqual(len(stub.calls), 4)
        for call in stub.calls:
            self.assertFalse(call["restore"])
            self.assertEqual(call["restore_strength"], 0.0)
        self.assertEqual(out["restore"], False)
        self.assertEqual(out["restore_failed"], 0)

    def test_restore_path_and_failure_are_reported(self):
        stub = self._StubEngine(restore_failed=2)
        out = self._run(True, stub)
        for call in stub.calls:
            self.assertTrue(call["restore"])
            self.assertEqual(call["restore_strength"], 0.55)
        self.assertEqual(out["restore"], True)
        self.assertEqual(out["restore_failed"], 8)          # 4 帧 × 每次 2 张脸失败
        self.assertEqual(out["restore_skipped"], 4)
        q = {}
        self.assertTrue(assistant._mark_rework_restore_failure(q, out["restore_failed"]))
        self.assertEqual(q["rework_restore_failed"], 8)


if __name__ == "__main__":
    unittest.main()
