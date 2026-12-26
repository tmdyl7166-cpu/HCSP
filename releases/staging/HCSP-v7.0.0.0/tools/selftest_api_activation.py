"""API 密钥真实验证自测（v6.0.1）：本地 mock 服务覆盖三家接口 + 错误分类 + 生成。

用临时 HCSP_HOME，不污染工作区 Settings/app.json。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_TMP = tempfile.mkdtemp(prefix="hcsp_api_test_")
os.environ["HCSP_HOME"] = _TMP
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.core import image_ai  # noqa: E402
from app.core.settings import settings  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    RESULTS.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
MP4_STUB = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_a):  # noqa: D102
        return

    def _send(self, code: int, obj: dict | bytes, ctype: str = "application/json") -> None:
        raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return {}

    def do_GET(self):  # noqa: N802
        auth = self.headers.get("Authorization", "")
        goog = self.headers.get("x-goog-api-key", "")
        p = self.path.split("?")[0]
        if p == "/ok/models":
            return self._send(200, {"data": []}) if auth == "Bearer good-key" else \
                self._send(401, {"error": {"message": "Incorrect API key provided: sk-bad"}})
        if p == "/gm/models":
            if goog == "good-gm":
                return self._send(200, {"models": []})
            return self._send(400, {"error": {"message": "API key not valid. Please pass a valid API key."}})
        if p == "/vd/subjects":
            return self._send(200, {"subjects": []}) if auth == "Token good-vd" else \
                self._send(401, {"code": "Unauthorized", "message": "Not authenticated"})
        if p == "/relay/models":
            return self._send(404, {"error": {"message": "not found"}})
        if p == "/relay2/models":
            return self._send(404, {"error": {"message": "not found"}})
        # v6.2.3：YL4API（alibaba / Alibaba MaaS，OpenAI 兼容；401 结构与 maas-api.antdigital.com 一致）
        if p == "/ali/models":
            if auth == "Bearer good-ali":
                return self._send(200, {"object": "list", "data": [{"id": "qwen-image"}]})
            return self._send(401, {"type": "error",
                                    "error": {"type": "authentication_error",
                                              "message": "Invalid API key"}})
        if p == "/ali404/models":
            return self._send(404, {"error": {"message": "not found"}})
        if p.startswith("/vd/tasks/") and p.endswith("/creations"):
            return self._send(200, {"id": "task1", "state": "success",
                                    "creations": [{"url": f"http://127.0.0.1:{PORT}/media/clip.mp4"}]})
        if p == "/media/clip.mp4":
            return self._send(200, MP4_STUB, "video/mp4")
        return self._send(404, {"error": {"message": "no such path"}})

    def do_POST(self):  # noqa: N802
        auth = self.headers.get("Authorization", "")
        p = self.path.split("?")[0]
        body = self._body()
        if p in ("/relay/chat/completions", "/relay2/chat/completions"):
            if auth != "Bearer good-relay":
                return self._send(401, {"error": {"message": "Incorrect API key"}})
            if body.get("model") == "bad-model":
                return self._send(400, {"error": {"message": "The model `bad-model` does not exist"}})
            return self._send(200, {"choices": [{"message": {"content": "pong"}}]})
        if p == "/ok/images/generations":
            if auth != "Bearer good-key":
                return self._send(401, {"error": {"message": "bad key"}})
            return self._send(200, {"data": [{"b64_json": base64.b64encode(PNG_1X1).decode()}]})
        if p == "/ali/images/generations":
            if auth != "Bearer good-ali":
                return self._send(401, {"type": "error",
                                        "error": {"message": "Invalid API key"}})
            if body.get("model") != "qwen-image":
                return self._send(400, {"error": {"message": "model not found"}})
            return self._send(200, {"data": [{"b64_json": base64.b64encode(PNG_1X1).decode()}]})
        if p == "/ali404/chat/completions":
            if auth != "Bearer good-ali":
                return self._send(401, {"error": {"message": "Incorrect API key"}})
            return self._send(200, {"choices": [{"message": {"content": "pong"}}]})
        if p == "/gm/models/gemini-test:generateContent":
            if self.headers.get("x-goog-api-key") != "good-gm":
                return self._send(400, {"error": {"message": "API key not valid"}})
            return self._send(200, {"candidates": [{"content": {"parts": [
                {"inlineData": {"mime_type": "image/png",
                                "data": base64.b64encode(PNG_1X1).decode()}}]}}]})
        if p == "/vd/text2video":
            if auth != "Token good-vd":
                return self._send(401, {"code": "Unauthorized"})
            return self._send(200, {"task_id": "task1", "state": "created"})
        return self._send(404, {"error": {"message": "no such path"}})


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}"


def main() -> int:
    print("API 密钥真实验证自测（v6.0.1）")
    print("-" * 60)
    out_dir = os.path.join(_TMP, "gen")

    # ---- 1. YL1API (vidu)：Token 头 + GET /subjects
    image_ai.set_api_endpoint("YL1API", f"{BASE}/vd", "viduq1")
    ok, msg = image_ai.activate_api("YL1API", "good-vd")
    check("Vidu 真实密钥激活成功", ok, msg[:80])
    check("激活后密钥为 DPAPI 密文",
          str(settings.get("image_ai_y1_api_key", "")).startswith("dpapi:"))
    check("激活后 verified/activated 为真",
          image_ai.is_api_verified("YL1API") and image_ai.is_api_activated("YL1API"))
    ready, rmsg = image_ai.readiness("YL1API")
    check("激活后 readiness 通过", ready, rmsg)
    check("界面掩码不回显完整密钥",
          "good-vd" not in image_ai.masked_key("YL1API")
          and image_ai.masked_key("YL1API").startswith("已设置（已加密）"),
          image_ai.masked_key("YL1API"))
    res = image_ai.probe_api("YL1API", "bad-vd")
    check("Vidu 错误密钥被拒绝（401）", (not res["ok"]) and "密钥无效" in res["message"],
          f"{res['message']} / {res.get('hint', '')[:30]}")
    check("错误信息不含明文密钥", "bad-vd" not in json.dumps(res, ensure_ascii=False))

    # ---- 2. YL2API (gemini)：x-goog-api-key + GET /models；400 API key invalid 归类
    image_ai.set_api_endpoint("YL2API", f"{BASE}/gm", "gemini-test")
    ok, msg = image_ai.activate_api("YL2API", "good-gm")
    check("Gemini 真实密钥激活成功", ok, msg[:80])
    res = image_ai.probe_api("YL2API", "bad-gm")
    check("Gemini 400+API_KEY_INVALID 判为密钥无效",
          (not res["ok"]) and res["kind"] == "invalid_key", res["message"][:60])

    # ---- 3. YL3API (gpt)：Bearer + GET /models
    image_ai.set_api_endpoint("YL3API", f"{BASE}/ok", "gpt-image-1")
    ok, msg = image_ai.activate_api("YL3API", "good-key")
    check("GPT 真实密钥激活成功", ok, msg[:80])
    res = image_ai.probe_api("YL3API", "wrong-key")
    check("GPT 错误密钥被判无效", (not res["ok"]) and res["kind"] == "invalid_key",
          res["message"][:60])

    # ---- 3b. YL4API（alibaba / Alibaba MaaS，v6.2.3）：Bearer + GET /models → POST /images/generations
    check("YL4API 存在且默认端点为 maas-api.antdigital.com",
          image_ai.get_api("YL4API") is not None
          and image_ai.api_base_url("YL4API") == "https://maas-api.antdigital.com/v1"
          and image_ai.api_model("YL4API") == "qwen-image",
          f"{image_ai.api_base_url('YL4API')} · {image_ai.api_model('YL4API')}")
    image_ai.set_api_endpoint("YL4API", f"{BASE}/ali", "qwen-image")
    ok, msg = image_ai.activate_api("YL4API", "good-ali")
    check("Alibaba MaaS 真实密钥激活成功", ok, msg[:80])
    check("YL4API 密钥存到 image_ai_y4_api_key（DPAPI 密文）",
          str(settings.get("image_ai_y4_api_key", "")).startswith("dpapi:")
          and image_ai.is_api_activated("YL4API"),
          image_ai.masked_key("YL4API"))
    res = image_ai.probe_api("YL4API", "bad-ali")
    check("Alibaba MaaS 错误密钥被判无效且提示 4 个接口类型",
          (not res["ok"]) and res["kind"] == "invalid_key"
          and "YL4API=Alibaba MaaS" in res["hint"], f"{res['message'][:40]} / {res['hint'][:60]}")
    ok_img, img_msg = image_ai.generate_api("YL4API", "a cat", out_dir)
    check("Alibaba MaaS 生成图片保存成功（OpenAI 兼容 /images/generations）",
          ok_img and os.path.isfile(img_msg), img_msg[:70])
    image_ai.set_api_endpoint("YL4API", f"{BASE}/ali404", "qwen-image")
    res = image_ai.probe_api("YL4API", "good-ali")
    check("Alibaba 网关无 /models 时回退 chat 探针成功",
          res["ok"] and res["endpoint"].endswith("/chat/completions"), res["endpoint"])
    image_ai.reset_api_endpoint("YL4API")
    image_ai.set_api_endpoint("YL4API", f"{BASE}/ali", "qwen-image")
    check("YL4API 恢复官方默认接口",
          image_ai.reset_api_endpoint("YL4API")[0]
          and image_ai.api_base_url("YL4API") == "https://maas-api.antdigital.com/v1",
          image_ai.api_base_url("YL4API"))

    # ---- 4. OpenAI 兼容网关：/models 404 → 回退 /chat/completions
    image_ai.reset_api_endpoint("YL3API")
    image_ai.set_api_endpoint("YL3API", f"{BASE}/relay", "gpt-4o-mini")
    res = image_ai.probe_api("YL3API", "good-relay")
    check("网关无 /models 时回退 chat 探针成功",
          res["ok"] and res["endpoint"].endswith("/chat/completions"), res["endpoint"])
    res = image_ai.probe_api("YL3API", "bad-relay")
    check("网关错误密钥被拒绝", (not res["ok"]) and res["kind"] == "invalid_key",
          res["message"][:60])
    image_ai.set_api_endpoint("YL3API", f"{BASE}/relay2", "bad-model")
    res = image_ai.probe_api("YL3API", "good-relay")
    check("模型名不存在但密钥有效 → 通过并提示模型名",
          res["ok"] and "模型" in res["message"], res["message"][:50])

    # ---- 5. 网络失败 / 端点校验 / 恢复默认 / 代理
    res = image_ai.probe_api("YL3API", "x", base_url="http://127.0.0.1:1")
    check("连接失败归类为 network 且给代理提示",
          (not res["ok"]) and res["kind"] == "network" and "代理" in res["hint"],
          res["message"][:40])
    ok, msg = image_ai.set_api_endpoint("YL3API", "http://example.com/v1", "m")
    check("非本机 http 地址被拒绝", (not ok) and "HTTPS" in msg, msg[:40])
    image_ai.set_api_endpoint("YL3API", f"{BASE}/ok", "gpt-image-1")
    settings.set("image_ai_proxy", "http://127.0.0.1:1")  # 本机回环必须直连
    res = image_ai.probe_api("YL3API", "good-key")
    check("设置无效代理时本机回环仍直连", res["ok"], res["message"][:40])
    settings.set("image_ai_proxy", "")
    ok, msg = image_ai.reset_api_endpoint("YL3API")
    check("恢复官方默认接口", ok and image_ai.api_base_url("YL3API") == "https://api.openai.com/v1",
          image_ai.api_base_url("YL3API"))
    image_ai.reset_api_endpoint("YL1API")
    image_ai.reset_api_endpoint("YL2API")
    check("官方默认端点符合真实文档",
          image_ai.api_base_url("YL1API") == "https://api.vidu.com/ent/v2"
          and image_ai.api_base_url("YL2API") == "https://generativelanguage.googleapis.com/v1beta",
          f"{image_ai.api_base_url('YL1API')} / {image_ai.api_base_url('YL2API')}")

    # ---- 6. 激活失败不落盘
    settings.set("image_ai_y1_api_key", "")
    image_ai._set_flags("YL1API", False)
    ok, msg = image_ai.activate_api("YL1API", "bad-vd",
                                    base_url=f"{BASE}/vd", model="viduq1")
    check("验证失败不激活也不保存密钥",
          (not ok) and image_ai.stored_key("YL1API") == ""
          and not image_ai.is_api_activated("YL1API"), msg[:60])

    # ---- 7. 生成调用（三家 mock）
    image_ai.activate_api("YL3API", "good-key", base_url=f"{BASE}/ok", model="gpt-image-1")
    ok, msg = image_ai.generate_api("YL3API", "a cat", out_dir)
    check("GPT 生成图片保存成功", ok and os.path.isfile(msg), msg[:70])
    image_ai.activate_api("YL2API", "good-gm", base_url=f"{BASE}/gm", model="gemini-test")
    ok, msg = image_ai.generate_api("YL2API", "a cat", out_dir)
    check("Gemini 生成图片保存成功", ok and os.path.isfile(msg), msg[:70])
    image_ai.activate_api("YL1API", "good-vd", base_url=f"{BASE}/vd", model="viduq1")
    ok, msg = image_ai.generate_api("YL1API", "a cat", out_dir, timeout=40)
    check("Vidu 异步任务生成并下载成功", ok and os.path.isfile(msg) and msg.endswith(".mp4"),
          msg[:70])

    # ---- 8. 未激活时 readiness 拒绝
    image_ai.deactivate_api("YL1API")
    ready, rmsg = image_ai.readiness("YL1API")
    check("清除密钥后 readiness 拒绝", (not ready) and "密钥" in rmsg, rmsg)

    # ---- 9. 清理临时目录
    server.shutdown()
    shutil.rmtree(_TMP, ignore_errors=True)

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print("-" * 60)
    print(f"结果：{passed}/{len(RESULTS)} 通过")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
