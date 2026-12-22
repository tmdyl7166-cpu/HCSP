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
    return patch.object(net_ssl, "urlopen", return_value=response)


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