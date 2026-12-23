# 操作记录（Operation Log）

> 由 `operation_log.py` 维护，**只追加、不改写历史**。每条记录对应一次真实的项目改动。
> 规则：编号连续（OP-0001 起）；必须写清 目标 / 变更文件 / 验证证据 / 回滚方式。
> 任何 AI 动手前先读本文件，确认哪些工作已经真实完成，避免重复实现与重复部署。

## OP-0001 · 2026-12-23 23:44:26 · create · 新增六关流程的 5 个可执行脚本

- 目标: 把技能从纯文档升级为可执行协议：状态扫描、编号记录、落位裁决、跨AI安装、技能自检
- 变更:
  - `.agents/skills/goal-system-execution/scripts/project_state_scan.py` 新增 — 真实状态扫描，产出 project-state.json
  - `.agents/skills/goal-system-execution/scripts/operation_log.py` 新增 — 追加式 OP 编号记录与校验
  - `.agents/skills/goal-system-execution/scripts/placement_guard.py` 新增 — 落位裁决与根目录体检
  - `.agents/skills/goal-system-execution/scripts/install_adapters.py` 新增 — 生成各 AI 入口文件，幂等且不覆盖用户文件
  - `.agents/skills/goal-system-execution/scripts/skill_lint.py` 新增 — 技能自检，13 项检查
- 验证:
  - `python .agents/skills/goal-system-execution/scripts/skill_lint.py --skill .agents/skills/goal-system-execution` => PASS — 13 项检查 0 ERROR 0 WARN
  - `python .agents/skills/goal-system-execution/scripts/project_state_scan.py --root .` => PASS — 扫描 655 文件并写出快照
  - `python .agents/skills/goal-system-execution/scripts/placement_guard.py --root . --audit` => PASS — 按设计返回 3，列出 28 个违规根目录文件
- 回滚: 删除 .agents/skills/goal-system-execution/scripts 目录下新增的 5 个脚本
- 状态: DONE
- 执行者: ai

## OP-0002 · 2026-12-23 23:44:34 · docs · 重写 SKILL.md 为六关强制流程并补齐 6 份参考规范

- 目标: 任何 AI 都能按同一顺序执行：读文档→盘点真实状态→声明计划→落位裁决→自愈验证→编号记录
- 变更:
  - `.agents/skills/goal-system-execution/SKILL.md` 修改 — 六关流程、铁律、落位矩阵、跨AI接入、快速开始
  - `.agents/skills/goal-system-execution/references/project-bootstrap.md` 新增 — G0 根目录文档读取与项目画像卡
  - `.agents/skills/goal-system-execution/references/state-discovery.md` 新增 — G1 证据层级与防重复部署检查表
  - `.agents/skills/goal-system-execution/references/preflight-plan.md` 新增 — G2 目标计划声明模板与落位决策树
  - `.agents/skills/goal-system-execution/references/placement-rules.md` 新增 — G3 目录职责表、命名与迁移流程
  - `.agents/skills/goal-system-execution/references/self-healing.md` 新增 — G4 错误分类、自愈轮次与作弊黑名单
  - `.agents/skills/goal-system-execution/references/operation-log.md` 新增 — G5 OP 编号字段规范与校验
  - `.agents/skills/goal-system-execution/agents/cline.yaml` 修改 — 声明前置/后置条件，回指 SKILL.md
  - `.agents/skills/goal-system-execution/agents/README.md` 新增 — 各 AI 客户端入口对照与接入步骤
- 验证:
  - `python .agents/skills/goal-system-execution/scripts/skill_lint.py --skill .agents/skills/goal-system-execution` => PASS — 0 ERROR：引用路径全部存在、无孤儿参考文件
- 回滚: git checkout -- .agents/skills/goal-system-execution/SKILL.md .agents/skills/goal-system-execution/agents/cline.yaml 并删除新增 references 6 份
- 状态: DONE
- 执行者: ai

## OP-0003 · 2026-12-23 23:44:34 · create · 安装 7 个跨 AI 项目入口文件

