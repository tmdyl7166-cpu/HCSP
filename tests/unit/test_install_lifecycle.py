"""安装生命周期单元测试（TASK-POSTINSTALL-FIX-001 / TASK-03）。

覆盖：
- 卸载标记的写入、读取与清除；
- 卸载清理只清固定激活记录并写重装标记，不触碰其它用户数据；
- 重装门禁 ``fixed_only`` 模式拒绝 TOTP，固定激活成功后清除限制标记；
- 普通模式下 TOTP 仅会话有效、不落盘。

完全离线；标记与激活记录都用临时目录覆盖，不写真实本机数据。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import install_lifecycle, login_auth  # noqa: E402

FIXED_CODE = "80AC-69c1-22AA-3990-C4B2"


class LifecycleMarkerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        os.environ["HCSP_LIFECYCLE_FILE"] = str(self.tmp / "lifecycle.json")
        os.environ["HCSP_ACTIVATION_FILE"] = str(self.tmp / "activation.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()
        os.environ.pop("HCSP_LIFECYCLE_FILE", None)
        os.environ.pop("HCSP_ACTIVATION_FILE", None)

    def test_absent_marker_not_required(self) -> None:
        self.assertFalse(install_lifecycle.requires_fixed_after_reinstall())

    def test_mark_uninstalled_sets_requirement(self) -> None:
        install_lifecycle.mark_uninstalled()
        self.assertTrue(install_lifecycle.requires_fixed_after_reinstall())
        # 标记文件不得包含任何验证码 / 种子 / 固定码。
        raw = (self.tmp / "lifecycle.json").read_text("utf-8")
        self.assertNotIn(FIXED_CODE, raw)
        self.assertNotIn(login_auth.TOTP_SECRET_BASE32, raw)

    def test_clear_requirement_removes_marker(self) -> None:
        install_lifecycle.mark_uninstalled()
        install_lifecycle.clear_reinstall_requirement()
        self.assertFalse(install_lifecycle.requires_fixed_after_reinstall())

    def test_uninstall_cleanup_clears_record_keeps_marker(self) -> None:
        self.assertTrue(login_auth.persist_activation(FIXED_CODE))
        self.assertTrue(login_auth.has_persisted_activation())
        install_lifecycle.uninstall_cleanup()
        self.assertFalse(login_auth.has_persisted_activation())
        self.assertTrue(install_lifecycle.requires_fixed_after_reinstall())

    def test_uninstall_cleanup_calls_vcam_unregister(self) -> None:
        from app.core import vcam
        calls = {"n": 0}
        orig = vcam.unregister

        def _rec():
            calls["n"] += 1
            return True, "test"

        vcam.unregister = _rec
        try:
            install_lifecycle.uninstall_cleanup()
        finally:
            vcam.unregister = orig
        self.assertEqual(calls["n"], 1)

    def test_vcam_unregister_absent_keys_no_raise(self) -> None:
        from app.core import vcam
        ok, msg = vcam.unregister()
        self.assertTrue(ok)
        self.assertIsInstance(msg, str)

    def test_cleanup_does_not_touch_other_settings(self) -> None:
        # 普通设置文件与作品目录在卸载清理后仍应保留。
        settings = self.tmp / "Settings"
        settings.mkdir()
        (settings / "app.json").write_text('{"k": 1}', "utf-8")
        outputs = self.tmp / "Outputs"
        outputs.mkdir()
        (outputs / "result.png").write_bytes(b"\x00\x01")
        install_lifecycle.uninstall_cleanup()
        self.assertTrue((settings / "app.json").exists())
        self.assertTrue((outputs / "result.png").exists())


class GateFixedOnlyTest(unittest.TestCase):
    """授权窗口 fixed_only 行为；Qt 不可用时如实跳过。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        os.environ["HCSP_LIFECYCLE_FILE"] = str(self.tmp / "lifecycle.json")
        os.environ["HCSP_ACTIVATION_FILE"] = str(self.tmp / "activation.json")
        try:
            from PySide6.QtWidgets import QApplication
            self.app = QApplication.instance() or QApplication([])
            from app.ui.activation_dialog import ActivationDialog
            self.ActivationDialog = ActivationDialog
        except Exception as exc:  # 没有 Qt 时跳过
            self.skipTest(f"PySide6 不可用：{exc}")

    def tearDown(self) -> None:
        self._tmp.cleanup()
        os.environ.pop("HCSP_LIFECYCLE_FILE", None)
        os.environ.pop("HCSP_ACTIVATION_FILE", None)

    def test_fixed_only_rejects_totp(self) -> None:
        install_lifecycle.mark_uninstalled()
        dlg = self.ActivationDialog(fixed_only=True)
        dlg.code_edit.setText(login_auth.current_totp())
        dlg._on_confirm()
        self.assertIsNone(dlg.result_info())
        self.assertIn("固定激活码", dlg.status.text())
        dlg.close()

    def test_fixed_code_clears_reinstall_requirement(self) -> None:
        install_lifecycle.mark_uninstalled()
        dlg = self.ActivationDialog(fixed_only=True)
        dlg.code_edit.setText(FIXED_CODE)
        dlg._on_confirm()
        info = dlg.result_info()
        self.assertIsNotNone(info)
        self.assertEqual(info["method"], "fixed")
        self.assertFalse(install_lifecycle.requires_fixed_after_reinstall())
        dlg.close()

    def test_normal_mode_totp_session_only(self) -> None:
        dlg = self.ActivationDialog(fixed_only=False)
        dlg.code_edit.setText(login_auth.current_totp())
        dlg._on_confirm()
        info = dlg.result_info()
        self.assertIsNotNone(info)
        self.assertEqual(info["method"], "totp")
        # TOTP 不落盘激活记录。
        self.assertFalse(login_auth.has_persisted_activation())
        dlg.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
