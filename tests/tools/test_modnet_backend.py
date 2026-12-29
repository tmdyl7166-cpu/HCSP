"""P2 契约测试：MODNet 权重锁 / 输入对齐 / 退化拒绝 / 分层回退接线。

这里只验证“可离线判定的逻辑与接线”，真实权重推理与画质对比由
``tools/verification/p2_modnet_check.py`` + OPERATION_LOG OP-0054 的真实证据承担，
不用假模型冒充真实推理。
"""
from __future__ import annotations

import unittest

import numpy as np

from app.core import sam2_segmenter
from app.core.settings import settings
from app.core.tools.adapters import modnet
from app.core.tools.tool_manifest import get as get_tool
from app.engines import registry as engines


class _StubSession:
    def __init__(self, out: np.ndarray) -> None:
        self._out = out
        self.calls = 0

    def run(self, _outputs, _feeds):
        self.calls += 1
        return [self._out]


def _install_stub(out: np.ndarray) -> _StubSession:
    """把适配器会话替换成返回指定输出的 Stub（只测预处理/校验分支）。"""
    stub = _StubSession(out)
    modnet.release()
    modnet._SESS = stub            # noqa: SLF001 测试专用注入
    modnet._IO = ("input", [-1, 3, -1, -1])   # noqa: SLF001
    return stub


class TestManifestLock(unittest.TestCase):
    def test_weight_lock_matches_downloaded_asset(self) -> None:
        spec = get_tool("modnet")
        self.assertEqual(spec.tool_id, "modnet")
        self.assertEqual(spec.files[0].size, 25_888_640)
        self.assertEqual(spec.files[0].sha256.lower(),
                         "07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9")
        self.assertIn("Apache-2.0", spec.license_id or "")
        self.assertEqual(spec.license_commercial, "ok", "Apache-2.0 可商用，不应加授权门禁")
        self.assertFalse(spec.unlock_setting or "", "MODNet 不需要授权解锁设置")

    def test_exported_io_is_dynamic(self) -> None:
        """该 ONNX 导出为动态轴；固定轴常量会让人像被硬压成方图。"""
        modnet.release()
        try:
            h, w = modnet.input_shape()
        except Exception as exc:  # 权重缺失时跳过（真实推理由验收脚本承担）
            self.skipTest(f"权重不可用：{exc}")
        self.assertEqual((h, w), (None, None))


class TestFitAlignment(unittest.TestCase):
    def test_keeps_aspect_ratio(self) -> None:
        self.assertEqual(modnet._fit(900, 1600), (576, 1024))   # 长边 1024、比例不变
        self.assertEqual(modnet._fit(790, 300), (800, 320))     # 竖幅不被压成方图

    def test_aligns_to_32_and_min_size(self) -> None:
        h, w = modnet._fit(200, 100)
        self.assertEqual((h, w), (224, 160))
        for size in (modnet._fit(1080, 1920), modnet._fit(333, 777)):
            self.assertEqual(size[0] % modnet._STEP, 0)
            self.assertEqual(size[1] % modnet._STEP, 0)
            self.assertLessEqual(max(size), modnet._MAX_SIZE)


class TestPredictGuards(unittest.TestCase):
    def tearDown(self) -> None:
        modnet.release()

    def test_flat_alpha_is_not_a_result(self) -> None:
        _install_stub(np.zeros((1, 1, 160, 160), dtype=np.float32))
        with self.assertRaises(modnet.ToolNotReady):
            modnet.predict_alpha(np.zeros((64, 64, 3), dtype=np.uint8))

    def test_nan_output_rejected(self) -> None:
        bad = np.full((1, 1, 160, 160), np.nan, dtype=np.float32)
        _install_stub(bad)
        with self.assertRaises(ValueError):
            modnet.predict_alpha(np.zeros((64, 64, 3), dtype=np.uint8))

    def test_alpha_resized_back_to_input(self) -> None:
        grad = np.tile(np.linspace(0, 1, 160, dtype=np.float32), (160, 1))
        _install_stub(grad.reshape(1, 1, 160, 160))
        alpha = modnet.predict_alpha(np.full((90, 120, 3), 200, dtype=np.uint8))
        self.assertEqual(alpha.shape, (90, 120))
        self.assertEqual(alpha.dtype, np.float32)
        self.assertGreaterEqual(float(alpha.min()), 0.0)
        self.assertLessEqual(float(alpha.max()), 1.0)


class TestFallbackChain(unittest.TestCase):
    def setUp(self) -> None:
        self._old = settings.get("segmentation_backend", "auto")

    def tearDown(self) -> None:
        settings.set("segmentation_backend", self._old)
        sam2_segmenter.release_session()

    @staticmethod
    def _person() -> np.ndarray:
        img = np.zeros((240, 180, 3), np.uint8)
        img[:, :] = (32, 32, 32)
        cv2 = __import__("cv2")
        cv2.ellipse(img, (90, 130), (55, 95), 0, 0, 360, (190, 180, 175), -1)
        cv2.circle(img, (90, 60), 34, (150, 160, 170), -1)
        return img

    def test_grabcut_setting_skips_modnet(self) -> None:
        settings.set("segmentation_backend", "grabcut")
        got = sam2_segmenter.segment_person(self._person(), feather=0.0)
        self.assertNotEqual(got["backend"], "modnet")
        self.assertIsNotNone(got["mask"])
        self.assertFalse(got["ai"])

    def test_modnet_failure_falls_back_with_reason(self) -> None:
        settings.set("segmentation_backend", "auto")
        old = sam2_segmenter._modnet_alpha

        def boom(_image):
            return None, "MODNet 推理失败：ToolNotReady: 权重缺失"

        sam2_segmenter._modnet_alpha = boom
        try:
            got = sam2_segmenter.segment_person(self._person(), feather=0.0)
        finally:
            sam2_segmenter._modnet_alpha = old
        self.assertIn(got["backend"], ("grabcut", "ellipse", "sam2"))
        self.assertIn("MODNet", got["note"])
        self.assertIsNotNone(got["mask"])

    def test_portrait_mask_reports_backend(self) -> None:
        settings.set("segmentation_backend", "grabcut")
        mask, ellipse, backend = engines._portrait_mask(self._person(), None)
        self.assertEqual(mask.shape, (240, 180))
        self.assertIsInstance(backend, str)
        self.assertEqual(bool(ellipse), backend == "ellipse")

    def test_background_result_carries_mask_backend(self) -> None:
        settings.set("segmentation_backend", "grabcut")
        res = engines.get("replace_background").run(
            image=self._person(), mode="color", color="#2B6CB0", feather=0.0)
        self.assertIn("mask_backend", res)
        self.assertIn("分割后端", res["note"])
        self.assertEqual(res["image"].shape, (240, 180, 3))
        # 背景区域被替换成 #2B6CB0，人物中心保持原像素
        self.assertGreater(int(res["image"][5, 5, 0]), 150)     # B 通道
        self.assertLess(int(res["image"][5, 5, 2]), 90)        # R 通道

    def test_status_lists_tiers(self) -> None:
        got = sam2_segmenter.status()
        self.assertIn("tiers", got)
        self.assertEqual(got["tiers"][-2:], ["grabcut", "ellipse"])
        if got["backend"] == "modnet":
            self.assertEqual(got["tiers"][0], "modnet")


if __name__ == "__main__":
    unittest.main()
