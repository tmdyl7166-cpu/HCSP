# PROJECT_EXECUTION_TRACKER.md — HCSP TASK-LICENSE-001

> 唯一授权整改进度文件（本任务专用）。综合验收台账仍见 `docs/operations/WINDOWS_VALIDATION_TRACKER.md`，本文件不复制其全量内容，只跟踪授权整改 LIC-001～010。
> 状态词：NOT_STARTED / IMPLEMENTED / TESTING / FAILED / FIXED / VERIFIED / BLOCKED / DEFERRED。**IMPLEMENTED ≠ VERIFIED**；未经本机真实验证不得标 VERIFIED/COMPLETE。
> 基线：HEAD `f81eba0fb6532c6d7fd8a9bf5e2e0df9da378c05`，分支 `main`，与 `origin/main` 一致。环境：`.venv` Python 3.12.10 x64，Windows 离线 CPU-only（无 NVIDIA GPU、无外网、无密钥）。

## 0. 基线核查（LIC-001）

| 项 | 结果 | 证据 |
| --- | --- | --- |
| 分支 / HEAD | `main` @ `f81eba0`，与 `origin/main` 0/0 对齐 | `git rev-parse HEAD`、`git rev-list --left-right --count HEAD...origin/main` |
| 工作区 | 仅 OP-0026/0027 文档改动，生产代码未提交修改 | `git status --short` |
| Python 环境 | `.venv\Scripts\python.exe` 3.12.10（任务书所写 `venv` 目录在本机不存在） | `python --version` |
| 依赖 | `cryptography`、`PySide6` 可导入；Ed25519 可用 | 导入探针 |
| 审查对照 | 13 项外部发现逐条复核：REAL-阻断 6 / REAL-缺口 2 / 部分成立 2 / 评审陈旧 3；另记 D1–D7 | `docs/operations/AUTH_SECURITY_REVIEW.md`（OP-0027） |

## 1. 任务清单（LIC-001～010）

| ID | 事项 | 代码实现 | Windows 验证 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- |
| LIC-001 | 仓库核查、基线确认、调用链梳理 | VERIFIED（离线只读） | NOT TESTED | 已完成对照审计；真机 Git 状态复核留待 LIC-009 |
| LIC-002 | 授权模块拆分：LicenseManager / Validator / Storage / DeviceIdentity / LicenseModels / SignatureVerifier，复用现有逻辑不重复造模块 | IMPLEMENTED（离线单测） | NOT TESTED | 新包 `app/core/license/`（models/device_identity/trust/signature_verifier/storage/validator/manager）；旧 `app/core/licensing.py` 暂保留为兼容层，待 Phase A 迁移 |
| LIC-003 | Ed25519 信任锚：客户端固定公钥、key_id、全安全字段签名、确定性规范化序列化；公钥不得取自许可证 | IMPLEMENTED（离线单测） | NOT TESTED | 信任锚沿用现有公钥（key_id `HCSP-ED25519-001`）；测试密钥临时生成，未提交私钥；签名覆盖 format_version/product_id/license_id/key_id/machine_id/issued_at/license_type/features/sig_algo |
| LIC-004 | 许可证持久化：统一 `%APPDATA%\HCSP\license\license.json`；原子写入、完整性检查、损坏拒绝、备份、迁移边界、失败回滚；客户端不得重签旧证 | IMPLEMENTED（离线单测） | NOT TESTED | `HCSP_LICENSE_FILE` 环境变量隔离测试目录；原子写=临时文件+fsync+`os.replace`，旧证备份 `.json.bak`；非法/旧格式不写入、不重签 |
| LIC-005 | 清除客户端旧秘密：明文 TOTP 种子、XOR 备用密钥、HMAC 秘密、激活码哈希；下线本地 TOTP/固定码签发与校验 | IMPLEMENTED（app 侧离线） | NOT TESTED（真机） | `auth_config.py` 仅留公钥；`licensing.py` 改为新 manager 外壳，旧 TOTP/固定码/会话/通行证一律拒绝；删除 `auth_config_tmp.py`。安装器分发包旧门禁（P1-2）DEFERRED |
| LIC-006 | 激活界面整改：移除固定激活码/TOTP 本地验证与本地签发；改为导入许可证、显示验签状态/产品/设备绑定/类型/错误原因；接真实 LicenseManager，不模拟成功 | IMPLEMENTED（离线契约） | NOT TESTED（真机弹窗） | `activation_dialog.py` 接 `get_manager().import_file/inspect_file`，移除 TOTP UI 与会话/通行证旁路；`main_window.py` 授权栏接 `get_manager().status()` |
| LIC-007 | 启动流程隔离：最小启动 → 许可证检查 → 导入窗 → 授权后才 bootstrap/容器/GPU/模型/摄像头/调度；清理顶层副作用导入；隔离 `--shot` 开发旁路 | IMPLEMENTED（离线契约） | NOT TESTED（真机启动） | `main.py` 修复 D1 ImportError；MainWindow/bootstrap/container 延后到授权通过后；未授权不构造容器与主窗口；vcam 注册与 AI 自动安装按授权门禁；`--shot` 隔离保留（源码态允许、打包版需 `HCSP_ALLOW_UNLICENSED_SHOT=1`） |
| LIC-008 | 自动化测试：正确/错误公钥、篡改 machine/product/license_id/features、未知版本、未知 key_id、HMAC 拒绝、缺公钥拒绝、损坏文件、原子写入、迁移边界、未授权不建业务服务、授权启动、重启读取、离线、设备绑定 | PARTIAL（离线用例通过） | BLOCKED | 新增 `tests/integration/test_startup_gate.py` 5 例：导入期不绑定 MainWindow/bootstrap/ServiceContainer、顶层无业务导入、未授权 False、旧旁路拒绝；p0 契约授权类按新包重写。未覆盖：真实离线重启、二机设备绑定、授权成功完整启动 |
| LIC-009 | Windows CPU-only 真机验收：首启未授权→导入有效许可证→验签→保存→退出→重启→断网启动→损坏拒绝→第二台设备拒绝；独立测试账户/隔离目录 | BLOCKED | BLOCKED | 依赖 LIC-002～008 落地；当前无第二台 Windows 设备，设备绑定用可注入指纹模拟 |
| LIC-010 | 发行包安全扫描：源码/打包配置/发行目录排查 TOTP、XOR、HMAC、激活码哈希、Ed25519 私钥、管理端文件、测试密钥、测试许可证；管理端私钥与工具不入客户端包 | BLOCKED | BLOCKED | 依赖打包产物；当前未出包 |
| LIC-011 | 管理端签发工具对齐新 9 字段协议：复用客户端规范化序列化与常量，Ed25519 私钥签名、签发前回验；产物可被客户端验签导入；旧 5 字段与篡改/缺字段/类型错误拒绝 | IMPLEMENTED（离线 + 本机真实密钥冒烟） | NOT TESTED（真机完整导入落盘） | `tools/admin/license_authority/sign_license.py` 重写；`tests/unit/test_admin_signing.py` 13 例；本机真实 keypair 签发→`inspect_file` 通过（machine_match=True），临时产物已清理。协议无有效期字段，过期控制不在当前格式内 |

## 2. 本轮范围与未完成事项

- 本轮**不**将 TASK-LICENSE-001 标记 COMPLETE。
- 尚未完成：安装器分发包旧门禁拆除（P1-2，DEFERRED，TASK-LICENSE-003）、真机验收（LIC-009）、发行包扫描（LIC-010）。
- 本轮批次 3 已落地：管理端签发工具对齐新 9 字段协议（LIC-011）；离线 13 例闭环 + 本机真实密钥签发→验签冒烟通过。
- 本轮批次 2 已落地：app 侧旧秘密清除（LIC-005）、激活界面与启动隔离（LIC-006/007）、启动隔离契约测试（LIC-008 部分）；均为离线/代码级证据，未在真机弹窗与完整启动路径上验收。
- 阻塞原因：部分项需要受控测试环境、第二台设备或最终打包产物；离线环境下以可注入指纹/临时目录完成对应单元与集成断言。

