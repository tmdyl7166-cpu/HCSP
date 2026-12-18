"""修复模型横向对比：同一张脸分别用 GFPGAN / CodeFormer / GPEN 修复，输出清晰度与耗时。

用法：
    python -m tools.bench_restore_quality              # 对比 versions.json 里所有修复版本
    python -m tools.bench_restore_quality --keep        # 保持最后切换的版本
    python -m tools.bench_restore_quality --fidelity 0.4

产物：Cache/restore_<版本>.jpg（原图见 assets/demo/target_group.jpg）
"""
from __future__ import annotations

import sys
import time

import cv2
import numpy as np

from app.core.media import imread_unicode, imwrite_unicode
from app.core.model_manager import manager as model_manager
from app.core.paths import ASSETS_DIR, CACHE_DIR


def _sharp(image: np.ndarray, face) -> float:
    x, y, w, h = [int(round(v)) for v in face.box]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(image.shape[1], x + w), min(image.shape[0], y + h)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return 0.0
    gray = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def main(argv: list[str] | None = None) -> int:
    from app.core.settings import settings
    from app.core.swap import SwapEngine

    args = list(argv if argv is not None else sys.argv[1:])
    keep = "--keep" in args
    if "--fidelity" in args:
        i = args.index("--fidelity")
        settings.set("restore_fidelity", float(args[i + 1]))

    src = ASSETS_DIR / "demo" / "target_group.jpg"
    if not src.exists():
        print("缺少演示素材 assets/demo/target_group.jpg")
        return 1
    eng = SwapEngine()
    if not eng.ensure_loaded():
        print(f"引擎未就绪：{eng.status.detail}")
        return 2
    image = imread_unicode(str(src))
    faces = eng.detect(image)
    if not faces:
        print("目标图没有检测到人脸")
        return 3
    original = (model_manager.current("gfpgan") or "v1")
    versions = [str(v.get("version")) for v in model_manager.versions("gfpgan")]
    print(f"目标 {image.shape[1]}×{image.shape[0]}，{len(faces)} 张脸；"
          f"待测修复版本 {versions}\n")
    base = _sharp(image, faces[0])
    print(f"{'版本':<20} {'规格':<14} {'耗时':>7} {'清晰度':>9}  产出")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    for ver in versions:
        res = model_manager.swap_model("gfpgan", ver)
        if not res.get("ok"):
            print(f"{ver:<20} {'切换失败':<14} {res.get('message')}")
            continue
        spec = eng.restore_spec()
        # 预热一次（含会话加载）；否则第一行会把 5 秒的加载时间算进推理耗时
        try:
            eng._restore_one(image, faces[0].landmark, strength=1.0)
        except Exception as exc:
            print(f"{ver:<20} {'预热失败':<14} {exc}")
            continue
        t0 = time.time()
        try:
            fixed = eng._restore_one(image, faces[0].landmark, strength=1.0)
        except Exception as exc:
            print(f"{ver:<20} {'推理失败':<14} {exc}")
            continue
        dt = time.time() - t0
        out = CACHE_DIR / f"restore_{ver}.jpg"
        imwrite_unicode(out, fixed, quality=95)
        sharp = _sharp(fixed, faces[0])
        label = (spec.display if spec else "?") + f" {spec.size}px" if spec else "?"
        print(f"{ver:<20} {label:<14} {dt:>6.2f}s {sharp:>9.0f}  {out.name}")
        # 每行跑完立刻释放会话：三个修复模型同时驻留要吃 3 GB，
        # 本机 10 GB 内存下会因换页把 5 秒的推理拖成数分钟（实测）
        eng.release_sessions()
    print(f"\n原始清晰度 {base:.0f}")
    if not keep:
        model_manager.swap_model("gfpgan", original)
        print(f"已恢复原版本：{original}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())