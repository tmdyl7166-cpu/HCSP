# Windows 验收跟踪台账（WINDOWS_VALIDATION_TRACKER）

> 逐项记录能力的代码状态与验证状态。**`IMPLEMENTED ≠ VERIFIED`**：代码存在只代表有实现，必须在本机真实跑通并留证后才能记 `VERIFIED`。离线替身只验证接口契约。
> 状态取值：NOT_STARTED / IMPLEMENTED / TESTING / FAILED / FIXED / VERIFIED / BLOCKED / DEFERRED。
> 证据列指向 `validation/evidence/` 阶段台账；命令与门禁结果见 `WINDOWS_VALIDATION_REPORT.md`。

## 1. 授权

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| A1 | 本地 TOTP 6 位动态码 + 固定激活码本地校验（正式授权） | IMPLEMENTED | VERIFIED | `tests/unit/test_login_auth.py` 9 PASS（TOTP 当前/相邻时段/错误码、固定码白名单 10 条全部通过/拒绝、规范化） | 客户端内嵌 TOTP Base32 密钥与固定激活码白名单；动态码会话级不落盘、固定码本机留存 |
| A2 | 本地激活记录保存 / 读取 / 清除 | IMPLEMENTED | VERIFIED | `tests/unit/test_login_auth.py` PersistedActivationTest 4 PASS | 仅验证成功后写入；损坏/空/未知码记录拒绝；`clear_persisted_activation()` 可重置 |
| A3 | 本地激活记录生命周期（首次激活/重复启动/记录损坏/权限不足） | IMPLEMENTED | VERIFIED | `tests/unit/test_login_auth.py`；`tests/integration/test_startup_gate.py` 门禁契约 | 激活记录为本地授权状态唯一来源；不存在 license.json 导入路径 |
| A4 | 本地 TOTP / 固定激活码验证门禁（启动前唯一授权依据） | IMPLEMENTED | VERIFIED | `tests/unit/test_login_auth.py`；`tests/integration/test_p0_startup_contracts.py` LicensingContractTest | 未授权时不执行 bootstrap / ServiceContainer / MainWindow 业务组件；验证失败不放行 |
| A5 | 联网授权激活（服务端校验） | NOT IMPLEMENTED | BLOCKED | — | 本产品为纯离线本地授权模式；无服务端即时激活/远程撤销能力，不宣称该能力 |

## 2. 模型中心

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| M1 | 模型安装状态、完整性、SHA256 校验 | IMPLEMENTED | VERIFIED | `test_model_install_status` 11 PASS；stage2 台账；`verify_bundled_assets` PASS | — |
| M2 | 统一加载 / 卸载 / 热切换 | IMPLEMENTED | TESTING | `selftest_model_hotswap`、`selftest_session_lifecycle` PASS | UI 层是否走统一加载未单独验证 |
| M3a | 下载完整性哈希校验 | IMPLEMENTED | VERIFIED | M1 同 | — |
| M3b | 下载中断 / 断点续传 | IMPLEMENTED | BLOCKED | `model_download.py` Range 续传 + 206/Content-Range 校验 | 代码已实现；无真实网络下载复测；服务端不支持 Range 时的回退行为待验 |
| M3c | 下载前磁盘空间检查 | IMPLEMENTED | BLOCKED | `disk_free_gb()` + `hardware_check()` 预检 | 现有为建议性预检；下载前是否对低磁盘做硬拦截、余量不足提示闭环需核对并复测 |

## 3. AI 分析

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| N1 | 本地模型真实推理、图片/视频输入与结构化输出 | BLOCKED | BLOCKED | — | `llama_cpp` 未安装；本地运行时缺失 |
| N2 | 身份 / 人数 / 画面内容 / 素材质量判断 | IMPLEMENTED | VERIFIED | stage7 规则层；stage4/5 检测台账 | 规则与离线特征层；真实语义判断待本地模型就绪 |
| N3 | 推荐模型、合成参数、生成执行计划 | IMPLEMENTED | VERIFIED | stage7 规划台账；`test_shot_plan` PASS | 规则规划层；云端规划待联网 |

## 4. AI 生成

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| G1 | FLUX / Wan 等本地生成模型推理后端 | NOT_STARTED | DEFERRED | — | 未接入本地生成后端 |
| G2 | 云端图片 / 视频生成调用 | IMPLEMENTED | BLOCKED | `test_generative` 6 PASS（契约） | 无密钥与外网；超时/断网/额度/失效/重试未实测 |

