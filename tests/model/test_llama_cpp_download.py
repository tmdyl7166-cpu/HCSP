"""Qwen3-VL-2B 模型下载与校验测试。"""
from __future__ import annotations

import hashlib
import io
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.pop("HCSP_HOME", None)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.modules["llama_cpp"] = MagicMock()

from app.ai import llama_cpp_client  # noqa: E402
from app.core import net_ssl  # noqa: E402


class _MockResponse:
    def __init__(self, body: bytes, status: int = 200,
                 headers: dict | None = None, raise_on_read: Exception | None = None):
        self._body = io.BytesIO(body)
        self.status = status
        self.headers = headers or {}
        self._raise = raise_on_read

    def read(self, n: int = -1) -> bytes:
        if self._raise:
            raise self._raise
        return self._body.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _make_gguf_file(size: int) -> bytes:
    return b"GGUF" + b"\x00" * (size - 4)


def _make_html_error() -> bytes:
    return b"<html><body><h1>404 Not Found</h1></body></html>"


def _sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class PullModelTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(f"/tmp/hcsp_test_{id(self)}")
        self.tmpdir.mkdir(parents=True, exist_ok=True)
        self.model_dir = self.tmpdir / "Models" / "llama"
        self.model_dir.mkdir(parents=True, exist_ok=True)
        self._orig_dir = llama_cpp_client.LLAMA_MODELS_DIR
        llama_cpp_client.LLAMA_MODELS_DIR = self.model_dir
        llama_cpp_client.QWEN3_VL_2B_PATH = self.model_dir / llama_cpp_client.QWEN3_VL_2B_FILENAME
        self._cancel_event = threading.Event()

    def tearDown(self):
        llama_cpp_client.LLAMA_MODELS_DIR = self._orig_dir
        llama_cpp_client.QWEN3_VL_2B_PATH = self._orig_dir / llama_cpp_client.QWEN3_VL_2B_FILENAME
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _patch_urlopen(self, response: _MockResponse):
        return patch.object(net_ssl, "urlopen", return_value=response)

    def test_normal_download(self):
        gguf_data = _make_gguf_file(1000)
        expected_sha = _sha256_of(gguf_data)
        orig_sha = llama_cpp_client.QWEN3_VL_2B_SHA256
        llama_cpp_client.QWEN3_VL_2B_SHA256 = expected_sha
        orig_size = llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE
        llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = len(gguf_data)
        try:
            resp = _MockResponse(gguf_data, status=200,
                                 headers={"Content-Length": str(len(gguf_data))})
            with self._patch_urlopen(resp):
                ok, msg = llama_cpp_client.pull_model(
                    "qwen3-vl-2b", progress=lambda *a: None,
                    cancel=self._cancel_event.is_set)
            self.assertTrue(ok, msg)
            dst = self.model_dir / llama_cpp_client.QWEN3_VL_2B_FILENAME
            self.assertTrue(dst.is_file())
            actual = llama_cpp_client._compute_sha256(dst)
            self.assertEqual(actual.lower(), expected_sha.lower())
        finally:
            llama_cpp_client.QWEN3_VL_2B_SHA256 = orig_sha
            llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = orig_size

    def test_download_interrupt(self):
        gguf_data = _make_gguf_file(1000)
        expected_sha = _sha256_of(gguf_data)
        orig_sha = llama_cpp_client.QWEN3_VL_2B_SHA256
        llama_cpp_client.QWEN3_VL_2B_SHA256 = expected_sha
        orig_size = llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE
        llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = len(gguf_data)
        try:
            half = gguf_data[:500]
            resp = _MockResponse(half, status=200,
                                 headers={"Content-Length": str(len(gguf_data))})
            with self._patch_urlopen(resp):
                ok, msg = llama_cpp_client.pull_model(
                    "qwen3-vl-2b", progress=lambda *a: None,
                    cancel=self._cancel_event.is_set)
            self.assertFalse(ok, msg)
            self.assertFalse((self.model_dir / llama_cpp_client.QWEN3_VL_2B_FILENAME).is_file())
        finally:
            llama_cpp_client.QWEN3_VL_2B_SHA256 = orig_sha
            llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = orig_size

    def test_server_ignores_range(self):
        gguf_data = _make_gguf_file(1000)
        expected_sha = _sha256_of(gguf_data)
        orig_sha = llama_cpp_client.QWEN3_VL_2B_SHA256
        llama_cpp_client.QWEN3_VL_2B_SHA256 = expected_sha
        orig_size = llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE
        llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = len(gguf_data)
        try:
            part = self.model_dir / (llama_cpp_client.QWEN3_VL_2B_FILENAME + ".part")
            part.write_bytes(b"old partial data")
            resp = _MockResponse(gguf_data, status=200,
                                 headers={"Content-Length": str(len(gguf_data))})
            with self._patch_urlopen(resp):
                ok, msg = llama_cpp_client.pull_model(
                    "qwen3-vl-2b", progress=lambda *a: None,
                    cancel=self._cancel_event.is_set)
            self.assertTrue(ok, msg)
            dst = self.model_dir / llama_cpp_client.QWEN3_VL_2B_FILENAME
            self.assertTrue(dst.is_file())
            actual = llama_cpp_client._compute_sha256(dst)
            self.assertEqual(actual.lower(), expected_sha.lower())
            self.assertFalse(part.exists())
        finally:
            llama_cpp_client.QWEN3_VL_2B_SHA256 = orig_sha

    def test_resume_206_matching_range_appends(self):
        """206 且 Content-Range 起始与本地 part 一致：允许追加续传。"""
        gguf_data = _make_gguf_file(1000)
        expected_sha = _sha256_of(gguf_data)
        orig_sha = llama_cpp_client.QWEN3_VL_2B_SHA256
        llama_cpp_client.QWEN3_VL_2B_SHA256 = expected_sha
        orig_size = llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE
        llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = len(gguf_data)
        try:
            part = self.model_dir / (llama_cpp_client.QWEN3_VL_2B_FILENAME + ".part")
            part.write_bytes(gguf_data[:500])
            resp = _MockResponse(
                gguf_data[500:], status=206,
                headers={"Content-Length": "500",
                         "Content-Range": "bytes 500-999/1000"})
            with self._patch_urlopen(resp):
                ok, msg = llama_cpp_client.pull_model(
                    "qwen3-vl-2b", progress=lambda *a: None,
                    cancel=self._cancel_event.is_set)
            self.assertTrue(ok, msg)
            dst = self.model_dir / llama_cpp_client.QWEN3_VL_2B_FILENAME
            self.assertTrue(dst.is_file())
            self.assertEqual(_sha256_of(dst.read_bytes()), expected_sha)
            self.assertFalse(part.exists())
        finally:
            llama_cpp_client.QWEN3_VL_2B_SHA256 = orig_sha
            llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = orig_size

    def test_resume_206_mismatch_restarts_from_zero(self):
        """206 但 Content-Range 起始与本地 part 不一致：丢弃 part 从头下载，不追加。"""
        gguf_data = _make_gguf_file(1000)
        expected_sha = _sha256_of(gguf_data)
        orig_sha = llama_cpp_client.QWEN3_VL_2B_SHA256
        llama_cpp_client.QWEN3_VL_2B_SHA256 = expected_sha
        orig_size = llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE
        llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = len(gguf_data)
        try:
            part = self.model_dir / (llama_cpp_client.QWEN3_VL_2B_FILENAME + ".part")
            part.write_bytes(b"old partial data")
            # 服务端声明从 0 开始，但本地 part 非空：起始不匹配，必须重下。
            resp = _MockResponse(
                gguf_data, status=206,
                headers={"Content-Length": "1000",
                         "Content-Range": "bytes 0-999/1000"})
            with self._patch_urlopen(resp):
                ok, msg = llama_cpp_client.pull_model(
                    "qwen3-vl-2b", progress=lambda *a: None,
                    cancel=self._cancel_event.is_set)
            self.assertTrue(ok, msg)
            dst = self.model_dir / llama_cpp_client.QWEN3_VL_2B_FILENAME
            self.assertTrue(dst.is_file())
            self.assertEqual(_sha256_of(dst.read_bytes()), expected_sha)
        finally:
            llama_cpp_client.QWEN3_VL_2B_SHA256 = orig_sha
            llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = orig_size

    def test_http_404(self):
        from urllib.error import HTTPError
        def raise_http(*a, **k):
            raise HTTPError("http://example.com", 404, "Not Found", {}, None)
        with patch.object(net_ssl, "urlopen", side_effect=raise_http):
            ok, msg = llama_cpp_client.pull_model(
                "qwen3-vl-2b", progress=lambda *a: None,
                cancel=self._cancel_event.is_set)
        self.assertFalse(ok)
        self.assertIn("404", msg)

    def test_network_timeout(self):
        def raise_timeout(*a, **k):
            raise TimeoutError("timed out")
        with patch.object(net_ssl, "urlopen", side_effect=raise_timeout):
            ok, msg = llama_cpp_client.pull_model(
                "qwen3-vl-2b", progress=lambda *a: None,
                cancel=self._cancel_event.is_set)
        self.assertFalse(ok)
        self.assertTrue("超时" in msg or "timed out" in msg or "网络" in msg)

    def test_sha256_mismatch(self):
        gguf_data = _make_gguf_file(1000)
        orig_sha = llama_cpp_client.QWEN3_VL_2B_SHA256
        llama_cpp_client.QWEN3_VL_2B_SHA256 = "0" * 64
        orig_size = llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE
        llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = len(gguf_data)
        try:
            resp = _MockResponse(gguf_data, status=200,
                                 headers={"Content-Length": str(len(gguf_data))})
            with self._patch_urlopen(resp):
                ok, msg = llama_cpp_client.pull_model(
                    "qwen3-vl-2b", progress=lambda *a: None,
                    cancel=self._cancel_event.is_set)
            self.assertFalse(ok)
            self.assertIn("SHA256", msg)
            self.assertFalse((self.model_dir / llama_cpp_client.QWEN3_VL_2B_FILENAME).is_file())
        finally:
            llama_cpp_client.QWEN3_VL_2B_SHA256 = orig_sha

    def test_html_error_page(self):
        html = _make_html_error()
        orig_sha = llama_cpp_client.QWEN3_VL_2B_SHA256
        llama_cpp_client.QWEN3_VL_2B_SHA256 = "dummy"
        orig_size = llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE
        llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = len(html)
        try:
            resp = _MockResponse(html, status=200,
                                 headers={"Content-Length": str(len(html)),
                                          "Content-Type": "text/html"})
            with self._patch_urlopen(resp):
                ok, msg = llama_cpp_client.pull_model(
                    "qwen3-vl-2b", progress=lambda *a: None,
                    cancel=self._cancel_event.is_set)
            self.assertFalse(ok)
            self.assertTrue("GGUF" in msg or "文件头" in msg or "不合法" in msg)
            self.assertFalse((self.model_dir / llama_cpp_client.QWEN3_VL_2B_FILENAME).is_file())
        finally:
            llama_cpp_client.QWEN3_VL_2B_SHA256 = orig_sha
            llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = orig_size

    def test_bad_gguf_header(self):
        bad_data = b"\x00\x00\x00\x00" + b"\x00" * 996
        orig_sha = llama_cpp_client.QWEN3_VL_2B_SHA256
        llama_cpp_client.QWEN3_VL_2B_SHA256 = _sha256_of(bad_data)
        orig_size = llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE
        llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = len(bad_data)
        try:
            resp = _MockResponse(bad_data, status=200,
                                 headers={"Content-Length": str(len(bad_data))})
            with self._patch_urlopen(resp):
                ok, msg = llama_cpp_client.pull_model(
                    "qwen3-vl-2b", progress=lambda *a: None,
                    cancel=self._cancel_event.is_set)
            self.assertFalse(ok)
            self.assertTrue("GGUF" in msg or "文件头" in msg or "不合法" in msg)
        finally:
            llama_cpp_client.QWEN3_VL_2B_SHA256 = orig_sha
            llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = orig_size

    def test_existing_valid_model(self):
        gguf_data = _make_gguf_file(1000)
        expected_sha = _sha256_of(gguf_data)
        orig_sha = llama_cpp_client.QWEN3_VL_2B_SHA256
        llama_cpp_client.QWEN3_VL_2B_SHA256 = expected_sha
        orig_size = llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE
        llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = len(gguf_data)
        try:
            dst = self.model_dir / llama_cpp_client.QWEN3_VL_2B_FILENAME
            dst.write_bytes(gguf_data)
            called = {"urlopen": False}
            original_urlopen = net_ssl.urlopen
            def counting_urlopen(*a, **k):
                called["urlopen"] = True
                return original_urlopen(*a, **k)
            with patch.object(net_ssl, "urlopen", side_effect=counting_urlopen):
                ok, msg = llama_cpp_client.pull_model(
                    "qwen3-vl-2b", progress=lambda *a: None,
                    cancel=self._cancel_event.is_set)
            self.assertTrue(ok, msg)
            self.assertFalse(called["urlopen"], "不应重复下载已存在的有效模型")
        finally:
            llama_cpp_client.QWEN3_VL_2B_SHA256 = orig_sha
            llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = orig_size

    def test_cancel_download(self):
        gguf_data = _make_gguf_file(10000)
        orig_sha = llama_cpp_client.QWEN3_VL_2B_SHA256
        llama_cpp_client.QWEN3_VL_2B_SHA256 = _sha256_of(gguf_data)
        orig_size = llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE
        llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = len(gguf_data)
        try:
            self._cancel_event.set()
            resp = _MockResponse(gguf_data, status=200,
                                 headers={"Content-Length": str(len(gguf_data))})
            with self._patch_urlopen(resp):
                ok, msg = llama_cpp_client.pull_model(
                    "qwen3-vl-2b", progress=lambda *a: None,
                    cancel=self._cancel_event.is_set)
            self.assertFalse(ok)
            self.assertIn("取消", msg)
        finally:
            llama_cpp_client.QWEN3_VL_2B_SHA256 = orig_sha
            llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = orig_size

