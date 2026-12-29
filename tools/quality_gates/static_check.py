"""静态检查（v6.3.0 引入，v6.3.1 增强）：语法 / 本地导入 / 重复定义 / 危险写法 / 敏感信息 / 吞异常。

用法::

    python -m tools.static_check            # 检查并写 reports/static_check.md

设计原则：
- 只依赖标准库（仓库当前没有 ruff / flake8 / mypy，不额外引入依赖）；
- **error** 表示确定的问题（语法错误、本地导入目标不存在、同一模块重复定义、
  ``shell=True``、形似密钥的明文）；**warn** 表示需要人工确认的提示
  （裸 except、``except ...: pass`` 吞异常、硬编码盘符、TODO 占位）；
- v6.3.1：任何 ``except ...: pass``（不只是裸 except）都会被统计，并按类别汇总
  （``warning_codes``）；确认是“故意忽略”的清理代码可在该行标注
  ``# noqa: swallow`` 并在旁边写明原因，报告里会跳过这一条；
- 退出码：有 error → 1，否则 0。
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
SCAN_DIRS = ("app", "tools", "installer", "packaging", "tests", "validation")
#: 生成物/第三方运行时目录：不是本仓库源码，扫进来只会把 PyInstaller 的 vendored
#: 代码算成本项目问题（v7.0：MediaPipeWorker 打包产物落在 tools/mediapipe_worker/dist）
EXCLUDE_DIR_NAMES = frozenset({"dist", "build", "_internal", "site-packages", "node_modules"})

WARN_LABELS: dict[str, str] = {
    "bare_except": "裸 except",
    "swallow": "except: pass 吞异常",
    "drive_path": "硬编码盘符路径",
    "todo": "待办标记",
}

_SECRET_PATTERNS = (
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)
_DRIVE_PATH = re.compile(r"['\"][A-Za-z]:[\\/][^'\"]*['\"]")


def iter_py_files() -> list[Path]:
    out: list[Path] = []
    for name in SCAN_DIRS:
        base = ROOT / name
        if not base.exists():
            continue
        for path in base.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            if EXCLUDE_DIR_NAMES.intersection(path.parts):
                continue
            out.append(path)
    return sorted(out)


def _module_for(path: Path) -> list[str]:
    rel = path.relative_to(ROOT).with_suffix("")
    return list(rel.parts)


def _local_target_exists(module_parts: list[str], level: int, name: str,
                         is_package: bool) -> bool:
    """解析 ``from .x import y`` / ``from app.x import y`` 是否指向真实文件。"""
    if level > 0:
        base = module_parts if is_package else module_parts[:-1]
        if level > 1:
            base = base[: len(base) - (level - 1)]
        target = base + name.split(".") if name else base
    else:
        target = name.split(".")
    if not target or target[0] not in ("app", "tools", "installer", "packaging"):
        return True   # 第三方/标准库不在这里判断
    candidate = ROOT.joinpath(*target)
    if candidate.with_suffix(".py").exists():
        return True
    if (candidate / "__init__.py").exists():
        return True
    return candidate.exists()


def check_file(path: Path) -> dict:
    rel = str(path.relative_to(ROOT)).replace("\\", "/")
    info: dict = {"file": rel, "errors": [], "warnings": [], "warning_codes": {},
                  "imports": 0, "defs": 0, "lines": 0}

    def warn(code: str, text: str) -> None:
        info["warnings"].append(text)
        info["warning_codes"][code] = int(info["warning_codes"].get(code, 0)) + 1

    try:
        # utf-8-sig：仓库里部分空的 __init__.py 带 UTF-8 BOM，Python 本身可正常导入
        source = path.read_text("utf-8-sig")
    except Exception as exc:
        info["errors"].append(f"无法读取：{exc}")
        return info
    info["lines"] = source.count("\n") + 1
    source_lines = source.splitlines()
    try:
        tree = ast.parse(source, filename=rel)
    except SyntaxError as exc:
        info["errors"].append(f"语法错误：第 {exc.lineno} 行 {exc.msg}")
        return info
    is_package = path.name == "__init__.py"
    module_parts = _module_for(path)
    if is_package:
        module_parts = module_parts[:-1]

    def _line(lineno: int) -> str:
        if 1 <= lineno <= len(source_lines):
            return source_lines[lineno - 1]
        return ""

    def _suppressed(lineno: int, body_lineno: int = 0) -> bool:
        for n in (lineno, body_lineno):
            if n and "noqa: swallow" in _line(n):
                return True
        return False

    seen: dict[str, int] = {}
    for node in tree.body:
        names = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names = [node.name]
        elif isinstance(node, ast.ClassDef):
            names = [node.name]
        for name in names:
            info["defs"] += 1
            if name in seen:
                info["errors"].append(
                    f"重复定义 {name}（第 {seen[name]} 行与第 {node.lineno} 行）")
            else:
                seen[name] = node.lineno

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module != "__future__":
            info["imports"] += 1
            name = node.module or ""
            if name and not _local_target_exists(module_parts, node.level, name,
                                                 is_package):
                info["errors"].append(
                    f"第 {node.lineno} 行导入的模块不存在：{'.' * node.level}{name}")
            for alias in node.names:
                if node.level and not name:
                    if not _local_target_exists(module_parts, node.level, alias.name,
                                                is_package):
                        info["errors"].append(
                            f"第 {node.lineno} 行导入的子模块不存在："
                            f"{'.' * node.level}{alias.name}")
        elif isinstance(node, ast.Call):
            func = node.func
            attr = getattr(func, "attr", "") or getattr(func, "id", "")
            if attr in ("Popen", "run", "call", "check_output", "check_call"):
                for kw in node.keywords:
                    if kw.arg == "shell":
                        try:
                            value = ast.literal_eval(kw.value)
                        except Exception:
                            value = None
                        if value is True:
                            info["errors"].append(
                                f"第 {node.lineno} 行 subprocess 使用 shell=True")
        elif isinstance(node, ast.ExceptHandler):
            swallows = len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
            body_line = node.body[0].lineno if swallows else 0
            if node.type is None and not _suppressed(node.lineno, body_line):
                warn("bare_except", f"第 {node.lineno} 行裸 except")
            if swallows and not _suppressed(node.lineno, body_line):
                warn("swallow", f"第 {node.lineno} 行 except: pass 吞异常")

    for lineno, line in enumerate(source_lines, start=1):
        stripped = line.strip()
        if stripped.startswith("#") and any(k in stripped for k in
                                            ("TODO", "FIXME", "XXX")):
            warn("todo", f"第 {lineno} 行待办标记：{stripped[:80]}")
        reason = next((name for name, pat in _SECRET_PATTERNS if pat.search(line)), "")
        if reason:
            info["errors"].append(f"第 {lineno} 行疑似明文密钥（{reason}）")
        if rel.startswith("app/") and _DRIVE_PATH.search(line) \
                and "资源管理器" not in line:
            warn("drive_path", f"第 {lineno} 行硬编码盘符路径")
    return info


def run() -> dict:
    files = iter_py_files()
    results = [check_file(p) for p in files]
    codes: dict[str, int] = {}
    for r in results:
        for code, count in (r.get("warning_codes") or {}).items():
            codes[code] = int(codes.get(code, 0)) + int(count)
    payload = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "files": len(files),
        "lines": sum(r["lines"] for r in results),
        "defs": sum(r["defs"] for r in results),
        "imports": sum(r["imports"] for r in results),
        "errors": sum(len(r["errors"]) for r in results),
        "warnings": sum(len(r["warnings"]) for r in results),
        "warning_codes": codes,
        "details": [r for r in results if r["errors"] or r["warnings"]],
    }
    return payload


def write_report(payload: dict) -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    codes = payload.get("warning_codes") or {}
    lines = ["# 静态检查报告", "",
             f"- 生成时间：{payload['generated']}",
             f"- 扫描文件：{payload['files']} 个（{payload['lines']} 行）",
             f"- 顶层定义：{payload['defs']} 个 · 导入语句：{payload['imports']} 条",
             f"- 错误：{payload['errors']} · 警告：{payload['warnings']}", ""]
    if codes:
        lines += ["## 警告分类", ""]
        for code in sorted(codes):
            lines.append(f"- {WARN_LABELS.get(code, code)}（{code}）：{codes[code]}")
        lines.append("")
    for row in payload["details"]:
        lines.append(f"## {row['file']}")
        for e in row["errors"]:
            lines.append(f"- 错误：{e}")
        for w in row["warnings"]:
            lines.append(f"- 警告：{w}")
        lines.append("")
    (REPORTS / "static_check.md").write_text("\n".join(lines) + "\n", "utf-8")
    (REPORTS / "static_check.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HCSP 静态检查")
    parser.add_argument("--no-report", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    payload = run()
    if not args.quiet:
        for row in payload["details"]:
            print(f"[{row['file']}]")
            for e in row["errors"]:
                print(f"  ERROR   {e}")
            for w in row["warnings"]:
                print(f"  WARN    {w}")
        print(f"\n扫描 {payload['files']} 个文件 · 错误 {payload['errors']} · "
              f"警告 {payload['warnings']}")
    if not args.no_report:
        write_report(payload)
        print(f"报告已写入 {REPORTS / 'static_check.md'}")
    return 0 if payload["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
