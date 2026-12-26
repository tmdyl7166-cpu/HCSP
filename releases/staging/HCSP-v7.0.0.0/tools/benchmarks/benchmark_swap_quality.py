"""换脸画质/耗时对比：同一素材跑不同像素增强，输出清晰度指标与结果图。

用法：
    python -m tools.bench_swap_quality                # 128 / 256 / 512 三档
    python -m tools.bench_swap_quality 128 384        # 指定档位
    python -m tools.bench_swap_quality --restore 0.6  # 顺带评估 GFPGAN 修复

产物：Cache/bench_swap_boost<边长>.jpg（修复档另存 *_restore.jpg）
"""
from __future__ import annotations

import sys
import time

import cv2
import numpy as np

from app.core.media import imread_unicode, imwrite_unicode
from app.core.paths import ASSETS_DIR, CACHE_DIR
from app.core.swap import SwapEngine


def _face_sharpness(image: np.ndarray, face) -> float:
    """人脸区域的拉普拉斯方差：越大越锐利（只做相对比较，不是绝对画质分）。"""
    x, y, w, h = [int(round(v)) for v in face.box]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(image.shape[1], x + w), min(image.shape[0], y + h)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return 0.0
    gray = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    restore = 0.0
    if "--restore" in args:
        i = args.index("--restore")
        restore = float(args[i + 1])
        del args[i:i + 2]
    boosts = [int(a) for a in args if a.isdigit()] or [128, 256, 512]

    src = ASSETS_DIR / "demo" / "source_face.jpg"
    tgt = ASSETS_DIR / "demo" / "target_group.jpg"
    if not src.exists() or not tgt.exists():
        print("缺少演示素材 assets/demo")
        return 1

    engine = SwapEngine()
    print("状态：", engine.status.reason, "|", engine.status.detail)
    if not engine.status.swap_ready:
        return 2
    source = engine.prepare_source(src)
    if source is None:
        print("来源照片里没有找到可用人脸")
        return 3
    target = imread_unicode(str(tgt))
    faces = engine.detect(target)
    spec = engine.active_spec()
    model_size = spec.size if spec else 128
    print(f"目标 {target.shape[1]}×{target.shape[0]}，检测到 {len(faces)} 张脸；"
          f"模型 {spec.display if spec else '未知'}（{model_size}px）；"
          f"档位 {boosts}{'，修复 '+str(restore) if restore else ''}\n")
    print(f"{'增强':>6} {'块数':>4} {'每脸秒':>7} {'清晰度':>9} {'身份相似':>9}  产出")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    for boost in boosts:
        t0 = time.time()
        out, count = engine.swap(target.copy(), source, restore=False, pixel_boost=boost,
                                 restore_strength=0.0)
        dt = time.time() - t0
        info = engine.last_swap_info or {}
        tiles = "-"
        if faces:
            tiles = str(max(1, boost // model_size) ** 2)
        sharp = np.mean([_face_sharpness(out, f) for f in faces]) if faces else 0.0
        sim = getattr(engine, "identity_sim_mean", 0.0)
        name = f"bench_swap_boost{boost}" + (f"_restore{restore:g}" if restore else "")
        path = CACHE_DIR / f"{name}.jpg"
        imwrite_unicode(path, out, quality=95)
        print(f"{boost:>6} {tiles:>4} {dt / max(1, count):>7.2f} {sharp:>9.0f} "
              f"{sim:>9.3f}  {path.name}")
        if restore > 0:
            t1 = time.time()
            fixed, _ = engine.swap(target.copy(), source, restore=True, pixel_boost=boost,
                                   restore_strength=restore)
            dt2 = time.time() - t1
            info2 = engine.last_swap_info or {}
            sharp2 = np.mean([_face_sharpness(fixed, f) for f in faces]) if faces else 0.0
            path2 = CACHE_DIR / f"{name}_restore.jpg"
            imwrite_unicode(path2, fixed, quality=95)
            print(f"{'  └ 修复':>6} {'':>4} {dt2 / max(1, count):>7.2f} {sharp2:>9.0f} "
                  f"{'':>9}  {path2.name}（阶段 {info2.get('stage_ms')}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())