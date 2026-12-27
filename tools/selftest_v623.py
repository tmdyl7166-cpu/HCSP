"""v6.2.3 自检：YL4API（Alibaba MaaS）+ 作图 AI 密钥激活根因修复 + 7 个选项。

用法：python -m tools.selftest_v623（用临时 HCSP_HOME，不污染工作区 Settings/app.json）

覆盖：
1. YL4API 元数据：provider=alibaba / Base https://maas-api.antdigital.com/v1 / Bearer / GET /models；
2. 配置默认值（image_ai_y4_api_key 与四个状态字典）与旧配置迁移（只补 YL4API，不动用户已存值）；
3. 激活流水线（本地 mock，401 结构与 maas-api 一致）：错误密钥 → invalid_key + 4 类型提示；
   正确密钥 → DPAPI 保存 + 已激活 + readiness 通过；OpenAI 兼容生成 /images/generations；404 回退 chat；
4. 界面：AI 页 4 个 API 按钮（2 列网格，不撑宽左栏）、模型中心 4 个 API 行与匹配提示、设置页含 YL4API。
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

_TMP = tempfile.mkdtemp(prefix="hcsp_v623_")
os.environ["HCSP_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.core import image_ai  # noqa: E402
from app.core.settings import DEFAULTS, migrate_api_type_defaults, settings  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    RESULTS.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_a):  # noqa: D102
        return

    def _send(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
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
        p = self.path.split("?")[0]
        if p == "/ali/models":
            if auth == "Bearer good-ali":
                return self._send(200, {"object": "list", "data": [{"id": "qwen-image"}]})
            return self._send(401, {"type": "error",
                                    "error": {"type": "authentication_error",
                                              "message": "Invalid API key"}})
        if p == "/ali404/models":
            return self._send(404, {"error": {"message": "not found"}})
        return self._send(404, {"error": {"message": "no such path"}})

    def do_POST(self):  # noqa: N802
        auth = self.headers.get("Authorization", "")
        p = self.path.split("?")[0]
        body = self._body()
        if p == "/ali/images/generations":
            if auth != "Bearer good-ali":
                return self._send(401, {"type": "error", "error": {"message": "Invalid API key"}})
            if body.get("model") != "qwen-image":
                return self._send(400, {"error": {"message": "model not found"}})
            return self._send(200, {"data": [{"b64_json": base64.b64encode(PNG_1X1).decode()}]})
        if p == "/ali404/chat/completions":
            if auth != "Bearer good-ali":
                return self._send(401, {"error": {"message": "Incorrect API key"}})
            return self._send(200, {"choices": [{"message": {"content": "pong"}}]})
        return self._send(404, {"error": {"message": "no such path"}})


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}"


def core_checks() -> None:
    api = image_ai.get_api("YL4API")
    check("YL4API 已注册且 provider=alibaba",
          api is not None and api.provider == "alibaba" and api.label == "YL4API",
          f"{api.provider} / {api.label}" if api else "missing")
    check("YL4API 默认 Base = https://maas-api.antdigital.com/v1",
          image_ai.api_base_url("YL4API") == "https://maas-api.antdigital.com/v1",
          image_ai.api_base_url("YL4API"))
    check("YL4API 鉴权 Bearer + 探针 GET /models + 默认模型 qwen-image",
          api.auth == "bearer" and api.probe_path == "/models"
          and image_ai.api_model("YL4API") == "qwen-image",
          f"{api.auth} / {api.probe_path} / {image_ai.api_model('YL4API')}")
    check("作图 AI 共 9 个选项（6 API + 3 本地，含自定义 YLCUSTOM）",
          [x.key for x in image_ai.api_types()] == ["YL1API", "YL2API", "YL3API", "YL4API", "YL5API", "YLCUSTOM"]
          and len(image_ai.local_types()) == 3,
          [x.key for x in image_ai.api_types()])

    check("默认值含 image_ai_y4_api_key 与 YL4API 四项字典条目",
          DEFAULTS.get("image_ai_y4_api_key") == ""
          and DEFAULTS["image_ai_api_activated"]["YL4API"] is False
          and DEFAULTS["image_ai_api_verified"]["YL4API"] is False
          and DEFAULTS["image_ai_api_base_url"]["YL4API"] == "https://maas-api.antdigital.com/v1"
          and DEFAULTS["image_ai_api_model"]["YL4API"] == "qwen-image",
          DEFAULTS["image_ai_api_base_url"].get("YL4API"))

    old = {
        "image_ai_api_activated": {"YL1API": False, "YL2API": False, "YL3API": False},
        "image_ai_api_verified": {"YL1API": False, "YL2API": False, "YL3API": False},
        "image_ai_api_base_url": {"YL1API": "https://my.relay/v1",
                                  "YL2API": "https://generativelanguage.googleapis.com/v1beta",
                                  "YL3API": "https://api.openai.com/v1"},
        "image_ai_api_model": {"YL1API": "custom-model", "YL2API": "gemini-2.5-flash-image",
                               "YL3API": "gpt-image-1"},
    }
    changed = migrate_api_type_defaults(old)
    check("旧配置迁移只补 YL4API，不动用户已存值",
          changed is True
          and old["image_ai_api_base_url"]["YL4API"] == "https://maas-api.antdigital.com/v1"
          and old["image_ai_api_model"]["YL4API"] == "qwen-image"
          and old["image_ai_api_activated"]["YL4API"] is False
          and old["image_ai_api_base_url"]["YL1API"] == "https://my.relay/v1"
          and old["image_ai_api_model"]["YL1API"] == "custom-model"
          and old.get("image_ai_y4_api_key") == "",
          old["image_ai_api_base_url"].get("YL1API"))
    check("迁移幂等（再次调用不产生改动）", migrate_api_type_defaults(old) is False)

    res = image_ai.probe_api("YL4API", "bad-ali", base_url=f"{BASE}/ali", model="qwen-image")
    check("Alibaba 错误密钥 → invalid_key（HTTP 401）",
          (not res["ok"]) and res["kind"] == "invalid_key" and res["status"] == 401,
          res["message"][:50])
    check("失败提示列出 4 个接口类型（含 YL4API=Alibaba MaaS）",
          all(x in res["hint"] for x in ("YL1API=vidu", "YL2API=gemini", "YL3API=GPT",
                                         "YL4API=Alibaba MaaS")),
          res["hint"][:80])
    check("错误信息不含明文密钥", "bad-ali" not in json.dumps(res, ensure_ascii=False))

    image_ai.set_api_endpoint("YL4API", f"{BASE}/ali", "qwen-image")
    ok, msg = image_ai.activate_api("YL4API", "good-ali")
    check("Alibaba 正确密钥激活成功", ok, msg[:80])
    stored = str(settings.get("image_ai_y4_api_key", "") or "")
    check("密钥存 DPAPI 密文并标记已激活",
          stored.startswith("dpapi:") and image_ai.is_api_activated("YL4API")
          and "good-ali" not in image_ai.masked_key("YL4API"),
          image_ai.masked_key("YL4API"))
    ready, rmsg = image_ai.readiness("YL4API")
    check("激活后 readiness 通过", ready, rmsg)
    ok_img, path = image_ai.generate_api("YL4API", "a cat", os.path.join(_TMP, "gen"))
    check("YL4API 生成图片（OpenAI 兼容 /images/generations）",
          ok_img and os.path.isfile(path), str(path)[-60:])

    image_ai.set_api_endpoint("YL4API", f"{BASE}/ali404", "qwen-image")
    res = image_ai.probe_api("YL4API", "good-ali")
    check("网关无 /models（404）时回退 POST /chat/completions",
          res["ok"] and res["endpoint"].endswith("/chat/completions"), res["endpoint"])
    image_ai.reset_api_endpoint("YL4API")
    check("恢复默认后回到 maas-api.antdigital.com",
          image_ai.api_base_url("YL4API") == "https://maas-api.antdigital.com/v1",
          image_ai.api_base_url("YL4API"))


def ui_checks() -> None:
    from PySide6.QtWidgets import QApplication, QLabel

    from app.ui.main_window import MainWindow
    from app.ui.model_center import ModelCenterDialog
    from app.ui.theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    win = MainWindow()
    win.resize(1440, 900)
    win.show()
    app.processEvents()
    try:
        win.navigate("ai")
        app.processEvents()
        ai = win.page_ai
        check("AI 页 6 个 API 按钮（YL1–YL5 + 自定义 YLCUSTOM）",
              list(ai.ai_type_buttons) == ["YL1API", "YL2API", "YL3API", "YL4API", "YL5API", "YLCUSTOM"],
              list(ai.ai_type_buttons))
        check("AI 页保留 3 个本地模型按钮", len(ai.ai_local_buttons) == 3,
              list(ai.ai_local_buttons))
        def find_grid(layout, target):
            for i in range(layout.count()):
                sub = layout.itemAt(i).layout()
                if sub is None:
                    continue
                if sub.indexOf(target) >= 0:
                    return sub
                got = find_grid(sub, target)
                if got is not None:
                    return got
            return None

        grid = find_grid(ai.ai_select_card.box, ai.ai_type_buttons["YL1API"])
        pos = {}
        for key in ("YL1API", "YL2API", "YL3API", "YL4API"):
            item = ai.ai_type_buttons[key]
            pos[key] = grid.getItemPosition(grid.indexOf(item))[:2] if grid else (None, None)
        check("API 按钮为 2 列网格（4 个按钮不排一行）",
              pos["YL1API"] == (0, 0) and pos["YL2API"] == (0, 1)
              and pos["YL3API"] == (1, 0) and pos["YL4API"] == (1, 1),
              str(pos))
        card_w = ai.ai_select_card.minimumSizeHint().width()
        check("第 4 个按钮没有撑宽左栏卡片（最小宽 ≤ 330）", card_w <= 330, f"{card_w}px")

        dlg = ModelCenterDialog(win)
        try:
            check("模型中心有 6 个 API 行（含自定义 YLCUSTOM）",
                  list(dlg.api_rows) == ["YL1API", "YL2API", "YL3API", "YL4API", "YL5API", "YLCUSTOM"],
                  list(dlg.api_rows))
            texts = [x.text() for x in dlg.findChildren(QLabel)]
            check("模型中心提示密钥必须与接口类型匹配",
                  any("YL4API=Alibaba MaaS" in t for t in texts),
                  next((t for t in texts if "YL4API=Alibaba MaaS" in t), "")[:80])
            dlg.api_key_edit.setText("probe-not-used")
            check("模型中心密钥框是密码态",
                  dlg.api_key_edit.echoMode() == dlg.api_key_edit.EchoMode.Password)
        finally:
            dlg.hide()
            dlg.deleteLater()
            app.processEvents()

        settings_page = win.page_settings
        try:
            settings_page._refresh_image_ai_card()
            texts = [x.text() for x in settings_page.findChildren(QLabel)]
            check("设置页「作图 AI 配置」卡片含 YL4API 行",
                  any("YL4API" in t for t in texts),
                  next((t for t in texts if "YL4API" in t), "")[:60])
        except Exception as exc:  # pragma: no cover - 仅诊断
            check("设置页「作图 AI 配置」卡片刷新", False, f"{type(exc).__name__}: {exc}")
    finally:
        win.hide()
        win.deleteLater()
        app.processEvents()


def main() -> int:
    print("v6.2.3 自检：YL4API（Alibaba MaaS）+ 密钥激活根因修复")
    print("-" * 60)
    core_checks()
    ui_checks()
    server.shutdown()
    shutil.rmtree(_TMP, ignore_errors=True)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print("-" * 60)
    print(f"结果：{passed}/{len(RESULTS)} 通过")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
