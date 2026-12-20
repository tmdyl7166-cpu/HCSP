import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, r"d:\A\HCSP")

from PySide6.QtWidgets import QApplication, QWidget, QLabel, QScrollArea

from app.ui import theme
from app.ui.main_window import MainWindow


def spin(app, n=6):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


def dump(app, page, key):
    print(f"\n## {key}")
    for name in ("source_card", "target_card", "out_card", "stage_panel",
                 "ref_card", "need_card", "ai_select_card", "plan_card",
                 "sources_card", "source_card", "target_card"):
        w = getattr(page, name, None)
        if w is None:
            continue
        print(f" {name}: {w.width()}x{w.height()} hint={w.sizeHint().width()}x{w.sizeHint().height()}"
              f" min={w.minimumSizeHint().width()}x{w.minimumSizeHint().height()}"
              f" visible={w.isVisible()}")
        lay = w.layout()
        if lay is not None:
            print(f"    layout min={lay.minimumSize().width()}x{lay.minimumSize().height()}"
                  f" hfw={lay.hasHeightForWidth()} totalHFW={lay.totalHeightForWidth(max(1, w.width()))}")
        for lb in w.findChildren(QLabel):
            if lb.isVisibleTo(page) and lb.wordWrap():
                print(f"    wrapLabel '{lb.text()[:18]}' h={lb.height()}"
                      f" hint={lb.sizeHint().width()}x{lb.sizeHint().height()}"
                      f" min={lb.minimumSizeHint().width()}x{lb.minimumSizeHint().height()}"
                      f" hfw={lb.heightForWidth(max(1, lb.width())) if lb.hasHeightForWidth() else '-'}")


def main():
    app = QApplication(sys.argv)
    theme.apply_theme(app)
    win = MainWindow()
    win.show()
    win._license_collapsed = True
    win._refresh_license_bar()
    spin(app, 20)
    win.resize(1440, 900)
    spin(app, 20)
    for key in ("ai", "ar", "camera"):
        win.navigate(key)
        spin(app, 30)
        dump(app, win.stack.currentWidget(), key)
    win.close()
    app.quit()


if __name__ == "__main__":
    main()
