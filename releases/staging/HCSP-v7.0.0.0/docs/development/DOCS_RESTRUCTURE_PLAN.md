# HCSP 文档与目录结构重构方案

| 项 | 内容 |
| --- | --- |
| 方案版本 | v1.0 |
| 生成时间 | 2026-12-24 |
| 依据 | 磁盘实测（`workspace_scan.py`、`git status`、链接检查、`verify_versions`），非文档自述 |
| 方案状态 | **方案，尚未执行**（本文所有"应""将""计划"均为待执行动作，不代表已落地） |
| 影响面 | 根目录 45 个文件、`docs/` 123 个文件（15 个子目录）、`tools/` 242 个文件；代码 `app/`、`tests/` 结构不动 |
| 回滚方式 | 见 §7 每批次的"回滚"列；全部动作是 move/新建，不删除任何文件 |
| 记录编号 | 执行时按 `docs/operations/OPERATION_LOG.md` 追加 OP 记录 |

---

## 执行状态（2026-12-24 更新，滚动维护）

| 批次 | 状态 | 实际结果 |
| --- | --- | --- |
| B0 快照 | **完成** | `git tag pre-migration-20261224` |
| B1 三份根文档 | **完成** | `SYSTEM_DESIGN.md` → 根 `逻辑设计说明书.md`；`PRODUCT_REQUIREMENTS.md` → 根 `最终落地声明.md`；原始粘贴稿 → `docs/archive/`；`docs/product/` 已取消 |
| B2 根目录散落文件 | **完成** | 根目录 45 → 17 个文件；脚本 28 → 4（含保留的 `run_console.bat`） |
| B3 `docs/` 收敛 | **完成（1 处偏差）** | 根级 23 → 10；子目录 15 → 14；`v6/` → `archive/v6/`；`performance/*.json` 未移动（见偏差 1） |
| B4 目录 README | **完成（18 份，方案 21 份合并）** | `app/` + 6 个子包、`tools/`、`tests/`、`packaging/`、`installer/`、`validation/`、`reports/`、`releases/`、`Models/`、`vendor/`、`assets/` 各一份；六个运行数据目录合并为 `docs/operations/RUNTIME_DATA_DIRS.md`（见偏差 5） |
| B5 联动更新 | **完成** | 索引重写、路径引用修复、`.gitignore` 增补（含 `Cache/`）、六份 AI 入口文件的六步命令改为真实脚本并补 `--root .`、生成 `docs/workspace-map.json` 使 `placement_check` 可用 |
| B6 全量验证 | **完成（结果含 1 FAIL、1 NOT RUN）** | 断链 0/156 条、文档引用 0 缺失、`verify_versions` PASS；`static_check` 296 文件 3 错 51 警（3 错为迁移前既有）；`test_runner --suite unit` 36 项 20 通过/5 失败/4 错误/7 未执行；`verify_reports` FAIL（历史审计快照 230/0/29 vs 实际 296/3/51，未改写历史）；`make_icon` NOT RUN（缺 Pillow） |

**执行偏差（与原方案不同，均有依据）**

1. `docs/performance/*.json` 保留原位：`reports/` 被 `.gitignore` 忽略，`git mv` 会与忽略规则冲突，且这 12 份 json 是 `性能与画质基线.md` 的机读结果，留在同目录更合理。
2. `run_console.bat` 保留在根：`run.bat` 的失败分支直接提示"请改用 run_console.bat"，移走会造成死指引。
3. `install_virtualcam.bat` 移到 `tools/`（不是归档区）：5 份现行文档指引用户双击它，路径已同步改为 `tools\install_virtualcam.bat`。
4. `tools/make_icon.py` 的图标源路径由 `ROOT/yl.jpg` 改为 `ROOT/assets/brand/yl.jpg`——这是移动 `yl.jpg` 的必要联动，否则图标生成会静默失效。
5. 目录 README 由方案 §5 的 21 份收敛为 18 份：`Projects/`、`Outputs/`、`Cache/`、`Logs/`、`Backups/`、`Settings/` 六个运行数据目录的规则完全一致，合并为 `docs/operations/RUNTIME_DATA_DIRS.md` 一份，避免六份同构文档各自漂移。

6. `tools/selftest_*.py`（47 个）**未下移**到 `tools/selftest/`：实测其中 19 个用 `Path(__file__).resolve().parents[1]` 推断仓库根，整体下移一层会让它们静默找不到模型与配置。要移动须先统一改 `parents[2]` 或引入 `tools/_root.py`，属独立批次（已在 `tools/README.md` 写明）。

---

## 0. 结论先行

**推荐方案**：一次"三层收敛"——根目录只留 3 份文档（说明文档 / 逻辑设计说明书 / 最终落地声明）+ 3 个脚本入口；`docs/` 保留单一索引 `docs/README.md` 和 14 个职责明确的子目录；每个子目录一份 `README.md` 声明职责与验证命令。迁移按 B0–B6 七批执行，每批独立可回滚，全部用 move 不用 delete。

**主要理由**（三条，均有实测证据）：

1. **文档图的根节点是空的**。全库 124 份 markdown 里有 56 条相对链接指向不存在的文件，`docs/README.md` 一份就占 8 条；`ACCEPTANCE.md`、`EXECUTION_FLOW.md`、`MODEL_MANAGEMENT.md`、`TEST_PLAN.md`、`TROUBLESHOOTING.md`、`WINDOWS_DEPLOYMENT.md` 六份现行规范都把基线写成 `../最终落地声明.md`，而该文件在根目录不存在。不是"缺文档"，是**文档体系的基线节点缺失**。
2. **要的三份根文档其实已经写好了，只是放错位置并且重复**。根文档清单里要求的"逻辑设计说明书"就是 `docs/architecture/SYSTEM_DESIGN.md`（95 KB，首行标题一字不差），"最终产品形态与完整功能验收目标"就是 `docs/product/PRODUCT_REQUIREMENTS.md`（27 KB，首行标题一字不差），另有一份原始粘贴稿 `docs/product/HCSP_最终目标说明书.md`（35 KB，带外链图片与页码）。重构的主体动作是**归位与去重**，不是重写。
3. **规则文档当前不可执行**。`AGENTS.md` 的六步强制顺序中，第 2、4、6 步依赖 `.agents/skills/goal-system-execution/scripts/{project_state_scan,placement_guard,operation_log}.py`，该目录在工作区已被删除，且 `git ls-tree HEAD` 里只有 `SKILL.md`、`agents/cline.yaml` 和 4 份 `references/*.md`——**脚本从未入库**。也就是说 `OP-0001` 声称"新增 5 个可执行脚本"与实际仓库状态不符，按 AGENTS.md 执行的 AI 会在第 2 步直接失败。

**最大风险**：改写根文档时把"目标"写成"已完成"，让文档重新变成不可信的宣传材料。对策见 §4.4 的双列状态表和 §9 的验收判据。

---

## 1. 现状实测

### 1.1 基线数据（2026-12-24 实测）