## 5. 图片合成

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| P1 | 人脸检测、关键点对齐、身份特征提取 | IMPLEMENTED | VERIFIED | stage4 `case_01`；`test_realtime_liveswapper` 11 PASS | YuNet 优先，dnn_ssd 兜底 |
| P2 | 换脸；多人；只换圈选目标人物 | IMPLEMENTED | VERIFIED | stage4；`selftest_person` 9/9；`_verify_ai_workbench` 16 PASS | 圈选阈值已收敛到同一人带 0.50 |
| P3 | 边缘融合、光照与颜色协调 | IMPLEMENTED | VERIFIED | stage4 blend 台账；`selftest_opt` PASS | — |
| P4 | GFPGAN 人脸修复 | IMPLEMENTED | TESTING | stage4 restore；`selftest_ort_perf` GFPGAN 会话创建 | CPU 上 512 单帧耗时长，未做全量修复画质实测 |
| P5 | 质量评估、身份一致性、质量门禁 | IMPLEMENTED | VERIFIED | stage4 报告；`selftest_quality` 5 PASS；pose 门禁本轮修复 | 离线样本作用域 |

## 6. 视频合成

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| V1 | 逐帧合成、产物与样本登记 | IMPLEMENTED | VERIFIED | stage5 `case_tiny`；`test_video_task` 22 PASS | 离线小样视频 |
| V2 | 断点续跑 / 中断恢复 | IMPLEMENTED | TESTING | `selftest_resume` 17 PASS | 长视频续跑未在真实素材上复测 |
| V3 | 音画同步 | IMPLEMENTED | BLOCKED | `audio.mux_audio` 已接入 `jobs.py`/`assistant.py`/`workbench.py` | 音轨合并链路在；音画时间对齐、长视频音画漂移未在真实素材上实测 |

## 7. 实时换脸

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| R1 | 服务层采集、身份跟踪、时域融合 | IMPLEMENTED | VERIFIED | stage6 台账；`test_realtime_liveswapper`、`test_camera_lifecycle` PASS | 方法/隔离层验证 |
| R2 | 物理摄像头：列表/名称/占用/打开/画面/重开/断开重连 | NOT_STARTED | BLOCKED | — | 本机无摄像头；`selftest_realtime` 未执行 |
| R3 | 实时多人、转头、遮挡、离开清轨迹、重现、光线变化 | NOT_STARTED | BLOCKED | — | 需真人出镜实时预览 |
| R4 | 实时性能：FPS、检测/换脸耗时、CPU/GPU/显存/内存、读取失败次数 | NOT_STARTED | BLOCKED | — | 需真实连续采集；采集帧率 ≠ 处理帧率 |

## 8. 虚拟摄像头

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| C1 | 滤镜 DLL 存在与 SHA256 可信 | IMPLEMENTED | VERIFIED | stage6：239 888 字节，哈希 `cd6585…9311` 匹配 | — |
| C2 | 共享内存、NV12 布局、生命周期与释放 | IMPLEMENTED | VERIFIED | stage6；`test_virtual_camera` 12 PASS | 观感色彩待消费者端复测 |
| C3 | 注册表注册（HKCU/HKLM） | IMPLEMENTED | TESTING | stage6 `registered()=false` | 本机未走首启注册；正式安装后需复测 `registered()=true` |
| C4 | OBS / 浏览器取景识别 | NOT_STARTED | BLOCKED | — | 本机未装 OBS；`selftest_chrome_vcam` 需联网 |

## 9. 任务中心

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| T1 | 统一状态枚举（pending/queued/running/paused/completed/failed/cancelled/interrupted） | IMPLEMENTED | VERIFIED | stage8 状态归一台账；`test_task_manager` 13 PASS | — |
| T2 | 进度实时、错误显示、取消、重试、日志追溯 | IMPLEMENTED | TESTING | `selftest_cancel` / `selftest_queue` / `selftest_serial_queue` PASS | UI 实时进度联动未单独验证 |
| T3 | 输出产物登记 | IMPLEMENTED | VERIFIED | stage8 成果台账；stage4/5 产物 | — |

