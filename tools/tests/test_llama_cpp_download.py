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
        cm = MagicMock()
        cm.__enter__.return_value = response
        cm.__exit__.return_value = False
        return patch.object(net_ssl, "urlopen", return_value=cm)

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
        self.assertIn("超时", msg)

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
            llama_cpp_client.QWEN3_VL_2B_EXPECTED_SIZE = orig_size