# HCSP 工程接管修复 · 主报告（MASTER REPORT）

> 本文件为本次完整接管的主记录，事实以磁盘真实代码、命令退出码与证据文件为准。
> 状态分级：PASS / FAIL / SKIP / BLOCKED / NOT RUN；✅ 不代表真实模型推理通过。

## 1. 项目基线

| 项 | 值 | 证据 |
| --- | --- | --- |
| 项目根目录 | `D:\A\HCSP` | 磁盘目录确认 |
| Git 分支 | `main` | `baseline_metadata.json` |
| Git 提交 | `97dc881d4ee7ca543e5c1ef7642c073b5e5e0fe6` | 同上 |
| 未提交条目 | 4（OP 日志修改 + 2 个未跟踪 Backups 目录 + 根散落） | `git status --short` |
| Python | 3.12.10（`.venv`，x64） | `.venv\Scripts\python.exe --version` |
| 操作系统 | Windows 10.0.19045.0（x64） | `[Environment]::OSVersion` |
| 显卡 | VirtualBox Graphics Adapter（CPU-only 虚拟机，无 CUDA） | Win32_VideoController |
| 磁盘可用 | D: 约 4.35 GB（基线采集时） | `Get-PSDrive D` |
| 文件总数（纳入清单） | 982；备份复制 835；模型权重 58（原位保留）；排除日志 89 | `baseline_files_sha256.csv` |
| 备份位置 | `D:\HCSP_BACKUP\HCSP_PRE_REPAIR_20261226_2139`（28.7 MB） | 同上 |
| 版本号 | `APP_VERSION=7.0.0.0`（以 `app/core/paths.py` 为准） | 待静态核对 |

### 基线目录结构（真实磁盘）
`app/ assets/ Models/ Projects/ Outputs/ Settings/ Cache/ Logs/ vendor/ docs/ installer/ packaging/ tests/ tools/ validation/ reports/ releases/ DELIVERY/ Backups/ .venv/ .tmp/`

## 2. 问题统计（P0/P1/P2/P3）

> 判定基于磁盘真实代码；明细见 `DEFECT_LIST.md`。

| 级别 | 发现 | 已修复 | 未修复/部分 | 阻塞 |
| --- | --- | --- | --- | --- |
| P0 | 1 | 0 | 1（P0-01 真机首启待人工取证） | 0 |
| P1 | 6 | 5（P1-02/03/04/05/06） | 1（P1-01 调度器页面级接线懒加载留 P2） | 0 |
| P2 | 6 | 2（P2-02/05） | 3（P2-01/03 PARTIAL，P2-06 OPEN） | 0；P2-04 判为过期 legacy（WONTFIX） |
| P3 | 3 | 0 | 3（退出码回传、legacy 目录排除门禁、文档导航） | 0 |

## 3. 实际修改内容

| 文件 | 原问题 | 修改内容 | 修改理由 | 对应测试/证据 |
| --- | --- | --- | --- | --- |
| `app/core/login_auth.py` | 激活记录无设备指纹；TOTP 可落盘；容差仅 ±30s | 固定码记录写入 MachineGuid SHA256 指纹并比对；persist 仅接受固定码、移除 TOTP 落盘/读取分支；TOTP 校验 step-2..step+2（±60s） | 满足设备绑定/动态码会话级/容差规格；防止复制记录跨设备放行 | V-004 门禁单测 12 用例 |
| `app/ui/main_window.py` | `authorized` 默认 True；授权判断前构造检测器/引擎/调度器 | 默认改 False；`detector/engine/jobs` 懒加载（`_detector/_engine/_jobs` 初值 None）；信号接线移到解锁后 `_start_runtime()` | 未授权不加载模型/不起调度器；消除不安全默认 | V-005 启动契约 3 用例 |
| `app/application/service_container.py` | shutdown 三处 `except: pass` 静默吞异常 | 改走 `note_swallowed`，清理失败可诊断 | 避免资源释放失败被掩盖 | V-007 静态警告 45→42 |
| `app/main.py` | 注释残留“独立授权对话框”过时表述 | 注释更正为内嵌登录面板；逻辑未改 | 文档与实现一致 | V-003 导入 PASS |
| `setup.bat` | 模型下载失败仍显示安装完成；无 64 位/依赖 import/pip 升级拦截 | 新增 64 位 Python 校验、pip 升级拦截、核心依赖 import 核验、env_check 退出码拦截；模型失败如实标注 | 安装失败必须显式中止并回报，不伪装成功 | V-009 依赖导入退出码 0（全新环境安装未在本机执行） |
| `requirements.txt` | cryptography 注释仍写旧 Ed25519 授权 | 更正为仅遗留管理工具可选，运行时不导入 | 依赖说明与代码一致 | 导入核对 |
| `README.md` | 旧 license.json/DPAPI 路径描述与实现不符 | 据实更正为 `Settings/app.json` + `dpapi:<base64>`（secret_store/crypt32）；入口注释同步 | 文档以真实代码为准 | 代码走查 settings/paths/secret_store |
| 根目录散落文件 | 空文件 `(3)` 与 3 个 `#` 前缀重复文档 | 归档至 `docs/archive/root-scatter/`（未删除） | 根目录整洁且不丢失用户内容 | P2-05 |
| `packaging/build_source_release.py` | 缺源码级可复现打包脚本 | 新增：排除 venv/模型权重/Settings/缓存/运行产物，生成清单与 ZIP | 在无 PyInstaller、磁盘受限下交付可由 setup.bat 重建的源码包 | V-017/V-018 |
| 测试 | 门禁/契约用例与新规则对齐 | `test_login_auth.py` 补 TOTP 不落盘/设备不匹配/±2 时段；`test_p0_startup_contracts.py` 显式 authorized=True + 未授权懒加载断言 | 测试覆盖新门禁安全语义 | V-004/V-005 |