| 指标 | 实测值 | 来源 |
| --- | --- | --- |
| 顶层目录 | 23 个 | `workspace_scan.py` |
| 根目录文件 | 45 个 | `Get-ChildItem` |
| 根目录"可疑散落脚本" | 28 个 | `workspace_scan.py` 可疑散落清单 |
| markdown 总数（排除 `.venv`/`.git`） | 124 份 | 递归统计 |
| `docs/` | 123 个文件（86 md + 24 png + 12 json），4.1 MB，15 个子目录 + 23 份根级 md | 递归统计 |
| `app/` | 119 个 `.py`：`core` 65 / `ui` 20 / `ai` 13 / `application` 8 / `engines` 6 / `pipeline` 5 | 递归统计 |
| `tools/` | 242 个文件：120 py（含 47 个 `selftest_*.py`）+ 85 log + 120 pyc + 12 jpg + 2 mp4 | 递归统计 |
| `tests/` | 30 个 `.py`，7 个子包 | 递归统计 |
| 相对链接断链 | **56 条，涉及 15 份文档** | 链接检查脚本（附录 C） |
| 版本门禁 | `verify_versions` → PASS（`APP_VERSION=6.3.2.1`） | 实测执行 |
| git 工作区 | 未提交改动包含 `.agents/skills/goal-system-execution/*` 的删除 | `git status` |

### 1.2 六个结构性问题

**P1 · 根文档名存实亡**
`docs/README.md` 第四节列了 10 份"发布与合规文档（根目录）"，实测根目录只有 `发布说明.md` 和 `EULA.md` 两份，其余 8 份全部缺失：`最终落地声明.md`、`逻辑设计说明书.md`、`安装器GUI全流程验证记录.md`、`代码签名说明.md`、`回滚步骤.md`、`隐私说明.md`、`第三方与模型声明.md`、`新机器验收说明.md`。索引在描述一个不存在的世界。

**P2 · 目标文档错位且重复**
| 现路径 | 大小 | 首行标题 | 判断 |
| --- | --- | --- | --- |
| `docs/architecture/SYSTEM_DESIGN.md` | 95 KB | 「HCSP 最终产品级运行架构、工具调用体系与完整执行逻辑设计说明书」 | 应是根 `逻辑设计说明书.md` |
| `docs/product/PRODUCT_REQUIREMENTS.md` | 27 KB | 「HCSP 最终产品形态与完整功能验收目标」 | 应是根 `最终落地声明.md` |
| `docs/product/HCSP_最终目标说明书.md` | 35 KB | 同名主题，含 `images.openai.com` 外链与孤立页码「13」 | 原始粘贴稿，重复内容，应归档 |

引用面很小：全库只有 3 份文档提到它们（`docs/architecture/HCSP_源码对照与执行方案.md` 1 处、`releases/v7.0/Phase_G_最终验收报告.md` 1 处、`validation/evidence/Phase_A_基线证据矩阵.md` 2 处），迁移成本低。

**P3 · 规则文档不可执行**
`AGENTS.md` 六步中第 2/4/6 步的三个脚本不存在（见 §0 第 3 点）。同一文件还把 `docs/operations/ROLLBACK_GUIDE.md`、`docs/EXECUTION_FLOW.md` 定为必读——这些是真的；但把已消失的脚本路径写成强制命令，等于给下一个 AI 埋了必失败的流程。

**P4 · 根目录 28 个散落脚本与临时产物**
`temp_check.py`、`temp_root.py`、`temp_root2.py`、`temp_root3.py`、`temp_test.py`、`temp_test2.py`、`patch.py`（9 字节）、`rewrite_main.py`、`fix_auth_config.py`、`debug_lic.py`、`write_lic.py`、`write_lic2.py`、`write_readme.py`、`output.txt`、`compare.txt`、`run_test.py`、`run_tests.py`、`test_container.py`、`test_import.py`、`test_install.py`、`test_licensing.py`、`test_licensing2.py`、`test_phase_f.py`、`test_verify.py`、`download_models.py`、`install_virtualcam.bat`、`run_console.bat`、`run_tests.bat`。
已确认**无引用**：`packaging/*.spec` 未引用其中任何文件；根文档（`README.md`/`AGENTS.md`/`发布说明.md`/`docs/README.md`）也未引用。移动它们不会断链。

**P5 · 文档分层混乱**
`docs/` 15 个子目录中：`v6/`（6 份版本记录）与 `archive/`（23 份旧报告）语义重叠；`performance/` 里 12 个文件**全是运行产物 json**，没有正文文档；`user/` 只有 1 份 `Phase_F_界面重构与体验统一记录.md`（属于开发记录，不是用户文档）；`api/` 只有 1 份 `Phase_D_API中心与工作台闭环记录.md`（属于操作记录）；`product/` 两份内容重复（P2）。

**P6 · 单文件体积失控**
`docs/里程碑记录.md` 200 KB、`docs/界面布局重构方案_v6.2.md` 83 KB、`docs/手动验证清单.md` 72 KB、`docs/进度与差距评估.md` 70 KB、`docs/打包与发布.md` 47 KB、`docs/architecture/SYSTEM_DESIGN.md` 95 KB。单文件超过 50 KB 后已经无法人工校对，只能靠"再写一份新的"来覆盖，这正是文档增殖的机制。方案要求：任何正文文档 ≤ 50 KB，超限必须拆分或移入 `archive/`。

### 1.3 已确认的安全边界

| 断言 | 证据 | 结论 |
| --- | --- | --- |
| CI 不依赖根脚本 | `.github/workflows/ci.yml` 全部用 `python -m tools.quality_gates.*` / `tools.test_runner` | 移动根脚本不影响 CI |
| 打包不依赖根脚本与 `yl.jpg` | `packaging/*.spec` 对上述文件名 0 命中 | 移动不影响构建 |
| 移动 `SYSTEM_DESIGN`/`PRODUCT_REQUIREMENTS` 的断链代价 | 仅 3 份文档 4 处引用 | 可一次改完 |
| 版本门禁当前通过 | `verify_versions` → `版本一致：APP_VERSION=6.3.2.1` | 重构后可用它做回归闸门 |

---

## 2. 设计原则（六条，冲突时按序）

1. **单一真相**：同一份内容只在一处写全，其他位置写指针对（`见《逻辑设计说明书》§六`），不复制粘贴。
2. **入口唯一**：根 `README.md` 是一级入口，`docs/README.md` 是二级索引，二者之外不再有"目录导览"类文档。
3. **按调用者归位**：脚本放哪由"谁调用它"决定，不由"谁写的"决定。被人手动跑的验收脚本进 `tools/verification/`，被 CI 跑的进 `tools/quality_gates/`，被 pytest 集合的进 `tests/`。
4. **归档不删除**：可疑文件一律 move 到 `archive/` 或 `tools/experiments/archive/root_cleanup_2026-12/`，保留 git 可追溯性，不执行 `del`。
5. **目录有主**：每个目录必须有 `README.md` 声明"放什么 / 不放什么 / 怎么验证 / 谁维护"。
6. **状态双列**：涉及产品目标的文档必须同时写"目标"和"当前状态（已实现/部分/未实现）"，不允许把蓝图写成完成态。

---

## 3. 目标骨架

### 3.1 目录树

