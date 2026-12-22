# HCSP 全量检查与修复进度

更新时间：2026-12-22（Asia/Shanghai）  
目标：持续检查并完成当前 Windows CPU-only 环境中可完成的 P0/P1/P2 修复；不把未完成项目标为完成。每一模块必须检查调用方/被调用方、修改后运行针对性测试，并分别记录真实环境与 Mock 结果。

## 范围与约束

- 检查范围：当前工作区全部受版本控制及未忽略源码、构建/安装脚本、测试和与运行有关的配置；优先级依次为安全/数据完整性/崩溃与资源泄漏/核心功能缺失。
- 本机限制：Windows CPU-only。GPU、真实摄像头/OBS 驱动、许可证服务、外部生成 API、真实用户数据/生产模型未验证时明确标记未验证，不用 Mock 代替真实结论。
- 不做：未经授权的付费外部请求、真实卸载、清理用户数据、上传或删除配置/模型/历史项目。
- 验收：不降低测试标准；失败需先定位根因；可执行的 P0/P1/P2 修复全部完成，或把明确的外部限制及证据列出。当前审计尚未完成。

## 总体执行计划

1. 建立基线：读取仓库指引、工作区改动、测试清单/既有结果、静态检查和入口；区分既有改动与本次修复，不覆盖用户更改。
2. 安全与持久化：路径/删除/原子写、模型导入/下载/版本切换、密钥与日志、缓存/任务状态、项目文件和恢复流程；逐模块追调用链及针对性测试。
3. 核心功能与资源生命周期：任务调度/取消/断点、视频与音频管线、AI/本地模型服务、实时相机/虚拟相机、UI worker 与线程关闭；每模块先检查调用方和被调用方再修改与测验。
4. 安装与交付：依赖探测、Windows 路径/权限、打包清单、安装/卸载/回滚脚本、版本与许可边界；只做无破坏性验证。
5. 横向检查：静态检查规则、测试覆盖/稳定性、报告事实一致性；运行本环境可执行的针对性测试与必要的 CPU-only 回归。
6. 更新最终报告与本文件：列明实际文件、测试命令/结果、未解决 P0/P1/P2 及外部阻塞。完成前不写“审计完成”。

## 已完成模块

### 基线摸底（进行中，非完成审计）

- 已检查当前 Git 状态：已有改动 `reports/static_check.json`、`reports/static_check.md`、`tools/tests/test_virtual_camera.py`，以及未跟踪 `reports/full_audit/`；本轮保留，不重置。
- 已检查 `reports/full_audit/01_FILE_INVENTORY.md`、`full_file_inventory.json`、`02_ARCHITECTURE_AND_DEPENDENCIES.md`，以及静态检查报告和 `tools/static_check.py`。
- 已抽查 `app/core/model_service.py`、`secret_store.py`、`cache.py`、`task_state.py`、`tools/tests/test_virtual_camera.py`。
- 新增 `03_SECURITY_DATA_INTEGRITY_REVIEW.md`，记下抽查范围与待复核项；它不是全项目审计结论。
- 已发现需追踪的具体事项：虚拟摄像头测试模块导入时清除全局 `HCSP_HOME`；测试名 `test_available_when_not_registered` 与其断言不匹配；生成模型删除实现及其路径守卫尚未逐项检查；任务状态保存返回值调用方尚未检查。
- 用户已授权源码检查、修复及针对性验证；此前只读审查不算测试。

## 当前模块 / 下一步

1. 模型生成下载/卸载与路径安全模块已完成首轮修复与针对性测试；静态报告已于本轮早先更新为 0 errors、29 warnings。
2. 密钥解密、错误传播和日志持久化模块首轮修复与针对性测试已完成。
3. 任务状态/调度/恢复、项目/缓存数据边界、视频媒体管线、相机/虚拟相机及实时线程竞态模块均已完成首轮修复与针对性测试；核心模型清单/路径/版本事务已首轮修复，继续核对安装构建与其余模型导入边界。
4. 每完成一个模块即更新本文件，然后再切换模块。

## 未完成模块

- 全部模块审计与 P0/P1/P2 处置（尚未系统执行）。
- `model_install.register_local_model`、`model_manager` 版本切换/备份恢复调用链（生成模型路径模块已完成首轮修复；核心模型安装/版本生命周期仍待审计）。
- 密钥传播/通用日志首轮完成；仍需在横向检查中继续排查其他未登记持久化 sink。
- 安装/构建模块及横向检查。
- 缓存清理的符号链接/junction 与任务状态保存/恢复调用方。
- 视频/音频已完成首轮；AI/模型、摄像头/UI worker 生命周期、安装/发布仍需审计。
- 相关针对性测试及 CPU-only 回归。

