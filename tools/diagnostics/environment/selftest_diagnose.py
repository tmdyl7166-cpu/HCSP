"""任务诊断自测：台账 → 中文原因 → 建议（规则与 AI 两条路径）。

跑法：.venv\\Scripts\\python.exe -m tools.selftest_diagnose
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from app.ai import diagnose  # noqa: E402
from app.pipeline import Ledger  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"  -> {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def _fake_failed_ledger(path: str) -> None:
    lg = Ledger(path, "image")
    a = lg.start("swap")
    lg.fail(a, "换脸模型未就绪")
    b = lg.start("export")
    lg.ok(b)


def main() -> int:
    # 1) 规则路径：身份不达标
    with tempfile.TemporaryDirectory() as tmp:
        p = str(Path(tmp) / "pipe_rule.json")
        _fake_failed_ledger(p)
        out = diagnose.explain(p, {"verdict": "retry", "defect": "identity"}, use_ai=False)
        check("规则诊断给出结论", bool(out.get("summary")), out.get("summary", ""))
        check("规则诊断定位到失败步骤", any("swap" in c for c in out["causes"]), str(out["causes"]))
        check("规则诊断给出可执行建议", len(out["suggestions"]) >= 1, str(out["suggestions"]))
        check("规则路径标注来源", "规则" in out.get("source", ""), out.get("source", ""))

    # 2) 真实台账（上一步强制返工留下的）走 AI 诊断
    cands = sorted(Path(ROOT / "Cache" / "pipe_retry2").glob("pipeline_*.json"))
    if not cands:
        print("SKIP  没有可用的返工台账")
    else:
        ledger = str(cands[-1])
        q = {"verdict": "retry", "defect": "identity",
             "identity_best": 0.8, "reason": "身份相似度偏低"}
        out = diagnose.explain(ledger, q, use_ai=True)
        print(json.dumps(out, ensure_ascii=False, indent=2)[:600])
        check("AI 诊断返回结构化结论", bool(out.get("summary")) and bool(out.get("causes")),
              out.get("source", ""))
        check("AI 诊断如实标注来源", out.get("source", "").startswith(("AI", "规则")),
              out.get("source", ""))
        check("诊断提到返工或身份问题",
              any(("返工" in x or "身份" in x or "换脸" in x) for x in out["causes"]),
              str(out["causes"]))

    print()
    if FAILS:
        print(f"{len(FAILS)} 项失败：" + "、".join(FAILS))
        return 1
    print("任务诊断自测全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
