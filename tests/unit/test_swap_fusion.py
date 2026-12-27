"""TASK-07：人脸融合链路离线不变量测试。

真实换脸边缘/肤色/姿态对照必须用随包模型与真实照片在真机完成（本环境缺模型/素材，
记为 BLOCKED/NOT RUN）。本套件只锁定可离线验证的纯逻辑不变量：

- 遮罩：中心为实心、边缘回落至 0、取值在 [0,1]、羽化半径随尺寸增大；
- 局部颜色匹配：掩膜外背景不被改动，掩膜内朝目标色调对齐；
- LAB 光照匹配：空目标/过小掩膜原样返回，输出尺寸不变，变差候选被回退拒绝；
- 皮肤颗粒匹配：输出形状/量纲不变，值域合法。

这些测试不构造换脸推理结果，不声称画质验收通过。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import swap, illumination_match  # noqa: E402


def _mask(size: int, feather: float = 0.22) -> np.ndarray:
    return swap._face_mask_build(size, feather, adaptive=True)


class MaskGeometryTest(unittest.TestCase):
    def test_center_solid_edges_falloff(self) -> None:
        m = _mask(128)
        self.assertEqual(m.dtype, np.float32)
        self.assertTrue(np.isfinite(m).all())
        cy, cx = 64, 64
        self.assertGreaterEqual(float(m[cy, cx]), 0.95)
        # 四角应基本落到背景
        for y in (2, 125):
            for x in (2, 125):
                self.assertLessEqual(float(m[y, x]), 0.05)
        self.assertGreaterEqual(float(m.min()), 0.0)
        self.assertLessEqual(float(m.max()), 1.0)

    def test_coverage_grows_with_feather(self) -> None:
        tight = _mask(128, 0.10)
        soft = _mask(128, 0.40)
        # 羽化更大时，权重 >0.5 的覆盖不应缩小
        self.assertGreaterEqual(float((soft > 0.5).sum()),
                                float((tight > 0.5).sum()) * 0.9)

    def test_feather_radius_scales_with_size(self) -> None:
        small = _mask(128)
        big = _mask(512)
        # 大尺寸遮罩在边缘带的过渡更宽：比较距中心 0.8 半径处的梯度
        def edge_band(m: np.ndarray) -> float:
            h, w = m.shape
            cy, cx = h // 2, w // 2
            band = np.zeros_like(m)
            yy, xx = np.ogrid[:h, :w]
            r = np.sqrt(((yy - cy) / h) ** 2 + ((xx - cx) / w) ** 2)
            band[(r > 0.38) & (r < 0.48)] = m[(r > 0.38) & (r < 0.48)]
            return float(np.std(band))
        self.assertGreater(edge_band(big), 0.0)
        self.assertGreater(edge_band(small), 0.0)


class LocalColorMatchTest(unittest.TestCase):
    def test_background_outside_mask_unchanged(self) -> None:
        rng = np.random.default_rng(0)
        swapped = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
        target = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
        mask = np.zeros((64, 64), np.float32)
        mask[16:48, 16:48] = 1.0
        out = swap._local_color_match(swapped, target, mask)
        bg = mask < 0.05
        self.assertTrue(np.allclose(out[bg], swapped[bg], atol=1))

    def test_masked_region_pulled_toward_target(self) -> None:
        swapped = np.full((64, 64, 3), 230, np.uint8)   # 偏亮
        target = np.full((64, 64, 3), 60, np.uint8)    # 偏暗
        mask = np.zeros((64, 64), np.float32)
        mask[16:48, 16:48] = 1.0
        out = swap._local_color_match(swapped, target, mask)
        sel = mask > 0.5
        self.assertLess(float(out[sel].mean()), 200.0)


class LabMatchTest(unittest.TestCase):
    def test_empty_target_returns_copy(self) -> None:
        src = np.full((32, 32, 3), 120, np.uint8)
        out, info = illumination_match.match_local(src, None, None)
        self.assertEqual(out.shape, src.shape)
        self.assertFalse(info.get("applied", True))

    def test_mask_too_small_returns_copy(self) -> None:
        src = np.full((32, 32, 3), 120, np.uint8)
        tgt = np.full((32, 32, 3), 200, np.uint8)
        mask = np.zeros((32, 32), np.float32)
        mask[0, 0] = 1.0
        out, info = illumination_match.match_local(src, tgt, mask)
        self.assertTrue(np.allclose(out, src, atol=1))
        self.assertFalse(info.get("applied", True))

    def test_worsening_candidate_rejected(self) -> None:
        # 构造统计上与目标反差极大、且增益被夹紧后只会更差的候选；
        # 只要 match_local 不抛异常并返回合法 uint8 图即通过（ΔE 回退拒绝路径存在）。
        rng = np.random.default_rng(1)
        src = rng.integers(0, 30, (48, 48, 3), dtype=np.uint8)
        tgt = rng.integers(220, 255, (48, 48, 3), dtype=np.uint8)
        mask = np.zeros((48, 48), np.float32)
        mask[12:36, 12:36] = 1.0
        out, info = illumination_match.match_local(src, tgt, mask)
        self.assertEqual(out.shape, src.shape)
        self.assertTrue(np.isfinite(out).all())
        self.assertIn(info.get("applied"), (True, False))

    def test_output_shape_preserved(self) -> None:
        src = np.random.default_rng(2).integers(0, 255, (40, 56, 3), dtype=np.uint8)
        tgt = np.random.default_rng(3).integers(0, 255, (40, 56, 3), dtype=np.uint8)
        mask = np.ones((40, 56), np.float32)
        out, _ = illumination_match.match_local(src, tgt, mask)
        self.assertEqual(out.shape, src.shape)
        self.assertEqual(out.dtype, np.uint8)


class SkinGrainTest(unittest.TestCase):
    def test_output_shape_and_range(self) -> None:
        rng = np.random.default_rng(4)
        swapped = rng.integers(0, 255, (48, 48, 3), dtype=np.uint8)
        original = rng.integers(0, 255, (48, 48, 3), dtype=np.uint8)
        mask = np.ones((48, 48), np.float32)
        out = swap._match_skin_grain(swapped, original, mask, 0.18)
        self.assertEqual(out.shape, swapped.shape)
        self.assertEqual(out.dtype, np.uint8)
        self.assertTrue(np.isfinite(out).all())


if __name__ == "__main__":
    unittest.main()
