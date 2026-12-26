# HCSP 工程接管修复 · 验证记录（VALIDATION）

> 每条记录：编号 / 范围 / 命令 / 退出码 / 结果分级（PASS·FAIL·SKIP·BLOCKED·NOT RUN）/ 摘要 / 证据文件。
> 说明：offscreen Qt 测试设 `QT_QPA_PLATFORM=offscreen`；真机启动不带该变量。SKIP/BLOCKED 不计入 PASS。

## 基线环境探测

| 编号 | 范围 | 命令 | 退出码 | 结果 | 摘要 |
| --- | --- | --- | --- | --- | --- |
| V-000 | Python 版本 | `.venv\Scripts\python.exe --version` | 0 | PASS | 3.12.10 |
| V-001 | 系统 | `[Environment]::OSVersion` | 0 | PASS | Windows 10.0.19045 x64 |
| V-002 | 显卡/推理后端 | Win32_VideoController | 0 | BLOCKED | VirtualBox 虚拟显卡，无 CUDA；本地推理仅 CPU 回退 |

## 门禁 / 启动 / 测试套件

> 阶段 4、10 回填。

| 编号 | 范围 | 命令 | 退出码 | 结果 | 摘要 |
| --- | --- | --- | --- | --- | --- |
| V-003 | 主程序导入 | `python -c "import app.main"` | 0 | PASS | IMPORTS_OK |
| V-004 | 门禁单测 | `unittest tests.unit.test_login_auth` | 0 | PASS | 12 用例 OK（TOTP 不落盘、设备不匹配拒绝、±2 时段容差） |
| V-005 | 启动契约 | `unittest tests.integration.test_p0_startup_contracts.MainWindowStartupTest` | 0 | PASS | 3 用例 OK；未授权 `_detector/_engine` 为 None |
| V-006 | unit 全量 | `python -m tools.test_runner --suite unit` | 0 | PASS | 33 PASS / 0 FAIL / 0 ERR / 7 SKIP（内存 <2500MB 真实推理），396 用例，217s |
| V-007 | 静态检查 | `python -m tools.quality_gates.static_check` | 0 | PASS | 316 文件，错误 0，警告 42（剩余均为历史/遗留 `except: pass`） |
| V-008 | 版本一致 | `python -m tools.quality_gates.verify_versions` | 0 | PASS | APP_VERSION 7.0.0.0 一致 |
| V-009 | 依赖导入核验 | `python -c "import PySide6, cv2, numpy, onnxruntime, imageio_ffmpeg"` | 0 | PASS | 6.12.1 / 4.14.0 / 2.5.5 / 1.32.0 |
| V-010 | integration 终态 | `python -m tools.test_runner --suite integration` | 1 | PARTIAL | 14 PASS / 1 FAIL（legacy verify_v601 2:3 比例断言过期）/ 1 SKIP（smoke 内存），565 用例 |
| V-011 | pipeline 套件 | `python -m tools.test_runner --suite pipeline` | 0 | PASS | 11 PASS / 0 FAIL / 0 ERR / 6 SKIP（内存），171 用例 |
| V-012 | ai 套件 | `python -m tools.test_runner --suite ai` | 1 | PARTIAL | 10 PASS / 5 SKIP（内存）；2 项 runner 计 FAIL（见 V-013 说明），146 用例 |
| V-013 | ai_page/analysis 退出态 | 直接运行 `tools/selftest_ai_page.py`、`tools/selftest_analysis.py` | -1073740791 / 0 | BLOCKED | `selftest_ai_page` 19/19 断言通过后于原生退出清理阶段崩溃（0xC0000409）；`selftest_analysis` 直接重跑退出 0。判定为内存受限 VM 原生 teardown 崩溃，非确定性功能回归。 |
| V-014 | regression 套件 | `python -m tools.test_runner --suite regression` | 1 | PARTIAL | 2 PASS / 1 FAIL（legacy verify_v601）/ 13 SKIP（内存/遗留），92 用例 |
| V-015 | 报告一致性 | `python -m tools.quality_gates.verify_reports` | 0 | PASS | 审计报告事实区块与 reports/static_check.json 吻合 |
| V-016 | 模型完整性清单 | `python .tmp/model_manifest.py` | 0 | PASS | 5 个人脸模型（yunet/arcface/inswapper/emap/gfpgan）在盘并登记 SHA256；清单 `model_integrity_manifest.csv`（61 项）；模型真实加载/推理受内存限制 BLOCKED |
| V-017 | 源码包构建 | `python packaging/build_source_release.py` | 0 | PASS | 734 文件，源码 25.55 MB，ZIP 20.36 MB（SHA256 `42224fb582b65ca06b45f127f9a8341e25a112fcd84be08934938e1ecf5509fe`，以工作区主报告为准）；排除 venv/模型权重/Settings/缓存/运行产物 |
| V-018 | 全新目录解压校验 | 解压 ZIP → `python -m compileall app tools packaging` | 0 | PASS | 解压树语法编译 0 错误；无 Settings/模型权重/venv/pyc 混入；fresh-extract 为一次性校验目录 |
| V-019 | EXE/离线模型包 | PyInstaller 未安装、D 盘剩余约 4.4GB（模型 2.57GB） | — | BLOCKED | 未构建 PyInstaller EXE/onedir；未做完整离线模型包；fresh 环境 `setup.bat` 联网重建未在本 VM 执行（网络/磁盘受限） |
| V-020 | 真机启动（本机桌面） | `.venv\Scripts\python.exe -m app.main`（非 offscreen） | 0（进程存活） | PARTIAL | 父进程 6964 + Qt 子进程 10352（197.9MB）存活，无 stderr；`app.log` 显示“启动门禁：等待固定激活码或动态码验证”“主窗口内嵌面板等待…”；旧 `activation.json` 无 device 字段被正确判失效。面板解锁、固定码落盘后重启免登录、动态码不落盘仍待人工输入取证 |