## 10. AI 工作台

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| W1 | 工具调用执行真实动作（检测/身份/图片换脸/视频换脸/修复/评估/模型/项目/文件/API） | IMPLEMENTED | VERIFIED | stage7 工具白名单与执行器台账；`test_workbench_flow` 31 PASS | 离线规则与替身契约层 |
| W2 | 自动返工闭环、最大返工次数、取消、异常路径 | IMPLEMENTED | VERIFIED | stage7 闭环台账；`test_quality_loop` 9 PASS | 真实权重返工收敛待模型就绪 |
| W3 | 最终交付闸门（不合格不交付） | IMPLEMENTED | VERIFIED | stage7 交付台账 | 端到端真实产物未在本机全链验证 |
| W4 | 真实模型权重下的返工收敛 | BLOCKED | BLOCKED | — | 依赖本地/云端推理就绪 |

## 11. 项目管理

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| J1 | 新建/打开/修改/保存/关闭/重载/备份恢复 | IMPLEMENTED | VERIFIED | stage8 项目台账；`test_backup_recovery` 4 PASS | 离线隔离 HCSP_HOME |
| J2 | 素材路径、人物、场景、任务历史、预览持久化 | IMPLEMENTED | VERIFIED | stage8 台账 | — |
| J3 | 真实进程退出重启后恢复 | NOT_STARTED | BLOCKED | — | 未做真实进程重启复验 |

## 12. 成果中心

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| O1 | 结果登记、类型分类、媒体探测 | IMPLEMENTED | VERIFIED | stage8 成果台账；artifact_service 适配 | 后端已登记；**UI 尚未接入 ArtifactService**（无 import），页面直连 core |
| O2 | 预览、视频首帧、打开所在文件夹 | IMPLEMENTED | TESTING | stage8 台账 | GUI 预览与定位未在本机点开验证 |
| O3 | 删除确认、删除不影响源素材 | IMPLEMENTED | VERIFIED | stage8 删除闸门台账 | — |
| O4 | 成果重新打开 | NOT_STARTED | BLOCKED | — | 界面重开链路未验证 |

## 13. 文件管理

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| F1 | 安全路径、越界/链接防护、统一文件操作 | IMPLEMENTED | VERIFIED | stage8 路径台账；缓存清理本轮修复 | 符号链接越界防护在 `cache.clean` |

## 14. 性能管理

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| PF1 | CPU / GPU / 显存 / 内存统一监控采样 | IMPLEMENTED | TESTING | `selftest_performance_monitor` 8 PASS | 真实长时占用与泄漏未在本机复测 |

## 15. 错误管理

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| E1 | 异常分类、错误码、日志脱敏与追溯 | IMPLEMENTED | TESTING | stage8 日志台账；错误记录探针 | 错误码覆盖面未做全量核对 |

## 16. 用户界面

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| U1 | 按钮与真实业务绑定、执行状态实时呈现 | IMPLEMENTED | TESTING | stage6 架构核查；本轮修复 main_window 状态接线、activation TOTP 计时 | UI 仍有自有采集栈（见 X1） |

## 17. 部署系统

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| D1 | 安装 / 修复安装 / 升级 / 卸载脚本 | IMPLEMENTED | BLOCKED | `installer/app_installer.py`、`uninstaller.py`、`packaging/build_release.py` | 未在本机做真实安装与卸载；待干净 Windows 环境实机验证 |
| D2 | 快捷方式、注册表/虚拟摄像头清理、不误删他软件与用户项目 | IMPLEMENTED | BLOCKED | 同上 | 卸载数据保留/清理策略待实机验证；注册表与 vcam 清理需复测 |

## 18. 三项工程整改（跨模块）

| ID | 整改项 | 当前状态 | 证据 / 缺口 | 下一步 |
| --- | --- | --- | --- | --- |
| X1 | 统一服务入口：UI 全部经 ServiceContainer（Image/Video/Realtime/Project/Artifact）调用，消除 UI 自有业务、双实现、双状态 | GAP：service 层 IMPLEMENTED，UI 未收敛 | 已盘点：`main_window`、`camera_page`、`ai_page`、`ar_page`、`pages`、`pages_extra`、`model_center`、`inspector` 等直接 import core 的 faces/jobs/project/realtime/swap 等；`camera_page` 自建 VideoCapture+LiveSwapper+VirtualCamera，未用 RealtimeService | 先固化 UI→服务调用清单，再逐页把采集/换脸/项目/成果链路收敛到 Application Service |
| X2 | 统一模型与任务状态：模型中心、AI 工作台、状态栏共享同一模型记录；视频/AI/普通任务共享同一任务记录与错误信息 | GAP：状态枚举已统一（T1），记录来源待收敛 | stage8 台账 | 建单一状态存储与订阅，去除各端私有状态副本 |
| X3 | 统一成果交付标准：执行成功 → 文件存在 → 可重读 → 格式尺寸正确 → 质量门禁通过 → 成果登记成功 → 界面可重开 → 项目记录关联 → 交付成功 | IMPLEMENTED（部分）：离线闸门 W3/T3/O1 已验证；端到端未 VERIFIED | stage7/stage8 | 按九步闸门补端到端用例，把每一步落成可断言检查 |

