"""AI 一键处理页的端到端自检：走真实界面、真实线程、真实引擎。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SHOT = ROOT / "Cache" / "shots" / "14_AI处理完成.png"
RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def main() -> int:
    _stub_message_boxes()
    app = QApplication(sys.argv)
    apply_theme(app)
    win = MainWindow(authorized=True)
    win.resize(1600, 1000)
    win.show()
    QApplication.processEvents()

    page = win.page_ai
    win.navigate("ai")
    QApplication.processEvents()

    page.row_source.set_value(str(ROOT / "assets" / "demo" / "source_face.jpg"))
    page.row_target.set_value(str(ROOT / "assets" / "demo" / "target_group.jpg"))
    page.req.setText("把这张照片里的人换到合影里所有人脸上，自然一点")
    page.chk_ai.setChecked(True)
    QApplication.processEvents()

    t0 = time.time()
    # 问题 2：第一次点击只预览方案，不执行；改阈值/羽化后第二次才确认执行
    page.btn_run.click()
    QApplication.processEvents()
    while page._preview_worker and page._preview_worker.isRunning() and time.time() - t0 < 400:
        QApplication.processEvents()
        time.sleep(0.05)
    QApplication.processEvents()
    check("方案预览已生成", bool(page._preview), page.plan_view.toPlainText()[:40])
    check("预览阶段未启动执行线程", not (page._worker and page._worker.isRunning())
          and page._ai_job is None, "")
    check("可读方案解释需求", "我理解的需求" in page.plan_human.text(),
          page.plan_human.text()[:40])
    check("预览可改阈值/羽化", page.spin_threshold.isEnabled() and page.spin_feather.isEnabled(),
          f"{page.spin_threshold.value()} / {page.spin_feather.value()}")
    from app.core import image_ai
    from app.core.settings import settings
    from app.core.support import button_guard_reset
    image_ai.readiness = lambda key: (True, "测试桩：本地 YL 模型 1 已就绪")
    prev_kind, prev_key = image_ai.selected()
    try:
        image_ai.set_selected("local", "本地YL模型1")
        page.spin_threshold.setValue(0.42)
        page.spin_feather.setValue(0.30)
        # 方案就绪后显式展示的「开始合成」按钮才提交真实执行；btn_run 此时是“重新生成方案”
        check("方案就绪后展示开始合成按钮",
              page.btn_execute.isVisible() and page.btn_execute.isEnabled(),
              page.btn_execute.text())
        _src_t, _tgt_t, _ = page._effective_inputs()
        check("预览 key 与当前输入一致",
              page._preview_key == page._preview_signature(_src_t, _tgt_t), "")
        button_guard_reset("ai_start")
        page.btn_execute.click()
        QApplication.processEvents()
        # 执行已进入统一队列；适配器会在轮到它时才创建 _worker
        while (not page._result) and (not page._ai_job or
                                      page._ai_job.status not in ("已完成", "失败", "已取消")) \
                and time.time() - t0 < 400:
            QApplication.processEvents()
            time.sleep(0.05)
        QApplication.processEvents()
        for _ in range(40):
            if page._result or (page._ai_job and page._ai_job.status in ("失败", "已取消")):
                break
            QApplication.processEvents()
            time.sleep(0.05)
    finally:
        settings.set("image_ai_type", prev_kind)
        settings.set("image_ai_selected", prev_key)

    res = page._result or {}
    check("界面流程结束", bool(res), f"{time.time() - t0:.1f}s")
    check("执行计划采用预览改参", (res.get("plan_doc") or {}).get("threshold") == 0.42,
          f"threshold={(res.get('plan_doc') or {}).get('threshold')}")
    check("产出图片存在", bool(res.get("output")) and Path(res["output"]).exists(),
          str(res.get("output")))
    check("产出报告存在", bool(res.get("report")) and Path(res["report"]).exists(),
          str(res.get("report")))
    q = res.get("quality") or {}
    check("质量结论通过", q.get("verdict") == "pass",
          f"{q.get('verdict')} 相似度 {q.get('identity_best')}")
    check("界面显示方案", "方案" in page.plan_view.toPlainText(),
          page.plan_view.toPlainText().splitlines()[:1])
    check("界面显示进度 100", page.bar.value() == 100, str(page.bar.value()))
    check("结果预览已生成",
          bool(page.res_img.pixmap()) and not page.res_img.pixmap().isNull(),
          f"visible={page.res_img.isVisible()}")
    text = page.res_text.full_text() if hasattr(page.res_text, "full_text") else page.res_text.text()
    check("结果区不暴露内部路径", "pipeline_" not in text and "D:\\" not in text,
          text.splitlines()[:3])
    check("界面提供报告入口", page.btn_report.isEnabled(), page.btn_report.text())
    check("界面显示定向返工", "定向返工" in text, "")
    status_text = (page.status.full_text() if hasattr(page.status, "full_text")
                   else page.status.text())
    check("结果检查显示通过", status_text.find("输出检查通过") >= 0, status_text)
    check("诊断按钮可用", page.btn_diag.isEnabled(), page.btn_diag.text())
    win.page_outputs.refresh()
    out = res.get("output", "")
    names = [win.page_outputs.table.item(r, 2).text()
             for r in range(win.page_outputs.table.rowCount())]
    check("成果进入输出历史", Path(out).name in names, f"历史 {len(names)} 条")

    if hasattr(page, "reset_scroll"):
        page.reset_scroll()
    QApplication.processEvents()
    SHOT.parent.mkdir(parents=True, exist_ok=True)
    pixmap = page.grab()
    saved = (not pixmap.isNull()) and pixmap.save(str(SHOT))
    check("页面截图保存", bool(saved and SHOT.exists() and SHOT.stat().st_size > 0), str(SHOT))

    total = sum(1 for r in RESULTS if r["ok"])
    print(f"\n{total}/{len(RESULTS)} 项通过")
    win.close()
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

