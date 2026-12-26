# 夜灵 AI Face Studio v6.2.5 · 进度与差距评估
> 版本基线：`APP_VERSION = "6.2.5"`（`app/core/paths.py`），Windows 文件版本资源 6.2.5.0（`packaging/version_app.txt`、`version_installer.txt`、`version_uninstaller.txt`）；构建脚本 `verify_versions()` 强制一致
> 版本基线：`APP_VERSION = "6.2.3"`（`app/core/paths.py`），Windows 文件版本资源 6.2.3.0（`packaging/version_app.txt`、`version_installer.txt`、`version_uninstaller.txt`）；构建脚本 `verify_versions()` 强制一致
> 评估日期：2026-12-17（初版）；最近更新：2026-12-21（v6.2.5 界面/交互升级 + 拖拽上传与 Before/After 滑动对比 + P0/P1 画质优化 + 干净重打包，见 §6.15 / M52）
> 事实来源：历史审计 `docs/archive/源码级审计报告_v5.2.1.md`（AST 全量扫描 168 个 `.py` / 41,228 行）与 v6.x 逐项实测
> 执行手册：历史版 `docs/archive/发布落地操作手册_v5.2.1.md`（v5.2.1 阶段口径；当前发布以 [打包与发布.md](../deployment/打包与发布.md) 为准）
> 历史流水：`docs/archive/进度与差距评估_历史版_v5.2.0及以前.md`（M13–M37 逐版本记录，仅作留档，不再更新）
> 2026-12-17 内置化改造：运行时不再下载人脸模型；8 个随包文件、静态 ffmpeg、虚拟摄像头 DLL 与 Runtime 全部内置；`Models/versions.json` 4 个 `sha256` 已回填。详见 [内置化与离线交付.md](../deployment/内置化与离线交付.md)。
> 2026-12-19 更新（历史）：v5.2.2 发布包已构建（`dist/夜灵 AI Face Studio 安装程序.exe` 1,191,291,478 B / SHA256 `d5bf8762…`），W3 **5/5 PASS**，冻结包安装→首启→`--shot` 冒烟通过；虚拟摄像头蓝屏根因（输入摄像头 VirtualBox Webcam 本身纯蓝）与修复自测见 [手动验证清单.md](../testing/手动验证清单.md) §16；§1/§2 中“`dist/` 不存在”“v5.2.0 证据失效”等表述为 2026-12-17 快照，现以 [打包与发布.md](../deployment/打包与发布.md) §六为准。
> 2026-12-20 更新（M44，历史）：本地运行优化 22 项复验（M43）后，按修复计划修正版将 TOTP 容差调为 ±2 窗口（±60 秒时钟偏差）并补充失败时间提示；完成 v5.2.2 第 8 次构建（1,191,293,750 B / `53f94888…`，2026-12-20 03:49:11）。
> 2026-12-20 更新（M45，历史）：全功能实测复验并修复 `gxx` 合并提交损坏的产品源码，完成 v5.2.2 **第 9 次构建**：`dist/夜灵 AI Face Studio 安装程序.exe` **1,191,291,510 B / SHA256 `6d42caed…`**（2026-12-20 06:33:34），W3 **5/5 PASS**，永久码与 TOTP 动态码冻结包冒烟均通过；历史明细见 §6.8。
> 2026-12-20 更新（M48，历史）：v6.1.0 质量增强与智能调度落地并完成首次 v6.1 构建（1,191,436,718 B / `0fd32809…`），详见 §6.11。
> 2026-12-20 更新（M49，历史）：v6.2.1 补齐默认值迁移、调度器语义、实时/视频条件触发、修复模型按任务覆盖、ORT 物理核线程与低内存会话释放，完成干净重打包；随后追加 AR 左栏画布一致化补丁并再次重打包：`dist/夜灵 AI Face Studio 安装程序.exe` **1,190,857,071 B / SHA256 `33a5dc13…`**（2026-12-20 23:25:53），W3 **5/5 PASS**；当时的包与验证见 §6.12 与 [打包与发布.md](../deployment/打包与发布.md) §九。
> 2026-12-20 更新（M50，历史）：版本号升至 **v6.2.2**（`APP_VERSION=6.2.2` / 文件版本 6.2.2.0），AR 左栏画布一致化随 v6.2.2 正式发布并完成干净重打包：`dist/夜灵 AI Face Studio 安装程序.exe` **1,190,859,254 B（1135.7 MB）/ SHA256 `a5ddb4d0…`**（2026-12-20 23:49:20），W3 **5/5 PASS**（文件版本 6.2.2.0），冻结主程序 `--shot` exit 0（11.4 s，800×736、15,890 B）；详见 §6.13 与 [打包与发布.md](../deployment/打包与发布.md) §十。
> 2026-12-21 更新（M51，当前）：版本号升至 **v6.2.3**（`APP_VERSION=6.2.3` / 文件版本 6.2.3.0），新增作图 AI 接口 **YL4API = alibaba（Alibaba MaaS，`https://maas-api.antdigital.com/v1`）**、修复“API 密钥填进去以后无法激活”、AI 页 4 个 API 按钮改 2×2 网格、模型中心 4 行与密钥匹配提示，并完成干净重打包：`dist/夜灵 AI Face Studio 安装程序.exe` **1,190,861,984 B（1135.7 MB）/ SHA256 `a9143299…`**（2026-12-21 01:28:39），W3 **5/5 PASS**（文件版本 6.2.3.0），冻结主程序 `--shot` exit 0（38.7 s，1152×626、83,420 B）；最新验证见 §6.14 与 [打包与发布.md](../deployment/打包与发布.md) §六 / §十一。

## 0. 文档口径

本文件只回答三件事：**现在有什么、差什么、先做什么**。每条结论必须能落到「代码位置 / 可执行命令 / 日志或产物」三者之一，否则标 `待复验`。

状态标记：

| 标记 | 含义 |
|:--:|---|
| ✅ | 已实现，且本次运行或本次静态审计有直接证据 |
| 🟡 | 已实现，但证据来自历史记录，本次未复跑（或产物已不存在，需重建后再判定） |
| 🟠 | 接口存在但行为与声明不一致（“有代码、没生效”） |
| 🔴 | 缺失或阻断交付 |
| ⬜ | 明确不做（有取舍理由，需在对外文档同步说明） |

与旧版文件的关系：旧版把 M13–M37 的逐项修复流水与“已完成”结论写在同一页，导致「历史结论」与「当前代码」混在一起（例如旧版称“模型完整性校验已补齐”“商用门禁已代码化”，实测均不成立）。本次重构把**历史流水归档**，本文件只保留当前状态、差距与路线；证据细节回到审计报告。

## 1. 一页结论

| 维度 | 状态 | 一句话结论 |
|---|:--:|---|
| 换脸与视频流水线 | ✅ | 核心 22 项能力全部有实现与完整调用链（审计 §3A）；分片、续跑、微片返工、音轨合并都真实存在 |
| AI 规划与策略 | ✅ | 计划必经 `policy` 白名单/夹紧/未知字段拦截；`app/ai/*` 静态扫描无命令执行入口（审计 §3A） |
| 实时换脸 + 虚拟摄像头 | ✅ | 共享内存 80 字节头 + 3 槽 NV12 + HKCU 注册，不依赖 OBS（审计 §2.4） |
| 质量评估 | 🟠 | 身份/清晰度/接缝/时序/遮挡/表情均有实现，但表情是五点纹理代理、遮挡是肤色启发式，不是语义分类 |
| 安装 / 打包链 | ✅ | v6.2.3 干净构建已完成（M51；1,190,861,984 B / `a9143299…`，见 [打包与发布.md](../deployment/打包与发布.md) §六 / §十一）；W3 5/5（6.2.3.0）、冻结主程序 `--shot` exit 0（38.7 s）；安装器 GUI 手工全流程仍待真机补证（§6.13 / §6.14） |
| 卸载安全 | ✅ | M39 已加固：`validate_target` 拒绝盘符根/受保护目录/无标记目录，`--purge` 需 `confirmed=True`，vcam 按归属删除；2026-12-20 专项探针 PASS（§6.6）；GUI 人工待补证 |
| 授权（离线） | 🟡 | 定位为“防误用、非强 DRM”（TOTP 种子/HMAC/激活哈希内嵌，DPAPI 仅本机加密）；M44 TOTP 容差 ±60 秒（±2 窗口通过、±3 拒绝）；2026-12-20 TOTP 动态码安装→`first_run.pass`→首启消费与永久码安装用例 PASS |
| 供应链完整性 | 🟡 | 运行时不再下载；`Models/versions.json` 4 个 `sha256` 已回填；2026-12-20 `stamp_model_hashes --check` exit 0、`verify_bundled_assets` 29/29、构建预检通过；运行时篡改检测仍待真机复验 |
| 插件边界 | ✅ | P1-3 已修：外部插件默认关闭，需 `enabled=true` + `sha256` 匹配且路径受限（M39）；2026-12-20 回归 PASS |
| 测试基线 | ✅ | 2026-12-21 v6.2.3 复验（§6.14）：`selftest_v623` 24/24、`selftest_api_activation` 31/31、`selftest_ui_new` 71/71、`selftest_layout_fit` 181/181、`selftest_no_scroll` 142/142、`selftest_v621` 16/16、`selftest_v61` 17/17、`_verify_v600` 79/80（唯一 FAIL 为既有离屏时序项 `ai 不横向裁切（1120×720）`，见 §6.13）、`_verify_v601` 24/29（既有断言漂移）、`selftest_ai_page` 18/19（流水线质量结论 `retry`）；`selftest_degradation` / `selftest_realtime_tracking` / `selftest_gfpgan_gate` / `selftest_identity` 12/12 / 12/12 / 4/4 / 7/7 为 v6.2.2 沿用（本轮改动未触及这些链路）；历史脚本差异见归档 |
| 文档一致性 | ✅ | 2026-12-21 v6.2.3 已同步全部现用文档并归档 v5.x 旧报告（`docs/archive/`）；`README` / `发布说明` / `打包与发布` / 各专题文档与 6.2.3 / 6.2.3.0 一致（v6.2.2 及更早记录保留为历史章节） |

四条结论：

1. **功能实现度高于文档给人的印象**：这不是壳工程。真正的问题集中在**边界**（卸载器、插件、供应链、授权定位），而不是“有没有做”。
2. **发布闸门建议只卡 5 项**：P0-1（卸载器）、P1-3（插件）、P1-4（哈希）、P1-5（vcam DLL）、P1-6（临时脚本）。P0-2 属于产品定位决策：要么承认“防误用非强 DRM”并写进销售文案/EULA，要么改在线签发（工作量 L）。
3. **当前测试结果不能直接当发布依据**：8 项 FAIL 需先归因（测试错 / 夹具缺 / 环境不足 / 真实回归），再决定修测试还是修产品；判定方法与命令见 §6.1 与操作手册阶段 D。
4. **从“能跑”到“能发”的最短路径是 R1→R4**（§9）：先修阻断，再补物料与哈希，再构建+签名+干净机验收，最后发布。逐条操作在 `docs/archive/发布落地操作手册_v5.2.1.md`。