```
HCSP/
├─ README.md                 # ① 说明文档（唯一一级入口）
├─ 逻辑设计说明书.md          # ② 运行架构 + 工具调用体系 + 完整执行逻辑
├─ 最终落地声明.md            # ③ 产品形态 + 功能验收目标 + 当前状态
├─ 发布说明.md                # 版本增量（随版本改写）
├─ AGENTS.md / CLAUDE.md / GEMINI.md / .windsurfrules   # AI 规则入口（指针文件）
├─ EULA.md / LICENSE
├─ requirements.txt
├─ run.bat / setup.bat / run_tests.bat                 # 唯一允许的 3 个根脚本
├─ .gitignore / .gitattributes
│
├─ app/            # 运行时源码（结构不动，补 README）
│  ├─ ai/ application/ core/ engines/ pipeline/ ui/ resources/
│
├─ tools/          # 开发者工具（见 §6.4 归位规则）
│  ├─ quality_gates/    # CI 门禁，可被 CI 直接调用
│  ├─ test_runner.py    # 统一测试入口
│  ├─ selftest/         # 47 个 selftest_*.py（原 tools/ 根）
│  ├─ verification/     # 一次性/版本验收脚本（legacy 子目录存旧版本）
│  ├─ diagnostics/ model_management/ benchmarks/ screenshots/
│  └─ experiments/archive/  # 探针与实验产物（含 root_cleanup_2026-12/）
│
├─ tests/          # pytest 集合（unit/integration/gui/api/media/model/acceptance）
├─ packaging/      # PyInstaller spec 与构建脚本
├─ installer/      # 安装器/卸载器源码
├─ validation/     # 验收证据（evidence/ 按日期归档）
├─ reports/        # 运行产物报告（git 忽略，仅留 .gitkeep）
├─ releases/       # 发布产物与最终验收报告
├─ docs/           # 文档（见 §3.2）
├─ assets/         # 源码期资源（brand/ demo/ screenshots/ testset/）
├─ Models/         # 内置模型（二进制，不动）
├─ vendor/         # 第三方（OBS 虚拟摄像头等）
└─ Projects/ Outputs/ Cache/ Logs/ Backups/ Settings/   # 运行数据（paths.py 派生，不入库）
```

### 3.2 `docs/` 目标结构（15 → 14 个子目录）

```
docs/
├─ README.md            # 二级索引（唯一），只列现行文档，归档单列一节
├─ ARCHITECTURE.md      # 架构摘要 → 指针到根《逻辑设计说明书》§一
├─ TOOL_REGISTRY.md     # 工具注册摘要 → 指针到 §五
├─ EXECUTION_FLOW.md    # 执行流程摘要 → 指针到 §六
├─ API_CONFIGURATION.md / MODEL_MANAGEMENT.md / WINDOWS_DEPLOYMENT.md
├─ TEST_PLAN.md / ACCEPTANCE.md / TROUBLESHOOTING.md
├─ architecture/    # 架构专题、源码对照方案、UI 布局规范
├─ api/             # 前后端接口文档
├─ user/            # 面向使用者：使用说明、安装与授权、本地模型预设
├─ deployment/      # 打包与发布、内置化与离线交付、干净机器验收
├─ testing/         # 测试策略之外的验收步骤：手动验证清单、安装器 GUI 验收
├─ performance/     # 性能与画质基线（正文），运行产物 json 移 reports/
├─ development/     # 开发计划、变更记录、模块重构计划、本方案
├─ operations/      # 操作日志、回滚指南、阶段修复与闭环记录
├─ release/         # 发布说明与代码签名
├─ legal/           # 隐私、第三方声明、遗留缺陷跟踪
├─ audit/           # 审计报告（架构/核心/引擎/UI/AI/流水线/测试/安全/最终）
├─ history/         # 版本流水：里程碑记录、进度与差距评估、整体重构验收
├─ archive/         # 只读历史（含 archive/v6/）
└─ assets/          # 文档配图
```

### 3.3 目录职责表

| 目录 | 放什么 | 不放什么 | 验证命令 |
| --- | --- | --- | --- |
| 根目录 | 3 份根文档、发布说明、许可、依赖清单、3 个入口脚本、AI 规则文件 | 任何临时脚本、调试脚本、孤立产物 | `python .agents/skills/project-doc-first-protocol/scripts/workspace_scan.py --root .`（可疑散落应为 3 个入口以内） |
| `app/` | 可被安装包导入的运行时源码 | 自检脚本、验收脚本、一次性探针 | `python -m tools.quality_gates.static_check` |
| `tools/quality_gates/` | CI 门禁脚本，被 `ci.yml` 直接调用 | 需要人工判断的验收脚本 | `python -m tools.quality_gates.verify_versions` |
| `tools/selftest/` | 单人可跑的功能自检（`selftest_*.py`） | 单元测试（进 `tests/`） | `python -m tools.test_runner --suite unit` |
| `tools/verification/` | 版本/发布验收脚本，可留旧版本于 `legacy/` | 日常调试探针 | 按脚本头注释执行 |
| `tools/experiments/` | 探针、基准、批量实验及其产物（可 git 忽略） | 交付相关脚本 | — |
| `tests/` | pytest 可收集的自动化测试 | 手动验收步骤（进 `docs/testing/`） | `python -m tools.test_runner --suite unit` |
| `packaging/` `installer/` | 构建与安装器源码、spec | 构建产物（进 `releases/`） | `python packaging/build_release.py --help` |
| `validation/` | 验收证据（截图、json、证据矩阵） | 正文文档 | — |
| `reports/` | 运行产物报告（git 忽略） | 人工撰写的结论 | `python -m tools.quality_gates.verify_reports` |
| `docs/` | 人读的文档，按 §3.2 分层 | 运行产物 json、构建产物 | 附录 C 链接检查 + `verify_reports` |
| `Models/` `vendor/` `assets/` | 二进制资源 | 文本说明（说明写各目录 README） | `python -m tools.quality_gates.verify_bundled_assets` |
| `Projects/` `Outputs/` `Cache/` `Logs/` `Backups/` `Settings/` | 运行期数据，由 `app/core/paths.py` 派生 | 源码、文档 | 见 `docs/operations/RUNTIME_DATA_DIRS.md` |

---

## 4. 根目录三份文档（本方案的核心）

### 4.1 分工矩阵

| 维度 | ① `README.md` 说明文档 | ② `逻辑设计说明书.md` | ③ `最终落地声明.md` |
| --- | --- | --- | --- |
| 读者 | 第一次打开项目的人、新接入的 AI | 要改代码的人、做架构评审的人 | 要验收的人、要判断"能不能交付"的人 |
| 回答什么问题 | 这是什么、能干什么、怎么跑起来、东西在哪 | 系统怎么跑、工具怎么被调用、一次任务完整走哪几步 | 最终产品长什么样、每一项怎么判定合格、现在到哪一步 |
| 体量上限 | ≤ 400 行 / 30 KB | ≤ 1200 行 / 80 KB | ≤ 900 行 / 60 KB |
| 更新触发 | 入口、依赖、目录、快速开始变化 | 模块、接口、调度、状态机、工具注册变化 | 目标变化或验收状态变化 |
| 不允许写 | 架构细节、验收标准全文、历史流水 | 需求愿景、验收清单、操作步骤 | 实现细节、排期、代码路径 |
| 引用方向 | → ②③ 各一次 | → ③ 的章号；被 ①② 引用 | 被 ①② 引用；→ ② 的章号 |
| 事实口径 | 只写可验证的现状 | as-built 与 planned 分开标注 | 目标与当前状态双列 |

三份文档互不复制内容；任何一处要说明另一份的东西，只写「见《X》§N」。

### 4.2 ① `README.md` 大纲（说明文档）

现状问题：当前 `README.md` 27 KB，末尾被追加了「文档重构执行记录」「验收报告摘要」两节，已经变成流水账，且第 8 节目录说明与实际目录不一致。目标结构（12 节，每节 3–10 行）：

