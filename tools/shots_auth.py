"""生成授权窗口截图（不触发真实授权写入）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from app.ui.activation_dialog import ActivationDialog
from app.ui.theme import apply_theme


def main() -> None:
    out = ROOT / "docs" / "assets" / "activation.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    apply_theme(app)
    dlg = ActivationDialog()
    dlg.show()
    app.processEvents()
    dlg.grab().save(str(out))
    print(f"screenshot saved: {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
