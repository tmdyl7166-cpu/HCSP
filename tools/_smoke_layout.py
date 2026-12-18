from __future__ import annotations
import os, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication
from app.ui.main_window import MainWindow
from app.ui.theme import apply_theme

app = QApplication([])
apply_theme(app)
win = MainWindow()
win.resize(1440, 900)
win.show()
for size in ((900, 680), (1024, 680), (1440, 900), (1920, 1080)):
    win.resize(*size)
    for _ in range(10):
        app.processEvents()
    for key in ("ai", "ar", "camera"):
        win.navigate(key)
        for _ in range(10):
            app.processEvents()
        page = win.stack.currentWidget()
        sh = page.shell
        if key == "ai":
            canvas = page.prev_target
        elif key == "ar":
            canvas = page.preview_view
        else:
            canvas = page.canvas
        print(size, key,
              "page", page.width(), page.height(),
              "shell", sh.width(), sh.height(),
              "compact", sh.compact,
              "rail_w", sh.rail_scroll.width(),
              "stage", sh.stage.width(), sh.stage.height(),
              "canvas", canvas.width(), canvas.height(),
              "vscroll", sh.scroll.verticalScrollBar().maximum())
win.close()
