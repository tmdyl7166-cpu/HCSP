"""单独进程验证 AI 视频链路，避免图片任务的模型内存占用影响容量准入。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.pop("HCSP_HOME", None)
os.environ["OLLAMA_MODEL"] = "verify-no-such-model"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402

from app.ai import assistant  # noqa: E402
from app.core.media import imread_unicode  # noqa: E402

RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def make_video(path: Path, frames: int = 6) -> bool:
    img = imread_unicode(str(ROOT / "assets" / "demo" / "target_group.jpg"))
    if img is None:
        return False
    h, w = img.shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 8.0, (w, h))
    if not writer.isOpened():
        return False
    try:
        for _ in range(frames):
            writer.write(img)
    finally:
        writer.release()
    return path.exists() and path.stat().st_size > 0


def main() -> int:
    src = str(ROOT / "assets" / "demo" / "source_face.jpg")
    vid = ROOT / "Cache" / "_verify_video.mp4"
    check("测试视频已生成", make_video(vid, 6), str(vid))
    if not vid.exists():
        return 1
    error = ""
    res: dict = {}
    try:
        res = assistant.run_video(
            src, str(vid), "把视频里所有人的脸换掉", str(ROOT / "Outputs"),
            use_ai=False, max_frames=6, quality_mode="sample", max_replans=0)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    out = str(res.get("output") or "")
    cap = cv2.VideoCapture(out) if out else None
    frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) if cap else 0
    if cap:
        cap.release()
    check("视频任务返回结果", bool(res) and not error,
          error or str(res.get("pipeline")))
    check("视频成片存在且可解码",
          bool(out) and Path(out).exists() and Path(out).stat().st_size > 0 and frames >= 6,
          f"{out} / {frames} 帧")
    stages = {}
    if res.get("pipeline"):
        try:
            data = json.loads(Path(res["pipeline"]).read_text(encoding="utf-8"))
            stages = {s.get("stage"): s.get("outputs") or {} for s in data.get("stages") or []}
        except Exception as exc:
            error = str(exc)
    proc = stages.get("process") or {}
    check("视频逐帧执行全部人脸（6×5）",
          int(proc.get("face_swaps") or 0) >= 30,
          f"process={proc} / ledger={res.get('pipeline')}")
    check("视频报告存在", bool(res.get("report")) and Path(res["report"]).exists(),
          str(res.get("report")))
    total = sum(1 for r in RESULTS if r["ok"])
    print(f"\n{total}/{len(RESULTS)} 项通过")
    (ROOT / "Cache" / "_verify_ai_video.json").write_text(
        json.dumps({"results": RESULTS, "error": error}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return 0 if total == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
