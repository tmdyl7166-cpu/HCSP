"""F2（006）：GFPGAN 恢复强度策略、档位解析、防二次恢复与 ROI strength 透传单测。

仅离线验证强度决策纯函数与桩引擎透传，不伪造真实 GFPGAN 画质提升指标。
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import scheduler  # noqa: E402
from app.core.settings import DEFAULTS, settings  # noqa: E402
from app.engines import registry as reg_mod  # noqa: E402


class RestoreStrengthPolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = dict(settings._data)

    def tearDown(self) -> None:
        settings._data.clear()
        settings._data.update(self._saved)

    def test_defaults_and_level_constants(self) -> None:
        self.assertTrue(DEFAULTS.get("restore_adaptive_enabled"))
        self.assertEqual(scheduler.RESTORE_DEFAULT_STRENGTH, 0.6)
        self.assertEqual(scheduler.RESTORE_LIGHT, 0.35)
        self.assertEqual(scheduler.RESTORE_MEDIUM, 0.55)
        self.assertEqual(scheduler.RESTORE_STRONG, 0.75)
        self.assertGreater(scheduler.RESTORE_DEFAULT_STRENGTH, 0.5)  # selftest_v61 兼容兜底
        for s in (0.35, 0.55, 0.75):
            self.assertLess(s, 1.0)

    def test_fixed_or_default_strength(self) -> None:
        self.assertAlmostEqual(scheduler.fixed_or_default_strength(0.0), 0.6)
        self.assertAlmostEqual(scheduler.fixed_or_default_strength(0.45), 0.45)
        self.assertAlmostEqual(scheduler.fixed_or_default_strength(0.45, 0.35), 0.35)

    def test_retry_strength_is_bounded(self) -> None:
        rs = scheduler.retry_restore_base_strength()
        self.assertGreater(rs, 0.0)
        self.assertLess(rs, 1.0)
        self.assertLessEqual(rs, scheduler.restore_strength_cap())
        settings._data["restore_retry_strength"] = 0.95
        self.assertLessEqual(scheduler.retry_restore_base_strength(),
                            scheduler.restore_strength_cap())

    def test_already_restored_prevents_second_restore(self) -> None:
        # 已达到/超过本次目标强度时不再二次恢复
        for target, done in ((0.55, 0.6), (0.75, 0.75), (0.75, 0.8)):
            pol = scheduler.adaptive_restore_strength(target, already_restored_strength=done)
            self.assertFalse(pol["run"])
            self.assertEqual(pol["status"], "skipped_already_restored")
            self.assertEqual(pol["strength"], 0.0)
            self.assertTrue(pol["degraded"])
            self.assertIn("二次", pol["reason"])
        # 已做轻度恢复 0.35，返工目标 0.55：只允许补差到 0.55，绝不二次拉满 1.0
        p_topup = scheduler.adaptive_restore_strength(0.55, already_restored_strength=0.35,
                                                     apply_cap=False)
        self.assertTrue(p_topup["run"])
        self.assertLessEqual(p_topup["strength"], 0.55)

    def test_pose_side_face_and_occlusion_caps(self) -> None:
        p_side = scheduler.adaptive_restore_strength(0.75, pose_offset=0.40, apply_cap=False)
        self.assertTrue(p_side["run"])
        self.assertLessEqual(p_side["strength"], 0.35)
        p_mid = scheduler.adaptive_restore_strength(0.75, pose_offset=0.25, apply_cap=False)
        self.assertLessEqual(p_mid["strength"], 0.55)
        p_occ = scheduler.adaptive_restore_strength(0.75, occlusion_score=0.50, apply_cap=False)
        self.assertLessEqual(p_occ["strength"], 0.35)
        p_small = scheduler.adaptive_restore_strength(0.75, face_size=40.0, apply_cap=False)
        self.assertLessEqual(p_small["strength"], 0.55)

    def test_sharp_face_downgrade_and_optional_boost(self) -> None:
        p_sharp = scheduler.adaptive_restore_strength(0.75, face_sharpness=160.0, apply_cap=False)
        self.assertLessEqual(p_sharp["strength"], 0.35)
        p_fixed = scheduler.adaptive_restore_strength(
            0.6, face_sharpness=160.0, pose_offset=0.4, apply_cap=False, enabled=False)
        self.assertTrue(p_fixed["run"])
        self.assertAlmostEqual(p_fixed["strength"], 0.6, places=3)
        p_no_boost = scheduler.adaptive_restore_strength(0.55, face_sharpness=12.0,
                                                        apply_cap=False, allow_boost=False)
        self.assertAlmostEqual(p_no_boost["strength"], 0.55, places=3)
        p_boost = scheduler.adaptive_restore_strength(0.55, face_sharpness=12.0,
                                                     apply_cap=False, allow_boost=True)
        self.assertGreaterEqual(p_boost["strength"], 0.75)

    def test_auto_cap_toggle(self) -> None:
        cap = scheduler.restore_strength_cap()
        p_cap = scheduler.adaptive_restore_strength(0.95, apply_cap=True)
        self.assertLessEqual(p_cap["strength"], cap + 1e-6)
        p_explicit = scheduler.adaptive_restore_strength(0.95, apply_cap=False)
        self.assertAlmostEqual(p_explicit["strength"], 0.95, places=3)

    def test_face_pose_offset_from_lm(self) -> None:
        lm_front = [[30, 30], [70, 30], [50, 50], [35, 70], [65, 70]]
        self.assertAlmostEqual(
            scheduler.face_pose_offset_from_lm(lm_front, [0, 0, 100, 100]), 0.0)
        lm_side = [[25, 30], [55, 30], [62, 50], [30, 70], [52, 70]]
        self.assertAlmostEqual(
            scheduler.face_pose_offset_from_lm(lm_side, [0, 0, 100, 100]), 0.22)
        self.assertEqual(scheduler.face_pose_offset_from_lm(None, [0, 0, 100, 100]), 0.0)

    def test_decide_fullframe_sharpness_does_not_suppress_soft_face(self) -> None:
        """Q-02/F2：整帧背景纹理再清晰（sharp=350），人脸区清晰度 15 仍应调度开启修复。"""
        sp = scheduler.decide(
            {"width": 720, "height": 888, "faces": 1, "sharpness": 350.0,
             "face_sharpness": 15.0, "restore_available": True},
            requested={"restore"})
        dec = {d.name: d for d in sp.decisions}.get("restore") if hasattr(sp, "decisions") else None
        if dec is None:
            dec = next((d for d in sp.decisions if getattr(d, "name", "") == "restore"), None)
        self.assertIsNotNone(dec)
        self.assertTrue(dec.run)
        self.assertGreater(dec.strength, 0.5)


class RestoreOneStrengthPassthroughTest(unittest.TestCase):
    def test_registry_restore_passes_strength_to_restore_one(self) -> None:
        calls: list[float] = []
        face_a = types.SimpleNamespace(box=[10, 10, 60, 60], landmark=[[25, 25]], area=3600)
        face_b = types.SimpleNamespace(box=[120, 10, 60, 60], landmark=[[135, 25]], area=3600)

        class _FakeEngine:
            status = types.SimpleNamespace(detail="")
            detector = object()

            def ensure_loaded(self):
                return True

            def _session(self, _name):
                return object()

            def detect(self, _img):
                return [face_a, face_b]

            def _restore_one(self, img, _lm, strength=1.0, **_kw):
                calls.append(round(float(strength), 4))
                out = img.copy()
                out[10:70, 10:70] = 220  # 只改当前脸 ROI，验证不整帧二次混合
                return out

        fake_e = _FakeEngine()
        orig_engine = reg_mod.engine
        orig_item = reg_mod.models.item_by_key
        orig_installed = reg_mod.models.is_installed
        orig_ver = reg_mod._use_version
        reg_mod.engine = lambda: fake_e
        reg_mod.models.item_by_key = lambda _k: object()
        reg_mod.models.is_installed = lambda _i: True
        reg_mod._use_version = lambda *_a, **_k: None
        try:
            img = np.zeros((100, 200, 3), np.uint8)
            res = reg_mod._restore(img, strength=0.35)
            res0 = reg_mod._restore(img, strength=0.0)
        finally:
            reg_mod.engine = orig_engine
            reg_mod.models.item_by_key = orig_item
            reg_mod.models.is_installed = orig_installed
            reg_mod._use_version = orig_ver
        self.assertEqual(calls, [0.35, 0.35])
        self.assertEqual(res["faces"], 2)
        self.assertEqual(len(res["restore_details"]), 2)
        self.assertTrue(all(d["restore_strength"] == 0.35 for d in res["restore_details"]))
        # 第二张脸 ROI 外非重叠区域不受第一张脸全帧浮点混合污染（保持 0）
        self.assertEqual(int(res["image"][40, 40, 0]), 220)
        self.assertEqual(res0["restore_status"], "off")


if __name__ == "__main__":
    unittest.main()
