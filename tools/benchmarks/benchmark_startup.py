"""启动耗时对照：onefile / onedir / 源码三种运行方式的相对启动成本。

用法：
    # 源码基线
    .venv\\Scripts\\python.exe -m tools.bench_startup --source --runs 3
    # 打包产物对照（先分别构建两种形态）
    .venv\\Scripts\\python.exe -m tools.bench_startup --exe "dist\\app_onefile\\夜灵 AI Face Studio.exe" ^
        --exe "dist\\app_onedir\\夜灵 AI Face Studio.exe" --runs 3 --publish

口径（重要）：测量的是「进程启动 → `--shot` 截图完成并退出」的墙钟时间，
其中包含 `--shot` 固定的 5 秒窗口等待。两种形态相减即可近似得到 onefile
解包开销；**不是**纯冷启动毫秒数，也不是 UI 首帧时间。
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE_BASELINE = ROOT / "Cache" / "perf_baseline"
DOCS_STARTUP = ROOT / "docs" / "performance" / "startup_layout.json"
SHOT_WAIT_S = 5.0  # app.main --shot 固定等待


def _run_once(cmd: list[str], cwd: Path, shot: Path, timeout_s: float) -> dict:
    shot.unlink(missing_ok=True)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    t0 = time.perf_counter()
    proc = subprocess.run(cmd + ["--shot", str(shot)], cwd=str(cwd), env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=timeout_s)
    wall = time.perf_counter() - t0
    return {
        "wall_s": round(wall, 3),
        "shot_ok": shot.is_file(),
        "returncode": proc.returncode,
        "startup_estimate_s": round(max(0.0, wall - SHOT_WAIT_S), 3),
    }


def measure(label: str, cmd: list[str], cwd: Path, runs: int, timeout_s: float) -> dict:
    results = []
    with tempfile.TemporaryDirectory(prefix="hcsp_startup_") as tmp:
        shot_dir = Path(tmp)
        for i in range(runs):
            shot = shot_dir / f"shot_{i}.png"
            try:
                r = _run_once(cmd, cwd, shot, timeout_s)
            except subprocess.TimeoutExpired:
                r = {"wall_s": timeout_s, "shot_ok": False, "returncode": None,
                     "startup_estimate_s": None, "timeout": True}
            results.append(r)
            print(f"      [{label}] run {i + 1}/{runs}: {r['wall_s']}s · 截图={r['shot_ok']}", flush=True)
    walls = [r["wall_s"] for r in results if r["shot_ok"]]
    return {
        "label": label,
        "command": cmd,
        "runs": results,
        "median_wall_s": round(statistics.median(walls), 3) if walls else None,
        "median_startup_estimate_s": (round(max(0.0, statistics.median(walls) - SHOT_WAIT_S), 3)
                                      if walls else None),
        "ok_runs": len(walls),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="启动耗时对照（onefile / onedir / 源码）")
    parser.add_argument("--exe", action="append", default=[],
                        help="打包产物 exe 路径，可重复指定")
    parser.add_argument("--source", action="store_true", help="同时测量源码启动")
    parser.add_argument("--runs", type=int, default=3, help="每种方式重复次数")
    parser.add_argument("--timeout", type=float, default=180.0, help="单次超时（秒）")
    parser.add_argument("--publish", action="store_true",
                        help="同时写入 docs/performance/startup_layout.json")
    args = parser.parse_args()
    if not args.exe and not args.source:
        args.source = True

    groups: list[dict] = []
    if args.source:
        print("[startup] 源码 …", flush=True)
        groups.append(measure("source", [sys.executable, "-m", "app.main"],
                              ROOT, args.runs, args.timeout))
    for exe in args.exe:
        path = Path(exe).resolve()
        if not path.is_file():
            print(f"[startup] 跳过（不存在）：{path}", flush=True)
            continue
        layout = "onedir" if (path.parent / "_internal").is_dir() else "onefile"
        print(f"[startup] {layout} · {path.name} …", flush=True)
        groups.append(measure(f"{layout}:{path.parent.name}", [str(path)],
                              path.parent, args.runs, args.timeout))

    report = {
        "created": datetime.now().isoformat(timespec="seconds"),
        "metric": "spawn → --shot 退出墙钟时间（含固定 5s 等待），用于形态间相对比较",
        "shot_wait_s": SHOT_WAIT_S,
        "groups": groups,
    }
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    CACHE_BASELINE.mkdir(parents=True, exist_ok=True)
    out = CACHE_BASELINE / f"startup_{stamp}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print(f"[startup] 已写入 {out}", flush=True)
    if args.publish:
        DOCS_STARTUP.parent.mkdir(parents=True, exist_ok=True)
        DOCS_STARTUP.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
        print(f"[startup] 已发布 {DOCS_STARTUP}", flush=True)
    return 0 if any(g["ok_runs"] for g in groups) else 2


if __name__ == "__main__":
    raise SystemExit(main())
