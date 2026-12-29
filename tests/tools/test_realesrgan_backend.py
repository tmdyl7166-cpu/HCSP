"""P3-A 契约测试：Real-ESRGAN 权重锁 / 工具权重优先 / 分块拼接 / Lanczos 回退。

真实权重推理与画质对比由 ``tools/verification/p3_realesrgan_check.py`` 承担，
这里只用 Stub 会话验证可离线判定的逻辑，不冒充真实推理。
"""
from __future__ import annotations

import unittest

import cv2
import numpy as np

from app.core import upscaler
from app.core.tools.adapters import realesrgan
from app.core.tools.tool_manifest import get as get_tool


class _RepeatStub:
    """把任意输入按 4× 最近邻放大并转回 BGR float（模拟 4× 超分会话）。"""

    def __init__(self) -> None:
        self.calls = 0

    def run(self, _outputs, feeds):
        self.calls += 1
        x = list(feeds.values())[0].astype(np.float32)
        return [np.repeat(np.repeat(x, 4, axis=2), 4, axis=3)]


def _install_stub() -> _RepeatStub:
    stub = _RepeatStub()
    realesrgan.release()
    realesrgan._SESS = stub                       # noqa: SLF001 测试注入
    realesrgan._INPUT = "input"                   # noqa: SLF001
    realesrgan._SHAPE = [1, 3, -1, -1]            # noqa: SLF001
    return stub


class TestManifestLock(unittest.TestCase):
    def test_weight_lock_matches_downloaded_asset(self) -> None:
        spec = get_tool("realesrgan")
        self.assertEqual(spec.tool_id, "realesrgan")
        self.assertEqual(spec.files[0].size, 67_051_650)
        self.assertEqual(spec.files[0].sha256.lower(),
                         "4851ec156207d271f5328605d0582eeb851e656227da8aca093ced9e60789291")
        self.assertIn("BSD-3", spec.license_id or "")
        self.assertEqual(spec.license_commercial, "ok")
        self.assertFalse(spec.unlock_setting or "", "BSD-3-Clause 可商用，不应加授权门禁")

    def test_declared_asset_rel(self) -> None:
        spec = get_tool("realesrgan")
        self.assertIn("RealESRGAN", spec.files[0].rel)
        self.assertIn("upscaler", spec.files[0].rel)


class TestTiling(unittest.TestCase):
    def tearDown(self) -> None:
        realesrgan.release()

    def test_overlap_keeps_tiles_seamless(self) -> None:
        """分块重叠区按权重平均：拼出来应与整块单跑等价，不出现接缝。"""
        _install_stub()
        img = np.random.default_rng(7).integers(0, 255, (96, 96, 3), dtype=np.uint8)
        whole = realesrgan.upscale(img, tile=512, overlap=0)
        tiled = realesrgan.upscale(img, tile=64, overlap=16)
        self.assertEqual(tiled.shape, (384, 384, 3))
        self.assertEqual(whole.shape, tiled.shape)
        diff = np.abs(tiled.astype(np.int16) - whole.astype(np.int16))
        self.assertLessEqual(int(diff.max()), 2, "重叠平均后不应出现分块接缝")

    def test_output_is_uint8_in_range(self) -> None:
        _install_stub()
        img = np.full((64, 64, 3), 128, np.uint8)
        out = realesrgan.upscale(img, tile=64, overlap=8)
        self.assertEqual(out.dtype, np.uint8)
        self.assertEqual(out.shape, (256, 256, 3))
        self.assertLessEqual(int(out.max()), 255)
        self.assertGreaterEqual(int(out.min()), 0)


class TestUpscalerChain(unittest.TestCase):
    def tearDown(self) -> None:
        realesrgan.release()

    def test_tool_weight_is_preferred(self) -> None:
        if realesrgan.available() is False:
            self.skipTest("Real-ESRGAN 权重未就绪（真实权重由验收脚本承担）")
        status = upscaler.status()
        self.assertEqual(status["backend"], "realesrgan")
        self.assertTrue(status["ai"])
        self.assertEqual(status["source"], "tool")
        self.assertIn("工具权重", status["reason"])

    def test_missing_model_falls_back_to_lanczos(self) -> None:
        old_path, old_adapter = upscaler.model_path, upscaler._tool_adapter
        upscaler.model_path = lambda: None            # noqa: SLF001 模拟权重缺失
        upscaler._tool_adapter = lambda: None          # noqa: SLF001
        try:
            img = np.random.default_rng(3).integers(0, 255, (40, 60, 3), dtype=np.uint8)
            res = upscaler.upscale(img, 2)
        finally:
            upscaler.model_path = old_path
            upscaler._tool_adapter = old_adapter
        self.assertEqual(res["backend"], "lanczos")
        self.assertFalse(res["ai"])
        self.assertTrue(res["fallback"])
        self.assertEqual(res["image"].shape, (80, 120, 3))
        self.assertIn("Lanczos", res["note"])

    def test_model_failure_falls_back_to_lanczos(self) -> None:
        old = upscaler._upscale_model
        upscaler._upscale_model = lambda *a, **k: None   # noqa: SLF001 模拟推理失败
        try:
            img = np.full((40, 40, 3), 200, np.uint8)
            res = upscaler.upscale(img, 2, use_model=True)
        finally:
            upscaler._upscale_model = old
        self.assertEqual(res["backend"], "lanczos")
        self.assertFalse(res["ai"])
        self.assertIn("回退", res["note"])

    def test_requested_scale_resizes_tool_output(self) -> None:
        """4× 模型 + 请求 2× 时要二次缩放，不能把 4× 结果当 2× 交付。"""
        _install_stub()
        img = np.full((32, 32, 3), 90, np.uint8)
        out = upscaler._upscale_model(img, 2, tile=64)   # noqa: SLF001
        self.assertEqual(out.shape, (64, 64, 3))
        self.assertTrue(np.isfinite(out.astype(np.float32)).all())


if __name__ == "__main__":
    unittest.main()