- 目标: 让 Codex/Claude/Gemini/Cursor/Copilot/Cline/Windsurf 在同一项目里都能读到同一套六关规则
- 变更:
  - `AGENTS.md` 新增 — 通用入口
  - `CLAUDE.md` 新增 — Claude Code 入口
  - `GEMINI.md` 新增 — Gemini CLI 入口
  - `.cursor/rules/goal-system-execution.mdc` 新增 — Cursor 常驻规则
  - `.github/copilot-instructions.md` 新增 — Copilot 仓库指令
  - `.clinerules/goal-system-execution.md` 新增 — Cline 规则（本仓库 .gitignore 忽略，仅本地生效）
  - `.windsurfrules` 新增 — Windsurf 规则
- 验证:
  - `python .agents\skills\goal-system-execution\scripts/install_adapters.py --root .` => PASS — 首次 7 个 CREATE，复跑 7 个 UNCHANGED（幂等）
  - `python .agents/skills/goal-system-execution/scripts/skill_lint.py --skill .agents/skills/goal-system-execution` => PASS — adapters 全部回指 SKILL.md
- 回滚: 删除以上 7 个文件（均带 managed 标记，可安全移除）
- 状态: DONE
- 执行者: ai
## OP-0004 · 2026-12-23 23:44:46 · docs · 规范化记录条目的分隔空行

- 目标: 让 OP 条目之间有空行，便于阅读与解析
- 变更:
  - `docs/operations/OPERATION_LOG.md` 修改 — 补齐条目间空行
- 验证:
  - `python .agents\skills\goal-system-execution\scripts/operation_log.py --root . verify` => PASS — 编号连续、字段齐全
- 回滚: 删除本条目
- 状态: DONE
- 执行者: ai

## OP-0005 · 2026-12-23 23:46:06 · create · 落位规则改为文档驱动：新增项目约定文件与守卫支持

- 目标: 让落位裁决依据根目录说明文档的目录约定，而不是脚本内置默认值；文档改了规则同步改
- 变更:
  - `.agents/project-conventions.json` 新增 — 目录职责、kind 允许前缀、根目录白名单、禁止项
  - `.agents/skills/goal-system-execution/scripts/placement_guard.py` 修改 — 支持 --conventions 加载约定文件，解析失败即拒绝运行
  - `.agents/skills/goal-system-execution/scripts/project_state_scan.py` 修改 — 快照新增 conventions 字段并在摘要中提示
  - `.agents/skills/goal-system-execution/SKILL.md` 修改 — G3 补充规则来源为根目录文档
  - `.agents/skills/goal-system-execution/references/placement-rules.md` 修改 — 新增约定文件字段说明与同步要求
  - `AGENTS.md` 修改 — 文档读取顺序纳入 AGENTS.md
  - `CLAUDE.md` 修改 — 同步最新规则内容
  - `GEMINI.md` 修改 — 同步最新规则内容
  - `.cursor/rules/goal-system-execution.mdc` 修改 — 同步最新规则内容
  - `.github/copilot-instructions.md` 修改 — 同步最新规则内容
  - `.clinerules/goal-system-execution.md` 修改 — 同步最新规则内容
  - `.windsurfrules` 修改 — 同步最新规则内容
- 验证:
  - `python .agents\skills\goal-system-execution\scripts/placement_guard.py --root . --kind script --path tools/demo.py` => PASS — 打印规则来源并判 ALLOWED
  - `python .agents\skills\goal-system-execution\scripts/placement_guard.py --root . --kind script --path tools/x.py --conventions Cache/tmp/bad.json` => PASS — 非法 JSON 被拒，exit 2
  - `python .agents\skills\goal-system-execution\scripts/install_adapters.py --root .` => PASS — 7 个 UPDATE，复跑 7 个 UNCHANGED
  - `python .agents\skills\goal-system-execution\scripts/skill_lint.py --skill .agents/skills/goal-system-execution` => PASS — 0 ERROR 0 WARN
- 回滚: 删除 .agents/project-conventions.json，git checkout -- scripts/placement_guard.py 等，再重跑 install_adapters.py
- 状态: DONE
- 执行者: ai

## OP-0006 · 2026-12-23 23:46:35 · modify · 忽略可重建的状态快照目录

- 目标: 状态快照是可随时重建的中间产物，不入库，避免每次扫描产生提交噪音
- 变更:
  - `.gitignore` 修改 — 新增 .agents/state/ 忽略规则
