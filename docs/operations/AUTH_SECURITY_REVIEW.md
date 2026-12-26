# 授权安全外部核查对照（TASK-LICENSE-001）

> 基线：本地 HEAD，与 `origin/main` 一致。
> 环境：`.venv` Python 3.14.2 x64，Linux 离线；无外网、无密钥、无 GPU、无 libGL（Qt 离屏不可用）。
> 口径：本对照只认本地落盘代码与实跑证据。**当前正式产品已按 TASK-AUTH-LOCAL-001 重构为纯本地授权模式**：本地 TOTP 动态验证码 + 固定激活码白名单 + 本地激活记录；Ed25519 许可证已从正式启动链路摘除，`app/core/license/` 已删除，`licensing.py` 现为委托 `login_auth` 的兼容层。下表中涉及 Ed25519 的条目均属历史架构描述，已标注“架构已变更”。
> `IMPLEMENTED ≠ VERIFIED`。

## 1. 外部审查 13 项逐条复核

判定分级：
- **REAL-阻断**：本地代码确实存在，且破坏目标信任模型；
- **REAL-缺口**：本地确实缺该能力/结构；
- **部分成立**：问题在本地以另一种形式存在，或已部分修复；
- **评审陈旧**：本地未复现该问题（评审读到的是更早版本或误判）。

| # | 外部审查结论 | 本地证据（文件:行） | 判定 | 说明 |
| --- | --- | --- | --- | --- |
| 1 | TOTP 密钥仍明文保存 | `app/core/auth_config.py:18` `TOTP_SECRET_BASE32` 明文 Base32；`licensing._totp_secret_key()` 直接取用 | **REAL-阻断** | 客户端内嵌 TOTP 种子，解包可提取；目标架构中 TOTP/激活码管理应归管理端，客户端不持有。 |
| 2 | TOTP 备用密钥仍有 XOR 回退 | 活动代码无 XOR；仅注释残留于 `app/core/auth_config_tmp.py:25`、`tools/experiments/archive/.../fix_auth_config.py:20` | **评审陈旧** | 活动链路无 XOR 回退；`auth_config_tmp.py` 为待清理残留（见 D5）。 |
| 3 | 客户端仍保存 10 个激活码哈希 | `app/core/auth_config.py:37-48` `ACTIVATION_CODE_SHA256` 10 条摘要；`licensing.verify_activation_code()` 本地比对 | **REAL-阻断** | 客户端仍承担激活码校验，与“管理端签发、客户端验签”目标不一致。 |
| 4 | 客户端仍保存 LICENSE_HMAC_KEY_HEX | 活动代码无 HMAC 密钥常量；`auth_config_tmp.py:28` 仅注释 | **评审陈旧** | 未见 HMAC 签名秘密内嵌。 |
| 5 | Ed25519 签发每次自行生成临时私钥 | 应用层无 `_ed25519_sign()`；签发仅在管理端 `tools/admin/license_authority/sign_license.py:49-50`，私钥取自 `authority.priv` | **评审陈旧** | 本地不存在“每次临时生成私钥”的签发路径。 |
| 6 | 签发返回 Base64，验签用十六进制解码 | 签发 `priv.sign(material).hex()`（`sign_license.py:50`）；验签先 `bytes.fromhex()`，失败再 `b64decode` 兜底（`licensing.py:109-115`） | **评审陈旧** | 签发=hex，验签 hex 优先 + base64 兜底，编码不一致在本地不复现。建议收敛为单一编码，去掉兜底歧义。 |
| 7 | 缺公钥时回退到 HMAC 比对 | 公钥缺失/长度非法直接拒绝（`licensing.py:119-121`）；格式校验拒绝 hmac（`licensing.py:52-54`） | **评审陈旧** | 未见“无公钥→HMAC 放行”旁路。 |
| 8 | HMAC 历史兼容未做版本隔离 | 格式层即拒绝 `sig_algo == "hmac"`；`_verify_payload` 无 HMAC 分支 | **评审陈旧** | HMAC 新许可证在本地被拒；但旧 fixed_code 分支仍在（见 #9、D6）。 |
| 9 | `activate_at()` 仍调用旧激活码校验和 `_sign()` | `licensing.py:429-451` 固定码哈希校验后写入 `sig_algo=fixed_code` 的许可证；无签名 | **REAL-阻断** | 客户端可本地产出“永久授权记录”，不依赖管理端签名；属旧授权链路残留。 |
| 10 | `paths.py` 许可证仍指向 `Settings/license.dat` | `paths.py:65-66` 正式路径为 `%APPDATA%/HCSP/license/license.json`；但 `licensing._license_candidates()` 仍把 `SETTINGS_DIR/license.json` 作为首选（`licensing.py:199`），导入界面写入 `SETTINGS_DIR/license.json`（`activation_dialog.py:286`） | **部分成立** | 路径常量已迁 APPDATA；运行时查找/写入仍混用 Settings 目录，需统一到正式授权目录并复核全部读写方。 |
| 11 | 主程序授权前已 `gpu.warm_async()` / `bootstrap()` | `main.py:190-191` 预热受 `ok or shot_mode` 门禁；`main.py:198-199` `bootstrap()` 同样门禁 | **部分成立** | 这两项在本地已被门禁；但启动隔离仍有其他泄漏（见 D2、D3、D7）。 |
| 12 | 尚无可运行的独立 LicenseManager | `licensing.py` 为扁平模块；无 `licensing/` 包，缺 Manager/Validator/Storage/DeviceIdentity/Verifier 分层 | **REAL-缺口** | 与目标模块结构（阶段 C）不符；当前校验、持久化、机器指纹、失败计数混在同一模块。 |
| 13 | Service Container 在授权前已导入 | `main.py:20-23` 顶层导入 `MainWindow`、`bootstrap`、`service_container`；`service_container.py:115` 模块导入即 `ServiceContainer()` 实例化 | **REAL-阻断** | 模块导入期即拉起容器及其 5 个服务模块导入；授权检查前已有副作用面。 |

