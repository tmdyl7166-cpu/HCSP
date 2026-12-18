"""视频链路自检：素材分析 → 可读方案 → 用户确认后执行 → 质评与成片自检。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
import time

import cv2
import numpy

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.ai import assistant  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "Cache", "ai_run")
CLIP = os.path.join(ROOT, "Cache", "ai_run", "clip_input.mp4")

_checks: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _checks.append((name, bool(ok), str(detail)))
    print(("  PASS " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail != "" else ""))


def make_clip(seconds: float = 4.0, fps: int = 25) -> str:
    img = cv2.imread(os.path.join(ROOT, "assets", "demo", "target_group.jpg"))
    h, w = img.shape[:2]
    os.makedirs(os.path.dirname(CLIP), exist_ok=True)
    vw = cv2.VideoWriter(CLIP, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    for i in range(int(seconds * fps)):
        dx = int(40 * (i / (seconds * fps)))  # 轻微平移，模拟运动
        frame = cv2.warpAffine(img, numpy.float32([[1, 0, dx], [0, 1, 0]]), (w, h))
        vw.write(frame)
    vw.release()
    return CLIP


def readback(path: str) -> tuple[bool, int, str]:
    cap = cv2.VideoCapture(path)
    frames = 0
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        frames += 1
    cap.release()
    return frames > 0, frames, ""


def main() -> int:
    if not os.path.exists(CLIP):
        make_clip()
    print("素材：", CLIP)
    t0 = time.time()

    prev = assistant.preview_plan(
        os.path.join(ROOT, "assets", "demo", "source_face.jpg"), CLIP,
        "把来源照片的人换到视频里的每个人脸上，保持自然",
        max_frames=12, use_ai=True)
    print("\n--- 预览方案 ---\n" + prev["plan_text"])
    check("预览只生成方案、未执行", os.path.exists(CLIP) and not prev.get("output"))
    check("方案含理解/分析/预期", bool(prev.get("understanding")) and
          bool(prev.get("analysis")) and bool(prev.get("expected")))
    check("方案可直接确认", prev.get("ready") is True, prev.get("questions"))

    res = assistant.run_video(
        os.path.join(ROOT, "assets", "demo", "source_face.jpg"), CLIP,
        "把来源照片的人换到视频里的每个人脸上，保持自然",
        OUT, progress=lambda p, m: print(f"  {int(p):3d}% {m}"), max_frames=12,
        plan_override=prev["plan"])
    print(f"\n输出：{res.get('output')}（{res.get('frames')} 帧）")
    print(f"报告：{res.get('report')}")
    print(f"质量：{res.get('quality')}")
    print(f"耗时：{res.get('seconds')}s（含预热总 {time.time() - t0:.1f}s）")

    out = res.get("output") or ""
    report = res.get("report") or ""
    quality = res.get("quality") or {}
    check("产出视频存在且非空", bool(out) and os.path.isfile(out) and
          os.path.getsize(out) > 1024, out)
    ok, frames, _ = readback(out) if out and os.path.isfile(out) else (False, 0, "")
    check("产出视频可解码", ok and frames > 0, frames)
    check("只处理预览确认的帧数", 0 < int(res.get("frames") or 0) <= 12,
          res.get("frames"))
    check("报告已生成", bool(report) and os.path.isfile(report), report)
    check("质评通过", quality.get("verdict") == "pass",
          f"{quality.get('verdict')} / {quality.get('reason')}")
    check("时间轴汇总存在", bool(quality.get("flicker") is not None or
                                  quality.get("identity_min") is not None),
          f"flicker={quality.get('flicker')} identity_min={quality.get('identity_min')}")

    fails = [n for n, ok, _ in _checks if not ok]
    print(f"\n{len(_checks) - len(fails)}/{len(_checks)} 通过")
    if fails:
        print("失败项：" + "；".join(fails))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
