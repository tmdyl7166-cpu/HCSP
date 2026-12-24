# 第三阶段：授权系统与安全验收报告（WIN-003 · P0）

- 验收时间：2026-12-24（UTC+8）
- 工程根：`D:\A\HCSP`；基线 HEAD `e78c4fd`；Python 3.12.10 x64（`.venv`）
- 验收目标：把授权验证链在密码学层面闭合，核验签名校验是否真正参与授权决策，而不只是界面显示"已激活"。
- 证据文件：`license_backend_probe.json`（签名/篡改/TOTP/锁定/固定码探针）、`license_lifecycle_probe.json`（安装器写入→运行时读取→通行证→卸载清除生命周期探针）

## 0. 结论摘要

| 验收面 | 结论 | 证据 |
| --- | --- | --- |
| Ed25519 签名是否真正参与授权判断 | **是**：`license_status → _read_license → _verify_payload → _ed25519_verify`，验签失败一律拒绝；不再只做格式/字段检查 | `app/core/licensing.py` `_verify_payload` / `_ed25519_verify`；`license_backend_probe.json` → `valid_signed` / `tampered_*` / `wrong_signature` |
| 客户端只含公钥、私钥不进客户端 | **是**：内嵌信任锚为公钥 hex；私钥仅存管理端 `tools/admin/license_authority/authority.priv`（gitignore 忽略，打包清单只收集 `app` 包） | `app/core/auth_config.py`；`packaging/app.spec`、`packaging/app_onedir.spec`；`.gitignore:91-92` |
| 旧 HMAC / 裸签格式旁路 | **已封堵**：`hmac`、`plain` 等非 Ed25519/固定码算法在格式层即拒绝 | `license_backend_probe.json` → `hmac_rejected` / `unknown_algo` |
| 机器码绑定 | **是**：许可证 `machine` 与本机指纹不一致即拒绝；通行证同样绑定本机 | `license_backend_probe.json` → `machine_mismatch`、`tampered_machine`；`license_lifecycle_probe.json` → `pass_machine_mismatch_rejected` |
| 篡改字段拒绝（产品/机器/激活时间/版本/码 ID） | **是**：任一签名材料被改，Ed25519 验签失败 | `license_backend_probe.json` → `tampered_product` / `tampered_machine` / `tampered_code_id` / `tampered_activated_at` / `tampered_v` |
| 自签伪造（攻击者自带密钥对 + 自带公钥） | **拒绝**：客户端忽略载荷内 `ed25519_pubkey`，只认内嵌信任锚 | `license_backend_probe.json` → `attacker_own_keypair` / `forged_pubkey_ignored` |
| TOTP 有效期 | **是**：RFC6238 HMAC-SHA1，30 秒周期、6 位；±1 窗口容忍时钟偏移，更早窗口拒绝 | `license_backend_probe.json` → `totp` |
| 连续失败锁定 | **是**：第 5 次失败锁定 300 秒；锁定窗口内继续尝试保持锁定、不累计计数；清零后解锁 | `license_backend_probe.json` → `lockout`（`locked_at_5=true`、`left=299`、`after_clear=true`） |
| 导入失败不破坏存量授权 | **是**：坏文件被拒后，已有合法许可证仍可读；安装器失败按快照回滚 | `license_lifecycle_probe.json` → `bad_import_rejected` / `existing_license_intact_after_bad_import` |
| 安装器写入 → 运行时读取同一授权 | **是**：安装目录 `Settings/license.json` 与运行时 `SETTINGS_DIR` 同目录；目录入参自动展开 | `license_lifecycle_probe.json` → `installer_activate_written` / `installer_reread_ok` / `runtime_reads_installed_license` |
| 卸载后按策略清除授权 | **是**：许可证（json/dat）与一次性通行证均被删除，无残留 | `license_lifecycle_probe.json` → `uninstall_clears_license` / `uninstall_no_auth_leftover` |
| 固定激活码 | **10 个全部内嵌（仅存 SHA-256 摘要）、归一化后校验通过**；明文不入库 | `auth_config.ACTIVATION_CODE_SHA256`；`license_backend_probe.json` → `activation_codes` |