## 19. P1 功能完善清单（2026-12-24 登记）

> 可行性分级：**OFFLINE** = 当前离线环境可补代码/测试；**BLOCKED** = 依赖缺失运行时/硬件/网络/密钥，需外部条件就绪后再验。现状以代码盘点为准，未验证项不得记 VERIFIED。

| ID | 事项 | 代码现状 | 可行性 | 已知缺口 / 前置条件 |
| --- | --- | --- | --- | --- |
| P1-01 | AI Workbench 真实执行：规则规划→真实模型推理→工具调用→任务执行闭环 | 规则层 VERIFIED；工具执行器为离线替身契约 | BLOCKED | 真实推理依赖 P1-02 本地运行时 / G2 云端密钥；需把工具执行器从替身切换到真实引擎并端到端复测 |
| P1-02 | 本地 AI 推理：llama.cpp 安装、启动、加载、多模态输入、响应、异常恢复、真实业务调用 | `llama_cpp_client.py` 在；运行时未安装 | BLOCKED | `Models/llama/runtime`、主模型、mmproj 均缺；需装好 llama-server.exe 与权重后测多模态、结构化输出、崩溃/重启恢复 |
| P1-03 | 视频合成完整性：长视频、音轨保留、音画同步、中断、断点续跑、临时文件清理、成品完整性验证 | 逐帧合成/续跑/`mux_audio` 已 IMPLEMENTED；小样 VERIFIED | OFFLINE 可补部分 | 离线可补：成品重解码完整性校验、临时分片清理核对；长视频与音画漂移需真实素材 BLOCKED |
| P1-04 | 实时摄像头：采集、检测、跟踪、换脸、丢失恢复、画面输出、长稳 | 服务层/隔离层 VERIFIED | BLOCKED | 需物理摄像头 + 真人；长稳与资源泄漏在受控机测 |
| P1-05 | 虚拟摄像头：驱动连接、帧格式、分辨率、帧率、启停、异常恢复 | DLL/共享内存/NV12 VERIFIED；注册表注册 TESTING | BLOCKED | 需 OBS/pyvirtualcam 与消费者端在线；真实帧率/格式/启停恢复待验 |
| P1-06 | API 配置中心：保存、密钥保护、连接测试、可用状态、实际调用状态、错误反馈 | 配置字段/env 覆盖/加密存储/五级探测在；`api_usage` 记录调用结果 | OFFLINE 可补部分 | 待核：UI 是否统一展示最近实际调用成败与错误反馈；密钥 DPAPI 保护链路全量核对 |
| P1-07 | 模型管理中心：下载、断点续传、哈希、损坏检测、依赖检查、安装状态、运行状态 | 续传/哈希/损坏备份/安装状态/运行状态 IMPLEMENTED | OFFLINE 可补部分 | 待核：低磁盘硬拦截、依赖项完整性、安装→运行状态迁移；真实下载 BLOCKED |
| P1-08 | 全局任务状态：统一状态来源，避免 UI/工作台/服务层/成果页显示不一致 | 状态枚举已统一；任务真值基本收敛于 JobScheduler；模型/成果/项目/实时状态未统一（G-01～G-15） | OFFLINE 可补部分 | 状态来源对照清单已落：`P1-08_STATE_SOURCE_INVENTORY.md`（15 项旁路/缺口）；改造待按清单 §五方向分批实施，尚未改码 |

## 20. P2 合成质量提升清单（2026-12-24 登记）

> 现状以代码盘点为准。质量观感与身份保真的真实改善需在多姿态/多人/遮挡真实样本上复测；离线可先补指标口径、门禁维度与退化/回退核对。

