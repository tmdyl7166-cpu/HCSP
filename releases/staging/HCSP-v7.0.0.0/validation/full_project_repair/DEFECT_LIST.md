# HCSP 缺陷清单（阶段 2-3）

> 判定基于磁盘真实代码；严重程度 P0 启动失败/授权绕过/数据损坏/严重安全，P1 核心功能不能运行，P2 不完整/不一致，P3 性能/体验/文档/结构。
> 证据命令见 `PROJECT_REPAIR_VALIDATION.md`。状态：OPEN / FIXED / BLOCKED / WONTFIX。

## P0

| ID | 模块 | 文件 | 问题 | 严重程度 | 修复方式 | 验证方式 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P0-01 | 启动/门禁 | app/main.py, app/ui/main_window.py | 真机首启门禁面板是否正常显示、解锁后能否进入业务界面。 | P0 | 真机启动到达内嵌门禁面板（V-020，进程存活、旧记录正确判失效）；解锁链路与重启免登录待人工输入取证。 | run_console/真机启动 + 面板交互 | PARTIAL（面板已弹出；解锁/重启免登录待取证） |

## P1

| ID | 模块 | 文件 | 问题 | 严重程度 | 修复方式 | 验证方式 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P1-01 | 门禁前置初始化 | app/ui/main_window.py:147-149 | `__init__` 在授权判断前构造 `FaceDetector()`（加载 YuNet/Caffe）、`image_service.engine`（SwapEngine）、`scheduler`（JobScheduler + VramMonitor 线程），违反“未授权不初始化 AI 模型/任务调度器”。 | P1 | 检测器/引擎已改为懒加载；调度器受多页面构造期信号接线耦合，仍单例化（构造不加载模型、不入队任务）。 | P0 契约测试：未授权时 `_detector/_engine` 为 None | PARTIAL（调度器接线懒加载留 P2） |
| P1-02 | 设备绑定 | app/core/login_auth.py | 激活记录不含机器指纹；复制记录到其他设备可直接放行，不满足“当前设备绑定/设备不匹配拒绝”。 | P1 | 记录写入 Windows MachineGuid 的 SHA256 指纹；读取时比对，缺失/不匹配判失效。 | 单测：换指纹记录拒绝；损坏记录拒绝 | FIXED |
| P1-03 | TOTP 落盘残留 | app/core/login_auth.py:148-149,136-137 | `persist_activation` 接受 TOTP 并写 totp 记录，`has_persisted_activation` 接受 totp 记录，与“动态码仅会话、不落盘”定型冲突。 | P1 | persist 仅接受固定码；移除 totp 记录写入与读取分支。 | 单测：TOTP 通过后不落盘、重启不认 | FIXED |
| P1-04 | TOTP 容差 | app/core/login_auth.py:99 | 当前容差 ±1 时段（±30s），规格要求 ±60s。 | P1 | 校验 step-2..step+2。 | 单测：前后各 2 时段可过、3 时段拒绝 | FIXED |
| P1-05 | 不安全默认 | app/ui/main_window.py:134 | `authorized: bool = True` 为不安全默认；调用方漏传即放行。 | P1 | 默认改为 False，主流程显式传入 persisted。 | 契约测试：默认未授权 | FIXED |
| P1-06 | 安装器 | setup.bat | 模型下载失败不阻断仍显示“安装完成”；未核验关键依赖 import；无 64 位 Python 校验；pip 升级失败未拦截；无安装报告。 | P1 | 新增 64 位校验、pip 升级拦截、核心依赖 import 核验；env_check 退出码拦截；模型失败如实标注；环境检测报告落盘。 | 导入核验命令退出码 0；静态走查 | FIXED |

## P2

