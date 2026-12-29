"""P4-B 契约测试：解析遮罩跨帧复用（DIS 光流传播）+ 失效条件 + 线程隔离 + 回退。

真实 BiSeNet 推理、真实视频链路的耗时/画质证据由
``tools/verification/p4_dis_flow_check.py`` 承担；本文件只锁定
“开关语义、复用计数、五类失效、异常回退不破坏贴回结果”。
"""
from __future__ import annotations

import threading
import unittest
from unittest import mock

import cv2
import numpy as np

from app.core import face_parsing, parsing_mask_cache
from app.core import swap as swap_mod
from app.core.settings import DEFAULTS, settings
from app.core.tools.adapters import dis_flow


def _crop(size: int = 128, seed: int = 5) -> np.ndarray:
    """带纹理的人脸裁切替身：光流需要真实梯度，纯色图会让 DIS 退化。"""
    rng = np.random.default_rng(seed)
    base = cv2.GaussianBlur(rng.integers(0, 255, (size, size, 3), dtype=np.uint8),
                            (7, 7), 2.0)
    yy = np.linspace(0, 1, size, dtype=np.float32)[:, None]
    base = (base.astype(np.float32) * (0.6 + 0.4 * yy)[..., None]).clip(0, 255)
    return base.astype(np.uint8)


def _proto_mask(size: int = 128) -> np.ndarray:
    """模拟“头发/眼镜保护区域”：左上角一块高斯斑，位于基础椭圆内。"""
    mask = np.zeros((size, size), np.float32)
    cv2.ellipse(mask, (int(size * 0.35), int(size * 0.3)),
                (int(size * 0.22), int(size * 0.16)), 0, 0, 360, 1.0, -1)
    return cv2.GaussianBlur(mask, (0, 0), size * 0.02)


def _fixture(size: int = 128):
    base = np.full((320, 320, 3), (42, 78, 140), np.uint8)
    patch = _crop(size, seed=7)
    x, y, w, h = 60, 70, 150, 160
    mat = cv2.getAffineTransform(
        np.float32([[x, y], [x + w, y], [x, y + h]]),
        np.float32([[0, 0], [size, 0], [0, size]]))
    return base, patch, mat, size, (float(x), float(y), float(w), float(h))


class _SettingsGuard(unittest.TestCase):
    KEYS = ("parsing_mask_reuse", "parsing_mask_reuse_frames", "parsing_mask_reuse_iou")

    def setUp(self) -> None:
        self._orig = {k: settings.get(k) for k in self.KEYS}

    def tearDown(self) -> None:
        for k, v in self._orig.items():
            settings.set(k, v)
        parsing_mask_cache.reset()


class TestDefaults(_SettingsGuard):
    def test_defaults_are_declared(self) -> None:
        self.assertEqual(DEFAULTS["parsing_mask_reuse"], "on")
        self.assertEqual(int(DEFAULTS["parsing_mask_reuse_frames"]), 3)
        self.assertAlmostEqual(float(DEFAULTS["parsing_mask_reuse_iou"]), 0.90, places=6)


