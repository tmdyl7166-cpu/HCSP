# 跨 AI 客户端接入

目标：同一个技能目录，换模型、换客户端、换机器后仍然能被发现、被读取、被执行。

## 三层接入，按可用性从高到低

| 层级 | 做法 | 谁能用 | 是否复制规则 |
| --- | --- | --- | --- |
| L0 直接读取 | 让 AI 打开 `<SKILL_DIR>/SKILL.md` | 所有能读文件的 AI | 否 |
| L1 项目指针 | 在项目根的约定文件里写一段带标记的短指针 | 会自动读 `AGENTS.md` 等文件的客户端 | 否，只放路径 |
| L2 目录链接 | `.claude/skills/<name>` 链接到技能目录 | 按目录扫描技能的客户端 | 否，链接本体 |

**不要复制规则正文**：复制出来的第二份必然漂移。指针只写“去哪里读”和最少的三条命令。

## 一键安装

工作区根目录固定为技能目录的父目录（`<SKILL_DIR>/..`），不需要预先存在业务项目，当前工作区根目录/HCSP：

```bash
python <SKILL_DIR>/scripts/install_pointers.py            # 装到 <WORKSPACE>，四类全装
python <SKILL_DIR>/scripts/install_pointers.py --check
python <SKILL_DIR>/scripts/install_pointers.py --dry-run
python <SKILL_DIR>/scripts/install_pointers.py --root <其他目录>   # 例外：显式指定别处
```

| target | 写入位置 | 常见读取方 |
| --- | --- | --- |
| `agents` | `AGENTS.md` | Codex、Cline、Aider、多数通用 Agent 规范 |
| `claude` | `CLAUDE.md` + `.claude/skills/<name>/` | Claude Code |
| `cursor` | `.cursor/rules/<name>.mdc`（`alwaysApply: true`） | Cursor |
| `gemini` | `GEMINI.md` | Gemini CLI |
| `all` | 以上全部 | — |

行为保证：

- 只在自有标记 `<!-- project-doc-first-protocol:start ... end -->` 之间写入，块外文字原样保留。
- 重复执行结果一致（幂等），不会产生第二段。
- 链接建不了（Windows 无权限、跨盘）时，自动退化为指针 `SKILL.md`，内容仍指向真实路径。
- 技能目录搬家后重跑一次即可刷新块内绝对路径。

## 其他客户端怎么接

| 客户端 | 接入方式 |
| --- | --- |
| 通用 / 自研 Agent | 首轮提示里加一句：“先读 `<SKILL_DIR>/SKILL.md` 并按其五步闭环执行”；或把该路径写进系统提示 |
| Windsurf | 追加到 `.windsurfrules`（用 `--targets agents` 的块文本复制过去，或用 `AGENTS.md` 兼容模式） |
| Cline / Roo | 追加到 `.clinerules` 或 `.clinerules/` 目录下的 md 文件 |
| JetBrains AI / 其他 IDE | 追加到项目根的 AI 规则文件（`.aiassistant/rules/*.md` 等），内容与 `AGENTS.md` 块一致 |
| 只支持单文件提示的客户端 | 把 `SKILL.md` 全文粘进系统提示，脚本仍用绝对路径调用 |

## 分发与解压

本技能可整体打包分发，解压即用：

1. 解压成 `<任意技能根>/project-doc-first-protocol/`，目录名保持 `project-doc-first-protocol`，不要改名（脚本靠相对位置找父目录）。
2. 父目录自动成为工作区根，无需配置：`workspace_scan.py` 不带参数会扫描它。
3. 先跑 `python <SKILL_DIR>/scripts/selfcheck.py`，11 项全 PASS 说明这台机器可用。
4. 再跑 `python <SKILL_DIR>/scripts/install_pointers.py`，把指针写进父目录，其他 AI 客户端就能发现。
5. 包内不含 `AGENTS.md`、`CLAUDE.md` 等指针文件——它们由第 4 步在目标机器上生成，路径才是本机的真实路径。

## 排查：为什么别的 AI 没遵守

按顺序查，找到第一处断点就停：

1. 项目根有没有指针文件？`install_pointers.py --check` 报告 `MISS` 就是没有。
2. 指针里的绝对路径在这台机器上是否存在？换机器、换容器后路径会失效。
3. 这个客户端会不会把 `AGENTS.md` / `CLAUDE.md` / `.cursor/rules` 载入上下文？不会就退到 L0，首轮提示直接点名读 `SKILL.md`。
4. 首轮任务是否给了它动手的授权？只写“参考”往往不会触发强制流程。
5. 它读到了 `SKILL.md` 却跳过计划？检查是否只读了 frontmatter，要求“完整读取正文”。
6. 脚本跑不起来？先 `python <SKILL_DIR>/scripts/selfcheck.py`，再查 Python 版本与路径分隔符。

## 兼容性约束（改技能时必须守住）

- 只用 Markdown + Python 标准库；不引第三方包、不联网、不调平台专属命令。
- 脚本入参一律用绝对路径，不依赖 cwd；Windows 用 `python`，类 Unix 用 `python3`。
- 不写死任何客户端的工具名（`Bash`、`computer_use_tool`、`browser` 等），改用能力描述 + 平台自带发现机制。
- 文件编码统一 UTF-8；换行不敏感；路径处理统一走 `pathlib`。
- 每个脚本自带 `--help` 与明确退出码，便于其他 Agent 判定成功/失败。
