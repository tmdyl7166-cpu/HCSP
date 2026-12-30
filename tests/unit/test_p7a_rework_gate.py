"""P7-A R-2 / R-3 / D-3 的单元用例（不加载任何模型，全部离线构造）。

覆盖点：
1. 抽样落点（D-3）：150 帧不再只抽 3 帧，且每个分片至少一帧、上限 12；
2. 相邻性（R-2）：只有 gap==1 的样帧对参与表情/闪烁判定；
3. 序列判决重算：没有连续对时表情突变与闪烁不得触发 retry；
4. 返工前连续帧复核（R-3）：单帧异常不放行，连续 ≥2 帧才放行；
5. 帧级质量图坏帧计数（R-3 入口条件）。
"""
import types
import unittest
from unittest import mock

import numpy as np

from app.ai import assistant


def _plan(threshold: float = 0.45):
    return types.SimpleNamespace(threshold=threshold)


def _frame(verdict="pass", expr=0.0, identity=0.9):
    return {"identity": identity, "verdict": verdict, "defect": "" if verdict == "pass" else "identity",
            "reason": "" if verdict == "pass" else "身份偏低", "sharpness": 80.0,
            "seam_index": 1.0, "color_step": 0.02, "blended_ratio": 0.5,
            "occlusion_ratio": 0.0, "occlusion_types": [], "occlusion_boxes": [],
            "expression_change": expr}


