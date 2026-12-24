"""P0 启动与接口契约回归测试（2026-12-24 阶段 1）。

覆盖审计报告中 5 个 P0 阻断点的真实契约，防止再次回退：

P0-01 授权模块
    - 无授权文件 / 文件损坏 / 字段缺失 / 格式完整 四种状态都必须返回可读结果，
      不得抛 ModuleNotFoundError、NameError 等未捕获异常；
    - 界面依赖的公共接口（session_verified / mark_session_verified /
      consume_first_run_pass / record_failure / locked_seconds / clear_failures /
      license_status_at / totp_seconds_left）必须真实存在且行为正确。

P0-02 图片服务接口
    - ImageService.swap_ready() 返回结构与 status() 一致，取决于真实引擎状态，
      不是恒真；MainWindow.engine 必须指向真实 SwapEngine。

P0-03 视频服务
    - 不再引用不存在的 VideoTask；提交前做真实素材/模型校验并给出中文原因。

P0-04/05 实时服务
    - 摄像头枚举使用 vcam.enumerate_devices，返回可用性与失败原因；
    - 服务构造、枚举、打开不存在设备都不抛异常。

说明：本用例不伪造功能成功——引擎/摄像头不可用时断言的是“如实返回不可用”，
而不是断言“可用”。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import licensing  # noqa: E402


class _FakeSettings:
    """内存设置替身：让失败计数/会话标记不落到用户真实 settings.json。"""

    def __init__(self) -> None:
        self._data: dict = {}
        self.saved = 0

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        self._data[key] = value

    def save(self):
        self.saved += 1
        return True

    @property
    def data(self):
        return dict(self._data)


class LicensingContractTest(unittest.TestCase):
    """P0-01：授权模块在任何文件状态下都不得崩溃。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._patches = [
            patch.object(licensing, "LICENSE_FILE", self.tmp / "license.json"),
            patch.object(licensing, "SETTINGS_DIR", self.tmp),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in self._patches:
            patcher.stop()
        self._tmp.cleanup()

    def test_no_license_file(self) -> None:
        ok, msg = licensing.license_status()
        self.assertFalse(ok)
        self.assertIsInstance(msg, str)
        self.assertIn("许可证", msg)

    def test_corrupted_license_file(self) -> None:
        (self.tmp / "license.json").write_text("{not-json", encoding="utf-8")
        ok, msg = licensing.license_status()
        self.assertFalse(ok)
        self.assertTrue("损坏" in msg or "读取" in msg, msg)

    def test_missing_required_fields(self) -> None:
        (self.tmp / "license.json").write_text(
            json.dumps({"format_version": "1.0", "v": "6.3.0"}), encoding="utf-8")
        ok, msg = licensing.license_status()
        self.assertFalse(ok)
        self.assertIn("缺少", msg)

    def test_hmac_legacy_payload_rejected(self) -> None:
        """历史 HMAC/裸签格式不得绕过新的 Ed25519 授权链路。"""
        payload = {
            "format_version": "1.0",
            "v": "7.0.0",
            "product": "HCSP",
            "machine": "TEST-MACHINE",
            "code_id": "abc123",
            "activated_at": "2026-12-24T00:00:00",
            "sig_algo": "hmac",
            "sig": "00",
        }
        (self.tmp / "license.json").write_text(
            json.dumps(payload), encoding="utf-8")
        ok, msg = licensing.license_status()
        self.assertFalse(ok, msg)
        self.assertIn("算法", msg)

    def test_license_status_at_any_path(self) -> None:
        path = self.tmp / "custom.json"
        self.assertEqual(licensing.license_status_at(path)[0], False)
        path.write_text("{}", encoding="utf-8")
        ok, msg = licensing.license_status_at(path)
        self.assertFalse(ok)
        self.assertIsInstance(msg, str)

    def test_public_api_exists_and_safe(self) -> None:
        for name in ("session_verified", "mark_session_verified",
                     "consume_first_run_pass", "record_failure",
                     "locked_seconds", "clear_failures", "license_status_at",
                     "totp_seconds_left"):
            self.assertTrue(hasattr(licensing, name), f"缺少公共接口 {name}")
        self.assertIsInstance(licensing.session_verified(), bool)
        self.assertTrue(1 <= licensing.totp_seconds_left() <= 30)

    def test_failure_lockout_flow(self) -> None:
        fake = _FakeSettings()
        with patch.object(licensing, "_app_settings", lambda: fake):
            locked, note = licensing.record_failure()
            self.assertFalse(locked)
            self.assertIn("还剩", note)
            for _ in range(licensing.MAX_FAILED_ATTEMPTS - 1):
                locked, note = licensing.record_failure()
            self.assertTrue(locked, note)
            self.assertGreater(licensing.locked_seconds(), 0)
            licensing.clear_failures()
            self.assertEqual(licensing.locked_seconds(), 0)


class ImageServiceContractTest(unittest.TestCase):
    """P0-02：swap_ready 必须是真实状态，且与 status() 语义一致。"""

    @classmethod
    def setUpClass(cls) -> None:
        from app.application.image_service import ImageService

        cls.service = ImageService()

    def test_swap_ready_shape(self) -> None:
        info = self.service.swap_ready()
        for key in ("ready", "swap_ready", "reason", "detail",
                    "backend", "device", "provider", "label"):
            self.assertIn(key, info)
        self.assertIsInstance(info["ready"], bool)
        self.assertIsInstance(info["swap_ready"], bool)
        self.assertEqual(info["ready"], info["swap_ready"])
        if not info["ready"]:
            self.assertTrue(info["reason"], "未就绪时必须给出原因")

    def test_status_consistent_with_swap_ready(self) -> None:
        info = self.service.swap_ready()
        status = self.service.status()
        self.assertIsInstance(status, dict)
        self.assertEqual(status["ready"], info["ready"])
        self.assertEqual(status["swap_ready"], info["swap_ready"])

    def test_engine_property_is_swap_engine(self) -> None:
        from app.core.swap import SwapEngine

        self.assertIsInstance(self.service.engine, SwapEngine)
        self.assertIs(self.service.engine, self.service.engine)


class VideoServiceContractTest(unittest.TestCase):
    """P0-03：视频服务不得引用不存在的 VideoTask，提交前必须真实校验。"""

    def test_no_video_task_symbol(self) -> None:
        from app.application import video_service

        self.assertFalse(hasattr(video_service, "VideoTask"),
                         "video_service 不应再持有不存在的 VideoTask")

    def test_submit_rejects_missing_inputs(self) -> None:
        from app.application.video_service import VideoService

        svc = VideoService()
        result = svc.submit_swap_video("missing_source.jpg", "missing.mp4", "out.mp4")
        self.assertFalse(result["queued"])
        self.assertIn("来源照片不存在", result["reason"])

    def test_verify_output_on_missing_file(self) -> None:
        from app.application.video_service import VideoService

        svc = VideoService()
        self.assertFalse(svc.verify_output("definitely_missing.mp4")["valid"])


class RealtimeServiceContractTest(unittest.TestCase):
    """P0-04/05：实时服务使用真实采集与真实枚举。"""

    @classmethod
    def setUpClass(cls) -> None:
        from app.application.realtime_service import RealtimeService

        cls.service = RealtimeService()

    def test_enumerate_cameras_shape(self) -> None:
        devices = self.service.enumerate_cameras()
        self.assertIsInstance(devices, list)
        for item in devices:
            self.assertEqual(set(item.keys()),
                             {"index", "name", "available", "reason"})
            self.assertIsInstance(item["available"], bool)
            if not item["available"]:
                self.assertTrue(item["reason"], "不可用必须给出原因")

    def test_camera_report_message(self) -> None:
        report = self.service.camera_report()
        self.assertIsInstance(report["message"], str)
        self.assertTrue(report["message"])
        self.assertEqual(report["count"], len(report["devices"]))

    def test_open_missing_device_reports_reason(self) -> None:
        result = self.service.open_camera(device_index=97)
        self.assertFalse(result["opened"])
        self.assertTrue(result["reason"])
        self.service.close_camera()

    def test_stats_before_start_are_zero(self) -> None:
        stats = self.service.get_stats()
        self.assertEqual(stats["frames_processed"], 0)
        self.assertFalse(stats["running"])
        self.service.shutdown()


class MainWindowStartupTest(unittest.TestCase):
    """启动阻断点：主窗口必须能真实构造并干净退出。"""

    def test_main_window_constructs(self) -> None:
        try:
            from PySide6.QtWidgets import QApplication
        except Exception as exc:  # 没有 Qt 时如实跳过
            self.skipTest(f"PySide6 不可用：{exc}")

        from app.application.service_container import ServiceContainer
        from app.ui.theme import apply_theme

        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        container = ServiceContainer()
        from app.ui.main_window import MainWindow

        window = MainWindow(container=container)
        try:
            from app.core.swap import SwapEngine

            self.assertIsInstance(window.engine, SwapEngine)
            self.assertTrue(window.windowTitle())
            # 状态栏刷新不得抛异常（历史 P0：image_service.swap_ready 不存在）
            window._update_engine_pills()
            window.refresh_all()
        finally:
            window.close()
            container.shutdown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
