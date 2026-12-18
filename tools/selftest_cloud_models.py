"""云端外接模型自检：填好 API 地址+密钥后，是否自动列出可选模型。

全程使用本机伪 OpenAI 兼容服务（127.0.0.1 随机端口），不联网、不用真实密钥；
HCSP_HOME 指向临时目录，不会改动本机真实配置。
"""
from __future__ import annotations

import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
TMP_HOME = Path(tempfile.mkdtemp(prefix="hcsp_cloud_selftest_"))
os.environ["HCSP_HOME"] = str(TMP_HOME)          # 强制隔离，避免覆盖用户真实设置
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ai import ollama_client  # noqa: E402
from app.core.settings import settings  # noqa: E402
from app.ui import model_center  # noqa: E402

RESULTS: list[dict] = []
GOOD_KEY = "test-key"
MODELS = [
    "gpt-4o", "gpt-4o-mini", "gpt-4.1", "o3-mini", "deepseek-chat", "qwen-plus",
    "text-embedding-3-small", "tts-1", "dall-e-3", "whisper-1",
]


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    return bool(ok)


# --------------------------------------------------------------------------
# 伪 OpenAI 兼容服务
# --------------------------------------------------------------------------
class _Handler(BaseHTTPRequestHandler):
    expose_models = True

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:                                   # noqa: N802
        if self.headers.get("Authorization") != f"Bearer {GOOD_KEY}":
            self._json(401, {"error": {"message": "invalid api key"}})
            return
        if self.expose_models and self.path.rstrip("/").endswith("/v1/models"):
            self._json(200, {"object": "list",
                             "data": [{"id": m, "object": "model"} for m in MODELS]})
            return
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:                                  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if self.headers.get("Authorization") != f"Bearer {GOOD_KEY}":
            self._json(401, {"error": {"message": "invalid api key"}})
            return
        self._json(200, {"choices": [{"message": {"role": "assistant", "content": "OK"}}]})

    def log_message(self, *_args) -> None:                      # 静默
        pass


class _NoModelsHandler(_Handler):
    """部分代理不实现 /models（404），只能手动填模型名。"""
    expose_models = False


