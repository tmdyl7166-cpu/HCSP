"""测各阶段单帧耗时，给“跳帧检测能省多少”提供实测依据（CPU 环境同样可跑）。"""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2
import numpy as np

from app.core.swap import SwapEngine
from app.core.media import imread_unicode
from app.engines import registry

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
TGT = os.path.join(ROOT, "Cache", "demo", "target_group.jpg")


def timed(fn, n=3):
    fn()
    t0 = time.perf_counter()
    for _ in range(n):
        fn()
    return (time.perf_counter() - t0) / n


def main() -> None:
    img = imread_unicode(TGT)
    if img is None:
        raise SystemExit(f"读不到测试图：{TGT}")
    eng = SwapEngine()
    if not eng.ensure_loaded():
        raise SystemExit(eng.status.detail or "引擎未就绪")
    face = eng.prepare_source(SRC)
    if face is None:
        raise SystemExit("来源照片不可用")
    faces = eng.detect(img)
    print(f"provider={eng.status.provider} device={eng.status.device} faces={len(faces)}")
    print(f"detect       {timed(lambda: eng.detect(img)) * 1000:7.1f} ms")
    print(f"prepare_src  {timed(lambda: eng.prepare_source(SRC)) * 1000:7.1f} ms")
    print(f"swap(no修复) {timed(lambda: eng.swap(img, face, None, False)[0], 2) * 1000:7.1f} ms")
    print(f"swap(修复)   {timed(lambda: eng.swap(img, face, None, True)[0], 2) * 1000:7.1f} ms")
    print(f"eval(单帧)   "
          f"{timed(lambda: registry.get('evaluate_quality').run(image=img, source_path=SRC)) * 1000:7.1f} ms")


if __name__ == "__main__":
    main()