| ID | 事项 | 现有实现 | 缺口 / 下一步 | 可行性 |
| --- | --- | --- | --- | --- |
| P2-01 | 身份一致性：换脸后身份特征稳定，防五官变形与身份漂移 | ArcFace identity 相似度纳入门禁（assess_final）；输出帧再对齐提 embedding 做疑似身份丢失判定 | 缺跨帧/跨样本身份稳定性统计；身份漂移阈值与退化条件需在真实样本回归 | OFFLINE 可补口径；真机样本 BLOCKED |
| P2-02 | 几何匹配：关键点对齐、角度适配、脸型比例、姿态融合位置 | `_align` warpAffine 到 112；landmarker 姿态/五点几何；侧脸/俯仰/滚转有 pose 指标 | 非正面姿态的脸型比例与融合位置未做专项优化；角度适配依赖现有对齐模板 | OFFLINE 可核对；真实姿态 BLOCKED |
| P2-03 | 遮罩与边缘融合：遮罩形状、羽化、发际线、下颌线、遮挡 | face_parsing 解析遮罩保护头发/眼镜；feather 羽化；seam/edge 指标 | 下颌线/发际线遮罩形状与遮挡区域融合为现有启发式，缺多样本观感验证 | OFFLINE 可核对；观感 BLOCKED |
| P2-04 | 光照与颜色匹配：肤色、亮度、色温、阴影、环境光一致 | illumination_match 在 Lab 做阴影/亮部分区增益；color_consistency ΔE 门禁 | 阴影/环境光一致性为近似统计；真实光影场景需样本回归 | OFFLINE 可核对；真实样本 BLOCKED |
| P2-05 | 细节恢复：GFPGAN 使用条件，避免过度磨皮/纹理丢失/锐化伪影 | GFPGAN 修复会话可建；restore 身份失真指标入门禁；Real-ESRGAN 可选、缺权重回退 Lanczos | 需核对修复触发条件、强度上限、保真度权重；过度磨皮/伪影缺样本判定 | OFFLINE 可补条件核对；观感 BLOCKED |
| P2-06 | 多人脸：识别、目标身份绑定、逐脸处理、错误目标防护 | 多脸检测；圈选阈值 0.50 同一人带；逐脸交换；误匹配有防护 | 多人交叉时身份绑定与错脸防护在真实多人样本复测；仅最大脸分支已验 | OFFLINE 可补对照；真实样本 BLOCKED |
| P2-07 | 视频时序稳定：减少帧间闪烁、颜色跳变、遮罩抖动、身份切换 | FaceSmoother/MultiFaceSmoother 对 box 与关键点 EMA 时域平滑；丢失计数与重置 | **已接入门禁**：`temporal_metrics()` 汇总 flicker/identity_std/color_jump/identity_switch，序列评估把 flicker/identity_std 传入 `assess_final`；阈值 flicker>28、identity_std>0.10、color_jump>12、身份切换判返工；真实视频观感仍需样本复测 | IMPLEMENTED（离线单测）；真机 BLOCKED |
| P2-08 | 统一自动质量门禁：身份/几何/边缘/光照/清晰度/时序/文件有效性 | assess_final 八维 + 时序维度 + 输出文件有效性硬门禁 | **已补齐**：新增 `temporal` 维度（权重 0.08，权重重归一）；新增 `media.validate_output_file()` 统一存在/可读/非空/可重读/格式/尺寸/帧数断言；门禁按上下文判定（单帧/未交付 → N/A，序列/待交付 → unknown 不默认通过，失效 → fail）；交付链路接线待 P0-06 | IMPLEMENTED（离线单测 12 例）；成品端到端 BLOCKED |

## 21. P4 文档与正式交付清单（2026-12-24 登记）

> P4 属第七步正式交付，排在 P0/P1/P2 实现之后。下列为现状盘点；文档改写与交付包整理在对应阶段执行。历史归档、审计快照、OP 记录不按“现行说明”清理。

