"""M1 性能回归套件：串行执行全部自检并汇总 JSON。

默认证据只写 ``Cache/m1_regression/``，不改动版本库。只有显式传入
``--publish`` 且全部脚本通过时，才复制到 ``docs/performance/``。
ORT 延迟只统计预热完成后的正式迭代，不把 Session 创建计入 P50/P95。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
from app.core.error_log import note_swallowed

ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = ROOT / "Cache" / "m1_regression"
PUBLISHED_DIR = ROOT / "docs" / "performance"
OUT = CACHE_DIR / "m1_regression.json"
EVIDENCE_FILES = [
    "performance_monitor.json", "session_lifecycle.json",
    "identity_multifactor.json", "gfpgan_gate.json", "degradation.json",
    "realtime_tracking.json", "backend_matrix.json", "ort_last_run.json",
]
SCRIPTS = [
    ("performance_monitor", "tools/selftest_performance_monitor.py"),
    ("session_lifecycle", "tools/selftest_session_lifecycle.py"),
    ("identity_multifactor", "tools/selftest_identity.py"),
    ("gfpgan_gate", "tools/selftest_gfpgan_gate.py"),
    ("degradation", "tools/selftest_degradation.py"),
    ("realtime_tracking", "tools/selftest_realtime_tracking.py"),
    ("backend_matrix", "tools/selftest_backend.py"),
    ("ort_baseline", "tools/selftest_ort_perf.py"),
]


def run_one(name: str, script: str, timeout: int) -> dict:
    t0 = time.perf_counter()
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    proc = subprocess.run([sys.executable, str(ROOT / script)], cwd=str(ROOT),
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=env)
    tail = "\n".join((proc.stdout or "").strip().splitlines()[-8:])
    return {"name": name, "script": script, "returncode": proc.returncode,
            "seconds": round(time.perf_counter() - t0, 1),
            "status": "PASS" if proc.returncode == 0 else "FAIL",
            "tail": tail, "stderr_tail": (proc.stderr or "").strip()[-500:]}


def machine_load() -> dict:
    """记录启动回归时的 CPU/RAM 负载；无 psutil 时使用 Windows CIM。"""
    try:
        import psutil
        return {"cpu_percent": psutil.cpu_percent(interval=1.0),
                "memory_percent": psutil.virtual_memory().percent}
    except ImportError as exc:
        note_swallowed('tools/run_m1_regression.py:59 machine_load', exc)
    except Exception as exc:
        return {"probe_error": str(exc)}
    if os.name == "nt":
        script = (
            "$os=Get-CimInstance Win32_OperatingSystem; "
            "$s=Get-Counter '\\Processor(_Total)\\% Processor Time' "
            "-SampleInterval 1 -MaxSamples 3; "
            "$v=@($s.CounterSamples | ForEach-Object {$_.CookedValue}); "
            "@{cpu_percent=[math]::Round(($v|Measure-Object -Average).Average,1); "
            "cpu_samples=@($v|ForEach-Object {[math]::Round($_,1)}); "
            "memory_percent=[math]::Round((1-$os.FreePhysicalMemory/"
            "$os.TotalVisibleMemorySize)*100,1)} | ConvertTo-Json -Compress")
        try:
            proc = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                                  capture_output=True, text=True, timeout=10)
            if proc.returncode == 0:
                return json.loads(proc.stdout)
        except Exception as exc:
            return {"probe_error": str(exc)}
    return {"probe_error": "没有可用的 CPU/RAM 负载探针"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(OUT), help="本次汇总 JSON；默认只写 Cache")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--publish", action="store_true",
                    help="显式确认：全数通过后将证据发布到 docs/performance")
    args = ap.parse_args()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    machine = machine_load()

    rows = []
    for name, script in SCRIPTS:
        print(f"== {name} ==", flush=True)
        try:
            row = run_one(name, script, args.timeout)
        except subprocess.TimeoutExpired:
            row = {"name": name, "script": script, "returncode": -1,
                   "seconds": args.timeout, "status": "TIMEOUT",
                   "tail": "", "stderr_tail": ""}
        rows.append(row)
        print(f"{row['status']} {row['seconds']}s\n{row['tail']}\n", flush=True)
    status = "PASS" if all(r["status"] == "PASS" for r in rows) else "FAIL"
    payload = {"status": status, "created_at": datetime.now().isoformat(timespec="seconds"),
               "machine": machine, "evidence_dir": str(CACHE_DIR),
               "warmup_and_first_call_excluded_from_ort_latency": True,
               "rows": rows}
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")

    if args.publish and status == "PASS":
        PUBLISHED_DIR.mkdir(parents=True, exist_ok=True)
        published = []
        for name in EVIDENCE_FILES:
            source = CACHE_DIR / name
            if source.is_file():
                shutil.copy2(source, PUBLISHED_DIR / name)
                published.append(name)
        payload["published"] = published
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
        shutil.copy2(out, PUBLISHED_DIR / "m1_regression.json")
    elif args.publish:
        payload["publish_skipped"] = "仅全数通过时允许发布证据"
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
    print(f"M1 回归：{status}；本次证据 {out}")
    if args.publish and status == "PASS":
        print(f"已按显式确认发布到 {PUBLISHED_DIR}")
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
