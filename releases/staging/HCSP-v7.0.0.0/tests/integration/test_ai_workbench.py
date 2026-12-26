"""AI 工作台流程测试（v6.3.1）。

用假分析器 / 假执行器 / 假生成式服务驱动完整流程：
素材导入 → 素材分析 → 需求解析 → 方案规划 → 用户确认 → 任务执行
→ 质量检查 → 自动返工 → 结果交付，并验证：

- 多张参考照片、图片 + 视频混合素材、多镜头；
- 每个镜头独立保存需求与参数；
- 生成式能力与传统换脸严格区分，生成式不可用时明确说明原因、不伪造结果；
- 失败后重新规划，已完成镜头不重复执行；
- 项目保存 / 继续编辑 / 断点续跑与完整任务报告。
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

from app.ai.workbench import (  # noqa: E402
    CAP_GEN_IMAGE,
    CAP_GEN_VIDEO,
    CAP_SWAP,
    ShotSpec,
    Workbench,
    detect_capability,
)


def make_output(path, kind: str, frames: int = 1, fps: float = 10.0) -> str:
    """Create a real, decodable output file so the workbench can verify it."""
    import cv2  # noqa: E402
    import numpy as np  # noqa: E402

    from app.core import video_write  # noqa: E402

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if kind == "video":
        writer = video_write.open_writer(str(p), fps, (64, 64))
        try:
            for _ in range(max(1, int(frames))):
                writer.write(np.full((64, 64, 3), 90, np.uint8))
        finally:
            writer.release()
    else:
        if not cv2.imwrite(str(p), np.full((64, 64, 3), 90, np.uint8)):
            raise RuntimeError(f"无法写入测试图片：{p}")
    return str(p)


def ref_analyzer(path: str) -> dict:
    if str(path).lower().endswith(".mp4"):
        return {"ok": True, "kind": "video", "faces": 0, "suitable": False,
                "tips": ["参考视频只作为素材记录"], "summary": "参考视频"}
    return {"ok": True, "kind": "image", "faces": 1, "suitable": True,
            "summary": f"参考照片 {Path(path).name}"}


def target_analyzer(path: str) -> dict:
    if str(path).lower().endswith(".mp4"):
        return {"ok": True, "kind": "video", "width": 640, "height": 360,
                "frames": 100, "fps": 10.0, "duration": 10.0, "persons": 2,
                "summary": "目标视频"}
    return {"ok": True, "kind": "image", "width": 800, "height": 600,
            "frames": 1, "fps": 1.0, "duration": 0.0, "persons": 1,
            "summary": "目标图片"}


class FakeGenerative:
    """可控的生成式服务替身。"""

    def __init__(self, available: bool = False, reason: str = "未配置 API 密钥") -> None:
        self.available = available
        self.reason = reason
        self.calls = 0

    def status(self, capability: str) -> dict:
        return {"available": self.available, "capability": capability,
                "reason": self.reason if not self.available else "已就绪"}

    def generate(self, request):
        self.calls += 1
        from app.ai.generative import GenerativeResult

        if not self.available:
            return GenerativeResult(ok=False, capability=request.capability,
                                    message=self.reason, available=False)
        out_dir = Path(getattr(request, "out_dir", ".") or ".")
        if str(getattr(request, "capability", "")) == "video_generation":
            output = make_output(out_dir / f"gen_{self.calls:03d}.mp4",
                                 "video", frames=10)
        else:
            output = make_output(out_dir / f"gen_{self.calls:03d}.png", "image")
        return GenerativeResult(ok=True, capability=request.capability,
                                provider="fake", output=output,
                                message="生成完成")


class RecordingExecutor:
    """记录每个镜头的执行次数与参数，可按脚本返回结果。"""

    def __init__(self, results=None) -> None:
        self.calls: list[dict] = []
        self.results = list(results or [])
        self.index = 0

    def __call__(self, shot: ShotSpec, project: Workbench) -> dict:
        self.calls.append({"id": shot.id, "attempt": shot.attempts,
                           "params": dict(shot.params),
                           "requirement": shot.requirement})
        if self.index < len(self.results):
            item = self.results[self.index]
            self.index += 1
            if callable(item):
                return item(shot, project)
            return dict(item)
        ext = "mp4" if shot.kind == "video" else "jpg"
        output = make_output(Path(project.out_dir) / "outputs"
                             / f"{shot.id}_a{shot.attempts}.{ext}",
                             shot.kind, frames=max(1, int(shot.frames)),
                             fps=10.0)
        return {"ok": True, "output": output, "report": "",
                "quality": {"verdict": "pass"}, "score": 0.9,
                "message": "完成"}


def build(tmp: Path, executor=None, generative=None, max_reworks: int = 1) -> Workbench:
    for name in ("ref_a.jpg", "ref_b.png", "ref_video.mp4",
                 "target_video.mp4", "target_image.jpg"):
        p = tmp / name
        if not p.exists():
            p.write_bytes(b"fake-material")
    wb = Workbench(tmp, name="测试项目", executor=executor or RecordingExecutor(),
                   analyzer_ref=ref_analyzer, analyzer_target=target_analyzer,
                   generative_service=generative, max_reworks=max_reworks)
    wb.add_reference(str(tmp / "ref_a.jpg"))
    wb.add_reference(str(tmp / "ref_b.png"))
    wb.add_reference(str(tmp / "ref_video.mp4"))
    wb.add_target(str(tmp / "target_video.mp4"))
    wb.add_target(str(tmp / "target_image.jpg"))
    return wb


class WorkbenchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_wb_"))

    # ---- 1. 多素材 / 多镜头 / 每镜头独立需求与参数 ----
    def test_materials_and_multi_shot_plan(self):
        wb = build(self.tmp)
        self.assertEqual(len(wb.references), 3, "支持多张参考照片（含参考视频）")
        self.assertEqual([r.kind for r in wb.references], ["image", "image", "video"])
        self.assertEqual(wb.primary_reference(), str(self.tmp / "ref_a.jpg"))
        self.assertTrue(wb.set_primary_reference(1))
        self.assertEqual(wb.primary_reference(), str(self.tmp / "ref_b.png"))
        self.assertEqual(len(wb.targets), 2)
        self.assertEqual([t.kind for t in wb.targets], ["video", "image"],
                         "图片与视频目标素材可混合导入")

        wb.set_request("自然真实地换脸")
        self.assertEqual(detect_capability(wb.request), CAP_SWAP)
        shots = wb.plan(shot_seconds=2.0)
        # 10 秒视频按 2 秒切成 5 个镜头 + 1 张图片 = 6 个镜头
        self.assertEqual(len(shots), 6)
        self.assertEqual(sum(1 for s in shots if s.kind == "video"), 5)
        self.assertEqual(shots[-1].kind, "image")
        self.assertTrue(wb.set_shot("shot_0001", requirement="只换主角",
                                    params={"threshold": 0.6, "restore": True}))
        self.assertTrue(wb.set_shot("shot_0002", requirement="全部换脸",
                                    params={"threshold": 0.4}))
        self.assertEqual(wb.get_shot("shot_0001").requirement, "只换主角")
        self.assertEqual(wb.get_shot("shot_0001").params["threshold"], 0.6)
        self.assertEqual(wb.get_shot("shot_0002").params["threshold"], 0.4)
        self.assertFalse(wb.get_shot("shot_0002").params.get("restore"),
                         "镜头参数互不影响")
        self.assertFalse(wb.set_shot("shot_0001", capability="not_a_capability"))
        self.assertFalse(wb.set_shot("shot_9999", requirement="x"))
        plan = wb.shot_plan()
        self.assertEqual(len(plan.shots), 6)
        self.assertEqual(plan.by_index(1).requirement, "只换主角")
        self.assertEqual(plan.by_index(1).params["threshold"], 0.6)

    # ---- 2. 必须先确认方案才能执行 ----
    def test_execute_requires_confirmation(self):
        wb = build(self.tmp)
        wb.set_request("换脸")
        wb.plan()
        with self.assertRaises(RuntimeError) as ctx:
            wb.execute()
        self.assertIn("尚未确认", str(ctx.exception))
        self.assertTrue(wb.confirm())
        status = wb.execute()
        self.assertEqual(status["counts"]["done"], 2)
        self.assertEqual(status["stage"], "deliver")

    # ---- 3. 生成式不可用：明确原因，不伪造、不改走换脸 ----
    def test_generative_unavailable_is_blocked_not_faked(self):
        gen = FakeGenerative(available=False, reason="未配置可用的生成式图片服务")
        executor = RecordingExecutor()
        wb = build(self.tmp, executor=executor, generative=gen)
        wb.set_request("用生成式图片把人物放到海边")
        self.assertEqual(detect_capability(wb.request), CAP_GEN_IMAGE)
        shots = wb.plan()
        self.assertTrue(all(s.capability == CAP_GEN_IMAGE for s in shots))
        wb.confirm()
        status = wb.execute()
        self.assertEqual(status["counts"]["blocked"], len(shots))
        for shot in shots:
            self.assertEqual(shot.status, "blocked")
            self.assertIn("未配置可用的生成式图片服务", shot.error)
            self.assertEqual(shot.output, "", "不可用时不得伪造输出")
        self.assertEqual(executor.calls, [], "生成式镜头不得回退到换脸执行器")
        record = wb.replan(note="重试生成式")
        self.assertEqual(len(record["shots"]), len(shots))
        self.assertEqual(wb.shots[0].status, "blocked")
        self.assertIn("未配置可用的生成式图片服务", wb.shots[0].error)

    def test_generative_available_returns_result(self):
        gen = FakeGenerative(available=True)
        wb = build(self.tmp, generative=gen)
        wb.set_request("文生视频：让画面动起来")
        self.assertEqual(detect_capability(wb.request), CAP_GEN_VIDEO)
        wb.plan(shot_seconds=5.0)
        wb.confirm()
        wb.execute()
        self.assertGreaterEqual(gen.calls, 1)
        self.assertTrue(any(s.status == "done" for s in wb.shots))
        self.assertTrue(wb.outputs)
        for output in wb.outputs:
            self.assertTrue(Path(output).is_file(), output)
            self.assertTrue(output.startswith(str(self.tmp)), output)

    # ---- 4. 失败 → 重新规划 → 已完成镜头不重复执行 ----
    def test_failure_then_replan_and_skip_done_shots(self):
        out1 = make_output(self.tmp / "shot_0001.mp4", "video", frames=100)
        out2 = make_output(self.tmp / "shot_0002.jpg", "image")
        results = [
            {"ok": True, "output": out1, "quality": {"verdict": "pass"},
             "score": 0.9},
            {"ok": False, "message": "模拟执行失败"},
            {"ok": True, "output": out2, "quality": {"verdict": "pass"},
             "score": 0.88},
        ]
        executor = RecordingExecutor(results)
        wb = build(self.tmp, executor=executor)
        wb.set_request("换脸")
        wb.plan()
        wb.confirm()
        status = wb.execute()
        self.assertEqual(status["counts"]["done"], 1)
        self.assertEqual(status["counts"]["failed"], 1)
        self.assertEqual(wb.shots[1].status, "failed")
        self.assertIn("模拟执行失败", wb.shots[1].error)
        threshold_before = wb.shots[1].params["threshold"]

        record = wb.replan(note="失败后重新规划")
        self.assertEqual(record["shots"], ["shot_0002"])
        self.assertEqual(wb.shots[1].status, "pending")
        self.assertLess(wb.shots[1].params["threshold"], threshold_before)
        self.assertTrue(wb.shots[1].params["restore"])
        self.assertEqual(wb.shots[0].status, "done", "已完成镜头不受影响")

        calls_before = len(executor.calls)
        status2 = wb.execute()
        self.assertEqual(status2["counts"]["done"], 2)
        self.assertEqual(len(executor.calls) - calls_before, 1,
                         "重新执行只跑未完成的镜头，已完成镜头不重复处理")
        self.assertEqual(executor.calls[-1]["id"], "shot_0002")
        self.assertEqual(len(wb.replans), 1)

    # ---- 5. 质量检查 → 自动返工 ----
    def test_quality_failure_triggers_auto_rework(self):
        out1 = make_output(self.tmp / "a.mp4", "video", frames=100)
        out2 = make_output(self.tmp / "a2.mp4", "video", frames=100)
        results = [
            {"ok": True, "output": out1, "quality": {"verdict": "retry"},
             "score": 0.4},
            {"ok": True, "output": out2, "quality": {"verdict": "pass"},
             "score": 0.88},
        ]
        executor = RecordingExecutor(results)
        wb = build(self.tmp, executor=executor, max_reworks=1)
        wb.set_request("换脸")
        wb.plan()
        wb.confirm()
        wb.execute()
        first = wb.get_shot("shot_0001")
        self.assertEqual(first.status, "done")
        self.assertEqual(first.rework_count, 1)
        self.assertEqual(first.attempts, 2)
        self.assertEqual(first.output, str(self.tmp / "a2.mp4"))
        self.assertEqual(first.score, 0.88)
        self.assertTrue(first.params["restore"])
        self.assertLess(first.params["threshold"], 0.45)
        self.assertEqual(wb.get_shot("shot_0002").rework_count, 0)
        self.assertTrue(any(e["stage"] == "rework" for e in wb.events))

    # ---- 6. 项目保存 / 继续编辑 / 续跑 ----
    def test_save_load_and_resume_project(self):
        out1 = make_output(self.tmp / "s1.mp4", "video", frames=100)
        executor = RecordingExecutor([
            {"ok": True, "output": out1, "quality": {"verdict": "pass"},
             "score": 0.9},
            {"ok": False, "message": "第一次失败"},
        ])
        wb = build(self.tmp, executor=executor)
        wb.set_request("换脸")
        wb.plan()
        wb.confirm()
        wb.execute()
        path = wb.save(self.tmp / "project.json")
        self.assertTrue(Path(path).exists())

        loaded = Workbench.load(path, executor=RecordingExecutor(),
                                analyzer_ref=ref_analyzer,
                                analyzer_target=target_analyzer,
                                generative_service=FakeGenerative())
        self.assertEqual(len(loaded.shots), 2)
        self.assertEqual(loaded.shots[0].status, "done")
        self.assertEqual(loaded.shots[1].status, "failed")
        self.assertEqual(loaded.request, "换脸")
        self.assertEqual(loaded.get_shot("shot_0001").output, out1)
        self.assertTrue(loaded.set_shot("shot_0002", requirement="只换主角",
                                        params={"threshold": 0.5}))
        loaded.resume()
        self.assertEqual(loaded.shots[0].status, "done")
        self.assertEqual(loaded.shots[1].status, "done")
        self.assertEqual(loaded.get_shot("shot_0002").requirement, "只换主角")
        self.assertEqual(len(loaded.outputs), 2)

    # ---- 7. 完整任务报告 ----
    def test_report_contains_full_workflow(self):
        wb = build(self.tmp, generative=FakeGenerative(available=False))
        wb.set_request("换脸")
        wb.plan()
        wb.confirm()
        wb.execute()
        report = wb.report()
        for key in ("references", "targets", "shots", "generative", "outputs",
                    "replans", "events", "errors", "status"):
            self.assertIn(key, report)
        self.assertEqual(len(report["references"]), 3)
        self.assertEqual(len(report["targets"]), 2)
        self.assertEqual(len(report["shots"]), 2)
        self.assertIn("generative_image", report["generative"])
        self.assertIn("generative_video", report["generative"])
        self.assertEqual(report["status"]["counts"]["done"], 2)
        self.assertEqual(report["stage_label"], "结果交付")


if __name__ == "__main__":
    unittest.main(verbosity=2)
