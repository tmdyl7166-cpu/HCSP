"""v6.0.0 验收自检：逐项核对 docs/v6/v6.0.0_final_state.md §10 验收标准。

覆盖：
1. 版本号（APP_VERSION / version_*.txt / 状态栏）；
2. Ollama 彻底移除（文件删除、无残留导入）；
3. 基础分析 AI：llama.cpp + Qwen3-VL-2B 预设与自动安装入口；
4. 作图 AI：7 个选项（4 API + 3 本地，v6.2.3 起含 YL4API）、密钥不落明文、本地模型配置检测与校验；
5. AI 自动合成工作台：5 个窗口、无手动人物勾选、方案反馈与确认流程；
6. AR 自动合成：3 个窗口、无手动识别/合成/AI 优化元素、自动流程；
7. 系统设置：无 Ollama 卡片，有 llama.cpp 卡与作图 AI 配置卡；
8. 模型中心：三个页签、API 与本地模型行；
9. 项目概览 / 虚拟摄像头：保持可用；
10. 布局：卡片不超出左栏、不被压缩。

运行：.venv\\Scripts\\python.exe tools\\verification\\_verify_v600.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from app.core.settings import settings  # noqa: E402

RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def core_checks() -> None:
    from app.core import ai_presets, hardware, image_ai, model_download, paths

    ver_tuple = tuple(int(x) for x in paths.APP_VERSION.split(".")[:3])
    check("APP_VERSION ≥ 6.0.0", ver_tuple >= (6, 0, 0), paths.APP_VERSION)
    for name in ("version_app.txt", "version_installer.txt", "version_uninstaller.txt"):
        text = (ROOT / "packaging" / name).read_text("utf-8")
        check(f"{name} 版本与 APP_VERSION 一致",
              f"({paths.APP_VERSION.replace('.', ', ')}, 0)" in text
              and f"'{paths.APP_VERSION}.0'" in text, paths.APP_VERSION)

    check("ollama_client.py 已删除", not (ROOT / "app" / "ai" / "ollama_client.py").exists())
    check("ollama_service.py 已删除", not (ROOT / "app" / "core" / "ollama_service.py").exists())
    leftovers = []
    for base in ("app", "installer"):
        for p in (ROOT / base).rglob("*.py"):
            if "__pycache__" in p.parts:
                continue
            for line in p.read_text("utf-8", "ignore").splitlines():
                s = line.strip()
                if (s.startswith(("from ", "import ")) and
                        ("ollama_client" in s or "ollama_service" in s) and
                        "llama_cpp_client" not in s):
                    leftovers.append(f"{p.name}: {s}")
    check("无 Ollama 导入残留", not leftovers, "；".join(leftovers[:3]))

    from app.ai import llama_cpp_client
    ok, msg = llama_cpp_client.available()
    check("基础分析 AI 提供 available()", isinstance(ok, bool) and bool(msg), msg)
    check("provider 固定 llama.cpp", llama_cpp_client.provider() == "llama.cpp",
          llama_cpp_client.provider())
    check("llama.cpp 提供自动安装入口",
          callable(getattr(llama_cpp_client, "ensure_installed", None)))
    mp = str(llama_cpp_client.QWEN3_VL_2B_PATH)
    check("模型路径在 Models/llama", "Models" in mp and "llama" in mp, mp)

    check("基础分析预设唯一（Qwen3-VL-2B）",
          len(ai_presets.PRESETS) == 1 and ai_presets.PRESETS[0].tag == "qwen3-vl-2b",
          [p.tag for p in ai_presets.PRESETS])
    a = ai_presets.assess(ai_presets.PRESETS[0], hardware.detect(), free_gb=20.0,
                          os_name="Windows-10")
    check("预设可评估", bool(a.title and a.detail), f"{a.level}/{a.title}")
    check("预设推荐返回 Qwen3-VL-2B", ai_presets.recommend().name == "Qwen3-VL-2B")

    check("作图 AI：4 个 API 类型（v6.2.3 起含 YL4API）",
          [x.key for x in image_ai.api_types()] == ["YL1API", "YL2API", "YL3API", "YL4API"],
          [x.key for x in image_ai.api_types()])
    check("作图 AI：3 个本地类型",
          [x.key for x in image_ai.local_types()] == ["本地YL模型1", "本地YL模型2", "本地YL模型3"],
          [x.key for x in image_ai.local_types()])
    ok_r, msg_r = image_ai.readiness("YL1API")
    check("未填写密钥时 API 未就绪", (not ok_r) and "密钥" in msg_r, msg_r)
    ok_bad, msg_bad = image_ai.activate_api("YL1API", "")
    check("空密钥不能激活", not ok_bad and "密钥" in msg_bad, msg_bad)
    check("未激活不写明文密钥",
          not str(settings.get("image_ai_y1_api_key", "") or "").startswith("sk-"), "")
    for key in ("本地YL模型1", "本地YL模型2", "本地YL模型3"):
        chk = model_download.hardware_check(key)
        check(f"{key} 配置提示可生成",
              bool(chk.get("detail")) and "最低" in chk["detail"], chk.get("title", ""))
        ok_v, msg_v = model_download.verify(key)
        check(f"{key} 未安装时校验不通过", not ok_v, msg_v[:60])
    data = settings.data if hasattr(settings, "data") else {}
    for k in ("ai_engine", "ai_analysis_model", "ai_analysis_installed",
              "ai_analysis_auto_install", "image_ai_type", "image_ai_selected",
              "image_ai_y1_api_key", "image_ai_api_activated",
              "image_ai_local_model_installed", "image_ai_local_model_path"):
        check(f"设置字段 {k} 存在", k in data, "")


def ui_checks() -> None:
    from PySide6.QtWidgets import QScrollArea

    from app.ui.common import Card
    from app.ui.main_window import MainWindow, NAV
    from app.ui.theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    win = MainWindow()
    win.resize(1440, 900)
    win.show()
    app.processEvents()

    check("主入口 6 个且顺序符合 v6",
          [t for _, t in NAV] == ["项目概览", "AI 自动合成工作台", "AR 自动合成",
                                  "成果内容", "虚拟摄像头", "系统设置"],
          [t for _, t in NAV])
    from app.core.paths import APP_VERSION as _APP_VER
    check("状态栏版本与 APP_VERSION 一致", win.status_version.text() == f"v{_APP_VER}",
          win.status_version.text())

    win.navigate("ai")
    app.processEvents()
    ai = win.page_ai
    texts = [x.text() for x in ai.findChildren(QLabel)]
    need = ("参考照片添加识别窗口", "文字描述输入窗口", "做图 AI 选择列表",
            "生成方案反馈", "最终效果窗口")
    check("AI 页 5 个窗口齐全", all(any(t == x for t in texts) for x in need),
          " / ".join(x for x in need if not any(t == x for t in texts)) or "ok")
    check("AI 页 4 个 API 选项 + 3 个本地选项",
          len(ai.ai_type_buttons) == 4 and len(ai.ai_local_buttons) == 3,
          f"{list(ai.ai_type_buttons)} / {list(ai.ai_local_buttons)}")
    check("AI 页无手动人物勾选", not ai.person_checks, len(ai.person_checks))
    check("AI 页有 API 密钥输入（密码态）",
          ai.api_key_edit.echoMode() == ai.api_key_edit.EchoMode.Password)
    check("AI 页初始主按钮为「生成方案」", ai.btn_run.text() == "生成方案", ai.btn_run.text())
    check("AI 页有方案反馈与最终效果",
          all(hasattr(ai, n) for n in ("plan_human", "plan_view", "res_text", "stage_preview")))

    win.navigate("ar")
    app.processEvents()
    ar = win.page_ar
    ar_texts = [x.text() for x in ar.findChildren(QLabel)]
    need_ar = ("身份源照片选择窗口", "目标图片/视频选择窗口", "最终合成照片窗口")
    check("AR 页 3 个窗口齐全", all(any(t == x for t in ar_texts) for x in need_ar),
          " / ".join(x for x in need_ar if not any(t == x for t in ar_texts)) or "ok")
    check("AR 页已移除手动元素（识别按钮/AI优化勾选）",
          not hasattr(ar, "btn_detect") and not hasattr(ar, "ai_check")
          and not hasattr(ar, "ai_opt_btn"),
          f"detect={hasattr(ar, 'btn_detect')} opt={hasattr(ar, 'ai_opt_btn')}")
    check("AR 页有「确认合成」按钮（v6.0.1 需求）",
          hasattr(ar, "btn_run") and ar.btn_run.text() == "确认合成"
          and not ar.btn_run.isEnabled(),
          getattr(getattr(ar, "btn_run", None), "text", lambda: "缺失")())
    check("AR 页自动流程入口存在",
          callable(getattr(ar, "run_auto", None)) and callable(getattr(ar, "detect_persons", None)))
    check("AR 页默认优化增强入口存在", callable(getattr(ar, "run_optimize", None)))

    win.navigate("settings")
    app.processEvents()
    st = win.page_settings
    st_texts = [x.text() for x in st.findChildren(QLabel)]
    check("设置页无 Ollama 卡片", not hasattr(st, "ollama_card")
          and not any(t.startswith("AI 本机模型运行时（Ollama）") for t in st_texts)
          and not any("Ollama 下载页" in t for t in st_texts),
          " / ".join(t for t in st_texts if "Ollama 下载页" in t)[:80])
    check("设置页有基础分析 AI 卡片",
          any("基础分析 AI（llama.cpp）" == t for t in st_texts), "")
    check("设置页有作图 AI 配置卡片", any("作图 AI 配置" == t for t in st_texts), "")
    st._refresh_image_ai_card()
    app.processEvents()
    check("设置页刷新作图 AI 卡片不崩溃", st.image_ai_body.count() > 0,
          st.image_ai_body.count())

    from app.ui.model_center import ModelCenterDialog
    dlg = ModelCenterDialog(win)
    check("模型中心 3 个页签", dlg.tabs.count() == 3,
          [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())])
    check("模型中心作图 AI 行齐全（v6.2.3 起 4 API + 3 本地）",
          len(dlg.api_rows) == 4 and len(dlg.local_rows) == 3,
          f"{list(dlg.api_rows)} / {list(dlg.local_rows)}")
    check("模型中心密钥默认脱敏",
          dlg.api_key_edit.echoMode() == dlg.api_key_edit.EchoMode.Password)
    dlg.close()

    for width, height in ((1440, 900), (1120, 720)):
        win.resize(width, height)
        app.processEvents()
        for key in ("overview", "ai", "ar", "outputs", "camera", "settings"):
            win.navigate(key)
            app.processEvents()
            app.processEvents()
            page = win.stack.currentWidget()
            area = page.findChild(QScrollArea)
            # v6.2.0 起 overview / outputs 使用 FitPage（无页面级 QScrollArea），
            # 不存在滚动区即视为不横向裁切；页面裁切由 selftest_no_scroll 覆盖。
            hmax = area.horizontalScrollBar().maximum() if area else 0
            check(f"{key} 不横向裁切（{width}×{height}）", hmax == 0, f"hscroll={hmax}")
            squeezed = [c for c in page.findChildren(Card)
                        if c.isVisible() and c.height() + 1 < c.minimumSizeHint().height()]
            check(f"{key} 卡片不被压缩（{width}×{height}）", not squeezed,
                  f"{[(c.height(), c.minimumSizeHint().height()) for c in squeezed]}")

    win.resize(1440, 900)
    win.navigate("ai")
    app.processEvents()
    app.processEvents()
    ai = win.page_ai
    rail_cards = [c for c in ai.rail.findChildren(Card) if c.isVisible()]
    rail_w = ai.rail.width()
    too_wide = [(c.width(), rail_w) for c in rail_cards if c.width() > rail_w + 2]
    check("AI 左栏卡片宽度不超过左栏", not too_wide, f"{too_wide} rail={rail_w}")

    win.close()
    app.processEvents()


def main() -> int:
    core_checks()
    ui_checks()
    total = sum(1 for r in RESULTS if r["ok"])
    print(f"\n{total}/{len(RESULTS)} 项通过")
    out = ROOT / "Cache" / "verify" / "v600_verify.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), "utf-8")
    return 0 if total == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
