"""批量生成界面截图（离屏渲染）。

用法：.venv\\Scripts\\python.exe -m tools.shots [--out Cache\\shots]
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.paths import APP_ROOT, ensure_dirs  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

PAGES = [
    ("overview", "01_项目概览"),
    ("scenes", "02_场景管理"),
    ("sources", "03_来源素材"),
    ("targets", "04_目标素材"),
    ("persons", "05_人物管理"),
    ("workspace", "06_合成工作区_视频"),
    ("camera", "07_实时摄像头"),
    ("tasks", "08_任务队列"),
    ("outputs", "09_输出中心"),
    ("settings", "10_系统设置"),
]


def pump(ms: int) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(APP_ROOT / "Cache" / "shots"))
    parser.add_argument("--size", default="1600x1000")
    args = parser.parse_args()
    ensure_dirs()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    app = QApplication(sys.argv)
    apply_theme(app)
    win = MainWindow()
    w, h = args.size.lower().split("x")
    win.resize(int(w), int(h))
    win.show()
    pump(900)

    # 视频场景用于工作区截图
    for scene in win.project.scenes if win.project else []:
        if scene.mode == "video":
            win.activate_scene(scene.id)
            break
    pump(500)

    for key, name in PAGES:
        win.navigate(key)
        pump(450)
        path = out_dir / f"{name}.png"
        win.grab().save(str(path))
        print(f"OK {path}")

    # 图片场景工作区
    for scene in win.project.scenes if win.project else []:
        if scene.mode == "image":
            win.activate_scene(scene.id)
            break
    win.navigate("workspace")
    pump(600)
    path = out_dir / "11_合成工作区_图片.png"
    win.grab().save(str(path))
    print(f"OK {path}")

    # 原始对比标签页
    win.preview.tabs.setCurrentIndex(3)
    pump(400)
    path = out_dir / "12_原始对比.png"
    win.grab().save(str(path))
    print(f"OK {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
