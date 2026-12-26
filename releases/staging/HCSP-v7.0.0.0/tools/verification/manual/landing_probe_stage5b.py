"""HCSP 落地探针 · 阶段五补充（真实 API）：摄像头、虚拟摄像头、规划器规则路径。

用法：python tools/verification/manual/landing_probe_stage5b.py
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

    # ---------- 1. 虚拟摄像头注册状态 + DirectShow 设备 ----------
    try:
        from app.core import vcam
        reg = vcam.registered()
        out["vcam"] = {"registered": reg, "appdata_res": vcam.appdata_res_file()}
        try:
            out["vcam"]["directshow_names"] = vcam.directshow_names()
        except Exception as exc:
            out["vcam"]["directshow_error"] = f"{type(exc).__name__}: {exc}"
        try:
            out["vcam"]["enumerate_devices"] = vcam.enumerate_devices()
        except Exception as exc:
            out["vcam"]["enum_error"] = f"{type(exc).__name__}: {exc}"
        print("[虚拟摄像头]", json.dumps(out["vcam"], ensure_ascii=False, default=str)[:800])
    except Exception:
        out["vcam"] = {"error": traceback.format_exc()[-800:]}
        print("[虚拟摄像头] 失败", out["vcam"]["error"][-250:])

    # ---------- 2. 实时服务：枚举 + 真实打开摄像头 ----------
    try:
        from app.application.realtime_service import RealtimeService
        rs = RealtimeService()
        cams = rs.enumerate_cameras()
        out["realtime"] = {"enumerate": cams}
        res = rs.open_camera(device_index=0, width=640, height=480, fps=15)
        out["realtime"]["open"] = res
        if res.get("opened"):
            time.sleep(1.5)
            out["realtime"]["stats"] = rs.get_stats()
        rs.close_camera()
        print("[实时服务]", json.dumps(out["realtime"], ensure_ascii=False, default=str)[:900])
    except Exception:
        out["realtime"] = {"error": traceback.format_exc()[-900:]}
        print("[实时服务] 失败", out["realtime"]["error"][-300:])

    # ---------- 3. 规划器规则路径（不依赖 LLM） ----------
    try:
        from app.ai import planner
        facts = planner.MaterialFacts()
        # 尽量填写真实素材信息
        for attr, val in (("source_faces", 1), ("target_faces", 5), ("kind", "image")):
            if hasattr(facts, attr):
                try:
                    setattr(facts, attr, val)
                except Exception:
                    pass
        plan = planner.make_plan("把这 5 个人都换成源图的脸", facts, model="__offline__")
        out["planner"] = {"type": type(plan).__name__,
                          "explain": planner.explain(plan)[:800],
                          "json": planner.plan_to_json(plan)}
        print("[规划器] 规则规划成功")
        print(out["planner"]["explain"][:600])
    except Exception:
        out["planner"] = {"error": traceback.format_exc()[-1200:]}
        print("[规划器] 失败", out["planner"]["error"][-400:])

    # ---------- 4. 环境自检（官方 envcheck） ----------
    try:
        from app.core import envcheck
        checks = envcheck.collect(with_camera=True)
        out["envcheck"] = [{"name": c.name, "ok": c.ok, "detail": str(c.detail)[:160]}
                           for c in checks]
        bad = [c for c in out["envcheck"] if not c["ok"]]
        out["envcheck_summary"] = {"total": len(out["envcheck"]), "failed": len(bad),
                                   "failed_names": [c["name"] for c in bad]}
        print("[环境自检]", out["envcheck_summary"])
        for c in bad:
            print("   ✗", c["name"], "|", c["detail"])
    except Exception:
        out["envcheck"] = {"error": traceback.format_exc()[-800:]}
        print("[环境自检] 失败", out["envcheck"]["error"][-250:])

    (EVID / "stage5b.json").write_text(json.dumps(out, ensure_ascii=False,
                                                  indent=2, default=str), encoding="utf-8")
    print(f"[证据] {EVID / 'stage5b.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
