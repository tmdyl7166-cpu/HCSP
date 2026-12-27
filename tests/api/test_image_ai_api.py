"""作图 AI API 连接与生成测试。"""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.pop("HCSP_HOME", None)
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import image_ai  # noqa: E402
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


def _patch_urlopen(response: _MockResponse):
    # probe_api uses urllib's opener directly; patch the correct seam so these
    # tests can never send the fake credentials to a real provider.
    return patch.object(image_ai, "_open_json", return_value=_result(response))


def _result(response: _MockResponse) -> dict:
    return {
        "status": response.status,
        "body": response._body.getvalue(),
        "error": f"HTTP {response.status}" if response.status >= 400 else "",
        "reason": "",
    }


def call_count_update(counter: dict[str, int]) -> int:
    counter["n"] += 1
    return counter["n"]


class ApiConfigTest(unittest.TestCase):
    def test_y1_vidu(self):
        item = image_ai.get_api("YL1API")
        self.assertIsNotNone(item)
        self.assertEqual(item.provider, "vidu")
        self.assertEqual(item.auth, "token")
        self.assertEqual(item.base_url, "https://api.vidu.com/ent/v2")

    def test_y2_gemini(self):
        item = image_ai.get_api("YL2API")
        self.assertIsNotNone(item)
        self.assertEqual(item.provider, "gemini")
        self.assertEqual(item.auth, "x-goog-api-key")

    def test_y3_gpt(self):
        item = image_ai.get_api("YL3API")
        self.assertIsNotNone(item)
        self.assertEqual(item.provider, "gpt")
        self.assertEqual(item.auth, "bearer")

    def test_y4_antdigital(self):
        item = image_ai.get_api("YL4API")
        self.assertIsNotNone(item)
        self.assertEqual(item.provider, "alibaba")
        self.assertEqual(item.base_url, "https://maas-api.antdigital.com/v1")
        self.assertIn("antdigital", item.base_url)

    def test_y5_alibaba_cloud(self):
        item = image_ai.get_api("YL5API")
        self.assertIsNotNone(item)
        self.assertEqual(item.provider, "alibaba_cloud")
        self.assertEqual(item.base_url, "https://dashscope.aliyuncs.com/api/v1")
        self.assertIn("aliyuncs", item.base_url)

    def test_custom_provider_registered(self):
        item = image_ai.get_api("YLCUSTOM")
        self.assertIsNotNone(item)
        self.assertEqual(item.provider, "openai_custom")
        self.assertEqual(item.auth, "bearer")
        self.assertEqual(item.key_setting, "image_ai_custom_api_key")
        self.assertIn("openai_custom", image_ai.OPENAI_COMPATIBLE_PROVIDERS)

    def test_normalize_base_url(self):
        self.assertEqual(image_ai.normalize_base_url("https://api.x.com/v1/"),
                         "https://api.x.com/v1")
        self.assertEqual(image_ai.normalize_base_url("https://api.x.com/v1/v1"),
                         "https://api.x.com/v1")
        self.assertEqual(image_ai.normalize_base_url("https://api.x.com/v1/v1/"),
                         "https://api.x.com/v1")
        # 非相邻重复段保留
        self.assertEqual(image_ai.normalize_base_url("https://api.x.com/v1/models/v1"),
                         "https://api.x.com/v1/models/v1")
        # 完整端点不被改写路径语义
        self.assertEqual(image_ai.normalize_base_url("https://api.x.com/images/generations"),
                         "https://api.x.com/images/generations")
        self.assertEqual(image_ai.normalize_base_url(""), "")

    def test_validate_base_url_normalizes(self):
        self.assertEqual(image_ai.validate_base_url("https://api.x.com/v1/v1/"), "")

    def test_custom_probe_ok(self):
        body = json.dumps({"data": [{"id": "custom-model"}]}).encode("utf-8")
        with _patch_urlopen(_MockResponse(body, status=200)):
            res = image_ai.probe_api("YLCUSTOM", "sk-custom",
                                     base_url="https://api.example.com/v1", model="m-model")
        self.assertTrue(res["ok"], res["message"])
        self.assertEqual(res["kind"], "ok")

    def test_custom_probe_dns_network(self):
        with patch.object(image_ai, "_open_json", return_value={
                "status": 0, "body": b"", "error": "DNS 解析失败：getaddrinfo failed",
                "reason": "dns"}):
            res = image_ai.probe_api("YLCUSTOM", "sk-custom",
                                     base_url="https://api.example.com/v1")
        self.assertFalse(res["ok"])
        self.assertEqual(res["kind"], "network")
        self.assertIn("DNS", res["message"])

    def test_custom_generate_gpt_compatible(self):
        body = json.dumps({
            "data": [{"b64_json": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="}]
        }).encode("utf-8")
        with _patch_urlopen(_MockResponse(body, status=200)):
            ok, msg = image_ai._generate_gpt(
                "https://api.example.com/v1",
                image_ai.get_api("YLCUSTOM"),
                "m-model", "A cat", "/tmp/test_output_custom", "sk-custom", 120.0)
        self.assertTrue(ok, msg)
        self.assertTrue(msg.endswith(".png"))

    def test_y4_not_y5(self):
        y4 = image_ai.get_api("YL4API")
        y5 = image_ai.get_api("YL5API")
        self.assertNotEqual(y4.base_url, y5.base_url)
        self.assertNotEqual(y4.provider, y5.provider)
        self.assertNotEqual(y4.key_setting, y5.key_setting)

    def test_key_match_hint_includes_all(self):
        hint = image_ai.KEY_MATCH_HINT
        self.assertIn("YL1API", hint)
        self.assertIn("YL2API", hint)
        self.assertIn("YL3API", hint)
        self.assertIn("YL4API", hint)
        self.assertIn("YL5API", hint)

    def test_clean_api_key(self):
        dirty = "\u200bsk-abc123\u3000\u200d"
        clean = image_ai.clean_api_key(dirty)
        self.assertEqual(clean, "sk-abc123")

    def test_api_key_problem_non_ascii(self):
        problem = image_ai.api_key_problem("sk-中文密钥")
        self.assertNotEqual(problem, "")
        self.assertIn("中文", problem)

    def test_api_key_problem_valid(self):
        problem = image_ai.api_key_problem("sk-abc123def456")
        self.assertEqual(problem, "")

    def test_validate_base_url(self):
        self.assertEqual(image_ai.validate_base_url(""), "接口地址不能为空")
        self.assertEqual(image_ai.validate_base_url("ftp://example.com"),
                         "接口地址必须以 http:// 或 https:// 开头")
        self.assertEqual(image_ai.validate_base_url("http://example.com"),
                         "非本机接口地址必须使用 HTTPS，否则 API 密钥会明文传输")
        self.assertEqual(image_ai.validate_base_url("https://api.example.com"), "")

    def test_empty_key(self):
        res = image_ai.probe_api("YL3API", "")
        self.assertFalse(res["ok"])
        self.assertIn("密钥", res["message"])

    def test_valid_key_200(self):
        body = json.dumps({"data": [{"id": "gpt-4o"}]}).encode("utf-8")
        with _patch_urlopen(_MockResponse(body, status=200,
                                          headers={"Content-Type": "application/json"})):
            res = image_ai.probe_api("YL3API", "sk-valid-key")
        self.assertTrue(res["ok"])
        self.assertEqual(res["kind"], "ok")

    def test_401_invalid_key(self):
        with _patch_urlopen(_MockResponse(b'{"error":{"message":"Invalid API Key"}}',
                                          status=401)):
            res = image_ai.probe_api("YL3API", "sk-bad-key")
        self.assertFalse(res["ok"])
        self.assertEqual(res["kind"], "invalid_key")
        self.assertIn("401", res["message"])

    def test_403_forbidden(self):
        with _patch_urlopen(_MockResponse(b'{"error":{"message":"Insufficient quota"}}',
                                          status=403)):
            res = image_ai.probe_api("YL3API", "sk-key")
        self.assertFalse(res["ok"])
        self.assertEqual(res["kind"], "invalid_key")
        self.assertIn("403", res["message"])

    def test_404_endpoint_not_found(self):
        with _patch_urlopen(_MockResponse(b"Not Found", status=404)):
            res = image_ai.probe_api("YL3API", "sk-key")
        self.assertFalse(res["ok"])
        self.assertEqual(res["kind"], "endpoint")
        self.assertIn("404", res["message"])

    def test_429_rate_limit(self):
        with _patch_urlopen(_MockResponse(b'{"error":{"message":"Rate limit"}}',
                                          status=429)):
            res = image_ai.probe_api("YL3API", "sk-key")
        self.assertFalse(res["ok"])
        self.assertEqual(res["kind"], "server")
        self.assertIn("429", res["message"])

    def test_500_server_error(self):
        with _patch_urlopen(_MockResponse(b"Internal Error", status=500)):
            res = image_ai.probe_api("YL3API", "sk-key")
        self.assertFalse(res["ok"])
        self.assertEqual(res["kind"], "server")
        self.assertIn("500", res["message"])

    def test_network_unreachable(self):
        import socket
        def raise_oserror(*a, **k):
            raise OSError("Network is unreachable")
        with patch.object(image_ai, "_open_json", return_value={
                "status": 0, "body": b"", "error": "Network is unreachable",
                "reason": "Network is unreachable"}):
            res = image_ai.probe_api("YL3API", "sk-key")
        self.assertFalse(res["ok"])
        self.assertEqual(res["kind"], "network")

    def test_timeout(self):
        def raise_timeout(*a, **k):
            raise TimeoutError("timed out")
        with patch.object(image_ai, "_open_json", return_value={
                "status": 0, "body": b"", "error": "timed out", "reason": "timeout"}):
            res = image_ai.probe_api("YL3API", "sk-key")
        self.assertFalse(res["ok"])
        self.assertEqual(res["kind"], "network")

    def test_generate_gpt_success_b64(self):
        body = json.dumps({
            "data": [{"b64_json": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="}]
        }).encode("utf-8")
        with _patch_urlopen(_MockResponse(body, status=200,
                                          headers={"Content-Type": "application/json"})):
            ok, msg = image_ai._generate_gpt(
                "https://api.openai.com/v1",
                image_ai.get_api("YL3API"),
                "gpt-image-1", "A cat", "/tmp/test_output", "sk-key", 120.0)
        self.assertTrue(ok, msg)
        self.assertTrue(msg.endswith(".png"))

    def test_generate_gpt_success_url(self):
        body = json.dumps({
            "data": [{"url": "https://example.com/image.png"}]
        }).encode("utf-8")
        img_data = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
        with (patch.object(image_ai, "_open_json",
                           return_value={"status": 200, "body": body,
                                         "error": "", "reason": ""}),
              patch.object(image_ai, "_download_bytes", return_value=img_data)):
            ok, msg = image_ai._generate_gpt(
                "https://api.openai.com/v1",
                image_ai.get_api("YL3API"),
                "gpt-image-1", "A cat", "/tmp/test_output", "sk-key", 120.0)
        self.assertTrue(ok, msg)
        self.assertTrue(msg.endswith(".png"))

    def test_generate_gpt_401(self):
        with _patch_urlopen(_MockResponse(b'{"error":{"message":"Invalid key"}}',
                                          status=401)):
            ok, msg = image_ai._generate_gpt(
                "https://api.openai.com/v1",
                image_ai.get_api("YL3API"),
                "gpt-image-1", "A cat", "/tmp/test_output", "sk-bad", 120.0)
        self.assertFalse(ok)
        self.assertIn("401", msg)

    def test_generate_alibaba_cloud_success(self):
        create_body = json.dumps({
            "output": {"task_id": "task-123", "task_status": "PENDING"}
        }).encode("utf-8")
        poll_body = json.dumps({
            "output": {"task_id": "task-123", "task_status": "SUCCEEDED",
                       "results": [{"url": "https://example.com/result.png"}]}
        }).encode("utf-8")
        img_data = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"

        call_count = {"n": 0}

        def urlopen_side_effect(req, *a, **k):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return _MockResponse(create_body, status=200,
                                     headers={"Content-Type": "application/json"})
            return _MockResponse(poll_body, status=200,
                                 headers={"Content-Type": "application/json"})

        def download_side_effect(url, timeout=60.0):
            return img_data

        with patch.object(image_ai, "_open_json", side_effect=lambda *a, **k: {
                "status": 200, "body": create_body if call_count_update(call_count) == 1
                else poll_body, "error": "", "reason": ""}):
            with patch.object(image_ai, "_download_bytes", side_effect=download_side_effect):
                ok, msg = image_ai._generate_alibaba_cloud(
                    "https://dashscope.aliyuncs.com/api/v1",
                    image_ai.get_api("YL5API"),
                    "qwen-image", "A cat", "/tmp/test_output", "sk-key", 120.0)
        self.assertTrue(ok, msg)
        self.assertTrue(msg.endswith(".png"))

    def test_generate_alibaba_cloud_401(self):
        with _patch_urlopen(_MockResponse(b'{"error":{"message":"Invalid key"}}',
                                          status=401)):
            ok, msg = image_ai._generate_alibaba_cloud(
                "https://dashscope.aliyuncs.com/api/v1",
                image_ai.get_api("YL5API"),
                "qwen-image", "A cat", "/tmp/test_output", "sk-bad", 120.0)
        self.assertFalse(ok)
        self.assertIn("401", msg)

    def test_generate_alibaba_cloud_task_failed(self):
        create_body = json.dumps({
            "output": {"task_id": "task-123", "task_status": "PENDING"}
        }).encode("utf-8")
        poll_body = json.dumps({
            "output": {"task_id": "task-123", "task_status": "FAILED"}
        }).encode("utf-8")

        call_count = {"n": 0}

        def urlopen_side_effect(req, *a, **k):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return _MockResponse(create_body, status=200,
                                     headers={"Content-Type": "application/json"})
            return _MockResponse(poll_body, status=200,
                                 headers={"Content-Type": "application/json"})

        with patch.object(image_ai, "_open_json", side_effect=lambda *a, **k: {
                "status": 200, "body": create_body if call_count_update(call_count) == 1
                else poll_body, "error": "", "reason": ""}):
            ok, msg = image_ai._generate_alibaba_cloud(
                "https://dashscope.aliyuncs.com/api/v1",
                image_ai.get_api("YL5API"),
                "qwen-image", "A cat", "/tmp/test_output", "sk-key", 120.0)
        self.assertFalse(ok)
        self.assertIn("FAILED", msg)
