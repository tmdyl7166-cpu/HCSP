"""F4（006）：人脸区 / 背景区清晰度分离的离线不变量。

- 人脸区与背景区拉普拉斯方差必须可分别计算，互不替代；
- 空图/非法框返回 0.0（缺失指标按 unavailable 处理，不填虚构正常值）；
- ``analyze_regions`` 同时输出 ``face_sharpness`` 与 ``background_sharpness``。

本套件只验证纯函数指标，不构造真实换脸结果，不替代真机画质验收。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import quality_assessment as qa  # noqa: E402


class RegionSharpnessTest(unittest.TestCase):
    def _separated_image(self) -> np.ndarray:
        bg = np.full((64, 64, 3), 128, np.uint8)
        rng = np.random.default_rng(0)
        bg[20:44, 20:44] = rng.integers(0, 256, (24, 24, 3), dtype=np.uint8)
        return bg

    def test_face_and_background_separated(self) -> None:
        img = self._separated_image()
        box = [20, 20, 24, 24]
        face = qa.region_laplacian_var(img, box, "face")
        bg = qa.region_laplacian_var(img, box, "background")
        self.assertGreater(face, 0.0)
        self.assertGreater(bg, 0.0)
        self.assertGreater(face, bg)  # 噪声块清晰度显著高于平滑背景

    def test_empty_image_returns_zero(self) -> None:
        self.assertEqual(qa.region_laplacian_var(None, [0, 0, 10, 10], "face"), 0.0)
        self.assertEqual(qa.region_laplacian_var(None, [0, 0, 10, 10], "background"), 0.0)

    def test_invalid_box_returns_zero(self) -> None:
        img = np.full((32, 32, 3), 128, np.uint8)
        self.assertEqual(qa.region_laplacian_var(img, None, "face"), 0.0)
        self.assertEqual(qa.region_laplacian_var(img, None, "background"), 0.0)

    def test_analyze_regions_exposes_both_metrics(self) -> None:
        rng = np.random.default_rng(1)
        img = rng.integers(0, 256, (80, 80, 3), dtype=np.uint8)
        report = qa.analyze_regions(img, [10, 10, 40, 40])
        self.assertIn("face_sharpness", report)
        self.assertIn("background_sharpness", report)
        self.assertIsInstance(report["face_sharpness"], float)
        self.assertIsInstance(report["background_sharpness"], float)


class AssessFinalF4Test(unittest.TestCase):
    """006 F4：assess_final 缺失值不可用标记、人脸清晰度优先与阈值覆盖。"""

    def _good(self) -> dict:
        return {
            "identity": 0.62, "pose_score": 0.12, "occlusion_ratio": 0.05,
            "sharpness": 180.0, "face_sharpness": 120.0, "background_sharpness": 160.0,
            "color_delta_e": 3.0, "edge_stop": 0.20, "color_step": 0.04,
            "flicker": 1.0, "identity_std": 0.01, "color_jump": 2.0, "identity_switch": False,
            "faces": 1, "threshold": 0.45,
        }

    def test_missing_occlusion_not_filled_with_normal_zero(self) -> None:
        m = self._good()
        m.pop("occlusion_ratio")
        rep = qa.assess_final(m)
        self.assertNotIn("occlusion", rep["scores"])
        self.assertNotIn("structure", rep["scores"])
        self.assertIn("occlusion_ratio", rep["unavailable_metrics"])
        self.assertTrue(rep["unavailable"].get("occlusion", True))
        self.assertNotEqual(rep["verdict"], "pass")
        self.assertEqual(rep["gate_results"]["occlusion"]["status"], "unknown")

    def test_explicit_none_occlusion_also_unavailable(self) -> None:
        m = self._good()
        m["occlusion_ratio"] = None
        rep = qa.assess_final(m)
        self.assertNotIn("occlusion", rep["scores"])
        self.assertIn("occlusion_ratio", rep["unavailable_metrics"])

    def test_face_sharpness_overrides_fullframe_sharpness(self) -> None:
        # 背景纹理清晰（整帧 400），但人脸模糊（face_sharpness=8） -> 清晰度分低且判 sharpness 缺陷
        m1 = self._good()
        m1["sharpness"] = 400.0
        m1["face_sharpness"] = 8.0
        r1 = qa.assess_final(m1)
        self.assertIn("sharpness", r1["defects"])
        # 人脸清晰（220）但整帧低（5） -> 清晰度按人脸高分计
        m2 = self._good()
        m2["sharpness"] = 5.0
        m2["face_sharpness"] = 220.0
        r2 = qa.assess_final(m2)
        self.assertGreater(r2["scores"]["sharpness"], r1["scores"]["sharpness"])
        self.assertNotIn("sharpness", r2["defects"])

    def test_threshold_overrides_applied(self) -> None:
        m = self._good()
        m["occlusion_ratio"] = 0.12
        r_def = qa.assess_final(m)
        r_ov = qa.assess_final(m, threshold_overrides={"occlusion": 0.05})
        self.assertNotIn("occlusion", r_def["defects"])
        self.assertIn("occlusion", r_ov["defects"])
        self.assertEqual(r_ov["thresholds_used"]["occlusion"], 0.05)

    def test_group_scores_and_risk_notes_fields(self) -> None:
        m = self._good()
        m["anomaly_frames"] = [3, 7]
        rep = qa.assess_final(m)
        for k in ("identity", "fusion", "clarity", "continuity", "file_valid"):
            self.assertIn(k, rep["group_scores"])
        self.assertEqual(rep["anomaly_frames"], [3, 7])
        self.assertIsInstance(rep["risk_notes"], list)


if __name__ == "__main__":
    unittest.main()