class VerifyTest(unittest.TestCase):
    """_verify_downloaded_file 的各种场景测试。"""

    def test_valid_gguf(self):
        data = b"GGUF" + b"\x00" * 100
        path = Path(f"/tmp/hcsp_verify_{id(self)}.gguf")
        path.write_bytes(data)
        try:
            sha = hashlib.sha256(data).hexdigest()
            ok, msg = llama_cpp_client._verify_downloaded_file(path, len(data), sha)
            self.assertTrue(ok, msg)
        finally:
            path.unlink(missing_ok=True)

    def test_missing_file(self):
        ok, msg = llama_cpp_client._verify_downloaded_file(
            Path("/tmp/nonexistent_file_xyz.gguf"), 100, "abc")
        self.assertFalse(ok)
        self.assertIn("不存在", msg)

    def test_bad_gguf_header(self):
        path = Path(f"/tmp/hcsp_badgguf_{id(self)}.gguf")
        path.write_bytes(b"\x00\x00\x00\x00" + b"\x00" * 100)
        try:
            ok, msg = llama_cpp_client._verify_downloaded_file(
                path, 104, _sha256_of(b"\x00\x00\x00\x00" + b"\x00" * 100))
            self.assertFalse(ok)
            self.assertIn("GGUF", msg)
        finally:
            path.unlink(missing_ok=True)

    def test_sha256_mismatch(self):
        path = Path(f"/tmp/hcsp_badsha_{id(self)}.gguf")
        path.write_bytes(b"GGUF" + b"\x00" * 100)
        try:
            ok, msg = llama_cpp_client._verify_downloaded_file(
                path, 104, "wrongsha")
            self.assertFalse(ok)
            self.assertIn("SHA256", msg)
        finally:
            path.unlink(missing_ok=True)


