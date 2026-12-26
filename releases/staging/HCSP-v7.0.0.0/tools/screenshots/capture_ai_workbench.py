"""生成“跨设备自动推荐”验收截图。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.model_center import ModelCenterDialog  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402


def pump(app: QApplication, ms: int = 500) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    out = Path(ROOT) / "Cache" / "shots_auto"
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    win = MainWindow()
    win.resize(1600, 1000)
    win.show()
    pump(app, 700)
    win.navigate("settings")
    settings = win.page_settings
    settings.refresh()
    pump(app, 500)
    area = settings.findChild(QScrollArea)
    if area:
        area.verticalScrollBar().setValue(settings.device_card.y())
        pump(app, 300)
    p1 = out / "01_设置_按电脑推荐AI方案.png"
    win.grab().save(str(p1))
    print(f"OK {p1}")
    p3 = out / "03_电脑能力卡.png"
    settings.device_card.grab().save(str(p3))
    print(f"OK {p3}")

    dlg = ModelCenterDialog(win)
    dlg.resize(1000, 760)
    dlg.show()
    pump(app, 400)
    p2 = out / "02_模型中心_自动推荐.png"
    dlg.grab().save(str(p2))
    print(f"OK {p2}")
    dlg.close()
    win.close()
    app.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