风险计数（审计 §7）：**P0 × 2、P1 × 4、P2 × 5、P3 × 4**。

---

## 2. 版本与规模基线

| 目录 | 文件数 | 行数 | 职责 | 是否进发布包 |
|---|---:|---:|---|---|
| `app/` | 81 | 28,751 | 主程序：core / ai / engines / ui / pipeline | 是（主程序 exe） |
| `installer/` | 2 | 1,273 | Tk 安装器 + 卸载器 | 是（安装程序 + 卸载.exe） |
| `packaging/` | 1 | 156 | PyInstaller 构建编排 + 4 个 spec + 3 个版本资源 | 否（构建期） |
| `tools/` | 84 | 11,048 | 49 自测 / 5 基准 / 4 截图 / 12 历史验收 / 9 安装工具 / 1 包初始化 | 否 |

运行依赖（`requirements.txt`）：PySide6 6.12.1、opencv-python 4.14.0.94、numpy 2.5.5、onnxruntime 1.32.0、imageio-ffmpeg 0.8.2、pygrabber 0.2、onnx 1.23.2（仅安装期导出 emap）。
构建依赖（`packaging/requirements-build.txt`）：pyinstaller 6.22.3、pillow 12.0.0。

当前工作区事实（2026-12-20 实测，替代 2026-12-17 快照）：

| 项 | 实测 |
|---|---|
| `dist/` | 存在：`夜灵 AI Face Studio 安装程序.exe`（v6.2.2 / M50，1,190,859,254 B，SHA256 `a5ddb4d0d329bafdc872075c7cfdfa0c2a14d9bc5b7d232d1310b44873563f9c`，2026-12-20 23:49:20）与 `SHA256.txt`；W3 5/5 PASS（文件版本 6.2.2.0） |
| `Models/` | 10 个文件 / 1,031.8 MB（YuNet、ArcFace、inswapper、emap、GFPGAN、opencv_faces ×2、`versions.json`、`manifest.json`、`.gitkeep`） |
| `Models/versions.json` | 4 个模型 `sha256` 已回填，`stamp_model_hashes --check` 与 `verify_bundled_assets` 29/29 通过 |
| `vendor/obs-virtualcam/` | `obs-virtualcam-module64.dll` 239,888 B + `COPYING`（GPL-2.0）+ 安装/卸载 bat |
| `yl.jpg` | 存在（构建时 `tools.make_icon` 生成 `packaging/yl.ico`） |
| 磁盘余量 | 构建前约 5.4 GB 空闲；构建需要 ≥8 GB 建议余量（`build/` + `build_payload/` + `dist/` 约 3 GB，安装载荷约 1.1 GB）；构建完成后已清理 `build/` 与 `build_payload/` |
| 本机可用内存 | 8 GB 物理内存（空闲约 2–3 GB）；视频/微片自测会占用 1–2 GB，建议串行执行 |

版本号有 **4 处**必须同步，缺一就会出现“装完显示旧版本”：

1. `app/core/paths.py:17` → `APP_VERSION`（运行时显示、W3 期望值、`install.json` 记录）
2. `packaging/version_app.txt` → `filevers/prodvers/FileVersion/ProductVersion`
3. `packaging/version_uninstaller.txt`
4. `packaging/version_installer.txt`

`tools/verification/_verify_w3_release.py` 用 `APP_VERSION + ".0"` 做期望值，只校验**主程序与安装器**两个文件版本；因此改 py 不改 `version_app.txt` / `version_installer.txt` 会直接 FAIL，而 `version_uninstaller.txt` 需在阶段 E4 手工核对。

---

## 3. 已经落地的能力（按层，含证据）

| 层 | 能力 | 主要入口 | 状态 | 证据 |
|---|---|---|:--:|---|
| 交互 | 六入口 + 三区工作台（左输入 / 中舞台 / 固定操作条） | `app/ui/studio.py`、`main_window.py` | ✅ | 本次 `_smoke_layout`、`selftest_ui_new`、`selftest_ui_layout_v2`、`selftest_layout_fit` 全部 exit 0（`Cache/verify/results_ui1.csv`） |
| 交互 | 结果区诊断、权限边界、任务台账、定向返工入口 | `app/ui/ai_page.py`、`pages_extra.py` | ✅ | 同 UI 组；`selftest_ai_page` 本次未跑（需 AI/模型，耗时 20–220 s） |
| 智能 | 规则计划 + 本机/云端模型计划 + 失败重规划（≤2 轮） | `app/ai/planner.py`、`replanner.py`、`assistant._run_with_replan` | ✅ | `selftest_policy` PASS；`selftest_replan` 收尾复跑 **20/20**（GFPGAN 失败改为“保留换脸 + 报告降级说明”） |
| 智能 | 策略白名单、参数夹紧、未知字段拦截、执行前可用性复查 | `app/ai/policy.py`、`toolcall.py` | ✅ | `selftest_policy` 复跑 “策略层自测全部通过”；静态扫描 `app/ai/*.py` 无 `eval/exec/os.system` |
| 智能 | 任务诊断（规则 + 模型两条路径） | `app/ai/diagnose.py` | ✅ | `selftest_diagnose` PASS（0.7 s） |
| 控制 | 严格单任务队列 + 内存/显存/磁盘准入 + 排队 ETA | `app/core/job_scheduler.py`、`resources.py` | ✅ | `selftest_queue` / `selftest_serial_queue` / `selftest_cancel` / `selftest_vram` 全 PASS |
| 控制 | 任务状态持久化，重启只标“已中断”不自动重跑 | `app/core/task_state.py` | ✅ | 代码路径 + `selftest_cancel` |
| 控制 | 视频逻辑分片 + 10–20 帧物理微片 + 帧区间续跑 | `assistant._process_segments`、`resume_video`、`_repair_state` | 🟡 | 代码完整（审计 §2.3）；本次视频类自测未通过（§6.1），历史记录 17/17 |
| 控制 | 微片级 / 分片级定向返工，未命中帧字节不变 | `_rework_micro`、`_rework_segments` | 🟡 | 历史 `selftest_micro` 22/22、`selftest_rework` 12/12、`selftest_retry_auto` 11/11；本次因夹具缺失 FAIL |
| 执行 | 换脸（对齐 → emap 投影 → tile 并行推理 → ROI 贴回） | `app/core/swap.py` | ✅ | `selftest_perf_p0` PASS；历史 `selftest_ai` 5 脸 / 相似度 0.884 |
| 执行 | 修复族 GFPGAN / CodeFormer / GPEN + 强度混合 + 失败降级 | `swap._restore_one`、`restore_models.py` | ✅ | 降级链路实测 5/5 张脸走 USM 且结果有标注；脚本 7/8 的唯一 FAIL 是“插件数 7→8”断言过期 |
| 执行 | 遮挡门禁 + 身份守卫（二次 ArcFace 相似度） | `swap._swap_impl`、`_identity_guard` | ✅ | `selftest_occlusion_gate`、`selftest_identity`（历史 PASS） |
| 执行 | 质量评估（身份/清晰/接缝/时序/遮挡/表情） | `engines/registry.py:555` | ✅ | `selftest_quality` 5/5；门禁与降级见 `selftest_degradation` 12/12 |
| 实时 | 实时换脸 + 时域融合 + 场景切换 + 单槽丢帧 | `app/core/realtime.py` | ✅ | 历史 `selftest_realtime` 10/10、P95 57.6 ms |
| 实时 | 虚拟摄像头（共享内存 NV12 + HKCU 注册） | `app/core/vcam.py` | ✅ | 历史 DirectShow 枚举 + 读回 1280×720、色差 0.4 |
| 数据 | 设置/项目原子写 + `.bak` 回退 + 退出冲刷 | `settings.py`、`project.py` | ✅ | 代码路径（审计 §5.1） |
| 数据 | 缓存/中间产物清理（完成/启动/退出/低磁盘） | `cache.py`、`main._stage_artifacts_clean` | ✅ | 代码路径 + `selftest_report` 的缓存用例 PASS |
| 数据 | 随包模型校验 + 热更换 + 回滚（运行时不下载） | `model_install.py`、`model_manager.py` | ✅ | `RUNTIME_DOWNLOADS=False`；`verify_bundled_assets` 29/29 PASS；热更换历史用例 PASS |
| 授权 | TOTP / 固定激活码 / 一次性首次通行证 / DPAPI + 机器绑定 | `licensing.py`、`auth_config.py` | 🟠 | 功能可用；安全性问题见 P0-2 |
| 交付 | 安装器（TOTP/永久码门禁 + 快捷方式 + HKCU 登记） | `installer/app_installer.py` | 🟡 | 代码完整；本次未复跑安装 E2E（`dist/` 不存在） |
| 交付 | 卸载器 + vcam 注册清理 | `installer/uninstaller.py` | 🔴 | 功能可用但破坏性路径无校验（P0-1） |
| 交付 | 构建编排 + 模型暂存 + SHA256.txt | `packaging/build_release.py` | 🟡 | 代码完整；本次未构建 |

---

## 4. 功能状态矩阵

### 4.1 A 类：真正实现、可直接使用（22 项，审计 §3A）

