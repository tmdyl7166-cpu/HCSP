# -*- coding: utf-8 -*-
"""Phase F 探针：离屏启动主窗口（临时 HCSP_HOME 沙箱 + 只读 Models 联接），核对
- 侧边栏导航项与顺序；
- 6 个一级页面逐一切换是否可正常显示（类名 / 标题 / 异常）；
- 首页概览四块指标是否来自真实系统巡检（非占位 / 非固定数字）；
- 设置页中的 API 配置卡片条目是否实际存在。
只读：不导出、不改真实 Settings。运行：.venv\\Scripts\\python.exe reports\\archive_phaseF\\_probe_phase_f.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="hcsp_phase_f_")
os.environ["HCSP_HOME"] = HOME
os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_REAL_MODELS = ROOT / "Models"
if _REAL_MODELS.is_dir():
    subprocess.run(["cmd", "/c", "mklink", "/J", str(Path(HOME) / "Models"), str(_REAL_MODELS)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from tools import make_demo  # noqa: E402
from app.ui.main_window import MainWindow, NAV  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402


def pump(sec: float = 0.3) -> None:
    t0 = time.time()
    while time.time() - t0 < sec:
        QApplication.processEvents()
        time.sleep(0.02)


def tile_texts(tile) -> list[str]:
    return [w.text() for w in tile.findChildren(QLabel) if w.text().strip()]


def main() -> int:
    make_demo.main()
    app = QApplication(sys.argv)
    apply_theme(app)
    win = MainWindow()
    win.resize(1500, 950)
    win.show()
    pump(0.5)
    out: dict = {"nav_compact_at_1500": bool(win._nav_compact),
                 "nav": [win.nav.item(i).text() for i in range(win.nav.count())],
                 "nav_expected": [t for _k, t in NAV], "pages": [], "overview": {},
                 "settings_api_labels": []}
    if win._nav_compact:
        win._toggle_nav_compact()
        pump(0.2)
    out["nav_expanded"] = [win.nav.item(i).text() for i in range(win.nav.count())]

    for key, text in NAV:
        err = ""
        try:
            win.navigate(key)
            pump(0.35)
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
        cur = win.stack.currentWidget()
        out["pages"].append({"key": key, "text": text, "widget": type(cur).__name__,
                             "visible": bool(cur.isVisible()) if cur else False,
                             "error": err, "stack_index": win.stack.currentIndex()})

    # 首页真实巡检
    win.navigate("overview")
    if win._health_worker is not None and win._health_worker.isRunning():
        win._health_worker.wait(8000)
    pump(0.6)
    if not win._last_health:
        win._health_tick()
        for _ in range(40):
            pump(0.25)
            if win._last_health:
                break
    pump(0.3)
    ov = win.page_overview
    try:
        ov.refresh()
        pump(0.2)
    except Exception as exc:  # noqa: BLE001
        out["overview"]["refresh_error"] = str(exc)
    snap = win._last_health or {}
    out["overview"] = {
        "health_snapshot": {k: snap.get(k) for k in ("level", "time", "cpu_percent", "cpu_count",
                                                     "disk_free_gb", "models", "queue", "issues")},
        "memory": snap.get("memory"), "cache": snap.get("cache"),
        "tiles": {"level": tile_texts(ov.tile_level), "cpu": tile_texts(ov.tile_cpu),
                  "mem": tile_texts(ov.tile_mem), "disk": tile_texts(ov.tile_disk)},
        "config_cells": [w.text() for w in ov.config_card.findChildren(QLabel) if w.text().strip()][:20],
        "model_rows": [w.text() for w in ov.model_card.findChildren(QLabel) if w.text().strip()][:20],
    }

    # 设置页 API 卡片
    win.navigate("settings")
    pump(0.6)
    labels = [w.text() for w in win.page_settings.findChildren(QLabel)
              if w.text().strip() and ("API" in w.text() or "YL" in w.text())]
    out["settings_api_labels"] = labels[:20]
    out["settings_api_label_count"] = len(labels)

    # 设置页所有分组标题（用于核对设置项落地）
    try:
        from app.ui.pages_extra import SettingsPage
        out["settings_class"] = SettingsPage.__name__
    except Exception:  # noqa: BLE001
        pass
    win.hide()
    try:
        win.page_camera.shutdown() if hasattr(win.page_camera, "shutdown") else None
    except Exception:  # noqa: BLE001
        pass
    print(json.dumps(out, ensure_ascii=False, indent=2))
    # 直接退出进程，避免后台巡检/预热线程在析构阶段拖住退出
    os._exit(0)


if __name__ == "__main__":
    main()