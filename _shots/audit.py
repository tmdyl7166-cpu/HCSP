import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, r"d:\A\HCSP")

from PySide6.QtWidgets import QApplication, QScrollArea, QTabWidget

from app.ui import theme
from app.ui.main_window import MainWindow


def spin(app, n=6):
    for _ in range(n):
        app.processEvents()


def main():
    app = QApplication(sys.argv)
    theme.apply_theme(app)
    win = MainWindow()
    win.show()
    win._license_collapsed = True
    win._refresh_license_bar()
    spin(app)

    for w, h in [(1280, 680), (1366, 728), (1440, 900), (1920, 1032)]:
        win.resize(w, h)
        spin(app)
        print(f"\n===== window {w}x{h} =====")
        print("stack size", win.stack.width(), win.stack.height(),
              "| sidebar", win.side_bar.width(),
              "| content mode", "compact" if win._nav_compact else "full")
        for key in ["overview", "ai", "ar", "outputs", "camera", "settings"]:
            win.navigate(key)
            spin(app, 10)
            page = win.stack.currentWidget()
            scrolls = []
            for sc in page.findChildren(QScrollArea):
                vb = sc.verticalScrollBar()
                if sc.isVisibleTo(page) and vb is not None:
                    scrolls.append(
                        f"{sc.objectName() or sc.parent().objectName() or 'scroll'}"
                        f"(vis={sc.width()}x{sc.height()},need={vb.maximum()})")
            print(f"{key:9s} page={page.width()}x{page.height()} "
                  f"minHintH={page.minimumSizeHint().height()} "
                  f"minHintW={page.minimumSizeHint().width()} "
                  f"| vscrolls: {', '.join(scrolls) if scrolls else 'none'}")
    win.close()
    app.quit()


if __name__ == "__main__":
    main()