- 验证:
  - `python .agents\skills\goal-system-execution\scripts\project_state_scan.py --root .` => PASS — 快照仍可正常生成，git status 不再显示 .agents/state
- 回滚: 删除 .gitignore 末尾两行
- 状态: DONE
- 执行者: ai


## OP-0007 · 2026-12-24 · docs · 产出文档与目录结构重构方案（方案态，未执行）

- 目标: 为 HCSP 建立可执行的文档与目录重构基线：三份根文档定位、14 个 docs 子目录边界、每份脚本/文档的落位去向、迁移批次与验收判据
- 变更:
  - `docs/development/DOCS_RESTRUCTURE_PLAN.md` 新增 — 全文方案（现状实测、目标骨架、根文档大纲、21 份目录 README 清单、逐文件落位表、B0–B6 迁移批次、验收标准、Pre-mortem）
  - `docs/README.md` 修改 — 第三节新增本方案索引行
- 验证:
  - `python .agents/skills/project-doc-first-protocol/scripts/workspace_scan.py --root .` => PASS — 扫描 620 文件，根目录 45 文件、28 个可疑散落脚本，与方案 §1.1 数字一致
  - `python -m tools.quality_gates.verify_versions` => PASS — 版本一致 6.3.2.1
  - 链接检查（方案附录 C 同逻辑） => 实测 56 条断链 / 15 份文档，与方案 §1.2 P1 一致
- 回滚: 删除 docs/development/DOCS_RESTRUCTURE_PLAN.md 并移除 docs/README.md 中对应索引行
- 状态: DONE（仅方案交付；方案内 B0–B6 未执行）
- 执行者: ai

## OP-0008 · 2026-12-24 · migrate · 目录与脚本位置迁移（B1–B3）

- 目标: 把根目录收敛为"三份权威文档 + 入口脚本"，并按职责重排 docs 与 tools 目录，修复迁移引起的所有引用
- 变更:
  - 根 `逻辑设计说明书.md` 新增（git mv 自 docs/architecture/SYSTEM_DESIGN.md，补文档信息块）
  - 根 `最终落地声明.md` 新增（git mv 自 docs/product/PRODUCT_REQUIREMENTS.md，补迁移与口径说明）
  - `docs/archive/HCSP_最终目标说明书_原始粘贴稿.md` 归档（重复粘贴稿）；`docs/product/` 目录取消
  - 根目录 28 个散落文件归位：`tools/licensing/`（debug_license、write_license、selftest_licensing、fixtures/test_license.json）、`tools/verification/manual/test_install.py`、`tools/verification/legacy/root/`（4 份）、`tools/experiments/archive/root_cleanup_2026-12/`（17 份一次性脚本与产物）、`tools/install_virtualcam.bat`、`assets/brand/yl.jpg`、`.agents/skills-lock.json`
  - `docs/` 收敛：根级 23 → 10 份；新建 `docs/history/`；`user/`、`deployment/`、`testing/`、`api/`、`performance/`、`architecture/` 接收下沉文档；`v6/` → `archive/v6/`；`Phase_D/Phase_E/Phase_F` 记录归入 operations 与 archive
  - `docs/README.md` 重写为九节索引（根文档、规范、用户交付、架构接口、开发运维、审计合规、版本历史、运行产物、约定）
  - 联动修正：`tools/make_icon.py` 图标源 → `assets/brand/yl.jpg`；AGENTS/CLAUDE/GEMINI/copilot-instructions/.clinerules 的状态卡路径 → `docs/operations/PROJECT_STATUS.md`；5 份文档的虚拟摄像头入口 → `tools\install_virtualcam.bat`；`打包与发布.md` 图标路径、`HCSP_源码对照与执行方案.md` 的 run_tests 指向
- 验证:
  - 相对链接检查（排除 docs/archive） => PASS — 迁移前 56 条断链，迁移后 0 条
  - `python -m tools.quality_gates.verify_versions` => PASS — 版本一致 6.3.2.1
  - 结构计数 => PASS — 根目录 17 个文件；docs 根级 md 10 份；docs 子目录 14 个；映射 22 条路径、重定位链接 95 条（29 入向 + 66 内链）
  - `tools.make_icon` 导入验证 => NOT RUN — .venv 缺 Pillow，无法导入；已用文件存在性替代核对 assets/brand/yl.jpg
