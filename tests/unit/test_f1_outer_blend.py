"""F1（005）：冗余外层二次融合开关的离线可验证不变量。

- 默认值必须保持 7.0.0.1 旧行为（启用外层二次融合）；
- 开关可独立关闭，图片/视频两路共用同一 `_outer_blend_enabled()` 语义；
- 非布尔值按布尔语义收敛，不抛异常。

真实换脸出图、视频全帧与边缘/肤色目检需随包模型与素材，在真机/离线推理阶段
留证；本套件不构造推理结果，不伪造画质验收。
"""
from __future__ import annotations

import os
import sys
import types
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.pop("HCSP_HOME", None)

from app.core.settings import DEFAULTS, settings  # noqa: E402
from app.ai import assistant  # noqa: E402

KEY = "redundant_outer_blend_enabled"


class F1OuterBlendFlagTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = settings._data.pop(KEY, None)

    def tearDown(self) -> None:
        if self._saved is None:
            settings._data.pop(KEY, None)
        else:
            settings._data[KEY] = self._saved

    def test_default_flag_present_and_true(self) -> None:
        """默认必须为 True，保持旧行为，不静默改变现有融合结果。"""
        self.assertIn(KEY, DEFAULTS)
        self.assertIs(DEFAULTS[KEY], True)

    def test_helper_defaults_to_enabled(self) -> None:
        settings._data.pop(KEY, None)
        self.assertIs(assistant._outer_blend_enabled(), True)

    def test_helper_respects_disabled(self) -> None:
        settings._data[KEY] = False
        self.assertIs(assistant._outer_blend_enabled(), False)
        settings._data[KEY] = True
        self.assertIs(assistant._outer_blend_enabled(), True)

    def test_helper_coerces_non_bool(self) -> None:
        settings._data[KEY] = 0
        self.assertIs(assistant._outer_blend_enabled(), False)
        settings._data[KEY] = "off"
        self.assertIs(assistant._outer_blend_enabled(), True)

    def test_outer_blend_bypasses_when_disabled(self) -> None:
        """OFF：旁路外层融合，原样返回引擎内部结果，且不调用 blend_fusion 引擎。"""
        settings._data[KEY] = False
        before = np.zeros((8, 8, 3), np.uint8)
        after = np.ones((8, 8, 3), np.uint8)
        calls = {"n": 0}
        orig = assistant.registry.get

        def fake(engine: str):
            calls["n"] += 1
            raise AssertionError("OFF 旁路不应调用 blend_fusion")

        assistant.registry.get = fake
        try:
            out, blended = assistant._outer_blend(before, after)
        finally:
            assistant.registry.get = orig
        self.assertIs(out, after)
        self.assertFalse(blended)
        self.assertEqual(calls["n"], 0)

    def test_outer_blend_delegates_when_enabled(self) -> None:
        """ON：统一助手调用 blend_fusion，返回引擎融合结果并标记已融合。"""
        settings._data[KEY] = True
        before = np.zeros((8, 8, 3), np.uint8)
        after = np.ones((8, 8, 3), np.uint8)

        class _Stub:
            def run(self, **kwargs):
                return {"image": "BLENDED"}

        stub = _Stub()
        orig = assistant.registry.get
        assistant.registry.get = lambda engine: stub
        try:
            out, blended = assistant._outer_blend(before, after, {"feather": 0.3, "color": True})
        finally:
            assistant.registry.get = orig
        self.assertEqual(out, "BLENDED")
        self.assertTrue(blended)


class F1SeamMaskAndBlendTest(unittest.TestCase):
    """006 F1：内部实心保护接缝 mask 与侧脸姿态保护离线验证。"""

    def test_seam_interior_mask_solid_core(self) -> None:
        from app.engines import registry as reg_mod
        m = reg_mod._seam_interior_mask(100, 120, 0.22)
        self.assertEqual(m.shape, (120, 100))
        self.assertEqual(float(m[64, 50]), 1.0)  # 中心 (0.5w, 0.54h) alpha=1
        self.assertEqual(float(m[0, 0]), 0.0)
        # 内部椭圆核心区大面积为实心 1，不再把原目标脸回填进脸颊
        core_frac = float((m[45:85, 35:65] >= 0.999).mean())
        self.assertGreater(core_frac, 0.95)

    def test_blend_interior_preserve_mask_geometry(self) -> None:
        from app.engines import registry as reg_mod
        before = np.zeros((120, 120, 3), np.uint8)
        after = np.full((120, 120, 3), 200, np.uint8)
        orig_eng = reg_mod.engine

        class _NoDetect:
            def detect(self, *_a, **_k):
                raise AssertionError("传入 faces 时不应重复 detect")

        reg_mod.engine = lambda: _NoDetect()
        faces = [{"box": [10, 10, 100, 100]}]
        try:
            r_new = reg_mod._blend(before, after, color=False, preserve_interior=True,
                                   pose_guard=False, faces=faces)
            r_old = reg_mod._blend(before, after, color=False, preserve_interior=False,
                                   pose_guard=False, faces=faces)
        finally:
            reg_mod.engine = orig_eng
        # 新遮罩内部实心（中心 alpha=1 与 after 像素完全一致），外圈仍有平滑过渡带
        self.assertEqual(int(r_new["image"][64, 60, 0]), 200)
        self.assertEqual(r_new["blend_mode"], "interior_preserve")
        self.assertEqual(r_old["blend_mode"], "legacy_ellipse")
        m_new = reg_mod._seam_interior_mask(100, 100, 0.22)
        self.assertTrue(((m_new > 0.05) & (m_new < 0.95)).any())
        self.assertGreater(int((m_new > 0.99).sum()), 1000)

    def test_pose_guard_skips_side_face_roi(self) -> None:
        from app.engines import registry as reg_mod
        before = np.zeros((120, 120, 3), np.uint8)
        after = np.full((120, 120, 3), 180, np.uint8)
        orig_eng = reg_mod.engine

        class _NoDetect2:
            def detect(self, *_a, **_k):
                raise AssertionError("faces 已提供时不得重复检测")

        reg_mod.engine = lambda: _NoDetect2()
        lm_side = [[20, 30], [50, 30], [88, 50], [25, 70], [45, 70]]  # |88-35|/100=0.53 > 0.38
        try:
            r_guard = reg_mod._blend(
                before, after, color=False, preserve_interior=True, pose_guard=True,
                pose_offset_limit=0.38, faces=[{"box": [10, 10, 100, 100], "landmark": lm_side}])
            r_off = reg_mod._blend(
                before, after, color=False, preserve_interior=True, pose_guard=False,
                pose_offset_limit=0.38, faces=[{"box": [10, 10, 100, 100], "landmark": lm_side}])
        finally:
            reg_mod.engine = orig_eng
        self.assertEqual(r_guard["faces"], 0)
        self.assertEqual(len(r_guard["skipped_faces"]), 1)
        self.assertEqual(r_guard["skipped_faces"][0]["reason"], "pose_guard_side_face")
        self.assertTrue(np.array_equal(r_guard["image"], after))
        self.assertEqual(r_off["faces"], 1)


if __name__ == "__main__":
    unittest.main()