class LlamaCppAvailabilityTest(unittest.TestCase):
    """llama-cpp-python 可用性检测测试。"""

    def test_available_when_model_missing(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory(prefix="hcsp_llama_missing_") as directory:
            missing = Path(directory) / "missing.gguf"
            with patch.object(llama_cpp_client, "QWEN3_VL_2B_PATH", missing):
                ok, msg = llama_cpp_client.available()
            self.assertFalse(ok)
            self.assertIn("未安装", msg)

    def test_is_local_service_ready_no_file(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory(prefix="hcsp_llama_missing_") as directory:
            missing = Path(directory) / "missing.gguf"
            with patch.object(llama_cpp_client, "QWEN3_VL_2B_PATH", missing):
                self.assertFalse(llama_cpp_client.is_local_service_ready())

    def test_is_local_service_ready_bad_sha(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory(prefix="hcsp_llama_badsha_") as directory:
            dst = Path(directory) / "Qwen3VL-2B-Instruct-Q4_K_M.gguf"
            dst.write_bytes(b"GGUF" + b"\x00" * 100)
            with patch.object(llama_cpp_client, "QWEN3_VL_2B_PATH", dst):
                self.assertFalse(llama_cpp_client.is_local_service_ready())


if __name__ == "__main__":
    unittest.main(verbosity=2)