| ID | 模块 | 文件 | 问题 | 严重程度 | 修复方式 | 验证方式 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P2-01 | 异常吞噬 | 42 处 `except: pass`（static_check.md） | 资源释放/服务/摄像头/成果路径中静默吞异常，失败不可诊断。 | P2 | 服务容器 shutdown 三处已改 `note_swallowed`；其余逐处判定。 | static_check 警告数回落 | PARTIAL |
| P2-06 | 模型哈希登记 | Models/versions.json | 各模型 `sha256` 字段为空；发布预检 `verify_bundled_assets` 会因此 STOP。完整性清单已在 validation 侧登记（V-016），但 versions.json 未回填。 | P2 | 用 `tools/model_management/stamp_model_hashes.py` 回填真实 SHA256；模型真实加载测试需在内存充足环境执行。 | 预检通过 + 加载测试 | OPEN |
| P2-02 | 依赖注释 | requirements.txt:11-12 | 注释仍写“离线授权 Ed25519 签名验签”；cryptography 仅遗留工具 `tools/licensing/write_license.py` 使用，运行时不导入。 | P2 | 更正注释，标明 cryptography 仅遗留管理工具可选。 | 导入核对 | FIXED |
| P2-03 | 文档不一致 | README.md | 旧描述写 `APPDATA\HCSP\license\license.json` / DPAPI 存密钥；实际为 `Settings\app.json`（密钥 `dpapi:<base64>`，secret_store.crypt32），激活记录 `Settings\activation.json`。 | P2 | 据实更正存储路径、DPAPI 实现与 main 入口注释；README 剩余重复状态表归 P3 结构整理。 | 文档走查 + secret_store/settings/paths 代码核对 | PARTIAL（路径/实现已对齐；重复章节留 P3） |
| P2-04 | 历史校验脚本 | tools/verification/legacy/v6/_verify_v601.py | integration FAIL：6 个 2:3 竖版比例断言 FAIL（实测 1.5=3:2 横版）。 | P2 | 对照 media_view.py：当前 fill 模式画布铺满容器、按窗口横版呈现，属有意设计；旧 v6 竖版 2:3 断言过期。脚本保留不删，建议 legacy/archive 目录排除出主门禁（P3-02）。 | 直接运行脚本定位 6 处 FAIL + 代码走查 fill 模式 | WONTFIX（过期 legacy 断言，非当前回归） |
| P2-05 | 根目录散落 | `(3`、`#发布说明.md`、`#最终落地声明.md`、`#逻辑设计说明书.md` | 空文件与 `#` 前缀重复文档散落根目录；代码/脚本无路径引用。 | P2 | 归档至 `docs/archive/root-scatter/`（未删除）；正式同名文档保留根目录。 | 根目录清单 + 归档目录核对 | FIXED |

## P3

| ID | 模块 | 文件 | 问题 | 严重程度 | 修复方式 | 验证方式 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P3-01 | 启动器退出码 | run.bat:14 | `start`  detached，子进程退出码未回传。 | P3 | 记录为已知限制；必要时 console 模式回传退出码。 | 走查 | OPEN |
| P3-02 | 扫描范围 | tools/experiments/archive、tools/verification/legacy | 历史脚本计入静态扫描产生警告。 | P3 | 归档目录排除出质量门禁。 | 扫描清单 | OPEN |
| P3-03 | 文档导航 | docs/ | 状态标记与代码需逐项对齐。 | P3 | 阶段 11 统一清理。 | 文档走查 | OPEN |

## 基线测试结果（阶段 2 采集）

- unit：40 项，33 PASS / 0 FAIL / 0 ERR / 7 SKIP（内存 <2500MB 真实推理），396 用例。
- integration：16 项，14 PASS / 1 FAIL（legacy verify_v601，过期断言）/ 0 ERR / 1 SKIP（smoke_test 内存），565 用例。
- pipeline：17 项，11 PASS / 0 FAIL / 0 ERR / 6 SKIP，171 用例。
- ai：16 项，10 PASS / 2 项 runner 计 FAIL（原生 teardown 崩溃，断言全过，见 V-013）/ 5 SKIP，146 用例。
- regression：16 项，2 PASS / 1 FAIL（legacy verify_v601）/ 13 SKIP，92 用例。
- static_check：316 文件，错误 0，警告 42（均为 except: pass）。
- verify_versions：PASS，7.0.0.0 一致；verify_reports：PASS。
