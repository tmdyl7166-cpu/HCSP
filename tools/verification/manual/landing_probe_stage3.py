"""HCSP 落地探针 · 阶段三：画质修复/增强、返工闭环、参数生效强度（真实推理）。

覆盖《最终落地声明》§九（增强）、§4.5（参数重跑）、§7.4（质量检查与返工）。
用法：python tools/verification/manual/landing_probe_stage3.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
EVID = ROOT / "validation" / "evidence" / "landing_probe_2026-12-24"


def main() -> int:
    from app.application.image_service import ImageService
    from app.core.media import imread_unicode, imwrite_unicode

    svc = ImageService()
    src = str(ROOT / "assets" / "demo" / "source_face.jpg")
    out: dict = {"ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    print("[预热含修复模型]", svc.prewarm(include_restore=True))
    print("[状态]", json.dumps(svc.status(), ensure_ascii=False))

    # --- 1. 增强前后对比：能否把正面/模糊拉过门槛 ---
    out["restore"] = []
    for name in ("frontal", "blur", "side_face"):
        tp = ROOT / "assets" / "testset" / f"{name}.jpg"
        base_p = EVID / f"testset_{name}.jpg"
        if not base_p.exists():
            continue
        q0 = svc.evaluate_quality(str(base_p), src, before_path=str(tp))
        t0 = time.perf_counter()
        try:
            r = svc.swap_faces(src, str(tp), restore=True, color=True, feather=0.22)
            err = None
        except Exception as exc:
            r, err = {}, f"{type(exc).__name__}: {exc}"
        sec = round(time.perf_counter() - t0, 2)
        img = r.get("image")
        p = EVID / f"restored_{name}.jpg"
        saved = imwrite_unicode(str(p), img) if img is not None else False
        q1 = svc.evaluate_quality(str(p), src, before_path=str(tp)) if saved else {}
        rec = {"case": name, "seconds": sec, "error": err, "saved": saved,
               "overall_before": q0.get("quality_overall"),
               "overall_after": q1.get("quality_overall"),
               "grade_after": q1.get("quality_grade"),
               "verdict_after": q1.get("verdict"),
               "defect_after": q1.get("defect"),
               "sharp_before": q0.get("sharpness"), "sharp_after": q1.get("sharpness"),
               "identity_after": q1.get("identity_best"),
               "scores_after": q1.get("quality_scores")}
        out["restore"].append(rec)
        print(f"[restore:{name}] {sec}s {q0.get('quality_overall')} -> "
              f"{q1.get('quality_overall')} grade={q1.get('quality_grade')} "
              f"verdict={q1.get('verdict')} sharp {q0.get('sharpness')}->{q1.get('sharpness')} err={err}")

    # --- 2. 独立增强入口（restore_faces）---
    t0 = time.perf_counter()
    try:
        rr = svc.restore_faces(str(EVID / "testset_frontal.jpg"), strength=1.0, usm=False)
        img = rr.get("image")
        ok = imwrite_unicode(str(EVID / "restore_only_frontal.jpg"), img) if img is not None else False
        out["restore_standalone"] = {"seconds": round(time.perf_counter() - t0, 2),
                                     "keys": list(rr.keys()), "saved": ok}
        print("[独立增强]", out["restore_standalone"])
    except Exception as exc:
        out["restore_standalone"] = {"error": f"{type(exc).__name__}: {exc}"}
        print("[独立增强] EXCEPTION", exc)

    # --- 3. 参数生效强度：逐像素统计 ---
    tgt = str(ROOT / "assets" / "demo" / "target_group.jpg")
    base = svc.swap_faces(src, tgt, restore=False, color=True, feather=0.22).get("image")
    out["param_strength"] = {}
    for label, kw in (("feather_0.02", {"feather": 0.02, "color": True}),
                      ("feather_0.60", {"feather": 0.60, "color": True}),
                      ("color_off", {"feather": 0.22, "color": False})):
        im = svc.swap_faces(src, tgt, restore=False, **kw).get("image")
        if im is None or base is None or im.shape != base.shape:
            out["param_strength"][label] = None
            continue
        d = np.abs(im.astype(np.int16) - base.astype(np.int16))
        out["param_strength"][label] = {
            "mean_abs": round(float(d.mean()), 4),
            "max_abs": int(d.max()),
            "pct_pixels_gt5": round(float((d.max(axis=2) > 5).mean()) * 100, 3),
            "pct_pixels_gt20": round(float((d.max(axis=2) > 20).mean()) * 100, 3),
        }
        print(f"[参数强度:{label}]", out["param_strength"][label])

    # --- 4. 遮挡样本是否被正确拦截（0.09s 说明未推理）---
    occ_p = ROOT / "assets" / "testset" / "occlusion.jpg"
    r = svc.swap_faces(src, str(occ_p), restore=False)
    out["occlusion_case"] = {"keys": list(r.keys()),
                             "count": r.get("count"), "swapped": r.get("swapped"),
                             "skipped": r.get("skipped"), "note": r.get("note"),
                             "reason": r.get("reason"), "status": r.get("status")}
    orig = imread_unicode(str(occ_p))
    img = r.get("image")
    if orig is not None and img is not None and orig.shape == img.shape:
        out["occlusion_case"]["identical_to_original"] = bool(np.array_equal(orig, img))
    print("[遮挡样本]", json.dumps(out["occlusion_case"], ensure_ascii=False)[:600])

    (EVID / "stage3.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print(f"[证据] {EVID / 'stage3.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