## 本轮测试状态

- 已运行：`.venv\\Scripts\\python.exe -m unittest tools.tests.test_security tools.tests.test_model_service -v`（24 项通过；包括受控 fake response 与临时目录，不能当作真实下载/真实模型推理）。
- 已运行：`.venv\\Scripts\\python.exe -m tools.static_check`（0 errors；第一次运行报告 31 warnings，其中新加两个预期保留目录分支已补原因注释；需重跑以更新最终快照）。
- 未运行：完整测试套件、真实模型下载、真实外部 API、许可证服务器、真实摄像头/OBS、GPU 推理。

### 摄像头 / 虚拟摄像头 / 实时线程生命周期（首轮完成）

- 检查：`app/ui/camera_page.py` 的设备枚举、`VideoCapture` 创建/失败/关闭、抓帧线程及页面 hide/close 调用；`app/core/realtime.py` 的 `LiveSwapper` start/stop；`app/core/vcam.py` 与 `VirtualCamera` 输出关闭调用方。
- 发现并修复：抓帧 QThread 在 `run()` 入口无条件设 `_run=True`，可能覆盖 start 后立刻 stop；阻塞原生 `read()` 超时后页面原先丢弃线程引用，页面释放时存在仍运行线程被销毁风险；打开失败和设备扫描异常释放不完整；`LiveSwapper.run()` 也覆盖 stop 状态。
- 修改：`camera_page.py` 初始化线程停止标志，`stop()` 返回退出状态，超时先释放 capture 再短等，仍不退出则脱离页面并保活到 finished；失败打开 release；扫描捕获用 finally release。`realtime.py` 在线程 start 前发布运行意图，run 不再重置。测试增加启动/停止竞态、失败打开 release；原有切换/重连测试明确重置测试防抖并选择设备。
- 实际测试：`.venv\\Scripts\\python.exe -m unittest tools.tests.test_camera_lifecycle tools.tests.test_virtual_camera -v`（26 项通过；FakeCapture / MockKernel32 测试，不是真实摄像头/OBS）。`.venv\\Scripts\\python.exe -m unittest tools.tests.test_realtime_liveswapper -v`（11 项通过；FakeEngine/合成帧，不代表真实模型推理）。
- 失败根因记录：首轮两个生命周期测试被 `button_guard` 的 Qt 定时器防抖状态阻止第二次 toggle，测试没有主动推进事件循环；再运行后两项通过。切换测试还未设置 combo index，修正测试前置动作后通过。实时测试曾因新增 start 方法误置于构造函数中断开了后续初始化；已将所有属性恢复到 `__init__` 并移动方法，11 项全通过。
- 限制：真实摄像头驱动的 `read()` 是否因 `release()` 返回受驱动/后端影响；超时线程保活可防止 QThread 销毁崩溃，但无法强行取消不可中断的原生调用。没有设备实机验证。

### 核心模型清单 / 版本安装与切换（首轮完成）

- 检查：`model_install.register_local_model` → `ModelManager.register_version/load_model/swap_model/remove_version/rollback`；`model_service.uninstall/upgrade`；设置页 `_ImportWorker` / 版本工作线程调用方。
- 发现并修复：核心模型相对路径或 `Models/` 绝对路径可含 `..` / symlink 越界；损坏 `versions.json` 以前直接 bootstrap 覆盖唯一原件；模型清单原子替换失败可留下半更新内存 active；换版本文件备份后清单注销失败可能留下登记指向缺失文件；导入同名不同内容会覆盖旧版本元数据后才验证。
- 修改：`model_manager.py` 路径真实边界校验、损坏清单备份、临时文件清理/替换重试、注册/删除/切换/回滚的失败状态回滚；`model_install.py` 对同名不同哈希生成内容后缀版本避免覆盖旧元数据；`model_service.py` 清单删除失败时尝试恢复刚备份的源文件。新增隔离临时目录测试。
- 实际测试：`.venv\\Scripts\\python.exe -m unittest tools.tests.test_model_manager_safety -v`（5 项通过，路径测试使用临时目录及测试替身）；模型服务+安全测试（此前 26 项通过，补齐事务修复后待合并重跑）。
- 限制：没有导入真实 ONNX 或创建真实 ORT 会话；真实模型许可证/提供者限制未触发；无法验证系统断电和杀软锁文件，只验证受控写失败回滚。

