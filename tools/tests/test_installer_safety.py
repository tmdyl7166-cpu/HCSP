"""安装载荷拷贝安全测试；仅使用临时目录，不运行安装/卸载。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from installer import app_installer
from installer.app_installer import _copy_models_with_progress


class InstallerSafetyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_installer_safety_"))

    def test_same_size_corrupt_model_is_replaced_from_payload(self):
        root = Path(tempfile.mkdtemp(prefix="hcsp_installer_copy_"))
        source = root / "payload" / "model.onnx"
        target = root / "install" / "Models" / "model.onnx"
        source.parent.mkdir(parents=True)
        target.parent.mkdir(parents=True)
        source.write_bytes(b"A" * 16)
        target.write_bytes(b"B" * 16)
        self.assertEqual(source.stat().st_size, target.stat().st_size)
        count = _copy_models_with_progress(
            source.parent, target.parent, 0, 100, lambda *_args: None)
        self.assertEqual(count, 1)
        self.assertEqual(target.read_bytes(), source.read_bytes())

    def test_model_copy_refuses_symlink_destination_root(self):
        root = Path(tempfile.mkdtemp(prefix="hcsp_installer_link_"))
        source = root / "payload"
        outside = root / "outside"
        source.mkdir()
        outside.mkdir()
        (source / "model.onnx").write_bytes(b"payload")
        link = root / "Models"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前 Windows 账户/策略不允许创建目录符号链接")
        with self.assertRaisesRegex(RuntimeError, "符号链接"):
            _copy_models_with_progress(source, link, 0, 100, lambda *_args: None)

    def _payload(self, root: Path) -> Path:
        payload = root / "payload"
        payload.mkdir()
        (payload / app_installer.APP_EXE).write_bytes(b"new app")
        (payload / app_installer.UNINSTALL_EXE).write_bytes(b"new uninstaller")
        return payload

    def test_copy_failure_does_not_delete_existing_license(self):
        payload = self._payload(self.tmp)
        target = self.tmp / "install"
        auth = target / "Settings" / "license.dat"
        auth.parent.mkdir(parents=True)
        auth.write_bytes(b"existing-license")
        with patch.object(app_installer, "payload_dir", return_value=payload), \
                patch.object(app_installer, "_copy_with_progress",
                             side_effect=OSError("disk full")), \
                patch.object(app_installer.licensing, "delete_license_at") as delete:
            with self.assertRaisesRegex(OSError, "disk full"):
                app_installer.install(target, shortcuts=False, registry=False)
        delete.assert_not_called()
        self.assertEqual(auth.read_bytes(), b"existing-license")

    def test_failed_reactivation_restores_previous_license(self):
        payload = self._payload(self.tmp)
        target = self.tmp / "install"
        auth = target / "Settings" / "license.dat"
        auth.parent.mkdir(parents=True)
        auth.write_bytes(b"existing-license")
        with patch.object(app_installer, "payload_dir", return_value=payload), \
                patch.object(app_installer.licensing, "activate_at",
                             return_value=(False, "activation failed")):
            with self.assertRaisesRegex(RuntimeError, "activation failed"):
                app_installer.install(target, shortcuts=False, registry=False,
                                      gate=("permanent", "fake-code"))
        self.assertEqual(auth.read_bytes(), b"existing-license")


if __name__ == "__main__":
    unittest.main()