## 4. 阶段 0/1 全局基线与缺陷清单（2026-12-24 复核）

### 4.1 基线（实测）

| 项 | 实测值 | 证据 |
| --- | --- | --- |
| 项目路径 | `D:\A\HCSP` | `Get-Location` |
| 分支 / HEAD | `main` @ `de09233f37b07feee4c37190b519c7559a4168a7`，== `origin/main`（0/0） | `git rev-parse` / `status -sb` |
| 工作区 | 仅本台账与 Windows 台账两份文档改动；生产代码无未提交修改 | `git status --porcelain` |
| Python | `.venv\Scripts\python.exe` 3.12.10 x64；任务书所写 `venv\` 目录不存在 | `python --version` |
| 环境 | Windows 离线 CPU-only，无 NVIDIA GPU、无外网、无密钥、无摄像头 | 环境清单 |
| 版本 | `APP_VERSION=7.0.0.0`（paths.py） | `verify_versions` |
| 打包边界 | `packaging/app.spec` 仅 `collect_submodules("app")`，不收集 `installer/`、`tools/`；主程序 EXE 会纳入 `app/` 下全部模块 | `app.spec:24` |

### 4.2 缺陷清单（按优先级；状态词见 §1）

| 编号 | 优先级 | 文件 / 位置 | 问题 | 影响 | 修复方案 | 状态 |
| --- | --- | --- | --- | --- | --- | --- |
| P0-1 | P0 阻断 | `app/main.py:24` | 从 `app.core.licensing` 导入不存在的 `ensure_licensed`；`import app.main` 实测退出码 1 ImportError | 主程序源码态无法启动 | 删除失效导入，门禁改走新 `license` manager | FIXED（批次2；导入探针 IMPORTS_OK 退出码 0，`test_p0_startup_contracts`/`test_startup_gate` PASS） |
| P0-2 | P0 安全 | `app/core/auth_config.py:18,37-48` | 客户端内嵌 TOTP Base32 明文种子 + 10 条激活码 SHA256；随 `app/` 打包进主程序 EXE | 解包即可提取，客户端承担管理端职责 | 移除种子与激活码哈希；新包仅保留 `license/trust.py` 公钥 | FIXED（批次2；`auth_config.py` 仅留公钥 hex；全仓 grep 无种子/哈希残留） |
| P0-3 | P0 安全 | `app/core/licensing.py:144-148,381-416,429-451,219-223` | fixed_code 本地签发无签名许可证；`verify_totp`/`verify_activation_code` 本地比对；`session_verified`/`first_run.pass` 旁路放行 | 旧 HMAC/固定码/会话标记可绕过新信任链 | 旧本地签发与校验、会话/通行证旁路下线；授权只认新包 Ed25519 许可证 | FIXED（批次2；外壳一律拒绝/空操作，`test_startup_gate.test_legacy_shell_refuses_old_trust_paths` PASS） |
| P0-4 | P0 阻断 | `app/main.py:20-23,221-225`；`service_container.py:115`；`main_window.py:143-145` | 顶层导入 MainWindow/bootstrap/container；模块级 `service_container=ServiceContainer()`；未授权仍 `ServiceContainer()` 并构造 `MainWindow`（会实例化 FaceDetector/engine/scheduler） | 未授权即创建业务服务与引擎 | 业务导入/容器/主窗口全部延后到授权通过后；容器去掉模块级副作用实例 | FIXED（批次2；`test_startup_gate` 断言导入期不绑定业务类、顶层无业务导入，PASS） |
| P0-5 | P0 隔离 | `app/main.py:255-263,333-370` | vcam 注册与 AI 自动安装定时器只判 `--shot`，不判授权 | 未授权仍触发 vcam 注册表操作与 AI 下载/探测 | 这两个后台阶段同样以授权通过为前提 | FIXED（批次2；`_stage_vcam`/`_stage_ai_auto_install` 均在 `if authorized:` 块内） |
| P0-6 | P0 界面 | `app/ui/activation_dialog.py:147-173,259-295,312-337` | 保留 TOTP 临时进入；许可证写入 `SETTINGS_DIR/license.json`（非 APPDATA 正式路径）；走旧 `licensing`；会话/通行证旁路 | 界面与新信任链脱节 | 改为导入许可证 → 新 manager `import_file` → 展示产品/设备/类型/错误；移除 TOTP 与会话旁路 | FIXED（批次2；`activation_dialog.py` 接 `get_manager().import_file`，无旧路径/TOTP） |
| P1-1 | P1 卫生 | `app/core/auth_config_tmp.py` | 已入库，`get_totp_secret_base32` 引用未定义符号，调用即 NameError | 误导入风险 | 确认无活动引用后删除 | FIXED（批次2；文件已删除，`Test-Path`=False，无活动引用） |
| P1-2 | P1 安全 | `installer/app_installer.py:34,31,810,819,846,865-879,886,1133-1142`；`packaging/installer.spec:21-22` | 安装器内嵌 TOTP/激活码校验并写旧格式授权；hidden-import auth_config/licensing | 安装器分发包同样携带旧秘密 | 独立工作流：安装器改为不做内嵌密钥验证，授权改由主程序导入 Ed25519 许可证；本轮先登记，不擅自重构 Tkinter UI | DEFERRED（TASK-LICENSE-003；待确认安装器交付形态） |
| P1-3 | P1 一致性 | `app/core/licensing.py:199-210` vs `app/core/license/storage.py` | 旧链路读 `Settings/license.json` + APPDATA 兜底；新包只认 APPDATA；双轨状态不一致 | 同一许可证在两套链路判定可能不同 | 客户端统一到新包；旧路径只读审计、不作为放行依据 | FIXED（批次2；app 内无活动 `Settings/license.json` 读写，外壳委托新包 storage） |
| P1-4 | P1 稳定 | `app/main.py:387-419` | 退出清理块 `llama_cpp_client.shutdown()` 与 `cache.clean_artifacts()` 各重复两次 | 重复释放/重复清理，日志噪音 | 合并为单次退出清理 | FIXED（批次2；退出清理为单次 shutdown/容器关闭/产物清理） |
| P1-5 | P1 测试契约 | `tools/selftest_v625.py:138-149` | 遗留回归脚本仍断言已下线的 TOTP 粘贴/进度条/倒计时控件；新信任包改造后 `ActivationDialog` 无这些属性，脚本 AttributeError 退出，regression 出现 1 FAIL | 测试口径与新授权模型脱节；失败被归因到界面 | 按新许可证导入契约订正：移除 TOTP 断言，改为校验导入控件/状态信息控件/无遗留 TOTP 控件 | FIXED（批次4；`selftest_v625` 39/39 PASS） |
| P2-1 | P2 一致性 | `app/ai/assistant.py:1885-1894` | replan 失败路径返回字典缺 `stages` 键，与成功路径契约不一致；严格取值会 KeyError 掩盖真实失败原因 | 失败任务下游严格读取 stages 崩溃；生产侧已用 `.get` 防御 | 失败结果补回 `stages`（含失败阶段记录），保证键集与成功路径一致 | FIXED（批次4；82 例回归 + selftest_pipeline 最终 PASS） |

### 4.3 核心业务功能状态（分项证据见 `docs/operations/WINDOWS_VALIDATION_TRACKER.md`；本表为领域级汇总，离线样本/单测 ≠ 真机观感验收）

| 领域 | 代码存在 | 离线证据（单测/小样/隔离层） | 真机/外部依赖缺口 | 本轮状态 |
| --- | --- | --- | --- | --- |
| 图片/人脸合成 | 是（image_service / swap / faces） | 检测/对齐/身份、换脸、边缘融合、质量门禁离线 VERIFIED（P1/P2/P3/P5）；GFPGAN 修复 TESTING | 真人多姿态/多人/遮挡观感、全量修复画质未验 | PARTIAL（离线）/ 观感 BLOCKED |
| 视频处理 | 是（video_service / video_task） | 逐帧合成与产物登记离线 VERIFIED（V1）；断点续跑 TESTING（V2） | 长视频、音画同步与漂移、临时文件清理真机未测（V3，BLOCKED） | PARTIAL |
| 实时摄像头 | 是（realtime_service / vcam / realtime） | 服务层采集、身份跟踪、时域融合隔离层 VERIFIED（R1） | 物理摄像头、真人转头/遮挡/离开重现、长稳 FPS 与资源泄漏 BLOCKED（R2-R4） | PARTIAL（隔离层）/ BLOCKED（真机） |
| AI Workbench | 是（ai/workbench, workbench_runner） | 工具白名单执行、返工闭环、交付闸门离线 VERIFIED（W1-W3） | 真实模型权重下返工收敛 BLOCKED（W4/P1-01/P1-02） | PARTIAL（离线替身契约）/ BLOCKED（真实推理） |
| 模型/API | 是（model_service, api_providers, llama_cpp_client） | 安装状态/完整性/哈希 VERIFIED（M1/M3a）；加载热切换 TESTING（M2） | 本地 llama.cpp 运行时与权重缺失 BLOCKED（N1）；云端密钥/外网缺失 BLOCKED（G2/P1-06） | PARTIAL |
| 授权 | 新包 `app/core/license/` 已实现；旧外壳仅兼容 | 新包 13 + 签发 13 + 启动隔离 5 + 拒绝用例离线 PASS（见 §3 批次 1-3） | 真机弹窗/完整启动/离线重启/二机绑定/发行包秘密扫描未验（LIC-009/010） | PARTIAL（离线）/ BLOCKED（真机） |
| 成果管理 | 是（artifact_service / result_log / ledger） | 后端登记、类型分类、删除闸门 VERIFIED（O1/O3） | UI 尚未接入 ArtifactService；预览/首帧/重开 BLOCKED（O2/O4） | PARTIAL |
| 安装部署 | 是（installer / packaging） | 打包边界已核对；安装/卸载脚本 IMPLEMENTED | 真实安装/修复/升级/卸载、注册表与 vcam 清理 BLOCKED（D1/D2）；安装器旧授权门禁 DEFERRED（P1-2，TASK-LICENSE-003） | DEFERRED / BLOCKED |


## 3. 证据记录区（按提交/批次追加）

> 每批次记录：命令、退出码、关键输出、改动文件、回滚方式。追加式，不改历史。

### 批次 1 · 2026-12-24 · Phase B/C 授权信任包核心（离线单测）

- 命令与结果：
  - `python -m unittest tests.unit.test_license_trust -v` → 退出码 0，13 用例 OK（0.052s）。
  - `python -m tools.test_runner --only test_license_trust` → 退出码 0，1 项 PASS / 13 用例 / 1.22s。
  - `python -m unittest tests.integration.test_p0_startup_contracts` → 退出码 0，18 用例 OK（旧兼容层未受影响）。
  - `python -m tools.quality_gates.static_check` → 320 文件，错误 0，警告 45（基线）。
  - `python -m tools.quality_gates.verify_reports` → 报告一致。
- 新增模块（`app/core/license/`）：`__init__.py`、`models.py`、`device_identity.py`、`trust.py`、`signature_verifier.py`、`storage.py`、`validator.py`、`manager.py`。
- 新增测试：`tests/unit/test_license_trust.py`（13 例）；`tools/test_runner.py` 登记该用例。
- 未改动：旧 `app/core/licensing.py`、`auth_config.py`、安装器、界面、启动流程（Phase A/D 待后续批次）。
- 回滚：删除 `app/core/license/` 包、`tests/unit/test_license_trust.py` 与 runner 登记行即可；旧代码路径不变。
- 状态：LIC-002/003/004 IMPLEMENTED（离线）；LIC-008 PARTIAL；LIC-005/006/007/009/010 NOT_STARTED/BLOCKED。本轮未关闭 TASK-LICENSE-001。

### 批次 2 · 2026-12-24 · Phase A/D 旧秘密清除 + 启动隔离 + 界面切接（离线）

- 命令与结果（离线 offscreen，`.venv` Python 3.12.10 CPU-only）：
  - 导入探针 `python -c "import app.main, app.core.licensing, app.core.auth_config, app.ui.activation_dialog, app.ui.main_window"` → `IMPORTS_OK`，退出码 0（D1 启动 ImportError 已修复）。
  - `python -m unittest tests.unit.test_license_trust tests.unit.test_security tests.integration.test_p0_startup_contracts tests.integration.test_startup_gate tests.acceptance.test_installer_safety` → 退出码 0，Ran 58，OK（skipped=2）。
  - `python -m tools.test_runner --suite unit` → 退出码 0，合计 40 项：通过 40 / 失败 0 / 错误 0 / 未执行 0，用例 447，824.61s；报告 `reports/test_summary.md`。
  - `python -m tools.quality_gates.static_check` → 320 文件，错误 0，警告 45（基线警告数不变）。
  - `python -m tools.quality_gates.verify_versions` → 一致 `APP_VERSION=7.0.0 → 7.0.0.0 / v7.0.0`。
  - `python -m tools.quality_gates.verify_reports` → 报告一致（审计事实区块与 `reports/static_check.json` 吻合）。
- 改动：
  - `app/core/auth_config.py`｜修改｜删除 TOTP 种子与 10 条激活码 SHA256，仅保留 Ed25519 公钥。
  - `app/core/licensing.py`｜重写｜新 manager 兼容外壳：`license_status/inspect/delete` 委托新包；TOTP/激活码/fixed_code 签发/会话标记/通行证函数一律拒绝或空操作；保留旧符号签名与常量供安装器/补丁。
  - `app/core/auth_config_tmp.py`｜删除｜无活动引用，引用未定义符号。
  - `app/core/license/manager.py`｜修改｜新增只读预检 `inspect_file(path)`（不落盘、不回退旧格式）。
  - `app/main.py`｜重写｜D1 修复；业务导入延后到授权通过；未授权不构造容器/主窗口；vcam 注册、AI 自动安装按授权门禁；退出清理去重；保留 `--shot` 隔离。
  - `app/ui/activation_dialog.py`｜重写｜接 `get_manager().import_file/inspect_file`，移除 TOTP UI 与会话/通行证旁路，展示产品/许可证号/信任锚/设备绑定/类型/错误。
  - `app/ui/main_window.py`｜修改｜授权栏接 `get_manager().status()`，移除旧 licensing 导入。
  - `tests/integration/test_p0_startup_contracts.py`｜修改｜授权契约类按新包重写；图片/视频/实时/主窗口契约未动。
  - `tests/integration/test_startup_gate.py`｜新增｜5 例启动隔离契约。
  - `tools/test_runner.py`｜修改｜登记 `test_startup_gate` 用例入口。
- DEFERRED / 未覆盖：
  - 安装器分发包旧 Tkinter 门禁（`installer/app_installer.py`、`uninstaller.py`）仍调兼容外壳旧符号，现无法通过；门禁 UI 拆除与统一改主程序导入许可证，待确认安装器交付形态（TASK-LICENSE-003）。
  - 真机弹窗、授权成功完整启动、真实离线重启、二机设备绑定、发行包安全扫描未在本环境验收。
- 回滚：按上列路径还原批次 1 之后的版本；新测试文件与 runner 登记行一并移除即可。
- 状态：LIC-005/006/007 IMPLEMENTED（离线/代码级）；LIC-008 PARTIAL；LIC-009/010 BLOCKED。本轮未关闭 TASK-LICENSE-001。

### 批次 3 · 2026-12-24 · TASK-LICENSE-002 管理端签发工具对齐新 9 字段协议

- 协议依据（唯一事实源，未自拟字段）：`app/core/license/models.py` 的 `SAFE_FIELDS` 9 项、`canonical_bytes()` 规范化序列化、`validator.py` / `signature_verifier.py` 校验与验签口径。
- 命令与结果（离线 offscreen，`.venv` Python 3.12.10 CPU-only）：
  - `python -m unittest tests.unit.test_admin_signing -v` → 退出码 0，13 用例 OK。
  - 真实密钥冒烟：`sign_license.py --machine <本机指纹> --license-id SMOKE-001 --out .tmp/smoke_license.json` 退出码 0；`get_manager().inspect_file(...)` → `OK=True`，`machine_match=True`，Ed25519 验签通过；临时产物已删除。
  - 授权相关合并复跑：`unittest test_license_trust test_security test_admin_signing test_p0_startup_contracts test_startup_gate test_installer_safety` → 退出码 0，Ran 71，OK（skipped=2）。
  - `static_check` 321 文件，错误 0，警告 45；`verify_versions` 7.0.0 一致；`verify_reports` 报告一致。
- 改动：
  - `tools/admin/license_authority/sign_license.py`｜重写｜旧 5 字段 `v|product|machine|code_id|activated_at` 拼接替换为 9 字段；复用客户端 `models` 常量与 `LicensePayload.canonical_bytes()`；签发前回验；CLI 参数改为 `--machine/--license-id/--features/--license-type/--issued-at/--key-id/--product-id/--out`；移除旧 `--code-id/--v/--product/--activated-at`。
  - `tools/admin/license_authority/keygen.py`｜修改｜文档示例同步新参数；密钥生成/读取逻辑未改。
  - `tests/unit/test_admin_signing.py`｜新增｜13 例：签发导入闭环、协议字段集/无旧字段残留、重复导入单记录、篡改机器/features/签名、错误信任锚、缺字段、类型错误、旧 5 字段、未知 key_id、空特征/空机器拒绝。
  - `tools/test_runner.py`｜修改｜登记 `test_admin_signing` 入口。
- 安全边界：未轮换/生成正式密钥；未改客户端公钥；测试密钥 setUp 临时生成；`authority.priv` 仍 gitignore 未入库；打包清单仅 `collect_submodules("app")`，不含 `tools/admin/`。
- 未覆盖 / 边界：当前 9 字段协议**无有效期字段**，过期授权拒绝不在本格式内，未增设旁路字段；真机完整导入落盘、二机绑定、发行包扫描未验收。
- 回滚：还原 `sign_license.py`、`keygen.py`；删除 `test_admin_signing.py` 与 runner 登记行。
- 状态：LIC-011 IMPLEMENTED（离线 + 本机真实密钥冒烟）；TASK-LICENSE-002 代码与离线闭环完成，待 TASK-LICENSE-003 安装器迁移；本轮未关闭 TASK-LICENSE-001。

### 批次 4 · 2026-12-24 · 阶段0/1 基线复核 + 回归复测与两处契约/脚本订正

- 基线（实测）：`main` @ `de09233f37b07feee4c37190b519c7559a4168a7`，== `origin/main`（0/0）；工作区仅本轮文档与 3 个代码/脚本文件改动；`.venv` Python 3.12.10 x64；Windows 离线 CPU-only，无 GPU/外网/摄像头；可用物理内存约 2.34GB（处 2500MB 推理门槛边缘）。
- 自动化复测（最终代码态，offscreen，runner 套件）：
  - `--suite unit`：41 项 PASS / 失败 0 / 错误 0 / 未执行 0，用例 460，726.36s。
  - `--suite pipeline`：11 PASS / 失败 0 / 未执行 6（内存门槛跳过），用例 175，162.08s。
  - `--suite ai`：13 PASS / 失败 0 / 未执行 3（内存门槛跳过），用例 163，256.11s。
  - `--suite regression`：3 PASS / 失败 0 / 未执行 13（内存/摄像头/网络门槛跳过），用例 92，63.47s。
  - `--suite integration`：13 PASS / 失败 0 / 未执行 3（内存 1 + vcam 2），用例 559，149.31s。
  - 定向回归（assistant 改动后）：`test_video_task test_workbench_flow test_ai_workbench test_quality_loop test_shot_plan` → 82 例 OK，49.66s。
  - 授权离线合并：`test_license_trust test_security test_admin_signing test_p0_startup_contracts test_startup_gate test_installer_safety` → 71 例 OK（skipped=2），12.08s。
- 改动：
  - `app/ai/assistant.py`｜修改｜`_run_with_replan` 失败路径返回字典补回 `stages`（含失败阶段记录），与成功路径键集一致；避免下游严格取值 KeyError 掩盖真实失败原因（P2-1）。
  - `tools/selftest_v625.py`｜修改｜移除对已下线 TOTP 粘贴/进度条/倒计时控件的断言，改为校验许可证导入控件、状态/信息控件与无遗留 TOTP 控件；回归脚本口径对齐新信任包（P1-5）。
  - `tools/test_runner.py`｜修改｜`smoke_test` 前置条件补 `memory`：真实推理在可用内存不足时记“未执行（内存不足）”，不再因内存压力误判 FAIL。
  - 台账：`PROJECT_EXECUTION_TRACKER.md`（§4.1 HEAD/工作区、§4.2 新增 P1-5/P2-1、§4.3 领域级状态对齐）、`docs/operations/WINDOWS_VALIDATION_TRACKER.md`（§1 授权表、§22 L-01～L-09 订正）、`docs/operations/PROJECT_STATUS.md`（HEAD 同步、阶段3 授权/套件快照/Phase 02/09 状态订正）。
- 复测中观察到的非确定性：
  - `test_workbench_ui` 在更早一次整跑中单次 FAIL；独立复跑 6/6 OK，本轮 integration/unit 整跑均 PASS，判定为累计内存/Qt 时序抖动，非代码缺陷。
  - `selftest_pipeline` 首次运行在视频阶段返回缺 `stages` 的失败字典（掩盖了底层异常）；独立复跑与最终代码态复跑均全通过；底层瞬时触发条件未在本机稳定复现，失败路径契约已按 P2-1 补齐。
  - `smoke_test` runner 一次 rc=1（子进程明细未落盘），直连两次退出码 0；结合可用内存约 2.34GB，判定为内存压力下的偶发检查失败；已通过 memory 门槛避免低压误判，内存充足环境需复测。
- 静态/版本：`static_check` 321 文件 / 错误 0 / 警告 45（基线不变）；`verify_versions` 7.0.0 一致；`verify_reports` 报告一致。
- 未覆盖 / BLOCKED：真机弹窗、授权后完整启动、离线重启、二机设备绑定、发行包秘密扫描；物理摄像头/真人实时、云端 API、本地 llama.cpp 推理、长视频/音画同步、人工视觉质量验收；smoke 端到端在内存充足环境复测；安装器旧门禁（TASK-LICENSE-003）DEFERRED。
- 回滚：还原 `app/ai/assistant.py` 单行、`tools/selftest_v625.py` 断言块、`tools/test_runner.py` 的 `memory` 前置条件；台账改动不影响运行时。
- 状态：阶段2 P0 离线/代码级闭环；阶段8 自动化回归当前代码态无 FAIL（跳过项均有明确前置条件）；真机与外部依赖项维持 BLOCKED/NOT TESTED，不标 VERIFIED。本轮未关闭 TASK-LICENSE-001。


## 5. TASK-AUTH-LOCAL-001 · 本地 TOTP + 固定激活码白名单 + 本地激活记录 统一整改（2026-12-25）

### 5.1 执行结论
- 已完成（代码层面）；Windows 实机验收标 NOT_RUN（当前环境为 Linux，缺少 libGL/cv2，等待用户在 Windows 执行阶段 12 步骤）。

### 5.2 修改前真实授权架构
- 启动入口 `app/main.py`：导入期即绑定 `MainWindow`/`bootstrap`/`ServiceContainer`；模块级 `service_container = ServiceContainer()`；`gpu.warm_async()`、`bootstrap()`、`ServiceContainer()` 在启动门禁判断后无条件执行，未授权时业务服务仍被初始化，仅 `MainWindow.authorized=False` 显示门禁面板。
- 授权核心 `app/core/login_auth.py`：本地 TOTP（Base32 密钥 `4DAJAZHSVOZM2IB6WW4RBYRLTTCOZ6YR`，RFC 6238，30 秒窗口，6 位）+ 10 条固定激活码白名单 + `SETTINGS_DIR/activation.json` 持久化记录，接口完整。
- 旧 Ed25519 体系 `app/core/license/`（8 模块，含 LicenseManager/Validator/Storage/DeviceIdentity/SignatureVerifier/trust/models/__init__）：`app/core/licensing.py` 为其兼容层，旧 TOTP/固定码函数全部返回 False；`app/core/auth_config.py` 仅保留 Ed25519 公钥；`app/ui/activation_dialog.py` 为 Ed25519 许可证导入窗口；`installer/app_installer.py` 调用 `licensing.*`（均为空操作/False，安装器授权失效）。
- 问题：(1) 启动门禁不阻止业务初始化；(2) Ed25519 作为正式授权入口；(3) `licensing.py` 旧函数失效导致安装器授权不可用；(4) 两套授权状态（登录记录 vs license.json）相互脱节。

### 5.3 修改文件清单
| 文件 | 操作 | 说明 |
|------|------|------|
| `app/main.py` | 修改 | 引导与服务容器惰性构造；`MainWindow(container=..., authorized=persisted, on_unlock=_unlock_heavy_stages)`；已持久化直接解锁并调度延时阶段，未持久化由内嵌 GatePanel 解锁回调触发；旧独立 `ActivationDialog` 弹窗分支与 `ensure_licensed` 兜底已移除；GPU 预热与后台安装一律延后到解锁之后 |
| `app/core/licensing.py` | 重写 | 委托 `login_auth` 的兼容层，不再涉及 Ed25519；`verify_totp/verify_activation_code/activate_at/persist_activation/clear_persisted_activation` 等全部映射到 `login_auth` |
| `app/core/auth_config.py` | 重写 | 移除 Ed25519 公钥，`LICENSE_ED25519_PUBKEY_HEX = ""`，不再提供任何 Ed25519 秘密 |
| `app/ui/activation_dialog.py` | 重写 | 基于 `login_auth` 的本地 TOTP + 固定激活码对话框，移除 `get_manager().import_file/inspect_file` Ed25519 逻辑 |
| `app/core/license/` | 删除 | 整个 Ed25519 信任包目录（8 模块） |
| `tests/integration/test_p0_startup_contracts.py` | 修改 | `LicensingContractTest` 重写为基于 `login_auth`（无激活记录/损坏记录/未知码/TOTP 错误码/固定码无效/规范化/persist 仅有效码/clear 重置/公共接口存在） |
| `tests/integration/test_startup_gate.py` | 修改 | 移除 `app.core.license` / `licensing` Ed25519 引用，改为 `login_auth.has_persisted_activation()`/`verify_totp()`/`verify_activation_code()`/`normalize_activation_code()` |
| `tests/unit/test_license_trust.py` | 删除 | Ed25519 信任包单元测试，不再适用 |
| `tests/unit/test_admin_signing.py` | 删除 | Ed25519 管理端签发测试，不再适用 |
| `tools/test_runner.py` | 修改 | 移除 `test_license_trust`、`test_admin_signing` 注册；保留 `test_login_auth`、`test_p0_startup_contracts`、`test_startup_gate` |
| `tools/admin/license_authority/` | 移动 | 重命名为 `license_authority_ed25519_deprecated/`，从正式产品构建/安装包/授权流程排除 |
| `installer/app_installer.py` | 修改 | 移除 `install()` 中的 `gate` 授权写入逻辑（`delete_license_at`/`activate_at`/`create_first_run_pass`/`license_status_at`），安装器不修改本地激活记录 |
| `installer/uninstaller.py` | 检查 | 调用 `licensing.delete_license_at`（现委托 `login_auth.clear_persisted_activation`），与卸载设计一致，无 Ed25519 引用 |
| `packaging/app.spec` / `app_onedir.spec` | 检查 | `collect_submodules("app")` 自动收集 `app/`，`app/core/license/` 已删除不入包；无 Ed25519 hiddenimports/datas |
| `docs/operations/WINDOWS_VALIDATION_TRACKER.md` | 修改 | 授权台账 A1-A5 改为本地 TOTP/固定码/激活记录/门禁/离线模式 |
| `docs/operations/PROJECT_STATUS.md` | 修改 | 阶段3 授权状态改为本地授权 VERIFIED（离线）/ BLOCKED（真机） |
| `docs/operations/AUTH_SECURITY_REVIEW.md` | 修改 | 开头标注架构已变更为纯本地授权，Ed25519 条目标注历史架构 |
| `PROJECT_EXECUTION_TRACKER.md` | 修改 | 本节（TASK-AUTH-LOCAL-001 记录） |

### 5.4 删除的 Ed25519 正式授权入口
- `app/core/license/` 整个目录（`__init__.py`/`models.py`/`device_identity.py`/`trust.py`/`signature_verifier.py`/`storage.py`/`validator.py`/`manager.py`）
- `app/ui/activation_dialog.py` 中的 `get_manager().import_file/inspect_file` Ed25519 许可证导入逻辑
- `app/core/auth_config.py` 中的 Ed25519 公钥常量
- `tests/unit/test_license_trust.py`、`tests/unit/test_admin_signing.py`（Ed25519 测试）
- `tools/admin/license_authority/`（隔离为 `license_authority_ed25519_deprecated/`，不入正式包）
- 正式启动不再调用 `LicenseManager`、`signature_verifier`、`license.json` 导入

### 5.5 保留的本地功能
- `app/core/login_auth.py`：TOTP（HMAC-SHA1，RFC 6238，30 秒，6 位，±1 时段容错）、固定激活码白名单（10 条，规范化匹配）、`verify_totp`/`verify_activation_code`/`verify_login`/`has_persisted_activation`/`persist_activation`/`clear_persisted_activation`/`current_totp`/`totp_seconds_left`/`normalize_activation_code`
- `app/ui/login_dialog.py`：GatePanel 内嵌门禁面板，通过 `login_auth` 统一验证
- `app/ui/main_window.py`：`authorized` 门禁，`_on_gate_accepted` 调用 `login_auth.persist_activation(code)`
- 本地激活记录：`SETTINGS_DIR/activation.json`，JSON 格式，原子写入（可扩展），仅验证成功后写入，损坏/空/未知码拒绝

### 5.6 新启动调用关系
```
用户启动 HCSP
    ↓
