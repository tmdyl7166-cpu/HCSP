"""推理后端分层验证：CUDA / TensorRT / DML / CPU 独立尝试，不伪造 GPU 结果。

没有对应硬件或运行库时明确写 NOT RUN/BLOCKED；ORT 静默回退 CPU 时写 FALLBACK，
而不是把 CPU 结果冒充 GPU 通过。
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import json
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core.error_log import note_swallowed

from app.core.model_manager import RuntimeConfig, build_session_options, _ensure_ort  # noqa: E402

ort = _ensure_ort()
MODEL = next((p for p in (ROOT / "Models" / "insightface" / "arcface_w600k_r50.onnx",
                          ROOT / "Models" / "arcface_w600k_r50.onnx") if p.exists()), None)
OUT = ROOT / "Cache" / "m1_regression" / "backend_matrix.json"
PROVIDERS = [("CUDA", "CUDAExecutionProvider"),
             ("TensorRT", "TensorrtExecutionProvider"),
             ("DML", "DmlExecutionProvider"),
             ("CPU", "CPUExecutionProvider")]


def gpu_memory_mb() -> float | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used",
                              "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return float(out.stdout.strip().splitlines()[0])
    except Exception as exc:
        note_swallowed('tools/selftest_backend.py:44 gpu_memory_mb', exc)
    return None


def parse_node_assignment(profile_path: str) -> dict:
    """从 ORT profiling JSON 统计每个图节点实际落在哪个 EP，而不是只看会话列表。"""
    raw = Path(profile_path).read_text("utf-8", errors="replace")
    raw = re.sub(r",\s*\]", "]", raw)
    data = json.loads(raw)
    nodes: dict[str, str] = {}
    for event in data:
        if event.get("cat") != "Node":
            continue
        args = event.get("args") or {}
        provider = str(args.get("provider") or "")
        index = str(args.get("node_index") or "")
        if provider and index:
            nodes[index] = provider
    counts = dict(Counter(nodes.values()))
    return {"node_count": len(nodes), "provider_counts": counts,
            "events": len(data)}


def probe(label: str, provider: str) -> dict:
    available = list(ort.get_available_providers())
    row = {"label": label, "requested_provider": provider,
           "available_providers": available, "status": "NOT RUN",
           "init_ms": None, "first_inference_ms": None, "p50_ms": None,
           "actual_providers": [], "fallback_to_cpu": False,
           "node_count": 0, "node_provider_counts": {},
           "node_assignment_verified": False, "fully_on_requested_provider": None,
           "gpu_memory_mb_before": gpu_memory_mb(), "gpu_memory_mb_after": None,
           "error": ""}
    if provider not in available:
        row["status"] = "BLOCKED"
        row["error"] = f"{provider} 不在 ORT 可用后端列表，本机无法验证"
        return row
    profile_path = None
    try:
        so = build_session_options(RuntimeConfig(providers=(provider, "CPUExecutionProvider")))
        so.enable_profiling = True
        so.profile_file_prefix = str(ROOT / "Cache" / f"ort_backend_{label.lower()}")
        t0 = time.perf_counter()
        provider_list = ([provider] if provider == "CPUExecutionProvider"
                         else [provider, "CPUExecutionProvider"])
        sess = ort.InferenceSession(str(MODEL), sess_options=so, providers=provider_list)
        row["init_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
        row["actual_providers"] = list(sess.get_providers())
        row["fallback_to_cpu"] = provider not in row["actual_providers"]
        feed = {sess.get_inputs()[0].name: np.zeros((1, 3, 112, 112), np.float32)}
        t = time.perf_counter()
        sess.run(None, feed)
        row["first_inference_ms"] = round((time.perf_counter() - t) * 1000.0, 2)
        lat = []
        for _ in range(10):
            t = time.perf_counter()
            sess.run(None, feed)
            lat.append((time.perf_counter() - t) * 1000.0)
        row["p50_ms"] = round(float(np.percentile(lat, 50)), 2)
        row["gpu_memory_mb_after"] = gpu_memory_mb()
        profile_path = sess.end_profiling()
        assignment = parse_node_assignment(profile_path)
        row["node_count"] = assignment["node_count"]
        row["node_provider_counts"] = assignment["provider_counts"]
        row["node_assignment_verified"] = bool(assignment["node_count"])
        actual_counts = row["node_provider_counts"]
        row["fully_on_requested_provider"] = (
            bool(actual_counts) and set(actual_counts) == {provider})
        if row["fallback_to_cpu"]:
            row["status"] = "FALLBACK"
        elif not row["fully_on_requested_provider"]:
            row["status"] = "PARTIAL"
            row["error"] = f"并非所有节点都在 {provider}：{actual_counts}"
        else:
            row["status"] = "PASS"
        del sess
    except Exception as exc:
        row["status"] = "ERROR"
        row["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if profile_path:
            try:
                Path(profile_path).unlink(missing_ok=True)
            except Exception as exc:
                note_swallowed('tools/selftest_backend.py:128 probe', exc)
    return row


def main() -> int:
    if MODEL is None:
        print("缺少 arcface 模型，无法验证后端")
        return 2
    rows = [probe(label, provider) for label, provider in PROVIDERS]
    status = "PASS" if rows[-1]["status"] == "PASS" else "FAIL"
    payload = {"status": status, "created_at": datetime.now().isoformat(timespec="seconds"),
               "model": MODEL.name, "rows": rows,
               "note": "GPU 后端只有在对应硬件/运行库存在时才执行；BLOCKED/NOT RUN 不代表失败。"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
    for r in rows:
        print(f"{r['label']:8} {r['status']:8} init={r['init_ms']}ms "
              f"p50={r['p50_ms']}ms actual={r['actual_providers']} "
              f"nodes={r['node_provider_counts']} {r['error']}")
    print(f"\n总状态：{status}；输出 {OUT}")
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
