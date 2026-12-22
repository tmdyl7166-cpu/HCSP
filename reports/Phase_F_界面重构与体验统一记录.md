# Phase F：界面重构与体验统一记录

日期：2026-12-23　版本：夜灵 AI Face Studio v6.3.2.1　口径：PASS / FAIL / PARTIAL / BLOCKED / NOT RUN

## F0 结论速览

| 项 | 结果 | 说明 |
|---|---|---|
| 三区外壳与布局自适应（离屏 181/142/57 项） | PASS | 本轮复跑 `selftest_layout_fit 181/181`、`selftest_no_scroll 142/142`、`selftest_ui_layout_v2 57/57` |
| 6 个一级页面可切换、无异常 | PASS | 离屏探针逐项 `win.navigate(key)`：OverviewPage / AiPage / ArPage / OutputsPage / CameraPage / SettingsPage 全部 visible=true、error="" |
| 首页真实数据面板 | PASS | 四块大数字均来自 `_HealthWorker` 实时巡检与 `models.inventory()`/`gpu.snapshot()`，探针实测非占位 |
| 无固定数字与虚构状态 | PASS | 概览 CPU/内存/磁盘/队列/模型就绪/项目/输出目录均为运行时取值；生成式能力如实显示未接入 |
| 设置项落地核对 | PASS | 设置页含 5 家 API 配置行 + 3 套本地 YL 模型行 + AI 方案/任务执行/显存监控（Phase C 已核实） |
| 目标 8 个一级导航分组（概览/图片/视频/实时/工作台/模型中心/项目成果/设置） | PARTIAL（保守未改） | 保留既有 6 项导航与交互习惯；模型中心仍为对话框从概览/设置打开；不新增二级标签，避免破坏既有离屏自测与用户习惯 |
| 统一操作流组件（抽象为独立组件） | PARTIAL（保守未改） | 各页已有「素材→参数→模型→执行→进度→结果→导出」流程与统一三区外壳；未抽出新的共享组件，避免大范围改动现有页面类 |
| 统一状态/弹窗/错误/文件选择 | PASS（现状核对） | 统一 `status_message` + 状态栏；错误中文原因 + 脱敏；各页共用 `common.py` 组件与 `theme` 令牌；A-1 `QFileDialog` 历史问题在 Phase G 再复核 |

## F1 离屏探针实测（`reports/archive_phaseF/_probe_phase_f.py`，输出 `probe_phase_f.json`）

环境：临时 `HCSP_HOME` 沙箱 + `Models` 目录联接（只读真实模型）；`QT_QPA_PLATFORM=offscreen`；窗口 1500×950；`tools.make_demo` 生成示例项目（2 场景 / 1 来源 / 2 目标 / 各 5 人）。

**侧边栏**（`NAV` 顺序与展开文案；1500 宽时响应式自动折叠为图标，展开后）：

1. 项目概览
2. AI 自动合成工作台
3. AR 自动合成
4. 成果内容
5. 虚拟摄像头
6. 系统设置

**页面切换**：

| 导航 key | 页面类 | 可见 | 异常 |
|---|---|---|---|
| overview | OverviewPage | true | 无 |
| ai | AiPage | true | 无 |
| ar | ArPage | true | 无 |
| outputs | OutputsPage | true | 无 |
| camera | CameraPage | true | 无 |
| settings | SettingsPage | true | 无 |

**首页概览真实数据（探针时刻）**：

| 卡片 | 标题 | 实测显示 |
|---|---|---|
| 总体状态 | 运行正常 | 自检时间 05:46:37 |
| CPU 负载 | 12% | 6 核 · 队列 0/0 |
| 可用内存 | 3821 MB | 内存占用 61% |
| 磁盘剩余 | 27.5 GB | 缓存 2.2 MB · 3 个临时文件 |

