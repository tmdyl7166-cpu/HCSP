"""性能基准共享工具：保存/加载/对比 JSON 基准，供 selftest_* 系列使用。

用法：
    python tools/selftest_xxx.py                 # 运行并保存结果到 Cache/perf_baseline/
    python tools/selftest_xxx.py --baseline f.json  # 与基准对比，回归超阈值则退出码 1
    python tools/selftest_xxx.py --report r.json    # 指定结果输出路径
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BASELINE_DIR = ROOT / "Cache" / "perf_baseline"


def make_parser(desc: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=desc)
    p.add_argument("--baseline", type=str, default="", help="对比基准 JSON 路径")
    p.add_argument("--report", type=str, default="", help="结果输出 JSON 路径")
    p.add_argument("--save-baseline", action="store_true", help="将本次结果保存为默认基准")
    return p


def save_result(name: str, result: dict, report_path: str = "",
                save_baseline: bool = False) -> Path:
    result.setdefault("created", time.strftime("%Y-%m-%d %H:%M:%S"))
    result.setdefault("name", name)
    if report_path:
        out = Path(report_path)
    else:
        BASELINE_DIR.mkdir(parents=True, exist_ok=True)
        out = BASELINE_DIR / f"{name}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")
    if save_baseline:
        base = BASELINE_DIR / f"{name}_baseline.json"
        base.write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")
        print(f"[baseline] 已保存基准：{base}")
    print(f"[report] 结果已写入：{out}")
    return out


def compare_latency(name: str, current: dict, baseline_path: str,
                    max_regression: float = 0.10) -> bool:
    """对比 P95 延迟；恶化超过 max_regression（默认 10%）判回归。

    current/baseline 结构：{"p50": x, "p95": y, "p99": z, ...}
    返回 True=通过，False=回归。
    """
    try:
        base = json.loads(Path(baseline_path).read_text("utf-8"))
    except Exception as exc:
        print(f"[compare] 基准读取失败：{exc}")
        return True  # 无基准不判失败
    ok = True
    for key in ("p50", "p95", "p99"):
        b = float(base.get(key, 0.0))
        c = float(current.get(key, 0.0))
        if b <= 0:
            continue
        delta = (c - b) / b
        flag = "OK" if delta <= max_regression else "REGRESSION"
        if delta > max_regression:
            ok = False
        print(f"[compare] {name}.{key}: 基准 {b:.2f} → 当前 {c:.2f} "
              f"({delta:+.1%}) {flag}")
    return ok


def percentile_stats(values: list[float]) -> dict:
    import numpy as np
    if not values:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0, "avg": 0.0, "n": 0}
    arr = np.asarray(values, dtype=np.float64)
    return {"p50": round(float(np.percentile(arr, 50)), 3),
            "p95": round(float(np.percentile(arr, 95)), 3),
            "p99": round(float(np.percentile(arr, 99)), 3),
            "avg": round(float(arr.mean()), 3),
            "n": len(values)}