| 功能组 | 代表能力 | 代码位置 |
|---|---|---|
| 换脸核心 | 对齐 / 特征 / emap 投影 / tile 并行 / ROI 贴回 / 二次身份守卫 | `core/swap.py:603-828`、`999-1036` |
| 修复族 | GFPGAN / CodeFormer / GPEN + 强度混合 + 单脸失败降级 | `swap.py:843-884`、`core/restore_models.py` |
| 门禁 | 遮挡率 ≥0.45 跳过、身份相似度守卫 | `swap.py:709-753` |
| 质量评估 | 身份 / 清晰度 / 接缝 / 时序 / 遮挡 / 表情 | `engines/registry.py:555-798` |
| 图片链路 | analyze → plan → swap → blend → restore → evaluate → 返工 → 报告 | `assistant.py:455-620`、`:1300` |
| 视频链路 | 分片 / 续跑 / 微片返工 / 音轨合并 / 成片自检 | `assistant.py:680-2300` |
| 重规划 | 失败事实 → 新计划 → 再过策略；同动作失败 2 次停 | `assistant.py:1202-1297`、`ai/replanner.py` |
| 队列与准入 | 严格单任务、内存/显存/磁盘预检、串行 ETA | `core/job_scheduler.py:41-226`、`resources.py` |
| 任务持久化 | 重启只标“已中断” | `core/task_state.py` |
| 模型管理 | 清单 / 下载续传 / 热更换 / 回滚 / 代数失效 | `model_manager.py:521-700` |
| AI 规划与策略 | 白名单、参数夹紧、命令/路径字段拦截 | `ai/planner.py:268-363`、`policy.py:29-246` |
| 模型调用 | 本机 Ollama（禁代理）/ 云端 OpenAI 兼容（DPAPI Key） | `ai/ollama_client.py:82-460` |
| 离线授权 | TOTP / 固定码 / 首次通行证 / DPAPI + 机器绑定 | `licensing.py:58-346` |
| 敏感配置 | DPAPI 加密，非 Windows 明确失败不伪加密 | `secret_store.py:33-99` |
| 实时换脸 | 单槽丢帧、时域融合、场景切换、质量门禁回退 | `realtime.py:34-380` |
| 虚拟摄像头 | 80 字节头 + 3 槽 NV12 共享内存 + HKCU 注册 | `vcam.py:54-311` |
| 安装 / 卸载 / 构建 | 载荷复制、install.json、快捷方式、HKCU 登记、PyInstaller 链 | `installer/*`、`packaging/build_release.py` |
| 工作台 UI | 六入口、三区外壳、响应式、诊断与台账 | `ui/*.py` |

### 4.2 B 类：只有接口 / 未完整生效（5 项，审计 §3B）

| 项目 | 代码 | 现状 | 影响 |
|---|---|---|---|
| 模型商用禁用 | `core/models.py:105-107`、`172-174`；`engines/base.py:45-53` | `commercial_mode_enabled()` 恒 False；`model_block_reason()` 恒 `""` | 引擎 `blocked_reason` 永远为空，**许可门禁实际不拦截**；UI 仍显示“商用禁用 N 个”（`ui/pages_extra.py:1055-1059`）→ 声明与实现不一致 |
| 模型哈希闭环 | `models.py:310-379` 写 `checksums.json`；`model_manager.py:384-392` 只读 `versions.json` | 两套存储未打通；`versions.json` 四个 `sha256` 全空；`checksums.json` 不存在 | 加载前**不校验任何内容**；只有手点“校验模型文件”才 TOFU 记录，且加载链不读它 |
| 外部插件生态 | `engines/external.py:50-196`；`registry.py:872-887` | 协议完整、无内置插件、无签名/来源校验、导入即注册 | 可写 `plugins.json` 即可执行任意命令（P1-3） |
| 许可迁移 / 多机 | `licensing.py:144-177` | 机器指纹含卷序列号 | 换硬盘 / 改盘符后永久授权失效（设计选择，需在 FAQ 明示） |
| 首次通行证与时钟 | `licensing.py:289-294` | 依赖本机 UTC，回拨时钟可延长/绕过 24 h | 低风险，可与 `activated_at` 单调性一起加固 |

### 4.3 C 类：依赖外部模型 / 服务（缺了就不可用，属正常设计）

| 能力 | 依赖 | 缺失时行为 |
|---|---|---|
| 换脸 | YuNet + ArcFace + inswapper + `inswapper_emap.npy` | 引擎 passthrough，提示“模型未安装” |
| 人脸修复 | `gfpgan_1.4.onnx`（或 CodeFormer/GPEN） | 跳过修复，USM 锐化降级 |
| 视频编码 / 音轨 | ffmpeg（PATH 或 `imageio-ffmpeg`） | 回退 `cv2.VideoWriter`；无音轨合并 |
| AI 规划 / 优化 | 本机 Ollama `127.0.0.1:11434` 或云端兼容接口 + Key | 回退内置规则计划并标注来源 |
| 虚拟摄像头 | `vendor/obs-virtualcam/*.dll` + HKCU 注册 | 提示未注册/缺模块，实时预览仍可用 |
| 摄像头枚举 | `pygrabber`（DirectShow） | 空列表 + 手动输入提示 |
| 云端模型列表 | `GET {base}/models` | 空列表 + 手动填模型名 |

### 4.4 D 类：仅测试 / 演示 / 历史验收（不进发布包）

| 分组 | 数量 | 文件 |
|---|---:|---|
| 自测 | 49 | `tools/selftest_*.py` |
| 基准 | 5 | `bench_realtime`、`bench_restore_quality`、`bench_stages`、`bench_startup`、`bench_swap_quality` |
| 截图 | 4 | `shots.py`、`shots_auto.py`、`shots_presets.py`、`shots_auth.py` |
| 历史验收 | 12 | `tools/verification/_probe_*`（4）、`_verify_v501*`（3）、`_verify_w1/w3`（2）、`_verify_ai_*/ar_manual`（3） |
| 演示 / 临时 | 3 | `make_demo.py`、`_smoke_layout.py`、`_bench_infer_tmp.py` |
| 冒烟 | 1 | `smoke_test.py` |
| 安装 / 工具 / CI | 9 | `fetch_models`、`install_*`（3）、`make_icon`、`perf_baseline`、`env_check`、`run_m1_regression`、`auto_sync_scripts` |
| 包初始化 | 1 | `tools/__init__.py` |

### 4.5 E 类：冗余 / 死代码（2026-12-17 已全部清理）

| 符号 | 位置 | 行数 | 判定 | 处理结果 |
|---|---|---:|---|---|
| `ReworkManager` | `core/rework.py` 全文件 | 74 | 全仓无 `import rework` | **已删除文件**（功能由 `_rework_micro` 覆盖） |
| `QualityReport` | `core/quality_report.py` 全文件 | 147 | 全仓无导入 | **已删除文件**（报告由 `_write_report` 生成） |
| `QualityAssessor` | `core/quality_assessor.py` | 126 | 仅自测引用 | **已删除模块与对应自测**（`occlusion`/`motion_blur`/`quality_expression` 保留） |
| `JobManager` | `core/jobs.py`（原 272-450） | ~180 | 生产零调用，仅 `selftest_queue` | **已删除类**；`selftest_queue` 改测 `JobScheduler`（17/17 PASS） |
| `highlight_persons` | `core/swap.py`（原 1113-1129） | 17 | 引用计数 1（仅定义） | **已删除**（预览由 UI 侧绘制） |
| `_color_match` | `core/swap.py`（原 1067-1074） | 8 | 引用计数 1（仅定义） | **已删除**（由 `_local_color_match` 取代） |
| `commercial_mode_enabled` | `core/models.py`（原 105-107） | 3 | 引用计数 1 | **已删除占位函数** |
| `ollama_status` | `ai/assistant.py`（原 2441） | ~4 | 仅 `selftest_ai` 使用 | **已删除**；自测改为 `ollama_client.available()` |

死代码清理合计约 560 行，`python -m compileall app tools` 与全部自测复跑通过；历史版本报告已统一移入 `docs/archive/`，当前目录只保留发布用文档。

---

## 5. 差距与风险（对交付的影响）

| 编号 | 等级 | 问题 | 代码位置 | 对交付的影响 | 发布闸门 |
|---|:--:|---|---|---|:--:|
| P0-1 | P0 | 卸载器 `--target` 无校验，`--purge` 直接递归删除；并会无条件删除 OBS 的 CLSID 注册 | `installer/uninstaller.py:149-185`、`:120`、`:163` | 用户可被删掉任意目录（含仓库）；卸载还会破坏用户其它 OBS 安装 | **否（已修复）** |
| P0-2 | P0 | TOTP 种子 / HMAC 密钥 / 激活码哈希全部内嵌 | `app/core/auth_config.py:15-39`；`licensing.py:185-192` | 无法主张“防破解”；DPAPI 只是本机加密 | **否（已修复，文案/定位）** |
| P1-3 | P1 | 外部插件 = 任意命令执行（`plugins.json` 无签名/确认，导入即注册） | `engines/external.py:147-148`、`registry.py:887` | 本地攻击面 + 企业安全评审必问项 | **否（已修复）** |
| P1-4 | P1 | **已修复（2026-12-17）**：运行时不再下载；4 个 `sha256` 已回填，`stamp --check` 与构建预检阻断空哈希/不一致 | `model_install.py`、`models.verify_models`、`tools/stamp_model_hashes.py`、`packaging/build_release.py` | 构建侧完整性已闭环；运行时篡改提示仍需真机复验 | 否（已修复） |
| P1-5 | P1 | vcam DLL 位于用户可写目录且注册进 HKCU，无哈希/签名校验；组件为 GPL-2.0 | `vcam.py:295-311`；`paths.py:90-104` | 跨进程代码执行；闭源分发需核 GPL 义务 | **否（已修复）** |
| P1-6 | P1 | 快捷方式用可预测临时 `.ps1` + `ExecutionPolicy Bypass` | `installer/app_installer.py:150-156` | TOCTOU；未来若提权会升级为提权漏洞 | **否（已修复）** |
| P2-7 | P2 | TOTP 失败计数只在本进程 | `ui/activation_dialog.py:187-199`；`app_installer.py:33` | 重启即重置，门禁被弱化 | 建议 |
| P2-8 | P2 | 源码模式 `--shot` 无条件绕过授权 | `app/main.py:36-42`、`:154`、`:222`、`:256` | 源码/开发包外流即可白用全部功能 | 建议（流程管控） |
| P2-9 | P2 | CI 脚本把 token 拼进 remote URL 并打印命令 | `tools/auto_sync_scripts.py:166`、`:100-103` | token 落入 `.git/config`、日志、进程命令行 | 建议（若启用该脚本） |
| P2-10 | P2 | 商用/许可禁用是 no-op，但 UI 仍显示“商用禁用 N 个” | `models.py:172-174`；`ui/pages_extra.py:1055-1059` | 对外承诺与实现不一致，合规风险 | **否（已修复，文案）** |
| P2-11 | P2 | 云端 Base URL 任意可填且自动附带 `Authorization` | `ai/ollama_client.py:63-69`、`:200-209` | 用户误填/被诱导时 Key 外发 | 建议 |
| P3-12 | P3 | **已修复（2026-12-17）**：ffmpeg 改为随包 imageio-ffmpeg 优先，PATH 仅源码兜底 | `audio.py::ffmpeg_exe` | 降低二进制劫持风险 | 否（已修复） |
| P3-13 | P3 | `FFmpegWriter` 的 stderr 管道未持续消费 | `video_write.py:83-86` | 极端日志量下可能阻塞 | 可延后 |
| P3-14 | P3 | 缓存清理可能跟随目录联接 | `cache.py:93-117` | 越界删除（概率低） | 可延后 |
| P3-15 | P3 | 日志脱敏只覆盖固定模式 | `support.py:40-52` | 素材名/错误文本可能残留 | 可延后 |

### 5.1 必须同步处理的“声明-实现”不一致

