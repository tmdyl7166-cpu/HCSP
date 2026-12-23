"""布局落地自检：文字裁切 / 名称-控件成对 / 控件底色 / 画框占位文字。

用可机检的几何与像素断言覆盖四类历史缺陷，不依赖人眼看截图：
1. QLabel 文字被裁（含换行标签的纵向裁切）；
2. 字段名称与控件分家（field_pair 的间距必须是 8px，名称必须放得下）；
3. 控件底色丢失（主按钮/卡片实际渲染像素必须等于主题色）；
4. 空画框占位文字超出画框（自动降字号后仍放不下即失败）。

用法：python tools/selftest_layout_fit.py
"""
from __future__ import annotations

import os
# 布局契约按默认设置验证：隔离 HCSP_HOME，避免用户手动偏好
# （如 ui_nav_manual=true 关闭侧栏自动折叠）污染断点，也避免测试写回用户设置。
import tempfile
os.environ["HCSP_HOME"] = tempfile.mkdtemp(prefix="hcsp_layout_home_")
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontMetrics, Qt as GuiQt  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QHBoxLayout, QLabel, QPushButton, QScrollArea, QWidget,
)

from app.ui import theme  # noqa: E402
from app.ui.common import Card  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.media_view import FrameCanvas  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

PAGES = ("overview", "ai", "ar", "outputs", "camera", "settings")
SIZES = ((1024, 680), (1120, 720), (1294, 771), (1440, 900), (1920, 1080))
_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def rgb(color: str) -> int:
    return QColor(color).rgb() & 0xFFFFFF


def clipped_labels(page: QWidget) -> list:
    """返回文字放不下自身矩形的标签（富文本标签跳过，避免误判）。"""
    bad = []
    wrap = int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap)
    for lb in page.findChildren(QLabel):
        text = lb.text()
        if not lb.isVisible() or not text or lb.width() <= 0:
            continue
        if GuiQt.mightBeRichText(text):   # 富文本按纯文本量宽会误判
            continue
        fm = QFontMetrics(lb.font())
        if lb.wordWrap():
            need = fm.boundingRect(QRect(0, 0, lb.width(), 100000), wrap, text).height()
            if need > lb.height() + 1:
                bad.append((text[:20], f"{lb.width()}x{lb.height()} need_h={need}"))
        else:
            need = fm.horizontalAdvance(text)
            if need > lb.width() + 1:
                bad.append((text[:20], f"w={lb.width()} need_w={need}"))
    return bad


def field_pairs(page: QWidget) -> tuple[list, int]:
    """检查 field_pair：名称定宽、名称与控件间距 8px、名称文字放得下。"""
    bad, total = [], 0
    for host in page.findChildren(QWidget):
        lay = host.layout()
        if not isinstance(lay, QHBoxLayout) or lay.count() < 2 or not host.isVisible():
            continue
        first = lay.itemAt(0).widget()
        second = lay.itemAt(1).widget()
        if not isinstance(first, QLabel) or second is None:
            continue
        if first.minimumWidth() != first.maximumWidth() or first.maximumWidth() <= 0:
            continue
        total += 1
        gap = second.x() - (first.x() + first.width())
        need = QFontMetrics(first.font()).horizontalAdvance(first.text())
        if gap != 8 or need > first.width() + 1:
            bad.append((first.text(), f"gap={gap} w={first.width()} need_w={need}"))
    return bad, total


def button_fill(page: QWidget) -> list:
    """主按钮必须真的画出底色（曾经只剩一圈蓝框）。"""
    bad = []
    for b in page.findChildren(QPushButton):
        if b.objectName() != "Primary" or not b.isVisible():
            continue
        img = b.grab().toImage()
        if img.width() < 12 or img.height() < 10:
            continue
        want = rgb("#6C8BFF" if b.isEnabled() else theme.ACCENT_DIM)
        got = img.pixelColor(6, img.height() // 2).rgb() & 0xFFFFFF
        if got != want:
            bad.append((b.text(), f"#{got:06X} != #{want:06X}"))
    return bad


def card_fill(page: QWidget) -> list:
    """卡片必须画出面板底色（widget 级透明样式表曾把它抹掉）。"""
    bad = []
    allowed = {rgb(theme.PANEL_2), rgb("#16203A")}
    for c in page.findChildren(Card):
        if not c.isVisible() or c.width() < 40 or c.height() < 24:
            continue
        img = c.grab().toImage()
        got = img.pixelColor(img.width() // 2, 4).rgb() & 0xFFFFFF
        if got not in allowed:
            bad.append((f"{c.width()}x{c.height()}", f"#{got:06X}"))
    return bad


def placeholder_fit(page: QWidget) -> list:
    """空画框占位文字：按 _draw_placeholder 的降字号规则算一遍，必须放得下。"""
    bad = []
    flags = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
    for cv in page.findChildren(FrameCanvas):
        if not cv.isVisible() or not cv.pixmap().isNull():
            continue
        text = cv._placeholder or ""      # 占位文案无公开 getter，自检直接读
        box = cv.rect().adjusted(24, 16, -24, -16)
        if not text or box.width() <= 8 or box.height() <= 8:
            continue
        size = 11
        while size > 8:
            need = QFontMetrics(QFont(theme.FONT_FAMILY, size)).boundingRect(box, flags, text)
            if need.width() <= box.width() and need.height() <= box.height():
                break
            size -= 1
        need = QFontMetrics(QFont(theme.FONT_FAMILY, size)).boundingRect(box, flags, text)
        if need.width() > box.width() or need.height() > box.height():
            bad.append((text[:16], f"box={box.width()}x{box.height()} "
                                   f"need={need.width()}x{need.height()} size={size}"))
    return bad


def main() -> int:
    print("布局落地自检（文字裁切 / 字段成对 / 控件底色 / 占位文字）")
    print("-" * 56)
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    win = MainWindow()
    win.show()
    pairs_total = 0
    for width, height in SIZES:
        win.resize(width, height)
        app.processEvents()
        for key in PAGES:
            win.navigate(key)
            for _ in range(6):
                app.processEvents()
            page = win.stack.currentWidget()
            tag = f"{key} {width}×{height}"
            area = page.findChild(QScrollArea)
            hmax = area.horizontalScrollBar().maximum() if area else 0
            check(f"{tag} 不横向裁切", hmax == 0, f"hscroll={hmax}")
            bad = clipped_labels(page)
            check(f"{tag} 标签文字无裁切", not bad, bad[:4])
            bad, total = field_pairs(page)
            pairs_total += total
            check(f"{tag} 名称与控件成对紧贴", not bad, f"{total} 对 {bad[:4]}")
            bad = button_fill(page)
            check(f"{tag} 主按钮底色已绘制", not bad, bad[:4])
            bad = card_fill(page)
            check(f"{tag} 卡片底色已绘制", not bad, bad[:4])
            bad = placeholder_fit(page)
            check(f"{tag} 画框占位文字放得下", not bad, bad[:4])
    check("字段成对检查确实覆盖到了控件", pairs_total > 0, f"{pairs_total} 对")
    win.close()
    app.processEvents()
    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())