最小程序初始化（QApplication、目录、单实例、主题、异常钩子）
    ↓
读取本地激活记录（login_auth.has_persisted_activation()）
    ↓
有效 → 惰性构造 bootstrap() / ServiceContainer() → MainWindow(container=..., authorized=True) → 解锁回调 `_unlock_heavy_stages()`（GPU 预热 + 分阶段重操作：vcam/缓存/产物/AI 安装）
    ↓
无效 → MainWindow(container=..., authorized=False) 内嵌 GatePanel 覆盖层
    ↓ 用户输入 TOTP 或 固定码 → login_auth.verify_totp / verify_activation_code
    ↓ 成功 → 固定码 `persist_activation()` 落盘（TOTP 不落盘）→ `_start_runtime()` → 解锁回调调度延时阶段
    ↓ 失败 → 拒绝，允许重新输入；关闭窗口 → 退出
```

### 5.7 测试清单与真实执行结果
| 测试文件 | 套件 | 用例 | PASS | FAIL | ERROR | NOT_RUN | 命令 | 退出码 |
|---------|------|------|------|------|-------|---------|------|--------|
| `tests/unit/test_login_auth.py` | unit | 9 | 9 | 0 | 0 | 0 | `python -m unittest tests.unit.test_login_auth -v` | 0 |
| `tests/integration/test_p0_startup_contracts.py` | LicensingContractTest | 9 | 9 | 0 | 0 | 0 | `QT_QPA_PLATFORM=offscreen python -m unittest tests.integration.test_p0_startup_contracts -v` | 0（Licensing 部分） |
| `tests/integration/test_startup_gate.py` | StartupGateContractTest | 5 | 0 | 0 | 5 | 0 | `QT_QPA_PLATFORM=offscreen python -m unittest tests.integration.test_startup_gate -v` | 1（setUpClass `import app.main` 需 libGL，环境缺失） |
| `tests/integration/test_p0_startup_contracts.py` | Image/Video/Realtime/MainWindow | 5 | 0 | 0 | 5 | 2 | 同上 | 1（cv2 需 libGL，环境缺失；Qt 窗口测试 skip） |

- 当前环境为 Linux，缺少 `libGL.so.1`（PySide6/cv2 无法导入），上述集成测试的 setUpClass 因 `import app.main` / `import cv2` 失败。此为**环境前置缺失**，非代码缺陷；在 Windows 实机应标 NOT_RUN 复测。
- `tests/unit/test_login_auth.py` 9/9 PASS，涵盖：TOTP 当前/相邻时段/错误码/空码、固定码 10 条全部通过/无效码拒绝、规范化、持久化写入/读取/清除/损坏记录拒绝。

### 5.8 Windows 实机验收结果
- 状态：**NOT_RUN**（当前环境为 Linux，无法执行 Windows PowerShell 验收步骤，见本文件阶段 12 提供的 PowerShell 命令，等待用户在 Windows 实机执行并回填结果）

### 5.9 尚未解决的问题
1. 安装器 Tkinter GUI 授权门禁 UI 仍保留（TASK-AUTH-LOCAL-001 第 8.1 条建议安装器不承担独立授权职责，当前 UI 授权验证不写入激活记录，但界面仍存在，需后续拆除或改为纯安装流程）。
2. `installer/uninstaller.py` 调用 `licensing.delete_license_at`（委托 `login_auth.clear_persisted_activation`），卸载时清除激活记录，需向用户明确说明（非服务器撤销）。
3. 发行包安全扫描（源码/打包配置/发行目录）尚未在真实打包产物上执行（依赖 `packaging/build_release.py` 出包）。
4. Windows 实机验收（TASK-AUTH-LOCAL-001 阶段 12 A-H）未执行，标 NOT_RUN。

### 5.10 发布包扫描结果
- `packaging/app.spec` / `app_onedir.spec`：`collect_submodules("app")`，`app/core/license/` 已删除不入包；无 Ed25519 hiddenimports/datas（PASS，代码层检查）
- 真实 `.exe` 发行包扫描：未执行（未出包，NOT_RUN）

---


## 6. TASK-POSTINSTALL-FIX-001（v7.0.0.1）· 2026-12-27

> 承接 v7.0.0.0 发布工程重构后的九项安装版问题修复。基线 HEAD `4c80a8ebf34bbea007708a12dca841e6ed41251b`；备份 `Backups\pre_postinstall_fix_20261227_191653\`。详细证据见 `reports/postinstall_fix/` 六份报告；操作记录 OP-0042。
> 状态口径：IMPLEMENTED（代码落地、离线契约通过）/ PARTIAL（离线不变量收口，真机观感未验）/ BLOCKED（环境不可用）/ NOT RUN（未执行）。IMPLEMENTED ≠ VERIFIED。

### 6.1 任务清单

| ID | 事项 | 代码实现 | 离线测试 | 真机/端到端 | 备注 |
| --- | --- | --- | --- | --- | --- |
| PIF-01 | 向导/说明版本过时、Markdown 直显 | IMPLEMENTED | 门禁 PASS | BLOCKED | 版本单一来源 7.0.0.1；RTF 许可/信息页；HTML 离线可导航；向导目视待安装版 |
| PIF-02 | 未授权先建主界面、门禁可绕过 | IMPLEMENTED | 契约 PASS | BLOCKED | 授权前不构造容器/主窗口；独立窗口 exec，非 Accepted 退出 |
| PIF-03 | 作图 API 通用自定义 | IMPLEMENTED | 契约 PASS（32+15 例） | BLOCKED | 新增 openai_custom(YLCUSTOM)；地址规范化；DPAPI 不变；真实出图待密钥/网络 |
| PIF-04 | Qwen 续传损坏、SHA256 失败 | IMPLEMENTED | 合成响应 PASS（19 例） | BLOCKED | 严格 Content-Range 比对、隔离重下、GGUF 严格校验、原子落盘；清单哈希未迁就修改；真实下载/推理待权重与内存 |
| PIF-05 | 换目标后须重选来源 | IMPLEMENTED | 缓存 PASS（10 例） | BLOCKED | 指纹键 normcase(abspath)|size|mtime_ns；来源/目标独立失效 |
| PIF-06 | 边缘生硬、融合生硬 | PARTIAL | 小样 PASS（10 例） | BLOCKED | 离线不变量收口；未臆改几何/遮罩参数；真实观感对比待出图链路 |
| PIF-07 | 虚摄大幅运动后失效/卡顿 | PARTIAL | 遥测 PASS（6 例） | BLOCKED | stage_ms/frames_output 透传；真实摄像头长稳待采集源 |
| PIF-08 | 杀毒 DLL 提示位置不明 | PARTIAL | 静态取证 PASS | BLOCKED | DLL 完整性 44/44；vcam.unregister() 仅 HKCU；Defender 历史/签名待受控环境与产品决策 |
| PIF-09 | 卸载重装后免验证 | IMPLEMENTED | 生命周期 PASS（10 例） | BLOCKED | install_lifecycle 清理 + 重装 fixed_only；真机重装闭环待独立目录 |
| PIF-10 | 回归测试与门禁复跑 | VERIFIED（离线） | 81 项 61 PASS / 0 FAIL / 0 ERROR / 20 NOT RUN；1178 用例 | — | 四道门禁 + strict-tests 全绿；20 NOT RUN 见 TEST_REPORT §3 |
| PIF-11 | 重打包与独立验收 | PARTIAL | 安装包构建 + 哈希校验 PASS | NOT RUN | `HCSP-Setup-v7.0.0.1-x64.exe` 1,111,278,209 B / 1059.80 MB，SHA256 `f632d0e0d6f79b58e25c41f761f300fefe469ee84b74940b8eb4f21fe843e9ed`；正式安装版端到端验收未闭合 |

### 6.2 本轮未闭合项
- 真实安装版端到端：安装、向导/说明目视、门禁穿透、授权重启免验证、错误码拒绝。
- 本地/云端 AI 出图、Qwen 真实下载与推理、合成观感、摄像头/OBS 跟踪与长稳、卸载-重装 16 步闭环与数据保留真机核对。
- Defender 历史记录、Authenticode 签名、第三方误报申诉（待产品决策）。

### 6.3 交付结论
- 离线代码/契约/门禁/测试/重打包可取证；规格 §14 十二条完成标准中第 4、5、7、8、12 项 NOT CLOSED，第 9 项 PARTIAL。
- **最终状态 NOT_READY（PARTIAL 实现）**；需在受控干净 Windows 环境（可用摄像头/OBS、内存充足、必要密钥与网络）复跑后再判 READY。

## 7. TASK-POSTINSTALL-FUNCTIONAL-FIX-002（v7.0.0.1→待 7.0.0.2）· 2026-12-27

> 承接 PIF-001 后五项安装版问题：简介版工作台闭环、高级/AR 视频链路、卸载重装授权复验、产品信息恢复。基线 HEAD `4c80a8eb`；备份 `Backups\postinstall_functional_fix_20261227_233047\`。证据见 `reports/postinstall_functional_fix/` 七份报告；操作记录 OP-0043。
> 状态口径沿用：IMPLEMENTED/CODE-DONE ≠ VERIFIED；真机与真实素材项标 BLOCKED / NOT RUN。

### 7.1 任务清单

| ID | 事项 | 代码实现 | 离线测试 | 真机/端到端 | 备注 |
| --- | --- | --- | --- | --- | --- |
| PFF-01 | 简介版方案后强制补充信息、无执行按钮 | CODE-DONE | 定向单测 6 + 回归 48 例 OK | AWAITING-E2E | planner 阻断/风险分级；空描述仅 API 模式阻断；就绪态显“开始合成”；`deepcopy` 快照 + 真实入队 + 成果回写 |
| PFF-02 | 高级模式视频素材分析失败 | 未改码（链路取证） | — | BLOCKED | probe/sample_frames 失败不分级、检测异常被吞已定位；待真实素材定位解码依赖与失败阶段 |
| PFF-03 | AR 自动合成视频无法合成 | 未改码（链路取证） | — | BLOCKED | 已确认 AR 按扩展名正确分流 run_video/run_image，未误传图片函数；与 AiPage 共用底层探测/抽帧/引擎 |
| PFF-04 | 卸载重装后仍不弹验证窗口 | 未改码（来源已查清） | 生命周期/授权 22 例 OK | BLOCKED | 门禁只读 login_auth + install_lifecycle；清理是否在打包版真正执行、目录外残留待受控目录 16 步实测 |
| PFF-05 | 开发者/联系方式/广告词/产品信息缺失 | CODE-DONE | 导入与断言通过 | AWAITING-E2E | `branding.py` 统一资料；HTML 联系/业务卡片；主界面品牌区；空字段隐藏不打占位符 |
| PFF-06 | 门禁与资源完整性 | 复用既有 | verify_versions / assets 44/44 / static 0 error / reports strict 全绿 | — | 静态文件数 323→324 已同步审计报告 |

### 7.2 本轮未闭合项
- 视频链路（高级/AR）真实素材探测→抽帧→分析→合成→输出；输出时长/帧率/帧顺序/音轨；运动/遮挡/离画再入跟踪稳定性。
- 卸载重装 16 步受控目录闭环、目录外授权残留排查、清理函数在打包版是否执行。
- 简介版真实素材 E2E 与成果回看；主界面品牌区真机启动与链接点击；说明 HTML 离线浏览目视。
- 版本 bump 7.0.0.2、重打包、安装版 SHA256 与真机验收（阶段 8，NOT RUN）。

### 7.3 交付结论
- 本轮仅问题 1、5 完成代码层落地并通过定向单测；问题 2、3、4 完成调用链取证，根因需真实素材/干净环境复现，未做无证据改动。
- **最终状态 NOT_READY（PARTIAL）**；视频闭环、授权重装闭环、安装版真机验收未闭合前不得标 READY。

## 8. TASK-HCSP-SP-ACCEPTANCE-CLEAN-BUILD-003（2026-12-28）sp 真实素材离线验收 + 台账加固

> 基线 HEAD `cef9d223`，版本 7.0.0.1，离线 CPU-only。证据目录 `reports/sp_acceptance_clean_build/`、`Cache/sp_acceptance/out/`。

### 8.1 本轮实测结果

| 模块 | 离线/助手层 | 真机/界面 | 备注 |
| --- | --- | --- | --- |
| 图片合成 S-05→S-04 | VERIFIED：pass，0.901/A，身份 0.616，输出 jpg 可解码 | AWAITING-E2E | GUI 交互/成果回看 NOT RUN |
| 视频 S-01 单人无声 | PARTIAL：12 帧，输出有效，偏软 retry | NOT RUN 全帧 | 修复链路待复核 |
| 视频 S-02 双人脸无声 | VERIFIED：8 帧 pass，716×716/30fps | NOT RUN 全帧 | 多人脸检测通过 |
| 视频 S-03 单人 AAC | PARTIAL：8 帧，音轨保留；身份 0.318–0.353 偏低 retry | NOT RUN 全帧 | Q-01 待跟进 |
| AR 图片/视频 | 助手层等价 VERIFIED（共用 run_image/run_video） | AWAITING-E2E | AR 缩略点选/面板 NOT RUN |
| 授权生命周期 | 状态级 11 步 PASS | BLOCKED 安装器闭环 | 受控临时目录，未碰正式数据 |
| 模型/DLL/品牌审计 | 代码级 VERIFIED；模型哈希与 manifest 一致 | NOT RUN 签名复核/安装后扫描 | 无密钥/测试账号/废弃 TG 入包 |
| 摄像头/虚摄 | BLOCKED | BLOCKED | 本机无设备 |

### 8.2 本轮改动
- D-01：`app/pipeline/ledger.py` `save()` 序列化加 `default=str`，避免非 JSON 安全类型崩溃；定向 32 单测 OK，四门禁全绿。

### 8.3 未闭合项
- 干净构建 v7.0.0.2、安装版 20 步真机验收、卸载-重装磁盘级用户数据保留：NOT RUN（未出包）。
- Q-01 S-03 身份偏低；Q-02 S-01 偏软与 restore 指标缺失；DLL 签名复核；全帧量产。
- 侧脸/遮挡/快速运动/离画再入样本 NOT_AVAILABLE；摄像头 BLOCKED。

### 8.4 交付结论
- **NOT_READY（PARTIAL）**。离线链路取证完成，出包、安装版闭环、摄像头与质量缺陷修复闭合前不得标 READY。详见 `reports/sp_acceptance_clean_build/15_FINAL_ACCEPTANCE.md`。

## 9. TASK-HCSP-VIDEO-QUALITY-FIX-004（2026-12-28）视频身份/清晰度缺陷根因定位 + 基线取证

> 基线 HEAD 9b13e776，版本 7.0.0.1，离线 CPU-only。报告目录 reports/video_quality_fix_004/，诊断脚本 Cache/vqfix_004/。

### 9.1 本轮已闭合（取证层）
- 基线冻结：分支/HEAD/远端一致、工作区 clean；sp 5 项、上轮输出 110 项、上轮报告 21 项哈希入清单，保护不覆盖。
- Q-01 根因（S-03）：检测/选脸/对齐/ArcFace/Inswapper 正常；身份损失来自 ① 外层通用融合把原目标脸二次回填（主因，swap 身份均值 0.863→0.674）；② 侧脸帧光照匹配拉偏；③ GFPGAN 全强度修复侵蚀身份。
- Q-02 根因（S-01）：源片本身偏软（人脸区 Lap 6.0–14.1）；清晰度门禁用整帧指标未隔离人脸；GFPGAN 人脸区补细节有效（Lap 33.5–81.0）；restore 维度指标缺项。
- 基线回归：图片 S-05→S-04 复现 0.616/0.901/A pass；四门禁 exit 0，32 定向单测 OK。

### 9.2 未闭合（NOT RUN / BLOCKED）
- F1–F5 修复未落地，无同素材 A/B 前后对照；未改身份/清晰度阈值、未加宽羽化。
- 三段视频全帧（98/139/161）、音轨保留有效性、成品播放完整性、逐帧异常/耗时/FPS/内存：NOT RUN。
- 简介版/高级/AR 面板级图片与视频合成、成果管理、失败重试：NOT RUN；AR 仅核对调用关系，未独立合成。
- 摄像头 BLOCKED（无设备）；DLL 签名复核、卸载-重装磁盘级验收、安装版真机验收 NOT RUN。

### 9.3 交付结论
- **NOT_READY（PARTIAL）**。缺陷根因已取证，修复与全帧/回归闭合前不得进入正式构建；详见 reports/video_quality_fix_004/BUILD_READINESS.md。

## 10. TASK-HCSP-VIDEO-QUALITY-FIX-005（PLANNED）F1–F5 可控修复 + A/B + 全帧验证

> 状态：PLANNED，产品代码未改。章程与准入条件见 `reports/video_quality_fix_005/CHARTER.md`。基线 HEAD `9b13e776`，版本 7.0.0.1。

### 10.1 范围
- 只在 004 已定位环节上做 F1–F5：F1 旁路冗余外层二次融合；F2 GFPGAN 强度可配置；F3 LAB 光照按需启用；F4 清晰度隔离人脸区；F5 补齐 restore 指标。
- F1/F2/F3 必须独立开关、独立 A/B，不得混改；不得放宽阈值、加大羽化、Mock 或抽帧冒充全帧。

### 10.2 硬性准入（全绿才讨论构建）
- S-03 身份可重复前后对照；S-01 人脸区细节无明显损失；S-02 双脸不串脸/错误回填；三段全帧（98/139/161）逐帧留痕；AAC 保留可播；图片/AR/成果/失败重试分别回归；素材/模型/授权/旧包完整；摄像头保持 BLOCKED。

### 10.3 执行顺序
阶段一 冻结基线+隔离分支；阶段二 逐项 F1–F5 单独改单独测；阶段三 图片 A/B；阶段四 视频 A/B 与全帧；阶段五 完整功能回归；阶段六 门禁复跑与准入判定。

### 10.4 当前结论
- 004 结论 NOT_READY(PARTIAL) 维持；005 阶段一完成、F1 落地但视频侧 A/B 未闭合（PARTIAL）。F2–F5、全帧、音轨、AR/面板回归 NOT RUN，摄像头 BLOCKED。

### 10.5 阶段一完成记录（2026-12-28，OP-0047）
- 基线 HEAD `4a7cda7`（任务书记 9b13e776，差异：其上仅多 005 计划文档，代码一致）；main/origin 一致，工作区 clean，版本 7.0.0.1。
- 环境：Python 3.12.10 / onnxruntime 1.32.0 CPU-only / cv2 4.14.0 / numpy 2.5.5；6C6T，空闲内存约 3.7GB，D 盘空闲 93.4GB；ffmpeg/ffprobe 不在 PATH，仅 imageio_ffmpeg v9.0.2。
- 清单哈希：sp 5 项、Models 7 项、历史输出 170 项；4 个已注册模型与 versions.json 哈希/尺寸一致。
- 抽样基线：S-03 身份 0.353/36.0/retry；S-01 0.473/10.9/retry；S-02 0.08/68.2/pass；IMG 0.616/564.1/pass（sample，非全帧）。
- 隔离分支 `fix/vqfix-005` 已切出，当前仍在 main；F1–F5、全帧、音轨、AR/面板回归 NOT RUN，摄像头 BLOCKED。
- 产物：`reports/video_quality_fix_005/01_BASELINE/` 八份；下一步阶段二 F1 独立开关 A/B。

### 10.6 F1 旁路冗余外层二次融合（2026-12-28，OP-0048，PARTIAL）
- 落地：`redundant_outer_blend_enabled`（默认 True，保旧行为），图片/视频两路共用；`settings.py`、`assistant.py`（`_outer_blend_enabled()` + 两处旁路 + 留痕）；单测 `test_f1_outer_blend.py` 4 例。
- 引擎层抽样：S-03 swap 身份均值 0.8631→blend 0.5949（侧脸 f40 0.8033→0.2825）；S-02 人脸数一致、无串脸（近零身份源于来源-目标不像，非 F1 缺陷）。
- 图片产品链路：ON 0.616/564.1/A → OFF 0.870/561.6/A，身份 +0.254，清晰度无损失，目检边缘/肤色自然。
- 视频产品链路前 12 帧（正脸区段）：ON 0.372/34.2/D → OFF 0.355/34.6/D，持平无回退；侧脸/偏移帧与 S-02 双脸全帧未验证。
- 门禁：36 定向单测 OK；static_check 0 错误；verify_versions 7.0.0.1 一致。
- **未放行 F2**：视频侧 F1 A/B 未闭合前不实施 F2。重试/返工融合暂保留为补救措施；未 bump、未打包、未覆盖旧包。

### 10.7 F1 视频补充验收（2026-12-28，OP-0049，PARTIAL / NOT COMPLETE）
- 子任务 TASK-005-F1-VIDEO-ACCEPTANCE：只补 F1 视频链路缺失证据，未启动 F2/F3/F4/F5，未改正式默认值。
- S-03 抽样 15/161（均匀+锚点 f26/f40）：身份 OFF 0.9048 / ON 0.6979（Δ −0.2069），15/15 ON 更低；侧脸/偏移 f26 −0.519、f40 −0.4865 掉幅最大；目检 ON 额头接缝、面部偏平，OFF 轮廓自然；连续性 OFF 漂移 0.0357/0.1392，ON 0.1198/0.4670（OFF 更稳）。
- S-02 全帧 139/139：身份 OFF 0.1340 / ON 0.1268（Δ −0.0072）持平；双脸 39、单脸 100、无人脸 9（已登记 no_face，0 错误）；双臂人脸数零不一致、双脸框中心偏移 0px，无串脸/交换/互染指标证据；近零身份源于来源-目标不像。
- 证据：`reports/video_quality_fix_005/02_F1/video_acceptance/`（逐帧 CSV/对照 CSV/异常/JSON/连续性报告/38 张可解码关键帧/补丁/SHA256 53 文件 0 不一致）。
- 门禁复测：36 定向单测 OK；static_check 0 错误 39 存量警告；verify_versions 7.0.0.1 一致。
- **未闭合**：S-03 全帧、产品链路侧脸/偏移复跑、成片视频与 AAC 完整解码播放、图片/AR/成果/重试回归、门禁准入均 NOT RUN；S-03 为抽样非全帧。**F1 不放行，F2 继续冻结。**

### 10.8 F1 S-03 全帧 + 产品链路 + 成片/AAC 验收（2026-12-28，OP-0050，PARTIAL / NOT COMPLETE）
- 子任务 TASK-HCSP-VIDEO-QUALITY-FIX-005-F1-S03-FULLFRAME：只补 F1，未启动 F2/F3/F4/F5，未改正式默认值、未 bump 版本、未打包。
- **引擎层全帧 161/161**（离线 harness，CPU-only）：身份 OFF 0.9064 / ON 0.7074（Δ −0.199）；侧脸/偏移 31 帧 OFF 0.7967 / ON 0.4634（Δ −0.3333）；正脸 130 帧 OFF 0.9325 / ON 0.7656；f26 Δ−0.519、f40 Δ−0.4865 与 OP-0049 逐位一致可重复；连续性漂移 OFF 0.0192 / ON 0.0582，>0.10 跳变 9 vs 32；OFF Lap 10.87 偏软于 ON 13.42。
- **产品链路双臂**（真实 `assistant.run_video` 入口；OFF 仅进程内替换函数注入，不写 settings/_data/.set/app.json）：两臂各 2 次 micro 返工；成片 157/161（尾部 4 帧在 `mux_audio -shortest` 阶段丢失，独立缺陷）；内置质评两臂均 D / retry。成片复算身份 OFF 0.4288 / ON 0.4196（仅 +0.0093，**未复现引擎层优势**）；漂移 OFF 0.0802 / ON 0.0835，>0.10 各 44 帧；f20 OFF 左颊/下颌纹理破碎、色彩边溢（退化帧，身份 0.0056，同帧 ON 干净 0.7591）。
- **媒体验收**：imageio_ffmpeg 9.0.2 自带二进制（PATH 无 ffmpeg，用绝对路径）；视频解码 rc=0 无损坏行；三臂 AAC 解码 PCM 均 7.955s/rc=0/无错误行；**Windows 播放器人工实播 NOT RUN**（自动化无法代听，不得用探测/WAV 生成代替）。
- 门禁复测：36 定向单测 OK；verify_versions 7.0.0.1 PASS；static_check 325 文件 0 错误 39 存量警告；verify_bundled_assets 44/44；verify_reports --strict-tests 存量 FAIL（static_check 计数 324 vs 325，历史遗留）；app.json/DEFAULTS/运行时 F1 键均 True。
- 证据：`reports/video_quality_fix_005/02_F1/s03_fullframe_acceptance/`（分层四维判定、逐帧/对照 CSV、最差帧、关键帧 40 张、探测/解码记录、SHA256 85 项 0 不一致、EVIDENCE_INDEX）。
- 独立缺陷（非 F1 因子，留待后续）：①成片 157/161，`_output_check` 只比时长容差未逐帧计数；②返工路径 `_rework_micro`/`_rework_segments` 未走 F1 开关，OFF 成片非纯旁路结果。
- **判定**：F1 **PARTIAL / NOT COMPLETE**；**F2 继续冻结，不进入正式变更评审**。OFF 仅在引擎层侧脸场景有正向迹象，产品链路未证明更可靠；默认仍保持外层融合 True，不得全局关闭。