## 2. 本地新发现（外部审查未单列）

| 编号 | 问题 | 本地证据 | 级别 |
| --- | --- | --- | --- |
| D1 | **启动即 ImportError（阻断）**：`main.py:24` 从 `app.core.licensing` 导入不存在的 `ensure_licensed`；该函数实际定义在 `activation_dialog.py:312`。实跑 `import app.main` 报 `ImportError: cannot import name 'ensure_licensed'`。既有测试只导入 `app.core.licensing`，未覆盖 `app.main`，故一直未暴露。 | `app/main.py:24`；`app/core/licensing.py` 无该符号；实测 `python -c "import app.main"` 退出码 1 | **P0 阻断**：当前 `python -m app.main` 无法启动。 |
| D2 | **未授权仍构造容器与主窗口**：`main.py:221-225`，非授权非截图路径 `container=None` 后又 `ServiceContainer()`，随后无条件 `MainWindow(container=...)`。 | `app/main.py:208-225` | **REAL-阻断**：未授权链路仍实例化业务容器并构造主窗口。 |
| D3 | **后台定时器未按授权门禁**：虚拟摄像头注册 `main.py:255-263` 仅判断 `--shot`；AI 自动安装线程 `main.py:333-370` 仅判断 `shot_mode`。未授权非截图启动仍会注册 vcam、拉起 AI 安装线程。 | `app/main.py:255-263, 333-370` | **REAL-阻断**：与“未授权不初始化业务服务”不一致。 |
| D4 | **许可证写入路径不一致**：导入成功后写 `SETTINGS_DIR/license.json`，与正式 APPDATA 路径不符；读取候选顺序也以 Settings 优先。 | `activation_dialog.py:285-288`；`licensing.py:199-210` | **部分成立**：需统一正式目录并复核迁移/回退。 |
| D5 | **残留临时文件已入库**：`app/core/auth_config_tmp.py` 被 git 跟踪，且 `get_totp_secret_base32()` 引用未定义符号（导入即 NameError），属历史遗留。 | `git ls-files` 含该文件；`auth_config_tmp.py:17,22` | **P1 卫生**：应删除，避免误导入与混淆。 |
| D6 | **会话/一次性通行证旁路**：`license_status()` 在无许可证时回退 `session_verified()` 与 `consume_first_run_pass()`；TOTP 临时进入写入会话标记即可本次放行。 | `licensing.py:219-225, 255-258, 381-392`；`activation_dialog.py:259-268` | **REAL-阻断**：需明确这些旁路在目标架构中保留/废弃的边界。 |
| D7 | **签名材料覆盖字段偏少**：当前仅签 `v/product/machine/code_id/activated_at`；目标架构需覆盖 `format_version/product_id/license_id/key_id/machine_id/issued_at/license_type/features` 等安全字段，并使用规范化 JSON 序列化。 | `licensing.py:33,37-38`；`sign_license.py:23,26-27` | **REAL-缺口**：字段集与规范化序列化待扩展。 |