| 声明出现在 | 声明内容 | 实际 | 处理方式（二选一） |
|---|---|---|---|
| UI 模型中心（`pages_extra.py:1055`） | “商用禁用 N 个” | `model_block_reason()` 恒空 → 不拦截 | **已解决**：`commercial_mode_enabled()` 已删除，代码中无该文案，`model_block_reason()` 数据驱动 |
| 旧版本文档、销售话术 | “模型完整性校验已补齐” | 哈希未闭环，加载不校验 | 补齐闭环（P1-4）／改为“可手动校验” |
| 销售话术、`auth_config.py` 注释 | 暗示“离线授权防破解” | 密钥内嵌，可伪造 | **已解决**：明确“防误用，非强 DRM” |
| 旧版本文档 | “商用/许可门禁已代码化” | 恒 False | **已解决**：同第一行 |

> 原则：**对外只承诺代码能做到的事**。做不到就改文案；改文案的成本远低于“被发现承诺未兑现”。

---

## 6. 验证现状（哪些结论现在还能用）

### 6.1 本次实测（2026-12-17，本机 Windows 11 / CPU 推理 / 可用内存约 2.6 GB）

| 组 | 命令 | 结果 | 证据 |
|---|---|:--:|---|
| 静态 | `python -m compileall -q app installer tools packaging` | PASS（exit 0） | 本次审计会话 |
| 静态 | `python -X utf8 Cache\verify\audit_scan.py` | PASS（168 文件 / 41,228 行） | `Cache/verify/audit_summary.txt` |
| UI | `_smoke_layout`、`selftest_ui_new`、`selftest_ui_layout_v2`、`selftest_layout_fit` | **4/4 PASS** | `Cache/verify/results_ui1.csv` |
| 策略 | `selftest_policy` | 首轮 FAIL 5 项 → 复跑 **PASS** | `Cache/verify/logs/batch1_selftest_policy.log`、`Cache/verify/logs/batch1b_selftest_policy.log` |
| 性能/监控/硬件/预设/诊断/队列/取消/显存/场景/时域/质评 | 14 个脚本 | **全部 PASS** | `Cache/verify/results_batch1.csv` |
| 演示 | `make_demo` | PASS（13 s，生成 3 个示例素材） | `Cache/verify/results_demo.csv` |
| 报告 | `selftest_report` | **FAIL**：`KeyError: 'resume'`（`selftest_report.py:59`） | `Cache/verify/logs/batch1b_selftest_report.log` |
| 重规划 | `selftest_replan` | **FAIL**：15/20（5 项均为 USM 降级断言） | `Cache/verify/logs/batch1b_selftest_replan.log` |
| 降级 | `selftest_degradation` | **FAIL**：`TypeError: got multiple values for 'face_ratio'` | `Cache/verify/logs/batch1b_selftest_degradation.log` |
| 降级回退 | `selftest_fallback` | **FAIL**：7/8（“健康卡覆盖 7 个插件”实际 8 个） | `Cache/verify/logs/batch1b_selftest_fallback.log` |
| 微片返工 | `selftest_micro` | **FAIL**：`RuntimeError: 测试短片为空` | `Cache/verify/logs/batch1b_selftest_micro.log` |
| 分片返工 | `selftest_rework`、`selftest_retry_auto` | **FAIL**：`IndexError: resume_*.json 不存在` | `Cache/verify/logs/batch1b_selftest_*.log` |

### 6.2 失败归因（初步，需按手册阶段 D 复判）

| 现象 | 直接原因 | 归因 | 处理动作 |
|---|---|---|---|
| `selftest_report` KeyError | `run_video` 返回体没有 `resume` 键，测试直接下标 | 测试无防御 + 视频任务早期失败（需读 `pipeline_*.json` 定位） | 测试改 `.get()` 并打印失败原因；再定位视频阶段 |
| `selftest_replan` 15/20 | 5 项断言依赖“GFPGAN 失败 → USM 降级”，本机 GFPGAN 正常 | 测试依赖“缺模型/故障”环境 | 改为显式故障注入（monkeypatch），不依赖环境 |
| `selftest_degradation` TypeError | `_swap_one` 替身签名落后于 `swap.py:799`（多了 `source/spec/boost`） | **测试漂移（已确认）** | 改 `lambda *a, **k: ...` |
| `selftest_fallback` 7/8 | 断言“健康卡覆盖 7 个插件”，实际 8 个 | 测试硬编码数量 | 改为读 `registry.health_report()` 实际条数 |
| `selftest_micro` 短片为空 | 依赖 `Cache/resume_test/clip_single_face.mp4`（由 `selftest_resume` 生成） | 夹具顺序依赖 | 自建夹具；缺前置时明确报“需先跑 selftest_resume” |
| `selftest_rework` / `selftest_retry_auto` | 依赖同目录 `resume_*.json` | 同上 | 同上 |
| `selftest_policy` 首轮 5 FAIL / 复跑 PASS | 未定位；疑似首轮受全局状态或并发影响 | **疑似 flaky** | 串行单独复跑 3 次；若复现则加状态隔离 |

> 结论：**8 项 FAIL 中至少 4 项已确认是测试问题（漂移/硬编码/夹具），不是产品回归**；但“测试全绿”在归因完成前不能作为发布依据。

> **2026-12-17 收尾实测（按上表逐项复跑）**：`selftest_degradation` 12/12、`selftest_fallback` 8/8、`selftest_report` 15/15（视频样本 3 帧、对比图落入 `artifacts_*`）、`selftest_replan` 20/20、`selftest_queue` 17/17、`selftest_quality` 5/5（1080p×100 帧）、`selftest_ai` 通过（5 脸、相似度 0.887、18.5 s）。仅 `selftest_micro` / `selftest_rework` / `selftest_retry_auto` 因缺少 `Cache/resume_test` 夹具未跑，需先执行 `selftest_resume` 或按 B8 自建夹具，属待真机项。

### 6.3 历史证据（🟡 需按新代码复跑才可引用）

| 能力 | 历史记录 | 复跑方式 |
|---|---|---|
| 视频续跑 / 帧区间回退 | 17/17（2026-12-10） | `python -m tools.selftest_resume` |
| 微片返工 | 22/22（含音轨 4.00→4.00 s） | `python -m tools.selftest_micro` |
| 分片返工 / 自动返工 | 12/12、11/11 | `selftest_rework`、`selftest_retry_auto` |
| AI 页端到端 | 19/19（5 人全换、质量 0.886） | `python -m tools.selftest_ai_page` |
| 质量维度 | 5/5（含全帧 100 帧 178 s） | `python -m tools.selftest_quality` |
| 实时换脸 / 虚拟摄像头 | 10/10 帧、读回 1280×720 色差 0.4 | `selftest_realtime`、`selftest_vcam_app` |
| M1 回归套件 | 8 脚本 PASS（CUDA/TensorRT/DML BLOCKED） | `python -m tools.run_m1_regression` |
| 发布包 v5.2.0 | 1,191,298,800 B / SHA256 `b9e2477c…8083` | **已失效**，`dist/` 不存在 |

### 6.4 已经失效、已被替代的证据（历史快照）

- **2026-12-17 的“`dist/` 不存在”结论已过期**：当前 `dist/` 已有 v5.2.2 安装包，包体与验证以 [打包与发布.md](../deployment/打包与发布.md) §六 与本节 §6.6–§6.8 为准。
- **v5.2.0 旧包证据**（1,191,298,800 B / SHA256 `b9e2477c…`）仅作历史留档，不再作为本次交付物。
- **`Cache/verify/*.csv`**：2026-12-17 的采样只代表当时环境；每次发布前必须重跑并归档到 `Cache/verify/<日期>/`（本轮为 `Cache/verify/20261220_final_verify/`）。

### 6.5 从未验证（外部条件不具备）

| 项 | 为什么没做 | 判定规则 |
|---|---|---|
| 干净 Win10 / Win11 虚拟机安装 | 无快照环境 | 全新系统、无 Python、无 OBS、无管理员，走 TOTP 安装 + 首启 + 卸载 |
| 真实全新物理机 | 无第二台机器 | 同上，另加显卡驱动差异 |
| 代码签名 / SmartScreen | 无证书 | 签名后 `Get-AuthenticodeSignature` 为 Valid，且首次运行无“未知发布者” |
| ARM64 / 32 位 / Win7-8 | 不在支持范围 | 明确写入“不支持”，不做测试 |
| CUDA / TensorRT / DML 帧率 | 本机无对应后端 | 有卡机器上跑 `bench_realtime`，与 CPU 基线并列记录 |
| 安装器 GUI 全流程 | 需人工点击 | 按 `docs/手动验证清单.md` §13.1 / §15 逐项勾 |
| 真实 1366×768 / 4K 屏 | 无实机 | 目视检查三区布局、按钮不被裁切 |
| 云端 Key 实网调用 | 无生产 Key | 用测试 Key 走一次规划 + 一次模型列表 |
| 长时间稳定性（>2 h） | 未安排 | 循环短视频任务 2 h，观察内存/句柄增长 |
| 与他人 OBS 共存 | 未安排 | 先装 OBS 再用本程序，注册表与设备枚举均正常 |

### 6.6 2026-12-20 本地运行优化复验与第 7 次构建（M43，历史）

| 项 | 结果 | 证据 |
|---|---|---|
| 本地运行优化 M35 14 项 + M36 8 项 | 21 项直接 PASS；安装器 150% DPI 受 1280×720 屏幕限制（100%/125% PASS，150% 按 1080p 的 976px 高度模拟 PASS） | [optimization_suggestions.md](../archive/optimization_suggestions.md)、`Cache/verify/20261220_optimization_verify/` |
| 专项探针 | `verify_optimizations.py` 10/10；`verify_ui_optimizations.py` 4/4 | `verify_optimizations.log`、`verify_ui_optimizations.log` |
| 回归套件 | `selftest_policy` 全 PASS；`opt` 32/32；`queue` 17/17；`perf_p0` 全通过；`report` 15/15；`ui_new` 76/76；`layout_fit` 181/181；`gfpgan_gate` 4/4；`degradation` 12/12；`performance_monitor` 8/8；`session_lifecycle` 6/6 | 各自 `.log` |
| 旧验证脚本差异 | 3 处断言过期（`FIX-7`、`W1-1/2`、`W4B-4`），因 M39 卸载安全校验（目标标记 + purge 二次确认）未同步到旧脚本；非产品回归，对应行为已由专项探针复验 PASS | `_verify_v501_fixes.log`、`verify_w1_layout.log`、`verify_v501_win.log`、`verify_optimizations.log` |
| 最终构建（第 7 次） | 安装程序 **1,191,292,857 B**，2026-12-20 02:23:53，SHA256 `e05092aae290e1f2a86076215f31ab0ea4300f480704b6fd12de8896b85d43d6`；主程序 167,923,525 B / 卸载器 10,922,474 B；W3 **5/5 PASS**（`w3_7.log`） | `dist/SHA256.txt`、`w3_7.log`、`_final_state_m43.txt` |
| 冻结包冒烟 | 安装 exit 0（32.3 s，`install.json` 2026-12-20T02:26:47 / 5.2.2 / onefile / models_bundled=true，`license.dat` 666 B，Models 8）；首启 `--shot` exit 0（14.2 s），出图 1200×680 / 84,652 B | `smoke7_run.log`、`smoke7/shot_first_run.png` |
| 外部条件项 | 安装器 GUI 手工全流程、代码签名、CUDA/TensorRT/DML、Ollama 实网、干净虚拟机仍为待真机/外部条件项 | [发布说明.md](../../发布说明.md) §七、[手动验证清单.md](../testing/手动验证清单.md) §16/§17 |