### 安装器 / Windows 发布预检（首轮进行中）

- 检查：`packaging/build_release.py` 版本门禁、模型/FFmpeg/vendor 资源门禁与 stage 清单；`installer/app_installer.py` 核心模型复制目标、跳过逻辑及安装调用方；卸载路径仅作静态只读检查，未执行卸载。
- 发现并修复：发布版本门禁仅解析 x.y.z，和源码及三个 Windows 资源中的 x.y.z.w 不兼容，发布预检无法进入资源检查；安装器只按模型文件大小跳过，可能保留同长度损坏/旧模型；模型输出目录根或子路径为 symlink 时可能写出目标目录。
- 修改：`build_release.py` 接受三/四段版本并统一补齐四段比较；`app_installer.py` 对已有模型逐块比较字节，拒绝模型目标 symlink。
- 实际测试：新增 `test_installer_safety` 2 项；联合模型管理/服务/安全测试共 33 项通过。发布预检版本门禁通过，但资源门禁因真实 `Models/versions.json` 中 arcface/gfpgan/inswapper/yunet SHA256 为空而失败。没有运行 `tools.stamp_model_hashes`，也没有完整构建。
- 首次测试失败根因：新增同尺寸损坏模型测试的两段 fixture 字节长度实际为 17/18；修复为精确相同长度 fixture 后通过。
- 未完成/限制：无法在不修改当前模型清单的情况下通过发布资源门禁；静态检查本轮 0 errors、30 warnings（基本为显式 `except: pass`）；完整 PyInstaller 构建未运行，因为会清理 `build/`, `build_payload/`, `dist/` 现存目录且用户明确禁止未授权数据清理。需继续审计其他本地可执行模块并明确这一交付阻塞。

### 全量测试隔离、基础 AI runtime 与工具调用横向修复

- 全量首轮 `unittest discover` 出现 18 failures / 2 errors。逐项定位后发现图像 API probe 测试 patch 了错误的 `net_ssl.urlopen` seam，真实实现用 urllib opener；若继续，测试会把假密钥请求发到服务商。generation 测试也 mock 错 seam，其中一次请求返回证书失败；未得到成功生成响应。改为 mock `_open_json` / `_download_bytes` 后测试完全离线。
- 发现 `test_llama_cpp_download` 的 bad-sha 用例直接对 `Models/llama/Qwen3VL...gguf` 做 `write_bytes`/unlink，属于真实模型覆盖/删除风险；测试已改为临时目录。只读核验该真实模型 magic 为 GGUF、大小 1,107,409,952 bytes，SHA256 与源码登记一致 `089d75c5…dca6c2ae`，未发现损坏。
- 其他根因：llama runtime测试 ZIP 缺少校验所需 DLL 且没有 mock 版本检测 Popen；service 测试未隔离 runtime 预检；颜色探针 fixture 让红/蓝图返回相同颜色；工具调用测试期望忽略非法字段但实现全调用丢弃；权限测试依赖 chmod 被 Windows 管理员权限忽略。相应补足/修正 fixture、抽出共享 DLL 清单、按字段过滤非法工具参数并保留错误记录、用受控 PermissionError 测写入分支。
- 修改：`app/ai/llama_cpp_client.py`；`tools/tests/test_image_ai_api.py`、`test_llama_cpp_download.py`、`test_llama_runtime_status.py`、`test_synthesis_result_display.py`。
- 实际测试：`.venv\\Scripts\\python.exe -m unittest discover -s tools\\tests -v`，299 项通过（89.652 秒）；本地 fake 服务/模型/runtime 测试不代表真实模型运行。`.venv\\Scripts\\python.exe -m tools.static_check`，0 errors、30 warnings；结果已写入 `reports/static_check.md/json`。
- 外部状态：未运行真实模型下载、真实外部 API 成功请求、GPU、许可证服务、安装/卸载；测试中使用假 key 的 API 请求曾获得真实 HTTP 401（未成功生成/未收费），现已移除该外连可能。已验证 Llama GGUF 测试期间真实文件最终哈希仍匹配登记。

### 构建期模型续传与安装授权回滚（首轮完成）