## 3. 已确认安全的部分（避免重复整改）

- 管理端私钥 `tools/admin/license_authority/authority.priv` 已被 `.gitignore:104` 忽略、**未被 git 跟踪**（`git ls-files tools/admin/` 仅含 `keygen.py`、`sign_license.py`）。
- 打包清单 `packaging/app.spec` 仅 `collect_submodules("app")` 与显式 `datas`，**不收集 `tools/`**；管理端脚本与私钥不进入客户端 PYZ。
- 验签只使用内嵌信任锚公钥，忽略载荷自带公钥（`licensing.py:119-125`）。
- 失败计数/锁定跨进程持久化（5 次 / 300s）已有实现与契约测试。
- HMAC/裸签新许可证在格式层被拒（`test_p0_startup_contracts.py::test_hmac_legacy_payload_rejected`）。

## 4. 目标架构与阶段映射（待确认后开工）

| 阶段 | 目标 | 本地现状 | 主要影响面 | 风险/依赖 |
| --- | --- | --- | --- | --- |
| A 清除旧授权秘密 | 移除客户端 TOTP 种子、激活码哈希、fixed_code 签发、本地 TOTP 校验 | #1、#3、#9、D6 | `auth_config.py`、`licensing.py`、`activation_dialog.py`、`installer/app_installer.py`、相关验证脚本 | 删除客户端校验后，安装器必须改走“导入管理端许可证”；需先准备测试许可证。 |
| B 真正签发/验签体系 | 独立管理端私钥、客户端固定公钥、许可证版本/key_id/设备绑定、全字段签名、新旧格式隔离 | #5、#7、#8、D7 | `tools/admin/license_authority/`、`licensing.py` 载荷与签名材料 | 旧许可证不能因 HMAC/fixed_code 通过而自动视为可信；需明确历史格式处置。 |
| C 授权模块拆分 | LicenseManager / Validator / Storage / DeviceIdentity / Models / Verifier | #12 | 新建 `app/core/licensing/` 包，`licensing.py` 退为兼容层 | 优先复用现有 `machine_code`、失败计数、持久化逻辑，不重复造模块。 |
| D 启动流程隔离 | 最小启动 → 许可证检查 → 导入界面 → 授权后才初始化 GPU/容器/调度/摄像头/AI | #13、D1、D2、D3、D4 | `app/main.py`、`service_container.py`、`activation_dialog.py` | 顶层副作用导入需延迟；`--shot` 开发旁路必须与正式发行版隔离。 |
| E 自动化测试 | 正确公钥/错公钥/错设备/错产品/改签名/未知版本/未知 key_id/HMAC 降级/无公钥/损坏文件/启动隔离/状态持久化 | 现有仅契约与 HMAC 拒绝用例 | `tests/unit/test_licensing.py`、`tests/integration/test_license_startup.py`（新） | 需可注入测试许可证目录与测试设备指纹，避免污染真实用户数据。 |
| F Windows CPU-only 真机验收 | 首启未授权→导入有效许可证→重启→断网→损坏/错设备拒绝→发行包秘密扫描 | 无摄像头/外网/密钥，当前 BLOCKED | 受控测试账户或 `HCSP_HOME` 隔离目录 | 发行包扫描需覆盖源码、`.spec`、解压后目录与 ZIP。 |

## 5. 待决策项（开工前需明确）

1. **旧许可证兼容**：现存 fixed_code / first_run.pass / session_verified 是否允许在过渡期内继续放行，还是一律要求管理端重新签发 Ed25519 许可证？
2. **安装器形态**：`installer/app_installer.py` 是否随客户端打包？若随包，其本地激活码/TOTP 校验必须一并移除；若独立，需明确边界。
3. **测试许可证目录**：E/F 阶段使用 `HCSP_HOME` 隔离目录还是独立 Windows 测试账户，避免触碰真实 `%APPDATA%` 授权文件。
4. **D1 启动阻断**：是否先单独修掉 `main.py:24` 的失效导入以恢复可启动状态，再进入 A 阶段（建议先修，最小改动）。

## 6. 复核命令（可复跑）

```powershell
cd D:\A\HCSP
& "C:\Program Files\Git\cmd\git.exe" status --short --branch
& "C:\Program Files\Git\cmd\git.exe" rev-parse HEAD
.venv\Scripts\python.exe -c "import app.main"            # 当前预期：ImportError（D1）
.venv\Scripts\python.exe -m unittest tests.integration.test_p0_startup_contracts -v
```
