#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报告引用一致性检查（D1 静态门用）。

校验 Cache/verify/ 下报告文件与代码引用的一致性，确保文档中提及的
验证脚本与实际存在的文件一致，避免“文档引用了不存在的脚本”导致
静态门 BLOCKED。

用法：
    python Cache/verify/check_report_refs.py
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERIFY_DIR = ROOT / "Cache" / "verify"
DOCS_DIR = ROOT / "docs"

# D1 静态门需要的脚本及其期望路径
REQUIRED_SCRIPTS = {
    "audit_scan.py": VERIFY_DIR / "audit_scan.py",
    "check_report_refs.py": VERIFY_DIR / "check_report_refs.py",
}

# 文档中引用的验证脚本（文件名 -> 期望存在）
DOC_REFERENCED_SCRIPTS = [
    "audit_scan.py",
    "check_report_refs.py",
    "_verify_ar_manual.py",
    "_verify_w3_release.py",
    "_verify_ai_workbench.py",
    "_verify_ai_video.py",
]


def main() -> int:
    errors: list[str] = []

    # 1. 必需脚本必须存在
    for name, path in REQUIRED_SCRIPTS.items():
        if not path.exists():
            errors.append(f"缺少必需脚本：{name}（期望路径 {path}）")

    # 2. 文档引用的脚本应在 tools/verification 或 Cache/verify 中存在
    for name in DOC_REFERENCED_SCRIPTS:
        candidates = [
            VERIFY_DIR / name,
            ROOT / "tools" / "verification" / name,
        ]
        if not any(c.exists() for c in candidates):
            errors.append(f"文档引用的脚本未找到：{name}")

    # 3. 统计 verify 目录下现有脚本
    existing = sorted(p.name for p in VERIFY_DIR.glob("*.py")) if VERIFY_DIR.exists() else []

    lines: list[str] = []
    lines.append("=" * 60)
    lines.append("报告引用一致性检查")
    lines.append(f"Cache/verify/ 下脚本：{len(existing)} 个")
    for name in existing:
        lines.append(f"  - {name}")
    lines.append("")
    if errors:
        lines.append("检查结果：FAIL")
        for e in errors:
            lines.append(f"  [FAIL] {e}")
    else:
        lines.append("检查结果：PASS")
    lines.append("=" * 60)

    report_text = "\n".join(lines)
    print(report_text)

    # 写入结果文件
    result_file = VERIFY_DIR / "check_report_refs_result.txt"
    result_file.write_text(report_text, encoding="utf-8")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())