"""HCSP 落地探针 · 阶段二：图片合成全链路 + 质量门槛实测（真实推理）。

覆盖《最终落地声明》§四（合成链路/编辑/输出）与 §16.2（正面≥85、复杂角度≥80）。
用法：python tools/verification/manual/landing_probe_stage2.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
EVID = ROOT / "validation" / "evidence" / "landing_probe_2026-12-24"


def brief(d: dict, keys: list[str]) -> dict:
    return {k: d.get(k) for k in keys if k in d}


def main() -> int:
    EVID.mkdir(parents=True, exist_ok=True)
    from app.application.image_service import ImageService
    from app.core.media import imread_unicode, imwrite_unicode

    svc = ImageService()
    src = str(ROOT / "assets" / "demo" / "source_face.jpg")
    out: dict = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "cases": []}

    print("[预热]", svc.prewarm(include_restore=False))

    # --- 1. 多人合影：全脸交换 + 只换最大脸 ---
    tgt = str(ROOT / "assets" / "demo" / "target_group.jpg")
    for label, only_largest in (("group_all", False), ("group_largest", True)):
        t0 = time.perf_counter()
        r = svc.swap_faces(src, tgt, restore=False, color=True,
                           feather=0.22, only_largest=only_largest)
        sec = round(time.perf_counter() - t0, 2)
        img = r.get("image")
        keys = list(r.keys())
        p = EVID / f"{label}.jpg"
        saved = imwrite_unicode(str(p), img) if img is not None else False
        q = svc.evaluate_quality(str(p), src, before_path=tgt) if saved else {}
        rec = {"case": label, "swap_seconds": sec, "swap_keys": keys,
               "saved": saved, "path": str(p),
               "faces_swapped": r.get("count", r.get("swapped")),
               "identity": q.get("identity"), "identity_best": q.get("identity_best"),
               "quality_overall": q.get("quality_overall"),
               "quality_grade": q.get("quality_grade"),
               "verdict": q.get("verdict"), "defect": q.get("defect"),
               "reason": q.get("reason"),
               "quality_scores": q.get("quality_scores")}
        out["cases"].append(rec)
        print(f"[{label}] {sec}s saved={saved} overall={q.get('quality_overall')} "
              f"grade={q.get('quality_grade')} verdict={q.get('verdict')} "
              f"identity={q.get('identity')} defect={q.get('defect')}")

    # --- 2. 七种工况测试集 ---
    testset = ["frontal", "side_face", "small_face", "blur",
               "low_light", "glasses", "occlusion"]
    for name in testset:
        tp = ROOT / "assets" / "testset" / f"{name}.jpg"
        if not tp.exists():
            out["cases"].append({"case": name, "error": "素材缺失"})
            continue
        t0 = time.perf_counter()
        try:
            r = svc.swap_faces(src, str(tp), restore=False, color=True, feather=0.22)
        except Exception as exc:
            out["cases"].append({"case": name, "error": f"{type(exc).__name__}: {exc}"})
            print(f"[{name}] EXCEPTION {type(exc).__name__}: {exc}")
            continue
        sec = round(time.perf_counter() - t0, 2)
        img = r.get("image")
        p = EVID / f"testset_{name}.jpg"
        saved = imwrite_unicode(str(p), img) if img is not None else False
        q = svc.evaluate_quality(str(p), src, before_path=str(tp)) if saved else {}
        rec = {"case": name, "swap_seconds": sec, "saved": saved,
               "identity": q.get("identity"), "identity_best": q.get("identity_best"),
               "quality_overall": q.get("quality_overall"),
               "quality_grade": q.get("quality_grade"),
               "verdict": q.get("verdict"), "defect": q.get("defect"),
               "reason": q.get("reason"), "quality_scores": q.get("quality_scores")}
        out["cases"].append(rec)
        print(f"[{name}] {sec}s overall={q.get('quality_overall')} "
              f"grade={q.get('quality_grade')} verdict={q.get('verdict')} "
              f"identity={q.get('identity')} defect={q.get('defect')}")

    # --- 3. 参数可重跑（融合强度/羽化/颜色）真实影响像素 ---
    import numpy as np
    base = imread_unicode(str(EVID / "group_all.jpg"))
    variants = {}
    for label, kw in (("feather_005", {"feather": 0.05}),
                      ("feather_045", {"feather": 0.45}),
                      ("color_off", {"color": False, "feather": 0.22})):
        r = svc.swap_faces(src, tgt, restore=False, **kw)
        im = r.get("image")
        if im is not None and base is not None and im.shape == base.shape:
            diff = float(np.mean(np.abs(im.astype("int16") - base.astype("int16"))))
            variants[label] = round(diff, 4)
            imwrite_unicode(str(EVID / f"variant_{label}.jpg"), im)
        else:
            variants[label] = None
    out["param_effect_mean_abs_diff"] = variants
    print("[参数真实生效 · 平均像素差]", variants)

    # --- 4. 导出格式与回读 ---
    exports = {}
    if base is not None:
        for fmt in ("jpg", "png", "webp"):
            p = EVID / f"export_check.{fmt}"
            ok = imwrite_unicode(str(p), base)
            back = imread_unicode(str(p)) if ok else None
            exports[fmt] = {"write": ok,
                            "reread": back is not None,
                            "shape_match": bool(back is not None and back.shape == base.shape),
                            "bytes": p.stat().st_size if p.exists() else 0}
    out["export_reread"] = exports
    print("[导出回读]", json.dumps(exports, ensure_ascii=False))

    (EVID / "stage2.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print(f"[证据] {EVID / 'stage2.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
