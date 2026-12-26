"""ORT 执行模式/线程梯度基准：SEQUENTIAL vs PARALLEL × intra 1/2/4/8。

只用 CPUExecutionProvider 做可复现基线；CUDA/TensorRT/DML 不在此脚本伪造，
由 selftest_backend.py 单独验证。默认输出 Cache/m1_regression/ort_last_run.json。
"""
from __future__ import annotations

import argparse
import gc
import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import statistics
import subprocess
import sys
import time
import ctypes
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core.error_log import note_swallowed

from app.core.model_manager import RuntimeConfig, build_session_options, _ensure_ort  # noqa: E402

ort = _ensure_ort()

_candidates = [ROOT / "Models" / "arcface_w600k_r50.onnx",
               ROOT / "Models" / "insightface" / "arcface_w600k_r50.onnx"]
MODEL = next((p for p in _candidates if p.exists()), _candidates[0])
INSWAPPER = ROOT / "Models" / "inswapper_128.onnx"
GFPGAN = ROOT / "Models" / "gfpgan_1.4.onnx"
BASELINE = ROOT / "docs" / "performance" / "baseline_ort.json"
OUT = ROOT / "Cache" / "m1_regression" / "ort_last_run.json"
ITERATIONS = 60
WARMUP = 5
BATCHES = 2
MEM_ITERATIONS = 12


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD),
                ("dwHighDateTime", wintypes.DWORD)]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.GetProcessTimes.argtypes = [wintypes.HANDLE,
                                 ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME),
                                 ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME)]
_k32.GetProcessTimes.restype = wintypes.BOOL


def process_cpu_seconds() -> float:
    """Windows 进程 CPU 时间（含所有推理线程），避免 time.process_time 的 0 值。"""
    handle = _k32.GetCurrentProcess()
    create, exit_, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
    if not _k32.GetProcessTimes(handle, ctypes.byref(create), ctypes.byref(exit_),
                               ctypes.byref(kernel), ctypes.byref(user)):
        return 0.0

    def secs(ft: FILETIME) -> float:
        return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7

    return secs(kernel) + secs(user)


def pct(values: list[float], q: float) -> float:
    return float(np.percentile(np.asarray(values, dtype=np.float64), q)) if values else 0.0


def gpu_memory_mb() -> float | None:
    """有 NVIDIA 驱动时读显存；没有则写 null，不能伪造 0 当真实峰值。"""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return float(out.stdout.strip().splitlines()[0])
    except Exception as exc:
        note_swallowed('tools/selftest_ort_perf.py:83 gpu_memory_mb', exc)
    return None


def measure(label: str, mode: str, threads: int, mem_pattern: bool = False) -> dict:
    cfg = RuntimeConfig(execution_mode=mode, intra_op_threads=threads,
                        inter_op_threads=1, enable_mem_pattern=mem_pattern,
                        providers=("CPUExecutionProvider",))
    so = build_session_options(cfg)
    t0 = time.perf_counter()
    sess = ort.InferenceSession(str(MODEL), sess_options=so,
                                providers=["CPUExecutionProvider"])
    create_ms = (time.perf_counter() - t0) * 1000.0
    inp = sess.get_inputs()[0]
    shape = [1, 3, 112, 112]
    feed = {inp.name: np.zeros(shape, dtype=np.float32)}
    for _ in range(WARMUP):
        sess.run(None, feed)
    time.sleep(0.05)
    wall0 = time.perf_counter()
    cpu0 = process_cpu_seconds()
    lat: list[float] = []
    p50s, p95s, p99s = [], [], []
    failures = 0
    for _ in range(BATCHES):
        batch = []
        for _ in range(ITERATIONS):
            t = time.perf_counter()
            try:
                sess.run(None, feed)
                batch.append((time.perf_counter() - t) * 1000.0)
            except Exception:
                failures += 1
        if batch:
            lat.extend(batch)
            p50s.append(pct(batch, 50))
            p95s.append(pct(batch, 95))
            p99s.append(pct(batch, 99))
    wall = time.perf_counter() - wall0
    time.sleep(0.05)
    cpu = process_cpu_seconds() - cpu0
    actual = list(sess.get_providers())
    gpu_used = gpu_memory_mb()
    del sess
    gc.collect()
    return {
        "label": label,
        "execution_mode": mode,
        "intra_op_threads": threads,
        "inter_op_threads": 1,
        "enable_mem_pattern": mem_pattern,
        "requested_providers": ["CPUExecutionProvider"],
        "actual_providers": actual,
        "session_create_ms": round(create_ms, 1),
        "iterations": ITERATIONS,
        "batches": BATCHES,
        "failures": failures,
        "failure_rate": round(failures / max(1, ITERATIONS * BATCHES), 4),
        "p50_ms": round(pct(lat, 50), 2),
        "p95_ms": round(pct(lat, 95), 2),
        "p99_ms": round(pct(lat, 99), 2),
        "batch_p95_ms": [round(v, 2) for v in p95s],
        "avg_ms": round(statistics.mean(lat), 2) if lat else None,
        "min_ms": round(min(lat), 2) if lat else None,
        "max_ms": round(max(lat), 2) if lat else None,
        "process_cpu_percent": round(cpu / max(1e-9, wall) * 100.0, 1),
        "gpu_memory_mb_after": gpu_used,
        "status": ("PASS" if actual == ["CPUExecutionProvider"] and not failures
                   else ("PARTIAL" if actual == ["CPUExecutionProvider"] else "FALLBACK")),
    }