### 6.7 2026-12-20 TOTP 容差调整与第 8 次构建（M44）

| 项 | 结果 | 证据 |
|---|---|---|
| 修复计划核对 | Issue 1 双点击流程已实现（`selftest_ai_page` 19/19）；`require_model_ready` 仅检查必需模型文件；`first_run.pass` 24 小时通行证不改 | `Cache/verify/20261220_fixplan_review/selftest_ai_page.log`、`verify_optimizations.log` |
| TOTP 容差 | `TOTP_WINDOW=2`（±2 个 30 秒窗口，约 ±60 秒时钟偏差）；固定时刻 `-2..+2` 通过、`±3` 拒绝；当前时刻码通过 | `totp_window_probe.log` |
| 失败提示 | 启动授权窗与安装器提示补充“请确认系统时间正确（动态码每 30 秒刷新）” | `app/ui/activation_dialog.py`、`installer/app_installer.py` |
| 回归 | `compileall` exit 0；`verify_optimizations.py` 10/10；`selftest_ai_page` 19/19；`_verify_v501_fixes.py` 7/8（FIX-7 旧脚本断言过期）；`_verify_v501_win.py` 3/4（W4B-4 同上） | `compileall_after_fix.log`、`verify_v501_fixes_after_fix.log`、`verify_v501_win_after_fix.log` |
| 最终构建（第 8 次） | 安装程序 **1,191,293,750 B**，2026-12-20 03:49:11，SHA256 `53f9488869c0b503253db6b3ddb1a23a7598d2f690e3b18e8cf240b001368bf5`；主程序 167,922,647 B / 卸载器 10,922,347 B；W3 **5/5 PASS**（`w3_8.log`） | `dist/SHA256.txt`、`w3_8.log`、`_final_state_m44.txt` |
| 冻结包冒烟（永久码） | 安装 exit 0（34.8 s，`install.json` 2026-12-20T03:56:30 / 5.2.2 / onefile / models_bundled=true，`license.dat` 666 B，Models 8）；首启 `--shot` exit 0（18.6 s），出图 1200×680 / 84,169 B | `smoke8_run.log`、`smoke8/shot_first_run.png` |
| 冻结包冒烟（TOTP 动态码） | 安装 exit 0（25.9 s，`install.json` 2026-12-20T03:57:25 / 5.2.2 / onefile）；`first_run.pass` 666 B 写入、`license.dat` 不存在；首启 `--shot` exit 0（14.9 s），出图 1200×680 / 84,654 B，首启后 `first_run.pass` 消失 | `smoke8_totp_run.log`、`smoke8_totp/shot_first_run.png` |
| 外部条件项 | 安装器 GUI 手工全流程、代码签名、CUDA/TensorRT/DML、Ollama 实网、干净虚拟机仍为待真机/外部条件项 | [发布说明.md](../../发布说明.md) §七、[手动验证清单.md](../testing/手动验证清单.md) §16/§17 |

### 6.8 2026-12-20 全功能实测复验、源码合并损坏修复与第 9 次构建（M45）

| 项 | 结果 | 证据 |
|---|---|---|
| 源码核对与修复 | `gxx` 合并提交改写了 13 个产品文件，其中 11 个为损坏/未文档化改动（另 2 个为 M44 合法提示改动）：`cache.py`/`settings.py`/`vcam.py` 语法错误，`realtime.py` 的 `LiveSwapper` 丢失 `_default_side/mode/set_mode/set_source/set_options/submit/poll/pop_error/clear/stop/run`，`licensing.py::_attempts_file()` 错误导入；已从最后一次正常提交 `a73b53a` 恢复并保留 M44 TOTP 改动；另修复 `tools/selftest_chrome_vcam.py` 页面加载竞态与精确 `deviceId` | `Cache/verify/20261220_final_verify/gitrepo.py`、`diff_*.txt`、`restore_good.py` |
| 静态 / 资源预检 | `compileall` exit 0；`tools.env_check` 仅 3 项 CPU 建议；`stamp_model_hashes --check` 通过；`verify_bundled_assets` 29/29；`build_release.py --preflight-only` 通过 | `compileall.log`、`env_check.log`、`verify_bundled_assets.log`、`preflight_build.log` |
| 全功能自检 | 40+ `selftest_*` 全 PASS（micro 22/22、pipeline、resume 17/17、rework 12/12、retry_auto 11/11、audio 14/14、video_ai 9/9、person 9/9、tracking 14/14、realtime_tracking 12/12、realtime 10/10、ai_page 19/19、replan 20/20、ai_presets 22/22、cloud_models 30/30、ui_new 76/76、ui_layout_v2 56/56、layout_fit 181/181、degradation 12/12、quality 5/5、gfpgan_gate 4/4、session_lifecycle 6/6、performance_monitor 8/8、opt 32/32、queue 17/17、report 15/15、analysis 17/17、hardware 18/18、identity 7/7、fallback 8/8、cancel 10/10、vram 27/27 等） | `Cache/verify/20261220_final_verify/results_*.csv`、`_summary_tails.txt` |
| GUI / 真实操作 | `tools.smoke_test` exit 0（133.6 s，项目加载 → 场景切换 → 人物选择 → 视频/图片导出 → 保存）；6 个主入口 `--shot` 全部 exit 0（overview/ai/ar/outputs/camera/settings）；`_verify_ai_workbench` 16/16、`_verify_ai_video` 5/5、`_verify_ar_manual` 5/5 | `results_gui.csv`、`shot_*.png`、`smoke_test_run3.log` |
| 虚拟摄像头 / Chrome | `selftest_vcam` 1280×720 左红右蓝；`selftest_vcam_app` 色差 0.4；`selftest_chrome_vcam` 1280×720 left [255,1,1] right [0,0,253]（修复测试脚本后通过） | `selftest_vcam*.log`、`selftest_chrome_vcam_fixed.log` |
| 授权 / 安装器 | `_verify_v501` 7/7；`verify_optimizations` 10/10；`verify_ui_optimizations` 4/4；`probe_cache_clean` PASS；3 个旧脚本各 1 处断言过期（非产品回归）；`probe_installer_ui` 150% 受 720p 屏幕限制 | `verify_*.log`、`probe_*.log` |
| 最终构建（第 9 次） | 安装程序 **1,191,291,510 B（1136.1 MB）**，2026-12-20 06:33:34，SHA256 `6d42caeda4b03992719b6f6a1c77b1f498bb7bbd0f88746ad98348269ac35c7a`；主程序 167,923,451 B / 卸载器 10,920,047 B；W3 **5/5 PASS**（`w3_9.log`） | `dist/SHA256.txt`、`w3_9.log`、`_final_state_m45.txt` |
| 冻结包冒烟（永久码） | 安装 exit 0（46.8 s，`install.json` 2026-12-20T06:36:03 / 5.2.2 / onefile / models_bundled=true，`license.dat` 666 B，Models 8）；首启 `--shot` exit 0（32.1 s），出图 1200×680 / 84,585 B | `smoke9_run.log`、`smoke9/shot_first_run.png` |
| 冻结包冒烟（TOTP） | 安装 exit 0（22.9 s，`install.json` 2026-12-20T06:36:59 / 5.2.2 / onefile）；`first_run.pass` 666 B 写入、`license.dat` 不存在；首启 `--shot` exit 0（13.5 s），出图 1200×680 / 84,042 B，首启后 `first_run.pass` 消失 | `smoke9_totp_run.log`、`smoke9_totp/shot_first_run.png` |
| 外部条件项 | 安装器 GUI 手工全流程、代码签名、CUDA/TensorRT/DML、Ollama 实网、干净虚拟机仍为待真机/外部条件项 | [发布说明.md](../../发布说明.md) §七、[手动验证清单.md](../testing/手动验证清单.md) §16–§18 |

---

## 7. 从当前版本到“打包落地”还差什么

分三类，详细命令与判据见 `docs/archive/发布落地操作手册_v5.2.1.md`。

### 7.1 必须先改的代码（阻断项）

| 项 | 最小改动点 | 完成判据 | 手册 |
|---|---|---|---|
| 卸载器路径白名单 | `installer/uninstaller.py:149-185` 增加 `install.json`/`APP_EXE` 校验、拒绝根目录/用户目录、`--purge` 需 `--yes` | 用临时目录构造 5 个恶意 `--target`，全部被拒绝且退出码非 0 | B1 |
| vcam 注册按归属删除 | `uninstaller.py:163` 改为“注册表 DLL 指向本目录才删” | 先装 OBS 再装/卸本程序，OBS 的 CLSID 仍在 | B2 |
| 模型哈希闭环 | `model_install.py` 下载后校验；`models.py` 写入 `versions.json`；`model_manager.verify_file` 读同一处 | 篡改 1 字节后启动即报“哈希不符”；`versions.json` 四个 `sha256` 非空 | B3 |
| 插件默认关闭 + 来源确认 | `engines/external.py` 增加 `enabled=false` 默认与路径限制；首次使用弹窗确认 | 手写一个 `plugins.json` 指向 `calc.exe`，默认不执行且提示确认 | B4 |
| vcam DLL 校验 | `paths.ensure_vendor_assets()` 复制后校验 SHA256 | 替换 DLL 后启动报错并拒绝注册 | B5 |
| 临时脚本 | `app_installer._shortcut()` 改独占临时文件或 `IShellLink` | 预置同名文件后安装不执行攻击者内容 | B6 |
| 商用门禁或文案 | `models.model_block_reason()` 实现，或删 UI 文案 | UI 不再出现未兑现文案 | B7 |
| 测试基线 | 修 6.2 表里的测试问题 | 8 项 FAIL 全部转为 PASS 或有据豁免 | B8 |

### 7.2 必须补齐的物料

