"""AR 手动合成真实回归：选来源/目标 → 合成 → 结果呈现。"""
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

from app.core.media import probe  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def main() -> int:
    app = QApplication(sys.argv)
    apply_theme(app)
    win = MainWindow()
    win.resize(1600, 1000)
    win.show()
    app.processEvents()
    win.navigate("ar")
    app.processEvents()
    page = win.page_ar
    src = str(ROOT / "assets" / "demo" / "source_face.jpg")
    tgt = str(ROOT / "assets" / "demo" / "target_group.jpg")
    page._source_path = src
    page._target_path = tgt
    page._target_info = probe(tgt)
    page.ai_check.setChecked(False)
    page._show_source_headshot(src)
    page._show_image(page.target_view, tgt)
    page._show_image(page.preview_view, tgt)
    app.processEvents()

    page.run_manual()
    app.processEvents()
    t0 = time.time()
    while page._runner is not None and time.time() - t0 < 180:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    res = page._result or {}
    out = str(res.get("output") or "")
    check("AR 手动合成完成", bool(out) and Path(out).exists(),
          f"{time.time() - t0:.1f}s / {out}")
    pm = page.out_view.pixmap()
    check("AR 结果画框显示完整横图",
          not pm.isNull() and pm.width() == 1600 and pm.height() == 900
          and page.out_view.fit_mode() == "fit",
          f"{pm.width()}×{pm.height()} / {page.out_view.fit_mode()}")
    check("AR 完成后切到合成结果", page.stage_panel.tabs.currentIndex() == 1,
          str(page.stage_panel.tabs.currentIndex()))
    check("AR 进度到 100", page.progress.value() == 100, str(page.progress.value()))
    stages = {}
    if res.get("pipeline"):
        try:
            data = json.loads(Path(res["pipeline"]).read_text(encoding="utf-8"))
            stages = {s.get("stage"): s.get("outputs") or {} for s in data.get("stages") or []}
        except Exception:
            pass
    check("AR 多人图执行全部人脸（5/5）",
          int((stages.get("swap") or {}).get("faces") or 0) == 5,
          f"swap={stages.get('swap')}")

    total = sum(1 for r in RESULTS if r["ok"])
    print(f"\n{total}/{len(RESULTS)} 项通过")
    (ROOT / "Cache" / "_verify_ar_manual.json").write_text(
        json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    # 关窗前：清脏（避免模态框挂起）并等待 AR 页 worker 结束（避免 0xC0000409）。
    try:
        if getattr(win, "project", None) is not None:
            win.project.dirty = False
    except Exception:
        pass
    try:
        page = getattr(win, "page_ar", None)
        if page is not None:
            for attr in ("_runner", "_opt_worker", "_analyzer"):
                w = getattr(page, attr, None)
                if w is not None:
                    try:
                        w.quit()
                    except Exception:
                        pass
                    try:
                        w.wait(5000)
                    except Exception:
                        pass
                    setattr(page, attr, None)
    except Exception:
        pass
    try:
        win.close()
    except Exception:
        pass
    return 0 if total == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
