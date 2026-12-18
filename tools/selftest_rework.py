"""分片级返工自测：只重跑指定分片，别的分片字节不变，拼片后帧数不丢。"""
from __future__ import annotations

import glob
import hashlib
import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import shutil
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2

from app.ai import assistant
from app.core import audio
from app.core.swap import SwapEngine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
TGT = os.path.join(ROOT, "Cache", "resume_test", "clip_single_face.mp4")
OUT = os.path.join(ROOT, "Cache", "rework_test")


def sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1048576)
            if not b:
                break
            h.update(b)
    return h.hexdigest()[:16]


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
    res = assistant.run_video(SRC, TGT, "只换最大的一张脸，不修复", OUT,
                              use_ai=False, max_frames=12, segment_frames=4,
                              threshold_override=0.25, force_restore=False)
    state_path = sorted(glob.glob(os.path.join(OUT, "resume_*.json")))[-1]
    state = json.loads(open(state_path, encoding="utf-8").read())
    segs = state["segments"]
    check("切成 3 个分片", len(segs) == 3, len(segs))
    check("分片共 12 帧", sum(s["frames"] for s in segs) == 12,
          [s["frames"] for s in segs])
    before = {s["index"]: sha(s["path"]) for s in segs}
    keep = [s for s in segs if s["index"] in (1, 3)]

    eng = SwapEngine()
    check("引擎可用", eng.ensure_loaded(), eng.status.detail)
    face = eng.prepare_source(SRC)
    meta = assistant._video_meta(TGT)
    plan = SimpleNamespace(swap_all=True)
    r = assistant._rework_segments(TGT, [segs[1]], meta, face,
                                   {"color": True, "feather": 0.22}, {"color": True, "feather": 0.22},
                                   plan, None, lambda p, m: None, "局部返工")
    check("只返工第 2 片", r["segments"] == [2], r["segments"])
    check("返工分片帧数不变", frames_of(segs[1]["path"]) == 4, frames_of(segs[1]["path"]))
    check("返工分片内容已变", sha(segs[1]["path"]) != before[2], before[2])
    check("其它分片字节未动",
          all(sha(s["path"]) == before[s["index"]] for s in keep))
    alt = os.path.join(OUT, "result_rework.mp4")
    good, note = assistant._concat_segments(segs, alt, meta)
    check("返工后能重新拼片", good, note)
    check("拼片后仍是 12 帧", frames_of(alt) == 12, frames_of(alt))
    check("拼片后能读出画面", audio.probe(alt)["video"], audio.probe(alt))
    check("成片自检通过", assistant._output_check(alt, 12, meta)[0],
          assistant._output_check(alt, 12, meta)[1])
    assistant._refresh_samples(alt, state)
    check("样本按新成片刷新", all(os.path.exists(s["path"]) for s in state["samples"]))

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
