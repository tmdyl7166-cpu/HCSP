import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, r"d:\A\HCSP")

from PySide6.QtWidgets import QApplication, QScrollArea

from app.ui import theme
from app.ui.main_window import MainWindow


def spin(app, n=6):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


def main():
    app = QApplication(sys.argv)
    theme.apply_theme(app)
    win = MainWindow()
    win.show()
    win._license_collapsed = True
    win._refresh_license_bar()
    spin(app, 20)

    for w, h in [(1280, 680), (1440, 900)]:
        win.resize(w, h)
        spin(app, 20)
        print(f"\n===== window {w}x{h} =====")
        for key in ["overview", "ai", "ar", "outputs", "camera"]:
            win.navigate(key)
            spin(app, 30)
            page = win.stack.currentWidget()
            print(f"-- {key}: page={page.width()}x{page.height()}")
            for sc in page.findChildren(QScrollArea):
                if not sc.isVisibleTo(page):
                    continue
                vp = sc.viewport()
                wdg = sc.widget()
                vb = sc.verticalScrollBar()
                print(f"   {sc.objectName() or sc.parent().objectName() or 'scroll'}:"
                      f" scroll={sc.width()}x{sc.height()}"
                      f" viewport={vp.width()}x{vp.height()}"
                      f" widget={wdg.width() if wdg else 0}x{wdg.height() if wdg else 0}"
                      f" vmax={vb.maximum() if vb else '-'}"
                      f" vbar_vis={vb.isVisible() if vb else '-'}")
    win.close()
    app.quit()


if __name__ == "__main__":
    main()