| 物料 | 现状 | 要求 |
|---|---|---|
| 模型哈希 | `versions.json` 全空 | 构建机计算并写入，随包分发；同时在文档公布 |
| 许可与合规 | 无 | GPL-2.0 组件声明（vcam DLL）、模型“非商用/研究用途”声明、第三方清单 |
| EULA / 隐私说明 | 无独立文件 | 明确数据不出本机（除用户配置的云端接口）、授权性质、卸载会删除哪些数据 |
| 代码签名证书 | 无 | OV/EV 证书任选；EV 可减少 SmartScreen 摩擦 |
| 版本号 | 4 处已同步到 5.2.2 | 本轮已 bump 到 5.2.2 并四处同步 |
| 图标 | `yl.jpg` → `yl.ico` 自动生成 | 构建日志确认 `[1/4] 生成图标` 成功 |
| 发布说明 | 无 | 变更点、已知问题、校验方法、回滚方式 |

### 7.3 必须执行的验证（顺序不可乱）

```
源码回归 → 构建 → W3 产物校验 → 冻结包 --shot → 安装 CLI → 安装 GUI →
干净机首启 → 功能抽查 → 卸载（普通/--purge/恶意 target）→ 回滚演练
```

判据：任一步 FAIL 即停，回到对应阶段修，不允许“带病继续构建”。

---

## 8. 与“最终要求”的差距对照

| 最终要求 | 现状 | 判定 |
|---|---|:--:|
| GUI 统一管理项目 / 场景 / 素材 / 任务 / 预览 / 结果 | 六入口 + 三区工作台；任务台账、诊断、返工入口齐全 | ✅ |
| 项目与场景数据隔离 | 目录 + id 隔离，原子写 + `.bak` 回退 | ✅ |
| 素材分析（时长 / 帧率 / 人脸 / 角度 / 清晰度 / 遮挡 / 运动） | 抽样 6 帧 + 事件补帧（≤12）；遮挡/模糊为启发式，非逐帧全量 | 🟠 |
| AI 调度中心（理解 → 结构化任务 → 建议 → 解释 → 报告 → 失败分析） | 规划、策略校验、诊断、报告、失败重规划（≤2 轮） | 🟡 |
| 专业引擎插件化、统一接口、可替换 | 8 个内置插件（检测 / 特征 / 合成 / 修复 / 融合 / 背景替换 / 追踪 / 质评）+ 外部插件协议；外部插件无签名/确认 | 🟡 |
| 把 6 个开源仓库“内嵌进程序” | 等价 ONNX 管线；FaceFusion(AGPL)/CodeFormer/RestoreFormer/ReActor 未内嵌 | ⬜ |
| 视频流水线（读取 → 预处理 → 检测 → 追踪 → 匹配 → 合成 → 融合修复 → 重建 → 检查 → 归档） | 阶段固定、台账完整、微片续跑、按人物匹配、音轨合并、成片自检 | ✅ |
| 质量评估（一致性 / 清晰度 / 边缘 / 光照 / 表情 / 时序 / 遮挡） | 身份、清晰、边缘、时序为实测指标；表情/遮挡为代理指标 | 🟡 |
| 不合格按步骤返工，有次数与阈值上限 | 图片三步定向；视频微片级定向，两轮无提升即停 | ✅ |
| 数据 / 模型 / 环境管理（显存、队列、日志、清理、断点） | 内存/磁盘预检 + 显存探针 + 单任务 + ETA + 清理 + 续跑 | 🟠 |
| AI 不得直接控制电脑、无命令执行权限 | AI 层无命令入口且策略拦截；但外部插件是旁路 | ✅（需 B4 收紧） |
| 不依赖 OBS，自主虚拟摄像头 | 共享内存 + HKCU 注册，仅 64 位 | ✅ |
| 商用许可门禁 | `model_block_reason` 恒空，UI 仍宣称“商用禁用” | 🔴 |

---

## 9. 分阶段路线（含 DoD）

| 阶段 | 目标 | 包含 | 完成判据（DoD） | 工作量 |
|---|---|---|---|:--:|
| **R1 阻断修复** | 去掉“会造成数据损坏/代码执行”的路径 | P0-1 卸载器白名单、B2 vcam 归属删除、P1-3 插件默认关闭+确认、P1-5 DLL 校验、P1-6 临时文件 | 5 个恶意 `--target` 全被拒；伪造 `plugins.json` 不执行；替换 DLL 被拒；预置临时文件无效 | M |
| **R2 供应链与声明** | 让“交付物完整性”可证，让“对外承诺”不越界 | P1-4 哈希闭环 + `versions.json` 写入、P2-10 商用门禁或删文案、P0-2 授权定位文案、GPL/EULA/隐私/第三方清单 | 篡改 1 字节即报错；UI 无未兑现文案；合规物料齐备 | M |
| **R3 测试基线** | 让“全绿”重新可信 | B8：修 6.2 表 7 类问题；统一退出码；夹具自建；结果归档到 `Cache/verify/<日期>/` | 核心 12 个脚本连续 3 次全 PASS；无顺序依赖 | S |
| **R4 构建与签名** | 产出可分发安装包 | 版本号四处同步 → 构建 → W3 5/5 → 冻结包 `--shot` → 签名 → 校验签名 | `dist/` 有包且 SHA256 与 `SHA256.txt` 一致；W3 全 PASS；签名 Valid | M |
| **R5 真机验收与发布** | 证明“在别人的机器上也能用” | 干净 VM/物理机安装、首启、功能抽查、卸载（含恶意参数）、回滚演练、发布说明与分发 | §6.5 表内必测项全通过；Go/No-Go 表全勾 | M |

依赖关系：R3 与 R1 可并行；**R4 必须在 R1/R2/R3 全部完成之后**（否则包是旧的或带病）；R5 依赖 R4 产物。

---

## 10. 复验命令（三组，建议按序执行）

```powershell
# 0) 环境与静态
& .venv\Scripts\python.exe -m tools.env_check
& .venv\Scripts\python.exe -m compileall -q app installer tools packaging
& .venv\Scripts\python.exe -X utf8 -u Cache\verify\audit_scan.py
& .venv\Scripts\python.exe Cache\verify\check_report_refs.py

# 1) 功能（核心 12 项，逐条看退出码与末行“结果：N/M 通过”）
& .venv\Scripts\python.exe -m tools.selftest_policy
& .venv\Scripts\python.exe -m tools.selftest_queue
& .venv\Scripts\python.exe -m tools.selftest_serial_queue
& .venv\Scripts\python.exe -m tools.selftest_cancel
& .venv\Scripts\python.exe -m tools.selftest_vram
& .venv\Scripts\python.exe -m tools.selftest_opt
& .venv\Scripts\python.exe -m tools.selftest_perf_p0
& .venv\Scripts\python.exe -m tools.selftest_report
& .venv\Scripts\python.exe -m tools.selftest_resume
& .venv\Scripts\python.exe -m tools.selftest_micro
& .venv\Scripts\python.exe -m tools.selftest_ui_new
& .venv\Scripts\python.exe -m tools.selftest_layout_fit

# 2) 回归与打包
& .venv\Scripts\python.exe -m tools.run_m1_regression
& .venv\Scripts\python.exe packaging\build_release.py
& .venv\Scripts\python.exe tools\verification\_verify_w3_release.py
```

注意：

- **退出码不统一**：`selftest_policy` 等脚本只打印不返回非零，必须看末行；`run_m1_regression`、`_verify_w3_release` 会正确返回 1。发布判定建议“退出码 + 末行”双条件。
- `tools/verification/` **不是 Python 包**（无 `__init__.py`），必须按路径执行，不能用 `-m tools.verification.xxx`。
- `_verify_w3_release.py` **依赖 PyInstaller**（用它读 onefile 归档）。当前 `.venv` 未装构建依赖时实测报 `ModuleNotFoundError: No module named 'PyInstaller'`，5 项全 FAIL、exit 1 —— 先执行 `pip install -r packaging\requirements-build.txt`。
- `dist/` 不存在时直接跑 W3 会得到 5 项 FAIL（`FileNotFoundError`），这是预期，不是脚本缺陷。
- `selftest_micro` / `selftest_rework` / `selftest_retry_auto` 有夹具顺序依赖，先跑 `selftest_resume`。
- 打包脚本会**清空** `build/`、`build_payload/`、`dist/`，执行前确认没有未备份产物。

---

## 11. 文档索引与维护规则

| 文档 | 作用 | 何时更新 |
|---|---|---|
| `docs/进度与差距评估.md`（本文件） | 当前状态、差距、路线的唯一入口 | 每个阶段完成后更新 §1 / §6 / §9 |
| `docs/archive/源码级审计报告_v5.2.1.md` | 证据源（代码位置、风险详情、调用链） | 代码大改后重跑 `audit_scan.py` 并修订 |
| `docs/archive/发布落地操作手册_v5.2.1.md` | 从代码到发布的可执行步骤 | 流程变化时更新；每次发布按它执行 |
| `docs/打包与发布.md` | 构建产物与验证记录（历史包体、SHA256） | 每次构建成功后回填 §六 |
| `docs/手动验证清单.md` | 真机人工用例（§13.1 / §15） | 新增功能或新平台时补 |
| `docs/里程碑记录.md` | 历史版本流水 | 每次发版追加一节 |
| `docs/archive/*` | 历史留档（含旧版本进度文件） | 只增不改 |

维护规则：

1. **不写没有证据的“已完成”**：要么有命令与输出，要么标 `待复验`。
2. **区分“代码存在”和“行为生效”**：接口在但没接线，一律记 🟠，不许记 ✅。
3. **发布前必须重跑**：任何包体/哈希/安装结论不跨版本复用；`dist/` 被清理后旧结论自动失效。

---

*本文件于 2026-12-17 按源码级审计结果重构；上一版（M13–M37 逐项流水）全文见 `docs/archive/进度与差距评估_历史版_v5.2.0及以前.md`。执行步骤见 `docs/archive/发布落地操作手册_v5.2.1.md`，证据细节见 `docs/archive/源码级审计报告_v5.2.1.md`。*

### 6.9 2026-12-20 v6.0.0 需求落地与首次构建（M46）

