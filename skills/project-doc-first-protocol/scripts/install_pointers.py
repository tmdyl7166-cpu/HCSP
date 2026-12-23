#!/usr/bin/env python3
"""把 project-doc-first-protocol 的指针写进工作区根目录，让任意 AI 客户端都能发现并加载本技能。

工作区根目录默认 = ./HCSP，不需要绑定具体业务项目。

用法:
    python install_pointers.py                              # 装到技能目录的父目录，全部 target
    python install_pointers.py --targets agents,gemini
    python install_pointers.py --check                      # 只检查，缺什么报什么
    python install_pointers.py --dry-run                    # 只打印将写什么
    python install_pointers.py --root <其他目录>             # 显式指定别的工作区根

targets:
    agents  AGENTS.md（Codex、Cline、通用 AGENTS 规范）
    claude  CLAUDE.md + .claude/skills/<name>（Claude Code，优先建目录链接，失败则写指针 SKILL.md）
    cursor  .cursor/rules/<name>.mdc（Cursor，alwaysApply）
    gemini  GEMINI.md（Gemini CLI）
    all     以上全部

特性：只追加或替换自有标记块，不动文件里其他内容；重复执行不产生重复段落。
退出码: 0 成功 / 1 --check 有缺失 / 2 参数或写入失败
"""

import argparse
import os
import re
import sys
from pathlib import Path

SKILL_NAME = "project-doc-first-protocol"
MARK_START = f"<!-- {SKILL_NAME}:start -->"
MARK_END = f"<!-- {SKILL_NAME}:end -->"
ALL_TARGETS = ["agents", "claude", "cursor", "gemini"]


def skill_dir_default():
    return abspath(Path(__file__).parent.parent)


def abspath(p):
    """绝对化并折叠 . / ..，但不解析符号链接（保留用户实际使用的路径形态）。"""
    return Path(os.path.abspath(os.path.expanduser(str(p))))


def block_body(skill_dir, name):
    s = skill_dir.as_posix()
    return f"""{MARK_START}
## 项目落位与文档同步协议（强制）

本工作区（当前目录，即技能目录的父目录）内创建、修改、部署任何内容之前，先完整读取 `{s}/SKILL.md`（技能名 `{name}`），按其五步闭环执行：

1. 计划先行：目标、验收标准、落位路径、影响文件、回滚、记录编号；
2. 读根目录说明文档，建立目录职责表；
3. 机械盘点磁盘现状，只信文件与运行输出；
4. 落位裁决：`python "{s}/scripts/placement_check.py" --root . --path <目标> --kind <类型>`；
5. 完成后同步文档、索引、打包清单、CI 与联动脚本，并追加编号变更记录。

扫描现状：`python "{s}/scripts/workspace_scan.py" --root .`
影响面：`python "{s}/scripts/doc_impact_check.py" --root . --changed <改动文件...>`
自检：`python "{s}/scripts/selfcheck.py"`

执行要求：每一步用真实工具（命令行 / 浏览器 / 桌面 GUI / 截图）执行并留下可回读证据；通道不可用时标注 NOT RUN，禁止用文字模拟操作。
{MARK_END}
"""


def read_text(path):
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def upsert_block(path, block, dry_run=False):
    """插入或替换标记块，返回 (状态, 说明)。"""
    old = read_text(path)
    if MARK_START in old and MARK_END in old:
        head, rest = old.split(MARK_START, 1)
        _, tail = rest.split(MARK_END, 1)
        new = head + block + tail.lstrip("\n")
        if new == old:
            return "unchanged", "标记块已是最新"
        if not dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(new, encoding="utf-8")
        return "updated", "更新标记块"
    new = (old.rstrip() + "\n\n" if old.strip() else "") + block
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new, encoding="utf-8")
    return "created" if not old.strip() else "appended", ("追加标记块" if old.strip() else "新建文件并写入标记块")


def ensure_claude_skill(root, skill_dir, dry_run=False):
    """在 .claude/skills 下建立链接，失败则写指针 SKILL.md。"""
    dest = root / ".claude" / "skills" / SKILL_NAME
    if dest.is_symlink():
        try:
            if dest.resolve() == skill_dir.resolve():
                return "unchanged", f"链接已存在：{dest}"
        except OSError:
            pass
        if not dry_run:
            dest.unlink()
    elif dest.exists():
        return "skipped", f"{dest} 已存在且不是链接，未改动"

    if not dry_run:
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(skill_dir, dest, target_is_directory=True)
            return "created", f"建立目录链接：{dest} → {skill_dir}"
        except (OSError, NotImplementedError) as e:
            dest.mkdir(parents=True, exist_ok=True)
            pointer = dest / "SKILL.md"
            pointer.write_text(pointer_skill_md(skill_dir), encoding="utf-8")
            return "fallback", f"链接失败（{e.__class__.__name__}），改写指针文件：{pointer}"
    return "planned", f"将建立目录链接：{dest} → {skill_dir}"


def pointer_skill_md(skill_dir):
    desc = "项目落位与文档同步协议：写入前先计划与读根文档，按职责落位，完成后同步文档与联动脚本，逐步真实执行并留证据。"
    real = read_text(skill_dir / "SKILL.md")
    m = re.search(r"^description:\s*(.+)$", real, re.M)
    if m:
        desc = m.group(1).strip().strip('"')
    return (
        "---\n"
        f"name: {SKILL_NAME}\n"
        f"description: {desc}\n"
        "---\n\n"
        f"# {SKILL_NAME}（指针）\n\n"
        f"完整规则在 `{skill_dir.as_posix()}/SKILL.md`，先完整读取它，再按其中五步闭环执行。\n"
        "脚本与该文件同级 `scripts/` 下，用绝对路径调用。\n"
    )


