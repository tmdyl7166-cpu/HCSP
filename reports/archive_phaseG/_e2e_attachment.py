# -*- coding: utf-8 -*-
"""Phase G 真机端到端（真实附件素材）：
- 桌面附件照片 C:\\Users\\Y\\Desktop\\sp\\photo_2024-12-18_05-05-45.jpg 作为来源脸 + 图片目标；
- 桌面附件视频 C:\\Users\\Y\\Desktop\\sp\\1698581130_*.mp4 作为视频目标；
在隔离 HCSP_HOME 沙箱 + 只读 Models 目录联接中调用 app.ai.assistant 真实执行
（use_ai=False 走规则计划，避免本地 LLM 冷启动耗时；CPU-only 真实推理）。
产物落在 reports/archive_phaseG/e2e_out/，供人工查看。
运行：.venv\\Scripts\\python.exe reports\\archive_phaseG\\_e2e_attachment.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="hcsp_e2e_home_")
os.environ["HCSP_HOME"] = HOME
os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
if (ROOT / "Models").is_dir():
    subprocess.run(["cmd", "/c", "mklink", "/J", str(Path(HOME) / "Models"), str(ROOT / "Models")],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

PHOTO = Path(r"C:\Users\Y\Desktop\sp\photo_2024-12-18_05-05-45.jpg")
VIDEO = next(Path(r"C:\Users\Y\Desktop\sp").glob("1698581130_*.mp4"))
OUT = ROOT / "reports" / "archive_phaseG" / "e2e_out"
OUT.mkdir(parents=True, exist_ok=True)


def safe(obj, depth=0):
    if depth > 3:
        return str(obj)[:200]
    if isinstance(obj, dict):
        return {str(k): safe(v, depth + 1) for k, v in list(obj.items())[:40]}
    if isinstance(obj, (list, tuple)):
        return [safe(v, depth + 1) for v in obj[:8]]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)[:200]


def main() -> int:
    from app.core import media, audio
    from app.ai import assistant

    report: dict = {"photo": str(PHOTO), "video": str(VIDEO), "sandbox": HOME, "steps": {}}
    t0 = time.time()
    src_info = assistant.analyze_source(str(PHOTO))
    report["steps"]["analyze_source"] = {"seconds": round(time.time() - t0, 2), "data": safe(src_info)}
    t0 = time.time()
    vid_info = assistant.analyze_video(str(VIDEO))
    report["steps"]["analyze_video"] = {"seconds": round(time.time() - t0, 2), "data": safe(vid_info)}
    report["video_meta"] = safe(media.probe(str(VIDEO)))

    t0 = time.time()
    img_res = assistant.run_image(str(PHOTO), str(PHOTO), "自然真实地把来源照片里的脸换到目标画面",
                                  str(OUT / "image"), use_ai=False, optimize=False, max_replans=0)
    report["steps"]["run_image"] = {"seconds": round(time.time() - t0, 2), "result": safe(img_res)}
    # 记录真实输出文件
    img_files = []
    for p in (OUT / "image").rglob("*"):
        if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            img_files.append({"path": str(p), "bytes": p.stat().st_size})
    report["image_files"] = img_files

    t0 = time.time()
    vid_res = assistant.run_video(str(PHOTO), str(VIDEO), "自然真实地把来源照片里的脸换到目标画面",
                                  str(OUT / "video"), use_ai=False, max_frames=15,
                                  segment_frames=15, quality_mode="fast", max_replans=0)
    report["steps"]["run_video"] = {"seconds": round(time.time() - t0, 2), "result": safe(vid_res)}
    vid_files = []
    for p in (OUT / "video").rglob("*.mp4"):
        info = {"path": str(p), "bytes": p.stat().st_size}
        try:
            info["probe"] = safe(media.probe(str(p)))
            info["audio"] = safe(audio.probe(str(p)))
        except Exception as exc:  # noqa: BLE001
            info["probe_error"] = str(exc)
        vid_files.append(info)
    report["video_files"] = vid_files
    report["total_seconds"] = round(time.time() - t0, 2)
    out_json = ROOT / "reports" / "archive_phaseG" / "e2e_attachment.json"
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2)[:6000])
    os._exit(0)


if __name__ == "__main__":
    main()