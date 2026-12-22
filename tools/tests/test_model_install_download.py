"""构建期随包模型下载器续传测试；全程使用 fake response 和临时目录。"""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import model_install


class Response:
    def __init__(self, data: bytes, status: int = 200):
        self._stream = io.BytesIO(data)
        self.status = status
        self.headers = {"Content-Length": str(len(data))}
        self.closed = False

    def read(self, size=-1):
        return self._stream.read(size)

    def close(self):
        self.closed = True


class ModelInstallDownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hcsp_bundled_download_"))

    def test_ignored_range_restarts_partial_from_zero(self):
        dst = self.tmp / "model.onnx"
        part = dst.with_suffix(".onnx.part")
        part.write_bytes(b"old-partial")
        payload = b"complete-payload"
        response = Response(payload, status=200)
        requests = []

        def open_response(req, timeout=60):
            requests.append(req)
            return response

        with patch.object(model_install.net_ssl, "urlopen", side_effect=open_response):
            self.assertTrue(model_install.download("https://example.invalid/model", dst,
                                                   len(payload), "model"))
        self.assertIn("Range", requests[0].headers)
        self.assertEqual(dst.read_bytes(), payload)
        self.assertTrue(response.closed)

    def test_range_416_retries_clean_download(self):
        dst = self.tmp / "model.onnx"
        part = dst.with_suffix(".onnx.part")
        part.write_bytes(b"stale-partial-that-is-too-long")
        payload = b"fresh-model"
        response = Response(payload, status=200)
        requests = []

        def open_response(req, timeout=60):
            requests.append(req)
            if len(requests) == 1:
                raise urllib.error.HTTPError(req.full_url, 416, "range", {}, None)
            return response

        with patch.object(model_install.net_ssl, "urlopen", side_effect=open_response):
            self.assertTrue(model_install.download("https://example.invalid/model", dst,
                                                   len(payload), "model"))
        self.assertIn("Range", requests[0].headers)
        self.assertNotIn("Range", requests[1].headers)
        self.assertEqual(dst.read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
