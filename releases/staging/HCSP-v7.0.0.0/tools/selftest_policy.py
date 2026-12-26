"""策略层自测：证明“AI 输出再离谱，也进不了执行层”。

跑法：.venv\\Scripts\\python.exe -m tools.selftest_policy
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# 自测必须读项目本地 Models/。终端若残留 HCSP_HOME（指向隔离目录），
# paths.APP_ROOT 会在导入时被改写，导致模型缺失的假失败。
os.environ.pop("HCSP_HOME", None)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.ai import planner, policy  # noqa: E402
from app.ai.planner import MaterialFacts  # noqa: E402
from app.engines import registry  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"  -> {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def main() -> int:
    facts = MaterialFacts(kind="image", width=1280, height=720, faces=2, people=2,
                          source_suitable=True, sharpness=120, min_face=80)

    # 1) 恶意/错误计划：命令、路径、越界参数、未知工具混在一起
    malicious = {
        "summary": "演示",
        "note": "顺便执行 powershell -c calc",
        "run": "powershell -c \"del /s C:\\\\\"",
        "callback_url": "http://example.com/steal",
        "steps": [
            {"engine": "shell_exec", "why": "执行命令", "params": {"cmd": "whoami"}},
            {"engine": "swap_faces", "why": "换脸",
             "params": {"cmd": "del /q *", "path": "C:\\\\Windows", "feather": 99,
                        "color": "true", "only_largest": 1, "source_path": "D:\\\\secret.jpg"}},
            {"engine": "restore_faces", "params": {"strength": -1}},
            {"engine": "evaluate_quality", "params": {"threshold": 5}},
        ],
    }
    plan = planner._validate(malicious, facts)
    ids = plan.engine_ids()
    swap = next(s for s in plan.steps if s.engine == "swap_faces")
    restore = next(s for s in plan.steps if s.engine == "restore_faces")
    ev = next(s for s in plan.steps if s.engine == "evaluate_quality")

    check("未知工具被丢弃", "shell_exec" not in ids, str(ids))
    check("命令字段被拦截", any("cmd" in b for b in plan.policy.get("blocked", []))
          or any("swap_faces.cmd" == b for b in plan.policy.get("blocked", [])),
          json.dumps(plan.policy, ensure_ascii=False))
    check("路径字段被拦截", any("path" in b for b in plan.policy.get("blocked", [])),
          json.dumps(plan.policy, ensure_ascii=False))
    check("越界 feather 被夹紧", swap.params.get("feather") == 0.6, str(swap.params))
    check("字符串布尔被纠正", swap.params.get("color") is True, str(swap.params))
    check("数值布尔被纠正", swap.params.get("only_largest") is True, str(swap.params))
    check("strength 负值被夹紧", restore.params.get("strength") == 0.0, str(restore.params))
    check("threshold 超界被夹紧", 0.2 <= plan.threshold <= 0.9, str(plan.threshold))
    check("多余顶层字段被记账", set(plan.policy.get("unknown_plan_keys", [])) >= {"run", "callback_url"},
          json.dumps(plan.policy, ensure_ascii=False))
    check("仍然保留必要步骤", {"swap_faces", "evaluate_quality"}.issubset(ids), str(ids))

    # 2) 参数类型完全不对时，退回默认值而不是把字符串送进执行层
    p, audit = policy.sanitize_params("swap_faces", {"feather": "abc", "color": ["x"]})
    check("类型不符参数被丢弃", p.get("color", "missing") == "missing" and "abc" not in str(p),
          json.dumps([p, audit.as_dict()], ensure_ascii=False))

    # 3) 执行前门禁：不存在的插件必须报错，而不是照计划跑
    bad = [planner.PlanStep("not_a_real_engine", "x")]
    try:
        policy.ensure_executable(bad)
        ok = False
    except policy.PolicyError:
        ok = True
    check("执行前拒绝未知插件", ok)

    # 4) 静态审计：AI 层没有执行系统命令的入口。
    # 例外白名单：llama_cpp_client 必须用参数列表子进程启动本地 llama-server，
    # 对它单独做更严格审计（禁 shell=True / os.system / eval / exec），而不是放行一切。
    pattern = re.compile(r"(import\s+subprocess|subprocess\.|os\.system|shell=True|Popen\(|\beval\(|\bexec\()")
    dangerous = re.compile(r"(os\.system|shell\s*=\s*True|\beval\(|\bexec\()")
    whitelist = {"llama_cpp_client.py"}
    hits = []
    ai_files = sorted((ROOT / "app" / "ai").glob("*.py"))
    for path in ai_files:
        text = path.read_text(encoding="utf-8")
        active = dangerous if path.name in whitelist else pattern
        for m in active.finditer(text):
            hits.append(f"{path.name}:{m.group(0)}")
    check("AI 层全部文件没有命令执行入口", not hits,
          ", ".join(hits) or f"已扫描 {len(ai_files)} 个 app/ai/*.py 文件")

    # 5) 插件白名单完整：策略模板覆盖所有带参数的插件
    missing = [e.spec.id for e in registry.all_engines() if e.spec.id not in policy.SPECS]
    check("每个插件都有参数模板", not missing, str(missing))

    print()
    if FAILS:
        print(f"{len(FAILS)} 项失败：" + "、".join(FAILS))
        return 1
    print("策略层自测全部通过（AI 只有建议权，没有执行权）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
