<!-- managed-by: project-doc-first-protocol（原 goal-system-execution 已移除，2026-12-24 对齐） -->
# 项目工作规则（所有 AI 编码助手必读）

> 本文件供所有 AI 助手（Claude Code / Codex / Cursor / Copilot / Gemini / Cline / Windsurf / 其它）共用。
> 唯一权威定义：`.agents/skills/project-doc-first-protocol/SKILL.md`（含 `references/` 与 `scripts/`）。
> 六步中的命令均指向**本项目真实存在**的脚本；改规则请改该 SKILL.md，再同步本文件。

## 六步强制顺序（禁止跳步）

1. **先读根目录说明文档**（按此顺序）：
   - `AGENTS.md`
   - `README.md`
   - `CLAUDE.md`
   - `GEMINI.md`
   - `docs/operations/PROJECT_STATUS.md`
   - `发布说明.md`
   - `EULA.md`
   - `docs/README.md`
   - `docs/ARCHITECTURE.md`
   - `docs/EXECUTION_FLOW.md`
   - `docs/operations/ROLLBACK_GUIDE.md`
   确认目录职责、既有验证命令、不可改动清单。文档缺失或相互冲突时先补文档再动手。

2. **先盘点真实状态**：
   `python .agents/skills/project-doc-first-protocol/scripts/workspace_scan.py --root .`
   只认落盘文件、脚本、git 记录与运行输出；**文档里写的"已完成"不算证据**。
   输出含顶层目录表、根文档清单、"可疑散落"（根目录违规脚本）；需要机器可读的落位映射时加 `--emit-map`。

3. **先声明目标与计划**：任何创建/修改前，先写出
   「目标 / 验收标准 / 落位路径 / 影响文件 / 回滚方式 / 操作记录编号」，未声明不动手。

4. **先过落位裁决**：
   `python .agents/skills/project-doc-first-protocol/scripts/placement_check.py --root . --path <目标路径> --kind <doc|script|test|asset|config|data>`
   - 同名文件已存在 → 先复用或扩展，不要并列新建；
   - 目录职责不匹配 → 按脚本给出的建议路径改放；
   - 根目录禁止堆放脚本与临时文件，只允许登记过的正式入口（当前为 `run.bat` / `setup.bat` / `run_tests.bat` / `run_console.bat`）。

5. **执行并自愈**：优先使用项目既有验证命令（见下），不要另造验证方式；
   失败按根因修复后重跑，同一错误最多 3 轮；仍不通过则标 `BLOCKED` 并如实上报，禁止报 PASS。

6. **写编号记录**（追加式，不改历史）：
   先查改动的影响面：
   `python .agents/skills/project-doc-first-protocol/scripts/doc_impact_check.py --root . --changed <改动文件...>`
   再在 `docs/operations/OPERATION_LOG.md` 手工追加一条 `## OP-xxxx · 日期 · 类型 · 标题`，
   必含字段：目标 / 变更（路径｜新增·修改·删除｜说明）/ 验证（命令｜PASS·FAIL｜摘要）/ 回滚 / 状态 / 执行者。
   交付回复里必须报出 OP 编号。
   > 原 `operation_log.py` 已不存在，本项暂由"手工追加 + 本文件格式规范"承接；禁止编造 OP 编号或跳过验证字段。

## 既有验证命令（本项目真实存在，优先复用）
   - `python -m tools.quality_gates.verify_versions`
   - `python -m tools.quality_gates.static_check`
   - `python -m tools.quality_gates.verify_reports`
   - `python -m tools.test_runner --suite unit`
   - `python -m tools.test_runner --suite pipeline`
   - `python -m tools.test_runner --suite ai`
   - `python -m tools.test_runner --suite regression`

## 铁律
- **不重复实现**：动手前先跑 `workspace_scan.py`，按文件清单判断是否已有同类实现；同类功能先扩展已有文件。
- **不重复部署**：部署前查操作记录里的 `deploy` 条目与产物目录，已就绪且未变更则不重跑。
- **不谎报完成**：没有运行证据只能写"已实现、未验证"；BLOCKED / NOT RUN / PARTIAL 必须如实标注。
- **不留垃圾**：临时文件只放 `Cache/` 或 `.tmp/`，用完清理并记录；根目录不留中间产物。
