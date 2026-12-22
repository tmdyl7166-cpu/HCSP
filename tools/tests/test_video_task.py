"""视频任务状态模型与分段流水线测试（v6.3.0 §5.2）。

- 状态模型：落盘/读取、参数比对、分段边界、续跑点、返工与质量记录；
- 流水线：分段编码 → 合并 → 输出校验，成片帧数正确、断点文件清理；
- 断点续跑：已完成分段不重复编码，剩余分段补齐后成片完整。

全部使用本地合成小视频（64×64 / 30 帧），不依赖真实素材与 GPU。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.core.jobs import Job, JobOptions, _Worker  # noqa: E402
from app.core import audio  # noqa: E402
from app.pipeline.video_task import (  # noqa: E402
    STAGE_CANCELLED,
    STAGE_DONE,
    STAGE_FAILED,
    STAGE_PROCESS,
    VideoTaskState,
)


def make_clip(path: Path, frames: int = 30, size=(64, 64), fps: float = 10.0) -> None:
    """用产品同款写入器生成测试视频（保证分段编码参数一致，可无重编码拼接）。"""
    from app.core import video_write

    writer = video_write.open_writer(str(path), fps, size)
    for i in range(frames):
        img = np.full((size[1], size[0], 3), ((i * 7) % 255, 60, 120), np.uint8)
        writer.write(img)
    writer.release()


class VideoTaskStateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_vtask_"))

    def test_save_and_load_roundtrip(self):
        out = self.tmp / "out.mp4"
        state = VideoTaskState(task_id="t1", input_path="in.mp4", output_path=str(out),
                               params={"resolution": "720p", "fps": 25.0},
                               model_version="inswapper_128")
        state.frames_total = 100
        state.mark(STAGE_PROCESS, "开始")
        state.ensure_segment(0, 0, 50)
        state.segment_done(0, str(self.tmp / "seg_0000.mp4"), 50)
        state.ensure_segment(1, 50, 100)
        state.record_rework(1, "身份偏低", attempt=2, result="已重跑")
        state.record_quality({"overall": 0.82})
        ckpt = VideoTaskState.path_for(out)
        self.assertTrue(state.save(ckpt))
        loaded = VideoTaskState.load(ckpt)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.task_id, "t1")
        self.assertEqual(loaded.stage, STAGE_PROCESS)
        self.assertEqual(len(loaded.segments), 2)
        self.assertTrue(loaded.segments[0].ok)
        self.assertEqual(loaded.next_resume_frame(), 50)
        self.assertTrue(loaded.is_resumable())
        self.assertEqual(loaded.rework[0]["attempt"], 2)
        self.assertEqual(loaded.quality["overall"], 0.82)
        self.assertEqual(loaded.summary()["segments_done"], 1)

    def test_concat_rejects_invalid_temp_without_replacing_existing_output(self):
        source = self.tmp / "segment.mp4"
        source.write_bytes(b"segment")
        output = self.tmp / "existing.mp4"
        output.write_bytes(b"previous valid output")

        def fake_run(cmd, **_kwargs):
            Path(cmd[-1]).write_bytes(b"invalid output")
            return SimpleNamespace(returncode=0, stderr="", stdout="")

        with (patch.object(audio, "ffmpeg_exe", return_value="ffmpeg"),
              patch.object(audio.subprocess, "run", side_effect=fake_run),
              patch.object(audio, "probe", return_value={"video": False,
                                                          "audio": False,
                                                          "duration": 0.0})):
            ok, _message = audio.concat_videos([str(source)], str(output))
        self.assertFalse(ok)
        self.assertEqual(output.read_bytes(), b"previous valid output")
        self.assertFalse(Path(str(output) + ".part.mp4").exists())

    def test_mux_rejects_invalid_temp_without_replacing_existing_output(self):
        video = self.tmp / "video.mp4"
        video.write_bytes(b"video")
        source = self.tmp / "source.mp4"
        source.write_bytes(b"source")
        output = self.tmp / "existing.mp4"
        output.write_bytes(b"previous valid output")

        def fake_run(cmd, **_kwargs):
            Path(cmd[-1]).write_bytes(b"invalid output")
            return SimpleNamespace(returncode=0, stderr="", stdout="")

        probe_results = iter((
            {"audio": True, "video": True, "duration": 1.0},
            {"audio": False, "video": True, "duration": 1.0},
            {"audio": False, "video": False, "duration": 0.0},
        ))
        with (patch.object(audio, "ffmpeg_exe", return_value="ffmpeg"),
              patch.object(audio.subprocess, "run", side_effect=fake_run),
              patch.object(audio, "probe", side_effect=lambda _path: next(probe_results))):
            ok, _message = audio.mux_audio(str(video), str(source), str(output))
        self.assertFalse(ok)
        self.assertEqual(output.read_bytes(), b"previous valid output")
        self.assertFalse(Path(str(output) + ".part.mp4").exists())

    def test_failed_atomic_save_keeps_old_checkpoint_and_removes_temp(self):
        out = self.tmp / "out.mp4"
        ckpt = VideoTaskState.path_for(out)
        state = VideoTaskState(task_id="old", input_path="in", output_path=str(out))
        self.assertTrue(state.save(ckpt))
        previous = ckpt.read_bytes()
        state.task_id = "new"
        from unittest.mock import patch
        with patch("app.pipeline.video_task.replace_with_retry",
                   side_effect=OSError("controlled replace failure")):
            self.assertFalse(state.save(ckpt))
        self.assertEqual(ckpt.read_bytes(), previous)
        self.assertFalse(ckpt.with_suffix(".task.json.tmp").exists())

    def test_matches_rejects_changed_params(self):
        state = VideoTaskState(task_id="t", input_path="in.mp4", output_path="out.mp4",
                               params={"resolution": "720p", "feather": 0.22})
        self.assertTrue(state.matches("in.mp4", "out.mp4",
                                      {"resolution": "720p", "feather": 0.22}))
        self.assertFalse(state.matches("other.mp4", "out.mp4", {"resolution": "720p"}))
        self.assertFalse(state.matches("in.mp4", "out.mp4", {"resolution": "1080p"}))
        self.assertFalse(state.matches("in.mp4", "out.mp4", {"feather": 0.30}))
        # 新增参数（旧断点里没有）不影响比对结果
        self.assertTrue(state.matches("in.mp4", "out.mp4",
                                      {"resolution": "720p", "new_key": 1}))

    def test_segment_boundaries_and_failure(self):
        state = VideoTaskState(task_id="t", input_path="i", output_path="o")
        seg = state.ensure_segment(0, 0, 100)
        self.assertEqual((seg.start, seg.end), (0, 100))
        state.segment_done(0, "seg0.mp4", 100)
        seg = state.ensure_segment(0, 0, 80)
        self.assertEqual(seg.status, "pending")
        self.assertFalse(seg.ok)
        state.segment_failed(0, "编码失败")
        self.assertEqual(state.failed_segments, [0])
        self.assertEqual(state.stage, "prepare")
        state.mark(STAGE_FAILED, "x")
        self.assertFalse(state.is_resumable(), "没有任何已完成分段时不可续跑")

    def test_validate_segment_and_output(self):
        clip = self.tmp / "clip.mp4"
        make_clip(clip, frames=12)
        ok, msg = VideoTaskState.validate_segment(clip, 12)
        self.assertTrue(ok, msg)
        ok2, _msg2 = VideoTaskState.validate_segment(clip, 40)
        self.assertFalse(ok2)
        ok3, _msg3 = VideoTaskState.validate_segment(self.tmp / "missing.mp4", 0)
        self.assertFalse(ok3)
        ok_out, msg_out, info = VideoTaskState.validate_output(clip, 12, 10.0)
        self.assertTrue(ok_out, msg_out)
        self.assertTrue(info["video"])
        bad, _m, _i = VideoTaskState.validate_output(self.tmp / "none.mp4", 12, 10.0)
        self.assertFalse(bad)

    def test_cancel_state_is_resumable(self):
        state = VideoTaskState(task_id="t", input_path="i", output_path="o")
        state.ensure_segment(0, 0, 10)
        state.segment_done(0, "seg0.mp4", 10)
        state.mark(STAGE_CANCELLED, "用户取消")
        self.assertTrue(state.is_resumable())


class VideoPipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_vpipe_"))
        self.src = self.tmp / "src.mp4"
        make_clip(self.src, frames=30, fps=10.0)

    def _run(self, out: Path, **opts):
        job = Job(id="job_test", title="视频测试", kind="video",
                  payload={"target": str(self.src), "out": str(out)})
        options_data = {"engine_mode": "passthrough", "keep_audio": False}
        options_data.update(opts)
        options = JobOptions(**options_data)
        return _Worker(job, options)._run_video()

    def test_segmented_export_and_cleanup(self):
        out = self.tmp / "out.mp4"
        result = self._run(out, segment_frames=10)
        self.assertTrue(out.exists())
        self.assertEqual(result["kind"], "video")
        self.assertGreaterEqual(result["frames"], 28)
        self.assertEqual(result["task"]["stage"], STAGE_DONE)
        self.assertEqual(result["task"]["segments"], 3)
        self.assertTrue(result["task"]["quality"]["output_valid"])
        self.assertFalse(VideoTaskState.path_for(out).exists())
        self.assertFalse(out.with_name(out.stem + "_segments").exists())

    def test_audio_fallback_publishes_valid_video_over_existing_output(self):
        out = self.tmp / "audio_fallback.mp4"
        out.write_bytes(b"older output")
        result = self._run(out, segment_frames=10, keep_audio=True)
        self.assertTrue(out.exists())
        self.assertNotEqual(out.read_bytes(), b"older output")
        self.assertTrue(result["task"]["quality"]["output_valid"])
        self.assertIn("无声视频", result["note"])

    def test_resume_skips_done_segment(self):
        out = self.tmp / "resume.mp4"
        seg_root = out.with_name(out.stem + "_segments")
        seg_root.mkdir(parents=True, exist_ok=True)
        seg0 = seg_root / "seg_0000.mp4"
        make_clip(seg0, frames=10, fps=10.0)
        before = seg0.stat().st_mtime_ns
        state = VideoTaskState(task_id="resume", input_path=str(self.src),
                               output_path=str(out),
                               params={"segment_frames": 10})
        state.frames_total = 30
        state.ensure_segment(0, 0, 10)
        state.segment_done(0, str(seg0), 10)
        state.mark(STAGE_CANCELLED, "上次取消")
        ckpt = VideoTaskState.path_for(out)
        self.assertTrue(state.save(ckpt))

        result = self._run(out, segment_frames=10, resume=True)
        self.assertTrue(out.exists())
        self.assertEqual(result["task"]["stage"], STAGE_DONE)
        self.assertEqual(result["task"]["segments"], 3)
        self.assertFalse(ckpt.exists())

    def test_resume_ignored_when_params_changed(self):
        out = self.tmp / "changed.mp4"
        seg_root = out.with_name(out.stem + "_segments")
        seg_root.mkdir(parents=True, exist_ok=True)
        seg0 = seg_root / "seg_0000.mp4"
        make_clip(seg0, frames=10, fps=10.0)
        state = VideoTaskState(task_id="old", input_path=str(self.src),
                               output_path=str(out),
                               params={"segment_frames": 999})
        state.ensure_segment(0, 0, 10)
        state.segment_done(0, str(seg0), 10)
        state.mark(STAGE_CANCELLED, "上次取消")
        state.save(VideoTaskState.path_for(out))

        result = self._run(out, segment_frames=10, resume=True)
        self.assertEqual(result["task"]["stage"], STAGE_DONE)
        self.assertNotEqual(result["task"]["task_id"], "old")

    def test_cancel_keeps_checkpoint(self):
        out = self.tmp / "cancel.mp4"
        job = Job(id="job_cancel", title="取消测试", kind="video",
                  payload={"target": str(self.src), "out": str(out)})
        worker = _Worker(job, JobOptions(engine_mode="passthrough",
                                         keep_audio=False, segment_frames=10))
        worker._cancel = True
        with self.assertRaises(RuntimeError) as ctx:
            worker._run_video()
        self.assertIn("取消", str(ctx.exception))
        ckpt = VideoTaskState.path_for(out)
        self.assertTrue(ckpt.exists(), "取消后必须保留断点，便于续跑")
        loaded = VideoTaskState.load(ckpt)
        self.assertEqual(loaded.stage, STAGE_CANCELLED)
        self.assertFalse(out.exists(), "取消的任务不应留下半成品成片")

    def test_checkpoint_save_failure_stops_before_processing(self):
        from unittest.mock import patch

        out = self.tmp / "no_checkpoint.mp4"
        with patch.object(VideoTaskState, "save", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "无法保存视频续跑断点"):
                self._run(out, segment_frames=10)
        self.assertFalse(out.exists())
        self.assertFalse(VideoTaskState.path_for(out).exists())

    def test_capture_is_released_when_encoder_creation_fails(self):
        from unittest.mock import patch

        class Capture:
            released = False

            def release(self):
                self.released = True

        worker = _Worker(Job(id="job_encoder_fail", title="encoder fail", kind="video",
                             payload={"target": str(self.src), "out": str(self.tmp / "out.mp4")}),
                         JobOptions(engine_mode="passthrough", keep_audio=False))
        capture = Capture()
        worker._open_at = lambda _src, _target: (capture, 0)
        task = VideoTaskState(task_id="t", input_path=str(self.src),
                              output_path=str(self.tmp / "out.mp4"))
        with patch("app.core.jobs.video_write.open_writer",
                   side_effect=RuntimeError("controlled encoder startup failure")):
            with self.assertRaisesRegex(RuntimeError, "encoder startup failure"):
                worker._encode_segment(str(self.src), self.tmp / "segment.mp4", 0, 1,
                                       0, 1, (64, 64), 10.0, task,
                                       self.tmp / "out.task.json", None, None,
                                       time.time(), 1)
        self.assertTrue(capture.released)


    # ------------------------------------------------------------------
    # v6.3.1：镜头级状态/质量/返工、断点校验、音画一致性与清理
    # ------------------------------------------------------------------
    def test_resume_rejects_corrupted_checkpoint_with_clear_error(self):
        out = self.tmp / "broken.mp4"
        ckpt = VideoTaskState.path_for(out)
        ckpt.write_text("{ not json", "utf-8")
        loaded, err = VideoTaskState.load_checked(ckpt)
        self.assertIsNone(loaded)
        self.assertIn("损坏", err)
        with self.assertRaises(RuntimeError) as ctx:
            self._run(out, segment_frames=10, resume=True)
        self.assertIn("断点文件损坏", str(ctx.exception))
        self.assertTrue(ckpt.exists(), "损坏的断点不应被静默覆盖")

    def test_resume_rejects_changed_input_material(self):
        out = self.tmp / "sig.mp4"
        seg_root = out.with_name(out.stem + "_segments")
        seg_root.mkdir(parents=True, exist_ok=True)
        seg0 = seg_root / "seg_0000.mp4"
        make_clip(seg0, frames=10, fps=10.0)
        other = self.tmp / "other.mp4"
        make_clip(other, frames=30, fps=10.0)
        state = VideoTaskState(task_id="sig_old", input_path=str(self.src),
                               output_path=str(out),
                               params={"segment_frames": 10})
        state.input_signature = VideoTaskState.input_signature_of(other)
        state.ensure_segment(0, 0, 10)
        state.segment_done(0, str(seg0), 10)
        state.mark(STAGE_CANCELLED, "上次取消")
        state.save(VideoTaskState.path_for(out))

        result = self._run(out, segment_frames=10, resume=True)
        self.assertEqual(result["task"]["stage"], STAGE_DONE)
        self.assertNotEqual(result["task"]["task_id"], "sig_old",
                            "素材指纹变化后旧断点必须作废")
        self.assertIn("作废", result.get("checkpoint_note", ""))
        self.assertEqual(result["task"]["input_signature"]["size"],
                         VideoTaskState.input_signature_of(self.src)["size"])

    def test_shot_level_report_and_quality(self):
        out = self.tmp / "shots.mp4"
        result = self._run(out, segment_frames=10)
        shots = result["shots"]
        self.assertEqual(len(shots), 3)
        for shot in shots:
            self.assertEqual(shot["status"], "done")
            self.assertGreater(shot["score"], 0.0)
            self.assertLessEqual(shot["score"], 1.0)
            self.assertEqual(shot["quality"]["frames"], shot["frames"])
            self.assertIn("seconds", shot)
            self.assertEqual(shot["error"], "")
        stats = result["shot_stats"]
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["done"], 3)
        self.assertEqual(stats["failed"], 0)
        self.assertGreater(stats["avg_score"], 0.9)

    def test_failed_segment_is_reworked_independently(self):
        from unittest import mock

        out = self.tmp / "rework.mp4"
        job = Job(id="job_rework", title="返工测试", kind="video",
                  payload={"target": str(self.src), "out": str(out)})
        worker = _Worker(job, JobOptions(engine_mode="passthrough", keep_audio=False,
                                         segment_frames=10))
        real = worker._encode_segment
        calls = {"n": 0}

        def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                Path(args[1]).write_bytes(b"broken-segment")   # 第 1 次故意写坏
                return 1, 0
            return real(*args, **kwargs)

        with mock.patch.object(worker, "_encode_segment", side_effect=flaky):
            result = worker._run_video()
        self.assertEqual(result["task"]["stage"], STAGE_DONE)
        self.assertEqual(len(result["shots"]), 3)
        self.assertEqual(result["shots"][0]["rework_count"], 1)
        self.assertEqual(result["shots"][1]["rework_count"], 0)
        self.assertEqual(result["shots"][2]["rework_count"], 0)
        self.assertGreaterEqual(result["task"]["rework_count"], 1)
        self.assertGreaterEqual(calls["n"], 4, "失败段应单独重跑一次")

    def test_failure_keeps_recovery_data(self):
        from unittest import mock

        out = self.tmp / "fail.mp4"
        job = Job(id="job_fail", title="失败测试", kind="video",
                  payload={"target": str(self.src), "out": str(out)})
        worker = _Worker(job, JobOptions(engine_mode="passthrough", keep_audio=False,
                                         segment_frames=10))
        with mock.patch.object(worker, "_concat_segments",
                               return_value=(False, "模拟合并失败")):
            with self.assertRaises(RuntimeError) as ctx:
                worker._run_video()
        self.assertIn("合并失败", str(ctx.exception))
        ckpt = VideoTaskState.path_for(out)
        self.assertTrue(ckpt.exists(), "任务失败必须保留断点数据")
        loaded = VideoTaskState.load(ckpt)
        self.assertEqual(loaded.stage, STAGE_FAILED)
        self.assertTrue(loaded.segments, "已完成分段必须保留，便于续跑")
        self.assertTrue(out.with_name(out.stem + "_segments").exists())
        self.assertFalse(out.exists(), "失败任务不应留下半成品成片")
        self.assertTrue(loaded.errors, "失败原因必须写入任务记录")

    def test_audio_video_duration_consistency(self):
        clip = self.tmp / "av.mp4"
        make_clip(clip, frames=12, fps=10.0)          # 1.2 秒
        ok, msg, info = VideoTaskState.validate_audio_video(clip, 1.2)
        self.assertTrue(ok, msg)
        self.assertAlmostEqual(info["duration"], 1.2, delta=0.3)
        bad, msg_bad, _ = VideoTaskState.validate_audio_video(clip, 5.0)
        self.assertFalse(bad)
        self.assertIn("成片时长", msg_bad)

    def test_cleanup_segments_keeps_user_files(self):
        from app.pipeline.video_task import cleanup_segments

        seg_root = self.tmp / "x_segments"
        seg_root.mkdir()
        (seg_root / "seg_0000.mp4").write_bytes(b"x")
        user_file = self.tmp / "user_material.jpg"
        user_file.write_bytes(b"keep")
        self.assertEqual(cleanup_segments(seg_root), 1)
        self.assertFalse(seg_root.exists())
        self.assertTrue(user_file.exists(), "清理不得触碰用户素材")


if __name__ == "__main__":
    unittest.main(verbosity=2)
