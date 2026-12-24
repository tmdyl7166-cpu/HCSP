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
| LIC-005 | 清除客户端旧秘密：明文 TOTP 种子、XOR 备用密钥、HMAC 秘密、激活码哈希；下线本地 TOTP/固定码签发与校验 | NOT_STARTED | NOT TESTED | 耦合点：`auth_config.py`、`licensing.py`、`activation_dialog.py`、`installer/app_installer.py`、遗留 `auth_config_tmp.py` |
| LIC-006 | 激活界面整改：移除固定激活码/TOTP 本地验证与本地签发；改为导入许可证、显示验签状态/产品/设备绑定/类型/错误原因；接真实 LicenseManager，不模拟成功 | NOT_STARTED | NOT TESTED | 依赖 LIC-002/004 |
| LIC-007 | 启动流程隔离：最小启动 → 许可证检查 → 导入窗 → 授权后才 bootstrap/容器/GPU/模型/摄像头/调度；清理顶层副作用导入；隔离 `--shot` 开发旁路 | NOT_STARTED | NOT TESTED | 耦合点：`app/main.py`、`bootstrap.py`、`service_container.py`、`main_window.py`；D1 启动 ImportError 待修 |
| LIC-008 | 自动化测试：正确/错误公钥、篡改 machine/product/license_id/features、未知版本、未知 key_id、HMAC 拒绝、缺公钥拒绝、损坏文件、原子写入、迁移边界、未授权不建业务服务、授权启动、重启读取、离线、设备绑定 | PARTIAL（验签/持久化 13 例离线通过） | BLOCKED | 已覆盖验签/篡改/拒绝/原子写/重启读取/设备绑定模拟；未覆盖：启动隔离集成测试、真实离线重启、二机设备绑定；测试密钥临时生成 |
| LIC-009 | Windows CPU-only 真机验收：首启未授权→导入有效许可证→验签→保存→退出→重启→断网启动→损坏拒绝→第二台设备拒绝；独立测试账户/隔离目录 | BLOCKED | BLOCKED | 依赖 LIC-002～008 落地；当前无第二台 Windows 设备，设备绑定用可注入指纹模拟 |
| LIC-010 | 发行包安全扫描：源码/打包配置/发行目录排查 TOTP、XOR、HMAC、激活码哈希、Ed25519 私钥、管理端文件、测试密钥、测试许可证；管理端私钥与工具不入客户端包 | BLOCKED | BLOCKED | 依赖打包产物；当前未出包 |

## 2. 本轮范围与未完成事项

- 本轮**不**将 TASK-LICENSE-001 标记 COMPLETE。
- 尚未完成：旧秘密清除（LIC-005）、界面与启动隔离（LIC-006/007）、真机验收（LIC-009）、发行包扫描（LIC-010）。
- 阻塞原因：部分项需要受控测试环境、第二台设备或最终打包产物；离线环境下以可注入指纹/临时目录完成对应单元与集成断言。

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

