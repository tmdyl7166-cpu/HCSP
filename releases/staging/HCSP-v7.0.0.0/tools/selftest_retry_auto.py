"""自动返工链路：抽检只有中间样帧不达标时，只重跑那一片而不是整段。"""
from __future__ import annotations

import glob
import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2

from app.ai import assistant

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
TGT = os.path.join(ROOT, "Cache", "resume_test", "clip_single_face.mp4")
OUT = os.path.join(ROOT, "Cache", "retry_auto_test")


def frames_of(path: str) -> int:
    cap = cv2.VideoCapture(path)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.release()
    return n


def main() -> int:
    ok = total = 0

    def check(name, cond, detail=""):
        nonlocal ok, total
        total += 1
        print(("PASS " if cond else "FAIL ") + name + (f"  · {detail}" if detail else ""))
        ok += 1 if cond else 0

    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT, exist_ok=True)
    real = assistant._evaluate_samples
    calls = {"n": 0}

    def fake(state, source_path, plan):
        q = real(state, source_path, plan)
        calls["n"] += 1
        if calls["n"] == 1 and len(q.get("per_frame") or []) >= 2:
            q["verdict"] = "retry"
            q["reason"] = "自测：第二张样帧不达标"
            q["per_frame"][1]["verdict"] = "retry"
            q["identity_min"] = min(q.get("identity_min") or 1, 0.3)
        return q

    assistant._evaluate_samples = fake  # type: ignore[assignment]
    try:
        res = assistant.run_video(SRC, TGT, "只换最大的一张脸，不修复", OUT,
                                  use_ai=False, max_frames=12, segment_frames=4,
                                  threshold_override=0.25, force_restore=False)
    finally:
        assistant._evaluate_samples = real  # type: ignore[assignment]

    retries = res.get("retries") or []
    check("触发了返工", bool(retries), retries)
    first = retries[0] if retries else {}
    action = first.get("action")
    check("返工走微片或分片级", action in {"micro", "restore_segments"}, first)
    micros = first.get("micro_segments") or []
    seg_ids = sorted({m.get("segment") for m in micros}) if micros else \
        (first.get("segments") or [])
    check("只重跑 1 片", len(seg_ids) == 1, seg_ids)
    if micros:
        check("只重跑 1 个微片窗口（≤10 帧）",
              len(micros) == 1 and 1 <= int(micros[0].get("window_frames") or 0) <= 10,
              micros)
        check("窗口只含 1 个不合格帧",
              sum(int(m.get("frames") or 0) for m in micros) == 1, micros)
    check("成片仍是 12 帧", frames_of(res["output"]) == 12, frames_of(res["output"]))
    check("报告帧数按整段记", res.get("frames") == 12, res.get("frames"))
    state = json.loads(open(sorted(glob.glob(os.path.join(OUT, "resume_*.json")))[-1],
                            encoding="utf-8").read())
    check("续跑状态仍是完成", state.get("status") == "done", state.get("status"))
    check("分片数量没变", len(state.get("segments") or []) == 3,
          len(state.get("segments") or []))
    ledger = json.loads(open(res["pipeline"], encoding="utf-8").read())
    stages = [s.get("stage") for s in ledger.get("stages", [])]
    check("台账记录了定向返工", "retry_micro" in stages or "retry_segments" in stages,
          stages)
    check("没有整段重跑", "retry_restore" not in stages, stages)

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