| 项 | 结果 | 证据 |
|---|---|---|
| 需求基线 | `docs/v6/v6.0.0_final_state.md`（§12 实现与验证状态） | 同文件 |
| 实现 | AI 自动合成 5 窗口；AR 自动合成 3 窗口；Ollama → llama.cpp + Qwen3-VL-2B；作图 AI 6 选项；设置页/模型中心调整；版本 6.0.0 | 代码 + `_verify_v600.py` |
| 静态编译 | `compileall` exit 0 | `Cache/v6/` 日志 |
| v6 验收自检 | 全部 PASS | `tools/verification/_verify_v600.py` |
| UI 控件自测 | 70/70 | `Cache/v6/selftest_ui_new.log` |
| 预设自测 | 15/15 | `Cache/v6/selftest_ai_presets.log` |
| AI 页端到端 | 19/19（pass，0.886） | `Cache/v6/ai_page.out` |
| AI 工作台 | 15/16（1 项内存准入；独立探针通过） | `Cache/v6/wb2.log`、`Cache/v6/probe_person.log` |
| AR 自动合成 | 8/8（5/5 人脸 + 默认优化增强） | `Cache/v6/ar_auto.log` |
| 构建 | 1,191,312,107 B / SHA256 `689653423629e3127a36feb55aae97a0cadfdc97fbe28670221f719e2979910b` / 2026-12-20 12:38:06 | `dist/SHA256.txt`、`Cache/v6/build_v600.log` |

**仍未验证（外部条件）**：API 类型作图 AI 实网（无生产密钥）、`llama-cpp-python` 已就绪路径（本机未安装）、
本地 YL 模型扩散推理（需外部运行时）、CUDA/TensorRT/DML、干净虚拟机与真机安装器 GUI 全流程。

### 6.10 2026-12-20 v6.0.1 实测反馈修复（M47）

| 项 | 结果 | 证据 |
|---|---|---|
| 问题 1 AR 确认按钮 | 选素材只自动识别、不自动合成；「确认合成」按钮状态机 | `_verify_v601` / `_verify_ar_manual` 11/11 |
| 问题 2 720×1080 画布 | 所有预览控件本身 2:3（120×180 / 自适应） | `_verify_v601` 比例断言 + 截图 |
| 问题 3 API 真实验证 | 官方端点/鉴权 + 多探针 + 后台线程 + 失败不保存 | `selftest_api_activation` 24/24 |
| 问题 4 布局 | AI 三栏 + 窄屏并入 + 卡片标题上下排 + 边距收紧 | `_verify_v600` 80/80、`selftest_ui_new` 71/71 |
| 构建 | 1,191,340,929 B / `05b96ebde973db34c1aadf3caab403b8feca2ff1d608b0e77365aabeed858449` / 2026-12-20 15:12:01 | `dist/SHA256.txt`、`Cache/v601/build_v601.log` |

**仍未验证**：三家 API 的真实密钥实网（本机无生产密钥）、`llama-cpp-python` 就绪路径、本地生成模型推理、GPU 后端、干净机安装。

### 6.11 2026-12-20 v6.1.0 质量增强与智能调度（M48）

| 项 | 结果 | 证据 |
|---|---|---|
| 需求基线 | `archive/v6.1_project_update_optimization_plan.md`；落地记录 `docs/v6/v6.1_optimization_record.md` | 同文件 |
| 新增模块 | `landmarker / face_parsing / illumination_match / quality_assessment / scheduler / upscaler / sam2_segmenter` | `app/core/` |
| 接入点 | `swap.py`（解析遮罩 + LAB 光照 + 姿态 + 修复强度修复）、`registry.py`（多维质量报告 + 多脸边缘诊断 + SAM 2 背景分割）、`assistant.py`（`smart_schedule` / `upscale` / `quality_report` 阶段与报告）、`ledger.py`（模块/回退/质量变化）、`faces.py` + `realtime.py` + `camera_page.py`（跟踪状态机与实时质量预览）、设置页 4 个新开关 | 代码 + 报告产物 |
| 专项自检 | `tools/selftest_v61.py` **17/17** | `Cache/_run_selftest_v61_final2.log` |
| 回归 | `selftest_perf_p0`、`selftest_degradation` 12/12、`selftest_quality` 5/5、`selftest_realtime_tracking` 12/12、`selftest_gfpgan_gate`、`selftest_identity`、`selftest_occlusion_gate`、`selftest_swap`、`selftest_pipeline`、`selftest_ui_new`、`selftest_policy`、`_verify_v601` 28/28 全部通过 | 各命令退出码 0 |
| 版本 | `APP_VERSION=6.1.0`；`packaging/version_*.txt` → `(6, 1, 0, 0)` | `app/core/paths.py` |
| 构建 | 1,191,436,718 B（1136.2 MB）/ SHA256 `0fd328092b4eaa8a6d35d7e0319c5580b65952ab3d1b25e5d3dcdcb9c0c73781` / 2026-12-20 17:49:34；W3 5/5；冻结主程序 `--shot` exit 0 | `dist/SHA256.txt`、`Cache/v61/build_v61.log` |

**仍未验证（外部条件）**：MediaPipe / BiSeNet / SAM 2 / Real-ESRGAN / CodeFormer 权重实机推理（模型未随包，本机仅验证降级路径）、GPU 后端、干净虚拟机安装器 GUI 全流程、代码签名、真实物理摄像头实时验收。

### 6.12 2026-12-20 v6.2.1 优化收尾、干净重打包与文档同步（M49）

