"""换脸引擎自检：真实跑一遍检测→特征→换脸→贴回→修复，并给出量化结论。

用法：python -m tools.selftest_swap
产物：Cache/selftest_swap.jpg、Cache/selftest_swap_restore.jpg
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from app.core.media import imread_unicode, imwrite_unicode
from app.core.paths import ASSETS_DIR, CACHE_DIR
from app.core.swap import SwapEngine


def cosine(a, b) -> float:
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def main() -> int:
    src_path = ASSETS_DIR / "demo" / "source_face.jpg"
    tgt_path = ASSETS_DIR / "demo" / "target_group.jpg"
    if not src_path.exists() or not tgt_path.exists():
        print("缺少演示素材 assets/demo")
        return 1

    engine = SwapEngine()
    print("状态：", engine.status.reason, "|", engine.status.detail)
    if not engine.status.swap_ready:
        return 2

    t0 = time.time()
    if not engine.ensure_loaded():
        print("加载失败：", engine.status.detail)
        return 3
    print(f"模型加载耗时 {time.time() - t0:.2f}s")

    source = engine.prepare_source(src_path)
    if source is None:
        print("来源照片里没有找到可用人脸")
        return 4
    print(f"来源人脸框 {tuple(round(v) for v in source.box)}")
    print(f"身份向量：{source.latent.shape}，范数 {np.linalg.norm(source.latent):.3f}")

    target = imread_unicode(str(tgt_path))
    faces = engine.detect(target)
    print(f"目标图检测到 {len(faces)} 张脸")

    t1 = time.time()
    result, count = engine.swap_image(target, source)
    dt = time.time() - t1
    print(f"换脸完成：{count} 张，耗时 {dt:.2f}s（{dt / max(1, count):.2f}s/脸）")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out1 = CACHE_DIR / "selftest_swap.jpg"
    imwrite_unicode(out1, result, quality=95)
    print("结果：", out1)

    # 身份校验：换脸后最大脸与来源身份的相似度（同时给出与原始目标的相似度作对照）
    ref_emb = engine._embedding(engine._align(source.preview, engine.detect(source.preview)[0].landmark, 112)[0])
    after = engine.detect(result)
    if after:
        crop, _ = engine._align(result, after[0].landmark, 112)
        emb = engine._embedding(crop)
        old_crop, _ = engine._align(target, faces[0].landmark, 112)
        old_emb = engine._embedding(old_crop)
        print(f"换脸后最大脸与来源相似度：{cosine(emb, ref_emb):.3f}"
              f"（换脸前同脸与来源 {cosine(old_emb, ref_emb):.3f}；与原始目标 {cosine(emb, old_emb):.3f}）")

    t2 = time.time()
    restored, count2 = engine.swap_image(target, source, restore=True)
    print(f"带修复换脸：{count2} 张，耗时 {time.time() - t2:.2f}s")
    out2 = CACHE_DIR / "selftest_swap_restore.jpg"
    imwrite_unicode(out2, restored, quality=95)
    print("结果：", out2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
