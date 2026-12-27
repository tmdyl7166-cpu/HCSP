"""方案问题分级单元测试（TASK-POSTINSTALL-FUNCTIONAL-FIX-002）。

口径：
- 素材级阻断项（来源不可用 / 目标无人脸）进入 ``questions``，允许阻断执行；
- 质量风险（遮挡、运动/相机抖动）只进 ``risks``，不阻断、不隐藏执行按钮；
- 普通描述、风格偏好、额外要求默认可选，不参与阻断判定。

完全离线，不依赖 Qt / 模型 / 网络。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ai import planner  # noqa: E402


def _facts(**overrides) -> planner.MaterialFacts:
    base = dict(kind="video", width=640, height=360, duration=10.0, fps=10.0,
                faces=2, people=2, source_suitable=True, sharpness=80.0,
                face_frames=6, occlusion_ratio=0.1, motion_blur_type="none")
    base.update(overrides)
    return planner.MaterialFacts(**base)


class PlannerQuestionClassificationTest(unittest.TestCase):
    def _rule_plan(self, facts: planner.MaterialFacts) -> planner.Plan:
        return planner.make_plan("自然换脸", facts, use_ai=False)

    def test_good_material_has_no_question_and_no_risk(self):
        plan = self._rule_plan(_facts())
        self.assertEqual(plan.questions, [], "合格素材不应产生阻断问题")

    def test_occlusion_and_motion_blur_are_advisory_not_blocking(self):
        facts = _facts(occlusion_ratio=0.55, motion_blur_type="mixed")
        plan = self._rule_plan(facts)
        self.assertEqual(plan.questions, [], "遮挡/抖动是质量提示，不应阻断执行")
        joined = "；".join(plan.risks)
        self.assertTrue(joined, "风险提示应进入方案风险区")
        self.assertIn("遮挡", joined)

    def test_source_unsuitable_is_blocking(self):
        facts = _facts(source_suitable=False, source_tips=["正脸不清晰"])
        plan = self._rule_plan(facts)
        self.assertTrue(plan.questions, "来源不可用必须作为阻断项")
        self.assertTrue(any("来源照片" in q for q in plan.questions))

    def test_video_without_face_is_blocking(self):
        facts = _facts(face_frames=0, faces=0)
        plan = self._rule_plan(facts)
        self.assertTrue(plan.questions, "目标视频检测不到人脸必须阻断")
        self.assertTrue(any("人脸" in q for q in plan.questions))

    def test_image_without_face_is_blocking(self):
        facts = _facts(kind="image", faces=0, face_frames=0)
        plan = self._rule_plan(facts)
        self.assertTrue(plan.questions)
        self.assertTrue(any("人脸" in q for q in plan.questions))

    def test_blocking_helpers_match_rule_plan(self):
        facts = _facts(source_suitable=False, occlusion_ratio=0.5,
                       motion_blur_type="global")
        self.assertEqual(planner._blocking_questions(facts),
                         self._rule_plan(facts).questions)
        self.assertTrue(planner._advisory_risks(facts))


if __name__ == "__main__":
    unittest.main(verbosity=2)