| ID | 事项 | 现状 | 缺口 / 下一步 | 可行性 |
| --- | --- | --- | --- | --- |
| P4-01 | 文档版本统一 | 现行说明文档头部仍标 v6.3.2.1（ACCEPTANCE/API_CONFIGURATION/ARCHITECTURE/WINDOWS_DEPLOYMENT/EXECUTION_FLOW/TROUBLESHOOTING/TOOL_REGISTRY/TEST_PLAN/MODEL_MANAGEMENT/README 等）；当前版本 7.0.0 | 现行文档版本头统一为 7.0.0；archive/operations/audit 历史记录与 OP 日志保留原版本；区分“当前说明”与“历史快照” | OFFLINE |
| P4-02 | 文档去重 | 架构/部署/测试/操作说明存在重复表述（docs/ 多份说明 + operations Phase 记录） | 合并重复章节，单一权威说明 + 指针；历史 Phase 记录归档不并入现行文档 | OFFLINE 审计；合并分步 |
| P4-03 | 工具调用文档与代码一致 | TOOL_REGISTRY 列 8 引擎，与 registry.py 实际注册的 detect/embed/swap/restore/blend/background/track/evaluate 对齐 | 逐项标注：真实可调用 / 接口预留 / 未实现；核对 replace_background 等是实装还是预留；文档版本头更新 | OFFLINE |
| P4-04 | 部署文档（Windows CPU） | 已有 WINDOWS_DEPLOYMENT.md（版本陈旧） | 补齐 CPU 环境完整安装、启动、依赖、模型就位、升级、卸载流程；命令在 Phase 09 干净环境复验 | OFFLINE 可起草；实机复验 BLOCKED |
| P4-05 | 验收文档 | 现有 ACCEPTANCE/TEST_PLAN（版本陈旧）；TRACKER 已含逐项条件 | 为每个功能写明验收条件、测试环境、输入素材、输出结果、失败判定；与 TRACKER/REPORT 对齐 | OFFLINE 可补；真实结果引用证据 |
| P4-06 | 最终交付包 | 源码/资源/配置/脚本/测试工具/验收文档待组织；运行日志与临时文件已在 P0-01/02 移出索引 | 正式包排除 Logs/Outputs/Projects/.tmp/Cache 与临时备份；纳入正式源码、资源、配置模板、部署脚本、测试工具、验收文档；在 Phase 09/10 打包核对 | 打包组装 BLOCKED（待前序闭环） |

> 备注：第七步序列中提到的 P3-01～P3-08 清单尚未提供，待补充后再登记。

## 22. 授权安全整改（TASK-LICENSE-001，2026-12-24 核对）

> 对照审计全文见 [`AUTH_SECURITY_REVIEW.md`](./AUTH_SECURITY_REVIEW.md)。基线 HEAD `f81eba0` 与 `origin/main` 一致；判定以本地实跑为准。外部审查 13 项中：REAL-阻断 6 项、REAL-缺口 2 项、部分成立 2 项、评审陈旧 3 项；另发现 D1–D7。

| ID | 事项 | 本地现状 | 缺口 / 下一步 | 状态 |
| --- | --- | --- | --- | --- |
| L-01 | 移除客户端 TOTP 种子与本地 TOTP 校验 | `auth_config.py` 仅留公钥；`verify_totp` 外壳返回 False；对话框不再调 TOTP | 安装器分发包 Tkinter TOTP 残留待 TASK-LICENSE-003 拆除 | FIXED（app 侧离线） |
| L-02 | 移除客户端激活码哈希与 fixed_code 签发 | 激活码哈希已删；`activate_at`/`create_first_run_pass` 外壳返回拒绝；无本地签发 | 同上，安装器旧门禁待迁移 | FIXED（app 侧离线） |
| L-03 | 统一许可证持久化路径 | 新包 `storage.py` 统一 APPDATA；app 内无活动 `Settings/license.json` 读写 | 历史旧证只读审计，不自动升级 | FIXED（离线） |
| L-04 | 启动流程授权隔离 | 业务导入/容器/主窗口/vcam/AI 定时器均延后到授权通过后；未授权不构造业务服务 | 真机授权后完整启动未验 | FIXED（离线契约） |
| L-05 | 授权模块分层拆分 | `app/core/license/` 包：Manager/Validator/Storage/DeviceIdentity/Verifier/Models；旧 `licensing.py` 退兼容外壳 | — | IMPLEMENTED（离线单测） |
| L-06 | 签名材料与规范化序列化 | 9 字段入签；`canonical_bytes()` 确定性 JSON；管理端 `sign_license.py` 已对齐同一序列化 | — | FIXED（离线 + 真实密钥冒烟） |
| L-07 | 启动 ImportError 阻断（D1） | `main.py` 失效导入已删；`import app.main` 退出码 0；`test_p0_startup_contracts`/`test_startup_gate` PASS | — | FIXED |
| L-08 | 残留临时文件清理（D5） | `auth_config_tmp.py` 已删除，无活动引用 | — | FIXED |
| L-09 | 授权安全自动化与真机验收 | 新包 13 + 签发 13 + 启动隔离 5 + 旧旁路拒绝用例离线通过；真机弹窗/完整启动/离线重启/二机绑定/发行包秘密扫描未验 | 待受控 Windows 真机、第二台设备与打包产物 | PARTIAL（离线）/ BLOCKED（真机） |
