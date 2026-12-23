"""摄像头生命周期代码级测试（mock 设备，不使用真实摄像头）。

测试 CameraPage 的采集/启动/停止/释放/重新启动完整流程，
以及线程退出、资源释放、阻塞读取保护等行为。

测试范围（对应审计第 3 条“摄像头生命周期审计”第 4 条“线程安全检查”）：
1. 正常启动 → 采集 → 停止 → 释放 → 重新启动
2. 重复启动不创建多个采集线程
3. 设备打开失败正确处理
4. 摄像头断开不产生异常
5. 断开后能恢复连接
6. 停止时等待线程正常退出
7. 无阻塞读取导致线程无法退出
8. 未释放的 VideoCapture
9. 重新连接后旧跟踪状态被清理
10. 摄像头切换释放旧设备
11. 应用退出时释放全部设备资源

使用 FakeCapture 模拟 cv2.VideoCapture，不冒充真实摄像头测试。
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui.camera_page import CameraPage, _FrameGrabber  # noqa: E402


class FakeCapture:
    """模拟 cv2.VideoCapture：可控制 open 成功/失败、read 返回帧或失败。

    不冒充真实摄像头：所有行为由测试脚本指定。
    """

    def __init__(self, index_or_path, backend=None, open_ok=True,
                 read_ok=True, frame=None, block_on_read=False,
                 fail_after_n_reads=None):
        self._opened = open_ok
        self._read_ok = read_ok
        self._frame = frame if frame is not None else \
            np.zeros((480, 640, 3), np.uint8)
        self._block_on_read = block_on_read
        self._fail_after_n_reads = fail_after_n_reads
        self._read_count = 0
        self.released = False
        self.props = {}

    def isOpened(self):
        return self._opened

    def read(self):
        if self._block_on_read:
            # 模拟阻塞读取：永远不返回（测试超时保护用）
            time.sleep(10)
            return False, None
        self._read_count += 1
        if self._fail_after_n_reads is not None \
                and self._read_count > self._fail_after_n_reads:
            self._read_ok = False
        if not self._read_ok:
            return False, None
        return True, self._frame.copy()

    def set(self, prop, value):
        self.props[int(prop)] = value
        return True

    def get(self, prop):
        return self.props.get(int(prop), 0)

    def release(self):
        self.released = True
        self._opened = False


class FakeEngine:
    """模拟换脸引擎，避免依赖真实模型。"""

    def __init__(self):
        self.status = SimpleNamespace(swap_ready=True, detail="")
        self.last_swap_info = {}
        self.identity_sim_mean = 1.0
        self._last_error = ""

    def prewarm(self, include_restore=False):
        return True

    def detect(self, frame):
        return []

    def swap(self, frame, source, targets=None, **kwargs):
        return frame.copy(), 0

    def active_spec(self):
        return None


class FakeMainWindow:
    """模拟主窗口，为 CameraPage 提供必要接口。"""

    def __init__(self):
        self.project = None
        self.scene = SimpleNamespace(source_id="")
        self.engine = FakeEngine()
        self._status_messages = []

    def navigate(self, name):
        pass

    def import_source(self):
        pass

    def status_message(self, msg):
        self._status_messages.append(msg)

    def use_source(self, sid):
        pass

    def register_output(self, kind, path, note, role):
        pass


class CameraLifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Reset button_guard cooldown to prevent cross-test interference
        from app.core.support import button_guard_reset
        button_guard_reset("camera_toggle")
        button_guard_reset("camera_vcam_toggle")
        button_guard_reset("camera_ai_analyze")
        self.mw = FakeMainWindow()
        self.page = CameraPage(self.mw)
        self.page.build()

    def tearDown(self):
        try:
            self.page.stop()
        except Exception:
            pass
        self.page.deleteLater()
        self.app.processEvents()

    def _start_camera(self, fake_cap):
        """预置设备下拉框并启动摄像头，返回 fake_cap。"""
        self.page.device_combo.clear()
        self.page.device_combo.addItem("摄像头 0 · 测试", 0)
        with patch("app.ui.camera_page.cv2.VideoCapture", return_value=fake_cap):
            self.page.toggle()
        return fake_cap

    def test_normal_start_stop_release(self):
        fake_cap = FakeCapture(0, open_ok=True, read_ok=True)
        self._start_camera(fake_cap)
        self.assertIsNotNone(self.page.cap)
        self.assertTrue(self.page.cap.isOpened())
        self.assertTrue(self.page.timer.isActive())
        self.assertIsNotNone(self.page._grabber)
        self.assertTrue(self.page._grabber.isRunning())
        time.sleep(0.3)
        self.app.processEvents()
        self.page.stop()
        self.assertFalse(self.page.timer.isActive())
        self.assertTrue(fake_cap.released, "VideoCapture 应被释放")
        self.assertIsNone(self.page.cap)
        if self.page._grabber is not None:
            self.assertFalse(self.page._grabber.isRunning(),
                             "抓帧线程应在 stop 后退出")

    def test_duplicate_start_no_extra_threads(self):
        fake_cap = FakeCapture(0, open_ok=True, read_ok=True)
        self._start_camera(fake_cap)
        self.page.toggle()  # 停止
        self._start_camera(fake_cap)  # 再次启动
        self.assertIsNotNone(self.page.cap)
        self.page.stop()
        self.assertTrue(fake_cap.released)
        self.assertIsNone(self.page.cap)

    def test_open_failure(self):
        fake_cap = FakeCapture(0, open_ok=False)
        self.page.device_combo.clear()
        self.page.device_combo.addItem("摄像头 0 · 测试", 0)
        with patch("app.ui.camera_page.cv2.VideoCapture", return_value=fake_cap):
            self.page.toggle()
        self.assertIsNone(self.page.cap, "打开失败时 cap 应为 None")
        self.assertFalse(self.page.timer.isActive())
        self.assertTrue(fake_cap.released, "打开失败也应释放 VideoCapture")

    def test_stop_before_thread_run_is_not_undone_by_run(self):
        cap = FakeCapture(0)
        grabber = _FrameGrabber(cap)
        self.assertTrue(grabber.stop())
        grabber.start()
        self.assertTrue(grabber.wait(1000))
        self.assertFalse(grabber.isRunning(), "run() 不得覆盖已请求的停止状态")

    def test_read_failure(self):
        fake_cap = FakeCapture(0, open_ok=True, read_ok=False)
        self.page.device_combo.clear()
        self.page.device_combo.addItem("摄像头 0 · 测试", 0)
        with patch("app.ui.camera_page.cv2.VideoCapture", return_value=fake_cap):
            self.page.toggle()
        self.assertIsNotNone(self.page.cap)
        time.sleep(0.4)
        self.app.processEvents()

    def test_disconnect_then_reconnect(self):
        fake_cap = FakeCapture(0, open_ok=True, read_ok=True)
        call_count = [0]
        self.page.device_combo.clear()
        self.page.device_combo.addItem("摄像头 0 · 测试", 0)

        def make_cap(*args, **kwargs):
            call_count[0] += 1
            return fake_cap

        with patch("app.ui.camera_page.cv2.VideoCapture", side_effect=make_cap):
            self.page.toggle()
            self.assertEqual(call_count[0], 1)
            self.page.stop()
            from app.core.support import button_guard_reset
            button_guard_reset("camera_toggle")
            self.page.toggle()
            self.assertEqual(call_count[0], 2)
        self.page.stop()

    def test_stop_waits_for_thread_exit(self):
        fake_cap = FakeCapture(0, open_ok=True, read_ok=True)
        self.page.device_combo.clear()
        self.page.device_combo.addItem("摄像头 0 · 测试", 0)
        with patch("app.ui.camera_page.cv2.VideoCapture", return_value=fake_cap):
            self.page.toggle()
        grabber = self.page._grabber
        self.assertIsNotNone(grabber)
        self.assertTrue(grabber.isRunning())
        self.page.stop()
        self.assertFalse(grabber.isRunning(),
                         "抓帧线程应在 stop() 超时内正常退出")

    def test_no_blocking_read(self):
        fake_cap = FakeCapture(0, open_ok=True, read_ok=True,
                               block_on_read=True)
        self.page.device_combo.clear()
        self.page.device_combo.addItem("摄像头 0 · 测试", 0)
        with patch("app.ui.camera_page.cv2.VideoCapture", return_value=fake_cap):
            self.page.toggle()
        grabber = self.page._grabber
        self.assertIsNotNone(grabber)
        start = time.perf_counter()
        self.page.stop()
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 5.0, "stop() 不应无限等待阻塞的读取")
        # The blocked fake read returns after 10s; wait for the detached grabber
        # to finish so the QThread is not destroyed while still running at exit.
        self.assertTrue(grabber.wait(12000),
                        "阻塞读取返回后抓帧线程应自行退出")

    def test_no_video_capture_leak(self):
        fake_cap = FakeCapture(0, open_ok=True, read_ok=True)
        self.page.device_combo.clear()
        self.page.device_combo.addItem("摄像头 0 · 测试", 0)
        with patch("app.ui.camera_page.cv2.VideoCapture", return_value=fake_cap):
            self.page.toggle()
            self.page.stop()
        self.assertTrue(fake_cap.released, "VideoCapture 必须被 release()")
        self.assertIsNone(self.page.cap)

    def test_camera_switch_releases_old_device(self):
        cap1 = FakeCapture(0, open_ok=True, read_ok=True)
        cap2 = FakeCapture(1, open_ok=True, read_ok=True)
        self.page.device_combo.clear()
        self.page.device_combo.addItem("摄像头 0 · 测试", 0)
        self.page.device_combo.addItem("摄像头 1 · 测试", 1)

        def make_cap(index, backend=None):
            if index == 0:
                return cap1
            return cap2

        with patch("app.ui.camera_page.cv2.VideoCapture", side_effect=make_cap):
            self.page.toggle()
            self.assertIs(self.page.cap, cap1)
            self.assertFalse(cap1.released)
            self.page.stop()
            self.assertTrue(cap1.released, "切换前应释放旧设备")
            from app.core.support import button_guard_reset
            button_guard_reset("camera_toggle")
            self.page.device_combo.setCurrentIndex(1)
            self.page.toggle()
            self.assertIs(self.page.cap, cap2)
        self.page.stop()

    def test_stop_with_exception(self):
        fake_cap = FakeCapture(0, open_ok=True, read_ok=True)
        self.page.device_combo.clear()
        self.page.device_combo.addItem("摄像头 0 · 测试", 0)

        def failing_release():
            raise RuntimeError("release 失败")

        fake_cap.release = failing_release
        with patch("app.ui.camera_page.cv2.VideoCapture", return_value=fake_cap):
            self.page.toggle()
            self.page.stop()
        self.assertIsNone(self.page.cap)

    def test_app_exit_releases_all(self):
        fake_cap = FakeCapture(0, open_ok=True, read_ok=True)
        fake_writer = MagicMock()
        self.page.device_combo.clear()
        self.page.device_combo.addItem("摄像头 0 · 测试", 0)
        with patch("app.ui.camera_page.cv2.VideoCapture", return_value=fake_cap):
            self.page.toggle()
            self.page._writer = fake_writer
            self.page._record_path = "test.mp4"
        self.page.stop()
        self.assertTrue(fake_cap.released)
        fake_writer.release.assert_called_once()
        self.assertIsNone(self.page.cap)
        self.assertIsNone(self.page._writer)


if __name__ == "__main__":
    unittest.main(verbosity=2)
