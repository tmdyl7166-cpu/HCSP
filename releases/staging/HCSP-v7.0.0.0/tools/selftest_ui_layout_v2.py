"""工作台布局 v5.2.0 自检：主舞台尺寸、左栏宽度、断点与播放条收放。

用法：python tools/selftest_ui_layout_v2.py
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

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QBoxLayout, QScrollArea, QSizePolicy  # noqa: E402

from app.ui import layout_tokens as T  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    RESULTS.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def main() -> int:
    print("工作台布局 v5.2.0 自检")
    print("-" * 56)
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    win = MainWindow()
    win.resize(1440, 900)
    win.show()

    expected = {
        # key: (左栏参考宽, 舞台最小宽, 画框最小高 at 1024/1440/1920)
        # v6.2：左栏按页面可用宽比例 clamp（T.rail_width），不再写死像素
        "ai": (340, 500, (260, 360, 520)),
        "ar": (340, 500, (300, 480, 620)),
        "camera": (340, 500, (300, 480, 620)),
    }
    canvases = {
        "ai": lambda p: p.prev_target,
        "ar": lambda p: p.preview_view,
        "camera": lambda p: p.canvas,
    }
    for key in ("ai", "ar", "camera"):
        win.navigate(key)
        for _ in range(8):
            app.processEvents()
        page = win.stack.currentWidget()
        shell = page.shell
        check(f"{key} 使用 StudioShell 三区布局", shell is not None,
              type(page).__name__)
        if shell is None:
            continue
        check(f"{key} 左栏内部滚动、横向不溢出",
              shell.rail_scroll.horizontalScrollBarPolicy()
              == Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
              shell.rail_scroll.horizontalScrollBarPolicy())
        check(f"{key} 主舞台可扩展", shell.stage.sizePolicy().verticalPolicy()
              == QSizePolicy.Policy.Expanding,
              shell.stage.sizePolicy().verticalPolicy())
        # 断点强制切换：只改方向，不移动控件
        shell.set_compact(True)
        app.processEvents()
        check(f"{key} 窄屏改为上下排列",
              shell._body_layout.direction() == QBoxLayout.Direction.TopToBottom,
              shell._body_layout.direction())
        shell.set_compact(False)
        app.processEvents()
        check(f"{key} 宽屏恢复左右排列",
              shell._body_layout.direction() == QBoxLayout.Direction.LeftToRight,
              shell._body_layout.direction())

    for w, h in ((1024, 680), (1440, 900), (1920, 1080)):
        win.resize(w, h)
        for _ in range(10):
            app.processEvents()
        for key in ("ai", "ar", "camera"):
            win.navigate(key)
            for _ in range(10):
                app.processEvents()
            page = win.stack.currentWidget()
            shell = page.shell
            canvas = canvases[key](page)
            rail_w, stage_min_w, heights = expected[key]
            avail = shell.available_width()
            want_rail = T.rail_width(avail)
            if getattr(shell, "three_col", False):
                want_rail = min(want_rail, 320)
            check(f"{key} {w}×{h} 左栏宽度 ≈{want_rail}",
                  abs(shell.rail_scroll.width() - want_rail) <= 4,
                  f"got={shell.rail_scroll.width()}")
            check(f"{key} {w}×{h} 舞台宽度 ≥ {stage_min_w}", shell.stage.width() >= stage_min_w,
                  f"stage={shell.stage.width()}")
            idx = 0 if w <= 1024 else 1 if w <= 1440 else 2
            min_h = heights[idx]
            check(f"{key} {w}×{h} 主画框高度 ≥ {min_h}", canvas.height() >= min_h,
                  f"canvas={canvas.width()}×{canvas.height()}")
            check(f"{key} {w}×{h} 无页面级滚动区",
                  shell.findChild(QScrollArea, "StudioScroll") is None,
                  shell.findChildren(QScrollArea).__len__())
            if key == "ai":
                # 窄舞台先收起倍速/缩放/音量，保证时间标签可读
                hidden = (page.stage_preview.speed.isHidden()
                          and page.stage_preview.zoom.isHidden())
                check(f"ai {w}×{h} 窄舞台播放条收放正确",
                      hidden == (page.stage_preview.width() < 760),
                      f"width={page.stage_preview.width()} hidden={hidden}")

    # 参数面板默认收起；宽屏不抢舞台（清掉本机历史手动状态，只测默认策略）
    win._inspector_manual = False
    win._inspector_hidden = True
    win.resize(1440, 900)
    app.processEvents()
    win._apply_responsive_layout()
    app.processEvents()
    win.navigate("ai")
    app.processEvents()
    check("1440 宽时参数面板默认收起", not win.inspector.isVisible(),
          f"visible={win.inspector.isVisible()}")
    win.resize(1920, 1080)
    app.processEvents()
    win._apply_responsive_layout()
    app.processEvents()
    win.navigate("ai")
    app.processEvents()
    check("1920 宽时参数面板不自动展开", not win.inspector.isVisible(),
          f"visible={win.inspector.isVisible()} width={win.width()}")
    win._inspector_hidden = False
    win._apply_inspector_state()
    app.processEvents()
    check("手动打开参数面板可见", win.inspector.isVisible(),
          f"visible={win.inspector.isVisible()}")
    win._inspector_hidden = True
    win._apply_inspector_state()
    app.processEvents()

    win.close()
    app.processEvents()
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(RESULTS)} 通过")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