1. 一句话定位 + 当前版本（引用 `app/core/paths.py: APP_VERSION`）+ 支持平台（Windows / CPU-only 优先）
2. 能做什么（6 个能力，各 1 行，全部标注状态：已实现/部分/规划）
3. 不能做什么（明确边界：不做云端托管、不做多机并发、不承诺 GPU 加速）
4. 10 分钟跑起来（`setup.bat` → `run.bat` → 首次启动授权 → 打开示例项目），命令块可直接复制
5. 目录地图（表格，只列一级目录 + 一句话职责 + 指针到各目录 README）
6. 我要改代码 → 读《逻辑设计说明书》；我要验收 → 读《最终落地声明》；我要发版 → 读 `docs/deployment/`
7. 三种角色的最短路径（使用者 / 开发者 / 验收者）
8. 当前真实状态（3 行：版本、测试入口、已知限制指针）
9. 常见问题入口（指针 `docs/TROUBLESHOOTING.md`）
10. 许可与合规（EULA、隐私、第三方指针）
11. 文档索引入口（指针 `docs/README.md`，不重复列表）
12. 变更与记录（指针 `发布说明.md`、`docs/operations/OPERATION_LOG.md`）

**明确删除**：末尾追加的「文档重构执行记录」「验收报告摘要」两节移入 `docs/history/`。

### 4.3 ② `逻辑设计说明书.md` 大纲（运行架构 / 工具调用体系 / 完整执行逻辑）

来源：`docs/architecture/SYSTEM_DESIGN.md`（95 KB）+ `docs/ARCHITECTURE.md`（12 层）+ `docs/TOOL_REGISTRY.md` + `docs/EXECUTION_FLOW.md`（18 状态 / 10 条完成条件）。合并后按 as-built 重排，每章必须给出"真实文件路径 + 状态"。

| 章 | 标题 | 内容要点 | 真实落点（实测） | 状态口径 |
| --- | --- | --- | --- | --- |
| §一 | 系统分层与边界 | 12 层职责、层间契约、禁止跨层调用 | 见下表 12 层映射 | as-built |
| §二 | 运行时与目录契约 | `APP_ROOT`/`BUNDLE_ROOT`/`HCSP_HOME` 三个根的区别；只读资源 vs 可写数据 | `app/core/paths.py` | as-built |
| §三 | 启动与装配 | 入口 → `bootstrap` → `service_container` 生命周期 → UI 主窗口 | `app/main.py`、`app/application/bootstrap.py`、`service_container.py`、`app/ui/main_window.py` | as-built |
| §四 | 任务与调度 | 单任务串行队列、资源准入、断点续跑、取消语义 | `app/core/job_scheduler.py`、`jobs.py`、`scheduler.py`、`processing_planner.py` | as-built |
| §五 | 工具注册与调用体系 | `EngineSpec` 能力描述、注册/发现/参数校验/结果标准化/失败语义/降级 | `app/engines/registry.py`、`base.py`、`external.py`、`adapters/`、`builtin/` | as-built + 待补齐项 |
| §六 | 完整执行逻辑 | 18 状态机与转移条件、10 条完成必要条件、质量门禁与定向返工、导出与落盘校验 | `app/pipeline/{video_task,quality_loop,shot_plan,ledger}.py`、`app/core/quality_assessment.py` | as-built |
| §七 | AI 规划层 | 规划/重规划/策略校验/工具调用建议；AI 不得判定成功 | `app/ai/{planner,replanner,policy,toolcall,workbench,workbench_runner}.py` | as-built |
| §八 | 模型运行与资源管理 | 模型清单、按需加载、哈希校验、降级、显存/内存准入 | `app/core/{model_manager,models,model_specs,model_service,model_download,model_install}.py` | as-built |
| §九 | 媒体与实时链路 | 帧管理、编码、音轨封装、虚拟摄像头、实时跟踪降级 | `app/core/{media,video_write,audio,realtime,vcam,live_optimizer}.py` | as-built |
| §十 | 数据、状态与持久化 | 项目/任务/成果 SQLite 结构、原子写、账本、恢复 | `app/core/{project,task_state,task_status,atomic}.py`、`app/pipeline/ledger.py` | as-built |
| §十一 | 安全与授权 | TOTP 安装门禁、固定激活码、密钥不落库、证书链 | `app/core/{licensing,auth_config,secret_store,net_ssl}.py` | as-built |
| §十二 | 扩展方式 | 新增一个工具/模型/服务的最小步骤与必检项 | — | 规范 |
| 附录 A | 12 层 → 模块对照表 | 见 4.3.1 | — | — |
| 附录 B | 与蓝图的差距（planned） | 分节列"规划中未实现"，每条给出判定方式 | — | planned |

#### 4.3.1 12 层 → 真实模块对照（填入 §一/附录 A）

| 层 | 名称 | 真实模块（实测路径） |
| --- | --- | --- |
| L1 | UI | `app/ui/`（20 个：`main_window`、`pages`、`hubs`、`studio`、`workbench_panel`、`timeline`、`inspector`、`layout_tokens`、`theme`、`ar_page`、`camera_page`、`ai_page`、`model_center`…） |
| L2 | 应用服务 | `app/application/`（8 个：`service_container`、`bootstrap`、`image_service`、`video_service`、`realtime_service`、`project_service`、`artifact_service`） |
| L3 | AI 规划与编排 | `app/ai/`（13 个）+ `app/core/{job_scheduler,jobs,scheduler,processing_planner}.py` |
| L4 | 工具注册与调用 | `app/engines/`（`registry`、`base`、`external`、`adapters/`、`builtin/`） |
| L5 | 视觉引擎 | `app/core/{faces,swap,swap_models,landmarker,tracking,occlusion,face_parsing,upscaler,motion_blur,identity,scene_change,temporal_smoothing,illumination_match,sam2_segmenter}.py` |
| L6 | 生成式 AI | `app/ai/{generative,cloud_llm,llama_cpp_client}.py` + `app/core/{image_ai,api_providers,api_usage,ai_presets}.py` |
| L7 | 媒体处理 | `app/core/{media,video_write,audio}.py` |
| L8 | 实时处理 | `app/core/{realtime,vcam,live_optimizer}.py` |
| L9 | 模型运行与资源 | `app/core/{model_manager,models,model_specs,model_service,model_download,model_install,model_capability,restore_models,gpu,hardware,resources,cache}.py` |
| L10 | 质量与验证 | `app/core/{quality_assessment,quality_expression}.py`、`app/pipeline/quality_loop.py` |
| L11 | 项目任务数据 | `app/core/{project,task_state,task_status}.py`、`app/pipeline/{ledger,shot_plan,video_task}.py` |
| L12 | 运行监控与管理 | `app/core/{settings,performance_monitor,error_log,result_log,health,envcheck,atomic,subprocess_win,support,estimate}.py` |

这张表是"文档说了什么"与"代码里有什么"的唯一连接点：任何模块增删，改这一张表 + 对应章节即可，不新增第四份架构文档。

### 4.4 ③ `最终落地声明.md` 大纲（最终产品形态与完整功能验收目标）

来源：`docs/product/PRODUCT_REQUIREMENTS.md`（17 章，标题已完全匹配）。保留 17 章编号（因为 `EXECUTION_FLOW.md` 已按「§十一 任务管理」引用，章号是既有契约），每章统一改成三段式：

```
## §N <章名>
### N.1 最终形态（目标，不带状态词）
### N.2 可判定验收标准（每条必须是能判真假的句子 + 验证方式 + 证据位置）
### N.3 当前状态（已实现 / 部分实现 / 未实现 / 未验证）+ 证据指针
```

