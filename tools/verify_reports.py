"""报告一致性门禁（v6.3.1）。

解决的问题：v6.3.0 的最终审计报告里写的静态检查警告数量（19）与
``reports/static_check.md`` 实际生成的（7）不一致——人工抄写数字必然漂移。

做法：审计报告里放一个机器可读区块，数字取自生成的报告文件；本工具
逐项比对，不一致直接返回非 0，CI 与交付前都必须通过。

用法::

    python -m tools.verify_reports                 # 校验静态检查事实（可跨环境复现）
    python -m tools.verify_reports --strict-tests  # 同时校验测试数量（交付前在本机运行）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDIT_REPORT = ROOT / "docs" / "audit" / "FINAL_AUDIT_REPORT.md"
STATIC_JSON = ROOT / "reports" / "static_check.json"
TEST_JSON = ROOT / "reports" / "test_results.json"

BEGIN = "<!-- REPORT_FACTS_BEGIN -->"
END = "<!-- REPORT_FACTS_END -->"

#: 审计报告区块里允许的事实键（其它键忽略，避免文档加说明就失败）
FACT_KEYS = (
    "static_check_files", "static_check_errors", "static_check_warnings",
    "test_items", "test_passed", "test_failed", "test_error", "test_not_run",
    "test_cases",
)


def _parse_facts(text: str) -> tuple[dict[str, int], list[str]]:
    facts: dict[str, int] = {}
    problems: list[str] = []
    if BEGIN not in text or END not in text:
        return facts, [f"{AUDIT_REPORT.name} 缺少 {BEGIN} / {END} 事实区块"]
    block = text.split(BEGIN, 1)[1].split(END, 1)[0]
    for line in block.splitlines():
        row = line.strip().lstrip("-").strip()
        if not row:
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*[:：]\s*(-?\d+)", row)
        if not m:
            continue
        key = m.group(1)
        if key in FACT_KEYS:
            facts[key] = int(m.group(2))
    missing = [k for k in ("static_check_files", "static_check_errors",
                           "static_check_warnings", "test_items", "test_passed",
                           "test_failed", "test_error", "test_not_run",
                           "test_cases") if k not in facts]
    if missing:
        problems.append("审计报告事实区块缺少字段：" + "、".join(missing))
    return facts, problems


def _actual_facts(*, strict_tests: bool = False) -> tuple[dict[str, int], list[str]]:
    problems: list[str] = []
    actual: dict[str, int] = {}
    try:
        static = json.loads(STATIC_JSON.read_text("utf-8"))
    except Exception as exc:
        return actual, [f"读取 {STATIC_JSON.name} 失败：{exc}（请先运行 python -m tools.static_check）"]
    actual.update({
        "static_check_files": int(static.get("files") or 0),
        "static_check_errors": int(static.get("errors") or 0),
        "static_check_warnings": int(static.get("warnings") or 0),
    })
    if not strict_tests:
        return actual, problems
    try:
        tests = json.loads(TEST_JSON.read_text("utf-8"))
        summary = tests.get("summary") or {}
    except Exception as exc:
        return actual, [f"读取 {TEST_JSON.name} 失败：{exc}（请先运行 python -m tools.test_runner --suite all）"]
    actual.update({
        "test_items": int(summary.get("total") or 0),
        "test_passed": int(summary.get("passed") or 0),
        "test_failed": int(summary.get("failed") or 0),
        "test_error": int(summary.get("error") or 0),
        "test_not_run": int(summary.get("not_run") or 0),
        "test_cases": int(summary.get("tests") or 0),
    })
    return actual, problems


def check(*, strict_tests: bool = False) -> list[str]:
    problems: list[str] = []
    try:
        text = AUDIT_REPORT.read_text("utf-8")
    except OSError as exc:
        return [f"读取 {AUDIT_REPORT} 失败：{exc}"]
    claimed, problems = _parse_facts(text)
    actual, actual_problems = _actual_facts(strict_tests=strict_tests)
    problems.extend(actual_problems)
    if actual_problems:
        return problems
    keys = list(FACT_KEYS)
    if not strict_tests:
        # 测试数量受运行环境影响（内存/摄像头/GPU），CI 只校验可复现的静态检查事实
        keys = [k for k in keys if k.startswith("static_check_")]
    for key in keys:
        if key in claimed and key in actual and claimed[key] != actual[key]:
            problems.append(f"{key} 不一致：审计报告写 {claimed[key]}，"
                            f"实际报告为 {actual[key]}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HCSP 报告一致性门禁")
    parser.add_argument("--strict-tests", action="store_true",
                        help="同时校验测试项/用例数量（交付前在本机运行）")
    args = parser.parse_args(argv)
    problems = check(strict_tests=args.strict_tests)
    if problems:
        for item in problems:
            print(f"[报告不一致] {item}")
        return 1
    print("报告一致：审计报告事实区块与 reports/static_check.json"
          + ("、reports/test_results.json" if args.strict_tests else "") + " 吻合")
    return 0


if __name__ == "__main__":
    sys.exit(main())
