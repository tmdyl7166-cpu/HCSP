"""模型版本清单路径与损坏恢复测试；仅使用隔离临时目录。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import model_manager


class ModelManagerSafetyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_model_manifest_"))

    def test_corrupt_manifest_is_preserved_before_bootstrap(self):
        path = self.tmp / "versions.json"
        original = b'{"models": broken'
        path.write_bytes(original)
        model_manager.ModelManager(manifest_path=path, log_path=self.tmp / "events.log")
        backups = list(self.tmp.glob("versions.json.corrupt_*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        self.assertIn("models", path.read_text("utf-8"))

    def test_relative_and_models_absolute_paths_reject_traversal(self):
        root = self.tmp / "Models"
        root.mkdir()
        with patch.object(model_manager, "MODELS_DIR", root):
            for raw in ("../outside.onnx", "Models/../../outside.onnx",
                        str(root / ".." / "outside.onnx")):
                with self.subTest(path=raw), self.assertRaises(model_manager.ModelError):
                    model_manager._resolve(raw)

    def test_models_symlink_cannot_escape_root(self):
        root = self.tmp / "Models"
        outside = self.tmp / "outside"
        root.mkdir()
        outside.mkdir()
        link = root / "linked"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前 Windows 账户/策略不允许创建目录符号链接")
        with patch.object(model_manager, "MODELS_DIR", root):
            with self.assertRaises(model_manager.ModelError):
                model_manager._resolve("linked/model.onnx")

    def test_failed_manifest_commit_does_not_change_registered_versions(self):
        manager = model_manager.ModelManager(
            manifest_path=self.tmp / "versions.json", log_path=self.tmp / "events.log")
        before = manager.versions("inswapper")
        current = manager.current("inswapper")
        with patch.object(manager, "_write", side_effect=OSError("simulated disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                manager.register_version("inswapper", "candidate", self.tmp / "candidate.onnx",
                                         sha256="abc", size=3, set_current=True)
        self.assertEqual(manager.versions("inswapper"), before)
        self.assertEqual(manager.current("inswapper"), current)

    def test_failed_hot_swap_commit_keeps_previous_active_version(self):
        manager = model_manager.ModelManager(
            manifest_path=self.tmp / "versions.json", log_path=self.tmp / "events.log")
        candidate = self.tmp / "candidate.onnx"
        candidate.write_bytes(b"candidate")
        manager.register_version("inswapper", "candidate", candidate,
                                 sha256="", size=candidate.stat().st_size,
                                 set_current=False)
        current = manager.current("inswapper")
        with (patch.object(model_manager.models, "model_block_reason", return_value=""),
              patch.object(manager, "_build", return_value=object()),
              patch.object(manager, "_write", side_effect=OSError("simulated disk full"))):
            result = manager.swap_model("inswapper", "candidate")
        self.assertFalse(result["ok"])
        self.assertEqual(manager.current("inswapper"), current)
        self.assertEqual(manager.manifest()["models"]["inswapper"]["current"], current)


if __name__ == "__main__":
    unittest.main()