1. 最终产品应该是什么样
2. 软件整体界面应该达到什么水平
3. AI 模型中心
4. 图片合成中心
5. 视频合成中心
6. 实时摄像头合成
7. AI 自动合成工作台
8. AI 图像与视频生成
9. 人脸增强与画质修复
10. 项目管理和成果中心
11. 任务管理
12. CPU-only 性能与稳定性
13. 软件设置和系统管理
14. Windows 安装和交付
15. 完整工作流程
16. 具体质量标准
17. 需要消除的项目问题

硬约束：
- N.2 里不允许出现"流畅""美观""完善"这类无法判定的词，必须换成可测指标（帧率、耗时、失败率、文件可解码、状态落库）。
- N.3 必须引用可回读的证据（测试报告路径、`reports/current/*`、`validation/evidence/*`），没有证据就写 `NOT RUN` + 采集方式。
- 本文只写"合格线"，不写"怎么做"（怎么做在 ②）。

### 4.5 章号契约与引用规则

1. ② 的章号固定为 §一–§十二 + 附录 A/B；③ 固定为 §1–§17。章号一旦发布不再改动，只增不重排。
2. `docs/` 里的摘要文档（`ARCHITECTURE.md`、`TOOL_REGISTRY.md`、`EXECUTION_FLOW.md`）首行必须写「本文为摘要，权威定义见根《逻辑设计说明书》§X」。
3. 任何文档引用根文档时使用相对路径 `../逻辑设计说明书.md#§六`，不使用绝对路径或盘符。
4. 三份根文档各有一张"本文不写什么"的清单（见 §4.1 表格），发现越界内容就移走，不就地扩写。

---

## 5. 子目录说明文档清单

统一模板见附录 A。优先级：P0 = 没有它别人无法安全改动；P1 = 影响日常使用；P2 = 补充。

| # | 路径 | 一句话定位 | 必含要点 | 优先级 |
| --- | --- | --- | --- | --- |
| 1 | `README.md` | 项目说明文档 | §4.2 全 12 节 | P0（改写） |
| 2 | `逻辑设计说明书.md` | 运行架构与执行逻辑权威 | §4.3 全 12 章 + 附录 | P0（新建，源自 SYSTEM_DESIGN） |
| 3 | `最终落地声明.md` | 产品形态与验收标准权威 | §4.4 全 17 章 | P0（新建，源自 PRODUCT_REQUIREMENTS） |
| 4 | `docs/README.md` | 文档二级索引 | 现行文档表 + 归档说明 + 维护规则 | P0（重写） |
| 5 | `app/README.md` | 源码总览 | 6 个子包职责、禁止跨层、入口文件、验证命令 | P0 |
| 6 | `app/core/README.md` | 核心能力层 | 65 个模块按能力分组（模型/媒体/质量/数据/安全/监控），标注"新增模块放哪" | P0 |
| 7 | `app/ai/README.md` | AI 规划层 | 规划→校验→执行→重规划链路、禁止 AI 判定成功 | P0 |
| 8 | `app/application/README.md` | 服务层 | 服务容器生命周期、服务注册方式 | P1 |
| 9 | `app/engines/README.md` | 工具注册中心 | EngineSpec 字段、注册步骤、适配器约定 | P0 |
| 10 | `app/pipeline/README.md` | 任务流水线 | 状态机实现位置、账本、返工入口 | P1 |
| 11 | `app/ui/README.md` | 界面层 | 页面清单、布局令牌、设计约束（不直连引擎） | P1 |
| 12 | `tools/README.md` | 工具总览 | 六个子目录职责、统一入口 `test_runner.py`、selftest 运行方式 | P0 |
| 13 | `tests/README.md` | 测试集合 | 7 个子包对应范围、如何新增用例、如何本地跑 | P0 |
| 14 | `packaging/README.md` | 构建打包 | spec 文件对应产物、版本号来源、构建命令 | P0 |
| 15 | `installer/README.md` | 安装器 | 安装/卸载流程、写注册表位置、回滚 | P1 |
| 16 | `validation/README.md` | 验收证据 | 证据目录命名规则、如何新增一次验收 | P1 |
| 17 | `reports/README.md` | 运行产物 | 由谁生成、是否入库（否）、如何复现 | P2 |
| 18 | `releases/README.md` | 发布产物 | 版本目录规则、验收报告归档 | P2 |
| 19 | `Models/README.md` | 内置模型 | 清单、哈希、来源许可、如何更新 | P1 |
| 20 | `vendor/README.md` | 第三方组件 | OBS 虚拟摄像头来源/许可/替换步骤 | P1 |
| 21 | `assets/README.md` | 源码期资源 | brand/demo/screenshots/testset 各自用途 | P2 |

运行数据目录（`Projects/`、`Outputs/`、`Cache/`、`Logs/`、`Backups/`、`Settings/`）**不各写一份 README**（会造成 6 份重复），统一写 `docs/operations/RUNTIME_DATA_DIRS.md` 一份，各目录只留 `.gitkeep`。

---

## 6. 逐文件落位表

### 6.1 根目录 45 个文件

| 文件 | 类型 | 去向 | 动作 | 依据 |
| --- | --- | --- | --- | --- |
| `README.md` | 文档 | 根 | 按 §4.2 改写，末尾两节移出 | P1/P6 |
| `逻辑设计说明书.md` | 文档 | 根 | 新建（合并 `docs/architecture/SYSTEM_DESIGN.md`） | P2 |
| `最终落地声明.md` | 文档 | 根 | 新建（源自 `docs/product/PRODUCT_REQUIREMENTS.md`） | P2 |
| `发布说明.md` | 文档 | 根 | 保留（仅当前版本增量） | 既有约定 |
| `EULA.md` `LICENSE` | 文档 | 根 | 保留 | 法务 |
| `AGENTS.md` `CLAUDE.md` `GEMINI.md` `.windsurfrules` | 规则 | 根 | 保留，修正六步命令（§8.1） | P3 |
| `PROJECT_EXECUTION_TRACKER.md` | 文档 | `docs/operations/PROJECT_STATUS.md` | 下沉，根 README 指针 | 活跃状态卡，非规范 |
| `requirements.txt` | 配置 | 根 | 保留 | 构建入口 |
| `run.bat` | 脚本 | 根 | 保留（唯一启动入口） | 用户入口 |
| `setup.bat` | 脚本 | 根 | 保留（环境安装入口） | 用户入口 |
| `run_tests.bat` | 脚本 | 根 | 保留并改写为调用 `python -m tools.test_runner` | 测试入口 |
| `run_tests.py` | 脚本 | `tools/experiments/archive/root_cleanup_2026-12/` | 归档（与 `tools/test_runner.py` 重复） | 重复实现 |
| `run_test.py` | 脚本 | 同上 | 归档（一次性） | P4 |
| `run_console.bat` | 脚本 | 同上 | 归档（`run.bat` 已覆盖） | P4 |
| `install_virtualcam.bat` | 脚本 | 同上 | 归档（`tools/install_virtualcam.py` 已存在） | 重复 |
| `download_models.py` | 脚本 | 同上 | 归档（`tools/model_management/fetch_models.py` 已存在） | 重复 |
| `debug_lic.py` | 脚本 | `tools/licensing/debug_license.py` | 迁移（新建 `tools/licensing/`） | 授权调试仍在用 |
| `write_lic.py` | 脚本 | `tools/licensing/write_license.py` | 迁移 | 授权数据写入工具 |
| `write_lic2.py` | 脚本 | root_cleanup 归档 | 归档（`write_lic.py` 的重复版） | 重复 |
| `test_licensing.py` | 脚本 | `tools/licensing/selftest_licensing.py` | 迁移并改名 | 命名规范 |
| `test_licensing2.py` | 脚本 | root_cleanup 归档 | 归档（重复） | 重复 |
| `test_license.json` | 数据 | `tools/licensing/fixtures/test_license.json` | 迁移（测试夹具） | 与脚本同组 |
| `fix_auth_config.py` | 脚本 | root_cleanup 归档 | 归档（一次性修复） | P4 |
| `patch.py`（9 B） | 脚本 | root_cleanup 归档 | 归档（空壳） | P4 |
| `rewrite_main.py` | 脚本 | root_cleanup 归档 | 归档（一次性重写） | P4 |
| `write_readme.py` | 脚本 | root_cleanup 归档 | 归档（一次性生成器） | P4 |
| `temp_check.py` `temp_root.py` `temp_root2.py` `temp_root3.py` `temp_test.py` `temp_test2.py` | 脚本 | root_cleanup 归档 | 归档（临时探针） | P4 |
| `test_container.py` `test_import.py` `test_phase_f.py` `test_verify.py` | 脚本 | `tools/verification/legacy/root/` | 归档 | P4 |
| `test_install.py` | 脚本 | `tools/verification/manual/test_install.py` | 迁移（安装态检查仍有效） | 真实用途 |
| `output.txt` `compare.txt` | 产物 | root_cleanup 归档 | 归档 | P4 |
| `yl.jpg` | 资源 | `assets/brand/yl.jpg` | 迁移（品牌图，`packaging/yl.ico` 由其生成） | 资源归位 |
| `skills-lock.json` | 配置 | `.agents/skills-lock.json` | 迁移 | 属于技能清单 |
| `.gitignore` `.gitattributes` | 配置 | 根 | 保留，`gitignore` 增补（§8.3） | — |

