"""AI 工作台闭环与异常治理测试（v6.3.2）。

覆盖：项目管理（保存/恢复/损坏/备份/并发安全写入）、素材校验与变更重检、
多镜头拆分/合并/排序/单镜头执行/复评/返工、跨镜头一致性、交付拼接与校验、
取消与续跑、统一任务中心调度与取消、关联字段持久化、受控异常记录。

全部使用本地合成素材（cv2 小视频/小图）与假执行器，不依赖真实模型/GPU。
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.ai import workbench as wb_mod  # noqa: E402
from app.ai.workbench import (CAP_GEN_IMAGE, CAP_SWAP, Workbench, WorkbenchError,  # noqa: E402
                              _kind_of)
from app.core import error_log  # noqa: E402
from app.core import task_status as TS  # noqa: E402
from app.core.job_scheduler import JobScheduler  # noqa: E402


def make_clip(path: Path, frames: int = 12, size=(64, 64), fps: float = 10.0) -> None:
    from app.core import video_write

    writer = video_write.open_writer(str(path), fps, size)
    for i in range(frames):
        img = np.full((size[1], size[0], 3), ((i * 9) % 255, 80, 140), np.uint8)
        writer.write(img)
    writer.release()


def make_image(path: Path, size=(64, 64)) -> None:
    img = np.full((size[1], size[0], 3), (60, 140, 200), np.uint8)
    cv2.imwrite(str(path), img)


def fake_ref_analyzer(path: str) -> dict:
    kind = "video" if _kind_of(path) == "video" else "image"
    return {"ok": True, "kind": kind, "faces": 1, "suitable": True,
            "summary": f"参考{kind}可用", "tips": ["正面清晰"]}


def fake_target_analyzer(path: str) -> dict:
    if _kind_of(path) == "video":
        return {"ok": True, "kind": "video", "width": 64, "height": 64, "frames": 12,
                "fps": 10.0, "duration": 1.2, "persons": 1, "summary": "目标视频 12 帧"}
    return {"ok": True, "kind": "image", "width": 64, "height": 64, "frames": 1,
            "fps": 1.0, "duration": 0.0, "persons": 1, "summary": "目标图片"}


class FakeExecutor:
    """假引擎：按镜头生成真实小文件（视频帧数=镜头帧数），可注入失败/慢速/质量结论。"""

    def __init__(self, *, fail_ids=None, verdicts=None, slow: float = 0.0):
        self.calls: list[str] = []
        self.fail_ids = set(fail_ids or [])
        self.verdicts = dict(verdicts or {})
        self.slow = float(slow)
        self._lock = threading.Lock()

    def __call__(self, shot, bench) -> dict:
        if self.slow:
            time.sleep(self.slow)
        with self._lock:
            self.calls.append(shot.id)
        if shot.id in self.fail_ids:
            return {"ok": False, "message": f"模拟失败：{shot.id}"}
        out_dir = Path(bench.out_dir) / "shots"
        out_dir.mkdir(parents=True, exist_ok=True)
        if shot.kind == "video":
            out = out_dir / f"{shot.id}_a{shot.attempts}.mp4"
            make_clip(out, frames=max(1, int(shot.frames)), fps=10.0)
        else:
            out = out_dir / f"{shot.id}_a{shot.attempts}.jpg"
            make_image(out)
        verdict = self.verdicts.get(shot.id, "pass")
        if verdict == "retry" and shot.attempts > 1:
            # 返工尝试视为质量已恢复：retry 结论只作用于首次执行，
            # 否则有限返工耗尽后镜头必然 failed，无法验证“返工后完成”。
            verdict = "pass"
        return {"ok": True, "output": str(out),
                "quality": {"verdict": verdict, "identity": 0.82, "reason": "假引擎质评"},
                "score": 0.9 if verdict == "pass" else 0.3}


class FakeGenerative:
    """假生成式服务：按能力返回可用/阻塞与结果。"""

    def __init__(self, available=True, reason="未配置生成式服务"):
        self.available = available
        self.reason = reason
        self.calls: list[str] = []

    def status(self, capability: str) -> dict:
        return {"available": self.available, "reason": "" if self.available else self.reason,
                "service": "fake"}

    def generate(self, request) -> dict:
        cap = str(getattr(request, "capability", "") or "")
        self.calls.append(cap)
        if not self.available:
            return {"ok": False, "available": False, "blocked": True,
                    "message": self.reason, "output": ""}
        out_dir = Path(getattr(request, "out_dir", "") or ".")
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"gen_{len(self.calls):03d}.png"
        make_image(out)
        return {"ok": True, "available": True, "output": str(out), "message": "假生成完成"}


class WorkbenchTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_wb632_"))
        self.kwargs = {"analyzer_ref": fake_ref_analyzer,
                       "analyzer_target": fake_target_analyzer}
        self.media()

    def media(self) -> dict:
        paths = {
            "ref_a": self.tmp / "ref_a.jpg",
            "ref_v": self.tmp / "ref_v.mp4",
            "tgt_v": self.tmp / "tgt_v.mp4",
            "tgt_img": self.tmp / "tgt_img.jpg",
        }
        make_image(paths["ref_a"])
        make_clip(paths["ref_v"], frames=12)
        make_clip(paths["tgt_v"], frames=12)
        make_image(paths["tgt_img"])
        return paths

    def build(self, executor=None, generative=None, **kw) -> Workbench:
        return Workbench(self.tmp / "out", name="闭环项目",
                         executor=executor or FakeExecutor(),
                         generative_service=generative, **self.kwargs, **kw)

    def ready(self, executor=None, generative=None, *,
              shot_seconds: float = 0.0, capability=None) -> Workbench:
        wb = self.build(executor, generative)
        wb.add_reference(str(self.tmp / "ref_a.jpg"))
        wb.add_target(str(self.tmp / "tgt_v.mp4"))
        wb.set_request("自然换脸")
        wb.plan(shot_seconds=shot_seconds, capability=capability)
        self.assertTrue(wb.confirm())
        return wb


class ProjectManagementTest(WorkbenchTestBase):
    def test_save_load_roundtrip_project_id_and_backup(self):
        wb = self.ready()
        wb.execute()
        path = wb.save()
        self.assertTrue(Path(path).is_file())
        self.assertEqual(wb.project_id[:3], "wb_")
        loaded, err = Workbench.load_checked(path, **self.kwargs)
        self.assertEqual(err, "")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.project_id, wb.project_id)
        self.assertEqual(len(loaded.shots), len(wb.shots))
        self.assertEqual(loaded.shots[0].status, "done")
        self.assertTrue(loaded.material_signatures)
        # 第二次保存：生成 .bak 备份，且不残留临时文件
        wb.save()
        self.assertTrue(Path(path + ".bak").is_file())
        leftovers = [p.name for p in Path(path).parent.iterdir()
                     if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])
        # 备份文件本身也可读取（用于损坏恢复）
        bak, bak_err = Workbench.load_checked(path + ".bak", **self.kwargs)
        self.assertEqual(bak_err, "")
        self.assertIsNotNone(bak)

    def test_corrupt_and_missing_project_errors(self):
        bad = self.tmp / "broken.json"
        bad.write_text("{not a json", "utf-8")
        obj, err = Workbench.load_checked(bad, **self.kwargs)
        self.assertIsNone(obj)
        self.assertIn("损坏", err)
        with self.assertRaises(WorkbenchError):
            Workbench.load(bad, **self.kwargs)
        wrong = self.tmp / "wrong.json"
        wrong.write_text("[1, 2, 3]", "utf-8")
        obj, err = Workbench.load_checked(wrong, **self.kwargs)
        self.assertIsNone(obj)
        self.assertIn("格式不正确", err)
        partial = self.tmp / "partial.json"
        partial.write_text('{"shots": "oops"}', "utf-8")
        obj, err = Workbench.load_checked(partial, **self.kwargs)
        self.assertIsNone(obj)
        self.assertIn("不完整", err)
        obj, err = Workbench.load_checked(self.tmp / "nope.json", **self.kwargs)
        self.assertIsNone(obj)
        self.assertIn("不存在", err)

    def test_save_failure_keeps_old_file_and_cleans_tmp(self):
        wb = self.ready()
        path = wb.save()
        old = Path(path).read_text("utf-8")
        orig = wb_mod.replace_with_retry
        wb_mod.replace_with_retry = lambda *a, **k: (_ for _ in ()).throw(
            OSError("磁盘已满（模拟）"))
        try:
            with self.assertRaises(WorkbenchError) as ctx:
                wb.save()
            self.assertIn("保存失败", str(ctx.exception))
        finally:
            wb_mod.replace_with_retry = orig
        self.assertEqual(Path(path).read_text("utf-8"), old)
        self.assertEqual([p.name for p in Path(path).parent.iterdir()
                          if p.name.endswith(".tmp")], [])

    def test_concurrent_saves_do_not_corrupt_project(self):
        wb = self.ready()
        path = self.tmp / "concurrent.json"
        errors: list[str] = []

        def worker():
            try:
                wb.save(path)
            except Exception as exc:  # pragma: no cover - 失败时断言
                errors.append(str(exc))

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        obj, err = Workbench.load_checked(path, **self.kwargs)
        self.assertEqual(err, "")
        self.assertIsNotNone(obj)
        self.assertEqual(obj.project_id, wb.project_id)


class MaterialGovernanceTest(WorkbenchTestBase):
    def test_invalid_materials_rejected_with_reason(self):
        wb = self.build()
        missing = wb.add_reference(str(self.tmp / "missing.png"))
        self.assertFalse(missing.ok)
        self.assertIn("不存在", missing.error)
        wrong_ext = self.tmp / "notes.txt"
        wrong_ext.write_text("x", "utf-8")
        bad_target = wb.add_target(str(wrong_ext))
        self.assertIn("不支持的素材格式", bad_target.error)
        directory = wb.add_reference(str(self.tmp))
        self.assertIn("不是文件", directory.error)
        self.assertTrue(wb.errors)

    def test_material_change_marks_related_done_shots_pending(self):
        wb = self.ready()
        wb.execute()
        self.assertTrue(all(s.status == "done" for s in wb.shots))
        first_attempts = wb.shots[0].attempts
        # 改动目标素材：相关镜头回到待执行，且不自动重跑
        target = self.tmp / "tgt_v.mp4"
        make_clip(target, frames=12)
        st = target.stat()
        os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        change = wb.refresh_materials()
        self.assertIn(str(target), change["changed"])
        self.assertEqual(change["affected"], [s.id for s in wb.shots])
        self.assertTrue(all(s.status == "pending" and s.stale for s in wb.shots))
        self.assertEqual(wb.shots[0].attempts, first_attempts)
        # 参考照片变化只影响换脸镜头
        ref = self.tmp / "ref_a.jpg"
        make_image(ref, size=(70, 70))
        st = ref.stat()
        os.utime(ref, ns=(st.st_atime_ns, st.st_mtime_ns + 1_500_000_000))
        change2 = wb.refresh_materials()
        self.assertIn(str(ref), change2["changed"])
        self.assertTrue(all(s.capability == CAP_SWAP for s in wb.shots))

    def test_remove_material_marks_but_keeps_shots(self):
        wb = self.ready()
        wb.execute()
        self.assertTrue(wb.remove_material(str(self.tmp / "tgt_v.mp4")))
        self.assertFalse(wb.remove_material(str(self.tmp / "tgt_v.mp4")))
        self.assertTrue(wb.shots and all(s.status == "pending" for s in wb.shots))
        self.assertTrue(all(s.stale for s in wb.shots))


class MultiShotAndDeliveryTest(WorkbenchTestBase):
    def test_split_merge_move_remove_keep_ids_stable(self):
        wb = Workbench(self.tmp / "out", name="多镜头", executor=FakeExecutor(),
                       **self.kwargs)
        wb.add_target(str(self.tmp / "tgt_v.mp4"))
        wb.plan(shot_seconds=0.6)   # 12 帧 / 0.6s → 2 个镜头（0-6 / 6-12）
        self.assertEqual(len(wb.shots), 2)
        first, second = wb.shots
        pair = wb.split_shot(first.id, 3)
        self.assertEqual(len(pair), 2)
        self.assertEqual(len(wb.shots), 3)
        self.assertEqual(pair[0].end_frame, 3)
        self.assertEqual(pair[1].start_frame, 3)
        self.assertNotEqual(pair[1].id, first.id)
        merged = wb.merge_shot(first.id)
        self.assertIsNotNone(merged)
        self.assertEqual(merged.end_frame, 6)
        self.assertEqual(len(wb.shots), 2)
        ids_before = [s.id for s in wb.shots]
        self.assertTrue(wb.move_shot(second.id, -1))
        self.assertEqual({s.id for s in wb.shots}, set(ids_before))
        self.assertEqual(wb.shots[0].id, second.id)
        self.assertEqual([s.index for s in wb.shots], [1, 2])
        self.assertTrue(wb.remove_shot(second.id))
        self.assertEqual(len(wb.shots), 1)
        self.assertEqual(wb.split_shot(wb.shots[0].id, 999), [])
        self.assertIsNone(wb.merge_shot("shot_missing"))

    def test_single_shot_reexecute_reevaluate_rework(self):
        executor = FakeExecutor()
        wb = self.ready(executor, shot_seconds=0.6)
        wb.execute()
        done = {s.id: s.attempts for s in wb.shots}
        target = wb.shots[0]
        before = dict(done)
        shot = wb.reexecute_shot(target.id)
        self.assertEqual(shot.attempts, before[target.id] + 1)
        for other in wb.shots[1:]:
            self.assertEqual(other.attempts, before[other.id])
        self.assertEqual(executor.calls[-1], target.id)
        report = wb.reevaluate_shot(target.id)
        self.assertTrue(report["ok"])
        self.assertIn("verdict", report)
        threshold_before = float(target.params.get("threshold", 0.45))
        reworked = wb.rework_shot(target.id, reason="测试返工")
        self.assertGreaterEqual(reworked.rework_count, 1)
        self.assertLess(float(reworked.params["threshold"]), threshold_before)
        self.assertTrue(reworked.params.get("restore"))
        self.assertEqual(reworked.status, "done")
        self.assertEqual(executor.calls[-1], target.id)

    def test_reevaluate_failure_marks_score_down(self):
        executor = FakeExecutor()
        wb = self.ready(executor)
        wb.execute()
        shot = wb.shots[0]
        shot.output = str(self.tmp / "missing_output.mp4")
        report = wb.reevaluate_shot(shot.id)
        self.assertFalse(report["ok"])
        self.assertLessEqual(shot.score, 0.4)

    def test_consistency_report_records_identity_and_style(self):
        wb = self.ready(FakeExecutor(), shot_seconds=0.6)
        wb.execute()
        report = wb.consistency_report()
        self.assertEqual(report["checked"], 2)
        self.assertTrue(report["identity"]["available"])
        self.assertTrue(report["identity"]["consistent"])
        self.assertAlmostEqual(report["identity"]["mean"], 0.82, places=2)
        self.assertTrue(report["style"]["consistent"])
        wb.shots[1].params = dict(wb.shots[1].params, style="anime")
        report2 = wb.consistency_report()
        self.assertFalse(report2["style"]["consistent"])
        self.assertEqual(len(report2["style"]["variants"]), 2)

    def test_deliver_multi_shot_concat_and_audio_check(self):
        wb = self.ready(FakeExecutor(), shot_seconds=0.6)
        wb.execute()
        result = wb.deliver()
        self.assertTrue(result["verified"], result.get("message"))
        self.assertTrue(result["spliced"])
        video = Path(result["video"])
        self.assertTrue(video.is_file())
        self.assertEqual(video.parent, wb.out_dir)
        self.assertTrue(Path(result["report_path"]).is_file())
        self.assertEqual(result["frames_expected"], 12)
        self.assertIn("consistency", result)
        self.assertTrue(wb.status()["delivery_ready"])
        report = wb.report()
        self.assertEqual(report["delivery"]["video"], str(video))
        self.assertTrue(all("quality" in s for s in report["shots"]))

    def test_deliver_without_done_shots_raises(self):
        wb = self.build()
        with self.assertRaises(WorkbenchError):
            wb.deliver()

    def test_deliver_relative_out_path_stays_in_out_dir(self):
        wb = self.ready(FakeExecutor())
        wb.execute()
        result = wb.deliver("final.mp4")
        self.assertTrue(result["verified"], result.get("message"))
        self.assertEqual(Path(result["video"]).parent, wb.out_dir)

    def test_image_and_video_mixed_project(self):
        wb = Workbench(self.tmp / "out", name="混合", executor=FakeExecutor(),
                       **self.kwargs)
        wb.add_target(str(self.tmp / "tgt_img.jpg"))
        wb.add_target(str(self.tmp / "tgt_v.mp4"))
        wb.plan()
        self.assertEqual(sorted(s.kind for s in wb.shots), ["image", "video"])
        wb.confirm()
        wb.execute()
        result = wb.deliver()
        self.assertTrue(result["verified"])
        self.assertEqual(len(result["images"]), 1)
        self.assertTrue(Path(result["video"]).is_file())


class GenerativeSeparationTest(WorkbenchTestBase):
    def _gen_project(self, service, capability):
        wb = self.build(executor=FakeExecutor(), generative=service)
        wb.add_reference(str(self.tmp / "ref_a.jpg"))
        wb.add_target(str(self.tmp / "tgt_v.mp4"))
        wb.set_request(f"生成式：{capability}")
        wb.plan(capability=capability)
        wb.confirm()
        return wb

    def test_generative_image_blocked_and_success(self):
        blocked = self._gen_project(FakeGenerative(available=False), CAP_GEN_IMAGE)
        blocked.execute()
        shot = blocked.shots[0]
        self.assertEqual(shot.status, "blocked")
        self.assertIn("未配置", shot.error)
        self.assertEqual(blocked.status()["counts"]["done"], 0)
        ok = self._gen_project(FakeGenerative(available=True), CAP_GEN_IMAGE)
        ok.execute()
        self.assertEqual(ok.shots[0].status, "done")
        self.assertTrue(Path(ok.shots[0].output).is_file())
        self.assertTrue(ok.deliver()["verified"])

    def test_generative_video_blocked_never_falls_back_to_swap(self):
        executor = FakeExecutor()
        wb = self.build(executor=executor, generative=FakeGenerative(available=False))
        wb.add_reference(str(self.tmp / "ref_a.jpg"))
        wb.add_target(str(self.tmp / "tgt_v.mp4"))
        wb.set_request("生成式视频")
        wb.plan(capability="generative_video")
        wb.confirm()
        wb.execute()
        self.assertEqual(wb.shots[0].status, "blocked")
        self.assertEqual(executor.calls, [])   # 绝不自动回退到传统换脸
        record = wb.replan(note="重试生成式视频")
        self.assertEqual(wb.shots[0].status, "blocked")
        self.assertEqual(executor.calls, [])
        self.assertIn(wb.shots[0].id, record["shots"])


class CancelAndResumeTest(WorkbenchTestBase):
    def test_cancel_before_execute_runs_nothing(self):
        executor = FakeExecutor()
        wb = self.ready(executor)
        wb.request_cancel()
        status = wb.execute()
        self.assertEqual(status["stage"], "cancelled")
        self.assertEqual(executor.calls, [])
        self.assertEqual(status["counts"]["pending"], 1)
        wb.reset_cancel()
        wb.execute()
        self.assertEqual(wb.shots[0].status, "done")

    def test_cancel_between_shots_keeps_done_and_resume_skips_done(self):
        executor = FakeExecutor()
        wb = self.ready(executor, shot_seconds=0.6)
        calls = {"n": 0}

        def cancel_after_first():
            return len(executor.calls) >= 1

        status = wb.execute(cancel=cancel_after_first)
        self.assertEqual(status["stage"], "cancelled")
        self.assertEqual(status["counts"]["done"], 1)
        self.assertEqual(status["counts"]["pending"], 1)
        first_id = wb.shots[0].id
        first_attempts = wb.shots[0].attempts
        # 保存后重新打开并续跑：已完成镜头不重复执行
        path = wb.save()
        loaded, err = Workbench.load_checked(path, **self.kwargs)
        self.assertEqual(err, "")
        loaded._executor = executor
        loaded.refresh_materials()
        result = loaded.resume()
        self.assertEqual(result["counts"]["done"], 2)
        self.assertEqual(loaded.get_shot(first_id).attempts, first_attempts)
        self.assertEqual(executor.calls.count(first_id), 1)

    def test_resume_after_interrupt_checks_materials(self):
        executor = FakeExecutor()
        wb = self.ready(executor)
        path = wb.save()
        loaded, err = Workbench.load_checked(path, **self.kwargs)
        self.assertEqual(err, "")
        loaded._executor = executor
        target = self.tmp / "tgt_v.mp4"
        make_clip(target, frames=12)
        st = target.stat()
        os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        result = loaded.resume()
        self.assertEqual(result["counts"]["done"], 1)
        self.assertEqual(executor.calls, [loaded.shots[0].id])


class SchedulerIntegrationTest(WorkbenchTestBase):
    def setUp(self) -> None:
        super().setUp()
        from PySide6.QtCore import QCoreApplication
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self.sched = JobScheduler(
            state_path=self.tmp / "task_state.json",
            probe=lambda: {"available_mb": 9000, "cuda": False, "vram": {}})

    def _wait(self, predicate, timeout: float = 15.0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.02)
        return False

    def test_submit_runs_delivers_and_persists_linkage(self):
        from app.ai.workbench_runner import submit_workbench
        from app.core.task_state import job_from_record, job_to_record

        wb = self.ready(FakeExecutor(), shot_seconds=0.6)
        path = wb.save()
        job = submit_workbench(self.sched, wb, save_project=True)
        self.assertEqual(job.kind, "ai_workbench")
        self.assertEqual(job.kind_label, "AI 工作台")
        self.assertEqual(job.project_id, wb.project_id)
        self.assertEqual(Path(job.project_path), Path(path))
        self.assertEqual(job.shot_ids, [s.id for s in wb.shots])
        self.assertIn(CAP_SWAP, job.engine)
        self.assertTrue(self._wait(lambda: job.status == TS.DONE), job.error)
        result = job.payload.get("_result") or {}
        self.assertTrue(result.get("delivered"), result)
        self.assertEqual(Path(result["output"]).parent, wb.out_dir)
        self.assertEqual(len(result["shots"]), 2)
        self.assertTrue(result.get("report"))
        # 关联字段随任务持久化（重启后可定位项目/镜头）
        record = job_to_record(job)
        self.assertEqual(record["project_id"], wb.project_id)
        self.assertEqual(record["shot_ids"], job.shot_ids)
        self.assertIn("engine", record)
        rebuilt, _opts = job_from_record(record)
        self.assertEqual(rebuilt.project_id, wb.project_id)
        self.assertEqual(rebuilt.project_path, job.project_path)
        saved = (self.tmp / "task_state.json").read_text("utf-8")
        self.assertIn(wb.project_id, saved)

    def test_failed_job_reports_error_and_retry_increments(self):
        from app.ai.workbench_runner import submit_workbench

        executor = FakeExecutor(fail_ids={"shot_0001", "shot_0002"})
        wb = self.ready(executor, shot_seconds=0.6)
        wb.save()
        job = submit_workbench(self.sched, wb, save_project=False)
        self.assertTrue(self._wait(lambda: job.status == TS.FAILED), job.status)
        self.assertIn("模拟失败", job.error)
        self.assertTrue(all(s.status == "failed" for s in wb.shots))
        self.assertTrue(self.sched.retry(job.id))
        self.assertEqual(job.retries, 1)
        self.assertTrue(self._wait(
            lambda: job.status == TS.FAILED and job.retries == 1, timeout=15))
        self.assertEqual(job.retries, 1)
        self.assertTrue(any("重新加入队列" in str(h.get("message"))
                            for h in job.history))

    def test_cancel_running_job_then_resume_skips_done(self):
        from app.ai.workbench_runner import submit_workbench

        executor = FakeExecutor(slow=0.2)
        wb = self.ready(executor, shot_seconds=0.4)   # 12 帧 / 0.4s → 3 个镜头
        self.assertEqual(len(wb.shots), 3)
        wb.save()
        job = submit_workbench(self.sched, wb, save_project=False)
        self.assertTrue(self._wait(
            lambda: any(s.status == "done" for s in wb.shots) or job.status != TS.RUNNING,
            timeout=20))
        self.sched.cancel(job.id)
        self.assertTrue(self._wait(lambda: job.status == TS.CANCELLED, timeout=20),
                        f"{job.status} / {job.error}")
        done_ids = [s.id for s in wb.shots if s.status == "done"]
        self.assertGreaterEqual(len(done_ids), 1)
        self.assertLess(len(done_ids), 3)
        attempts_before = {s.id: s.attempts for s in wb.shots}
        # 继续未完成：只执行剩余镜头，已完成镜头不重复执行
        wb.refresh_materials()
        job2 = submit_workbench(self.sched, wb, save_project=False)
        self.assertTrue(self._wait(lambda: job2.status == TS.DONE, timeout=15),
                        job2.error)
        self.assertTrue(all(s.status == "done" for s in wb.shots))
        for sid in done_ids:
            shot = wb.get_shot(sid)
            self.assertEqual(shot.attempts, attempts_before[sid])


class ErrorGovernanceTest(unittest.TestCase):
    def test_note_swallowed_records_counts_and_never_raises(self):
        error_log.clear()
        error_log.note_swallowed("mod.fn", ValueError("boom"))
        error_log.note_swallowed("mod.fn", "text only")
        error_log.note_swallowed("mod.other", None)
        summary = error_log.summary()
        self.assertEqual(summary["total"], 3)
        self.assertEqual(summary["sites"], 2)
        self.assertEqual(error_log.counts()["mod.fn"], 2)
        recent = error_log.recent(2)
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[-1]["where"], "mod.other")
        self.assertIn("ValueError", error_log.recent(10)[0]["detail"])
        error_log.clear()
        self.assertEqual(error_log.summary()["total"], 0)

    def test_note_swallowed_optional_file_logging(self):
        error_log.clear()
        path = Path(tempfile.mkdtemp(prefix="hcsp_elog_")) / "swallowed.log"
        error_log.configure(path)
        try:
            error_log.note_swallowed("file.test", RuntimeError("line"))
        finally:
            error_log.configure(None)
        text = path.read_text("utf-8")
        self.assertIn("file.test", text)
        self.assertIn("RuntimeError", text)
        error_log.clear()


class ExecutorCancelContractTest(WorkbenchTestBase):
    """执行器签名兼容与取消判据语义（v6.3.2 回归）。

    回归背景：
    - 曾无条件以 ``executor(shot, project, cancel=...)`` 调用，两参数执行器
      全部抛 ``TypeError`` 并被记成镜头失败；
    - 自动返工曾把 ``request_cancel``（动作）当作取消判据传入，一旦执行器
      调用该回调就会把项目取消标记置位，导致队列中后续镜头被跳过。
    """

    def two_shots(self, executor, **kw) -> Workbench:
        wb = Workbench(self.tmp / "out", name="取消契约", executor=executor,
                       **self.kwargs, **kw)
        wb.add_reference(str(self.tmp / "ref_a.jpg"))
        wb.add_target(str(self.tmp / "tgt_v.mp4"))
        wb.set_request("自然换脸")
        wb.plan(shot_seconds=0.6)      # 12 帧 / 6 帧每镜头 → 2 个镜头
        self.assertEqual(len(wb.shots), 2)
        self.assertTrue(wb.confirm())
        return wb

    def test_two_arg_executor_is_not_broken_by_cancel_param(self):
        executor = FakeExecutor()
        wb = self.two_shots(executor)
        wb.execute()
        self.assertEqual([s.status for s in wb.shots], ["done", "done"])
        for shot in wb.shots:
            self.assertEqual(shot.error, "")

    def test_three_arg_executor_receives_readonly_predicate(self):
        seen: dict = {}

        def executor(shot, bench, cancel=None):
            seen["callable"] = callable(cancel)
            seen["value"] = None if cancel is None else cancel()
            # 输出校验收紧后必须返回真实可解码文件（与 FakeExecutor 同口径）
            out_dir = Path(bench.out_dir) / "shots"
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{shot.id}_a{shot.attempts}.mp4"
            make_clip(out, frames=max(1, int(shot.frames)), fps=10.0)
            return {"ok": True, "output": str(out), "quality": {"verdict": "pass"}}

        wb = self.two_shots(executor)
        wb.execute()
        self.assertTrue(seen["callable"])
        self.assertFalse(seen["value"])
        self.assertEqual([s.status for s in wb.shots], ["done", "done"])

    def test_cancel_in_engine_marks_pending_not_failed(self):
        def executor(shot, bench, cancel=None):
            bench.request_cancel()          # 模拟执行期间收到取消请求
            if cancel():
                return {"ok": False, "cancelled": True, "message": "已取消：引擎尚未启动"}
            return {"ok": True, "quality": {"verdict": "pass"}}

        wb = self.two_shots(executor)
        status = wb.execute()
        first, second = wb.shots
        self.assertEqual(first.status, "pending")
        self.assertEqual(first.error, "")
        self.assertIn("已取消", first.message)
        self.assertEqual(first.attempts, 1)
        self.assertEqual(second.status, "pending")
        self.assertEqual(second.attempts, 0)
        self.assertEqual(status["stage"], "cancelled")

    def test_auto_rework_does_not_cancel_remaining_shots(self):
        executor = FakeExecutor(verdicts={"shot_0001": "retry"})
        wb = self.two_shots(executor, max_reworks=1)
        status = wb.execute()
        self.assertFalse(wb.cancelled)
        self.assertGreaterEqual(wb.shots[0].rework_count, 1)
        self.assertEqual([s.status for s in wb.shots], ["done", "done"])
        self.assertEqual(status["counts"]["done"], 2)
        self.assertNotEqual(status["stage"], "cancelled")

    def test_manual_rework_clears_stale_flag_and_runs(self):
        executor = FakeExecutor()
        wb = self.two_shots(executor)
        wb.execute()
        target = wb.shots[0]
        wb.request_cancel()                 # 遗留取消标记
        reworked = wb.rework_shot(target.id, reason="测试返工")
        self.assertIsNotNone(reworked)
        self.assertEqual(reworked.status, "done")
        self.assertFalse(wb.cancelled)

    def test_default_executor_honours_cancel_before_engine(self):
        wb = self.ready(FakeExecutor())
        wb.reset_cancel()
        wb.request_cancel()
        called = {"n": 0}
        from app.ai import assistant as assistant_mod

        def _should_not_run(*a, **kw):
            called["n"] += 1
            raise AssertionError("取消后不得调用引擎入口")

        old = assistant_mod.run_image
        assistant_mod.run_image = _should_not_run
        try:
            result = wb_mod.default_executor(wb.shots[0], wb,
                                            cancel=wb._cancel_predicate)
        finally:
            assistant_mod.run_image = old
        self.assertFalse(result.get("ok"))
        self.assertTrue(result.get("cancelled"))
        self.assertEqual(called["n"], 0)
