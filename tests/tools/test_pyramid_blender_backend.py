"""P4-A 契约测试：pyramid_blender 适配器 + ``_paste_back`` 多尺度门控/回退/开关一致。

真实换脸 A/B 画质与耗时证据由 ``tools/verification/p4_pyramid_check.py`` 承担；
本文件只锁定“开关语义、回退不改结果、超限退化、异常不破坏原功能”。
"""
from __future__ import annotations

import unittest

import cv2
import numpy as np

from app.core import swap as swap_mod
from app.core.settings import DEFAULTS, settings
from app.core.tools.adapters import pyramid_blender
from app.core.tools.tool_manifest import get as get_tool


def _square(seed: int = 3, size: int = 96) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 255, (size, size, 3), dtype=np.uint8)


def _paste_fixture():
    """构造 200×200 基底 + 与基底低频差异明显的补丁 + 帧→脸的仿射。"""
    base = np.zeros((200, 200, 3), np.uint8)
    base[:, :] = (40, 90, 150)
    patch = np.full((256, 256, 3), (210, 170, 120), np.uint8)
    patch[::16, :] = (240, 200, 150)          # 细节层留纹理，便于比较细节差异
    x, y, w, h, size = 40, 50, 120, 130, 256
    mat = cv2.getAffineTransform(
        np.float32([[x, y], [x + w, y], [x, y + h]]),
        np.float32([[0, 0], [size, 0], [0, size]]))
    return base, patch, mat, size


class TestManifest(unittest.TestCase):
    def test_spec_is_pure_algorithm_tool(self) -> None:
        spec = get_tool("pyramid_blender")
        self.assertEqual(spec.tool_id, "pyramid_blender")
        self.assertEqual(len(spec.files), 0, "纯 OpenCV 算法工具不应有下载权重")
        self.assertFalse(spec.auto_install, "无权重工具不应进入首启下载队列")
        self.assertIn("单尺度羽化贴回", spec.fallback)
        self.assertIn("opencv", (spec.license_id or "").lower())


class TestAdapter(unittest.TestCase):
    def test_available_on_this_build(self) -> None:
        self.assertTrue(pyramid_blender.available())

    def test_full_mask_keeps_patch(self) -> None:
        base, patch = _square(1), _square(2)
        out = pyramid_blender.blend(base, patch, np.full((96, 96), 255, np.uint8), levels=4)
        self.assertLess(float(np.abs(out.astype(np.int16) - patch.astype(np.int16)).mean()), 6.0)

    def test_zero_mask_keeps_base(self) -> None:
        base, patch = _square(1), _square(2)
        out = pyramid_blender.blend(base, patch, np.zeros((96, 96), np.uint8), levels=4)
        self.assertLess(float(np.abs(out.astype(np.int16) - base.astype(np.int16)).mean()), 6.0)

    def test_small_roi_clamps_levels(self) -> None:
        base, patch = _square(4, 24), _square(5, 24)
        out = pyramid_blender.blend(base, patch, np.full((24, 24), 200, np.uint8), levels=4)
        self.assertEqual(out.shape, base.shape)
        self.assertEqual(out.dtype, np.uint8)

    def test_shape_mismatch_raises(self) -> None:
        with self.assertRaises(ValueError):
            pyramid_blender.blend(_square(6, 40), _square(7, 48),
                                  np.full((40, 40), 255, np.uint8), levels=3)

    def test_selftest_passes(self) -> None:
        ok, detail = pyramid_blender.selftest()
        self.assertTrue(ok, detail)
        self.assertIn("半透明遮罩区间内", detail)


