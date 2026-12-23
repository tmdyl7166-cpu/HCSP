"""v6.0.1 验收自检：AR 确认按钮 / 2:3 画布 / API 真实验证 / 三栏布局。

对应 4 个问题：
1. AR 自动合成增加「确认合成」（不再选完素材就自动执行）；
2. 所有选图后的预览控件本身是 720×1080（2:3）画布；
3. API 密钥必须真实验证通过才激活（见 tools/selftest_api_activation.py 与端点默认值）；
4. 界面布局：AI 页宽屏三栏（输入 | 2:3 画布 | 控制），窄屏右栏并入左栏；页边距收紧。

运行：.venv\\Scripts\\python.exe tools\\verification\\_verify_v601.py
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core import image_ai  # noqa: E402

RESULTS: list[dict] = []
RATIO = 720.0 / 1080.0


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def ratio_ok(widget, tol: float = 0.03) -> tuple[bool, str]:
    w, h = widget.width(), widget.height()
    if h <= 0 or w <= 0:
        return False, f"{w}x{h}"
    r = w / float(h)
    return abs(r - RATIO) <= tol, f"{w}x{h} ratio={r:.3f}"


def core_checks() -> None:
    s = image_ai.api_status()
    check("YL1API 默认端点/鉴权/探针符合 Vidu 文档",
          s["YL1API"]["base_url"] == "https://api.vidu.com/ent/v2"
          and s["YL1API"]["auth"] == "token"
          and s["YL1API"]["probe_path"] == "/subjects",
          f"{s['YL1API']['base_url']} / {s['YL1API']['auth']} / {s['YL1API']['probe_path']}")
    check("YL2API 默认端点/鉴权符合 Gemini 文档",
          s["YL2API"]["base_url"] == "https://generativelanguage.googleapis.com/v1beta"
          and s["YL2API"]["auth"] == "x-goog-api-key",
          f"{s['YL2API']['base_url']} / {s['YL2API']['auth']}")
    check("YL3API 默认端点/鉴权符合 OpenAI 文档",
          s["YL3API"]["base_url"] == "https://api.openai.com/v1"
          and s["YL3API"]["auth"] == "bearer",
          f"{s['YL3API']['base_url']} / {s['YL3API']['auth']}")
    # v6.2.3：新增 YL4API（alibaba / Alibaba MaaS，OpenAI 兼容）
    check("YL4API 默认端点/鉴权/探针为 Alibaba MaaS",
          isinstance(s.get("YL4API"), dict)
          and s["YL4API"]["base_url"] == "https://maas-api.antdigital.com/v1"
          and s["YL4API"]["provider"] == "alibaba"
          and s["YL4API"]["auth"] == "bearer"
          and s["YL4API"]["probe_path"] == "/models",
          f"{s.get('YL4API', {}).get('base_url')} / {s.get('YL4API', {}).get('auth')} / "
          f"{s.get('YL4API', {}).get('probe_path')}")
    from app.core.settings import settings
    flags = dict(settings.get("image_ai_api_verified", {}) or {})
    flags["YL1API"] = True
    settings.set("image_ai_api_verified", flags)
    check("无密钥时 verified 为真也不算激活", not image_ai.is_api_activated("YL1API"))
    settings.set("image_ai_api_verified", {k: False for k in flags})


def ui_checks() -> None:
    from app.ui.common import MediaCard
    from app.ui.main_window import MainWindow
    from app.ui.theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    win = MainWindow()
    win.resize(1440, 900)
    win.show()
    app.processEvents()

    # ---- 问题 1：AR 确认合成按钮 ----
    win.navigate("ar")
    app.processEvents()
    ar = win.page_ar
    check("AR 有「确认合成」按钮且默认禁用",
          ar.btn_run.text() == "确认合成" and not ar.btn_run.isEnabled(), ar.btn_run.text())
    check("AR 不再有自动触发入口 _maybe_auto_run", not hasattr(ar, "_maybe_auto_run"))
    src = str(ROOT / "assets" / "demo" / "source_face.jpg")
    tgt = str(ROOT / "assets" / "demo" / "target_group.jpg")
    ar.set_source(src)
    app.processEvents()
    check("只选身份源照片时按钮仍禁用", not ar.btn_run.isEnabled(), ar.auto_hint.text()[:40])
    check("选素材不会自动开始合成", ar._runner is None)
    ar.set_target(tgt)
    app.processEvents()
    t0 = time.time()
    while ar._analyzer is not None and time.time() - t0 < 60:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    check("素材选完 + 识别完成后仍不自动开始合成", ar._runner is None)
    check("识别完成后「确认合成」变为可用",
          ar.btn_run.isEnabled() and ar.btn_run.text() == "确认合成", ar.auto_hint.text()[:50])

    # ---- 问题 2：2:3 画布 ----
    win.navigate("ai")
    app.processEvents()
    app.processEvents()
    ai = win.page_ai
    ok, d = ratio_ok(ai.prev_source)
    check("AI 参考照片预览本身是 2:3 画布", ok, d)
    # v6.3.0 断言漂移修订：v6.2 紧凑左栏把缩略图从 120×180 收到 56×84（仍为 2:3）。
    # 原断言锁死 120×180 已过时；改为“2:3 比例 + 不超过旧尺寸”，仍然守住设计约束。
    _bw, _bh = ai.prev_source_box.width(), ai.prev_source_box.height()
    check("AI 参考照片盒子为 2:3 紧凑缩略（≤120×180）",
          _bh > 0 and abs(_bw / float(_bh) - RATIO) <= 0.03 and _bw <= 120 and _bh <= 180,
          f"{_bw}x{_bh}")
    ok, d = ratio_ok(ai.stage_preview.canvas_input)
    check("AI 最终效果窗口（输入素材）是 2:3 画布", ok, d)
    ai.stage_preview.tabs.setCurrentIndex(2)
    app.processEvents()
    app.processEvents()
    ok, d = ratio_ok(ai.stage_preview.canvas_output)
    check("AI 最终效果窗口（最终输出）是 2:3 画布", ok, d)
    ai.stage_preview.tabs.setCurrentIndex(0)
    app.processEvents()
    ok, d = ratio_ok(ai.target_thumb)
    check("AI 目标首帧缩略是 2:3 画布", ok, d)

    win.navigate("ar")
    app.processEvents()
    app.processEvents()
    for attr in ("source_view", "target_view"):
        # v6.3.0 断言漂移修订：v6.2.2 起 AR 身份源/目标画布改为 fill=True 铺满舞台，
        # 不再套 2:3（见 media_view.CanvasBox 文档）。断言改为校验“铺满模式”，
        # 而不是继续要求 2:3 比例。
        _view = getattr(ar, attr)
        _box = getattr(ar, f"{attr}_box", None)
        _filled = bool(_view.stage_fill()) and bool(getattr(_box, "_fill", False))
        check(f"AR {attr} 为铺满舞台画布（不套 2:3）", _filled,
              f"stage_fill={_view.stage_fill()} fill={getattr(_box, '_fill', None)}")
    for idx, attr in ((0, "preview_view"), (1, "out_view")):
        ar.stage_panel.tabs.setCurrentIndex(idx)
        app.processEvents()
        app.processEvents()
        ok, d = ratio_ok(getattr(ar, attr))
        check(f"AR {attr} 是 2:3 画布", ok, d)
    ar.stage_panel.tabs.setCurrentIndex(0)
    app.processEvents()

    win.navigate("camera")
    app.processEvents()
    app.processEvents()
    cam = win.page_camera
    for attr in ("source_view", "target_thumb"):
        ok, d = ratio_ok(getattr(cam, attr))
        check(f"摄像头 {attr} 是 2:3 画布", ok, d)
    for idx, attr in ((0, "canvas"), (1, "target_view")):
        cam.stage_panel.tabs.setCurrentIndex(idx)
        app.processEvents()
        app.processEvents()
        ok, d = ratio_ok(getattr(cam, attr))
        check(f"摄像头 {attr} 是 2:3 画布", ok, d)
    cam.stage_panel.tabs.setCurrentIndex(0)
    app.processEvents()

    card = MediaCard("x", "素材", "meta")
    check("素材卡片缩略图为 2:3（120×180）",
          (card.thumb_label.width(), card.thumb_label.height()) == (120, 180),
          f"{card.thumb_label.width()}x{card.thumb_label.height()}")

    # ---- 问题 4：三栏 / 布局 ----
    win.navigate("ai")
    app.processEvents()
    ai = win.page_ai
    check("AI 页有右栏容器（做图 AI 选择 + 方案反馈）",
          hasattr(ai, "right_body") and ai.right_body.layout().count() >= 2,
          ai.right_body.layout().count())
    ai._apply_three_col(False)
    app.processEvents()
    # v6.3.0 断言漂移修订：窄屏不再把右栏直接塞进 rail_layout，而是并入左栏
    # 第二个页签（rail_tabs / ai_tab_lay），避免左栏无限变长。断言随之改为校验页签归属。
    check("窄屏：右栏并入左栏页签、右栏滚动区隐藏",
          ai.ai_tab_lay.indexOf(ai.right_body) >= 0
          and not ai.shell.right_scroll.isVisible(),
          f"tab_idx={ai.ai_tab_lay.indexOf(ai.right_body)}")
    ai._apply_three_col(True)
    app.processEvents()
    check("宽屏：右栏回到右栏滚动区",
          ai.shell.right_lay.indexOf(ai.right_body) >= 0
          and ai.rail_layout.indexOf(ai.right_body) < 0,
          f"right_idx={ai.shell.right_lay.indexOf(ai.right_body)}")
    import app.ui.layout_tokens as T
    # v6.3.0 断言漂移修订：三栏阈值由 1020 调整为 1340（宽屏三栏需要更多可用宽度）。
    # 断言不再锁死具体数字，而是校验“常量存在且落在窗口最小/默认宽度之间”。
    check("三栏阈值常量存在且落在窗口宽度区间",
          isinstance(T.STUDIO_THREE_COL_W, int)
          and T.WINDOW_MIN_W <= T.STUDIO_THREE_COL_W <= T.WINDOW_DEFAULT_W,
          T.STUDIO_THREE_COL_W)
    ai._apply_three_col(False)
    win.close()
    app.processEvents()


def main() -> int:
    core_checks()
    ui_checks()
    total = sum(1 for r in RESULTS if r["ok"])
    print(f"\n{total}/{len(RESULTS)} 项通过")
    out = ROOT / "Cache" / "verify" / "v601_verify.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), "utf-8")
    return 0 if total == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