- `_last_health` 原始快照：`level=ok, time=05:46:37, cpu_percent=12.0, cpu_count=6, disk_free_gb=27.5, memory={available_mb:3821.0, percent:61.0, total_mb:10018.0}, cache={bytes:2340551, files:3, mb:2.2}, models={ready:true, missing_required:0, blocked:0}, queue={active:0, queued:0, max_concurrent:1, serial:true}, issues=[]`。
  - 注：探针在临时沙箱运行，`disk_free_gb` 为沙箱所在系统盘剩余（27.5GB）；真实项目目录 D 盘当前剩余约 5.4GB（见 Phase E 探针），二者都是真实读数。
- 当前配置卡：项目「示例项目 · 夜景人像 · 2 个场景」、当前场景「场景 01 · 合影照片」、运算方式「CPU · VirtualBox Graphics Adapter (WDDM)」（标签省略号截断）、换脸引擎「就绪」、输出目录为沙箱 outputs、修复门禁「开启」。
- 模型工具管理卡：人脸定位/人脸特征/换脸推理均「已安装」，换脸栈「可用」。
- 无任何固定演示数字：数据均取自巡检快照、模型清单与 GPU 快照。

**设置页 API 卡片**（`findChildren(QLabel)` 含 API/YL 文案，共 10 条）：

- 「建议使用云端 API（待配置） · 轻量配置」
- 「自动 → 本机模型（未配置 API Key，暂用本机）」
- YL1API（vidu 接口）/ YL2API（gemini 接口）/ YL3API（gpt 接口）/ YL4API（alibaba 接口）/ YL5API（alibaba_cloud 接口）
- 本地 YL 模型 1（FLUX.2 Klein 4B + Wan 2.2 TI2V-5B）/ 本地 YL 模型 2（FLUX.2 [dev] + Wan 2.2 I2V-14B）/ 本地 YL 模型 3（FLUX.2 [dev] + Wan2.2-Animate-14B）

> 说明：设置页文案仍列出「本地 YL 模型 1/2/3」，其状态在 Phase E 已确认不可用（未接入推理后端且下载清单失效）；属既有 UI 文案，列入 Phase G 遗留项。

## F2 回归（`reports/archive_phaseF/regF_*.log`）

| 套件 | 结果 |
|---|---|
| tools.selftest_ui_new | 72/72 通过 |
| tools.selftest_ui_layout_v2 | 57/57 通过 |
| tools.selftest_layout_fit | 181/181 通过 |
| tools.selftest_no_scroll | 142/142 通过 |
| tools.selftest_v625 | 40/40 通过 |
| tools.selftest_ai_page | 19/19 通过（截图 Cache/shots/14_AI处理完成.png） |
| tools.selftest_ai_presets | 15/15 通过 |

合计 526 项离屏 UI 检查全部通过，既有可用交互无回退。

## F3 与目标信息架构的差异（如实记录）

方案 §4.2 建议 8 个一级入口（项目概览 / 图片合成 / 视频合成 / 实时合成 / AI 工作台 / 模型中心 / 项目成果 / 设置）。现状为 6 个一级入口：

| 目标入口 | 现状承载 |
|---|---|
| 项目概览 | `overview`（已升级为真实巡检数据面板） |
| 图片合成 | `ai`（AiPage 内的图片/处理流程） |
| 视频合成 | `ai` + `ar`（ArPage 承载视频/实时合成视图） |
| 实时合成 | `camera`（CameraPage 虚拟摄像头/实时预览） |
| AI 工作台 | `ai` 内工作台视图（WorkbenchPanel，路由 `workbench` 等旧 key 均指向 `ai`） |
| 模型中心 | `ModelCenterDialog` 对话框，从概览「打开 AI 模型中心」/ 设置页打开，不占一级导航 |
| 项目成果 | `outputs`（OutputsPage） |
| 设置 | `settings`（SettingsPage） |

未拆分为 8 个一级入口的原因：拆分需要重排 `NAV`/`PAGE_ROUTE`/堆栈顺序，并改动依赖 6 项索引的全部离屏自测与用户既有快捷键/习惯，与「不推翻现有三区外壳与交互习惯、不改大规模页面结构」约束冲突；按 DoD（操作一致 / 首页真实数据 / 无虚构 / 不回退）本轮以核对与实测为主，不做破坏性重排。