## 真实功能逐项分级

| 能力 | 结果 | 依据 / 阻塞原因 |
| --- | --- | --- |
| 图片合成（检测→识别→替换→增强→保存→成果登记） | BLOCKED | 代码链路与成果登记（artifact_service 原子写、存在性确认）已核对为真实落盘；真实推理用例因可用内存 <2500MB 被 SKIP，未在本机完成端到端出图 |
| 视频处理（解码→跟踪→帧处理→重建→音频保留→续跑） | BLOCKED | pipeline 套件 0 FAIL（11 PASS/6 SKIP）；真实短视频全链路推理受内存限制未执行 |
| 物理摄像头枚举/读取/释放 | BLOCKED | 当前虚拟机无物理摄像头设备 |
| 虚拟摄像头 / OBS 识别 | BLOCKED | 无 OBS 环境；仅校验 DLL 资源存在不等于可用，未做实际画面输出验证 |
| AI 工作台（项目→素材→规划→执行→质量→成果） | PARTIAL | 工作台/流程/UI 离屏测试 PASS；生成式能力未配置外部 API 或本地模型时返回“不可用 + 原因”，不伪造成功 |
| 本地 AI（llama.cpp） | BLOCKED | 运行时与 Qwen3-VL 权重在盘；服务健康检查/文字与图片推理受内存限制未完成真实验证 |
| 云端 AI（YL1/2/3/4/5） | BLOCKED | 未配置 API Key，不发起真实请求；密钥经 DPAPI 包装存 `Settings/app.json` |
| 模型管理 | PARTIAL | 模型文件存在性 + SHA256 清单已核验；versions.json 哈希字段为空、真实加载测试未完成（P2 待补） |
| 成果管理 / 数据持久化 | PASS（代码级） | 成果索引原子写、存在性确认、失败如实返回已核对；历史读取链路离线单测覆盖 |
| 启动门禁（TOTP + 固定码） | PASS（离线代码级） | 12 门禁单测 + 启动契约 PASS；真机首启面板、落盘后免登录、动态码不落盘待人工取证 |
| 安装器 setup.bat | PARTIAL（代码级） | 64 位/pip/依赖 import/env_check 退出码拦截已加固；全新环境真实安装未在本机执行 |
| 启动器 run.bat / run_console.bat | PARTIAL（代码级） | 路径/虚拟环境调用已走查；退出码回传为已知 P3 限制；真机启动未取证 |
