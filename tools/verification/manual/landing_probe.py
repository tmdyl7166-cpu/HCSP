"""HCSP 落地探针 · 阶段一：引擎加载与人脸检测（真实调用，不 mock）。

用法：python tools/verification/manual/landing_probe.py --stage 1
输出：stdout 为可回读证据；JSON 写入 validation/evidence/landing_probe_<日期>/stage1.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

EVID = ROOT / "validation" / "evidence" / "landing_probe_2026-12-24"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", type=int, default=1)
    args = ap.parse_args()
    EVID.mkdir(parents=True, exist_ok=True)

    from app.application.image_service import ImageService
    from app.core.model_service import ModelService

    out: dict = {"stage": args.stage, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    svc = ImageService()

    t0 = time.perf_counter()
    st = svc.status()
    out["engine_status_initial"] = st
    print("[引擎初始状态]", json.dumps(st, ensure_ascii=False))

    t0 = time.perf_counter()
    ok = svc.prewarm(include_restore=False)
    out["prewarm_ok"] = ok
    out["prewarm_seconds"] = round(time.perf_counter() - t0, 2)
    out["engine_status_after_prewarm"] = svc.status()
    print(f"[预热] ok={ok} 耗时={out['prewarm_seconds']}s")
    print("[预热后状态]", json.dumps(out["engine_status_after_prewarm"], ensure_ascii=False))

    ms = ModelService()
    mstat = ms.status()
    out["model_status"] = mstat
    print("[模型中心状态]", json.dumps(mstat, ensure_ascii=False)[:1200])

    demo_target = ROOT / "assets" / "demo" / "target_group.jpg"
    demo_source = ROOT / "assets" / "demo" / "source_face.jpg"
    t0 = time.perf_counter()
    det = svc.detect_faces(str(demo_target))
    out["detect_target_seconds"] = round(time.perf_counter() - t0, 2)
    faces = det.get("faces") or det.get("boxes") or []
    out["detect_target_face_count"] = len(faces)
    out["detect_target_raw_keys"] = list(det.keys())
    print(f"[目标图检测] 人脸数={len(faces)} 耗时={out['detect_target_seconds']}s keys={list(det.keys())}")

    t0 = time.perf_counter()
    dets = svc.detect_faces(str(demo_source))
    out["detect_source_face_count"] = len(dets.get("faces") or dets.get("boxes") or [])
    print(f"[源图检测] 人脸数={out['detect_source_face_count']} 耗时={round(time.perf_counter()-t0,2)}s")

    t0 = time.perf_counter()
    emb = svc.embed_identity(str(demo_source))
    out["embed_seconds"] = round(time.perf_counter() - t0, 2)
    out["embed_keys"] = list(emb.keys())
    out["embed_ok"] = bool(emb.get("ok", emb.get("embedding") is not None))
    print(f"[身份特征] keys={list(emb.keys())} 耗时={out['embed_seconds']}s")
    print("[身份特征摘要]", json.dumps({k: v for k, v in emb.items()
                                    if k not in ("embedding", "normed_embedding")},
                                   ensure_ascii=False)[:900])

    (EVID / f"stage{args.stage}.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[证据] {EVID / f'stage{args.stage}.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