> 判定：**Ed25519 机器绑定通道在密码学层面闭合；TOTP 通道与锁定/生命周期行为实测通过。** 残留边界与未执行项见 §6，不得在未补测前对外打包发布。

## 1. 本次变更文件

| 文件 | 变更 | 说明 |
| --- | --- | --- |
| `app/core/licensing.py` | 修改 | 重写授权链：公钥锚定 Ed25519 验签、机器码绑定、TOTP/固定码/锁定/安装器写删全套公共接口；许可证查找目录与安装器对齐；通行证按文件 + 机器绑定单次消费；锁定窗口内短路保持锁定 |
| `app/core/auth_config.py` | 修改 | 内嵌 TOTP Base32 种子、Ed25519 公钥 hex、10 个固定码 SHA-256 摘要；写明离线安全边界 |
| `app/ui/activation_dialog.py` | 修改 | 修复孤儿控件引用与缺失的 `_temporary`；导入改为校验所选文件并落到 `Settings/license.json`；移除对话框内自嵌公钥的失效 Ed25519 回退分支 |
| `installer/app_installer.py` | 修改 | 授权快照清单补 `license.json`；纯升级（无新门禁）保留既有授权，仅在携带新门禁时重置；失败按快照回滚 |
| `tests/integration/test_p0_startup_contracts.py` | 修改 | 旧 HMAC 载荷"应通过"用例改为"应拒绝"；许可证目录重定向到临时目录 |
| `requirements.txt` | 修改 | 登记运行时依赖 `cryptography==51.0.1` |
| `tools/admin/license_authority/keygen.py` | 新增 | 管理端首次生成 Ed25519 密钥对（私钥 0600 权限），仅管理端使用 |
| `tools/admin/license_authority/sign_license.py` | 新增 | 用管理端私钥签发机器绑定 license.json；签名材料与客户端一致 |
| `.gitignore` | 修改 | 忽略 `tools/admin/**/*.priv` 与 `tools/admin/**/authority.*` |

## 2. 信任模型与密钥边界

- **客户端信任锚**：`auth_config.LICENSE_ED25519_PUBKEY_HEX`（32 字节公钥 hex），与 `tools/admin/license_authority/authority.pub` 实测一致（探针 `PUBKEY_MATCH=True`）。
- **私钥位置**：`tools/admin/license_authority/authority.priv`，不进入 `app/` 源码包；两份 `.spec` 的 `hiddenimports` 仅 `collect_submodules("app")`，`datas` 不含 `tools/`，私钥不会被 PyInstaller 收集。
- **验签材料**：`v|product|machine|code_id|activated_at`（`SIG_FIELDS`），与签发工具 `sign_license.py` 完全一致；签名长度必须为 64 字节 Ed25519 签名，公钥缺失/长度错误一律拒绝。
- **载荷公钥被忽略**：`_ed25519_verify` 不读取 `payload.ed25519_pubkey`，攻击者无法在许可证里自带公钥再自签通过。

## 3. 许可证基本功能逐项实测

探针：`.tmp/probe_licensing2.py`，本机机器码 `791d4f9b…b3`（仅供本机定位，非跨机常量）。

