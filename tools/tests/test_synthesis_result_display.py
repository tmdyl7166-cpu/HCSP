"""合成结果写入/回传/预览显示链路回归测试（v6.3.2.1，CPU-only）。

覆盖：
- 正常生成图片 / 中文路径 / 路径含空格 / 输出目录不存在自动创建；
- 输出目录无写权限（非 root 环境）；
- 输出文件为空 / 损坏 / 图片无法解码；
- _verify_output_ex 错误类型区分（missing / empty / format / permission）；
- _Worker 正常回传结果（真实输出路径 + task_id）；
- PreviewArea.show_output 成功显示图片并切换最终输出页签；
- 页面切换 / 刷新素材预览后结果仍然保留；
- 结果链路诊断日志阶段记录。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["HCSP_HOME"] = tempfile.mkdtemp(prefix="hcsp_synth_home_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core import result_log  # noqa: E402
from app.core.media import (  # noqa: E402
    MediaWriteError,
    verify_image_file,
    write_image_verified,
)
from app.ui import ai_page as ai_page_mod  # noqa: E402
from app.ui.media_view import PreviewArea, bgr_to_qimage  # noqa: E402


def _image(w: int = 64, h: int = 48, color=(10, 20, 30)) -> np.ndarray:
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = color
    return img


class _MediaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_synth_"))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_write_normal_and_missing_dir(self):
        dst = self.tmp / "不存在目录" / "结果 图片.jpg"
        saved = write_image_verified(dst, _image(), quality=92)
        self.assertEqual(saved, dst)
        self.assertTrue(dst.is_file())
        self.assertGreater(dst.stat().st_size, 0)
        ok, msg, kind = verify_image_file(dst)
        self.assertTrue(ok, msg)
        self.assertEqual(kind, "ok")
        self.assertIn("64×48", msg)

    def test_write_chinese_path_png(self):
        dst = self.tmp / "中文 目录" / "合成结果.png"
        saved = write_image_verified(dst, _image(40, 30))
        self.assertTrue(saved.is_file())
        ok, msg, _kind = verify_image_file(saved)
        self.assertTrue(ok, msg)

    def test_write_permission_denied(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root 用户忽略目录权限")
        folder = self.tmp / "只读目录"
        folder.mkdir()
        os.chmod(folder, 0o500)
        try:
            with self.assertRaises(MediaWriteError) as ctx:
                write_image_verified(folder / "out.jpg", _image())
            self.assertEqual(ctx.exception.reason, "permission")
        finally:
            os.chmod(folder, 0o700)

    def test_verify_empty_and_corrupt(self):
        empty = self.tmp / "empty.jpg"
        empty.write_bytes(b"")
        ok, _msg, kind = verify_image_file(empty)
        self.assertFalse(ok)
        self.assertEqual(kind, "empty")
        bad = self.tmp / "bad.jpg"
        bad.write_bytes(b"not an image at all")
        ok, _msg, kind = verify_image_file(bad)
        self.assertFalse(ok)
        self.assertEqual(kind, "format")
        ok, _msg, kind = verify_image_file(self.tmp / "nope.jpg")
        self.assertFalse(ok)
        self.assertEqual(kind, "missing")

    def test_verify_output_error_types(self):
        from app.ui.ai_page import AiPage
        ok, msg, kind = AiPage._verify_output_ex(None, "", "image")
        self.assertFalse(ok)
        self.assertEqual(kind, "missing")
        empty = self.tmp / "zero.png"
        empty.write_bytes(b"")
        ok, _msg, kind = AiPage._verify_output_ex(None, str(empty), "image")
        self.assertEqual(kind, "empty")
        bad = self.tmp / "broken.png"
        bad.write_bytes(b"xxxx")
        ok, _msg, kind = AiPage._verify_output_ex(None, str(bad), "image")
        self.assertEqual(kind, "format")
        good = self.tmp / "ok.png"
        write_image_verified(good, _image())
        ok, _msg, kind = AiPage._verify_output_ex(None, str(good), "image")
        self.assertTrue(ok)
        self.assertEqual(kind, "ok")
        # 空视频文件按视频类型校验
        bad_video = self.tmp / "bad.mp4"
        bad_video.write_bytes(b"not a video")
        ok, _msg, kind = AiPage._verify_output_ex(None, str(bad_video), "video")
        self.assertFalse(ok)
        self.assertEqual(kind, "video")

    def test_bgr_to_qimage_owns_memory_and_handles_formats(self):
        frame = _image(8, 6, color=(10, 20, 30))  # BGR
        qimg = bgr_to_qimage(frame)
        self.assertFalse(qimg.isNull())
        self.assertEqual((qimg.width(), qimg.height()), (8, 6))
        color_before = qimg.pixelColor(0, 0)
        self.assertEqual((color_before.red(), color_before.green(), color_before.blue()),
                         (30, 20, 10))
        frame[:, :] = 255
        color_after = qimg.pixelColor(0, 0)
        self.assertEqual((color_after.red(), color_after.green(), color_after.blue()),
                         (30, 20, 10))
        gray = np.full((4, 5), 128, dtype=np.uint8)
        self.assertFalse(bgr_to_qimage(gray).isNull())
        bgra = np.zeros((4, 5, 4), dtype=np.uint8)
        self.assertFalse(bgr_to_qimage(bgra).isNull())
        self.assertTrue(bgr_to_qimage(np.zeros((0, 0, 3), dtype=np.uint8)).isNull())


class _QtBase(unittest.TestCase):
    app = None

    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            cls.app = QApplication([])
        else:
            cls.app = QApplication.instance()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_synth_qt_"))
        self._orig_logs_dir = result_log.LOGS_DIR
        result_log.LOGS_DIR = self.tmp / "logs"

    def tearDown(self):
        result_log.LOGS_DIR = self._orig_logs_dir
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _spin(self, n: int = 5) -> None:
        for _ in range(n):
            self.app.processEvents()


class PreviewDisplayTest(_QtBase):
    def test_show_output_success_and_tab_switch(self):
        img_path = self.tmp / "result.jpg"
        write_image_verified(img_path, _image(80, 60), quality=92)
        preview = PreviewArea()
        preview.resize(640, 480)
        preview.tabs.setCurrentIndex(0)
        ok = preview.show_output(str(img_path), "最终输出", task_id="t_display")
        self.assertTrue(ok)
        self.assertFalse(preview.canvas_output.pixmap().isNull())
        self.assertEqual(preview.tabs.currentIndex(), 2)
        self.assertTrue(preview._output_path.endswith("result.jpg"))
        stages = [x["stage"] for x in result_log.read_stages("t_display")]
        for need in ("output_path_received", "output_file_verified",
                     "output_image_decoded", "pixmap_created", "preview_updated"):
            self.assertIn(need, stages)

    def test_show_output_chinese_and_space_path(self):
        folder = self.tmp / "中文 输出 目录"
        folder.mkdir(parents=True)
        img_path = folder / "最终 结果.png"
        write_image_verified(img_path, _image(33, 21))
        preview = PreviewArea()
        ok = preview.show_output(str(img_path), "最终输出")
        self.assertTrue(ok)
        self.assertFalse(preview.canvas_output.pixmap().isNull())

    def test_page_switch_and_refresh_keep_output(self):
        img_path = self.tmp / "keep.jpg"
        write_image_verified(img_path, _image(50, 40))
        preview = PreviewArea()
        self.assertTrue(preview.show_output(str(img_path), "最终输出"))
        preview.tabs.setCurrentIndex(0)
        self._spin()
        # 模拟页面刷新：素材预览刷新（target 为 None）不得清掉有效输出
        preview.load_target(None)
        self.assertEqual(preview._output_path, str(img_path))
        self.assertFalse(preview.canvas_output.pixmap().isNull())
        preview.tabs.setCurrentIndex(2)
        self._spin()
        self.assertFalse(preview.canvas_output.pixmap().isNull())

    def test_show_output_missing_and_corrupt_reports_reason(self):
        preview = PreviewArea()
        ok = preview.show_output(str(self.tmp / "missing.png"))
        self.assertFalse(ok)
        self.assertIn("不存在", preview._output_error)
        bad = self.tmp / "corrupt.jpg"
        bad.write_bytes(b"broken")
        ok = preview.show_output(str(bad))
        self.assertFalse(ok)
        self.assertIn("无法解码", preview._output_error)
        self.assertTrue(preview.canvas_output.pixmap().isNull())
        empty = self.tmp / "empty.png"
        empty.write_bytes(b"")
        ok = preview.show_output(str(empty))
        self.assertFalse(ok)
        self.assertIn("为空", preview._output_error)

    def test_show_output_horizontal_and_vertical_fit(self):
        for name, size in (("wide.jpg", (200, 80)), ("tall.jpg", (60, 180))):
            path = self.tmp / name
            write_image_verified(path, _image(*size))
            preview = PreviewArea()
            self.assertTrue(preview.show_output(str(path)))
            self.assertEqual(preview.canvas_output.fit_mode(), "fit")
            self.assertFalse(preview.canvas_output.pixmap().isNull())


class WorkerResultTest(_QtBase):
    def test_worker_returns_real_output_path_and_task_id(self):
        out = self.tmp / "worker_result.jpg"
        write_image_verified(out, _image(64, 64))
        src = self.tmp / "src.jpg"
        write_image_verified(src, _image(64, 64))
        worker = ai_page_mod._Worker(str(src), str(src), "测试", str(self.tmp),
                                     use_ai=False, task_id="task_worker_1")
        received: list[dict] = []
        failed: list[str] = []
        worker.done.connect(lambda res: received.append(res))
        worker.failed.connect(lambda msg: failed.append(msg))
        with mock.patch.object(ai_page_mod.assistant, "run_image",
                               return_value={"kind": "image", "output": str(out),
                                             "quality": {}}):
            worker.start()
            worker.wait(5000)
        self._spin()
        self.assertEqual(failed, [])
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0].get("output"), str(out))
        self.assertEqual(received[0].get("task_id"), "task_worker_1")
        stages = [x["stage"] for x in result_log.read_stages("task_worker_1")]
        self.assertIn("task_started", stages)
        self.assertIn("synthesis_started", stages)
        self.assertIn("synthesis_finished", stages)

    def test_worker_failure_records_stage(self):
        worker = ai_page_mod._Worker("a", "b.jpg", "req", str(self.tmp),
                                     use_ai=False, task_id="task_worker_fail")
        failed: list[str] = []
        worker.failed.connect(lambda msg: failed.append(msg))
        with mock.patch.object(ai_page_mod.assistant, "run_image",
                               side_effect=RuntimeError("合成失败")):
            worker.start()
            worker.wait(5000)
        self._spin()
        self.assertTrue(failed and "合成失败" in failed[0])
        stages = result_log.read_stages("task_worker_fail")
        self.assertEqual(stages[-1]["stage"], "synthesis_finished")
        self.assertEqual(stages[-1]["status"], "failed")
        self.assertIn("合成失败", stages[-1]["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