def measure_mem_pattern(model_key: str, path: Path, shapes: dict[str, tuple],
                        create_only: bool = False) -> list[dict]:
    """同一模型/输入形状只切换 enable_mem_pattern，给出可复核对照。"""
    rows: list[dict] = []
    if not path.exists():
        return [{"model": model_key, "status": "BLOCKED",
                 "note": f"缺少模型：{path.name}"}]
    for enabled in (False, True):
        row = {"model": model_key, "path": path.name,
               "input_shapes": {k: list(v) for k, v in shapes.items()},
               "enable_mem_pattern": enabled, "session_create_ms": None,
               "p50_ms": None, "p95_ms": None, "p99_ms": None,
               "failures": 0, "status": "NOT RUN", "note": ""}
        try:
            so = build_session_options(RuntimeConfig(
                execution_mode="sequential", intra_op_threads=0,
                inter_op_threads=1, enable_mem_pattern=enabled,
                providers=("CPUExecutionProvider",)))
            t0 = time.perf_counter()
            sess = ort.InferenceSession(str(path), sess_options=so,
                                        providers=["CPUExecutionProvider"])
            row["session_create_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
            if create_only:
                row["status"] = "SESSION_ONLY"
                row["note"] = "只验证会话创建，不做推理（GFPGAN 512 CPU 单帧约 86 秒）"
                del sess
                gc.collect()
                rows.append(row)
                continue
            inputs = {i.name: i for i in sess.get_inputs()}
            feed = {}
            for name, shape in shapes.items():
                if name not in inputs:
                    raise RuntimeError(f"输入名不匹配：期望 {name}，实际 {list(inputs)}")
                feed[name] = np.zeros(shape, dtype=np.float32)
            for _ in range(2):
                sess.run(None, feed)
            lat = []
            for _ in range(MEM_ITERATIONS):
                t = time.perf_counter()
                try:
                    sess.run(None, feed)
                    lat.append((time.perf_counter() - t) * 1000.0)
                except Exception:
                    row["failures"] += 1
            row["p50_ms"] = round(pct(lat, 50), 2) if lat else None
            row["p95_ms"] = round(pct(lat, 95), 2) if lat else None
            row["p99_ms"] = round(pct(lat, 99), 2) if lat else None
            row["status"] = "PASS" if lat and not row["failures"] else "PARTIAL"
            del sess
            gc.collect()
        except Exception as exc:
            row["status"] = "ERROR"
            row["note"] = f"{type(exc).__name__}: {exc}"
        rows.append(row)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT), help="本次证据；默认只写 Cache")
    ap.add_argument("--baseline", default=str(BASELINE), help="只读对比基线")
    ap.add_argument("--no-compare", action="store_true")
    ap.add_argument("--update-baseline", action="store_true",
                    help="显式确认：无回归时更新 --baseline 指定的已发布基线")
    ap.add_argument("--skip-mem-pattern", action="store_true",
                    help="跳过 enable_mem_pattern 模型/形状矩阵，仅跑线程梯度")
    args = ap.parse_args()
    out_path = Path(args.out).expanduser().resolve()
    baseline_path = Path(args.baseline).expanduser().resolve()
    if not MODEL.exists():
        print(f"缺少模型：{MODEL}")
        return 2

    configs = []
    for mode in ("sequential", "parallel"):
        for threads in (1, 2, 4, 8):
            label = f"{mode}_intra{threads}"
            try:
                r = measure(label, mode, threads)
                configs.append(r)
                print(f"{label}: p50={r['p50_ms']}ms p95={r['p95_ms']}ms "
                      f"cpu={r['process_cpu_percent']}% create={r['session_create_ms']}ms")
            except Exception as exc:
                configs.append({"label": label, "execution_mode": mode,
                                "intra_op_threads": threads, "status": "ERROR",
                                "error": str(exc)})
                print(f"{label}: ERROR {exc}")

    baseline = {"created_at": datetime.now().isoformat(timespec="seconds"),
                "machine": {"cpu_count": os.cpu_count(), "providers": ort.get_available_providers()},
                "model": MODEL.name, "iterations": ITERATIONS, "batches": BATCHES,
                "configs": {c["label"]: c for c in configs}}
    if not args.skip_mem_pattern:
        mem_rows = []
        mem_rows += measure_mem_pattern(
            "arcface", MODEL, {"input": (1, 3, 112, 112)})
        mem_rows += measure_mem_pattern(
            "inswapper", INSWAPPER,
            {"target": (1, 3, 128, 128), "source": (1, 512)})
        mem_rows += measure_mem_pattern(
            "gfpgan", GFPGAN, {"input": (1, 3, 512, 512)}, create_only=True)
        baseline["mem_pattern_matrix"] = mem_rows
        mem_errors = sum(1 for r in mem_rows if r.get("status") == "ERROR")
    else:
        baseline["mem_pattern_matrix"] = []
        baseline["mem_pattern_matrix_note"] = "本次按 --skip-mem-pattern 跳过"
        mem_errors = 0
    baseline["gpu_memory_mb_after"] = gpu_memory_mb()
    baseline["gpu_memory_note"] = ("无 NVIDIA 驱动时写 null；CPU 基准不产生 GPU 显存峰值"
                                   if gpu_memory_mb() is None else "nvidia-smi 实测已用显存")
    regressions: list[dict] = []
    tail_warnings: list[dict] = []
    if baseline_path.exists() and not args.no_compare:
        try:
            old = json.loads(baseline_path.read_text("utf-8"))
            for label, cur in baseline["configs"].items():
                prev = (old.get("configs") or {}).get(label)
                if not prev or not prev.get("p95_ms") or not cur.get("p95_ms"):
                    continue
                p95_delta = (cur["p95_ms"] - prev["p95_ms"]) / prev["p95_ms"]
                p50_delta = ((cur.get("p50_ms", 0.0) - prev.get("p50_ms", 0.0))
                             / max(1e-9, prev.get("p50_ms", 0.0)))
                if p95_delta > 0.10:
                    item = {"label": label, "old_p95": prev["p95_ms"],
                            "new_p95": cur["p95_ms"],
                            "p95_delta_percent": round(p95_delta * 100, 2),
                            "p50_delta_percent": round(p50_delta * 100, 2)}
                    # P95 尾延迟受系统抢占影响很大；P50 同时恶化才判代码回归，
                    # 只有尾部变差时记录为 TAIL_NOISE，避免把 OS 调度噪声当代码退化。
                    if p50_delta > 0.10:
                        regressions.append(item)
                    else:
                        tail_warnings.append(item)
        except Exception as exc:
            baseline["baseline_compare_error"] = str(exc)

    errors = sum(1 for c in configs if c.get("status") == "ERROR") + mem_errors
    status = "REGRESSION" if regressions else (
        "PASS_WITH_WARNINGS" if tail_warnings else ("PARTIAL" if errors else "PASS"))
    baseline["status"] = status
    baseline["regressions"] = regressions
    baseline["p95_tail_warnings"] = tail_warnings
    baseline["baseline_source"] = str(baseline_path)
    baseline["latency_excludes_warmup_iterations"] = WARMUP
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), "utf-8")
    target = out_path
    if args.update_baseline:
        if regressions:
            print("存在回归，拒绝更新已发布基线；本次证据仍只写 --out")
        else:
            baseline_path.parent.mkdir(parents=True, exist_ok=True)
            baseline_path.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), "utf-8")
            target = baseline_path
    print(f"\n状态：{status}；回归 {len(regressions)} 项；P95 尾噪 {len(tail_warnings)} 项；输出 {target}")
    if regressions:
        for r in regressions:
            print(f"  REGRESSION {r}")
    if tail_warnings:
        for r in tail_warnings:
            print(f"  TAIL_NOISE {r}")
    for r in baseline.get("mem_pattern_matrix") or []:
        print(f"  MEM {r.get('model')} pattern={r.get('enable_mem_pattern')} "
              f"create={r.get('session_create_ms')}ms p50={r.get('p50_ms')}ms "
              f"status={r.get('status')} {r.get('note','')}")
    return 0 if status in ("PASS", "PASS_WITH_WARNINGS") else 1


if __name__ == "__main__":
    raise SystemExit(main())