| # | 验收项 | 期望 | 实测结果 | 证据 |
| --- | --- | --- | --- | --- |
| 1 | 无许可证文件 | 拒绝 | 拒绝（"未检测到许可证"） | `test_no_license_file`；`license_status()` 无候选文件 |
| 2 | 正确签名许可证 | 接受 | 接受（"Ed25519 签名验证通过"） | `valid_signed.ok=true` |
| 3 | 错误签名 | 拒绝 | 拒绝（签名长度/验签失败） | `wrong_signature.ok=false` |
| 4 | 许可证 JSON 损坏 | 拒绝 | 拒绝（JSON 解析失败） | `test_corrupted_license_file`；`license_lifecycle_probe.json` → `bad_import_rejected` |
| 5 | 缺少必要字段 | 拒绝 | 拒绝（"缺少必要字段: code_id"） | `missing_field.ok=false`；`test_missing_required_fields` |
| 6 | 机器码不匹配 | 拒绝 | 拒绝（"机器码不匹配：许可证不属于本机"） | `machine_mismatch.ok=false`、`tampered_machine.ok=false` |
| 7 | 签名被修改 | 拒绝 | 拒绝（Ed25519 验签失败） | `wrong_signature.ok=false` |
| 8 | 激活时间被修改 | 拒绝 | 拒绝（验签失败） | `tampered_activated_at.ok=false` |
| 9 | 产品编号被修改 | 拒绝 | 拒绝（验签失败） | `tampered_product.ok=false` |
| 10 | 版本/码 ID 被修改 | 拒绝 | 拒绝（验签失败） | `tampered_v.ok=false`、`tampered_code_id.ok=false` |
| 11 | 攻击者自有密钥对自签 | 拒绝 | 拒绝（信任锚校验失败） | `attacker_own_keypair.ok=false` |
| 12 | 固定激活码有效（含小写/连字符） | 接受 | 接受；10 个码全部通过，非法格式/错误码拒绝 | `activation_codes`；`fixed_code_record.ok=true` / `fixed_code_bad_hash.ok=false` |

## 4. 安全机制实测

### 4.1 公钥与私钥

- `app/` 全包检索：无 `PRIVATE`/私钥字段/私钥 hex 落盘；仅 `auth_config.py` 内嵌公钥与种子/摘要。
- 私钥文件 `.priv` 被 `.gitignore` 忽略；打包规格不收集 `tools/`。

### 4.2 Ed25519 真正参与决策

`_verify_payload` 顺序：格式/字段 → 机器码比对 → 按 `sig_algo` 分流：`ed25519` 走信任锚验签；`fixed_code` 走内嵌摘要比对；其余算法拒绝。验签失败不会被后续分支兜底放过。

### 4.3 旧格式旁路封堵

- `sig_algo=hmac`（历史格式）→ `hmac_rejected.ok=false`："不受支持的签名算法: hmac - 新许可证必须使用 Ed25519"。
- `sig_algo=plain`（裸签）→ `unknown_algo.ok=false`。

### 4.4 TOTP

- 种子长度 32（Base32，20 字节）；当前窗口码通过；6 位纯数字以外的格式拒绝；错误码拒绝；5 个周期前的旧码在 ±1 窗口下拒绝。
- 容忍窗口：前后各 1 个 30 秒周期（`verify_totp(window=1)`），用于吸收客户端时钟小幅偏移。

### 4.5 失败计数与锁定

| 第 n 次失败 | 锁定 | 剩余锁定秒 | 失败计数 |
| --- | --- | --- | --- |
| 1 | 否 | 0 | 1 |
| 2 | 否 | 0 | 2 |
| 3 | 否 | 0 | 3 |
| 4 | 否 | 0 | 4 |
| 5 | **是** | 299 | 0（清零，写入锁定截止时间） |
| 6（窗口内再试） | **是** | 299 | 0（保持锁定，不再累计） |

- 阈值 `MAX_FAILED_ATTEMPTS=5`，锁定 `LOCKOUT_SECONDS=300`（5 分钟）。
- 计数与锁定截止时间持久化到 `Settings/app.json`（`license_fail_count` / `license_locked_until`），重启进程后按持久化值恢复；`clear_failures()` 清零后 `locked_seconds()=0`。

### 4.6 导入失败不破坏存量授权

已有合法 `license.json` 时，导入一个损坏文件被拒；重新读取存量许可证仍通过（`existing_license_intact_after_bad_import.assertion_pass=true`）。安装器侧在拷贝前快照 `license.json/license.dat/license.tmp/first_run.pass`，门禁失败按快照回滚。

## 5. 安装器与应用授权一致性

探针：`.tmp/probe_lifecycle.py`（临时目录，结束还原 `app.json`）。

