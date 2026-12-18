"""场景切换检测测试：突变触发、静止不误报、reset 清空历史。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from perf_baseline import make_parser, save_result  # noqa: E402

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.core.scene_change import SceneChangeDetector  # noqa: E402


def main() -> int:
    args = make_parser("场景切换检测测试").parse_args()
    checks = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(("PASS" if ok else "FAIL"), name, detail)

    det = SceneChangeDetector(threshold=28.0)
    black = np.zeros((480, 640), dtype=np.uint8)
    white = np.full((480, 640), 255, dtype=np.uint8)

    c1, d1 = det.detect(black)
    check("首帧建立基准", c1 and d1 == 0.0, f"changed={c1} diff={d1}")
    c2, d2 = det.detect(white)
    check("黑→白判定切换", c2 and d2 >= 28.0, f"diff={d2:.1f}")
    c3, d3 = det.detect(white.copy())
    check("静止画面不误报", not c3 and d3 < 28.0, f"diff={d3:.1f}")
    # 轻微噪声不应触发
    noisy = cv2.GaussianBlur(white, (3, 3), 0)
    c4, d4 = det.detect(noisy)
    check("轻微变化不触发", not c4, f"diff={d4:.1f}")
    # reset 后重新建立基准
    det.reset()
    c5, _ = det.detect(black)
    check("reset 后首帧重新建基准", c5)
    check("切换计数正确", det.change_count >= 1, f"count={det.change_count}")

    ok = all(c["pass"] for c in checks)
    save_result("scene_change", {"checks": checks, "pass": ok},
                args.report, args.save_baseline)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())