class SampleTargetsTest(unittest.TestCase):
    """D-3：抽样覆盖与上限。"""

    def test_720p_segment_trap(self):
        # 720p 配置 300 帧/片，但实际落盘分片是 _micro_span(150)=15 帧；
        # 抽样若按 300 算会被当成 1 片（真实踩到过：150 帧仍只抽 4 帧）。
        self.assertEqual(assistant._micro_span(150), 15)
        targets = assistant._sample_targets(150, 25.0, assistant._micro_span(150))
        self.assertEqual(len(targets), 11)
        covered = {min(9, max(0, (t - 1) // 15)) for t in targets}
        self.assertEqual(covered, set(range(10)))

    def test_150_frames_cover_every_segment(self):
        targets = assistant._sample_targets(150, 25.0, 15)
        self.assertLessEqual(len(targets), assistant.SAMPLE_MAX)
        self.assertGreaterEqual(len(targets), 3)
        self.assertIn(150, targets)
        # 10 个 15 帧分片，每片至少一个样帧
        covered = {min(9, max(0, (t - 1) // 15)) for t in targets}
        self.assertEqual(covered, set(range(10)), f"分片未全覆盖：{sorted(covered)}")

    def test_old_behaviour_is_gone(self):
        # 原实现 150 帧只抽 3 帧；现在必须显著多于 3
        self.assertGreater(len(assistant._sample_targets(150, 25.0, 15)), 6)

    def test_cap_and_dedup(self):
        for limit in (150, 600, 1200, 3000):
            targets = assistant._sample_targets(limit, 25.0, 200)
            self.assertLessEqual(len(targets), assistant.SAMPLE_MAX)
            self.assertEqual(len(set(targets)), len(targets), "样帧落点不得重复")
            self.assertTrue(all(1 <= t <= limit for t in targets))

    def test_empty_and_short(self):
        self.assertEqual(assistant._sample_targets(0, 25.0, 15), [])
        short = assistant._sample_targets(8, 25.0, 8)
        self.assertTrue(short)
        self.assertIn(8, short)
        self.assertLessEqual(len(short), assistant.SAMPLE_MAX)


class ContiguousRunsTest(unittest.TestCase):
    """R-2：样帧连续段切分。"""

    def test_gap_samples_are_separate_runs(self):
        self.assertEqual(assistant._contiguous_sample_runs([24, 74, 124]),
                         [[0], [1], [2]])

    def test_adjacent_samples_merge(self):
        self.assertEqual(assistant._contiguous_sample_runs([24, 25, 26, 74]),
                         [[0, 1, 2], [3]])

    def test_duplicate_frames_are_not_adjacent(self):
        self.assertEqual(assistant._contiguous_sample_runs([24, 24]), [[0], [1]])

    def test_single_sample(self):
        self.assertEqual(assistant._contiguous_sample_runs([50]), [[0]])


class AdjacencyMetricsTest(unittest.TestCase):
    """R-2：只有连续样帧对才产出合法的表情/闪烁指标。"""

    def _q(self, expr=0.0, flicker=7.89):
        return {"per_frame": [_frame(expr=expr) for _ in range(3)],
                "flicker": flicker, "expression_worst_change": expr,
                "expression_worst_index": 2, "expression_jump_frames": [2]}

    def test_non_contiguous_samples_have_no_pairs(self):
        adj = assistant._adjacency_metrics(self._q(expr=0.73), [np.zeros((4, 4, 3), np.uint8)] * 3,
                                           [24, 74, 124], "s.jpg", _plan())
        self.assertEqual(adj["pairs"], 0)
        self.assertEqual(adj["runs"], 3)
        self.assertFalse(adj["flicker_valid"])
        self.assertEqual(adj["expr_worst"], 0.0)
        self.assertEqual(adj["reevaluated"], 0)

    def test_single_contiguous_run_reuses_sequence_result(self):
        q = self._q(expr=0.30)
        frames = [np.zeros((4, 4, 3), np.uint8)] * 3
        with mock.patch.object(assistant.registry, "evaluate_sequence") as es:
            adj = assistant._adjacency_metrics(q, frames, [10, 11, 12], "s.jpg", _plan())
        es.assert_not_called()
        self.assertEqual(adj["pairs"], 2)
        self.assertTrue(adj["flicker_valid"])
        self.assertAlmostEqual(adj["expr_worst"], 0.30, places=3)

    def test_mixed_runs_only_reevaluate_contiguous_parts(self):
        frames = [np.zeros((4, 4, 3), np.uint8)] * 4
        fake = {"per_frame": [_frame(expr=0.0), _frame(expr=0.62)],
                "flicker": 30.0, "expression_worst_change": 0.62,
                "expression_worst_index": 1, "expression_jump_frames": []}
        with mock.patch.object(assistant.registry, "evaluate_sequence", return_value=fake) as es:
            adj = assistant._adjacency_metrics(self._q(expr=0.9), frames, [10, 11, 60, 90],
                                               "s.jpg", _plan())
        self.assertEqual(es.call_count, 1, "只应对连续段重评一次")
        self.assertEqual(adj["pairs"], 1)
        self.assertEqual(adj["reevaluated"], 1)
        self.assertAlmostEqual(adj["expr_worst"], 0.62, places=3)
        # 间隔样帧上的 0.9 不应进入判决
        self.assertNotAlmostEqual(adj["expr_worst"], 0.9, places=3)


class RejudgeTest(unittest.TestCase):
    """R-2/R-3 判决：假异常不得触发返工，真实异常仍要触发。"""

    def test_gap_expression_is_not_a_retry(self):
        q = {"per_frame": [_frame() for _ in range(3)], "identity_std": 0.013,
             "occlusion_frames": [], "flicker": 7.89}
        adj = {"pairs": 0, "runs": 3, "flicker_valid": False, "flicker": 7.89, "expr_worst": 0.0}
        assistant._rejudge_samples(q, adj)
        self.assertEqual(q["verdict"], "pass")
        self.assertEqual(q["defect"], "")
        self.assertIn("不连续", q["reason"])

    def test_gap_expression_alone_cannot_retry(self):
        q = {"per_frame": [_frame() for _ in range(3)], "identity_std": 0.02,
             "occlusion_frames": [], "flicker": 7.89}
        adj = {"pairs": 0, "runs": 3, "flicker_valid": False, "flicker": 7.89, "expr_worst": 0.73}
        assistant._rejudge_samples(q, adj)
        self.assertEqual(q["verdict"], "pass", "没有连续对的 0.73 不得判返工")

    def test_contiguous_expression_jump_still_retries(self):
        q = {"per_frame": [_frame() for _ in range(3)], "identity_std": 0.02,
             "occlusion_frames": [], "flicker": 4.0}
        adj = {"pairs": 2, "runs": 1, "flicker_valid": True, "flicker": 4.0, "expr_worst": 0.73}
        assistant._rejudge_samples(q, adj)
        self.assertEqual(q["verdict"], "retry")
        self.assertEqual(q["defect"], "expression")
        self.assertIn("表情突变", q["reason"])

    def test_occlusion_retries_without_pairs(self):
        q = {"per_frame": [_frame() for _ in range(3)], "identity_std": 0.02,
             "occlusion_frames": [24], "flicker": 7.0}
        adj = {"pairs": 0, "runs": 3, "flicker_valid": False, "flicker": 7.0, "expr_worst": 0.0}
        assistant._rejudge_samples(q, adj)
        self.assertEqual(q["verdict"], "retry")
        self.assertEqual(q["defect"], "occlusion")

    def test_per_frame_bad_still_retries(self):
        # 身份最低的那一帧就是不合格帧（真实素材里通常如此）
        per = [_frame(), _frame(verdict="retry", identity=0.55), _frame()]
        q = {"per_frame": per, "identity_std": 0.02, "occlusion_frames": [], "flicker": 5.0}
        adj = {"pairs": 0, "runs": 3, "flicker_valid": False, "flicker": 5.0, "expr_worst": 0.0}
        assistant._rejudge_samples(q, adj)
        self.assertEqual(q["verdict"], "retry")
        self.assertEqual(q["defect"], "identity")

    def test_adjacent_flicker_still_retries_when_valid(self):
        q = {"per_frame": [_frame() for _ in range(3)], "identity_std": 0.02,
             "occlusion_frames": [], "flicker": 40.0}
        adj = {"pairs": 2, "runs": 1, "flicker_valid": True, "flicker": 40.0, "expr_worst": 0.0}
        assistant._rejudge_samples(q, adj)
        self.assertEqual(q["verdict"], "retry")
        self.assertEqual(q["defect"], "flicker")


class DiagnoseWindowTest(unittest.TestCase):
    """R-3：返工前连续帧复核。"""

    def _run(self, per, anchor=60, frames_n=11, span=5):
        q = {"expression_worst_frame": anchor, "worst_frame": anchor}
        fake = {"per_frame": per, "flicker": 5.0, "expression_worst_change": 0.2,
                "verdict": "pass", "reason": "逐帧质量达标"}
        with mock.patch.object(assistant, "_read_frame_window",
                               return_value=[np.zeros((8, 8, 3), np.uint8)] * frames_n):
            with mock.patch.object(assistant.registry, "evaluate_sequence", return_value=fake):
                return assistant._diagnose_retry_window("o.mp4", q, "s.jpg", _plan(), span=span)

    def test_single_bad_frame_is_not_confirmed(self):
        per = [_frame() for _ in range(11)]
        per[5] = _frame(verdict="retry")
        doc = self._run(per)
        self.assertEqual(doc["max_run"], 1)
        self.assertFalse(doc["confirmed"])
        self.assertIn("不足", doc["note"])
        self.assertEqual(doc["start"], 55)
        self.assertEqual(doc["end"], 65)

    def test_two_consecutive_bad_frames_confirm(self):
        per = [_frame() for _ in range(11)]
        per[4] = _frame(verdict="retry")
        per[5] = _frame(verdict="retry")
        doc = self._run(per)
        self.assertEqual(doc["max_run"], 2)
        self.assertTrue(doc["confirmed"])
        self.assertIn("复核成立", doc["note"])

    def test_expression_jump_marks_both_frames(self):
        per = [_frame() for _ in range(11)]
        per[6] = _frame(expr=0.73)
        doc = self._run(per)
        self.assertTrue(doc["confirmed"], "一次真实表情跳变应算作连续 2 帧异常")
        self.assertEqual(doc["bad_frames"], [60, 61])
        self.assertEqual(doc["max_run"], 2)

    def test_clean_window_is_not_confirmed(self):
        doc = self._run([_frame() for _ in range(11)])
        self.assertFalse(doc["confirmed"])
        self.assertEqual(doc["bad_frames"], [])

    def test_missing_anchor(self):
        q = {}
        doc = assistant._diagnose_retry_window("o.mp4", q, "s.jpg", _plan())
        self.assertFalse(doc["confirmed"])
        self.assertIn("锚点", doc["note"])

    def test_unreadable_window(self):
        q = {"worst_frame": 3}
        with mock.patch.object(assistant, "_read_frame_window", return_value=[]):
            doc = assistant._diagnose_retry_window("o.mp4", q, "s.jpg", _plan())
        self.assertFalse(doc["confirmed"])
        self.assertIn("读不出", doc["note"])

    def test_min_run_constant(self):
        self.assertEqual(assistant.RETRY_DIAG_MIN_RUN, 2)
        self.assertEqual(assistant.RETRY_DIAG_SPAN, 5)


class FrameMapBadCountTest(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(assistant._frame_map_bad_count(None), 0)
        self.assertEqual(assistant._frame_map_bad_count([]), 0)
        self.assertEqual(assistant._frame_map_bad_count([{"verdict": "pass"}] * 3), 0)
        self.assertEqual(assistant._frame_map_bad_count(
            [{"verdict": "pass"}, {"verdict": "retry"}, {"verdict": ""}]), 2)


if __name__ == "__main__":
    unittest.main()
