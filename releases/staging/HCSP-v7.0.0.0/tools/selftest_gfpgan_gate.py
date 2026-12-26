"""GFPGAN 遮挡门禁：遮挡分 >0.45 必须跳过修复，且不因跳过而加载 GFPGAN。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import json
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import occlusion  # noqa: E402
from app.engines import registry  # noqa: E402

OUT = ROOT / "Cache" / "m1_regression" / "gfpgan_gate.json"
RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))


def main() -> int:
    e = registry.engine()
    e.prewarm()
    src = e.prepare_source(str(ROOT / "assets" / "demo" / "source_face.jpg"))
    img = cv2.imread(str(ROOT / "assets" / "demo" / "target_group.jpg"))
    f = max(e.detect(img), key=lambda x: x.area)
    x, y, w, h = f.box
    occ = img.copy()
    cv2.rectangle(occ, (int(x + w * 0.15), int(y + h * 0.55)),
                  (int(x + w * 0.85), int(y + h * 0.92)), (10, 10, 10), -1)
    score = float(occlusion.analyze_face(occ, list(f.box), f.landmark, f.score).get("score", 0))
    out, n = e.swap(occ, src, restore=True, faces=[f])
    info = e.last_swap_info
    check("遮挡样本遮挡分 >0.45", score > 0.45, f"{score:.2f}")
    skipped = int(info.get("restore_skipped", 0)) + int(info.get("occlusion_skipped", 0))
    check("遮挡时跳过修复", skipped >= 1, str(info))
    check("跳过修复不加载 GFPGAN", "gfpgan" not in e._sessions, str(e._sessions.keys()))

    # 不开启修复时也不能预加载 GFPGAN
    e.swap(img, src, restore=False, faces=[f])
    check("未开启修复不加载 GFPGAN", "gfpgan" not in e._sessions, str(e._sessions.keys()))

    payload = {"status": "PASS" if all(x["ok"] for x in RESULTS) else "FAIL",
               "checks": RESULTS, "occlusion_score": round(score, 3),
               "last_swap_info": info}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
    print(f"\n结果：{sum(1 for x in RESULTS if x['ok'])}/{len(RESULTS)} 通过；输出 {OUT}")
    return 0 if payload["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
