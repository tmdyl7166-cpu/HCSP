"""端到端验证：SwapEngine 在 restore 阶段切换到 CodeFormer 版本，真实换脸并输出对照样本。"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
os.environ.pop("HCSP_HOME", None)

import numpy as np  # noqa: E402

from app.core.media import imread_unicode, imwrite_unicode  # noqa: E402
from app.core.paths import ASSETS_DIR, CACHE_DIR  # noqa: E402
from app.core.swap import SwapEngine  # noqa: E402
from app.core import model_manager as mm_mod  # noqa: E402


def cosine(a, b) -> float:
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def main() -> int:
    mm = mm_mod.manager
    print("versions(gfpgan):", [(v.get("version"), v.get("family"), v.get("path")) for v in mm.versions("gfpgan")])
    p, digest = mm.verify_file("gfpgan", "v_codeformer")
    print("verify_file v_codeformer:", p.name, digest[:16])
    engine = SwapEngine()
    if not engine.ensure_loaded():
        print("engine load fail:", engine.status.detail)
        return 2
    source = engine.prepare_source(ASSETS_DIR / "demo" / "source_face.jpg")
    target = imread_unicode(str(ASSETS_DIR / "demo" / "target_group.jpg"))
    faces = engine.detect(target)
    print("target faces:", len(faces))
    engine.set_restore_version("v_codeformer")
    print("restore_spec:", engine.restore_spec())
    t = time.time()
    restored, count = engine.swap_image(target, source, restore=True, restore_strength=0.6)
    dt = time.time() - t
    print(f"codeformer swap: {count} faces, {dt:.2f}s ({dt / max(1, count):.2f}s/face)")
    out = CACHE_DIR / "selftest_swap_codeformer.jpg"
    imwrite_unicode(out, restored, quality=95)
    print("out:", out, "size:", os.path.getsize(out))
    # 身份对照：与 GFPGAN 版本保持同一指标
    ref = engine._embedding(engine._align(source.preview, engine.detect(source.preview)[0].landmark, 112)[0])
    after = engine.detect(restored)
    if after:
        crop, _ = engine._align(restored, after[0].landmark, 112)
        emb = engine._embedding(crop)
        print("identity cosine vs source:", round(cosine(emb, ref), 3))
    # 出错了要看引擎的上次错误
    print("last_restore_error:", getattr(engine, "_last_restore_error", ""))
    engine.set_restore_version(None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())