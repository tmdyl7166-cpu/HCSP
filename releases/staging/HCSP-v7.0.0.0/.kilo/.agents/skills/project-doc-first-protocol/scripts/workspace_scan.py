#!/usr/bin/env python3
"""盘点项目工作区结构，输出目录职责线索与可疑散落文件，可生成落位映射草稿。

用法:
    python workspace_scan.py --root .
    python workspace_scan.py --root . --json
    python workspace_scan.py --root . --emit-map docs/workspace-map.json
    python workspace_scan.py --root . --strict      # 有可疑项时退出码 1

只读扫描，不修改被扫描的项目（--emit-map 只写入你指定的那一个文件）。
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".idea", ".vscode", ".DS_Store",
    "dist-info", "site-packages", ".next", ".nuxt", "target", "bin", "obj",
}

SCRIPT_EXTS = {".py", ".sh", ".bash", ".ps1", ".bat", ".cmd", ".js", ".mjs", ".ts", ".rb", ".pl", ".go", ".lua"}
TEMP_EXTS = {".log", ".tmp", ".bak", ".orig", ".swp", ".pid", ".cache"}
TEMP_DIR_NAMES = {"tmp", "temp", "build", "dist", "out", "output", "cache", ".cache", "logs"}

ROOT_DOC_CANDIDATES = [
    "README.md", "README.rst", "README.txt", "README",
    "AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", "CONTRIBUTING",
    "docs/README.md", "docs/index.md", "docs/INDEX.md",
]
BUILD_CANDIDATES = [
    "Makefile", "makefile", "package.json", "pyproject.toml", "setup.py", "setup.cfg",
    "requirements.txt", "Pipfile", "poetry.lock", "pom.xml", "build.gradle",
    "build.gradle.kts", "CMakeLists.txt", "Dockerfile", "docker-compose.yml",
    "docker-compose.yaml", ".gitlab-ci.yml", ".github/workflows",
]
ENTRY_HINT_NAMES = {
    "makefile", "package.json", "pyproject.toml", "setup.py", "setup.cfg",
    "requirements.txt", "pom.xml", "build.gradle", "cmakelists.txt", "dockerfile",
    "docker-compose.yml", "docker-compose.yaml", ".gitignore", ".editorconfig",
    ".gitlab-ci.yml", "license", "license.txt", "manifest.in",
}

KIND_HINTS = {
    "doc": {"doc", "docs", "documentation", "wiki", "manuals", "手册", "文档"},
    "script": {"script", "scripts", "tools", "tool", "bin", "utils", "ops", "运维", "脚本"},
    "test": {"test", "tests", "spec", "specs", "testing", "__tests__", "e2e"},
    "asset": {"asset", "assets", "static", "public", "res", "resources", "images", "img", "fonts"},
    "config": {"config", "configs", "conf", "deploy", "deployment", "infra", "ci", ".github"},
    "data": {"data", "dataset", "datasets", "fixtures", "samples", "migrations"},
}

MAX_SCAN_ENTRIES = 200000


def normalize(name):
    return name.strip().lower()


def kind_of_dir(name):
    key = normalize(name)
    for kind, names in KIND_HINTS.items():
        if key in names:
            return kind
    return "unknown"


def dir_stats(root, sub, budget):
    """统计目录下的文件数与扩展名分布。"""
    exts = {}
    count = 0
    for base, dirs, files in os.walk(sub):
        dirs[:] = [d for d in dirs if normalize(d) not in SKIP_DIRS]
        for f in files:
            count += 1
            budget[0] -= 1
            if budget[0] <= 0:
                return count, exts, True
            ext = os.path.splitext(f)[1].lower() or "(无扩展名)"
            exts[ext] = exts.get(ext, 0) + 1
    return count, exts, False


def top_exts(exts, limit=3):
    items = sorted(exts.items(), key=lambda kv: (-kv[1], kv[0]))
    return "、".join(f"{k}×{v}" for k, v in items[:limit]) if items else "-"


def build_map(root, dirs, root_files):
    kind_dirs = {}
    for d in dirs:
        kind = kind_of_dir(d.name)
        if kind != "unknown":
            kind_dirs.setdefault(kind, []).append(d.name)
    root_entries = []
    for f in root_files:
        if normalize(f.name) in ENTRY_HINT_NAMES or f.name.lower().startswith(("readme", "agents", "claude", "license")):
            root_entries.append(f.name)
    temp_dirs = [d.name for d in dirs if normalize(d.name) in TEMP_DIR_NAMES]
    return {
        "root_entries": sorted(set(root_entries)),
        "kind_dirs": {k: sorted(v) for k, v in sorted(kind_dirs.items())},
        "temp_dirs": sorted(set(temp_dirs)),
    }


def scan(root):
    budget = [MAX_SCAN_ENTRIES]
    entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
    dirs = [p for p in entries if p.is_dir() and normalize(p.name) not in SKIP_DIRS]
    root_files = [p for p in entries if p.is_file()]

    dir_rows = []
    total_files = 0
    truncated = False
    for d in dirs:
        count, exts, cut = dir_stats(root, d, budget)
        total_files += count
        truncated = truncated or cut
        dir_rows.append({
            "name": d.name,
            "files": count,
            "exts": top_exts(exts),
            "kind": kind_of_dir(d.name),
        })

    found_docs = [p for p in ROOT_DOC_CANDIDATES if (root / p).exists()]
    found_build = [p for p in BUILD_CANDIDATES if (root / p).exists()]

    entry_scripts = {"setup.py", "conftest.py", "noxfile.py", "fabfile.py", "wsgi.py", "asgi.py", "manage.py"}
    suspicious = []
    for f in root_files:
        ext = f.suffix.lower()
        if normalize(f.name) in ENTRY_HINT_NAMES or f.name.lower() in entry_scripts:
            continue
        if ext in SCRIPT_EXTS:
            suspicious.append({"path": f.name, "reason": "脚本出现在根目录，确认是否为登记入口"})
        elif ext in TEMP_EXTS:
            suspicious.append({"path": f.name, "reason": "临时/备份文件残留在根目录"})
        elif f.name.startswith(("~$", "._")):
            suspicious.append({"path": f.name, "reason": "Office/系统临时文件"})
    for row in dir_rows:
        if row["name"] in {"tmp", "temp"} and row["files"] > 0:
            suspicious.append({"path": row["name"] + "/", "reason": "临时目录有内容，交付前确认是否清理"})

    return {
        "root": str(root),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dir_count": len(dirs),
        "root_file_count": len(root_files),
        "total_files": total_files,
        "truncated": truncated,
        "dirs": dir_rows,
        "root_files": [f.name for f in root_files],
        "found_docs": found_docs,
        "missing_docs": [p for p in ("README.md", "AGENTS.md") if p not in found_docs],
        "found_build": found_build,
        "suspicious": suspicious,
        "map": build_map(root, dirs, root_files),
    }


def render_markdown(data):
    out = []
    out.append(f"# 工作区扫描：{Path(data['root']).name or data['root']}")
    out.append("")
    out.append(f"- 扫描时间：{data['generated_at']}")
    out.append(f"- 顶层目录：{data['dir_count']} 个；根目录文件：{data['root_file_count']} 个；文件总数：{data['total_files']}")
    if data["truncated"]:
        out.append(f"- 注意：超过 {MAX_SCAN_ENTRIES} 条目后提前停止统计，数字为下界")
    out.append("")
    out.append("## 顶层目录")
    out.append("")
    if data["dirs"]:
        out.append("| 目录 | 文件数 | 主要类型 | 推断职责 |")
        out.append("| --- | --- | --- | --- |")
        for row in data["dirs"]:
            out.append(f"| `{row['name']}/` | {row['files']} | {row['exts']} | {row['kind']} |")
    else:
        out.append("（无子目录）")
    out.append("")
    out.append("## 根目录文件")
    out.append("")
    out.append("、".join(f"`{n}`" for n in data["root_files"]) if data["root_files"] else "（无）")
    out.append("")
    out.append("## 根文档与构建入口")
    out.append("")
    out.append("- 已找到根文档：" + ("、".join(f"`{p}`" for p in data["found_docs"]) if data["found_docs"] else "**无**，先补最小说明文档"))
    out.append("- 缺失的关键根文档：" + ("、".join(f"`{p}`" for p in data["missing_docs"]) if data["missing_docs"] else "无"))
    out.append("- 构建/运行入口：" + ("、".join(f"`{p}`" for p in data["found_build"]) if data["found_build"] else "无"))
    out.append("")
    out.append("## 可疑散落")
    out.append("")
    if data["suspicious"]:
        for item in data["suspicious"]:
            out.append(f"- `{item['path']}`：{item['reason']}")
    else:
        out.append("未发现根目录脚本或临时文件残留。")
    out.append("")
    out.append("## 落位映射草稿")
    out.append("")
    out.append("```json")
    out.append(json.dumps(data["map"], ensure_ascii=False, indent=2))
    out.append("```")
    out.append("")
    out.append("用 `--emit-map <path>` 写入文件；人工确认目录职责后再交给 `placement_check.py` 使用。")
    return "\n".join(out)


def workspace_root_default():
    """工作区根目录 = 技能根目录（SKILL.md 所在目录）的父目录。"""
    return Path(__file__).absolute().parent.parent.parent


def main():
    parser = argparse.ArgumentParser(description="盘点项目工作区结构")
    parser.add_argument("--root", default=None, help="工作区根目录（默认：技能目录的父目录）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--emit-map", metavar="PATH", help="把落位映射草稿写入指定文件（相对 --root）")
    parser.add_argument("--strict", action="store_true", help="存在可疑散落项时退出码 1")
    args = parser.parse_args()

    root = (Path(args.root).expanduser() if args.root else workspace_root_default()).resolve()
    if not root.is_dir():
        print(f"[FAIL] 根目录不存在：{root}", file=sys.stderr)
        return 2

    data = scan(root)

    if args.emit_map:
        target = Path(args.emit_map)
        if not target.is_absolute():
            target = root / target
        if target.exists():
            print(f"[WARN] 目标已存在，未覆盖：{target}", file=sys.stderr)
            print("       确认要覆盖时先删除该文件再执行。", file=sys.stderr)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(data["map"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"[PASS] 落位映射草稿已写入：{target}")

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(data))

    if args.strict and data["suspicious"]:
        return 1
    return 0


if __name__ == "__main__":
    try:
        _code = main()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        _code = 0
    sys.exit(_code)