class TestCacheLifecycle(_SettingsGuard):
    def test_off_means_no_reuse_and_pixel_identical(self) -> None:
        settings.set("parsing_mask_reuse", "off")
        base, patch, mat, size, box = _fixture()
        calls: list[int] = []

        def fake(f, lm=None, base_mask=None, **kw):
            calls.append(1)
            return _proto_mask(f.shape[0]), {"backend": "fake", "protected_ratio": 0.31,
                                             "skipped": False}

        with mock.patch.object(face_parsing, "protected_mask", fake):
            outs = [swap_mod._paste_back(base.copy(), patch, mat, size, 0.22,
                                         color=False, use_parsing=True,
                                         parse_track=7, parse_box=box)
                    for _ in range(4)]
            ref = swap_mod._paste_back(base.copy(), patch, mat, size, 0.22,
                                       color=False, use_parsing=True)
        self.assertEqual(len(calls), 5, "关闭复用必须每帧重新解析（4 次循环 + 1 次参照）")
        self.assertTrue(np.array_equal(outs[-1], ref), "关闭复用须与无缓存调用逐像素一致")

    def test_on_reuses_three_frames_then_reparses(self) -> None:
        settings.set("parsing_mask_reuse", "on")
        base, patch, mat, size, box = _fixture()
        calls: list[int] = []

        def fake(f, lm=None, base_mask=None, **kw):
            calls.append(1)
            return _proto_mask(f.shape[0]), {"backend": "fake", "protected_ratio": 0.31,
                                             "skipped": False}

        stats_last = {}
        with mock.patch.object(face_parsing, "protected_mask", fake):
            for i in range(5):
                stats = {}
                swap_mod._paste_back(base.copy(), patch, mat, size, 0.22, color=False,
                                     use_parsing=True, parse_track=3, parse_box=box,
                                     stats=stats)
                if i == 3:                       # 第 4 帧：第 3 次复用，仍命中
                    stats_last = stats
        # 第 1 帧解析，第 2–4 帧复用（复用上限 3 帧），第 5 帧重新解析 → 共 2 次
        self.assertEqual(len(calls), 2, f"复用计数不符：{len(calls)} 次解析")
        self.assertEqual(stats_last["parsing"]["cache"], "hit_propagated")
        self.assertEqual(int(stats_last["parsing"]["age"]), 3)

    def test_iou_below_threshold_reparses(self) -> None:
        settings.set("parsing_mask_reuse", "on")
        base, patch, mat, size, box = _fixture()
        calls: list[int] = []

        def fake(f, lm=None, base_mask=None, **kw):
            calls.append(1)
            return _proto_mask(f.shape[0]), {"backend": "fake", "protected_ratio": 0.31,
                                             "skipped": False}

        moved = (box[0] + box[2] * 0.35, box[1], box[2], box[3])   # IoU ≈0.48 < 0.90
        with mock.patch.object(face_parsing, "protected_mask", fake):
            for b in (box, moved, moved, moved):
                swap_mod._paste_back(base.copy(), patch, mat, size, 0.22, color=False,
                                     use_parsing=True, parse_track=11, parse_box=b)
        # 首帧解析 + 框突变当帧强制重解析（新建缓存），其后稳定框继续复用
        self.assertEqual(len(calls), 2, f"IoU 门禁未生效：{len(calls)} 次解析")
        self.assertEqual(parsing_mask_cache.stats()["invalidated"], 1,
                         "框突变必须计入失效次数")

    def test_size_change_invalidates(self) -> None:
        settings.set("parsing_mask_reuse", "on")
        base, patch, mat, size, box = _fixture()
        calls: list[int] = []

        def fake(f, lm=None, base_mask=None, **kw):
            calls.append(1)
            return _proto_mask(f.shape[0]), {"backend": "fake", "protected_ratio": 0.31,
                                             "skipped": False}

        with mock.patch.object(face_parsing, "protected_mask", fake):
            swap_mod._paste_back(base.copy(), patch, mat, size, 0.22, color=False,
                                 use_parsing=True, parse_track=21, parse_box=box)
            bigger = cv2.resize(patch, (size * 2, size * 2))
            swap_mod._paste_back(base.copy(), bigger, mat, size * 2, 0.22, color=False,
                                 use_parsing=True, parse_track=21, parse_box=box)
        self.assertEqual(len(calls), 2, "裁切尺寸变化必须重新解析")

    def test_missing_track_key_disables_cache(self) -> None:
        settings.set("parsing_mask_reuse", "on")
        base, patch, mat, size, box = _fixture()
        calls: list[int] = []

        def fake(f, lm=None, base_mask=None, **kw):
            calls.append(1)
            return _proto_mask(f.shape[0]), {"backend": "fake", "protected_ratio": 0.31,
                                             "skipped": False}

        with mock.patch.object(face_parsing, "protected_mask", fake):
            for _ in range(3):
                swap_mod._paste_back(base.copy(), patch, mat, size, 0.22, color=False,
                                     use_parsing=True)
        self.assertEqual(len(calls), 3, "无轨迹键（单图/自检）不得复用")

    def test_dis_unavailable_falls_back_to_parse(self) -> None:
        settings.set("parsing_mask_reuse", "on")
        base, patch, mat, size, box = _fixture()
        calls: list[int] = []

        def fake(f, lm=None, base_mask=None, **kw):
            calls.append(1)
            return _proto_mask(f.shape[0]), {"backend": "fake", "protected_ratio": 0.31,
                                             "skipped": False}

        with mock.patch.object(face_parsing, "protected_mask", fake), \
                mock.patch.object(dis_flow, "available", lambda: False):
            parsing_mask_cache.reset()
            for _ in range(3):
                swap_mod._paste_back(base.copy(), patch, mat, size, 0.22, color=False,
                                     use_parsing=True, parse_track=33, parse_box=box)
        self.assertEqual(len(calls), 3, "DIS 不可用时必须逐帧解析")

    def test_propagation_exception_keeps_paste_result(self) -> None:
        settings.set("parsing_mask_reuse", "on")
        base, patch, mat, size, box = _fixture()

        def fake(f, lm=None, base_mask=None, **kw):
            return _proto_mask(f.shape[0]), {"backend": "fake", "protected_ratio": 0.31,
                                             "skipped": False}

        with mock.patch.object(face_parsing, "protected_mask", fake):
            first = swap_mod._paste_back(base.copy(), patch, mat, size, 0.22, color=False,
                                         use_parsing=True, parse_track=41, parse_box=box)
            with mock.patch.object(parsing_mask_cache, "lookup",
                                   side_effect=RuntimeError("boost 失败")):
                second = swap_mod._paste_back(base.copy(), patch, mat, size, 0.22,
                                              color=False, use_parsing=True,
                                              parse_track=41, parse_box=box)
        self.assertTrue(np.array_equal(first, second), "缓存异常不得改变贴回结果")

    def test_box_absent_still_reuses_by_track(self) -> None:
        settings.set("parsing_mask_reuse", "on")
        base, patch, mat, size, _box = _fixture()
        calls: list[int] = []

        def fake(f, lm=None, base_mask=None, **kw):
            calls.append(1)
            return _proto_mask(f.shape[0]), {"backend": "fake", "protected_ratio": 0.31,
                                             "skipped": False}

        with mock.patch.object(face_parsing, "protected_mask", fake):
            for _ in range(2):
                swap_mod._paste_back(base.copy(), patch, mat, size, 0.22, color=False,
                                     use_parsing=True, parse_track=51, parse_box=None)
        self.assertEqual(len(calls), 1, "无框时按轨迹键复用（IoU 按 0 处理需显式允许）")


