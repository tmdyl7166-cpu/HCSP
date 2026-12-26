#!/usr/bin/env python3
"""判定目标文件是否落在项目约定的位置，并检查是否已有同名实现。

用法:
    python placement_check.py --root . --path tools/export.py --kind script
    python placement_check.py --root . --path docs/guide.md --kind doc --json

映射来源（按优先级）:
    1. docs/workspace-map.json
    2. 根文档中 <!-- placement-map:start --> ... <!-- placement-map:end --> 之间的 JSON
    3. 无映射 -> 退出码 2，提示先用 workspace_scan.py --emit-map 生成

退出码: 0 通过 / 1 警告 / 2 失败或缺映射
"""

import argparse
import fnmatch
import json
import os
import re
import sys
from pathlib import Path

MAP_MARK_START = "<!-- placement-map:start -->"
MAP_MARK_END = "<!-- placement-map:end -->"
ROOT_DOCS = ["AGENTS.md", "CLAUDE.md", "README.md", "docs/README.md"]
MAP_FILES = ["docs/workspace-map.json", "workspace-map.json"]
KINDS = ["doc", "script", "test", "asset", "config", "data"]


def load_map(root):
    for rel in MAP_FILES:
        p = root / rel
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8")), str(p)
            except json.JSONDecodeError as e:
                return None, f"{p} 不是合法 JSON：{e}"
    for rel in ROOT_DOCS:
        p = root / rel
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        if MAP_MARK_START in text and MAP_MARK_END in text:
            block = text.split(MAP_MARK_START, 1)[1].split(MAP_MARK_END, 1)[0]
            block = re.sub(r"^```[a-zA-Z]*\n|```$", "", block.strip(), flags=re.M)
            try:
                return json.loads(block), str(p)
            except json.JSONDecodeError as e:
                return None, f"{p} 的 placement-map 块不是合法 JSON：{e}"
    return None, "未找到落位映射（docs/workspace-map.json 或根文档中的 placement-map 块）"


def norm(path):
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def workspace_root_default():
    """工作区根目录 = 技能根目录（SKILL.md 所在目录）的父目录。"""
    return Path(__file__).absolute().parent.parent.parent


def main():
    parser = argparse.ArgumentParser(description="落位裁决")
    parser.add_argument("--root", default=None, help="工作区根目录（默认：技能目录的父目录）")
    parser.add_argument("--path", required=True, help="目标路径（相对根目录）")
    parser.add_argument("--kind", choices=KINDS, help="目标类型")
    parser.add_argument("--ignore-footprint", help="项目足迹目录前缀，命中则跳过（如设计稿、数据盘）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    root = (Path(args.root).expanduser() if args.root else workspace_root_default()).resolve()
    target = norm(args.path)
    checks = []
    emit = checks.append

    if not root.is_dir():
        emit(("FAIL", f"根目录不存在：{root}"))
        print(json.dumps({"path": target, "checks": checks, "status": "FAIL"}, ensure_ascii=False) if args.json
              else "[FAIL] 根目录不存在")
        return 2

    if target.startswith("..") or Path(target).is_absolute() or ".." in Path(target).parts:
        emit(("FAIL", "目标路径越出项目根目录，拒绝裁决"))
        status = "FAIL"
        if args.json:
            print(json.dumps({"path": target, "kind": args.kind, "status": status,
                              "checks": [{"level": l, "message": m} for l, m in checks]}, ensure_ascii=False, indent=2))
        else:
            print(f"落位裁决：{target}")
            for level, msg in checks:
                print(f"  [{level}] {msg}")
            print(f"结论：{status}")
        return 2
    if args.ignore_footprint and target.startswith(norm(args.ignore_footprint)):
        emit(("PASS", f"位于足迹目录 {args.ignore_footprint}，跳过落位检查"))

    mapping, source = load_map(root)
    if mapping is None:
        emit(("FAIL", source))
    else:
        emit(("INFO", f"映射来源：{source}"))
        root_entries = {norm(x) for x in mapping.get("root_entries", [])}
        kind_dirs = {k: [norm(x) for x in v] for k, v in mapping.get("kind_dirs", {}).items()}
        temp_dirs = [norm(x) for x in mapping.get("temp_dirs", [])]

        exact = root / target
        if exact.exists():
            emit(("WARN", f"目标已存在：{target}，就地修改或复用，不要新建同义文件"))

        stem = Path(target).stem
        if len(stem) >= 4:
            dupes = [str(p.relative_to(root)).replace("\\", "/")
                     for p in root.rglob(f"{stem}.*") if p.is_file() and "__pycache__" not in p.parts]
            dupes = [d for d in dupes if d != target][:5]
            if dupes:
                emit(("WARN", "同名文件已存在于：" + "、".join(dupes) + "，先确认是否重复实现"))

        if target in temp_dirs or any(target.split("/")[0] == t for t in temp_dirs):
            emit(("WARN", "位于临时/产物目录，交付前确认清理或列入忽略"))

        parent = Path(target).parent.as_posix()
        is_root_level = "/" not in target
        if is_root_level and target not in root_entries:
            emit(("WARN", "在根目录新增未登记入口，应下沉到职责目录或先把该入口登记进 root_entries"))
        elif is_root_level:
            emit(("PASS", "根目录入口已登记"))

        if args.kind:
            allowed = kind_dirs.get(args.kind, [])
            if not allowed:
                emit(("WARN", f"映射里没有为 kind={args.kind} 指定目录，先补 kind_dirs"))
            else:
                first = target.split("/")[0]
                hit = first in allowed or any(fnmatch.fnmatch(target, a) for a in allowed)
                if hit:
                    emit(("PASS", f"落位符合 kind={args.kind} 的约定目录：{first}"))
                else:
                    where = parent if parent not in ("", ".") else "根目录"
                    emit(("WARN", f"kind={args.kind} 应落在 {'、'.join(allowed)}，当前在 {where}"))
        else:
            emit(("INFO", "未指定 --kind，仅检查同名与根目录入口"))

    status = "FAIL" if any(l == "FAIL" for l, _ in checks) else ("WARN" if any(l == "WARN" for l, _ in checks) else "PASS")

    if args.json:
        print(json.dumps({"path": target, "kind": args.kind, "status": status,
                          "checks": [{"level": l, "message": m} for l, m in checks]}, ensure_ascii=False, indent=2))
    else:
        print(f"落位裁决：{target}" + (f"（kind={args.kind}）" if args.kind else ""))
        for level, msg in checks:
            print(f"  [{level}] {msg}")
        print(f"结论：{status}")
        if mapping is None:
            print("  下一步：python workspace_scan.py --root . --emit-map docs/workspace-map.json")

    return 0 if status == "PASS" else (1 if status == "WARN" else 2)


if __name__ == "__main__":
    try:
        _code = main()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        _code = 0
    sys.exit(_code)