迁移后根目录 = 16 个文件，其中脚本只有 `run.bat`、`setup.bat`、`run_tests.bat` 三个白名单入口。

### 6.2 `docs/` 根级 23 份文档

| 文档 | 去向 | 动作 | 理由 |
| --- | --- | --- | --- |
| `README.md` | `docs/` | 重写为唯一索引 | 8 条断链的源头 |
| `ARCHITECTURE.md` `TOOL_REGISTRY.md` `EXECUTION_FLOW.md` `API_CONFIGURATION.md` `MODEL_MANAGEMENT.md` `WINDOWS_DEPLOYMENT.md` `TEST_PLAN.md` `ACCEPTANCE.md` `TROUBLESHOOTING.md` | `docs/` 根级 | 保留为"现行规范"，补齐基线指针 | 被索引第一节引用 |
| `使用说明.md` `安装与授权.md` `本地模型预设与安装.md` | `docs/user/` | 下沉 | 面向使用者 |
| `打包与发布.md` `内置化与离线交付.md` | `docs/deployment/` | 下沉 | 交付流程 |
| `手动验证清单.md` | `docs/testing/` | 下沉 | 验收步骤 |
| `前后端接口文档.md` | `docs/api/` | 下沉 | 接口专题 |
| `性能与画质基线.md` | `docs/performance/` | 下沉 | 性能专题 |
| `界面布局优化.md` | `docs/architecture/` | 下沉 | 设计规范 |
| `界面布局重构方案_v6.2.md` | `docs/archive/` | 归档（83 KB，已完成方案） | P6 |
| `里程碑记录.md`（200 KB） | `docs/history/` | 下沉 + 按版本拆分计划 | P6 |
| `进度与差距评估.md`（70 KB） | `docs/history/` | 下沉，改名为「v6.2.5 进度与差距评估」 | 属历史快照 |
| `整体重构验收报告.md` | `docs/history/` | 下沉 | 阶段结论 |

### 6.3 `docs/` 子目录 15 → 14 的归并

| 现子目录 | 文件数 | 动作 | 目标 |
| --- | --- | --- | --- |
| `archive/` | 23 | 保留，接收 `界面布局重构方案_v6.2.md` 与 `v6/` | `archive/` + `archive/v6/` |
| `assets/` | 25 | 保留 | 不变 |
| `audit/` | 10 | 保留 | 不变 |
| `architecture/` | 2 | `SYSTEM_DESIGN.md` 上移根目录；接收 `界面布局优化.md` | 2 份专题 |
| `development/` | 7 | 保留；新增本方案 | 8 份 |
| `legal/` | 3 | 保留 | 不变 |
| `operations/` | 3 | 保留；接收 `Phase_F_*`（原 `user/`）、`Phase_D_*`（原 `api/`）、`PROJECT_STATUS.md` | 6 份 |
| `performance/` | 12（全 json） | json 移 `reports/performance/`；接收 `性能与画质基线.md` | 1 份正文 |
| `product/` | 2 | 两份全部上移/归档 → 目录取消 | — |
| `release/` | 2 | 保留 | 不变 |
| `testing/` | 1 | 接收 `手动验证清单.md` | 2 份 |
| `user/` | 1 | 原文件移 `operations/`；接收 3 份使用文档 | 3 份 |
| `api/` | 1 | 原文件移 `operations/`；接收 `前后端接口文档.md` | 1 份 |
| `deployment/` | 2 | 接收 `打包与发布.md`、`内置化与离线交付.md`；`Phase_E_*` 归档 | 4 份 |
| `v6/` | 6 | 整体移入 `archive/v6/`，目录取消 | — |
| （新建）`history/` | 0 | 接收里程碑、进度评估、整体重构验收 | 3 份 |

### 6.4 `tools/` 归位规则（120 个 `.py`）

| 现行 | 数量 | 规则 | 目标 |
| --- | --- | --- | --- |
| `tools/selftest_*.py` | 47 | 全部按前缀归集 | `tools/selftest/`（保持文件名，改动导入路径时同步 `tools/README.md`） |
| `tools/verification/_verify_*.py`、`_probe_*.py` | 17 | 按版本归档 | `tools/verification/`（现行）+ `legacy/`（旧版本） |
| `tools/experiments/archive/**` | — | 85 个 `.log`、12 个 `.jpg`、2 个 `.mp4`、120 个 `.pyc` 属运行产物 | 保留脚本，产物移 `reports/experiments/` 或忽略；`.pyc` 全目录清理由 `.gitignore` 兜底 |
| `tools/quality_gates/*` | 5 | 不动 | CI 直接调用 |
| `tools/model_management/*` | 6 | 不动，接收根 `download_models.py` 的合并判断 | 判重后只留一份 |
| `tools/benchmarks/` `diagnostics/` `screenshots/` | — | 不动 | — |
| `tools/_bench_infer_tmp.py` | 1 | 归档 | `experiments/archive/root_cleanup_2026-12/` |
| `tools/licensing/` | 新建 | 接收根目录授权相关 4 个文件 + fixtures | 见 6.1 |

### 6.5 冻结清单（本方案不动）

- `app/**` 源码结构不动（只在各包加 README）；任何模块拆分另立方案。
- `tests/**` 结构不动。
- `Models/`、`vendor/` 二进制不动。
- `packaging/*.spec`、`installer/*.py`、`tools/quality_gates/*`、`tools/test_runner.py` 内容不动（最多改注释里的路径）。
- `.github/workflows/ci.yml` 不动（实测不依赖被移动的路径）。
- 不删除任何文件；不修改 `docs/archive/**` 内容（只移动）。
- 不改 `app/core/paths.py` 的运行目录契约。

---

## 7. 迁移执行计划（B0–B6）