| 项 | 结果 | 证据 |
|---|---|---|
| 默认值与迁移 | `restore_auto_select=True`、`identity_fallback_enabled=True`、`ort_intra_op_threads` 物理核（上限 6）；旧配置一次性迁移并写入 `settings_schema=621` | `app/core/settings.py`、`tools/selftest_v621.py` |
| 调度与实时 | ΔE 分段（<2 / 2–6 / 6–20 / ≥20）与全局强度上限；实时按眼镜/遮挡/发际线条件触发解析；视频接入 `smart_schedule` 与 `sched_args` | `app/core/scheduler.py`、`realtime.py`、`app/ai/assistant.py` |
| 修复模型覆盖 | `ModelManager.run(..., version=)` 与 `SwapEngine.set_restore_version()` 按任务切换 CodeFormer/GFPGAN，不改变全局 active | `app/core/model_manager.py`、`swap.py` |
| 资源与 UI | 任务间低内存自动 `release_sessions()`；设置页补齐自动修复/实时解析/自动超分/多块并行/实时像素增强等控件；状态栏同步实时预览文本 | `app/core/job_scheduler.py`、`app/ui/pages_extra.py`、`main_window.py` |
| 版本与构建门禁 | `APP_VERSION=6.2.1`；三个版本资源 6.2.1.0；`packaging/build_release.py::verify_versions()` 构建前校验 | `app/core/paths.py`、`packaging/build_release.py` |
| 干净打包 | 安装包 **1,190,857,071 B（1135.7 MB）** / SHA256 `33a5dc1316d179ad2ef6c5e606b7023606d12864f8d156cbe8486f23d1d2fd6c` / 2026-12-20 23:25:53（v6.2.1 补丁重打包）；主程序归档 313 项（只带 `assets/demo/`）、安装器 969 项、payload/Models 8 文件；前一次构建（21:42:50，`15d1b8ba…`）备份于 `C:\HCSP_dist_backup_20261220_2143\` | `dist/SHA256.txt`、`tools/verification/_verify_w3_release.py` 5/5 |
| AR 左栏画布补丁 | `CanvasBox(fill=True)` + `FrameCanvas.set_stage_fill()`；AR 两个选择窗口画布与窗口同宽（1440×900 下 314×237），6 档窗口左栏无滚动；主舞台/AI/摄像头页不变 | `app/ui/media_view.py`、`app/ui/ar_page.py`、[界面布局优化.md](../architecture/界面布局优化.md) §十四 |
| 验证 | `compileall` exit 0；`selftest_v621` 16/16；`selftest_v61` 17/17；`selftest_ui_new` 71/71；`selftest_layout_fit` 181/181；`selftest_no_scroll` 142/142；`selftest_degradation` 12/12；`selftest_realtime_tracking` 12/12；`selftest_gfpgan_gate` 4/4；`selftest_identity` 7/7；`_verify_v600` 80/80；`selftest_realtime` 换脸链路正常（未装内置虚拟摄像头，驱动项 exit 2）；冻结主程序 `--shot` exit 0（80,442 B） | 各命令退出码 0（`selftest_realtime` 见说明） |

### 6.13 2026-12-20 v6.2.2 版本升级、AR 左栏画布一致化与干净重打包（M50）

| 项 | 结果 | 证据 |
|---|---|---|
| 版本升级 | `APP_VERSION="6.2.2"`；`packaging/version_app.txt` / `version_installer.txt` / `version_uninstaller.txt` 均为 `(6, 2, 2, 0)` / `'6.2.2.0'`；`verify_versions()` 与 `--preflight-only` 通过 | `app/core/paths.py`、`packaging/version_*.txt`、`packaging/build_release.py` |
| 版本用例 | `tools/selftest_v621.py` 版本断言改为动态比对 `APP_VERSION` 与三个版本资源（输出 `APP_VERSION=6.2.2 · 文件版本 6.2.2.0`），后续 bump 不再需要改测试 | `tools/selftest_v621.py` |
| AR 左栏画布一致化 | `CanvasBox(fill=True)` + `FrameCanvas.set_stage_fill()`；AR 两个选择窗口画布与窗口内容区同宽（1440×900 / comfort：96×144 → **314×237**），6 档窗口左栏纵向滚动为 0；主舞台 / AI / 摄像头页 2:3 画框不变 | `app/ui/media_view.py`、`app/ui/ar_page.py`、[界面布局优化.md](../architecture/界面布局优化.md) §十四 |
| 随包文档 | `app/resources/功能说明书.html` 版本 fact 改为 v6.2.2、新增 `<h3>v6.2.2 界面微调（2026-12-20）</h3>`、页脚 v6.2.2 | `app/resources/功能说明书.html` |
| 干净打包 | 安装包 **1,190,859,254 B（1135.7 MB）** / SHA256 `a5ddb4d0d329bafdc872075c7cfdfa0c2a14d9bc5b7d232d1310b44873563f9c` / 2026-12-20 23:49:20；主程序 167,486,488 B、卸载器 10,922,047 B（均 6.2.2.0）；主程序归档 313 项、安装器归档 969 项、`payload/Models` 8 文件 | `dist/SHA256.txt`、`tools/verification/_verify_w3_release.py` 5/5 |
| 冻结主程序冒烟 | 从安装器归档提取 `payload/夜灵 AI Face Studio.exe`，`HCSP_ALLOW_UNLICENSED_SHOT=1 --shot` exit 0（11.4 s），出图 800×736、15,890 B | `Cache/v622_frozen_shot.png`（校验后清理） |
| 验证 | `compileall` exit 0；`selftest_v621` **16/16**；`selftest_v61` 17/17；`selftest_ui_new` 71/71；`selftest_layout_fit` 181/181；`selftest_no_scroll` 142/142；`_verify_w3_release` 5/5；`_verify_v600` **79/80**（唯一 FAIL `ai 不横向裁切（1120×720）hscroll=43~60`：AI 左栏 `QTabWidget` 最小宽 323px，1120 宽下左栏可用宽 263~272px；v6.2.0 布局的既有离屏时序项，与 v6.2.2 改动无关，复跑 43/60/43，详见 [v6/v6.2.2_optimization_record.md](../archive/v6/v6.2.2_optimization_record.md) §6.1） | 各命令退出码 0（`_verify_v600` exit 1 仅因上述 1 项） |
| 文档同步 | 全部现用文档统一到 v6.2.2 / 6.2.2.0 与新包哈希；新增 `docs/v6/v6.2.2_optimization_record.md`、`里程碑记录.md` M50、`手动验证清单.md` §21、`前后端接口文档.md` §七点七；v6.2.1 历史章节保留原数字 | 仓库文档 |
| 清理 | 构建与校验后清理 `build/`、`build_payload/`、`Cache/`、`Logs/`、`Settings/*.bak`、`__pycache__/` | 工作区状态 |

**仍未验证（外部条件）**：MediaPipe / BiSeNet / SAM 2 / Real-ESRGAN / CodeFormer 权重实机推理（模型未随包，本机仅验证降级路径）、GPU 后端、干净虚拟机安装器 GUI 全流程、代码签名、真实物理摄像头实时验收。

### 6.14 2026-12-21 v6.2.3：YL4API（Alibaba MaaS）与作图 AI 激活修复、干净重打包（M51）

| 项 | 结果 | 证据 |
|---|---|---|
| 根因 | `API_TYPES` 只有 YL1(vidu)/YL2(gemini)/YL3(gpt)，没有 Alibaba MaaS 类型：Alibaba 密钥点任一「激活」都会 401/403 → `invalid_key`，且旧 `hint` 未点明“密钥与接口类型不匹配”；另有 `ok=True` 但保存被拒时仍显示“验证通过”的误读 | `app/core/image_ai.py`、`app/ui/api_activation.py`、[v6/v6.2.3_optimization_record.md](../archive/v6/v6.2.3_optimization_record.md) §一 |
| 新增接口类型 | `YL4API`（provider=`alibaba`、base=`https://maas-api.antdigital.com/v1`、model=`qwen-image`、`key_setting=image_ai_y4_api_key`、bearer、probe `/models`，404/405 回退 `/chat/completions`）；`OPENAI_COMPATIBLE_PROVIDERS=("gpt","alibaba")`；`KEY_MATCH_HINT`（4 类型对照） | `app/core/image_ai.py`、`tools/selftest_v623.py` |
| 配置与迁移 | `DEFAULTS` 增 `image_ai_y4_api_key` 与 4 个字典的 `YL4API` 条目；`migrate_api_type_defaults()` 只补 YL4API、幂等、不覆盖用户值；`settings_schema` 仍为 621 | `app/core/settings.py`、`tools/selftest_v623.py` |
| 界面 | AI 页 API 按钮 3 → 4 个并改 2×2 网格（高 24、垂直间距 2），就绪状态标签入网格第 3 列；卡片最小宽 144px、高 214 → 196px；模型中心 4 行 + 密钥匹配常驻提示 | `app/ui/ai_page.py`、`app/ui/model_center.py`、[界面布局优化.md](../architecture/界面布局优化.md) §十五 |
| 干净打包 | 安装包 **1,190,861,984 B（1135.7 MB）** / SHA256 `a9143299e3d727f4fdf34a873e959d872d08a43a229156204e995252819d47f0` / 2026-12-21 01:28:39；主程序 167,489,365 B、卸载器 10,922,178 B（均 6.2.3.0）；主程序归档 313 项、安装器归档 969 项、`payload/Models` 8 文件 | `dist/SHA256.txt`、`tools/verification/_verify_w3_release.py` 5/5 |
| 冻结主程序冒烟 | 从安装器归档提取 `payload/夜灵 AI Face Studio.exe`，隔离 `HCSP_HOME` 下 `HCSP_ALLOW_UNLICENSED_SHOT=1 --shot` exit 0（38.7 s），出图 1152×626、83,420 B | `Cache/v623/`（校验后清理） |
| 验证 | `compileall` exit 0；`selftest_v623` **24/24**；`selftest_api_activation` **31/31**；`selftest_ui_new` 71/71；`selftest_layout_fit` 181/181；`selftest_no_scroll` 142/142；`selftest_v621` 16/16；`selftest_v61` 17/17；`verify_bundled_assets` 29/29；`_verify_v600` **79/80**（唯一 FAIL 为既有离屏时序项）；`_verify_v601` 24/29（既有断言漂移）；`selftest_ai_page` 18/19（流水线质量结论 `retry`） | 各命令退出码 0（`_verify_v600` / `_verify_v601` exit 1 仅因上述既有项） |
| 文档同步 | 全部现用文档统一到 v6.2.3 / 6.2.3.0 与新包哈希；新增 `docs/v6/v6.2.3_optimization_record.md`、`里程碑记录.md` M51、`手动验证清单.md` §22、`前后端接口文档.md` §七点八、`界面布局优化.md` §十五；v6.2.2 及更早历史章节保留原数字 | 仓库文档 |
| 清理 | 构建前清理 `Cache/`、`Logs/`、`Outputs/`、`Backups/`、`Settings/*.bak`、`Models/versions.json.bak`、`__pycache__/`（约 6.3 MB），旧 v6.2.2 包备份至 `C:\HCSP_dist_backup_20261221_v622\`；校验后再清理 `build/`、`build_payload/`、`Cache/`、`Logs/`、`Outputs/`、`Backups/`、`__pycache__/`，仅保留 `dist/` | 工作区状态 |

**仍未验证（外部条件）**：真实 `https://maas-api.antdigital.com/v1` 联调（需用户侧网络与真实密钥；本轮以本地 mock 网关验证 401/200 与 `/models` 404 回退）、MediaPipe / BiSeNet / SAM 2 / Real-ESRGAN / CodeFormer 权重实机推理（模型未随包，本机仅验证降级路径）、GPU 后端、干净虚拟机安装器 GUI 全流程、代码签名、真实物理摄像头实时验收。

| 清理与归档 | 清理 `Cache/`、`Logs/`、`build/`、`build_payload/`、`__pycache__/`、`Settings/*.bak`、`task_state.json`；旧 v5.2.1 报告与 v6.1 方案移入 `docs/archive/`；本次重建前再次清空 `Cache/`、`Logs/`、`build*/`、`__pycache__` | 工作区状态 |

---

### 6.15 2026-12-21 v6.2.5：界面/交互升级、拖拽上传与 Before/After 滑动对比、干净重打包（M52）

| 项 | 证据 |
| --- | --- |
| 范围 | 补齐 P1/P2：SVG 单色导航图标（`app/resources/icons/*.svg` + `theme.nav_icon()`）、授权窗一键粘贴/4 位自动分节/30 秒进度条、安装器双栏向导与文案去 Ollama、设置页 5 页签、成果缩略图+明细双视图、**AI/AR 拖拽上传**（`common.DropCard` + `FrameCanvas` 落点提示）、**Before/After 滑动对比**（`BeforeAfterCanvas`；AI 舞台第 5 页签「滑动对比」、AR 图片/视频首帧）；版本号 6.2.5 / 6.2.5.0 |
| 规格 | `app.spec` / `app_onedir.spec` 增 `PySide6.QtSvg` hiddenimport；`build_release.py` 预检新增 `icons/overview.svg`；`verify_bundled_assets` **43/43**；`_verify_w3_release` 主程序归档新增 6 个 SVG 与 QtSvg 检查 |
| 新增自测 | `tools/selftest_v625.py` **40/40**（版本/说明书、SVG 与 `nav_icon`、安装器双栏与文案、授权窗粘贴/分节/进度条、设置页 5 页签、AI/AR 拖入（含非法扩展名拒绝与高亮复位）、AI/AR 滑动对比（拖动比例与绘制）） |
| 回归 | `compileall` exit 0；`selftest_ui_new` 72/72；`selftest_no_scroll` 142/142；`selftest_layout_fit` 181/181；`selftest_ui_layout_v2` 57/57；`_verify_v600` **80/80**（v6.2.0 遗留 `ai 不横向裁切（1120×720）` 已随引擎胶囊可收缩修复）；`_verify_v601` 24/29（既有漂移）；`selftest_v623` 24/24；`selftest_v621` 16/16；`selftest_v61` 17/17；`selftest_api_activation` 31/31；`selftest_cancel` 10/10；`selftest_serial_queue` 通过；`selftest_degradation` 12/12；`selftest_realtime_tracking` 12/12；`selftest_gfpgan_gate` 4/4；`selftest_identity` 7/7；`selftest_ai_page` **19/19**；`_verify_ar_manual` **11/11**；`_verify_ai_workbench` **16/16**（空载复跑） |
| 构建 | `packaging/build_release.py`（onefile，05:53:19 → 06:01:57，约 8m38s）：`dist/夜灵 AI Face Studio 安装程序.exe` **1,190,952,553 B（1135.8 MB）**，SHA256 `b716da7aa267191e9346993bd044c15c417af20f9179d108f5fc59b0806556f9`（`dist/SHA256.txt` 一致）；主程序 167,574,535 B / 卸载器 10,922,130 B（均 6.2.5.0） |
| W3 / 冒烟 | `_verify_w3_release` **5/5 PASS**（6.2.5.0 / 主程序归档 321 项含 `Qt6Svg` 与 6 个导航 SVG / 安装器 969 项 / payload/Models 8 文件；无 ollama/.gguf/blobs）；冻结主程序 `--shot` exit 0（12.1 s、800×736、19,463 B） |
| 前置清理 | `Cache/`（40 项 2,468,855 B）、`Outputs/`（87 项 11,708,841 B）、`Backups/`（45 项 312,264 B）、`Settings/app.json.bak`、256 个 `__pycache__`；旧 v6.2.3 包（02:47:54，1,190,864,906 B / `9a265a05…`）备份到 `C:\HCSP_dist_backup_20261221_v623\` |
| 文档同步 | 全部现用文档统一到 v6.2.5 / 6.2.5.0 与新包哈希；新增 `docs/v6/v6.2.5_optimization_record.md`、`里程碑记录.md` M52、`发布说明.md` v6.2.5 段、`打包与发布.md` §六（当前）/§十二、`手动验证清单.md` §23、`前后端接口文档.md` §七点九、`README.md`、本文档 §6.15；`app/resources/功能说明书.html` 已是 v6.2.5 |
| 清理 | 构建后清理 `build/`、`build_payload/`、`Cache/`、`Logs/`、`__pycache__/`，仅保留 `dist/` 交付物 |

**仍未验证（外部条件）**：安装器 GUI 真机全流程、干净虚拟机安装、代码签名、法务审批、真实 Alibaba MaaS 联调、GPU 后端；本机 8 GB 内存同开 IDE 时可用 <1 GB，真实流水线套件需空载运行（未改调度/质量阈值）。
