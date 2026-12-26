"""安全与数据完整性测试（v6.3.1）。

覆盖第八阶段要求里可在本地执行验证的部分：

- 模型文件下载后的 SHA256 校验（含“清单缺少哈希记录”严格模式）；
- 模型卸载的路径越权边界（只允许 Models/ 目录内、拒绝当前版本）；
- API 密钥日志脱敏（``redact_secrets``）与掩码展示；
- 子进程调用不使用 shell（``subprocess_win`` 传 List[str]）；
- 静态检查整体 0 error（无 shell=True / 明文密钥 / 坏导入）。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import io
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

os.environ.pop("HCSP_HOME", None)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import model_download, secret_store, subprocess_win  # noqa: E402
from app.core import error_log, support  # noqa: E402
from app.core.model_service import ModelService, _inside_models  # noqa: E402


class SecretRedactionTest(unittest.TestCase):
    def test_redact_masks_common_secret_shapes(self):
        text = ("请求失败 url=https://api.example.com/v1?key=ABCDEF123456 "
                "header=Bearer eyJhbGciOiJIUzI1NiJ9 "
                "openai=sk-abcdefghijklmnop google=AIzaSyA1234567890abcdef")
        out = secret_store.redact_secrets(text)
        for secret in ("ABCDEF123456", "eyJhbGciOiJIUzI1NiJ9",
                       "sk-abcdefghijklmnop", "AIzaSyA1234567890abcdef"):
            self.assertNotIn(secret, out, f"密钥片段泄漏：{secret}")
        self.assertIn("api.example.com", out)
        self.assertIn("key=***", out)

    def test_redact_keeps_plain_text(self):
        text = "任务失败：无法打开目标视频 target.mp4"
        self.assertEqual(secret_store.redact_secrets(text), text)
        self.assertEqual(secret_store.redact_secrets(""), "")

    def test_masked_display(self):
        self.assertEqual(secret_store.masked(""), "未设置")
        self.assertEqual(secret_store.masked("short"), "已设置（已隐藏）")
        masked = secret_store.masked("sk-1234567890abcdef")
        self.assertIn("…", masked)
        self.assertNotIn("567890a", masked)

    def test_support_error_text_redacts_nonstandard_key_assignment(self):
        secret = "sensitive-value-123456"
        message = support.friendly_error(RuntimeError(f"request failed api_key={secret}"))
        self.assertNotIn(secret, message)
        self.assertIn("api_key=***", message)

    def test_swallowed_errors_are_redacted_in_memory_and_file(self):
        secret = "sensitive-value-123456"
        log_path = self.tmp_path / "swallowed.log"
        error_log.clear()
        error_log.configure(log_path)
        try:
            error_log.note_swallowed("test", RuntimeError(f"token={secret}"))
            self.assertNotIn(secret, str(error_log.recent()))
            self.assertIn("token=***", str(error_log.recent()))
            self.assertNotIn(secret, log_path.read_text("utf-8"))
            self.assertIn("token=***", log_path.read_text("utf-8"))
        finally:
            error_log.configure(None)
            error_log.clear()

    def setUp(self) -> None:
        self.tmp_path = Path(tempfile.mkdtemp(prefix="hcsp_redact_"))


class ModelVerifyAndPathGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_sec_"))
        self.file = self.tmp / "weights.bin"
        self.file.write_bytes(b"fake-model-weights")

    def _patch(self, manifest_files: dict):
        fake_model = SimpleNamespace(key="gen", label="测试模型",
                                     files=[("weights.bin", "http://example")])
        self._orig = (model_download.get, model_download._load_manifest,
                      model_download._file_target, model_download._sync_flag)
        model_download.get = lambda key: fake_model if key == "gen" else None
        model_download._load_manifest = lambda key: {"files": dict(manifest_files)}
        model_download._file_target = lambda key, rel: self.tmp / rel
        model_download._sync_flag = lambda key, installed: None

    def tearDown(self) -> None:
        if hasattr(self, "_orig"):
            (model_download.get, model_download._load_manifest,
             model_download._file_target, model_download._sync_flag) = self._orig

    def test_verify_requires_hash_in_strict_mode(self):
        self._patch({})
        ok, msg = model_download.verify("gen")
        self.assertTrue(ok, "默认模式（兼容旧安装）允许缺哈希")
        ok_strict, msg_strict = model_download.verify("gen", require_hash=True)
        self.assertFalse(ok_strict, "严格模式必须拒绝没有哈希记录的模型")
        self.assertIn("缺少 SHA256", msg_strict)

    def test_verify_detects_hash_mismatch(self):
        self._patch({"weights.bin": {"sha256": "0" * 64, "size": self.file.stat().st_size}})
        ok, msg = model_download.verify("gen", require_hash=True)
        self.assertFalse(ok)
        self.assertIn("SHA256 不一致", msg)

    def test_verify_passes_with_matching_hash(self):
        digest = model_download._sha256_file(self.file)
        self._patch({"weights.bin": {"sha256": digest,
                                     "size": self.file.stat().st_size,
                                     "hash_source": "trusted_catalog"}})
        ok, msg = model_download.verify("gen", require_hash=True)
        self.assertTrue(ok, msg)

    def test_verify_rejects_local_download_hash_as_trusted(self):
        digest = model_download._sha256_file(self.file)
        self._patch({"weights.bin": {"sha256": digest,
                                     "size": self.file.stat().st_size,
                                     "hash_source": "download_observed"}})
        ok, msg = model_download.verify("gen", require_hash=True)
        self.assertFalse(ok, "本地计算哈希不得当作可信发布哈希")
        self.assertIn("可信发布清单", msg)

    def test_generation_model_target_rejects_path_traversal(self):
        with self.assertRaises(ValueError):
            model_download._safe_target(self.tmp, "../outside.bin")
        with self.assertRaises(ValueError):
            model_download._safe_target(self.tmp, "C:/outside.bin")

    def test_generation_model_target_rejects_symlink_component(self):
        root = self.tmp / "symlink-root"
        root.mkdir()
        outside = self.tmp / "outside"
        outside.mkdir()
        try:
            (root / "weights.bin").symlink_to(outside / "weights.bin")
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"当前 Windows 环境不允许创建测试符号链接：{exc}")
        with self.assertRaises(ValueError):
            model_download._safe_target(root, "weights.bin")

    def test_generation_model_remove_preserves_unrelated_files(self):
        root = self.tmp / "user-selected-model-folder"
        root.mkdir()
        weights = root / "weights.bin"
        weights.write_bytes(b"model")
        unrelated = root / "user-notes.txt"
        unrelated.write_text("keep", "utf-8")
        manifest = root / model_download.MANIFEST_NAME
        manifest.write_text('{"key":"gen","files":{}}', "utf-8")
        fake_model = SimpleNamespace(key="gen", label="测试模型",
                                     files=(("weights.bin", "https://example.invalid/model"),))
        with (patch.object(model_download, "get", return_value=fake_model),
              patch.object(model_download, "model_dir", return_value=root),
              patch.object(model_download, "_sync_flag")):
            ok, message = model_download.remove("gen")
        self.assertTrue(ok, message)
        self.assertFalse(weights.exists())
        self.assertFalse(manifest.exists())
        self.assertEqual(unrelated.read_text("utf-8"), "keep")
        self.assertTrue(root.is_dir())

    def test_download_restarts_when_server_ignores_range_request(self):
        root = self.tmp / "resume-model"
        root.mkdir()
        destination = root / "weights.bin"
        destination.with_name("weights.bin.part").write_bytes(b"old partial")
        fake_model = SimpleNamespace(key="gen", label="测试模型", components=("unit",),
                                     files=(("weights.bin", "https://example.invalid/model"),))

        class FullResponse(io.BytesIO):
            status = 200
            headers = {"Content-Length": "5"}

        opener = SimpleNamespace(open=lambda request, timeout: FullResponse(b"fresh"))
        with (patch.object(model_download, "get", return_value=fake_model),
              patch.object(model_download, "model_dir", return_value=root),
              patch.object(model_download, "_load_manifest", return_value={}),
              patch.object(model_download, "_OPENER", opener),
              patch.object(model_download, "_sync_flag")):
            ok, message = model_download.download("gen")
        self.assertTrue(ok, message)
        self.assertEqual(destination.read_bytes(), b"fresh")
        self.assertFalse(destination.with_name("weights.bin.part").exists())

    def test_inside_models_guard(self):
        self.assertFalse(_inside_models(Path("/etc/passwd")))
        self.assertFalse(_inside_models(self.tmp / "outside.bin"))
        self.assertTrue(_inside_models(model_download.MODELS_DIR / "any.bin"))

    def test_uninstall_rejects_path_outside_models(self):
        class FakeManager:
            def current(self, key):
                return "active_v1"

            def entry(self, key, version=None):
                return {"path": "/etc/passwd", "family": "x"}

        svc = ModelService(manager=FakeManager())
        res = svc.uninstall("inswapper", "old_v2")
        self.assertFalse(res["ok"])
        self.assertIn("Models 目录以外", res["message"])

    def test_uninstall_refuses_current_version(self):
        class FakeManager:
            def current(self, key):
                return "v2"

            def entry(self, key, version=None):
                return {"path": str(model_download.MODELS_DIR / "x.onnx")}

        svc = ModelService(manager=FakeManager())
        res = svc.uninstall("inswapper", "v2")
        self.assertFalse(res["ok"])
        self.assertIn("正在使用", res["message"])
        res2 = svc.uninstall("inswapper")
        self.assertFalse(res2["ok"])
        self.assertIn("必须显式指定版本", res2["message"])


class SubprocessAndStaticCheckTest(unittest.TestCase):
    def test_subprocess_uses_argument_list(self):
        proc = subprocess_win.run([sys.executable, "-c", "print('ok')"],
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("ok", proc.stdout)

    def test_static_check_has_no_errors(self):
        from tools.quality_gates import static_check

        payload = static_check.run()
        self.assertEqual(payload["errors"], 0,
                         [d for d in payload["details"] if d["errors"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
