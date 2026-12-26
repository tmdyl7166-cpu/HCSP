"""生成源码清单 docs/audit/SOURCE_INVENTORY.md（v6.3.0 §3）。

用法::

    python -m tools.gen_source_inventory

输出字段（每个 Python 文件一行）：相对路径、行数、所属模块、顶层类/函数、
模块文档首句（作用）、是否测试/工具/业务。人工结论（保留/修改/合并）写在
文末的分类说明里，避免把“自动生成”伪装成“人工审计”。
"""
from __future__ import annotations

import ast
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "audit" / "SOURCE_INVENTORY.md"
SCAN = ("app", "tools", "installer", "packaging")


def _docline(node: ast.Module) -> str:
    doc = ast.get_docstring(node) or ""
    first = doc.strip().splitlines()[0].strip() if doc.strip() else ""
    return first[:80]


def _scan(path: Path) -> dict:
    rel = str(path.relative_to(ROOT)).replace("\\", "/")
    try:
        src = path.read_text("utf-8-sig")
    except Exception:
        src = ""
    lines = src.count("\n") + 1 if src else 0
    classes: list[str] = []
    funcs: list[str] = []
    doc = ""
    try:
        tree = ast.parse(src)
        doc = _docline(tree)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                classes.append(node.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funcs.append(node.name)
    except SyntaxError:
        doc = "（语法错误）"
    return {"path": rel, "lines": lines, "classes": classes, "funcs": funcs,
            "doc": doc}


def _category(rel: str) -> str:
    if rel.startswith("app/ui/"):
        return "UI 层"
    if rel.startswith("app/ai/"):
        return "AI 层"
    if rel.startswith("app/core/"):
        return "核心服务层"
    if rel.startswith("app/engines/"):
        return "引擎层"
    if rel.startswith("app/pipeline/"):
        return "流水线层"
    if rel.startswith("app/resources/"):
        return "随包资源"
    if rel.startswith("tools/tests/"):
        return "单元测试"
    if rel.startswith("tools/verification/"):
        return "验收/探针脚本"
    if rel.startswith("tools/"):
        return "工具脚本 / 自测"
    if rel.startswith("installer/"):
        return "安装/卸载器"
    if rel.startswith("packaging/"):
        return "打包构建"
    return "其他"


def build() -> str:
    rows = []
    for base in SCAN:
        root = ROOT / base
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rows.append(_scan(path))
    total_lines = sum(r["lines"] for r in rows)
    by_cat: dict[str, int] = {}
    for r in rows:
        cat = _category(r["path"])
        by_cat[cat] = by_cat.get(cat, 0) + 1

    lines = ["# 源码清单（SOURCE_INVENTORY）", "",
             f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"- 扫描范围：`{'`, `'.join(SCAN)}`（Python 文件）",
             f"- 文件总数：**{len(rows)}** · 代码行合计：**{total_lines}**", "",
             "## 分类统计", "", "| 分类 | 文件数 |", "| --- | --- |"]
    for cat, n in sorted(by_cat.items(), key=lambda kv: -kv[1]):
        lines.append(f"| {cat} | {n} |")
    lines += ["", "## 逐文件清单", "",
              "> 「作用」取模块文档字符串首行（自动生成）；详细调用关系与审计结论见同目录各模块审计报告。",
              "",
              "| 路径 | 行数 | 分类 | 顶层类 | 顶层函数 | 作用 |",
              "| --- | ---: | --- | --- | --- | --- |"]
    for r in rows:
        cls = "、".join(r["classes"][:6]) + ("…" if len(r["classes"]) > 6 else "")
        fn = "、".join(r["funcs"][:8]) + ("…" if len(r["funcs"]) > 8 else "")
        doc = r["doc"].replace("|", "\\|")
        lines.append(f"| `{r['path']}` | {r['lines']} | {_category(r['path'])} | "
                     f"{cls or '—'} | {fn or '—'} | {doc or '—'} |")
    lines += ["", "## 人工结论：保留 / 修改 / 合并 / 删除", "",
              "- **保留（业务主干）**：`app/core/*`（除下列待改项）、`app/engines/*`、"
              "`app/ai/*`、`app/ui/*`、`app/pipeline/*`、`installer/*`、`packaging/*`。",
              "- **保留并升级（v6.3.0 修改）**：`app/core/realtime.py`（接入跟踪状态机）、"
              "`app/core/jobs.py`（分段/续跑/校验）、`app/ai/agent.py`（复用质量闭环）、"
              "`app/ai/assistant.py`（镜头表同步）、`app/core/job_scheduler.py`（优先级/暂停）、"
              "`app/core/task_state.py`（统一状态常量）、`app/core/temporal_smoothing.py`（alpha=0 直通修复）。",
              "- **新增（v6.3.0）**：`app/core/tracking.py`、`app/core/model_service.py`、"
              "`app/core/task_status.py`、`app/pipeline/video_task.py`、`app/pipeline/quality_loop.py`、"
              "`app/pipeline/shot_plan.py`、`app/ai/generative.py`、`tools/test_runner.py`、"
              "`tools/static_check.py`、`tools/tests/*`。",
              "- **删除（死代码）**：`installer/uninstaller.py` 中重复且会无条件删除 CLSID 的"
              " `_remove_vcam_registration()`（被同名的安全版本覆盖，从不生效）。",
              "- **历史/归档（不删除、不纳入当前回归）**：`tools/verification/legacy/*`、"
              "`tools/verification/_verify_v501*.py`、`tools/_bench_infer_tmp.py`、"
              "`tools/_smoke_layout.py`（一次性调试脚本，保留作历史证据）。",
              "- **未发现重复实现的功能模块**：人脸检测/特征/换脸/修复各自只有一条主链路；"
              "模型清单（`core/models.py`）、版本清单（`core/model_manager.py`）、"
              "生成模型下载（`core/model_download.py`）职责不重叠，v6.3.0 用 "
              "`core/model_service.py` 统一对外，不搬迁旧实现。"]
    return "\n".join(lines) + "\n"


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(build(), "utf-8")
    print(f"已写入 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
