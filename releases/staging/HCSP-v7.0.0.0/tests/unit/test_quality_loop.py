"""质量闭环与 Agent 规则优化测试（v6.3.0 §5.5）。

用注入的假评估/假修复函数验证闭环的硬约束：
轮次上限、耗时预算、改善阈值、连续无改善终止、连续失败终止、
“只采纳确实变好的一版”，以及 agent.optimize_image 仍保持原有返回结构。
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from app.pipeline.quality_loop import (  # noqa: E402
    QualityBudget,
    RepairStrategy,
    default_score,
    run_quality_loop,
)


def img(value: int) -> np.ndarray:
    return np.full((8, 8, 3), int(value), np.uint8)


class QualityLoopTest(unittest.TestCase):
    def test_accepts_only_improvement(self):
        calls = {"apply": 0}

        def evaluate(image):
            return {"overall": float(image[0, 0, 0]) / 10.0, "defect": "seam"}

        def strategies(quality, tried):
            return [RepairStrategy("blend", {"feather": 0.4}, "重融合", defect="seam")]

        def apply(strategy, image):
            calls["apply"] += 1
            return img(min(10, int(image[0, 0, 0]) + 2)), True, "已融合"

        res = run_quality_loop(img(3), evaluate=evaluate, strategies=strategies,
                               apply=apply, budget=QualityBudget(max_rounds=1))
        self.assertEqual(calls["apply"], 1)
        self.assertEqual(res.accepted, 1)
        self.assertEqual(int(res.image[0, 0, 0]), 5)
        self.assertAlmostEqual(res.score, 0.5, places=3)
        self.assertEqual(res.actions, ["重融合"])
        self.assertTrue(res.report()["steps"][0]["accepted"])

    def test_rejects_regression_and_stops(self):
        def evaluate(image):
            return {"overall": float(image[0, 0, 0]) / 10.0, "defect": "seam"}

        def strategies(quality, tried):
            return [RepairStrategy("blend", {}, "重融合", defect="seam")]

        def apply(strategy, image):
            return img(max(0, int(image[0, 0, 0]) - 2)), True, "越修越差"

        res = run_quality_loop(img(6), evaluate=evaluate, strategies=strategies,
                               apply=apply,
                               budget=QualityBudget(max_rounds=3, max_no_improve=1))
        self.assertEqual(res.accepted, 0)
        self.assertEqual(int(res.image[0, 0, 0]), 6, "没有提升必须回退到原图")
        self.assertEqual(len(res.steps), 1)
        self.assertIn("没有改善", res.stopped_reason)
        self.assertTrue(res.notes)

    def test_failures_are_recorded_and_capped(self):
        def evaluate(image):
            return {"overall": 0.4, "defect": "sharpness"}

        def strategies(quality, tried):
            return [RepairStrategy(f"restore_{len(tried)}", {}, "补清晰度",
                                   defect="sharpness")]

        def apply(strategy, image):
            return None, False, "工具不可用"

        res = run_quality_loop(img(4), evaluate=evaluate, strategies=strategies,
                               apply=apply,
                               budget=QualityBudget(max_rounds=5, max_failures=2))
        self.assertEqual(len(res.failures), 2)
        self.assertEqual(len(res.steps), 2)
        self.assertIn("失败", res.stopped_reason)
        self.assertEqual(res.accepted, 0)

    def test_max_rounds_cap(self):
        state = {"n": 0}

        def evaluate(image):
            return {"overall": float(image[0, 0, 0]) / 100.0, "defect": "seam"}

        def strategies(quality, tried):
            return [RepairStrategy(f"blend_{len(tried)}", {}, "重融合", defect="seam")]

        def apply(strategy, image):
            state["n"] += 1
            return img(min(200, int(image[0, 0, 0]) + 1)), True, "改善"

        res = run_quality_loop(img(10), evaluate=evaluate, strategies=strategies,
                               apply=apply, budget=QualityBudget(max_rounds=4))
        self.assertEqual(state["n"], 4)
        self.assertEqual(len(res.steps), 4)
        self.assertEqual(res.stopped_reason, "优化完成")

    def test_time_budget_stops_loop(self):
        def evaluate(image):
            return {"overall": float(image[0, 0, 0]) / 100.0, "defect": "seam"}

        def strategies(quality, tried):
            return [RepairStrategy(f"blend_{len(tried)}", {}, "重融合", defect="seam")]

        def apply(strategy, image):
            time.sleep(0.05)
            return img(int(image[0, 0, 0]) + 1), True, "改善"

        res = run_quality_loop(img(5), evaluate=evaluate, strategies=strategies,
                               apply=apply,
                               budget=QualityBudget(max_rounds=50, max_seconds=0.02))
        self.assertLessEqual(len(res.steps), 1)
        self.assertIn("时间预算", res.stopped_reason)

    def test_missing_quality_metrics_skips_optimization(self):
        res = run_quality_loop(img(5), evaluate=lambda image: {},
                               strategies=lambda q, t: [RepairStrategy("x")],
                               apply=lambda s, i: (img(9), True, "ok"))
        self.assertEqual(res.accepted, 0)
        self.assertIn("缺少质量指标", res.stopped_reason)

    def test_empty_image_raises(self):
        with self.assertRaises(RuntimeError):
            run_quality_loop(np.zeros((0, 0, 3), np.uint8),
                             evaluate=lambda i: {}, strategies=lambda q, t: [],
                             apply=lambda s, i: (None, False, ""))

    def test_default_score(self):
        self.assertEqual(default_score({}), 0.0)
        self.assertEqual(default_score({"overall": 0.75}), 0.75)
        self.assertAlmostEqual(default_score({"verdict": "pass", "identity_best": 0.5}),
                               1.35, places=3)


class AgentOptimizeTest(unittest.TestCase):
    """agent.optimize_image 走质量闭环后，返回结构保持不变。"""

    def test_optimize_image_keeps_contract(self):
        from app.ai import agent, toolcall

        calls: list[str] = []

        def fake_execute(name, arguments, ctx):
            calls.append(name)
            if name == "evaluate_quality":
                score = 0.30 if ctx.image[0, 0, 0] < 100 else 0.80
                ctx.quality = {"verdict": "retry" if score < 0.5 else "pass",
                               "overall": score, "defect": "seam",
                               "identity_best": score, "sharpness": 100,
                               "color_step": 0.0, "edge_stop": 0.0,
                               "occlusion_ratio": 0.0, "reason": "测试"}
                return {"ok": True, "summary": "评估完成", "changed": False}
            if name == "blend_fusion":
                ctx.image = img(150)
                return {"ok": True, "summary": "已重新融合", "changed": True}
            return {"ok": False, "summary": "不支持", "changed": False}

        original = toolcall.execute_tool
        toolcall.execute_tool = fake_execute  # type: ignore[assignment]
        try:
            result = agent.optimize_image(img(20), source_path="src.jpg", goal="",
                                          use_ai=False, max_rounds=2)
        finally:
            toolcall.execute_tool = original  # type: ignore[assignment]

        for key in ("image", "changed", "quality", "score", "actions", "notes",
                    "tool_calls", "ai_advice", "ai_used", "source"):
            self.assertIn(key, result)
        self.assertTrue(result["changed"])
        self.assertGreater(result["score"], 0.5)
        self.assertIn("blend_fusion", calls)
        self.assertIn("quality_loop", result)
        self.assertEqual(result["quality_loop"]["accepted"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
