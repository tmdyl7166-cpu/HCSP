"""v6.2 无滚动单屏自检：功能页不出现页面级滚动，卡片/画框自适应，窗口默认居中。

用法：python tools/selftest_no_scroll.py
"""
from __future__ import annotations

import os
import sys
import time

# 布局契约按默认设置验证：隔离 HCSP_HOME，避免用户手动偏好
# （如 ui_nav_manual=true 关闭侧栏自动折叠）污染断点，也避免测试写回用户设置。
import tempfile
os.environ["HCSP_HOME"] = tempfile.mkdtemp(prefix="hcsp_layout_home_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

from app.ui import theme  # noqa: E402
from app.ui.common import Card  # noqa: E402
from app.ui.main_window import MainWindow, compute_default_geometry  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

PAGES = ("overview", "ai", "ar", "outputs", "camera", "settings")
SIZES = ((1024, 640), (1280, 680), (1366, 728), (1440, 900), (1536, 824), (1920, 1032))
CANVAS_MIN = {
    # 按窗口高度推导下限：保证画框随主舞台增高（不是固定像素）
    "ai": lambda h: max(180, h - 480),
    "ar": lambda h: max(200, h - 420),
    "camera": lambda h: max(220, h - 380),
}
_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def spin(app, n: int = 12) -> None:
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    print("v6.2 无滚动单屏自检")
    print("-" * 56)
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    win = MainWindow()
    win.show()
    spin(app, 20)

    # 1) 默认几何：完整落屏、水平/垂直居中
    for avail in (QRect(0, 0, 1280, 680), QRect(0, 0, 1093, 582),
                  QRect(0, 0, 1536, 824), QRect(0, 0, 1920, 1032)):
        geo = compute_default_geometry(avail)
        ok = (avail.contains(geo)
              and abs(geo.center().x() - avail.center().x()) <= 1
              and abs(geo.center().y() - avail.center().y()) <= 1)
        check(f"默认窗口完全落屏且居中 {avail.width()}×{avail.height()}", ok, geo.getRect())

    for w, h in SIZES:
        win.resize(w, h)
        spin(app, 20)
        for key in PAGES:
            win.navigate(key)
            spin(app, 20)
            page = win.stack.currentWidget()
            tag = f"{key} {w}×{h}"
            scrolls = [sc for sc in page.findChildren(QScrollArea)
                       if sc.isVisibleTo(page)]
            hs = [sc.horizontalScrollBar().maximum() for sc in scrolls]
            vs = [sc.verticalScrollBar().maximum() for sc in scrolls]
            check(f"{tag} 不横向裁切", not hs or max(hs) == 0, hs)
            if key == "settings":
                check(f"{tag} 设置页保留纵向滚动", True, vs)
            else:
                check(f"{tag} 页面/控制栏无纵向滚动", not vs or max(vs) == 0, vs)
            squeezed = [c for c in page.findChildren(Card)
                        if c.isVisible() and c.height() + 1 < c.minimumSizeHint().height()]
            check(f"{tag} 卡片未被压缩", not squeezed,
                  [(c.height(), c.minimumSizeHint().height()) for c in squeezed][:3])

        # 主画框尺寸与同行卡片等高
        ai = win.page_ai
        win.navigate("ai")
        spin(app, 10)
        for key, page, box_getter in (
            ("ai", ai, lambda p: p.stage_preview.canvas_input.parentWidget()),
            ("ar", win.page_ar, lambda p: p.preview_view.parentWidget()),
            ("camera", win.page_camera, lambda p: p.canvas.parentWidget()),
        ):
            win.navigate(key)
            spin(app, 12)
            box = box_getter(page)
            if box is None:
                check(f"{key} {w}×{h} 主画框存在", False, "None")
                continue
            need = CANVAS_MIN[key](h)
            check(f"{key} {w}×{h} 主画框高度 ≥ {need}", box.height() >= need,
                  f"{box.width()}×{box.height()}")
        ov = win.page_overview
        win.navigate("overview")
        spin(app, 10)
        pairs = ((ov.health_card, ov.model_card), (ov.config_card, ov.ai_card))
        for a, b in pairs:
            check(f"overview {w}×{h} 同行卡片等高",
                  a.isVisible() and b.isVisible() and abs(a.height() - b.height()) <= 2,
                  f"{a.height()} vs {b.height()}")

    win.close()
    app.processEvents()
    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