每批独立提交、独立回滚；上一批验收通过才进下一批。命令以 PowerShell 为准，仓库根 `D:\A\HCSP`。

### B0 · 快照与基线（不改内容）

```powershell
cd D:\A\HCSP
git status --short > Cache\tmp\b0-status.txt
git tag pre-docs-restructure-20261224
python -m tools.quality_gates.verify_versions
python -m tools.quality_gates.static_check
```

- 验收：`verify_versions` 输出"版本一致"；`git tag` 列出新标签。
- 回滚：`git tag -d pre-docs-restructure-20261224`。
- 注意：工作区当前有未提交改动（含 `.agents/skills/goal-system-execution/*` 的删除），B0 只打标签不提交，避免把别人的改动卷进来。

### B1 · 三份根文档（收益最大，风险最低）

1. `docs/architecture/SYSTEM_DESIGN.md` → 根 `逻辑设计说明书.md`（`git mv`），按 §4.3 重排章节、补附录 A 对照表、给每章加状态标注。
2. `docs/product/PRODUCT_REQUIREMENTS.md` → 根 `最终落地声明.md`（`git mv`），按 §4.4 加三段式。
3. `docs/product/HCSP_最终目标说明书.md` → `docs/archive/HCSP_最终目标说明书_原始粘贴稿.md`。
4. `docs/product/` 目录删除（已空）。
5. 修 4 处引用：`docs/architecture/HCSP_源码对照与执行方案.md`、`releases/v7.0/Phase_G_最终验收报告.md`、`validation/evidence/Phase_A_基线证据矩阵.md`（2 处）。
6. `README.md` 按 §4.2 重写（末尾两节移到 `docs/history/文档重构执行记录.md`）。

```powershell
git mv docs/architecture/SYSTEM_DESIGN.md 逻辑设计说明书.md
git mv docs/product/PRODUCT_REQUIREMENTS.md 最终落地声明.md
git mv docs/product/HCSP_最终目标说明书.md docs/archive/HCSP_最终目标说明书_原始粘贴稿.md
```

- 验收：附录 C 链接检查中，`../最终落地声明.md`、`../逻辑设计说明书.md` 相关断链归零（预计从 56 降到 ≤ 45）；`docs/README.md` 第一节基线指针可点。
- 回滚：`git reset --hard pre-docs-restructure-20261224`（仅当 B1 单独提交）。

### B2 · 根目录 28 个散落文件归位

```powershell
New-Item -ItemType Directory -Force tools\licensing, tools\licensing\fixtures, tools\verification\manual | Out-Null
New-Item -ItemType Directory -Force tools\experiments\archive\root_cleanup_2026-12 | Out-Null
New-Item -ItemType Directory -Force tools\verification\legacy\root, assets\brand | Out-Null
# 示例：授权工具组
git mv debug_lic.py tools/licensing/debug_license.py
git mv write_lic.py tools/licensing/write_license.py
git mv test_licensing.py tools/licensing/selftest_licensing.py
git mv test_license.json tools/licensing/fixtures/test_license.json
# 未跟踪文件用 Move-Item
Move-Item temp_*.py tools\experiments\archive\root_cleanup_2026-12\
```

- 注意：`git status` 里 `??` 的文件用 `Move-Item`，已跟踪的用 `git mv`，两者不要混。
- 验收：`python .agents/skills/project-doc-first-protocol/scripts/workspace_scan.py --root .` 的"可疑散落"只剩 `run.bat`、`setup.bat`、`run_tests.bat`。
- 回滚：`git reset --hard` + 把 `root_cleanup_2026-12` 里的文件移回根。

### B3 · `docs/` 收敛

按 §6.2 / §6.3 执行 `git mv`，顺序：先建设目标目录 → 再移文件 → 最后删空目录。重点三条：

```powershell
git mv docs/v6 docs/archive/v6
git mv docs/performance/*.json reports/performance/   # 先建 reports/performance/
git mv docs/里程碑记录.md docs/history/里程碑记录.md
```

- 验收：`docs/` 根级 md = 10 份；子目录 = 14 个；附录 C 链接检查断链数不高于 B1 后的数值（移动会新增断链，必须同步改链接）。
- 回滚：按批次提交逐个 `git revert`。

### B4 · 子目录说明文档（21 份，§5 清单）

- 顺序：P0 的 11 份 → P1 的 8 份 → P2 的 2 份；每写完一份立刻在 `docs/README.md` 登记（不留孤儿）。
- 验收：§5 表格 21 行全部存在且非空；每份含"放什么/不放什么/验证命令"三要素。

### B5 · 联动更新

1. `AGENTS.md`（及 `CLAUDE.md`/`GEMINI.md`/`.windsurfrules` 的同源块）：把第 2/4/6 步的命令换成**真实存在**的脚本（§8.1）。
2. `docs/README.md` 重写：现行文档表 + 归档说明 + 维护规则，删除指向不存在文件的条目。
3. `.gitignore` 增补：`tools/**/*.log`、`reports/performance/`、`Cache/tmp/`。
4. `PROJECT_EXECUTION_TRACKER.md` → `docs/operations/PROJECT_STATUS.md`，并修正 `AGENTS.md` 里的读取清单。
5. 检查 `docs/*` 中所有 `见 ../X.md` 形式引用（附录 C 脚本可重复跑）。

- 验收：链接检查断链数 = 0（`archive/` 内部的旧断链允许保留，需在脚本里排除该目录并记录豁免清单）。

### B6 · 全量验证与收尾

```powershell
python -m tools.quality_gates.verify_versions
python -m tools.quality_gates.static_check
python -m tools.quality_gates.verify_reports
python -m tools.test_runner --suite unit
python -m tools.test_runner --suite pipeline
python -m tools.test_runner --suite ai
```

加：附录 C 链接检查、`workspace_scan.py --root .`、按附录 A 抽查 3 份 README 的八节完整性。全部通过后追加 OP 记录（一条汇总 + 每批一条明细）。

---

## 8. 部署与工程联动优化

### 8.1 修正 `AGENTS.md` 的失效六步（必须与 B5 同步）

三条可选路径，推荐 (b)：

| 方案 | 做法 | 代价 | 结论 |
| --- | --- | --- | --- |
| (a) 恢复 `goal-system-execution` | `git checkout HEAD -- .agents/skills/goal-system-execution` | 只能恢复 6 个文件，`scripts/` 从未入库 → 六步仍然跑不通 | 不成立 |
| (b) 改用现存脚本 | 第 2 步 → `.agents/skills/project-doc-first-protocol/scripts/workspace_scan.py`；第 4 步 → `placement_check.py --path <p> --kind <doc|script|test|asset|config|data>`；第 5 步 → `doc_impact_check.py --changed <files>` | 需改 3 行命令 + 1 处工具名（`--kind module` → 6 类之一） | **推荐**，脚本已实测可运行 |
| (c) 改为不依赖脚本的纯人工六步 | 删掉命令，只留检查项 | 失去可执行性，回到"靠自觉" | 可选兜底 |

### 8.2 CI 与打包不受影响（已实测）

- `.github/workflows/ci.yml` 6 个门禁全部走 `python -m ...`，不引用根脚本 → B2 移动无影响。
- `packaging/*.spec` 对将被移动的文件 0 命中 → B2 移动无影响。
- 唯一需要人工确认的是 `packaging/build_release.py` 是否引用 `yl.jpg`（当前 `packaging/yl.ico` 已存在，图标不依赖源图）。

