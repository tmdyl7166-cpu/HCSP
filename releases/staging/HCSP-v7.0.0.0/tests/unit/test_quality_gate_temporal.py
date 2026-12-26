"""P2-07/P2-08 门禁补齐：时序稳定性维度与输出文件有效性断言的单元测试。

离线合成数据，不依赖真实人脸/GPU/模型：
- 平稳序列时序分高、不触发时序门禁；
- 闪烁/身份漂移拉低时序分并触发 temporal 缺陷；
- 输出文件无效为硬失败（fail），不允许通过；
- 时序/输出校验缺省时标记 unknown，不默认通过；
- media.validate_output_file 覆盖存在/可读/格式/尺寸分支。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.core import quality_assessment as qa  # noqa: E402
from app.core import media  # noqa: E402


def _good_metrics(**over):
    m = {
        "identity": 0.62, "pose_score": 0.10, "occlusion_ratio": 0.08,
        "expression_valid": True, "face_size": 96, "sharpness": 120,
        "color_delta_e": 6.0, "color_step": 0.05, "edge_stop": 0.20,
        "blended_ratio": 0.70, "seam_index": 0.9,
        "flicker": 4.0, "identity_std": 0.03,
        "output_validity": {"passed": True, "reasons": []},
    }
    m.update(over)
    return m


class TemporalGateTest(unittest.TestCase):
    def test_stable_sequence_temporal_score_high(self):
        rep = qa.assess_final(_good_metrics())
        self.assertIn("temporal", rep["scores"])
        self.assertGreaterEqual(rep["scores"]["temporal"], 0.75)
        self.assertNotIn("temporal", rep["defects"])
        self.assertTrue(rep["gate_results"]["temporal"]["available"])
        self.assertTrue(rep["gate_results"]["temporal"]["passed"])

    def test_flicker_and_drift_trigger_temporal_gate(self):
        rep = qa.assess_final(_good_metrics(flicker=42.0, identity_std=0.16))
        self.assertLess(rep["scores"]["temporal"], 0.6)
        self.assertIn("temporal", rep["defects"])
        self.assertFalse(rep["gate_results"]["temporal"]["passed"])
        self.assertIn("temporal", rep["gate_failures"])

    def test_identity_switch_is_strong_signal(self):
        rep = qa.assess_final(_good_metrics(identity_switch=True))
        self.assertIn("temporal", rep["defects"])
        self.assertFalse(rep["gate_results"]["temporal"]["passed"])

    def test_missing_temporal_is_unknown_not_pass(self):
        m = _good_metrics(is_sequence=True)
        m.pop("flicker")
        m.pop("identity_std")
        rep = qa.assess_final(m)
        self.assertIn("temporal", rep["missing_metrics"])
        self.assertEqual(rep["gate_results"]["temporal"]["status"], "unknown")
        self.assertFalse(rep["gate_results"]["temporal"]["passed"])

    def test_single_frame_context_marks_gates_na(self):
        m = _good_metrics()
        m.pop("flicker")
        m.pop("identity_std")
        m.pop("output_validity")
        rep = qa.assess_final(m)
        self.assertEqual(rep["gate_results"]["temporal"]["status"], "na")
        self.assertEqual(rep["gate_results"]["output"]["status"], "na")
        self.assertNotIn("temporal", rep["gate_failures"])
        self.assertNotIn("output_invalid", rep["gate_failures"])

    def test_output_invalid_is_hard_fail(self):
        rep = qa.assess_final(_good_metrics(
            output_validity={"passed": False, "reasons": ["文件损坏，无法解码"]}))
        self.assertEqual(rep["verdict"], "fail")
        self.assertIn("output_invalid", rep["defects"])
        self.assertFalse(rep["gate_results"]["output"]["passed"])

    def test_output_validity_unknown_not_default_pass(self):
        m = _good_metrics(output_expected=True)
        m.pop("output_validity")
        rep = qa.assess_final(m)
        self.assertEqual(rep["gate_results"]["output"]["status"], "unknown")
        self.assertFalse(rep["gate_results"]["output"]["passed"])


class ValidateOutputFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_image_passes(self):
        img = np.full((96, 96, 3), 120, np.uint8)
        p = self.dir / "out.png"
        ok, buf = cv2.imencode(".png", img)
        self.assertTrue(ok)
        buf.tofile(str(p))
        res = media.validate_output_file(p, min_width=64, min_height=64)
        self.assertTrue(res["passed"], res["reasons"])
        self.assertEqual(res["kind"], "image")
        self.assertEqual((res["width"], res["height"]), (96, 96))

    def test_missing_file_fails(self):
        res = media.validate_output_file(self.dir / "nope.png")
        self.assertFalse(res["passed"])
        self.assertFalse(res["exists"])

    def test_empty_file_fails(self):
        p = self.dir / "empty.png"
        p.write_bytes(b"")
        res = media.validate_output_file(p)
        self.assertFalse(res["passed"])
        self.assertFalse(res["size_ok"])

    def test_corrupt_image_fails(self):
        p = self.dir / "broken.png"
        p.write_bytes(b"not-a-real-png")
        res = media.validate_output_file(p)
        self.assertFalse(res["passed"])
        self.assertFalse(res["readable"])

    def test_unknown_format_fails(self):
        p = self.dir / "out.bin"
        p.write_bytes(b"1234")
        res = media.validate_output_file(p)
        self.assertFalse(res["passed"])
        self.assertFalse(res["format_ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