## 4. 测试结果（分级）

> 详见 `PROJECT_REPAIR_VALIDATION.md`（V-000~V-019，含命令、退出码、证据文件）。

| 套件 | PASS | FAIL | ERR | SKIP/BLOCKED | 用例 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| unit | 33 | 0 | 0 | 7 SKIP | 396 | 真实推理用例因内存 <2500MB 跳过 |
| integration | 14 | 1 | 0 | 1 SKIP | 565 | 唯一 FAIL 为 legacy verify_v601 过期断言 |
| pipeline | 11 | 0 | 0 | 6 SKIP | 171 | 0 失败 |
| ai | 10 | 2* | 0 | 5 SKIP | 146 | *2 项为原生 teardown 崩溃、断言全过（V-013），非确定性回归 |
| regression | 2 | 1 | 0 | 13 SKIP | 92 | 唯一 FAIL 为 legacy verify_v601 |
| static_check | — | 错误 0 | — | 警告 42 | 316 文件 | 剩余 `except: pass` 已列 P2-01 |
| verify_versions / verify_reports | PASS | — | — | — | — | 7.0.0.0 一致；报告事实吻合 |

## 5. 真实功能验证

逐项结果见 VALIDATION「真实功能逐项分级」表。摘要：

- 图片合成 / 视频处理 / 本地 AI / 云端 AI / 物理摄像头 / 虚拟摄像头：**BLOCKED**（CPU-only、可用内存 <2500MB、无摄像头/OBS、未配 API Key；本机未完成端到端真实推理与出图）。
- AI 工作台 / 成果持久化：**PARTIAL / PASS（代码级）**，离屏与契约测试通过；真实任务出图/成果回读待充足环境复核。
- 启动门禁（TOTP + 固定码）：**PARTIAL**。离线代码级/契约测试通过；本机桌面真机启动已到达内嵌门禁面板（V-020，旧记录正确判失效），面板解锁、落盘后重启免登录、动态码不落盘待人工输入取证。
- 安装器 / 启动器：**PARTIAL（代码级）**，全新环境真实安装未在本机执行。

## 6. 清理记录

| 类别 | 处置 | 体量/说明 |
| --- | --- | --- |
| 归档（保留可恢复） | 根目录 4 个散落文件移至 `docs/archive/root-scatter/` | `(3` 0B + 3 个 `#` 前缀文档 |
| 不删但排除出包 | `__pycache__`（约 31.7MB）、`Cache`（14.4MB）、`Logs`、`Outputs`、`Projects`、`Backups`、`releases`、`.tmp`、`reports` | 开发目录保留以维持可运行；ZIP 打包时整体排除（V-017 已校验无混入） |
| 必须保留 | 正式源码、assets、vendor、docs、tools/tests、打包脚本、模型清单 `Models/versions.json` | 未删除任何源码/模型/DLL/ffmpeg/授权文件/用户成果/证据 |
| 个人数据排除 | `Settings/activation.json`、`Settings/app.json*`（含激活记录与 DPAPI 包装的密钥） | 不进入发布包 |

## 7. 发布包信息

| 项 | 值 |
| --- | --- |
| 包类型 | 源码基础包（source/basic package），**非** PyInstaller 离线 EXE/模型包 |
| ZIP 路径 | `D:\A\HCSP\releases\HCSP-Windows-Final-v7.0.0.0-source.zip` |
| ZIP 大小 | 20.36 MB（源码合计 25.55 MB） |
| ZIP SHA256 | `b7464169bbd3316ff3ff851bb6d6cd23e170ebb7b536e8b5730da0d7a412549f` |
| 文件数 | 734（含 MANIFEST.sha256.csv） |
| 版本 | 7.0.0.0（`app/core/paths.py`） |
| 模型分发策略 | 人脸模型与本地 AI 权重/运行时**未随包**；目标机先跑 `setup.bat` 重建虚拟环境并按模型安装/校验机制补装；包内仅含 `Models/versions.json` 清单 |
| 安装方式 | 目标机 `setup.bat`（Python 3.12 x64 → venv → 依赖 → 模型校验/安装） |
| 启动方式 | `run.bat`（图形）/ `run_console.bat`（保留完整堆栈） |
| 未包含 | `.venv`、模型权重与运行时、缓存、日志、用户成果、个人激活记录/密钥、Git 内部对象、临时调试文件 |
| 解压校验 | 全新目录解压 + `compileall` app/tools/packaging 0 错误（V-018）；本机桌面真机启动已到达门禁面板（V-020）；全新环境联网安装与业务界面交互 **未在本机执行**（V-019 BLOCKED） |

## 8. 最终结论

当前状态：**NOT_READY**。

- 门禁离线代码级与单元/契约测试通过，静态检查 0 错误；源码基础包已构建并通过解压语法校验。
- 阻断项：① 门禁面板已在真机弹出（V-020），但固定码落盘后重启免登录、动态码不落盘、解锁进入业务界面尚未人工取证；② 图片/视频/本地 AI/云端 AI/摄像头/虚摄的真实端到端链路在当前 CPU-only、内存受限、无摄像头/OBS、未配密钥环境下 BLOCKED，未完成真实出图与实测；③ 未构建 PyInstaller EXE/完整离线模型包（PyInstaller 未安装、磁盘与模型体积受限）；④ `Models/versions.json` 哈希字段为空，发布预检会 STOP。
- 解除条件：在内存充足、具备摄像头/OBS（如需实时链路）的 Windows x64 真机上完成真实推理与摄像头验收；回填模型 SHA256 并通过 `verify_bundled_assets`；如需 EXE 交付，先安装 `requirements-build.txt` 中的 PyInstaller 再跑 `build_release.py`。
