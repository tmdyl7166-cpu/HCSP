"""HCSP 落地探针 · 阶段六：规划器规则路径 + 官方环境自检 + 授权流程。

用法：python tools/verification/manual/landing_probe_stage6.py
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
EVID = ROOT / "validation" / "evidence" / "landing_probe_2026-12-24"


def main() -> int:
    EVID.mkdir(parents=True, exist_ok=True)
    out: dict = {"ts": time.strftime("%Y-%m-%d %H:%M:%S")}

    # ---------- 1. 规划器：规则路径（无 LLM） ----------
    try:
        from app.ai import planner
        facts = planner.MaterialFacts(kind="image", width=1920, height=1080,
                                      faces=5, source_suitable=True,
                                      sharpness=140.0, min_face=0.05, size_mb=0.2)
        plan = planner.make_plan("把这 5 个人都换成源图的脸", facts, model="__offline__")
        text = planner.explain(plan)
        out["planner"] = {"ok": True, "explain": text[:1200],
                          "json": planner.plan_to_json(plan)}
        print("[规划器] 成功")
        print(text[:700])
    except Exception:
        out["planner"] = {"ok": False, "error": traceback.format_exc()[-1500:]}
        print("[规划器] 失败", out["planner"]["error"][-400:])

    # ---------- 2. 官方环境自检 ----------
    try:
        from app.core import envcheck
        checks = envcheck.collect(with_camera=True)
        items = [{"level": c.level, "title": c.title,
                  "value": str(c.value)[:200], "advice": str(c.advice)[:120]}
                 for c in checks]
        out["envcheck"] = {"items": items,
                           "counts": {lv: sum(1 for c in items if c["level"] == lv)
                                      for lv in ("ok", "warn", "err")}}
        print("[环境自检]", json.dumps(out["envcheck"]["counts"], ensure_ascii=False))
        for c in items:
            if c["level"] != "ok":
                print(f"   [{c['level']}] {c['title']} = {c['value']}")
    except Exception:
        out["envcheck"] = {"error": traceback.format_exc()[-800:]}
        print("[环境自检] 失败", out["envcheck"]["error"][-250:])

    # ---------- 3. 授权流程（未激活真实路径） ----------
    try:
        from app.core import licensing
        r = {"license_status": None, "machine_code": None, "note": ""}
        try:
            r["license_status"] = licensing.license_status()
        except Exception as exc:
            r["license_status"] = f"EXC {type(exc).__name__}: {exc}"
        for fn in ("machine_code", "get_machine_code", "hwid", "device_code"):
            if hasattr(licensing, fn):
                try:
                    r["machine_code"] = str(getattr(licensing, fn)())[:64]
                    r["note"] = f"via {fn}"
                except Exception as exc:
                    r["machine_code"] = f"EXC {exc}"
                break
        out["licensing"] = r
        print("[授权]", json.dumps(r, ensure_ascii=False, default=str)[:500])
    except Exception:
        out["licensing"] = {"error": traceback.format_exc()[-800:]}
        print("[授权] 失败", out["licensing"]["error"][-250:])

    (EVID / "stage6.json").write_text(json.dumps(out, ensure_ascii=False,
                                                 indent=2, default=str), encoding="utf-8")
    print(f"[证据] {EVID / 'stage6.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