| # | 验收项 | 实测 | 证据 |
| --- | --- | --- | --- |
| 1 | 安装器永久码写入后同目录重读 | 通过（`固定激活码校验通过`） | `installer_activate_written` / `installer_reread_ok` |
| 2 | 运行时读取安装目录同一份授权 | 通过（`SETTINGS_DIR` 指向安装目录/Settings） | `runtime_reads_installed_license` |
| 3 | 坏许可证导入失败，存量授权保留 | 通过 | `bad_import_rejected` / `existing_license_intact_after_bad_import` |
| 4 | 一次性通行证首次消费通过、重复消费拒绝 | 通过（`first=True second=False`） | `first_run_pass_consumed_once` |
| 5 | 通行证机器不符拒绝 | 通过（`consumed=False`） | `pass_machine_mismatch_rejected` |
| 6 | 卸载清除许可证与通行证 | 通过（无 json/dat/pass 残留） | `uninstall_clears_license` / `uninstall_no_auth_leftover` |
| 7 | 纯升级保留既有授权 | 代码路径：无新门禁（`gate=None`）不调用 `delete_license_at`，保留存量；**未在实机安装器端到端跑通**，见 §6 | `installer/app_installer.py` install() 门禁分支 |

## 6. 残留风险与未执行项（如实标注）

1. **固定码离线摘要通道的理论可伪造性（P3 残留）**：`fixed_code` 通道只校验内嵌 SHA-256 摘要与机器码，不依赖管理端私钥。解包客户端可提取摘要列表，在本机构造一份 `sig_algo=fixed_code` 的许可证。摘要不可逆、不能反推 20 位码明文，抬高了随手破解门槛，但离线方案无法在客户端侧完全杜绝逆向者自行拼包。强通道为 Ed25519 机器绑定许可证；若要求固定码通道同样不可拼包，需要在激活环节接入管理端在线/私钥签发流程（当前离线模型不具备）。
2. **真机打包 EXE 未验证**：本轮未执行 PyInstaller 打包，`cryptography` 的 CFFI 后端是否被 `packaging/*.spec` 自动收集，需在出包后于干净目录做一次启动验签实测。
3. **安装器端到端未实机跑**：安装器 UI/CLI 的 TOTP 与固定码门禁、快照回滚、升级保留仅做了模块级探针与静态走查；未在真实安装目录完成"安装→启动→升级→卸载"全流程。
4. **跨机迁移场景**：机器码取自注册表 MachineGuid + 主机名 + CPU 型号哈希；换机后许可证/通行证会因机器不符拒绝，属预期行为，但未在第二台机器实测。
5. **TOTP 时钟偏移**：仅验证了 ±1 窗口；客户端时间偏差超过 30 秒时动态码会失败，需用户校正系统时间。

## 7. 复现命令

```powershell
cd D:\A\HCSP
# 后端授权链路探针（签名/篡改/TOTP/锁定/固定码）
.venv\Scripts\python.exe .tmp\probe_licensing2.py
# 生命周期/安装器一致性探针
.venv\Scripts\python.exe .tmp\probe_lifecycle.py
# P0 启动契约与安装器安全回归
.venv\Scripts\python.exe -m unittest tests.integration.test_p0_startup_contracts tests.acceptance.test_installer_safety
# 静态门禁（错误 0；警告为存量 except:pass，未新增授权相关告警）
.venv\Scripts\python.exe -m tools.quality_gates.static_check
# 管理端签发一张本机许可证并回验（需私钥存在于 tools/admin/license_authority/）
.venv\Scripts\python.exe tools/admin/license_authority/sign_license.py --machine <machine_code> --code-id E2E-001 --out .tmp/e2e_license.json
.venv\Scripts\python.exe -c "from app.core import licensing; print(licensing.license_status_at('.tmp/e2e_license.json'))"
```

## 8. 证据清单

- `license_backend_probe.json`：16 个公共符号存在性；15 个签名/篡改/旁路用例；TOTP 4 项；锁定 6 步序列；固定码归一化与校验；安装器模块可导入。
- `license_lifecycle_probe.json`：10 个生命周期/一致性断言（写入、重读、运行时同读、坏导入不破坏存量、通行证单次消费与机器绑定、卸载清除、无残留）。