- 回滚: `git reset --hard pre-migration-20261224`（未跟踪文件需从 tools/experiments/archive/root_cleanup_2026-12 移回根目录）
- 状态: DONE（B1–B3）；B4 目录 README、B5 .gitignore 与六步命令修正、B6 全量门禁未执行
- 执行者: ai

## OP-0009 · 2026-12-24 · migrate · 目录 README（B4）、入口命令收尾（B5）、全量门禁（B6）

- 目标: 补齐全库目录说明文档，收口 AI 入口命令，跑通 B6 门禁并如实登记结果
- 变更:
  - B4 新增/重写 18 份说明文档：`app/README.md` 重写（分层表 + 放什么/不放什么 + 层级约束）、`app/{core,ai,engines,application,pipeline,ui}/README.md`、`tools/README.md`、`tests/README.md`、`packaging/README.md`、`installer/README.md`、`validation/README.md`、`reports/README.md`、`releases/README.md`、`Models/README.md`、`vendor/README.md`、`assets/README.md`、`docs/operations/RUNTIME_DATA_DIRS.md`（六个运行数据目录合并为一份，按方案决定不每目录一写）
  - `docs/README.md`: 登记 `RUNTIME_DATA_DIRS.md` 与 `workspace-map.json`（运行产物表）
  - 六个 AI 入口文件（AGENTS/CLAUDE/GEMINI/.windsurfrules/copilot-instructions/.clinerules）把 `doc_impact_check.py` 命令补 `--root .`（默认根会解析到 `.agents/skills`，不补会扫错目录）
  - `.gitignore`: `Cache/tmp/` → `Cache/`（整个缓存目录不入库，与 RUNTIME_DATA_DIRS 一致）
  - `tests/unit/test_security.py:238`: `from tools import static_check` → `from tools.quality_gates import static_check`（**迁移引入的唯一代码级断链**，B2 把门禁脚本移入 `tools/quality_gates/` 后该导入失效）
  - `docs/development/KNOWN_LIMITATIONS.md` 新增「五、迁移后全量门禁暴露的既有缺口」6 条
- 偏差:
  - 方案 §6.4 的“`tools/selftest_*.py` 47 个归入 `tools/selftest/`”**未执行**：实测 19/47 个脚本用 `Path(__file__).resolve().parents[1]` 推断仓库根，直接下移一层会让它们静默找不到模型/配置；须先统一改 `parents[2]` 或引入 `tools/_root.py` 再整体移动，属独立批次
  - `docs/audit/FINAL_AUDIT_REPORT.md` 事实区块未改写（历史审计快照），仅登记数字漂移
- 验证:
  - 全库相对链接检查（排除 `.venv`/`.git`/`docs/archive`/`reports`）=> PASS — 92 份 md、156 条相对链接、0 断链
  - 新增文档中的 23 条文档引用逐个 `Test-Path` 核对 => PASS — 0 缺失
  - `python -m tools.quality_gates.verify_versions` => PASS（6.3.2.1）
  - `python -m tools.quality_gates.static_check` => 扫描 296 文件，错误 3 / 警告 51（3 个错误均为迁移前既有，见 KNOWN_LIMITATIONS 五.1）
  - `python -m tools.test_runner --suite unit` => 36 项：通过 20 / 失败 5 / 错误 4 / 未执行 7，288 用例，135.9 s（失败与错误逐条归因见 KNOWN_LIMITATIONS 五）
  - `python -m tools.quality_gates.verify_reports` => FAIL — 审计快照 230/0/29 与当前 296/3/51 不一致，未改写历史记录
  - `tools/make_icon.py` => NOT RUN（.venv 缺 Pillow），仅核对 `assets/brand/yl.jpg` 存在
- 回滚: `git reset --hard pre-migration-20261224`（未跟踪的归档文件需从 `tools/experiments/archive/root_cleanup_2026-12/` 移回根目录）
- 状态: DONE（B4、B5 收尾）；B6 已执行，结果如上（3 项 PASS、1 项 FAIL 已登记、1 项 NOT RUN）
- 执行者: ai
