#!/usr/bin/env python3
"""跨平台 / 跨 AI 客户端自检：Python 版本、脚本语法、三个脚本的端到端样例。

用法:
    python selfcheck.py
    python selfcheck.py --keep       # 保留临时样例目录，便于排查
    python selfcheck.py --verbose    # 打印每个用例的命令与输出

退出码: 0 全部通过 / 1 有失败项
"""

import argparse
import json
import py_compile
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MIN_PY = (3, 8)
RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))


def run(script, *args, cwd=None):
    cmd = [sys.executable, str(script), *map(str, args)]
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def build_fixture(root: Path):
    (root / "src").mkdir()
    (root / "scripts").mkdir()
    (root / "docs").mkdir()
    (root / "tests").mkdir()
    (root / "build").mkdir()
    (root / "README.md").write_text("# Fixture\n\n入口：`scripts/export.py`\n", encoding="utf-8")
    (root / "AGENTS.md").write_text("# Fixture Agents\n\n职责见 docs/guide.md。\n", encoding="utf-8")
    (root / "scripts" / "export.py").write_text("print('export')\n", encoding="utf-8")
    (root / "src" / "app.py").write_text("print('app')\n", encoding="utf-8")
    (root / "docs" / "guide.md").write_text("# 指南\n", encoding="utf-8")
    (root / "tests" / "test_x.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    (root / "build" / "junk.bin").write_bytes(b"x")
    (root / "run.py").write_text("print(1)\n", encoding="utf-8")
    (root / "old.log").write_text("log\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="project-doc-first-protocol 自检")
    parser.add_argument("--keep", action="store_true", help="保留临时样例目录")
    parser.add_argument("--verbose", action="store_true", help="打印命令与输出")
    args = parser.parse_args()

    here = Path(__file__).resolve().parent
    skill_dir = here.parent
    scan = here / "workspace_scan.py"
    place = here / "placement_check.py"
    impact = here / "doc_impact_check.py"
    install = here / "install_pointers.py"

    record("Python 版本 >= 3.8", sys.version_info[:2] >= MIN_PY, sys.version.split()[0])

    tmp = Path(tempfile.mkdtemp(prefix="pdfp_selfcheck_"))
    pyc_dir = tmp / "pyc"
    pyc_dir.mkdir()

    skills_ok = True
    for s in (scan, place, impact, install):
        try:
            py_compile.compile(str(s), cfile=str(pyc_dir / (s.stem + ".pyc")), doraise=True)
        except py_compile.PyCompileError as e:
            skills_ok = False
            record(f"语法：{s.name}", False, str(e)[:200])
    if skills_ok:
        record("四个脚本语法检查", True, "")

    if not (skill_dir / "SKILL.md").is_file():
        record("技能入口 SKILL.md 存在", False, str(skill_dir))
        shutil.rmtree(tmp, ignore_errors=True)
        return 1
    try:
        fixture = tmp / "demo"
        fixture.mkdir()
        build_fixture(fixture)

        r = run(scan, "--root", fixture, "--strict")
        record("scan --strict 识别可疑散落并返回 1", r.returncode == 1 and "run.py" in r.stdout,
               f"rc={r.returncode}")
        if args.verbose:
            print(r.stdout)

        r = run(scan, "--root", fixture, "--emit-map", "docs/workspace-map.json")
        map_file = fixture / "docs" / "workspace-map.json"
        ok = r.returncode == 0 and map_file.is_file()
        if ok:
            data = json.loads(map_file.read_text(encoding="utf-8"))
            ok = "scripts" in data.get("kind_dirs", {}).get("script", [])
        record("scan --emit-map 生成合法映射", ok, f"rc={r.returncode}")

        r = run(place, "--root", fixture, "--path", "scripts/new_tool.py", "--kind", "script")
        record("落位：职责目录内判 PASS", r.returncode == 0 and "PASS" in r.stdout, f"rc={r.returncode}")

        r = run(place, "--root", fixture, "--path", "tools/new_tool.py", "--kind", "script")
        record("落位：错放目录判 WARN", r.returncode == 1 and "WARN" in r.stdout, f"rc={r.returncode}")

        r = run(place, "--root", fixture, "--path", "../escape.py", "--kind", "script")
        record("落位：越界路径判 FAIL", r.returncode == 2, f"rc={r.returncode}")

        r = run(impact, "--root", fixture, "--changed", "scripts/export.py")
        record("影响面：反查到 README 引用", r.returncode == 0 and "README.md" in r.stdout, f"rc={r.returncode}")

        r = run(impact, "--root", fixture, "--changed", "src/app.py", "--fail-on-missing")
        record("影响面：孤儿文件返回 1", r.returncode == 1 and "MISSING" in r.stdout, f"rc={r.returncode}")

        for _ in range(2):
            r = run(install, "--root", fixture, "--targets", "all")
        agents = (fixture / "AGENTS.md").read_text(encoding="utf-8")
        cursor = (fixture / ".cursor" / "rules" / "project-doc-first-protocol.mdc")
        ok = (r.returncode == 0 and agents.count("<!-- project-doc-first-protocol:start -->") == 1
              and cursor.is_file() and (fixture / "GEMINI.md").is_file()
              and (fixture / "CLAUDE.md").is_file()
              and (fixture / ".claude" / "skills" / "project-doc-first-protocol").exists())
        record("安装指针：四类客户端 + 幂等不重复", ok, f"rc={r.returncode}")

        r = run(install, "--root", fixture, "--targets", "all", "--check")
        record("安装指针：--check 复查通过", r.returncode == 0 and "PASS" in r.stdout, f"rc={r.returncode}")
        if args.verbose:
            print(r.stdout)

        # 默认工作区 = 技能目录的父目录：把技能复制到临时工作区，不带 --root 直接装
        ws = tmp / "ws"
        ws.mkdir()
        copied = ws / "project-doc-first-protocol"
        shutil.copytree(skill_dir, copied, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        r = run(copied / "scripts" / "install_pointers.py")
        ws_agents = ws / "AGENTS.md"
        ok = (r.returncode == 0 and ws_agents.is_file()
              and copied.as_posix() in ws_agents.read_text(encoding="utf-8"))
        r2 = run(copied / "scripts" / "workspace_scan.py")
        ok = ok and r2.returncode == 0 and "project-doc-first-protocol" in r2.stdout
        record("默认工作区=技能父目录（无需 --root）", ok,
               f"install rc={r.returncode} scan rc={r2.returncode}")
    finally:
        if args.keep:
            print(f"样例目录保留：{tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)

    failed = [n for n, ok, _ in RESULTS if not ok]
    print()
    print(f"自检结果：{len(RESULTS) - len(failed)}/{len(RESULTS)} 通过")
    if failed:
        print("失败项：" + "；".join(failed))
        return 1
    print("环境可用：本技能可在此机器与当前 AI 客户端上执行。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
