#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源码审计扫描器（D1 静态门用）。

只读扫描器，可重复运行。遍历 app/ installer/ tools/ packaging/ 下全部 .py
（跳过 __pycache__），做语法层面 py_compile 检查与符号/导入统计，
输出审计摘要到 Cache/verify/audit_summary.txt。

用法：
    python -X utf8 -u Cache/verify/audit_scan.py
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = [ROOT / "app", ROOT / "installer", ROOT / "tools", ROOT / "packaging"]
OUT_DIR = ROOT / "Cache" / "verify"
OUT_DIR.mkdir(parents=True, exist_ok=True)
SUMMARY = OUT_DIR / "audit_summary.txt"
INVENTORY = OUT_DIR / "audit_inventory.json"


def _iter_py_files() -> list[Path]:
    files: list[Path] = []
    for d in SCAN_DIRS:
        if not d.exists():
            continue
        for p in d.rglob("*.py"):
            if "__pycache__" in p.parts:
                continue
            files.append(p)
    return sorted(files)


def _compile_file(path: Path) -> tuple[bool, str]:
    """返回 (是否通过, 错误信息)。"""
    try:
        source = path.read_text(encoding="utf-8")
        compile(source, str(path), "exec")
        return True, ""
    except SyntaxError as exc:
        return False, f"SyntaxError: {exc.msg} ({exc.lineno}:{exc.offset})"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def _ast_summary(path: Path) -> dict:
    """提取文件的导入、类、函数、副作用标记。"""
    info: dict = {
        "imports": [],
        "classes": [],
        "functions": [],
        "side_effects": [],
    }
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError:
        return info
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                info["imports"].append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            info["imports"].append(node.module or "")
        elif isinstance(node, ast.ClassDef):
            info["classes"].append(node.name)
        elif isinstance(node, ast.FunctionDef):
            info["functions"].append(node.name)
        elif isinstance(node, (ast.Call,)):
            # 简单副作用标记：调用 os.system / subprocess / eval / exec
            func = node.func
            name = ""
            if isinstance(func, ast.Attribute):
                name = func.attr
            elif isinstance(func, ast.Name):
                name = func.id
            if name in ("system", "popen", "call", "run", "eval", "exec"):
                info["side_effects"].append(name)
    return info


def main() -> int:
    files = _iter_py_files()
    results: list[dict] = []
    failed: list[dict] = []
    for path in files:
        rel = str(path.relative_to(ROOT))
        ok, err = _compile_file(path)
        entry = {"file": rel, "ok": ok}
        if not ok:
            entry["error"] = err
            failed.append(entry)
        entry["ast"] = _ast_summary(path)
        results.append(entry)

    total = len(results)
    pass_count = total - len(failed)

    lines: list[str] = []
    lines.append("=" * 72)
    lines.append("源码审计扫描摘要（D1 静态门）")
    lines.append(f"扫描文件：{total} 个")
    lines.append(f"语法通过：{pass_count} 个")
    lines.append(f"语法失败：{len(failed)} 个")
    lines.append("=" * 72)
    if failed:
        lines.append("\n失败文件：")
        for e in failed:
            lines.append(f"  [FAIL] {e['file']}：{e['error']}")
    lines.append("\n扫描目录：" + ", ".join(str(d.relative_to(ROOT)) for d in SCAN_DIRS))
    lines.append("结果：全通过" if not failed else "结果：存在失败")
    lines.append("=" * 72)

    summary_text = "\n".join(lines)
    SUMMARY.write_text(summary_text, encoding="utf-8")
    print(summary_text)

    # 写入符号/导入清单（供审计报告交叉引用）
    inventory = {r["file"]: r["ast"] for r in results}
    INVENTORY.write_text(json.dumps(inventory, ensure_ascii=False, indent=2),
                         encoding="utf-8")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())