### 8.3 `.gitignore` 增补

```gitignore
# 工具运行产物（不得入库）
tools/**/*.log
tools/**/*.mp4
reports/performance/
Cache/tmp/

# 文档构建临时
docs/**/*.tmp
```

### 8.4 运行目录边界（不改代码，只写规范）

`app/core/paths.py` 已定义：`APP_ROOT`（可写数据根，可被 `HCSP_HOME` 覆盖）、`BUNDLE_ROOT`（只读资源根）、`Projects/Models/Cache/Settings/Backups/Logs/Outputs` 全部由 `APP_ROOT` 派生。规范写入 `docs/operations/RUNTIME_DATA_DIRS.md`：六个目录的用途、保留策略、清理责任、禁止手工写入的内容。**本方案不修改 `paths.py`。**

### 8.5 根入口收敛为 3 个

`run.bat`（启动）、`setup.bat`（环境安装）、`run_tests.bat`（测试）。不改其行为，只把 `run_tests.bat` 内容改成调用统一入口 `python -m tools.test_runner`（当前它调 `run_tests.py`，而后者将被归档——这是 B2 唯一的"行为依赖"，必须同批完成）。

---

## 9. 验收标准（逐条可判定）

| # | 判据 | 验证方式 | 通过标准 |
| --- | --- | --- | --- |
| A1 | 根目录文件数 ≤ 16，脚本仅 3 个入口 | `Get-ChildItem -File` 计数 | 实测数字达标 |
| A2 | 根目录三份文档存在且各有唯一职责 | 三份文件存在 + §4.1 分工表逐项对照 | 无内容重复段落（抽查 3 处主题） |
| A3 | `docs/` 根级 md = 10，子目录 = 14 | 目录计数 | 精确匹配 |
| A4 | 链接断链 = 0（排除 `archive/`） | 附录 C 脚本 | 输出 `断链: 0` 或仅剩豁免项 |
| A5 | 21 份目录 README 齐全且含三要素 | §5 清单逐项检查 | 21/21 |
| A6 | 文档不再把目标写成事实 | 抽查 `最终落地声明.md` 17 章 N.3 | 每章都有状态词 + 证据指针 |
| A7 | `AGENTS.md` 六步命令全部可执行 | 逐条复制执行 | 6/6 退出码 0 |
| A8 | 代码门禁不退化 | `verify_versions`/`static_check`/`verify_reports`/`test_runner unit` | 与 B0 基线一致或更好 |
| A9 | 无文件被删除 | `git log --diff-filter=D --name-only` | 本次重构提交中删除数 = 0 |
| A10 | OP 记录齐全 | `docs/operations/OPERATION_LOG.md` | 每条含目标/变更/验证/回滚 |

---

## 10. 风险与逆向验证（Pre-mortem）

假设六个月后这次文档重构被判定失败，最可能的三个原因与预防：

| 失败场景 | 触发条件 | 预防动作 | 恢复方式 |
| --- | --- | --- | --- |
| **文档再次增殖**：又出现 `xxx_v2.md`、`xxx_最终版.md` | 没有"新增文档必须登记"的机制 | B5 在 `docs/README.md` 写死"新文档必须进索引，否则视为孤儿"；`workspace_scan`/`doc_impact_check` 纳入每次收尾 | 季度巡检，把未登记文档归档 |
| **根文档变成宣传稿**：`最终落地声明.md` 的 N.3 全部被填成"已完成" | 没有证据要求 | 强制 N.3 引用 `validation/evidence/*` 或 `reports/current/*`；无证据只能写 `NOT RUN` | 用 `verify_reports` 做结构门禁 |
| **迁移半途而废**：B3 改了一半，`docs/` 里一半新一半旧 | 一次性大批量移动、无批次验收 | 分批 + 每批独立提交 + 每批链接检查 | `git revert` 单批 |

其他两点：

- **移动导致的历史断链扩散**：`archive/` 内旧文档引用了 `v6/v6.0.0_final_state.md` 等路径，移动 `v6/` 后断链增加（实测 archive 内已有 14+8+5+4=31 条旧断链）。对策：`archive/` 内**不改链接**，在 `docs/README.md` 声明"归档区链接不保证可用，以文件名为准"，检查脚本排除 `archive/`。
- **`run_tests.bat` 与新入口的耦合**：`run_tests.py` 被归档后若 `run_tests.bat` 未同步改动，测试入口直接失效。对策：B2 与 `run_tests.bat` 改写放在同一次提交，B6 用 A8 验证。

---

## 11. 明确不做

- 不拆分 `app/core`（65 个模块）——需要单独方案与回归基线。
- 不重写 `docs/archive/**` 的内容与链接。
- 不修改 `app/core/paths.py`、`licensing.py`、`model_manager.py` 等现有逻辑（工作区里它们已有未提交改动，本方案不介入）。
- 不删除任何文件、不清理 `Models/`、不碰 `vendor/`。
- 不动 CI 配置与打包脚本的逻辑（只核对路径引用）。
- 不新增第四份架构/验收文档；本方案本身在落地后归档到 `docs/history/`。

---

## 附录 A · 子目录 README 模板

```markdown
# <目录名> 说明

> 职责一句话：本目录负责……
> 权威定义见：根《逻辑设计说明书》§X / 根《最终落地声明》§N（如适用）

## 1. 放什么
（3–8 条，按文件/子目录分组）

## 2. 不放什么
（明确排除项 + 应该放哪）

## 3. 入口与用法
（可复制命令，含参数示例）

## 4. 数据与产物
（生成什么、落在哪、是否入库）

## 5. 约定与命名
（命名规范、版本规则、禁止事项）

## 6. 验证方式
（命令 + 期望输出，PASS 判据）

## 7. 相关文档
（相对链接，≤ 5 条）

## 8. 维护
（谁在什么条件下更新本 README）
```

## 附录 B · 文档头信息规范

任何现行文档（不含 `archive/`）首屏必须有以下元信息块，缺项视为不合格：

```markdown
| 项 | 值 |
| --- | --- |
| 状态 | 现行 / 草案 / 归档 |
| 基线 | 根《最终落地声明》§N / 根《逻辑设计说明书》§M |
| 版本 | vX.Y.Z（与 app/core/paths.py 的 APP_VERSION 一致或注明适用版本） |
| 最后核对 | YYYY-MM-DD + 核对方式（命令/人工） |
```

## 附录 C · 链接检查脚本（可复用，本次实测用同一逻辑）

```powershell
$root = 'D:\A\HCSP'
$md = Get-ChildItem $root -Recurse -File -Filter *.md |
      Where-Object { $_.FullName -notmatch '\\\.venv\\|\\\.git\\|\\docs\\archive\\' }
$broken = @()
foreach ($f in $md) {
    $text = Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8
    foreach ($m in [regex]::Matches($text, '\[[^\]]*\]\(([^)#][^)]*)\)')) {
        $link = $m.Groups[1].Value.Trim()
        if ($link -match '^(https?:|mailto:|#)') { continue }
        $link = ($link -split '#')[0]
        if (-not $link) { continue }
        if (-not (Test-Path -LiteralPath (Join-Path $f.DirectoryName $link))) {
            $broken += "$($f.FullName.Substring($root.Length + 1)) -> $link"
        }
    }
}
"断链: $($broken.Count)"
$broken
```

建议落地时把它固化为 `tools/quality_gates/check_doc_links.py`（Python 版，退出码 0/1），纳入 B6 与 CI 可选步骤——本方案未实现该脚本，标注 **待实现**。
