#!/usr/bin/env python3
"""按改动文件反查引用它们的文档与联动脚本，输出待同步清单。

用法:
    python doc_impact_check.py --root . --changed scripts/export.py docs/guide.md
    python doc_impact_check.py --root . --changed src/app.py --fail-on-missing

作用：回答“改了这些文件，哪些文档、配置、构建脚本可能已经过时”。
没有任何引用的改动会被标为 MISSING：新增文件通常意味着需要在目录索引/README 里登记。
"""

import argparse
import os
import re
import sys
from pathlib import Path

TEXT_SUFFIXES = {
    ".md", ".markdown", ".mdx", ".txt", ".rst", ".adoc",
    ".yml", ".yaml", ".json", ".toml", ".ini", ".cfg", ".conf", ".env",
    ".py", ".sh", ".bash", ".ps1", ".bat", ".cmd", ".js", ".mjs", ".ts", ".tsx", ".jsx",
    ".html", ".htm", ".css", ".scss", ".gradle", ".cmake", ".mk", ".spec",
    ".xml", ".properties", ".dockerfile", ".sql", ".vue",
}
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".idea", ".vscode",
    "dist-info", ".next", ".nuxt", "coverage", ".coverage",
}
MAX_BYTES = 2 * 1024 * 1024
MAX_HITS_PER_FILE = 3


def norm(path):
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def keys_for(changed):
    p = Path(changed)
    keys = [changed]
    if p.name != changed:
        keys.append(p.name)
    if p.stem and len(p.stem) >= 4 and p.stem != p.name:
        keys.append(p.stem)
    return keys


def collect_text_files(root):
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS]
        for f in files:
            p = Path(base) / f
            suffix = p.suffix.lower()
            if suffix not in TEXT_SUFFIXES and p.name.lower() not in {"dockerfile", "makefile", "procfile"}:
                continue
            try:
                if p.stat().st_size > MAX_BYTES:
                    continue
            except OSError:
                continue
            yield p


def workspace_root_default():
    """工作区根目录 = 技能根目录（SKILL.md 所在目录）的父目录。"""
    return Path(__file__).absolute().parent.parent.parent


def main():
    parser = argparse.ArgumentParser(description="文档与联动脚本影响面检查")
    parser.add_argument("--root", default=None, help="工作区根目录（默认：技能目录的父目录）")
    parser.add_argument("--changed", nargs="+", required=True, help="本次改动的文件（相对根目录）")
    parser.add_argument("--fail-on-missing", action="store_true", help="存在未被任何文件引用的改动时退出码 1")
    parser.add_argument("--max-per-changed", type=int, default=12, help="每个改动最多列出的引用文件数")
    args = parser.parse_args()

    root = (Path(args.root).expanduser() if args.root else workspace_root_default()).resolve()
    if not root.is_dir():
        print(f"[FAIL] 根目录不存在：{root}", file=sys.stderr)
        return 2

    changed_list = [norm(c) for c in args.changed]
    changed_set = set(changed_list)
    text_files = list(collect_text_files(root))

    results = {}
    missing = []
    for changed in changed_list:
        keys = keys_for(changed)
        pattern = re.compile("|".join(re.escape(k) for k in keys), re.IGNORECASE)
        hits = []
        for p in text_files:
            rel = str(p.relative_to(root)).replace("\\", "/")
            if rel in changed_set:
                continue
            try:
                for lineno, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if pattern.search(line):
                        hits.append((rel, lineno, line.strip()[:120]))
                        break
            except OSError:
                continue
        results[changed] = hits[: args.max_per_changed]
        if not hits:
            missing.append(changed)

    print("文档与联动脚本影响面")
    print(f"根目录：{root}")
    print(f"改动文件：{len(changed_list)} 个；扫描文本文件：{len(text_files)} 个")
    print()
    for changed in changed_list:
        hits = results[changed]
        if hits:
            print(f"[SYNC] {changed} — {len(hits)} 处引用，逐一确认是否需同步")
            for rel, lineno, text in hits:
                print(f"    {rel}:{lineno}  {text}")
        else:
            print(f"[MISSING] {changed} — 未被任何文档/脚本引用，需在目录索引或 README 中登记")
        print()

    sync_files = sorted({rel for hits in results.values() for rel, _, _ in hits})
    print(f"待核对文件（去重）：{len(sync_files)} 个")
    for rel in sync_files:
        print(f"  - {rel}")
    if missing:
        print()
        print(f"未登记改动：{len(missing)} 个 → " + "、".join(missing))
        print("提示：新增文件至少要在根文档目录表或 docs 索引里出现一次，否则是孤儿文件。")

    if args.fail_on_missing and missing:
        return 1
    return 0


if __name__ == "__main__":
    try:
        _code = main()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        _code = 0
    sys.exit(_code)
