"""HCSP 落地探针 · 阶段三补充：color 开关逐图复核 + 遮挡跳过状态通道。

目的：排除“自适应调度已跳过色彩匹配”造成的误判，确认 color 参数是否真实生效。
用法：python tools/verification/manual/landing_probe_stage3b.py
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
    from app.engines import registry

    svc = ImageService()
    svc.prewarm(include_restore=False)
    src = str(ROOT / "assets" / "demo" / "source_face.jpg")
    out: dict = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "color_switch": [], "occlusion": {}}

    targets = [("group", ROOT / "assets" / "demo" / "target_group.jpg")]
    targets += [(n, ROOT / "assets" / "testset" / f"{n}.jpg")
                for n in ("frontal", "low_light", "small_face", "side_face")]

    for name, tp in targets:
        if not tp.exists():
            continue
        on = svc.swap_faces(src, str(tp), restore=False, color=True, feather=0.22)
        info_on = dict(registry.engine().last_swap_info or {})
        off = svc.swap_faces(src, str(tp), restore=False, color=False, feather=0.22)
        info_off = dict(registry.engine().last_swap_info or {})
        a, b = on.get("image"), off.get("image")
        rec = {"case": name,
               "illumination_on": info_on.get("illumination"),
               "illumination_off": info_off.get("illumination"),
               "stage_ms_on": info_on.get("stage_ms")}
        if a is not None and b is not None and a.shape == b.shape:
            d = np.abs(a.astype(np.int16) - b.astype(np.int16))
            rec.update({"mean_abs": round(float(d.mean()), 4), "max_abs": int(d.max()),
                        "pct_gt5": round(float((d.max(axis=2) > 5).mean()) * 100, 4),
                        "identical": bool(np.array_equal(a, b))})
        out["color_switch"].append(rec)
        print(f"[color:{name}] identical={rec.get('identical')} max={rec.get('max_abs')} "
              f"pct_gt5={rec.get('pct_gt5')} illum_on={rec.get('illumination_on')}")

    # 遮挡样本：引擎是否给出跳过状态
    occ = ROOT / "assets" / "testset" / "occlusion.jpg"
    r = svc.swap_faces(src, str(occ), restore=False)
    info = dict(registry.engine().last_swap_info or {})
    out["occlusion"] = {"returned_faces": r.get("faces"),
                        "seconds": r.get("seconds"),
                        "last_swap_info": info,
                        "occlusion_skip_count": registry.engine().occlusion_skip_count}
    print("[遮挡] faces=", r.get("faces"), "skip_count=", registry.engine().occlusion_skip_count)
    print("[遮挡 last_swap_info]", json.dumps(info, ensure_ascii=False)[:800])

    (EVID / "stage3b.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    print(f"[证据] {EVID / 'stage3b.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