class TestAdapter(_SettingsGuard):
    def test_mask_propagator_returns_none_on_size_mismatch(self) -> None:
        prop = dis_flow.MaskPropagator()
        mask = np.zeros((64, 64), np.uint8)
        mask[10:30, 10:30] = 255
        prev = np.zeros((64, 64), np.uint8)
        cur = np.zeros((80, 64), np.uint8)
        self.assertIsNone(prop.propagate(mask, prev, cur))

    def test_mask_propagator_shifts_mask_with_content(self) -> None:
        prop = dis_flow.MaskPropagator()
        rng = np.random.default_rng(21)
        prev = cv2.GaussianBlur(rng.integers(0, 255, (120, 160), dtype=np.uint8),
                                (5, 5), 1.2)
        cur = np.roll(prev, 8, axis=1)
        mask = np.zeros((120, 160), np.uint8)
        mask[40:80, 50:90] = 255
        out = prop.propagate(mask, prev, cur)
        self.assertIsNotNone(out)
        ys, xs = np.nonzero(out)
        self.assertGreater(xs.size, 0, "传播后遮罩不能为空")
        self.assertTrue(66 <= float(xs.mean()) <= 78,
                        f"遮罩中心应随内容右移 8px，实际 {float(xs.mean()):.1f}")

    def test_keyframe_composition_reduces_drift(self) -> None:
        """链式重采样会累积漂移；关键帧合成应保持更高 IoU。"""
        prop = dis_flow.MaskPropagator()
        rng = np.random.default_rng(31)
        f0 = cv2.GaussianBlur(rng.integers(0, 255, (120, 160), dtype=np.uint8),
                              (5, 5), 1.2)
        f1 = np.roll(f0, 8, axis=1)
        f2 = np.roll(f0, 16, axis=1)
        mask = np.zeros((120, 160), np.uint8)
        mask[40:80, 50:90] = 255
        truth = np.roll(mask, 16, axis=1)
        # 链式：mask→f1→f2
        s1 = prop.flow(f0, f1)
        s2 = prop.flow(f1, f2)
        chained = prop.warp_float_by(mask.astype(np.float32) / 255.0, s1)
        chained = prop.warp_float_by(chained, s2)
        # 关键帧合成：f0→f2 的累积流
        cum = prop.compose_flow(None, s1, f1.shape[:2])
        cum = prop.compose_flow(cum, s2, f2.shape[:2])
        composed = prop.warp_float_by(mask.astype(np.float32) / 255.0, cum)

        def _iou(a, b):
            ab = (a > 0.5)
            bb = (b > 0.5)
            return float(np.logical_and(ab, bb).sum()) / max(1.0, float(np.logical_or(ab, bb).sum()))

        self.assertGreaterEqual(_iou(composed, truth) + 1e-6, _iou(chained, truth),
                                "关键帧合成的遮罩 IoU 不应低于链式重采样")


class TestThreadIsolation(_SettingsGuard):
    def test_entries_are_per_thread(self) -> None:
        settings.set("parsing_mask_reuse", "on")
        crop = _crop(96, seed=9)
        box = (10.0, 12.0, 60.0, 64.0)
        token = np.zeros((8, 8, 3), np.uint8)
        prot = _proto_mask(96)
        parsing_mask_cache.store(5, crop, prot, box, token, backend="fake")
        results: dict[str, object] = {}

        def worker(name: str) -> None:
            results[name] = parsing_mask_cache.lookup(5, crop, box, token)[0]

        for name in ("a", "b"):
            t = threading.Thread(target=worker, args=(name,))
            t.start()
            t.join()
        # 两个工作线程都没有各自的缓存条目：不能用主线程的缓存命中
        self.assertIsNone(results["a"])
        self.assertIsNone(results["b"])
        self.assertIsNotNone(parsing_mask_cache.lookup(5, crop, box, token)[0],
                             "主线程缓存不应被其他线程清空")


class TestSettingsFallback(unittest.TestCase):
    def test_invalid_values_fall_back(self) -> None:
        with mock.patch.object(settings, "get", side_effect=lambda k, d=None: {
                "parsing_mask_reuse": "maybe",
                "parsing_mask_reuse_frames": "x",
                "parsing_mask_reuse_iou": 2.0}.get(k, d)):
            on, frames, iou = parsing_mask_cache._cfg()
        self.assertTrue(on, "非 off 的取值按开启处理，避免静默失效")
        self.assertEqual(frames, 3)
        self.assertLessEqual(iou, 0.999)


if __name__ == "__main__":
    unittest.main()
