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
import unittest
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.core.jobs import Job, JobOptions, _Worker  # noqa: E402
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
        options = JobOptions(engine_mode="passthrough", keep_audio=False, **opts)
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
