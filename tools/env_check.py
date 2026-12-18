"""运行环境检测：生成中文报告到 Logs/环境检测报告.txt，并在控制台输出结论。"""
from __future__ import annotations

import sys

from app.core import envcheck


def main() -> int:
    checks = envcheck.collect()
    icon = {"ok": "正常", "warn": "建议", "err": "必须修复"}
    for c in checks:
        line = f"[{icon.get(c.level, '信息')}] {c.title}：{c.value}"
        print(line)
        if c.advice:
            print(f"        → {c.advice}")
    path = envcheck.write_report(checks)
    print()
    print(f"结论：{envcheck.summary_line(checks)}")
    print(f"报告已保存：{path}")
    return 0 if envcheck.worst_level(checks) != "err" else 1


if __name__ == "__main__":
    sys.exit(main())
