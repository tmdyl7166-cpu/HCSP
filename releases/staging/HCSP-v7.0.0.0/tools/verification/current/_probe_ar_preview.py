"""临时探针：离屏验证 AR 视频预览循环是否真的在推进帧。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui.ar_page import ArPage  # noqa: E402


class DummyMW:
    project = None
    scene = None

    def status_message(self, *_a, **_k) -> None:
        pass


def main() -> int:
    video = ROOT / "_verify_20261212" / "assets" / "target_audio.mp4"
    if not video.exists():
        print("SKIP 缺少测试视频")
        return 0
    app = QApplication([])
    page = ArPage(DummyMW())
    page.resize(1200, 800)
    page._start_preview_loop(str(video))
    samples: list[tuple[str, float, float]] = []

    def grab() -> None:
        frame = page.preview_view._frame
        if frame is None:
            samples.append(("none", 0.0, 0.0))
        else:
            import hashlib
            digest = hashlib.md5(np.ascontiguousarray(frame).tobytes()).hexdigest()[:12]
            samples.append((digest, float(np.mean(frame)), float(np.std(frame))))

    QTimer.singleShot(300, grab)
    QTimer.singleShot(900, grab)
    QTimer.singleShot(1800, grab)
    QTimer.singleShot(2200, app.quit)
    app.exec()
    page._stop_preview_loop()
    print("samples:", [(d, round(a, 2), round(b, 2)) for d, a, b in samples])
    uniq = {s[0] for s in samples}
    print(f"unique frames: {len(uniq)}")
    print("PASS 预览帧在变化" if len(uniq) > 1 else "FAIL 预览停在首帧")
    return 0 if len(uniq) > 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())