def _serve(handler_cls) -> tuple[ThreadingHTTPServer, str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    host, port = srv.server_address[:2]
    return srv, f"http://{host}:{port}/v1"


# --------------------------------------------------------------------------
# UI 替身
# --------------------------------------------------------------------------
class _FakePageAI:
    def __init__(self) -> None:
        self.refresh_count = 0

    def refresh(self) -> None:
        self.refresh_count += 1


class _FakeMW:
    def __init__(self) -> None:
        self.page_ai = _FakePageAI()
        self.messages: list[str] = []
        self.navigated = ""

    def status_message(self, text: str) -> None:
        self.messages.append(str(text))

    def navigate(self, page: str) -> None:
        self.navigated = page


class _QuietBox:
    """替换 QMessageBox：测试里不能弹模态框。"""

    calls: list[tuple[str, str]] = []

    class StandardButton:          # 供其它分支比较用
        Yes = 1
        No = 2
        Ok = 4

    @classmethod
    def information(cls, _parent, title, text, *a, **k):
        cls.calls.append((str(title), str(text)))
        return cls.StandardButton.Ok

    @classmethod
    def warning(cls, _parent, title, text, *a, **k):
        cls.calls.append((str(title), str(text)))
        return cls.StandardButton.Ok

    @classmethod
    def question(cls, *_a, **_k):
        return cls.StandardButton.No


def _wait(dlg, limit: float = 20.0) -> None:
    t0 = time.time()
    while time.time() - t0 < limit:
        QApplication.processEvents()
        if not (dlg._models_worker and dlg._models_worker.isRunning()):
            QApplication.processEvents()
            return
        time.sleep(0.02)
    QApplication.processEvents()
def main() -> int:
    srv, base = _serve(_Handler)
    srv2, base_no_models = _serve(_NoModelsHandler)
    dead = f"http://127.0.0.1:{srv2.server_address[1] + 1}/v1"   # 必然连不上的端口

    # ---------------- 纯函数：推荐排序 ----------------
    ranked = ollama_client.recommend_models(MODELS, preferred="gpt-4o-mini")
    check("推荐项优先使用服务商默认模型", ranked[:1] == ["gpt-4o-mini"], str(ranked[:3]))
    check("推荐里不含 embedding/tts/画图模型",
          not any(m in ranked for m in ("text-embedding-3-small", "tts-1", "dall-e-3")),
          str(ranked))
    check("推荐数量受限（<=6）", len(ranked) <= 6, str(len(ranked)))
    check("空列表不崩溃", ollama_client.recommend_models([], preferred="x") == [], "")

    # ---------------- fetch_models ----------------
    ok, names, msg = ollama_client.fetch_models(base, GOOD_KEY, preferred="gpt-4o-mini")
    check("填对地址+密钥能取到模型", ok and len(names) == len(MODELS), f"{ok} {msg}")
    check("取回的模型首位是推荐项", bool(names) and names[0] == "gpt-4o-mini", str(names[:2]))
    check("非对话模型排在后面",
          names.index("text-embedding-3-small") > names.index("deepseek-chat"), str(names))

    ok_bad, _, msg_bad = ollama_client.fetch_models(base, "wrong-key")
    check("密钥错误时明确提示密钥", (not ok_bad) and "密钥" in msg_bad, msg_bad)

    ok_empty, _, msg_empty = ollama_client.fetch_models(base, "")
    check("缺密钥时直接报错", (not ok_empty) and "API Key" in msg_empty, msg_empty)

    ok_404, _, msg_404 = ollama_client.fetch_models(base_no_models, GOOD_KEY)
    check("接口没有 /models 时提示手动填写",
          (not ok_404) and "手动填写" in msg_404, msg_404)

    ok_dead, _, msg_dead = ollama_client.fetch_models(dead, GOOD_KEY, timeout=3.0)
    check("地址连不上时给出中文提示",
          (not ok_dead) and msg_dead.startswith("获取模型列表失败"), msg_dead)

    # ---------------- test_connection：不填模型名也能验证通过 ----------------
    ok_c, msg_c = ollama_client.test_connection(base, GOOD_KEY, "")
    check("地址+密钥对、模型名留空也验证通过", ok_c, msg_c)
    check("验证信息里给出推荐模型", "推荐" in msg_c, msg_c)

    ok_u, msg_u = ollama_client.test_connection(base, GOOD_KEY, "no-such-model")
    check("模型名不在列表里也算验证通过（改为提示可选）",
          ok_u and "不在列表里" in msg_u, msg_u)

    ok_f, msg_f = ollama_client.test_connection(base, "wrong-key", "gpt-4o-mini")
    check("密钥错误时验证失败", not ok_f, msg_f)

    ok_fb, msg_fb = ollama_client.test_connection(base_no_models, GOOD_KEY, "gpt-4o-mini")
    check("不暴露 /models 时回落到对话请求", ok_fb, msg_fb)

    ok_fb2, msg_fb2 = ollama_client.test_connection(base_no_models, GOOD_KEY, "")
    check("不暴露 /models 且没填模型名时提示手动填写",
          (not ok_fb2) and "手动填写" in msg_fb2, msg_fb2)
# ---------------- 界面：模型下拉 + 自动呈现 ----------------
    app = QApplication.instance() or QApplication(sys.argv)
    model_center.QMessageBox = _QuietBox            # 屏蔽模态框

    mw = _FakeMW()
    dlg = model_center.ModelCenterDialog(mw)
    check("模型输入改为可选下拉（可编辑）",
          isinstance(dlg.cloud_model, model_center.QComboBox) and dlg.cloud_model.isEditable(), "")
    check("界面上有「获取模型列表」按钮", dlg.btn_list_cloud.text() == "获取模型列表", "")

    dlg.cmb_provider.setCurrentIndex(max(0, dlg.cmb_provider.findData("cloud")))
    dlg.cloud_base.setText(base)
    dlg.cloud_key.setText(GOOD_KEY)
    dlg.btn_list_cloud.click()
    _wait(dlg)
    count = dlg.cloud_model.count()
    check("点按钮后下拉里出现接口返回的模型", count == len(MODELS), str(count))
    check("推荐项在列表最前并带标记",
          "★推荐" in dlg.cloud_model.itemText(0)
          and dlg.cloud_model.itemData(0) == "gpt-4o-mini",
          dlg.cloud_model.itemText(0))
    check("保存值不含 ★推荐 装饰", dlg._cloud_model_value() == "gpt-4o-mini",
          dlg._cloud_model_value())
    check("提示条说明已获取模型", "已获取" in dlg.cloud_model_hint.text(),
          dlg.cloud_model_hint.text()[:40])

    dlg._save()
    check("保存后配置里是纯模型名",
          str(settings.get("ai_cloud_model")) == "gpt-4o-mini",
          str(settings.get("ai_cloud_model")))
    check("保存后服务商为云端", str(settings.get("ai_provider")) == "cloud",
          str(settings.get("ai_provider")))
# 验证通过 → 自动列出（无需再点按钮）
    dlg2 = model_center.ModelCenterDialog(mw)
    dlg2.cmb_provider.setCurrentIndex(max(0, dlg2.cmb_provider.findData("cloud")))
    dlg2.cloud_base.setText(base)
    dlg2.cloud_key.setText(GOOD_KEY)
    dlg2._run_test("cloud", base, "no-such-model", GOOD_KEY)
    t0 = time.time()
    while time.time() - t0 < 20:
        QApplication.processEvents()
        if dlg2.cloud_model.count() == len(MODELS):
            break
        time.sleep(0.02)
    _wait(dlg2)
    check("连接测试通过后自动列出可选模型",
          dlg2.cloud_model.count() == len(MODELS), str(dlg2.cloud_model.count()))
    check("自动列表也选中了推荐项", dlg2._cloud_model_value() == "gpt-4o-mini",
          dlg2._cloud_model_value())

    # 密钥错误：给出中文提示，且仍可手动输入
    dlg3 = model_center.ModelCenterDialog(mw)
    dlg3.cmb_provider.setCurrentIndex(max(0, dlg3.cmb_provider.findData("cloud")))
    dlg3.cloud_base.setText(base)
    dlg3.cloud_key.setText("wrong-key")
    dlg3._list_cloud()
    _wait(dlg3)
    check("密钥错误时提示仍需可手动填写",
          "密钥被拒绝" in dlg3.cloud_model_hint.text()
          and "手动输入" in dlg3.cloud_model_hint.text(),
          dlg3.cloud_model_hint.text()[:50])
    dlg3.cloud_model.setEditText("my-proxy-model")
    check("手动输入的模型名仍可保存", dlg3._cloud_model_value() == "my-proxy-model",
          dlg3._cloud_model_value())
# 打开窗口时云端已配置 → 后台自动取一次
    stored = ""
    try:
        from app.core import secret_store
        settings.set("ai_provider", "cloud")
        stored = secret_store.protect(GOOD_KEY)
        settings.set("ai_api_key", stored)
    except Exception as exc:
        stored = ""
        print(f"WARN 密钥存储不可用：{exc}")
    dlg4 = model_center.ModelCenterDialog(mw)
    if stored:
        t0 = time.time()
        while time.time() - t0 < 20:
            QApplication.processEvents()
            if dlg4.cloud_model.count() == len(MODELS):
                break
            time.sleep(0.02)
        _wait(dlg4)
        check("打开窗口即自动读取已配置服务的模型",
              dlg4.cloud_model.count() == len(MODELS), str(dlg4.cloud_model.count()))
    else:
        print("SKIP 打开窗口自动读取（当前环境密钥存储不可用）")

    for d in (dlg, dlg2, dlg3, dlg4):
        d.close()
    app.processEvents()
    srv.shutdown()
    srv2.shutdown()

    total = sum(1 for r in RESULTS if r["ok"])
    print(f"\n{total}/{len(RESULTS)} 项通过")
    return 0 if total == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())