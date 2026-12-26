"""HCSP 落地探针 · 阶段五：实时摄像头、虚拟摄像头、AI 工作台规划、生成式与安装产物。

覆盖《最终落地声明》§六（实时/虚拟摄像头）、§七（工作台）、§八（生成式）、§十四（安装交付）。
用法：python tools/verification/manual/landing_probe_stage5.py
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

    # ---------- 1. 摄像头枚举与打开 ----------
    try:
        from app.core import media
        cams = media.list_cameras() if hasattr(media, "list_cameras") else None
        out["cameras"] = {"list": cams}
        print("[摄像头枚举]", cams)
    except Exception:
        out["cameras"] = {"error": traceback.format_exc()[-600:]}
        print("[摄像头枚举] 失败", out["cameras"]["error"][-200:])

    # ---------- 2. 实时服务快速自检 ----------
    try:
        from app.application.realtime_service import RealtimeService
        rs = RealtimeService()
        st = rs.status() if hasattr(rs, "status") else None
        out["realtime"] = {"status": st}
        print("[实时服务]", json.dumps(st, ensure_ascii=False, default=str)[:500])
    except Exception:
        out["realtime"] = {"error": traceback.format_exc()[-800:]}
        print("[实时服务] 失败", out["realtime"]["error"][-300:])

    # ---------- 3. 虚拟摄像头 ----------
    try:
        from app.core import vcam
        st = vcam.status() if hasattr(vcam, "status") else None
        out["vcam"] = {"status": st}
        # 仅查询，不注册（注册会写注册表，需用户确认）
        print("[虚拟摄像头状态]", json.dumps(st, ensure_ascii=False, default=str)[:500])
    except Exception:
        out["vcam"] = {"error": traceback.format_exc()[-800:]}
        print("[虚拟摄像头] 失败", out["vcam"]["error"][-300:])

    # ---------- 4. AI 工作台：规划能力 ----------
    try:
        from app.ai.planner import Planner
        import inspect
        out["planner"] = {"init": str(inspect.signature(Planner.__init__))}
        methods = [m for m in dir(Planner) if not m.startswith("_")]
        out["planner"]["methods"] = methods
        print("[规划器] methods:", methods)
    except Exception:
        out["planner"] = {"error": traceback.format_exc()[-800:]}
        print("[规划器] 失败", out["planner"]["error"][-300:])

    # ---------- 5. 本地推理服务（llama.cpp）真实状态 ----------
    try:
        from app.ai import llama_cpp_client
        st = llama_cpp_client.get_status()
        keys = ("runtime_installed", "model_file_exists", "model_integrity",
                "mmproj_exists", "server_running", "text_inference_ready",
                "vision_inference_ready")
        out["llama"] = {k: st.get(k) for k in keys}
        print("[本地AI]", json.dumps(out["llama"], ensure_ascii=False, default=str))
    except Exception:
        out["llama"] = {"error": traceback.format_exc()[-800:]}
        print("[本地AI] 失败", out["llama"]["error"][-300:])

    # ---------- 6. 生成式服务（云端依赖标记） ----------
    try:
        from app.core import image_ai
        out["image_ai"] = {"available": getattr(image_ai, "available", None),
                           "public": [n for n in dir(image_ai) if not n.startswith("_")][:20]}
        print("[图像生成]", out["image_ai"])
    except Exception:
        out["image_ai"] = {"error": traceback.format_exc()[-600:]}
        print("[图像生成] 失败", out["image_ai"]["error"][-200:])

    # ---------- 7. 安装/发布产物 ----------
    rel = ROOT / "releases"
    dist = list(rel.rglob("*.exe")) + list(rel.rglob("*.msi"))
    out["installer"] = {
        "releases_files": [str(p.relative_to(ROOT)) for p in rel.rglob("*") if p.is_file()][:20],
        "exe_or_msi": [str(p.relative_to(ROOT)) for p in dist],
        "dist_dir_exists": (ROOT / "dist").exists(),
        "build_dir_exists": (ROOT / "build").exists(),
        "vendor_dll": (ROOT / "vendor" / "obs-virtualcam" / "obs-virtualcam-module64.dll").exists(),
    }
    print("[安装交付]", json.dumps(out["installer"], ensure_ascii=False)[:600])

    (EVID / "stage5.json").write_text(json.dumps(out, ensure_ascii=False,
                                                 indent=2, default=str), encoding="utf-8")
    print(f"[证据] {EVID / 'stage5.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