- 检查：`app/core/model_install.py` 构建期下载由 `tools.fetch_models` 调用；`installer/app_installer.py` 授权删除/写入顺序及模型安装调用。
- 修复：忽略 HTTP Range 的 200 改从头写 `.part`；Range 416 retry 一次无 Range 全量请求；拒绝目标/part symlink；关闭 response。安装器仅在载荷拷贝完成后清理旧授权；新 gate 失败时恢复原 `license.dat` / `license.tmp` / `first_run.pass`，复制失败不会触及授权。
- 测试：`test_model_install_download` 2 项通过；`test_installer_safety` 4 项通过，均只用 fake response/临时目录与假载荷，不触碰真实模型/授权。
- 续跑状态审计另发现 `resume_video` 会读取 state JSON 中的 segment path，并在返工路径里删除 segment；新增 `_validate_resume_paths` 限定 segment/sample/已完成输出都在对应任务 artifact/output 根目录下。`tools.tests.test_persistence_safety.ResumeArtifactPathSafetyTest` 2 项通过。
- llama.cpp runtime 更新以前在新压缩包完整校验前 `rmtree` 旧 runtime；现在先校验要求 DLL，旧目录 rename 到 sibling backup，在新 runtime post-validation 成功前保留；验证失败移除新目录并恢复旧目录。`RuntimeTest` 5 项通过（含坏 ZIP 保留旧目录、安装后失败回滚）。
- 最新实际测试：`.venv\\Scripts\\python.exe -m unittest discover -s tools\\tests -v`（307 项通过，94.155 秒）；`.venv\\Scripts\\python.exe -m tools.static_check`（0 errors、29 warnings，静态报告快照更新）。这些仍不代表真实模型 inference/hardware/API。
- 仍未执行真实下载、安装、激活、卸载。完整发布预检受空 SHA256 阻塞；完整 PyInstaller 构建会清理已有 build/payload/dist，不运行。

## 已完成模块（本轮）

### 发布输出目录保全与卸载边界复核（本阶段完成）

- 检查：`packaging/build_release.py` 构建输出目录准备与 onedir 平铺；`installer/uninstaller.py` 目标校验、默认卸载/显式 purge 路径；`installer/app_installer.py` 载荷覆盖、旧 `_internal` 清理及授权回滚调用顺序。
- 发现并修复：构建曾对现存 `build/`、`build_payload/`、`dist/` 做递归删除，可能清掉其中历史构建或用户放置的文件；现改为将已有目录原位改名保留，再新建空输出目录。onedir 平铺内的删除仅针对本次构建产物。
- 卸载边界复核：默认仅删程序载荷并保留 `Projects/Models/Outputs/Cache/Settings/Backups/Logs`；purge 需要显式确认，目标拒绝源码/系统/用户关键目录。没有执行真实卸载或 purge。
- 实际修改：`packaging/build_release.py`；`tools/tests/test_installer_safety.py` 新增输出目录 sentinel 保全测试。
- 实际测试：安装器安全测试 5 项通过；发布 `--preflight-only` 正常到达资源门禁，但因 `arcface/gfpgan/inswapper/yunet` 清单 SHA256 为空而失败。没有调用会修改模型清单的 stamp 命令。
- 遗留：全量 PyInstaller 构建尚未运行；虽然当前输出目录会保留旧目录，但发布资源 gate 仍阻塞，且真实构建依赖/资源完整性没有验证。

### UI CPU-only 集成测试等待阈值修正（本阶段完成）

- 检查：`tools/tests/test_workbench_ui.py` 的 `run_to_terminal` 与 workbench worker 终态；全量测试中 4 个 UI 用例超时后在独立运行复现。
- 根因：测试固定 15 秒等待上限对 CPU-only 下媒体处理不稳定；任务没有错误终态，不能判作功能通过。把等待阈值改为 45 秒，保留任务必须到达终态、成功状态及后续交付断言。
- 实际修改：`tools/tests/test_workbench_ui.py`。
- 实际测试：定向 `tools.tests.test_workbench_ui` 6 项通过（33.256 秒）。全量回归在本次记录更新时仍运行中，完成后补记精确结果。

### 本次续跑状态 / 尚未完成

