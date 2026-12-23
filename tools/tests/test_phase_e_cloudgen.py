# -*- coding: utf-8 -*-
"""Phase E 自动化测试：云端生成托管链路（提交 / 轮询 / 临时故障重试 / 下载 / 超时 / 失败状态）
与生成式能力边界（本地推理未接入时必须如实不可用）。

全部 mock ``image_ai._open_json`` 与 ``_download_bytes``，不访问外网、不消耗额度；
Settings/Logs 写入临时 HCSP_HOME 沙箱。
运行：.venv\\Scripts\\python.exe -m tools.tests.test_phase_e_cloudgen
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SANDBOX = tempfile.mkdtemp(prefix="hcsp_phase_e_")
os.environ["HCSP_HOME"] = _SANDBOX
os.environ["QT_QPA_PLATFORM"] = "offscreen"
for _k in list(os.environ):
    if _k.startswith("HCSP_API_KEY_"):
        os.environ.pop(_k, None)

from app.core import api_usage, image_ai  # noqa: E402
from app.ai import generative  # noqa: E402


def _resp(status: int, body: dict) -> dict:
    return {"status": status, "body": json.dumps(body, ensure_ascii=False).encode("utf-8"),
            "error": "", "reason": ""}


class CloudVideoFlowTests(unittest.TestCase):
    def setUp(self):
        api_usage.reset()
        self.out = os.path.join(_SANDBOX, "out")
        os.makedirs(self.out, exist_ok=True)
        self.item = image_ai.get_api("YL1API")
        self.base = "https://api.vidu.com/ent/v2"

    def _run(self, responses, download=b"fake-mp4-bytes", timeout=60.0, download_error=None):
        calls = []

        def fake_open(url, method="GET", headers=None, payload=None, timeout=30.0):
            calls.append((method, url))
            if not responses:
                return _resp(200, {"state": "processing", "creations": []})
            nxt = responses.pop(0)
            return nxt if isinstance(nxt, dict) else _resp(*nxt)

        dl = mock.Mock(return_value=download)
        if download_error:
            dl.side_effect = download_error
        with mock.patch.object(image_ai, "_open_json", side_effect=fake_open), \
                mock.patch.object(image_ai, "_download_bytes", dl), \
                mock.patch.object(image_ai.time, "sleep", return_value=None):
            ok, detail = image_ai._generate_vidu(self.base, self.item, "viduq1", "一只猫跑过",
                                                 "", self.out, "sk-test-1234567890abcdef", timeout)
        return ok, detail, calls, dl

    def test_01_submit_poll_download_success(self):
        ok, detail, calls, dl = self._run([
            (200, {"task_id": "task-001"}),
            (200, {"state": "processing", "creations": []}),
            (200, {"state": "success", "creations": [{"url": "https://cdn.example.com/v.mp4"}]}),
        ])
        self.assertTrue(ok, detail)
        self.assertTrue(Path(detail).is_file())
        self.assertEqual(Path(detail).suffix, ".mp4")
        self.assertEqual(Path(detail).read_bytes(), b"fake-mp4-bytes")
        self.assertEqual(calls[0], ("POST", f"{self.base}/text2video"))
        self.assertEqual(calls[1][0], "GET")
        self.assertIn("/tasks/task-001/creations", calls[1][1])
        self.assertEqual(len(calls), 3)
        dl.assert_called_once()

    def test_02_transient_poll_errors_retried_then_success(self):
        ok, detail, calls, _dl = self._run([
            (200, {"task_id": "task-002"}),
            (0, {"error": "connection reset"}),
            (502, {"error": "bad gateway"}),
            (429, {"error": "rate limited"}),
            (200, {"state": "success", "creations": [{"url": "https://cdn.example.com/ok.mp4"}]}),
        ])
        self.assertTrue(ok, detail)
        self.assertEqual(len(calls), 5)

    def test_03_persistent_poll_error_fails_after_three_retries(self):
        ok, detail, calls, _dl = self._run(
            [(200, {"task_id": "task-003"})] + [(500, {"error": "upstream down"})] * 5)
        self.assertFalse(ok)
        self.assertIn("已重试 3 次", detail)
        self.assertEqual(len(calls), 5)  # 1 次提交 + 4 次轮询（第 4 次超过重试上限即失败）

    def test_04_task_failed_state(self):
        ok, detail, _calls, _dl = self._run([
            (200, {"task_id": "task-004"}),
            (200, {"state": "failed", "creations": []}),
        ])
        self.assertFalse(ok)
        self.assertIn("任务失败", detail)

    def test_05_timeout(self):
        tick = {"t": 1000.0}

        def fake_time():
            tick["t"] += 40.0
            return tick["t"]

        with mock.patch.object(image_ai, "_open_json",
                               return_value=_resp(200, {"task_id": "task-005"})), \
                mock.patch.object(image_ai.time, "sleep", return_value=None), \
                mock.patch.object(image_ai.time, "time", side_effect=fake_time):
            ok, detail = image_ai._generate_vidu(self.base, self.item, "viduq1", "prompt",
                                                 "", self.out, "sk-test-1234567890abcdef", 30.0)
        self.assertFalse(ok)
        self.assertIn("超时", detail)

    def test_06_submit_auth_error_and_download_error(self):
        ok, detail, _c, _dl = self._run([(401, {"error": "unauthorized"})])
        self.assertFalse(ok)
        self.assertIn("密钥无效", detail)
        ok2, detail2, _c2, _dl2 = self._run([
            (200, {"task_id": "task-006"}),
            (200, {"state": "success", "creations": [{"url": "https://cdn.example.com/x.mp4"}]}),
        ], download_error=RuntimeError("network down"))
        self.assertFalse(ok2)
        self.assertIn("下载失败", detail2)

    def test_07_generate_api_records_usage_for_video(self):
        with mock.patch.object(image_ai, "_generate_api_impl",
                               return_value=(False, "YL1API 密钥无效或没有权限（HTTP 401）")):
            ok, msg = image_ai.generate_api("YL1API", "p", self.out)
        self.assertFalse(ok)
        row = api_usage.provider_usage("YL1API")
        self.assertEqual((row["requests"], row["failed"], row["tasks"]), (1, 1, 0))


class GenerativeBoundaryTests(unittest.TestCase):
    def test_10_local_generative_never_fakes_available(self):
        info = generative.status("image_generation")
        self.assertFalse(info["available"])
        ids = {s["id"]: s for s in info["services"]}
        self.assertIn("local_generative", ids)
        self.assertFalse(ids["local_generative"]["available"])
        self.assertIn("未接入", ids["local_generative"]["reason"])
        self.assertFalse(ids["cloud_api"]["available"])

    def test_11_generate_without_service_returns_explicit_failure(self):
        res = generative.generate(generative.GenerativeRequest(
            capability="video_generation", prompt="一只猫", out_dir=os.path.join(_SANDBOX, "g")))
        self.assertFalse(res.ok)
        self.assertFalse(res.available)
        self.assertTrue(res.message)
        self.assertNotIn("swap", json.dumps(res.as_dict(), ensure_ascii=False))

    def test_12_unknown_capability(self):
        res = generative.generate(generative.GenerativeRequest(capability="swap_faces"))
        self.assertFalse(res.ok)
        self.assertIn("未知", res.message)

    def test_13_describe_lists_both_capabilities_unavailable(self):
        rows = generative.describe()
        self.assertEqual({r["capability"] for r in rows},
                         {"image_generation", "video_generation"})
        self.assertTrue(all(r["available"] is False for r in rows))


if __name__ == "__main__":
    unittest.main(verbosity=2)