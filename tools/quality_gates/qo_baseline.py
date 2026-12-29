#!/usr/bin/env python
"""qo_baseline.py — 画质专项基线采集（只测量，不改产品代码）。

用途：给 `docs/performance/画质专项执行清单.md` 的 A3/B/E 组提供可复跑的
前后对照基线。默认跑 `sp/` 下的真实素材，逐帧记录人脸身份相似度、清晰度、
接缝与色差，并汇总时序指标。

用法::

    python tools/quality_gates/qo_baseline.py --front 60
    python tools/quality_gates/qo_baseline.py --out reports/quality_ops/baseline_try --front 8 --video-limit 1

输出（默认 `reports/quality_ops/baseline_<时间戳>/`）：

    env.json     解释器/onnxruntime providers/版本/素材哈希/settings 快照
    frames.csv   逐帧指标
    summary.json 按素材聚合、时序指标（复用 quality_assessment.temporal_metrics）、耗时

约束：模型缺失或引擎未就绪时直接以退出码 2 结束，不产出伪造数据。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _box(img, box) -> tuple[int, int, int, int]:
    x, y, w, h = [int(round(float(v))) for v in box[:4]]
    x0, y0 = max(0, x), max(0, y)
    x1 = min(img.shape[1], x + max(1, w))
    y1 = min(img.shape[0], y + max(1, h))
    return x0, y0, x1, y1


def _gray_mean(img, box) -> float:
    x0, y0, x1, y1 = _box(img, box)
    roi = img[y0:y1, x0:x1]
    if roi.size == 0:
        return float("nan")
    return float(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY).mean())


def _lab_mean(img, box) -> np.ndarray:
    x0, y0, x1, y1 = _box(img, box)
    roi = img[y0:y1, x0:x1]
    if roi.size == 0:
        return np.zeros(3, np.float32)
    return cv2.cvtColor(roi, cv2.COLOR_BGR2LAB).reshape(-1, 3).mean(axis=0)


def _pct(values: list[float], q: float) -> float | None:
    vals = [v for v in values if v == v]
    if not vals:
        return None
    vals.sort()
    idx = min(len(vals) - 1, max(0, int(round(q * (len(vals) - 1)))))
    return round(float(vals[idx]), 6)


def _identity_cos(eng, img, face, src_normed) -> float | None:
    """输出帧人脸与来源脸的身份余弦（ArcFace，-1~1）。"""
    if face is None or src_normed is None:
        return None
    try:
        crop, _ = eng._align(img, face.landmark, 112)
        if crop is None:
            return None
        emb = eng._embedding(crop, normalize=False).reshape(-1).astype(np.float64)
        denom = (np.linalg.norm(emb) * np.linalg.norm(src_normed)) + 1e-9
        return float(np.dot(emb, src_normed) / denom)
    except Exception:
        return None


def collect_image(eng, src, path: Path) -> dict:
    from app.core import quality_assessment as qa

    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        return {"asset": path.name, "error": "read_failed"}
    t0 = time.perf_counter()
    out, n = eng.swap_image(img, src, targets=None)
    ms = (time.perf_counter() - t0) * 1000.0
    faces = eng.detect(out, max_side=960)
    face = faces[0] if faces else None
    cos = _identity_cos(eng, out, face, getattr(src, "normed", None))
    box = face.box if face is not None else (0, 0, out.shape[1], out.shape[0])
    lap = float(qa.region_laplacian_var(out, box, "face"))
    seam = qa.seam_metrics(out, box)
    color = qa.color_consistency(out, box)
    return {
        "asset": path.name,
        "faces": int(n),
        "identity_cos": cos,
        "face_lap": round(lap, 2),
        "seam_de": seam.get("delta_e"),
        "color_de": color.get("delta_e"),
        "ms": round(ms, 1),
    }


def collect_video(eng, src, path: Path, front: int) -> tuple[list[dict], dict]:
    from app.core import quality_assessment as qa

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return [], {"asset": path.name, "error": "open_failed"}
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    rows: list[dict] = []
    prev_gray = None
    prev_lab = None
    idx = 0
    while True:
        if front and idx >= front:
            break
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        t0 = time.perf_counter()
        out, n = eng.swap(frame, src, targets=None)
        ms = (time.perf_counter() - t0) * 1000.0
        faces = eng.detect(out, max_side=960)
        face = faces[0] if faces else None
        cos = _identity_cos(eng, out, face, getattr(src, "normed", None))
        box = face.box if face is not None else (0, 0, out.shape[1], out.shape[0])
        lap = float(qa.region_laplacian_var(out, box, "face"))
        seam = qa.seam_metrics(out, box)
        color = qa.color_consistency(out, box)
        g = _gray_mean(out, box)
        lab = _lab_mean(out, box)
        flicker = None if prev_gray is None else abs(g - prev_gray)
        jump = None if prev_lab is None else float(np.linalg.norm(lab - prev_lab))
        rows.append({
            "asset": path.name,
            "frame": idx,
            "faces": int(n),
            "identity_cos": cos,
            "face_lap": round(lap, 2),
            "seam_de": seam.get("delta_e"),
            "color_de": color.get("delta_e"),
            "flicker": None if flicker is None else round(flicker, 4),
            "color_jump": None if jump is None else round(jump, 4),
            "ms": round(ms, 1),
        })
        prev_gray, prev_lab = g, lab
        idx += 1
    cap.release()
    meta = {
        "asset": path.name,
        "sampled_frames": idx,
        "declared_total_frames": total,
        "partial": bool(front and total and idx < total),
    }
    return rows, meta


def summarize(rows: list[dict], meta: dict) -> dict:
    from app.core import quality_assessment as qa

    cos = [r["identity_cos"] for r in rows if r.get("identity_cos") is not None]
    flick = [r["flicker"] for r in rows if r.get("flicker") is not None]
    jumps = [r["color_jump"] for r in rows if r.get("color_jump") is not None]
    laps = [r["face_lap"] for r in rows if r.get("face_lap") is not None]
    seams = [r["seam_de"] for r in rows if r.get("seam_de") is not None]
    cols = [r["color_de"] for r in rows if r.get("color_de") is not None]
    mss = [r["ms"] for r in rows if r.get("ms") is not None]
    temporal = qa.temporal_metrics({
        "flicker": statistics.mean(flick) if flick else None,
        "identity_std": statistics.pstdev(cos) if len(cos) > 1 else None,
        "color_jump": statistics.mean(jumps) if jumps else None,
    })
    out = dict(meta)
    out.update({
        "frames": len(rows),
        "identity_cos_mean": round(statistics.mean(cos), 4) if cos else None,
        "identity_cos_std": round(statistics.pstdev(cos), 4) if len(cos) > 1 else None,
        "identity_cos_min": round(min(cos), 4) if cos else None,
        "face_lap_mean": round(statistics.mean(laps), 2) if laps else None,
        "seam_de_mean": round(statistics.mean(seams), 3) if seams else None,
        "color_de_mean": round(statistics.mean(cols), 3) if cols else None,
        "flicker_mean": round(statistics.mean(flick), 4) if flick else None,
        "color_jump_mean": round(statistics.mean(jumps), 4) if jumps else None,
        "ms_mean": round(statistics.mean(mss), 1) if mss else None,
        "ms_p95": _pct(mss, 0.95),
        "temporal": temporal,
    })
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="HCSP 画质基线采集")
    ap.add_argument("--root", default=str(ROOT), help="项目根（默认脚本上两级）")
    ap.add_argument("--source", default="", help="来源脸图片；默认取 sp 下第一张 jpg")
    ap.add_argument("--assets", default="sp", help="素材目录")
    ap.add_argument("--out", default="", help="输出目录；默认 reports/quality_ops/baseline_<ts>")
    ap.add_argument("--front", type=int, default=60, help="每个视频最多采样帧数，0=全部")
    ap.add_argument("--img-limit", type=int, default=0, help="图片数量上限，0=全部")
    ap.add_argument("--video-limit", type=int, default=0, help="视频数量上限，0=全部")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    assets_dir = (root / args.assets).resolve()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(args.out) if args.out else root / "reports" / "quality_ops" / f"baseline_{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)

    from app.core.paths import APP_VERSION
    from app.core.settings import DEFAULTS, settings
    from app.core.swap import SwapEngine

    eng = SwapEngine()
    if not eng.ensure_loaded():
        status = eng.status
        print(f"[FAIL] 换脸引擎未就绪：{status.label} / {status.detail or status.reason}", file=sys.stderr)
        return 2

    jpgs = sorted([p for p in assets_dir.glob("*.jpg")] + [p for p in assets_dir.glob("*.png")])
    vids = sorted([p for p in assets_dir.glob("*.mp4")] + [p for p in assets_dir.glob("*.MP4")])
    if args.img_limit:
        jpgs = jpgs[:args.img_limit]
    if args.video_limit:
        vids = vids[:args.video_limit]
    source_path = Path(args.source) if args.source else (jpgs[0] if jpgs else None)
    if source_path is None or not source_path.exists():
        print("[FAIL] 找不到来源脸图片", file=sys.stderr)
        return 2

    src = eng.prepare_source(str(source_path))
    if src is None:
        print(f"[FAIL] 来源图里没有可用人脸：{source_path}", file=sys.stderr)
        return 2

    try:
        import onnxruntime as ort
        providers = ort.get_available_providers()
        ort_version = ort.__version__
    except Exception:
        providers, ort_version = [], ""

    env = {
        "generated_at": stamp,
        "app_version": APP_VERSION,
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "ort_version": ort_version,
        "ort_providers": providers,
        "engine_status": {
            "backend": eng.status.backend,
            "device": eng.status.device,
            "provider": eng.status.provider,
            "swap_ready": eng.status.swap_ready,
        },
        "source": {"path": str(source_path),
                    "sha256": sha256_of(source_path),
                    "size": source_path.stat().st_size},
        "settings": {k: settings.get(k) for k in DEFAULTS},
        "assets": {},
    }

    rows: list[dict] = []
    summaries: list[dict] = []

    for p in jpgs:
        env["assets"][p.name] = {"sha256": sha256_of(p), "size": p.stat().st_size, "kind": "image"}
        r = collect_image(eng, src, p)
        rows.append({"asset": p.name, "frame": 0, **{k: r.get(k) for k in
                     ("faces", "identity_cos", "face_lap", "seam_de", "color_de", "ms")}})
        summaries.append(summarize([r], {"asset": p.name, "kind": "image"}))
        print(f"[img] {p.name}: cos={r.get('identity_cos')} lap={r.get('face_lap')} ms={r.get('ms')}")

    for p in vids:
        env["assets"][p.name] = {"sha256": sha256_of(p), "size": p.stat().st_size, "kind": "video"}
        vrows, meta = collect_video(eng, src, p, args.front)
        rows.extend(vrows)
        summaries.append(summarize(vrows, {"kind": "video", **meta}))
        print(f"[vid] {p.name}: frames={meta.get('sampled_frames')} "
              f"cos={summaries[-1].get('identity_cos_mean')} ms_mean={summaries[-1].get('ms_mean')}")

    import csv
    cols = ["asset", "frame", "faces", "identity_cos", "face_lap", "seam_de",
            "color_de", "flicker", "color_jump", "ms"]
    with open(out_dir / "frames.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in cols})

    summary = {
        "generated_at": stamp,
        "front": args.front,
        "partial": any(s.get("partial") for s in summaries),
        "assets": summaries,
    }
    (out_dir / "env.json").write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ok] 输出目录 {out_dir} · 行数 {len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
