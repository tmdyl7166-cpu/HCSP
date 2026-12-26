"""AR 自动合成真实回归（v6.0.0）：选来源/目标 → 自动合成 → 默认优化增强 → 结果呈现。"""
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
from app.core.error_log import note_swallowed

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.media import probe  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def main() -> int:
    _stub_message_boxes()
    app = QApplication(sys.argv)
    apply_theme(app)
    win = MainWindow()
    win.resize(1600, 1000)
    win.show()
    app.processEvents()
    win.navigate("ar")
    app.processEvents()
    page = win.page_ar
    # v6.0.0：3 个窗口 + 全自动流程，无手动识别/合成/AI 优化控件
    check("AR 页无手动识别/优化控件",
          not hasattr(page, "btn_detect") and not hasattr(page, "ai_check")
          and not hasattr(page, "ai_opt_btn"))
    check("AR 页有「确认合成」按钮（v6.0.1）",
          hasattr(page, "btn_run") and page.btn_run.text() == "确认合成",
          getattr(getattr(page, "btn_run", None), "text", lambda: "缺失")())
    check("AR 页 3 个窗口卡片存在",
          all(x is not None for x in (page.source_view, page.target_view, page.out_view)))
    src = str(ROOT / "assets" / "demo" / "source_face.jpg")
    tgt = str(ROOT / "assets" / "demo" / "target_group.jpg")
    page.set_source(src)
    page.set_target(tgt)
    app.processEvents()
    t_an = time.time()
    while page._analyzer is not None and time.time() - t_an < 120:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    check("选好素材后不会自动开始合成（需确认）", page._runner is None)
    check("识别完成后「确认合成」可用",
          page.btn_run.isEnabled() and page.btn_run.text() == "确认合成",
          page.auto_hint.text()[:60])
    page.btn_run.click()
    app.processEvents()
    t0 = time.time()
    while page._runner is not None and time.time() - t0 < 180:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    res = page._result or {}
    out = str(res.get("output") or "")
    check("AR 自动合成完成", bool(out) and Path(out).exists(),
          f"{time.time() - t0:.1f}s / {out}")
    # 默认优化增强：合成后自动跑，不需要用户勾选
    t1 = time.time()
    while page._opt_worker is not None and time.time() - t1 < 240:
        app.processEvents()
        time.sleep(0.05)
    app.processEvents()
    check("AR 默认优化增强已执行", bool(page._opt_result), page.ai_note.text()[:80])
    pm = page.out_view.pixmap()
    check("AR 结果画框显示完整横图",
          not pm.isNull() and pm.width() == 1600 and pm.height() == 900
          and page.out_view.fit_mode() == "fit",
          f"{pm.width()}×{pm.height()} / {page.out_view.fit_mode()}")
    check("AR 完成后切到最终合成照片", page.stage_panel.tabs.currentIndex() == 1,
          str(page.stage_panel.tabs.currentIndex()))
    check("AR 进度到 100", page.progress.value() == 100, str(page.progress.value()))
    stages = {}
    if res.get("pipeline"):
        try:
            data = json.loads(Path(res["pipeline"]).read_text(encoding="utf-8"))
            stages = {s.get("stage"): s.get("outputs") or {} for s in data.get("stages") or []}
        except Exception as exc:
            note_swallowed('tools/verification/_verify_ar_manual.py:94 main', exc)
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
    except Exception as exc:
        note_swallowed('tools/verification/_verify_ar_manual.py:108 main', exc)
    try:
        page = getattr(win, "page_ar", None)
        if page is not None:
            for attr in ("_runner", "_opt_worker", "_analyzer"):
                w = getattr(page, attr, None)
                if w is not None:
                    try:
                        w.quit()
                    except Exception as exc:
                        note_swallowed('tools/verification/_verify_ar_manual.py:118 main', exc)
                    try:
                        w.wait(5000)
                    except Exception as exc:
                        note_swallowed('tools/verification/_verify_ar_manual.py:122 main', exc)
                    setattr(page, attr, None)
    except Exception as exc:
        note_swallowed('tools/verification/_verify_ar_manual.py:125 main', exc)
    try:
        win.close()
    except Exception as exc:
        note_swallowed('tools/verification/_verify_ar_manual.py:129 main', exc)
    return 0 if total == len(RESULTS) else 1



def _stub_message_boxes() -> None:
    """离屏自测：把模态弹窗改成打印，避免自动化被挂住。"""
    from PySide6.QtWidgets import QMessageBox
    def _info(*args, **kwargs):
        print("[弹窗·信息]", args[1:3] if len(args) > 1 else args)
        return QMessageBox.StandardButton.Ok
    def _warn(*args, **kwargs):
        print("[弹窗·警告]", args[1:3] if len(args) > 1 else args)
        return QMessageBox.StandardButton.Ok
    def _ask(*args, **kwargs):
        print("[弹窗·询问]", args[1:3] if len(args) > 1 else args)
        return QMessageBox.StandardButton.Yes
    QMessageBox.information = staticmethod(_info)
    QMessageBox.warning = staticmethod(_warn)
    QMessageBox.critical = staticmethod(_warn)
    QMessageBox.question = staticmethod(_ask)

if __name__ == "__main__":
    sys.exit(main())
