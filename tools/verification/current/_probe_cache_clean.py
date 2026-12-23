"""临时探针：中间产物清理的时间语义与保留规则。"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.core import cache, paths  # noqa: E402


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_cache_probe_"))
    out = tmp / "Outputs"
    settings = tmp / "Settings"
    out.mkdir()
    settings.mkdir()
    art = out / "artifacts_20260101_000000"
    (art / "segments").mkdir(parents=True)
    (art / "segments" / "seg_0001.mp4").write_bytes(b"x" * 1024)
    (art / "sample_01.jpg").write_bytes(b"y" * 512)
    (out / "result_20260101.mp4").write_bytes(b"r" * 2048)
    (out / "resume_done.json").write_text(json.dumps({"status": "done"}), "utf-8")
    (out / "resume_run.json").write_text(json.dumps({"status": "running"}), "utf-8")

    old_out, old_set = paths.OUTPUTS_DIR, paths.SETTINGS_DIR
    paths.OUTPUTS_DIR, paths.SETTINGS_DIR = out, settings
    try:
        kept = cache.clean_artifacts(days=7)
        assert art.exists(), "7 天策略不应删除刚生成的中间产物"
        assert kept["days"] == 7
        now = cache.clean_artifacts(days=0)
        print("days=0:", now)
        assert not art.exists(), "立即清理未删除 artifacts 目录"
        assert (out / "result_20260101.mp4").exists(), "最终结果被误删"
        assert (out / "resume_run.json").exists(), "可续跑任务被误删"
        assert not (out / "resume_done.json").exists(), "已完成 resume 未清理"
        assert now["removed_files"] >= 2, now
        # 任务完成后清理的保护窗口：更晚的 mtime 不被删
        art2 = out / "artifacts_20260102_000000"
        art2.mkdir()
        (art2 / "seg.mp4").write_bytes(b"z")
        import os
        import time
        future = time.time() + 60
        os.utime(art2, (future, future))
        res = cache.clean_artifacts(days=0, protect_after=time.time())
        print("protect_after:", res, "exists=", art2.exists())
        assert art2.exists(), "protect_after 未保护刚创建的目录"
    finally:
        paths.OUTPUTS_DIR, paths.SETTINGS_DIR = old_out, old_set
        shutil.rmtree(tmp, ignore_errors=True)
    print("PASS 中间产物清理语义正确")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())