"""多镜头任务管理测试（v6.3.0 §5.3）。

验证镜头表从分段表重建、状态流转、质量与返工记录、落盘往返，
以及 AI 视频流水线 state 中镜头同步函数的行为。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.pipeline.shot_plan import Shot, ShotPlan  # noqa: E402


def segments() -> list[dict]:
    return [
        {"index": 1, "path": "seg_0001.mp4", "start": 0, "end": 100, "frames": 100},
        {"index": 2, "path": "seg_0002.mp4", "start": 100, "end": 200, "frames": 100},
        {"index": 3, "path": "", "start": 200, "end": 260, "frames": 60},
    ]


class ShotPlanTest(unittest.TestCase):
    def test_from_segments(self):
        plan = ShotPlan.from_segments(segments(), fps=25.0, source="in.mp4",
                                      requirement="只换主角", tool="swap_faces")
        self.assertEqual(len(plan.shots), 3)
        first = plan.by_index(1)
        self.assertIsNotNone(first)
        self.assertEqual(first.id, "shot_0001")
        self.assertEqual(first.frames, 100)
        self.assertAlmostEqual(first.start_s, 0.0)
        self.assertAlmostEqual(first.end_s, 4.0)
        self.assertEqual(first.source, "in.mp4")
        self.assertEqual(first.requirement, "只换主角")
        self.assertEqual(first.tool, "swap_faces")
        self.assertEqual(first.status, "done")
        # 没有输出文件的分段视为未完成
        self.assertEqual(plan.by_index(3).status, "pending")
        self.assertEqual(plan.total_frames, 260)
        stats = plan.stats()
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["done"], 2)
        self.assertEqual(stats["pending"], 1)
        self.assertEqual(stats["frames"], 260)

    def test_mark_quality_rework(self):
        plan = ShotPlan.from_segments(segments())
        self.assertTrue(plan.mark("shot_0002", "running"))
        self.assertEqual(plan.by_index(2).status_label, "处理中")
        self.assertTrue(plan.record_quality("shot_0002", {"verdict": "retry",
                                                          "overall": 0.42}))
        self.assertEqual(plan.by_index(2).quality["verdict"], "retry")
        self.assertTrue(plan.record_rework("shot_0002", "身份相似度偏低"))
        shot = plan.by_index(2)
        self.assertEqual(shot.rework_count, 1)
        self.assertEqual(shot.status, "reworked")
        self.assertTrue(shot.ok)
        self.assertIn("身份相似度偏低", shot.quality["last_rework_reason"])
        self.assertFalse(plan.mark("shot_0002", "unknown-status"))
        self.assertFalse(plan.mark("shot_9999", "done"))

    def test_shot_at_frame_boundaries(self):
        plan = ShotPlan.from_segments(segments())
        self.assertEqual(plan.shot_at_frame(0).index, 1)
        self.assertEqual(plan.shot_at_frame(99).index, 1)
        self.assertEqual(plan.shot_at_frame(100).index, 2)
        self.assertEqual(plan.shot_at_frame(259).index, 3)
        self.assertIsNone(plan.shot_at_frame(260))

    def test_add_and_failed(self):
        plan = ShotPlan(fps=30.0, total_frames=60)
        s1 = plan.add(0, 30)
        s2 = plan.add(30, 60)
        self.assertEqual([s.id for s in plan.shots], ["shot_0001", "shot_0002"])
        plan.mark(s2.id, "failed", error="编码失败")
        self.assertEqual([s.id for s in plan.failed()], [s2.id])
        self.assertEqual(plan.pending()[0].id, s1.id)
        self.assertEqual(plan.shots[0].fps, 30.0)

    def test_save_load_roundtrip(self):
        plan = ShotPlan.from_segments(segments(), fps=24.0)
        plan.record_rework("shot_0001", "边缘生硬")
        tmp = Path(tempfile.mkdtemp(prefix="hcsp_shots_")) / "shots.json"
        self.assertTrue(plan.save(tmp))
        loaded = ShotPlan.load(tmp)
        self.assertIsNotNone(loaded)
        self.assertEqual(len(loaded.shots), 3)
        self.assertEqual(loaded.fps, 24.0)
        self.assertEqual(loaded.by_index(1).rework_count, 1)
        self.assertEqual(loaded.stats()["rework_total"], 1)
        self.assertIsNone(ShotPlan.load(tmp.parent / "missing.json"))

    def test_invalid_shot_data_is_tolerated(self):
        plan = ShotPlan.from_dict({"shots": [{"id": "shot_0001", "index": 1,
                                              "start_frame": 0, "end_frame": 10,
                                              "unknown_field": 1}],
                                   "fps": "bad", "total_frames": "x"})
        self.assertEqual(len(plan.shots), 1)
        self.assertIsInstance(plan.shots[0], Shot)


class AssistantShotSyncTest(unittest.TestCase):
    def test_sync_and_rework(self):
        from app.ai import assistant

        state = {"segments": segments(), "total_frames": 260, "fps": 25.0,
                 "request": "保持原声"}
        assistant._sync_shots(state, {"fps": 25.0}, "in.mp4")
        self.assertEqual(len(state["shots"]), 3)
        self.assertEqual(state["shots_stats"]["total"], 3)
        self.assertEqual(state["shots"][0]["requirement"], "保持原声")
        assistant._record_shot_rework(state, indexes=[2], reason="分片返工")
        self.assertEqual(state["shots"][1]["rework_count"], 1)
        self.assertEqual(state["shots"][1]["status"], "reworked")
        assistant._record_shot_rework(state, frames=[10], reason="微片返工")
        self.assertEqual(state["shots"][0]["rework_count"], 1)


    # ------------------------------------------------------------------
    # v6.3.1：镜头级独立需求/参数、返工历史、评分与镜头表保真
    # ------------------------------------------------------------------
    def test_per_shot_requirement_and_params(self):
        plan = ShotPlan.from_segments(segments())
        self.assertTrue(plan.set_requirement("shot_0001", "只换主角",
                                             {"threshold": 0.6, "restore": True}))
        self.assertTrue(plan.set_requirement("shot_0002", "全部换脸",
                                             {"threshold": 0.45, "restore": False}))
        self.assertEqual(plan.by_index(1).requirement, "只换主角")
        self.assertEqual(plan.by_index(2).requirement, "全部换脸")
        self.assertEqual(plan.by_index(1).params["threshold"], 0.6)
        self.assertEqual(plan.by_index(2).params["threshold"], 0.45)
        self.assertEqual(plan.by_index(3).params, {}, "未设置的镜头不受影响")
        self.assertFalse(plan.set_requirement("shot_9999", "x"))

    def test_rework_history_score_and_stats(self):
        plan = ShotPlan.from_segments(segments())
        plan.record_quality("shot_0001", {"verdict": "pass"}, score=0.92)
        plan.record_quality("shot_0002", {"verdict": "retry"}, score=0.41)
        plan.record_rework("shot_0002", "身份相似度偏低")
        plan.record_rework("shot_0002", "边缘生硬")
        shot = plan.by_index(2)
        self.assertEqual(shot.rework_count, 2)
        self.assertEqual(len(shot.rework_history), 2)
        self.assertEqual(shot.rework_history[0]["attempt"], 1)
        self.assertEqual(shot.score, 0.41)
        stats = plan.stats()
        self.assertEqual(stats["avg_score"], round((0.92 + 0.41) / 2, 4))
        self.assertEqual(stats["rework_total"], 2)
        # 成功标记时清掉旧的失败原因
        plan.mark("shot_0003", "failed", error="编码失败")
        self.assertEqual(plan.by_index(3).error, "编码失败")
        plan.mark("shot_0003", "done", output="seg_0003.mp4")
        self.assertEqual(plan.by_index(3).error, "")

    def test_preserve_from_keeps_quality_and_rework(self):
        old = ShotPlan.from_segments(segments())
        old.set_requirement("shot_0001", "只换主角", {"threshold": 0.6})
        old.record_quality("shot_0001", {"verdict": "pass"}, score=0.88)
        old.record_rework("shot_0002", "分片返工")
        rebuilt = ShotPlan.from_segments(segments())
        self.assertEqual(rebuilt.preserve_from(old), 3)
        self.assertEqual(rebuilt.by_index(1).quality["verdict"], "pass")
        self.assertEqual(rebuilt.by_index(1).score, 0.88)
        self.assertEqual(rebuilt.by_index(1).requirement, "只换主角")
        self.assertEqual(rebuilt.by_index(1).params["threshold"], 0.6)
        self.assertEqual(rebuilt.by_index(2).rework_count, 1)
        self.assertEqual(len(rebuilt.by_index(2).rework_history), 1)
        self.assertEqual(rebuilt.preserve_from(None), 0)

    def test_from_segments_keeps_segment_level_fields(self):
        segs = [{"index": 1, "start": 0, "end": 50, "frames": 50, "path": "a.mp4",
                 "quality": {"frames": 50, "fps": 25.0}, "score": 0.95,
                 "rework_count": 2, "attempts": 3, "status": "done",
                 "requirement": "镜头单独要求", "params": {"feather": 0.3}},
                {"index": 2, "start": 50, "end": 90, "frames": 40, "path": "",
                 "status": "failed", "error": "编码失败"}]
        plan = ShotPlan.from_segments(segs)
        first = plan.by_index(1)
        self.assertEqual(first.score, 0.95)
        self.assertEqual(first.rework_count, 2)
        self.assertEqual(first.requirement, "镜头单独要求")
        self.assertEqual(first.params["feather"], 0.3)
        second = plan.by_index(2)
        self.assertEqual(second.status, "failed")
        self.assertEqual(second.error, "编码失败")

    def test_split_shot_renumbers_and_keeps_params(self):
        plan = ShotPlan.from_segments(segments())
        plan.set_requirement("shot_0002", "全部换脸", {"threshold": 0.5})
        created = plan.split(2, 150)
        self.assertEqual(len(created), 2)
        self.assertEqual(len(plan.shots), 4)
        self.assertEqual([s.index for s in plan.shots], [1, 2, 3, 4])
        self.assertEqual([s.id for s in plan.shots],
                         ["shot_0001", "shot_0002", "shot_0003", "shot_0004"])
        self.assertEqual(plan.by_index(2).end_frame, 150)
        self.assertEqual(plan.by_index(3).start_frame, 150)
        self.assertEqual(plan.by_index(3).end_frame, 200)
        self.assertEqual(plan.by_index(2).requirement, "全部换脸")
        self.assertEqual(plan.by_index(3).params["threshold"], 0.5)
        self.assertEqual(plan.split(1, 999), [], "超出范围的拆分必须被拒绝")


if __name__ == "__main__":
    unittest.main(verbosity=2)