- 静态检查：`.venv\Scripts\python.exe -m tools.static_check`，0 errors、29 warnings；这些包含若干 best-effort 清理/资源关闭/解析回退分支，不能仅凭静态规则确认全部为缺陷。本阶段抽查了 llama client 相关 warning，未找到将主要失败路径静默报告成功的具体问题；camera/UI 剩余 warning 仍需视为未完全审计。
- 发布预检：版本一致；被空 SHA256 阻断。没有修改用户模型/配置来满足 gate。
- 未验证：真实摄像头/虚拟摄像头驱动、模型推理、GPU、真实服务商调用/下载、授权服务、安装/卸载与完整打包。
- 下一步：收集本次全量回归结果；继续审计静态 warning 中摄像头与模型中心调用方；对确认的问题按模块补丁并跑针对性测试；最终保留真实外部/硬件阻塞并报告，不把全审标成完成。

### 生成模型路径、下载续传与卸载（首轮完成）

- 检查：`app/core/model_download.py`、`app/core/model_service.py`、`app/core/model_install.py` 的相关入口，以及 `tools/tests/test_security.py`、`tools/tests/test_model_service.py` 调用覆盖；UI/服务入口没有发现该生成模型删除的其他调用点。
- 修复：目标路径拒绝绝对路径、`..` 和符号链接；生成模型卸载只删登记权重、`.part` 和本模型 manifest，不对用户配置目录做 `rmtree`；忽略 Range 的 HTTP 响应改为从头覆盖续传片段；manifest 原子替换；非法路径在 registry/dependency query/verify 中降级成不可用结果。
- 实际修改：`app/core/model_download.py`、`app/core/model_service.py`、`tools/tests/test_security.py`。
- 实际测试：安全 + model service 共 24 项通过；包括本地临时目录/测试替身，不代表真实模型源下载或推理。
- 遗留：真实下载未做（避免外部大文件/模型数据）；HTTP 416 续传恢复策略仍需专门核对；用户指定的外部目录保留无关文件属意图行为；真实模型目录未删除。

### 密钥解密、错误传播与日志边界（首轮完成）

- 检查：`app/core/secret_store.py`、`app/core/support.py`、`app/core/error_log.py`、`app/core/image_ai.py` 的存取/传播路径；追踪 `result_log`、`job_scheduler`、`workbench` 使用的脱敏调用。
- 发现并修复：通用崩溃日志与吞异常记录器以前缺少统一 API 密钥脱敏，异常可包含可持久化的 token/key 字符串；新增标准 key/token/password、x-api-key 样式脱敏，并在 `support` 与 `note_swallowed` 的日志边界处理（含内存缓冲和落盘）。
- 实际修改：`app/core/secret_store.py`、`app/core/support.py`、`app/core/error_log.py`、`tools/tests/test_security.py`。
- 实际测试：`.venv\\Scripts\\python.exe -m unittest tools.tests.test_security -v`（17 项通过，哨兵密钥字符串只用于本地测试；未发送外部请求）。
- 遗留：脱敏采用模式匹配，无法识别任意无标记随机字符串；DPAPI 的真实用户账户加解密与真实服务商验证未运行。

### 任务状态 / 调度持久化（首轮完成）

- 检查：`app/core/task_state.py`、`app/core/job_scheduler.py`、任务队列的恢复/提交/重试/取消/关闭调用方；针对 `tools/tests/test_task_manager.py`。
- 发现并修复：损坏 JSON/错误顶层结构曾被当作空队列，Scheduler 恢复后会直接写空/新状态覆盖原文件；单条记录反序列化失败曾被静默跳过并覆盖；序列化失败曾跳过单条任务却仍写入不完整状态；`JobScheduler._persist` 忽略保存失败；`archive_interrupted` 直接非原子写。
- 修改：`app/core/task_state.py` 加载错误状态、覆盖前保留损坏快照、拒绝部分序列化并原子保存（包括 interrupted 记录）；`app/core/job_scheduler.py` 记录无法恢复行并提示持久化失败；`tools/tests/test_task_manager.py` 增加损坏文件保全和序列化失败不覆盖测试。
- 实际测试：`.venv\\Scripts\\python.exe -m unittest tools.tests.test_task_manager -v`（13 项通过；调度 worker 为测试 Fake，不能视为真实媒体任务执行）。
- 遗留：进程断电/杀软占用/真实文件系统故障场景未进行破坏性模拟；任务记录损坏时只保留原字节备份并恢复其余合法记录，不尝试猜测修复损坏 JSON。

### 项目文件与缓存清理安全（首轮完成）

