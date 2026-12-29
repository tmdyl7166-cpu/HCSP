"""P3-B 契约测试：NAFNet 权重锁 / 强度混合 / 32 对齐 / 修复链前置降噪与回退。

真实权重推理、噪声/细节/身份对比由 ``tools/verification/p3_nafnet_check.py`` 承担。
"""
from __future__ import annotations

import unittest

import numpy as np

from app.core.settings import settings
from app.core.tools.adapters import nafnet
from app.core.tools.tool_manifest import get as get_tool
from app.engines import registry as engines


class _ConstantStub:
    """固定输出（归一化 0–1 浮点），用于校验混合与形状逻辑。"""

    def __init__(self, value: float = 1.0) -> None:
        self.value = value

    def run(self, _outputs, feeds):
        x = list(feeds.values())[0]
        return [np.full_like(x, self.value, dtype=np.float32)]


class _BoomStub:
    def run(self, _outputs, _feeds):
        raise RuntimeError("ORT 内存不足")


def _install_stub(stub) -> None:
    nafnet.release()
    nafnet._SESS = stub                       # noqa: SLF001 测试注入
    nafnet._INPUT = "input"                   # noqa: SLF001
    nafnet._SHAPE = [1, 3, -1, -1]            # noqa: SLF001


class TestManifestLock(unittest.TestCase):
    def test_weight_lock_matches_downloaded_asset(self) -> None:
        spec = get_tool("nafnet")
        self.assertEqual(spec.tool_id, "nafnet")
        self.assertEqual(spec.files[0].size, 117_085_438)
        self.assertEqual(spec.files[0].sha256.lower(),
                         "092dc37894ee36f3ceef1359f73b0e566a24c9194138458cfd92b56d8f74647a")
        self.assertIn("MIT", spec.license_id or "")
        self.assertEqual(spec.license_commercial, "ok")
        self.assertFalse(spec.unlock_setting or "", "MIT 可商用，不应加授权门禁")


class TestBlend(unittest.TestCase):
    def tearDown(self) -> None:
        nafnet.release()

    def test_zero_strength_returns_input_untouched(self) -> None:
        img = np.random.default_rng(5).integers(0, 255, (40, 40, 3), dtype=np.uint8)
        out = nafnet.denoise(img, strength=0.0)
        self.assertTrue(np.array_equal(out, img))

    def test_half_strength_blends_with_original(self) -> None:
        _install_stub(_ConstantStub(1.0))
        img = np.full((32, 32, 3), 40, np.uint8)
        out = nafnet.denoise(img, strength=0.5)
        # 原图 40、模型输出 255 → 0.5 混合约 (40+255)/2
        self.assertEqual(out.shape, img.shape)
        self.assertAlmostEqual(float(out.mean()), (40 + 255) / 2, delta=2.0)

    def test_full_strength_is_model_output(self) -> None:
        _install_stub(_ConstantStub(0.0))
        img = np.full((32, 32, 3), 200, np.uint8)
        out = nafnet.denoise(img, strength=1.0)
        self.assertLessEqual(int(out.mean()), 2)

    def test_pad_aligns_to_32(self) -> None:
        img = np.zeros((100, 150, 3), np.uint8)
        padded, h, w = nafnet._pad(img)           # noqa: SLF001
        self.assertEqual((h, w), (100, 150))
        self.assertEqual(padded.shape[:2], (128, 160))
        self.assertEqual(padded.shape[1] % 32, 0)

    def test_inference_error_becomes_tool_not_ready(self) -> None:
        _install_stub(_BoomStub())
        img = np.zeros((64, 64, 3), np.uint8)
        with self.assertRaises(nafnet.ToolNotReady):
            nafnet.denoise(img, strength=0.5)


class TestRestoreWiring(unittest.TestCase):
    def setUp(self) -> None:
        self._old = (settings.get("restore_nafnet"), settings.get("restore_nafnet_strength"))

    def tearDown(self) -> None:
        settings.set("restore_nafnet", self._old[0])
        settings.set("restore_nafnet_strength", self._old[1])
        nafnet.release()

    def test_switch_off_keeps_image(self) -> None:
        settings.set("restore_nafnet", False)
        img = np.full((40, 40, 3), 77, np.uint8)
        out, doc = engines._restore_denoise(img)     # noqa: SLF001
        self.assertTrue(np.array_equal(out, img))
        self.assertEqual(doc["backend"], "none")
        self.assertIn("关闭", doc["reason"])

    def test_strength_zero_keeps_image(self) -> None:
        settings.set("restore_nafnet", True)
        settings.set("restore_nafnet_strength", 0.0)
        img = np.full((40, 40, 3), 77, np.uint8)
        out, doc = engines._restore_denoise(img)     # noqa: SLF001
        self.assertTrue(np.array_equal(out, img))
        self.assertIn("强度为 0", doc["reason"])

    def test_denoise_failure_keeps_image(self) -> None:
        settings.set("restore_nafnet", True)
        settings.set("restore_nafnet_strength", 0.5)
        old = nafnet.denoise

        def boom(_image, strength=1.0):
            raise RuntimeError("模拟推理失败")

        nafnet.denoise = boom
        try:
            img = np.full((40, 40, 3), 77, np.uint8)
            out, doc = engines._restore_denoise(img)   # noqa: SLF001
        finally:
            nafnet.denoise = old
        self.assertTrue(np.array_equal(out, img), "降噪失败必须保留原图")
        self.assertEqual(doc["backend"], "none")
        self.assertIn("失败", doc["reason"])

    def test_result_carries_denoise_field(self) -> None:
        settings.set("restore_nafnet", False)
        blank = np.full((80, 80, 3), 30, np.uint8)
        res = engines.get("restore_faces").run(image=blank, strength=1.0)
        self.assertIn("denoise", res)
        self.assertEqual(res["denoise"]["backend"], "none")
        self.assertIn("没有人脸", res["note"])

    def test_engine_spec_declares_nafnet(self) -> None:
        spec = engines.get("restore_faces").spec
        self.assertIn("NAFNet", spec.version)
        self.assertIn("NAFNet", spec.fallback)
        self.assertGreaterEqual(spec.memory_mb, 1100)


if __name__ == "__main__":
    unittest.main()