def cursor_file(root):
    return root / ".cursor" / "rules" / f"{SKILL_NAME}.mdc"


def cursor_content(root, skill_dir):
    body = block_body(skill_dir, SKILL_NAME)
    return (
        "---\n"
        "description: 项目落位与文档同步协议（写入前计划、按职责落位、完成后同步文档与脚本、真实执行留证据）\n"
        "alwaysApply: true\n"
        "---\n\n" + body
    )


def target_path(root, target):
    return {
        "agents": root / "AGENTS.md",
        "claude": root / "CLAUDE.md",
        "gemini": root / "GEMINI.md",
        "cursor": cursor_file(root),
    }[target]


def main():
    parser = argparse.ArgumentParser(description="安装 project-doc-first-protocol 指针")
    parser.add_argument("--root", default=None, help="工作区根目录（默认：技能目录的父目录）")
    parser.add_argument("--skill-dir", default=str(skill_dir_default()), help="技能目录（默认本脚本上一级）")
    parser.add_argument("--targets", default="all", help="agents,claude,cursor,gemini 或 all，逗号分隔")
    parser.add_argument("--check", action="store_true", help="只检查，不写入")
    parser.add_argument("--dry-run", action="store_true", help="打印将执行的动作，不写入")
    args = parser.parse_args()

    skill_dir = abspath(args.skill_dir)
    root = Path(args.root).expanduser().resolve() if args.root else skill_dir.parent
    if not root.is_dir():
        print(f"[FAIL] 项目根目录不存在：{root}", file=sys.stderr)
        return 2
    if not (skill_dir / "SKILL.md").is_file():
        print(f"[FAIL] 技能目录里没有 SKILL.md：{skill_dir}", file=sys.stderr)
        return 2

    raw = args.targets.strip().lower()
    targets = ALL_TARGETS[:] if raw == "all" else [t.strip() for t in raw.split(",") if t.strip()]
    unknown = [t for t in targets if t not in ALL_TARGETS]
    if unknown:
        print(f"[FAIL] 未知 target：{', '.join(unknown)}；可选 {', '.join(ALL_TARGETS)}, all", file=sys.stderr)
        return 2

    block = block_body(skill_dir, SKILL_NAME)
    missing = []
    print(f"技能目录：{skill_dir}")
    print(f"目标项目：{root}")
    print(f"模式：{'检查' if args.check else ('演练' if args.dry_run else '写入')}")
    print()

    for t in targets:
        if t == "claude":
            link_dest = root / ".claude" / "skills" / SKILL_NAME / "SKILL.md"
            claude_md = root / "CLAUDE.md"
            if args.check:
                ok_link = link_dest.exists() or (root / ".claude" / "skills" / SKILL_NAME).is_symlink()
                ok_md = MARK_START in read_text(claude_md)
                if not ok_link:
                    missing.append(f"{t}: .claude/skills/{SKILL_NAME}")
                if not ok_md:
                    missing.append(f"{t}: CLAUDE.md 标记块")
                print(f"[{'PASS' if ok_link else 'MISS'}] .claude/skills/{SKILL_NAME}")
                print(f"[{'PASS' if ok_md else 'MISS'}] CLAUDE.md 标记块")
                continue
            state, msg = upsert_block(claude_md, block, args.dry_run)
            print(f"[{state.upper()}] {claude_md.name}：{msg}")
            state2, msg2 = ensure_claude_skill(root, skill_dir, args.dry_run)
            print(f"[{state2.upper()}] {msg2}")
            continue

        path = target_path(root, t)
        if args.check:
            ok = MARK_START in read_text(path) and MARK_END in read_text(path)
            if not ok:
                missing.append(str(path))
            print(f"[{'PASS' if ok else 'MISS'}] {path}")
            continue

        if t == "cursor":
            existed = path.exists()
            if existed and not read_text(path).lstrip().startswith("---") and not args.dry_run:
                path.write_text(
                    "---\ndescription: 项目落位与文档同步协议\nalwaysApply: true\n---\n\n" + read_text(path),
                    encoding="utf-8")
                print(f"[UPDATED] {path.name}：补 frontmatter")
            if not existed and not args.dry_run:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(cursor_content(root, skill_dir), encoding="utf-8")
                print(f"[CREATED] {path}")
                continue
            state, msg = upsert_block(path, block, args.dry_run)
            print(f"[{state.upper()}] {path.name}：{msg}")
            continue

        state, msg = upsert_block(path, block, args.dry_run)
        print(f"[{state.upper()}] {path.name}：{msg}")

    if args.check:
        if missing:
            print()
            print("缺失项：")
            for m in missing:
                print(f"  - {m}")
            print(f"提示：python {Path(__file__).as_posix()} --root {root.as_posix()} --targets all")
            return 1
        print("\n[PASS] 所有目标的指针均存在。")
    else:
        print()
        print("完成。重跑 --check 可验证；修改技能内容后重跑本脚本即可刷新块内文本。")
    return 0


if __name__ == "__main__":
    try:
        _code = main()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        _code = 0
    sys.exit(_code)
