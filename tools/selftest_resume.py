"""分片输出与断点续跑自测：

1) 正常分片跑完：分片数、帧数、成片帧数一致；
2) 真杀进程：跑到第 2 片时强制结束子进程；
3) 续跑：从断点继续，成片帧数与分片帧数总和都等于目标帧数（不丢帧、不重复）。
"""
from __future__ import annotations

import glob
import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.core.error_log import note_swallowed

import cv2  # noqa: E402
from app.ai import assistant  # noqa: E402
from app.core import audio  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "Cache", "resume_test")
SOURCE = os.path.join(ROOT, "assets", "demo", "source_face.jpg")
TARGET = os.path.join(ROOT, "Cache", "demo", "target_video.mp4")
CLIP = os.path.join(CACHE, "clip_single_face.mp4")

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    _results.append((name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f"  · {detail}" if detail else ""))


def count_frames(path: str) -> int:
    cap = cv2.VideoCapture(path)
    n = 0
    while True:
        ok, _ = cap.read()
        if not ok:
            break
        n += 1
    cap.release()
    return n


def make_clip() -> bool:
    """从 5 人合影视频里裁出 1 张脸、2 秒的小片段，让测试跑得快。"""
    if os.path.exists(CLIP):
        return True
    cmd = [audio.ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
           "-ss", "0", "-t", "2", "-i", TARGET,
           "-vf", "crop=320:320:480:60,scale=320:320",
           "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", CLIP]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    return p.returncode == 0 and os.path.exists(CLIP)


def read_state(out_dir: str) -> tuple[str, dict] | tuple[None, None]:
    files = sorted(glob.glob(os.path.join(out_dir, "resume_*.json")))
    if not files:
        return None, None
    path = files[-1]
    # Windows 上原子替换/杀毒索引器会瞬态占用刚落盘的状态文件，读取侧短暂退避重试；
    # 重试耗尽仍按原异常抛出，不掩盖真实损坏。
    last_exc: Exception | None = None
    for i in range(6):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return path, json.load(f)
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.05 * (i + 1))
    assert last_exc is not None
    raise last_exc


def test_fresh() -> None:
    print("\n[1] 正常分片")
    out = os.path.join(CACHE, "fresh")
    res = assistant.run_video(SOURCE, CLIP, "基础换脸", out, use_ai=False,
                              max_frames=12, segment_frames=6, force_restore=False)
    _, st = read_state(out)
    check("分片数为 2", len(st["segments"]) == 2, len(st["segments"]))
    check("分片帧数累计 12", sum(s["frames"] for s in st["segments"]) == 12,
          [s["frames"] for s in st["segments"]])
    check("成片帧数 12", count_frames(res["output"]) == 12, count_frames(res["output"]))
    check("状态标记完成", st.get("status") == "done")
    check("成片带台账", os.path.exists(res["pipeline"]))


def test_crash_and_resume() -> None:
    print("\n[2] 杀进程 + 续跑")
    out = os.path.join(CACHE, "crash")
    shutil.rmtree(out, ignore_errors=True)   # 每次都从干净目录开始，避免读到上次已完成的状态
    os.makedirs(out, exist_ok=True)
    code = f"""
import os, sys, time
sys.path.insert(0, r'{ROOT}')
from app.ai import assistant
open(r'{out}\\child.pid', 'w').write(str(os.getpid()))
def slow(pct, msg):
    time.sleep(0.25)          # 放慢进度回调，留出“跑到一半被杀”的窗口
assistant.run_video(r'{SOURCE}', r'{CLIP}', '基础换脸', r'{out}',
                    use_ai=False, max_frames=24, segment_frames=6, force_restore=False,
                    progress=slow)
"""
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    killed = False
    deadline = time.time() + 120
    while time.time() < deadline:
        _, st = read_state(out)
        if st and st.get("segments") and len(st["segments"]) >= 2:
            # venv 启动器会再拉起真实解释器；杀子进程自己写下的 pid 整棵树
            pidfile = os.path.join(out, "child.pid")
            pid = proc.pid
            if os.path.exists(pidfile):
                try:
                    pid = int(open(pidfile, "r", encoding="utf-8").read().strip())
                except Exception as exc:
                    note_swallowed('tools/selftest_resume.py:114 test_crash_and_resume', exc)
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, text=True)
            killed = True
            break
        if proc.poll() is not None:
            break
        time.sleep(0.5)
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)
    check("进程确实被杀", killed, f"returncode={proc.returncode}")

    path, st = read_state(out)
    check("中断点在 2 片之后", bool(st) and len(st["segments"]) >= 2,
          f"done={st.get('done_frames') if st else None}")
    check("界面能发现续跑点", bool(assistant.find_resumable(out)),
          assistant.find_resumable(out))
    check("中断时状态不是 done", st.get("status") != "done", st.get("status"))

    # 模拟分片文件损坏：把最后一个分片截成空文件，续跑应先丢弃它再补帧
    last_seg = st["segments"][-1]["path"]
    with open(last_seg, "wb"):
        pass
    res = assistant.resume_video(out, st["stamp"])
    _, st2 = read_state(out)
    check("损坏分片被丢弃", res.get("repaired_segments", 0) >= 1,
          res.get("repaired_segments"))
    check("续跑后状态为 done", st2.get("status") == "done", st2.get("status"))
    check("续跑后分片总和 24", sum(s["frames"] for s in st2["segments"]) == 24,
          [s["frames"] for s in st2["segments"]])
    check("成片帧数 24（不丢不重）", count_frames(res["output"]) == 24,
          count_frames(res["output"]))
    check("续跑报告记录损坏分片", "丢弃" in open(res["report"], encoding="utf-8").read())
    check("续跑报告存在", os.path.exists(res["report"]), res["report"])
    check("续跑台账存在", os.path.exists(res["pipeline"]), res["pipeline"])


def main() -> int:
    os.makedirs(CACHE, exist_ok=True)
    print("分片输出 / 断点续跑自测")
    print("-" * 56)
    check("测试片段可用", make_clip(), CLIP)
    test_fresh()
    test_crash_and_resume()
    passed = sum(1 for _, ok, _ in _results if ok)
    print("-" * 56)
    print(f"结果：{passed}/{len(_results)} 通过")
    return 0 if passed == len(_results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