class TestPyramidPlan(unittest.TestCase):
    def setUp(self) -> None:
        self._orig = settings.get("pyramid_blend", "off")

    def tearDown(self) -> None:
        settings.set("pyramid_blend", self._orig)

    def test_default_is_off(self) -> None:
        """P4-A 实测无可测改善 → 出厂默认必须是单尺度（off）。"""
        self.assertEqual(DEFAULTS["pyramid_blend"], "off")
        self.assertEqual(DEFAULTS["pyramid_blend_max_roi"], 384)
        self.assertEqual(DEFAULTS["pyramid_blend_levels"], 4)

    def test_force_off_always_single(self) -> None:
        self.assertEqual(swap_mod._pyramid_plan(120, 140, force=False)[:2], (False, 1))

    def test_setting_off_single(self) -> None:
        settings.set("pyramid_blend", "off")
        self.assertFalse(swap_mod._pyramid_plan(120, 140)[0])

    def test_setting_on_under_cap_enables(self) -> None:
        settings.set("pyramid_blend", "on")
        use, levels, _ = swap_mod._pyramid_plan(120, 140)
        self.assertTrue(use, "on + ROI≤384 应启用多尺度")
        self.assertGreaterEqual(levels, 2)

    def test_setting_auto_under_cap_enables(self) -> None:
        settings.set("pyramid_blend", "auto")
        self.assertTrue(swap_mod._pyramid_plan(120, 140)[0], "auto 兼容模式按 ROI 上限判定")

    def test_roi_over_cap_falls_back(self) -> None:
        settings.set("pyramid_blend", "on")
        use, levels, reason = swap_mod._pyramid_plan(900, 520)
        self.assertFalse(use)
        self.assertEqual(levels, 1)
        self.assertIn("超过上限", reason)

    def test_unavailable_tool_falls_back(self) -> None:
        settings.set("pyramid_blend", "on")
        original = pyramid_blender.available
        pyramid_blender.available = lambda: False
        try:
            use, levels, reason = swap_mod._pyramid_plan(120, 140)
        finally:
            pyramid_blender.available = original
        self.assertFalse(use)
        self.assertEqual(levels, 1)
        self.assertIn("OpenCV", reason)


class TestPasteBackGate(unittest.TestCase):
    def test_pyramid_changes_pixels_but_off_matches_legacy(self) -> None:
        base, patch, mat, size = _paste_fixture()
        s_off, s_on = {}, {}
        off = swap_mod._paste_back(base, patch, mat, size, 0.22, color=False,
                                   stats=s_off, pyramid=False)
        legacy_again = swap_mod._paste_back(base, patch, mat, size, 0.22, color=False,
                                            stats={}, pyramid=False)
        on = swap_mod._paste_back(base, patch, mat, size, 0.22, color=False,
                                  stats=s_on, pyramid=True)
        self.assertTrue(np.array_equal(off, legacy_again), "强制单尺度必须逐像素一致")
        self.assertEqual(s_off["pyramid"]["backend"], "single")
        self.assertEqual(s_on["pyramid"]["backend"], "tool")
        diff = np.abs(off.astype(np.int16) - on.astype(np.int16))
        self.assertGreater(int(diff.max()), 0, "多尺度必须真实改变混合结果")

    def test_roi_over_cap_is_pixel_identical(self) -> None:
        base = np.zeros((900, 900, 3), np.uint8)
        base[:, :] = (30, 60, 120)
        patch = np.full((512, 512, 3), (200, 180, 140), np.uint8)
        x, y, w, h, size = 100, 120, 600, 640, 512
        mat = cv2.getAffineTransform(
            np.float32([[x, y], [x + w, y], [x, y + h]]),
            np.float32([[0, 0], [size, 0], [0, size]]))
        s_on, s_off = {}, {}
        original = settings.get("pyramid_blend", "off")
        settings.set("pyramid_blend", "on")     # 显式开，验证超限后自动退化（不依赖出厂默认）
        try:
            on_path = swap_mod._paste_back(base, patch, mat, size, 0.22, color=False,
                                           stats=s_on)
        finally:
            settings.set("pyramid_blend", original)
        off = swap_mod._paste_back(base, patch, mat, size, 0.22, color=False,
                                   stats=s_off, pyramid=False)
        self.assertEqual(s_on["pyramid"]["backend"], "single")
        self.assertIn("超过上限", s_on["pyramid"]["reason"])
        self.assertTrue(np.array_equal(on_path, off))

    def test_adapter_error_falls_back_without_changing_result(self) -> None:
        base, patch, mat, size = _paste_fixture()
        original = pyramid_blender.blend
        pyramid_blender.blend = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boost 失败"))
        try:
            s_fail = {}
            failed = swap_mod._paste_back(base, patch, mat, size, 0.22, color=False,
                                          stats=s_fail, pyramid=True)
        finally:
            pyramid_blender.blend = original
        s_off = {}
        off = swap_mod._paste_back(base, patch, mat, size, 0.22, color=False,
                                   stats=s_off, pyramid=False)
        self.assertEqual(s_fail["pyramid"]["backend"], "fallback")
        self.assertIn("RuntimeError", s_fail["pyramid"]["reason"])
        self.assertTrue(np.array_equal(failed, off), "回退结果必须与原单尺度一致")


if __name__ == "__main__":
    unittest.main()
