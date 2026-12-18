"""时域平滑测试：静止人脸抖动抑制、低置信度更强平滑、reset/丢失清理。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from perf_baseline import make_parser, save_result  # noqa: E402

import numpy as np  # noqa: E402

from app.core.temporal_smoothing import FaceSmoother, MultiFaceSmoother  # noqa: E402


def _lm(cx: float, cy: float) -> np.ndarray:
    return np.array([[cx - 15, cy - 10], [cx + 15, cy - 10], [cx, cy],
                     [cx - 10, cy + 15], [cx + 10, cy + 15]], dtype=np.float32)


def main() -> int:
    args = make_parser("时域平滑测试").parse_args()
    checks = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(("PASS" if ok else "FAIL"), name, detail)

    rng = np.random.default_rng(42)
    # 静止人脸 + ±3px 检测噪声：平滑后波动应显著小于输入
    s = FaceSmoother(alpha=0.75)
    raw_xs, smooth_xs = [], []
    for _ in range(60):
        jitter = float(rng.uniform(-3, 3))
        x = 100.0 + jitter
        raw_xs.append(x)
        box, lm = s.update((x, 100.0, 50.0, 50.0), _lm(x + 25, 125), score=0.9)
        smooth_xs.append(box[0])
    raw_std = float(np.std(raw_xs[10:]))
    smooth_std = float(np.std(smooth_xs[10:]))
    check("抖动抑制（标准差下降≥40%）", smooth_std < raw_std * 0.6,
          f"raw_std={raw_std:.2f} smooth_std={smooth_std:.2f}")

    # 低置信度时更依赖历史（波动更小）
    s2 = FaceSmoother(alpha=0.75, low_conf_alpha=0.95)
    xs2 = []
    for _ in range(60):
        x = 100.0 + float(rng.uniform(-3, 3))
        box, _ = s2.update((x, 100.0, 50.0, 50.0), _lm(x + 25, 125), score=0.2)
        xs2.append(box[0])
    check("低置信度平滑更强", float(np.std(xs2[10:])) < smooth_std,
          f"low_conf_std={float(np.std(xs2[10:])):.2f}")

    # alpha=0 直通（关闭平滑）
    s0 = FaceSmoother(alpha=0.0)
    s0.update((100.0, 100.0, 50.0, 50.0), _lm(125, 125), 0.9)
    box, _ = s0.update((110.0, 100.0, 50.0, 50.0), _lm(135, 125), 0.9)
    check("alpha=0 直通无平滑", abs(box[0] - 110.0) < 1e-3, f"x={box[0]}")

    # MultiFace：不同 track 独立、丢失清理
    ms = MultiFaceSmoother(max_lost_frames=3)
    ms.update(0, (100.0, 100.0, 50.0, 50.0), _lm(125, 125), 0.9)
    ms.update(1, (300.0, 100.0, 50.0, 50.0), _lm(325, 125), 0.9)
    b0 = ms.get(0)
    b1 = ms.get(1)
    check("多 track 独立", b0 is not None and b1 is not None
          and abs(b0[0][0] - 100.0) < 1 and abs(b1[0][0] - 300.0) < 1)
    for _ in range(4):  # max_lost_frames=3，第 4 次丢失才“超过”阈值
        gone = ms.mark_lost(1)
    check("丢失超阈值判定移除", gone)
    ms.remove(1)
    check("移除后 get 返回 None", ms.get(1) is None)
    ms.reset()
    check("reset 清空全部", ms.get(0) is None)

    ok = all(c["pass"] for c in checks)
    save_result("temporal_smoothing", {"checks": checks, "pass": ok,
                                       "raw_std": round(raw_std, 3),
                                       "smooth_std": round(smooth_std, 3)},
                args.report, args.save_baseline)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())