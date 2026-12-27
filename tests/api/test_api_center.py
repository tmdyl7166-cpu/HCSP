# -*- coding: utf-8 -*-
"""Phase D 自动化测试：API 配置中心 / 统一用量统计 / 云端 LLM 适配 / 五级测试 / 引擎注册元数据。

全部基于进程内真实 HTTP 回环服务（ThreadingHTTPServer + 127.0.0.1），不访问外网、不消耗真实额度；
测试 Settings / Logs 写入临时 HCSP_HOME 沙箱，不触碰用户真实数据。
运行：.venv\\Scripts\\python.exe -m tools.tests.test_api_center
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

_SANDBOX = tempfile.mkdtemp(prefix="hcsp_api_center_")
os.environ["HCSP_HOME"] = _SANDBOX
os.environ["QT_QPA_PLATFORM"] = "offscreen"
for _k in list(os.environ):
    if _k.startswith("HCSP_API_KEY_"):
        os.environ.pop(_k, None)

from app.core import api_providers, api_usage, image_ai  # noqa: E402
from app.ai import cloud_llm  # noqa: E402
from app.engines import base as engine_base  # noqa: E402
from app.engines import registry  # noqa: E402

GOOD_KEY = "sk-test-1234567890abcdefghij"
BAD_KEY = "sk-bad-000000000000000000"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A002
        pass

    def _send(self, status: int, data: dict) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            data = json.loads(raw.decode("utf-8") or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _auth_ok(self) -> bool:
        bearer = str(self.headers.get("Authorization") or "")
        token = str(self.headers.get("x-goog-api-key") or "")
        value = bearer.split(" ", 1)[-1] if bearer else token
        return value == GOOD_KEY

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path.endswith("/models"):
            if not self._auth_ok():
                return self._send(401, {"error": {"message": "Incorrect API key provided"}})
            return self._send(200, {"data": [
                {"id": "gpt-4o-mini"}, {"id": "qwen-plus"},
                {"id": "models/gemini-2.5-flash"}, {"id": "gpt-4o"},
            ]})
        return self._send(200, {"status": "ok"})

    def do_POST(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        body = self._body()
        if path.startswith("/flaky/"):
            with _LOCK_STATE:
                _STATE["flaky"] = _STATE.get("flaky", 0) + 1
                n = _STATE["flaky"]
            if n == 1:
                return self._send(500, {"error": {"message": "temporary upstream failure"}})
        if path.endswith("/chat/completions"):
            if not self._auth_ok():
                return self._send(401, {"error": {"message": "Incorrect API key provided"}})
            model = str(body.get("model") or "")
            if model == "no-such-model":
                return self._send(404, {"error": {"message": "model not found: no-such-model"}})
            has_image = "image_url" in json.dumps(body, ensure_ascii=False)
            raw_body = json.dumps(body, ensure_ascii=False)
            reply = "红色" if has_image else ("{\"ok\": true, \"source\": \"cloud\"}" if "JSONTEST" in raw_body else "你好")
            with _LOCK_STATE:
                _STATE["openai"] = _STATE.get("openai", 0) + 1
            return self._send(200, {
                "choices": [{"message": {"role": "assistant", "content": reply}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 3},
            })
        if ":generateContent" in path:
            if not self._auth_ok():
                return self._send(403, {"error": {"message": "API key not valid"}})
            if "models/no-such-model:generateContent" in path:
                return self._send(404, {"error": {"message": "models/no-such-model is not found"}})
            parts = json.dumps(body, ensure_ascii=False)
            if "inline_data" in parts:
                reply = "红色"
            elif "JSONTEST" in parts:
                reply = "```json\n{\"ok\": true, \"source\": \"cloud\"}\n```"
            else:
                reply = "你好"
            with _LOCK_STATE:
                _STATE["gemini"] = _STATE.get("gemini", 0) + 1
            return self._send(200, {
                "candidates": [{"content": {"parts": [{"text": reply}]}}],
                "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 2},
            })
        return self._send(404, {"error": {"message": "not found"}})


_LOCK_STATE = threading.Lock()
_STATE: dict = {}


class ApiCenterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(_SANDBOX, ignore_errors=True)

    def setUp(self):
        api_usage.reset()
        os.environ["HCSP_API_KEY_YL3API"] = GOOD_KEY
        os.environ["HCSP_API_KEY_YL2API"] = GOOD_KEY
        image_ai.set_api_endpoint("YL3API", image_ai.get_api("YL3API").base_url, "gpt-4o-mini")
        image_ai.set_api_endpoint("YL2API", image_ai.get_api("YL2API").base_url, "gemini-2.5-flash")

    def tearDown(self):
        for k in ("HCSP_API_KEY_YL3API", "HCSP_API_KEY_YL2API"):
            os.environ.pop(k, None)

    # ------------------------------------------------------------ 配置中心
    def test_01_registry_defaults(self):
        cfgs = api_providers.all_configs()
        self.assertEqual([c.key for c in cfgs],
                         ["YL1API", "YL2API", "YL3API", "YL4API", "YL5API", "YLCUSTOM"])
        self.assertEqual(api_providers.default_provider("image"), "YL3API")
        self.assertEqual(api_providers.default_provider("video"), "YL1API")
        self.assertEqual(api_providers.default_provider("llm"), "YL2API")
        self.assertEqual(cfgs[0].kind, "video")
        self.assertEqual(cfgs[2].llm_model, "gpt-4o-mini")
        self.assertIn("超时", cfgs[0].summary)

    def test_02_update_limits_and_exclusive_default(self):
        ok, msg = api_providers.update_config("YL4API", timeout_s=9999, max_retries=99,
                                              concurrency=0, default_image=True)
        self.assertTrue(ok, msg)
        cfg = api_providers.get_config("YL4API")
        self.assertEqual(cfg.timeout_s, 600.0)
        self.assertEqual(cfg.max_retries, 5)
        self.assertEqual(cfg.concurrency, 1)
        self.assertTrue(cfg.default_image)
        self.assertFalse(api_providers.get_config("YL3API").default_image)
        self.assertEqual(api_providers.default_provider("image"), "YL4API")
        ok, msg = api_providers.update_config("YL4API", timeout_s=1, max_retries=-3)
        self.assertTrue(ok)
        cfg = api_providers.get_config("YL4API")
        self.assertEqual((cfg.timeout_s, cfg.max_retries), (3.0, 0))
        ok, msg = api_providers.update_config("YL4API", not_a_field=1)
        self.assertFalse(ok)
        self.assertIn("不支持", msg)
        ok, msg = api_providers.update_config("YL4API", llm_model="qwen plus")
        self.assertFalse(ok)
        self.assertIn("空白", msg)
        self.assertFalse(api_providers.update_config("NOPE", timeout_s=10)[0])
        api_providers.reset_config("YL4API")
        self.assertEqual(api_providers.get_config("YL4API").timeout_s, 45.0)
        self.assertEqual(api_providers.default_provider("image"), "YL3API")

    def test_03_env_key_priority(self):
        os.environ["HCSP_API_KEY_YL3API"] = GOOD_KEY
        try:
            secret, source = api_providers.resolve_key("YL3API")
            self.assertEqual((secret, source), (GOOD_KEY, "env"))
            self.assertEqual(api_providers.get_config("YL3API").key_source, "env")
        finally:
            os.environ.pop("HCSP_API_KEY_YL3API", None)
        secret, source = api_providers.resolve_key("YL3API")
        self.assertEqual((secret, source), ("", "none"))

    # ------------------------------------------------------------ 用量统计
    def test_04_usage_record_and_sanitize(self):
        row = api_usage.record("YL3API", kind="chat", ok=True, prompt_tokens=10, completion_tokens=4)
        self.assertEqual((row["requests"], row["ok"], row["failed"]), (1, 1, 0))
        self.assertEqual((row["tokens_in"], row["tokens_out"]), (10, 4))
        api_usage.record("YL3API", kind="chat", ok=False, error=f"HTTP 401 Bearer {GOOD_KEY} 无效")
        snap = api_usage.snapshot()
        p = snap["providers"]["YL3API"]
        self.assertEqual((p["requests"], p["ok"], p["failed"]), (2, 1, 1))
        self.assertNotIn(GOOD_KEY, p["last_error"])
        self.assertIn("***", p["last_error"])
        self.assertEqual(snap["totals"]["requests"], 2)
        self.assertTrue(api_usage.usage_path().exists())
        self.assertEqual(api_usage.usage_path().parent, api_usage.LOGS_DIR)
        self.assertIn("请求 2 次", api_usage.summary_line("YL3API"))
        self.assertEqual(api_usage.summary_line("YL5API"), "尚无调用记录")
        api_usage.usage_path().write_text("{broken json", encoding="utf-8")
        self.assertEqual(api_usage.snapshot()["totals"]["requests"], 0)
        api_usage.reset()

    # ------------------------------------------------------------ 云端 LLM（回环 mock）
    def test_05_openai_chat_and_usage(self):
        res = cloud_llm.chat("YL3API", [{"role": "system", "content": "你是助手"},
                                        {"role": "user", "content": "打个招呼"}],
                             base_url=self.base + "/v1", timeout=8)
        self.assertEqual(res["text"], "你好")
        self.assertEqual(res["model"], "gpt-4o-mini")
        self.assertEqual((res["prompt_tokens"], res["completion_tokens"]), (11, 3))
        row = api_usage.provider_usage("YL3API")
        self.assertEqual((row["requests"], row["ok"], row["tokens_in"], row["tokens_out"]), (1, 1, 11, 3))

    def test_06_gemini_native_text_and_vision(self):
        res = cloud_llm.chat("YL2API", [{"role": "user", "content": "打个招呼"}],
                             base_url=self.base + "/v1beta", timeout=8)
        self.assertEqual(res["text"], "你好")
        self.assertEqual((res["prompt_tokens"], res["completion_tokens"]), (7, 2))
        vision = [{"role": "user", "content": [
            {"type": "text", "text": "什么颜色"},
            {"type": "image_url", "image_url": {"url": cloud_llm._tiny_png_data_url()}}]}]
        res2 = cloud_llm.chat("YL2API", vision, base_url=self.base + "/v1beta", timeout=8)
        self.assertEqual(res2["text"], "红色")
        self.assertEqual(api_usage.provider_usage("YL2API")["requests"], 2)

    def test_07_retry_then_success_and_errors(self):
        ok, _ = api_providers.update_config("YL3API", max_retries=1)
        self.assertTrue(ok)
        try:
            res = cloud_llm.chat("YL3API", [{"role": "user", "content": "hi"}],
                                 base_url=self.base + "/flaky", timeout=8, max_retries=1)
            self.assertEqual(res["text"], "你好")
            self.assertEqual(res["attempts"], 2)
            # 模型不存在（404，不重试）
            with self.assertRaises(cloud_llm.CloudLLMError) as ctx:
                cloud_llm.chat("YL3API", [{"role": "user", "content": "hi"}],
                               base_url=self.base + "/v1", model="no-such-model",
                               timeout=8, max_retries=0)
            self.assertIn("404", str(ctx.exception))
            # 不支持的供应商明确拒绝
            with self.assertRaises(cloud_llm.CloudLLMError) as ctx2:
                cloud_llm.chat("YL1API", [{"role": "user", "content": "hi"}])
            self.assertIn("仅接入视频生成", str(ctx2.exception))
            # 无密钥明确说明
            with self.assertRaises(cloud_llm.CloudLLMError) as ctx3:
                cloud_llm.chat("YL4API", [{"role": "user", "content": "hi"}])
            self.assertIn("HCSP_API_KEY_YL4API", str(ctx3.exception))
            self.assertGreaterEqual(api_usage.provider_usage("YL3API")["failed"], 2)
        finally:
            api_providers.reset_config("YL3API")

    def test_08_fallback_to_local_llama(self):
        from app.ai import llama_cpp_client as local_llm

        msgs = [{"role": "system", "content": "系统提示"}, {"role": "user", "content": "用户问题"}]
        with mock.patch.object(local_llm, "chat", return_value="本地回答") as m_chat, \
                mock.patch.object(local_llm, "current_model", return_value="qwen-test.gguf"):
            res = cloud_llm.chat_with_fallback(msgs, provider_key="YL4API")
        self.assertTrue(res["fallback"])
        self.assertEqual(res["text"], "本地回答")
        self.assertEqual(res["provider"], "llama.cpp")
        self.assertTrue(res["cloud_error"])
        self.assertEqual(m_chat.call_args[0][0], "用户问题")
        self.assertEqual(m_chat.call_args[1].get("system"), "系统提示")
        self.assertEqual(api_usage.provider_usage("llama.cpp")["tasks"], 1)

        # 云端成功时不走本地
        os.environ["HCSP_API_KEY_YL3API"] = GOOD_KEY
        try:
            with mock.patch.object(local_llm, "chat") as m_chat2:
                res2 = cloud_llm.chat_with_fallback(msgs, provider_key="YL3API",
                                                    base_url=self.base + "/v1", timeout=8)
            self.assertFalse(res2["fallback"])
            self.assertEqual(res2["text"], "你好")
            self.assertTrue(res2["task"])
            m_chat2.assert_not_called()
            self.assertEqual(api_usage.provider_usage("YL3API")["tasks"], 1)
        finally:
            os.environ.pop("HCSP_API_KEY_YL3API", None)

    # ------------------------------------------------------------ 五级测试
    def test_09_probe_levels_openai_full_pass(self):
        res = cloud_llm.probe_levels("YL3API", GOOD_KEY, base_url=self.base + "/v1", timeout=8)
        self.assertTrue(res["ok"], res["message"])
        self.assertEqual(len(res["levels"]), 5)
        self.assertTrue(all(l["ok"] for l in res["levels"]))
        self.assertIn("全部通过", res["message"])
        self.assertEqual(res["levels"][3]["id"], "text")
        self.assertEqual(res["levels"][4]["id"], "vision")
        kinds = [r for r in api_usage.snapshot()["providers"].get("YL3API", {})]
        self.assertTrue(kinds)
        self.assertGreaterEqual(api_usage.provider_usage("YL3API")["requests"], 4)

    def test_10_probe_levels_gemini_full_pass(self):
        res = cloud_llm.probe_levels("YL2API", GOOD_KEY, base_url=self.base + "/v1beta", timeout=8)
        self.assertTrue(res["ok"], res["message"])
        self.assertEqual([l["id"] for l in res["levels"]], ["connect", "key", "model", "text", "vision"])

    def test_11_probe_levels_model_not_allowed(self):
        res = cloud_llm.probe_levels("YL3API", GOOD_KEY, base_url=self.base + "/v1",
                                     model="no-such-model", timeout=8)
        self.assertFalse(res["ok"])
        self.assertTrue(res["levels"][0]["ok"] and res["levels"][1]["ok"])
        self.assertFalse(res["levels"][2]["ok"])
        self.assertIn("no-such-model", res["message"])
        self.assertIn("前一级未通过", res["levels"][3]["detail"])
        self.assertFalse(res["levels"][4]["ok"])

    def test_12_probe_levels_bad_key_and_unreachable(self):
        res = cloud_llm.probe_levels("YL3API", BAD_KEY, base_url=self.base + "/v1", timeout=8)
        self.assertFalse(res["ok"])
        self.assertTrue(res["levels"][0]["ok"])
        self.assertFalse(res["levels"][1]["ok"])
        self.assertNotIn(BAD_KEY, res["levels"][1]["detail"])
        res2 = cloud_llm.probe_levels("YL3API", GOOD_KEY, base_url="http://127.0.0.1:1/v1", timeout=3)
        self.assertFalse(res2["ok"])
        self.assertFalse(res2["levels"][0]["ok"])
        self.assertTrue(res2["levels"][1]["detail"].startswith("前一级未通过"))
        res3 = cloud_llm.probe_levels("YL3API", "", base_url=self.base + "/v1", timeout=8)
        self.assertFalse(res3["ok"])
        self.assertIn("未配置 API 密钥", res3["levels"][1]["detail"])
        res4 = cloud_llm.probe_levels("NOPE")
        self.assertFalse(res4["ok"])
        self.assertIn("未知", res4["message"])
        res5 = cloud_llm.probe_levels("YL1API", GOOD_KEY, base_url="http://example.com/v1", timeout=3)
        self.assertFalse(res5["ok"])  # 非回环 http 被地址校验拦截

    # ------------------------------------------------------------ image_ai 用量接入
    def test_13_image_generate_usage_hook(self):
        out_dir = os.path.join(_SANDBOX, "out")
        ok, msg = image_ai.generate_api("YL3API", "一只猫", out_dir)
        self.assertFalse(ok)
        row = api_usage.provider_usage("YL3API")
        self.assertEqual((row["requests"], row["failed"], row["tasks"]), (1, 1, 0))
        self.assertTrue(row["last_error"])
        with mock.patch.object(image_ai, "_generate_api_impl", return_value=(True, "out/a.png")):
            ok2, payload = image_ai.generate_api("YL3API", "一只猫", out_dir)
        self.assertTrue(ok2)
        row2 = api_usage.provider_usage("YL3API")
        self.assertEqual((row2["requests"], row2["ok"], row2["tasks"]), (2, 1, 1))

    # ------------------------------------------------------------ 规划 JSON 回退
    def test_15_generate_json_with_fallback_and_planner(self):
        from app.ai import llama_cpp_client as local_llm
        from app.ai import planner

        base0 = image_ai.get_api("YL2API").base_url
        image_ai.set_api_endpoint("YL2API", self.base + "/v1beta", "gemini-2.5-flash")
        try:
            self.assertTrue(cloud_llm.llm_available())
            with mock.patch.object(local_llm, "generate_json") as m_local:
                data = cloud_llm.generate_json_with_fallback(
                    "JSONTEST 返回 JSON", "你是规划器", num_predict=64, timeout=8)
            self.assertEqual(data, {"ok": True, "source": "cloud"})
            m_local.assert_not_called()
            self.assertEqual(api_usage.provider_usage("YL2API")["tasks"], 1)

            # 云端返回非 JSON → 回退本地 generate_json
            with mock.patch.object(local_llm, "generate_json", return_value={"local": True}) as m_local2:
                data2 = cloud_llm.generate_json_with_fallback("普通文本", "sys", num_predict=64, timeout=8)
            self.assertEqual(data2, {"local": True})
            m_local2.assert_called_once()

            # 未配置/无默认 LLM：本地 unavailable 时 planner 仍可凭云端可用进入 AI 分支
            with mock.patch.object(planner.ollama_client, "available", return_value=(False, "未安装")), \
                    mock.patch.object(planner, "_catalog", return_value=""), \
                    mock.patch.object(cloud_llm, "generate_json_with_fallback",
                                      return_value={"understanding": "", "steps": []}) as m_plan:
                facts = planner.MaterialFacts(kind="image", width=1024, height=768)
                plan = planner.make_plan("把脸换过去", facts, use_ai=True)
            m_plan.assert_called_once()
            self.assertIsNotNone(plan)
        finally:
            image_ai.set_api_endpoint("YL2API", base0, "gemini-2.5-flash")

    # ------------------------------------------------------------ 引擎注册元数据
    def test_14_engine_registry_metadata(self):
        engines = registry.all_engines()
        ids = [e.spec.id for e in engines]
        self.assertGreaterEqual(len(ids), 8)
        for eng in engines:
            d = eng.describe()
            for field in ("requires_api_key", "hardware", "memory_mb", "concurrency",
                          "timeout_s", "cancellable", "error_format", "recoverable"):
                self.assertIn(field, d, f"{eng.spec.id} 缺少 {field}")
            self.assertFalse(d["requires_api_key"])
            self.assertIn(d["hardware"], ("cpu", "cpu+gpu"))
            self.assertGreater(d["memory_mb"], 0, f"{eng.spec.id} memory_mb 应声明")
            self.assertGreaterEqual(d["concurrency"], 1)
        specs = {e.spec.id: e.spec for e in engines}
        self.assertTrue(specs["swap_faces"].cancellable)
        self.assertTrue(specs["restore_faces"].cancellable)
        self.assertGreater(specs["swap_faces"].memory_mb, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)