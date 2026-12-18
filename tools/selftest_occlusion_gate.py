"""换脸遮挡门禁测试：合成肤色脸 vs 下半脸遮挡脸，验证门禁判定与开关。

不依赖换脸模型：直接验证 occlusion.analyze_face 评分与 SwapEngine 门禁配置，
以及 settings 配置键的读写一致性。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from perf_baseline import make_parser, save_result  # noqa: E402

import numpy as np  # noqa: E402

from app.core import occlusion  # noqa: E402
from app.core.settings import settings  # noqa: E402
from app.core.swap import SwapEngine  # noqa: E402

SKIN_BGR = (140, 170, 220)      # YCbCr 落在肤色区间
COVER_BGR = (200, 60, 60)       # 深蓝遮挡物（口罩/手代理），非肤色


def _face_frame(occluded: bool) -> tuple[np.ndarray, list, np.ndarray]:
    frame = np.full((300, 300, 3), 40, dtype=np.uint8)
    frame[50:250, 50:250] = SKIN_BGR
    if occluded:
        frame[150:250, 50:250] = COVER_BGR  # 下半脸遮挡
    box = [50.0, 50.0, 200.0, 200.0]
    lm = np.array([[110, 110], [190, 110], [150, 150],
                   [120, 185], [180, 185]], dtype=np.float32)
    return frame, box, lm


def main() -> int:
    args = make_parser("换脸遮挡门禁测试").parse_args()
    checks = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(("PASS" if ok else "FAIL"), name, detail)

    clean_frame, box, lm = _face_frame(False)
    occ_frame, _, _ = _face_frame(True)
    clean = occlusion.analyze_face(clean_frame, box, lm, 0.9)
    occ = occlusion.analyze_face(occ_frame, box, lm, 0.9)
    check("无遮挡脸评分低", float(clean["score"]) < 0.45,
          f"score={clean['score']}")
    check("下半脸遮挡评分高", float(occ["score"]) >= 0.45,
          f"score={occ['score']} types={occ.get('types')}")

    eng = SwapEngine()
    eng.set_occlusion_gate(True, 0.45)
    check("门禁开关生效", eng._occlusion_gate_enabled
          and abs(eng._occlusion_threshold - 0.45) < 1e-6)
    eng.set_occlusion_gate(False, 0.9)
    check("门禁可关闭", not eng._occlusion_gate_enabled)
    eng.set_occlusion_gate(True, 5.0)  # 越界钳制
    check("阈值钳制到 0-1", 0.0 <= eng._occlusion_threshold <= 1.0,
          f"threshold={eng._occlusion_threshold}")
    check("门禁跳过计数可查询", isinstance(eng.occlusion_skip_count, int))

    check("settings 配置键存在",
          settings.get("occlusion_gate_enabled") is not None
          and settings.get("occlusion_threshold") is not None)

    # 门禁决策逻辑（与 _swap_impl 中一致）：遮挡分 >= 阈值 → 跳过
    threshold = 0.45
    check("遮挡脸会被门禁跳过", float(occ["score"]) >= threshold)
    check("干净脸不会被门禁跳过", float(clean["score"]) < threshold)

    ok = all(c["pass"] for c in checks)
    save_result("occlusion_gate", {"checks": checks, "pass": ok,
                                   "clean_score": clean["score"],
                                   "occluded_score": occ["score"]},
                args.report, args.save_baseline)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())