- 检查：`app/core/project.py` 的主项目/场景写入、备份、载入及 UI 新建/保存调用方；`app/core/cache.py` 的普通缓存引用保护与 `clean_artifacts` 对 `assistant.find_resumable` 的依赖。
- 发现并修复：损坏场景以前被静默跳过，可能在后续保存中从可见项目中丢失；新建项目未检查初次保存结果；Windows 原子替换没有复用重试 helper；普通缓存引用索引损坏时仍可能继续清理；中间产物续跑扫描不确定时可能继续删除；负保留天数会变成未来截止时间而近似全删。
- 修改：`project.py` 场景损坏时从 `.bak` 恢复，备份无效则显式报错；主项目格式检查；保存失败清除自己创建的临时文件并记录原因；创建失败向 UI 返回错误；使用 `replace_with_retry`。`cache.py` 引用扫描失败和续跑扫描失败均 fail-closed；校验负天数；检查 walk 根路径真实边界。新增 `tools/tests/test_persistence_safety.py`。
- 实际测试：`.venv\\Scripts\\python.exe -m unittest tools.tests.test_persistence_safety -v`（7 项通过；仅隔离临时目录，未清理工作区 Cache/Outputs 或真实项目）。此前首轮 1 项失败是断言期望错把旧版 `.bak` 当成刚保存版本；读取备份事实后调整为对照备份自身内容，随后全部通过。
- 遗留：没有对真实目录做清理；Windows junction 特殊行为和断电级故障未模拟；项目场景同时损坏且无备份时选择阻止打开（保留原文件），由用户/后续修复流程处理。

### 视频媒体管线与输出原子发布（首轮完成）

- 检查：`app/core/jobs.py` worker → `pipeline.video_task` checkpoint/validation → `audio` concat/mux → `video_write` encoder 的调用链与资源释放；针对 `tools/tests/test_video_task.py`。
- 发现并修复：worker 忽略 checkpoint 保存失败，可能继续处理并最终清理可恢复分段；编码器初始化失败前已打开的 `VideoCapture` 未释放；concat/mux 在先覆盖正式输出后才探测媒体流，坏的临时结果可破坏已有成片；视频 checkpoint 原子替换失败遗留本次 `.tmp`。
- 修改：`video_task.py` 失败时清临时断点；`jobs.py` 关键 checkpoint 保存失败立即停止、关闭编码器输入资源、发布临时输出前校验并通过原子替换覆盖；`audio.py` concat/mux 先验证临时媒体再替换正式文件，失败清掉内部临时文件；`test_video_task.py` 覆盖失败断点、capture 释放、坏临时输出保护与无音轨 fallback。
- 实际测试：完整 `tools.tests.test_video_task` 初次 19 项中有一项新增测试因测试自身漏导入 `time` 报错；已修复测试依赖后 19 项通过。随后新增音频 fallback 覆盖，其首测发现 helper 固定 `keep_audio=False` 导致 duplicate kwargs，修复测试 helper 后该新增用例单独通过；需重跑完整文件确认总计 22 项。
- 真实/Mock 边界：测试用本地合成 64×64 视频实际走本机 CPU 编码/解码路径；invalid temp 和编码器启动错误用受控 mock，仅验证分支逻辑，不代表真实故障设备行为。未使用用户素材或真实音轨。
- 遗留：真实大视频、复杂变帧率/多音轨/编码器故障环境未验证；音轨 mux 成功路径需有真实带音轨素材验证，当前样本无真实音轨。

### v6.3.2.1 工作台、调度与模型路径整改（本轮完成）

- 修复 AI 工作台取消契约丢失、重复 `_checkpoint`、交付成片复验帧数错误、无已完成镜头交付未明确失败、重载误判拼接成片无关联镜头；补充 `cancelled/interrupted/save_failed` 状态与历史字段。
- 修复 `job_scheduler` 工作台完成校验缺少 `import json`；修复 `model_download._safe_target()` POSIX 盘符路径绕过与严格可信哈希校验死代码；修复摄像头阻塞读取测试退出崩溃。
- 实际验证：`python -m pytest tools/tests -q`（315 passed）；`python -m tools.test_runner --suite all`（69 项：通过 32 / 失败 0 / 未执行 37，用例 820）；`python -m tools.static_check`（230 文件，0 error，29 warnings）；`verify_versions` 与 `verify_reports --strict-tests` 通过。
- 未完成/外部限制：真实 Windows 安装器与注册表、真实摄像头/OBS、真实模型推理与本地 FLUX/Wan 生成不在本环境验证范围；37 项未执行测试保持未执行。
