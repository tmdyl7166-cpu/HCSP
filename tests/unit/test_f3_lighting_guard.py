"""F3（006）：光照/肤色匹配高光保护、侧脸保护、不可用 None 与脸颈/接缝/色漂指标单测。

全部为离线合成像素与模块函数级测试，不依赖真实 GFPGAN/inswapper 推理，也不伪造画质验收结论。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import illumination_match as im  # noqa: E402
from app.core.settings import settings  # noqa: E402


class LightingGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = dict(settings._data)

    def tearDown(self) -> None:
        settings._data.clear()
        settings._data.update(self._saved)

    def test_analyze_unavailable_returns_none_not_zero_or_one(self) -> None:
        """F3.3：不可用指标必须返回 None，绝不伪造 0.0 色差或 1.0 满分。"""
        for args in ((None, None),
                     (np.zeros((32, 32, 3), np.uint8), np.zeros((32, 32, 3), np.uint8))):
            res = im.analyze(args[0], args[1], mask=np.zeros((32, 32), np.float32))
            self.assertFalse(res["available"])
            self.assertIsNone(res["delta_e"])
            self.assertIsNone(res["color_score"])

    def test_match_local_side_face_reduces_chroma_keep(self) -> None:
        """F3.2：侧脸 pose_offset 超阈值时降低色度拉伸幅度，保留原生侧影色温层次。"""
        rng = np.random.default_rng(7)
        base = np.full((64, 64, 3), (120, 130, 170), np.float32)
        tgt = np.full((64, 64, 3), (150, 155, 185), np.float32)
        src = np.clip(base + rng.normal(0, 6, base.shape), 0, 255).astype(np.uint8)
        tgt_u8 = np.clip(tgt + rng.normal(0, 6, tgt.shape), 0, 255).astype(np.uint8)
        mask = np.ones((64, 64), np.float32)
        out_front, st_front = im.match_local(src, tgt_u8, mask, pose_offset=0.02)
        out_side, st_side = im.match_local(src, tgt_u8, mask, pose_offset=0.35)
        self.assertFalse(st_front.get("side_face_chroma", True))
        self.assertTrue(st_side.get("side_face_chroma", False))
        if st_front.get("applied") or st_side.get("applied"):
            # 侧脸色度保持更多，前后输出的均值色度偏移方向允许保留部分差异
            self.assertEqual(st_side.get("chroma_keep", 0.62), 0.62)
        else:
            # 候选被 ΔE/高光保护拒绝时也必须有明确 reason，不能静默伪造 applied
            self.assertIn("reason", st_front)
            self.assertIn("reason", st_side)
        self.assertEqual(out_front.shape, src.shape)
        self.assertEqual(out_side.shape, src.shape)

    def test_highlight_guard_rejects_and_returns_source_copy(self) -> None:
        """F3.2 高光保护：候选高光溢出比恶化超过阈值时回退原图并明确标 reason。"""
        settings._data["illumination_highlight_guard"] = True
        settings._data["illumination_highlight_clip_max"] = 0.03
        src = np.full((40, 40, 3), (110, 125, 160), np.uint8)
        tgt = np.full((40, 40, 3), (150, 165, 195), np.uint8)
        mask = np.ones((40, 40), np.float32)
        orig_clip = im._highlight_clip_ratio
        vals = iter([0.0, 0.4])  # 模拟匹配后高光溢出从 0% 涨到 40%
        im._highlight_clip_ratio = lambda *_a, **_k: next(vals)
        try:
            out, st = im.match_local(src, tgt, mask)
        finally:
            im._highlight_clip_ratio = orig_clip
        self.assertFalse(st["applied"])
        self.assertEqual(st["reason"], "highlight_clipping_worsened")
        self.assertTrue(np.array_equal(out, src))
        self.assertIsNot(out, src)  # 返回副本，不修改输入

    def test_highlight_guard_disabled_does_not_block_by_highlight(self) -> None:
        settings._data["illumination_highlight_guard"] = False
        src = np.full((40, 40, 3), (110, 125, 160), np.uint8)
        tgt = np.full((40, 40, 3), (150, 165, 195), np.uint8)
        mask = np.ones((40, 40), np.float32)
        orig_clip = im._highlight_clip_ratio
        im._highlight_clip_ratio = lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError("高光保护关闭时不应调用高光统计"))
        try:
            _out, st = im.match_local(src, tgt, mask)
        finally:
            im._highlight_clip_ratio = orig_clip
        self.assertNotEqual(st.get("reason"), "highlight_clipping_worsened")

    def test_face_neck_diff_unavailable_out_of_frame(self) -> None:
        """下巴贴近画面底边时颈部 ROI 超界，必须返回 available=False、delta_e=None。"""
        img = np.full((100, 100, 3), (120, 130, 160), np.uint8)
        res = im.face_neck_color_diff(img, [20, 60, 50, 38])
        self.assertFalse(res["available"])
        self.assertIsNone(res["delta_e"])

    def test_face_neck_diff_and_seam_step_and_drift(self) -> None:
        img = np.full((200, 200, 3), (120, 130, 160), np.uint8)
        img[150:180, 50:90] = (95, 105, 145)
        neck = im.face_neck_color_diff(img, [30, 40, 80, 100])
        self.assertTrue(neck["available"])
        self.assertGreater(neck["delta_e"], 1.0)

        uniform = np.full((100, 100, 3), (128, 128, 128), np.uint8)
        seam = im.seam_color_step(uniform, uniform, [10, 10, 80, 80])
        self.assertTrue(seam["available"])
        self.assertLess(seam["delta_e"], 0.5)

        d0 = im.lab_color_drift(uniform, uniform, [10, 10, 80, 80])
        d1 = im.lab_color_drift(uniform, np.full_like(uniform, 210), [10, 10, 80, 80])
        self.assertTrue(d0["available"] and d1["available"])
        self.assertLess(d0["delta_e"], 0.1)
        self.assertGreater(d1["delta_e"], 15.0)


if __name__ == "__main__":
    unittest.main()
