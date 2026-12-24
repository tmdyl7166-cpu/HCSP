# Windows 验收跟踪台账（WINDOWS_VALIDATION_TRACKER）

> 逐项记录能力的代码状态与验证状态。**`IMPLEMENTED ≠ VERIFIED`**：代码存在只代表有实现，必须在本机真实跑通并留证后才能记 `VERIFIED`。离线替身只验证接口契约。
> 状态取值：NOT_STARTED / IMPLEMENTED / TESTING / FAILED / FIXED / VERIFIED / BLOCKED / DEFERRED。
> 证据列指向 `validation/evidence/` 阶段台账；命令与门禁结果见 `WINDOWS_VALIDATION_REPORT.md`。

## 1. 授权

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| A1 | TOTP 6 位动态码 + 固定码/许可证导入激活 | IMPLEMENTED | VERIFIED | stage3 探针；`tools/selftest_v625.py` 40 PASS | 离线作用域；真实联网激活见 A5 |
| A2 | 失败次数限制与锁定（5 次 / 300s） | IMPLEMENTED | VERIFIED | stage3 授权台账 | 阈值为 stage3 安全值 |
| A3 | 许可证生命周期、导入与本地存储 | IMPLEMENTED | VERIFIED | stage3 `license_lifecycle_probe.json` | — |
| A4 | 完整签名验证链 / 权威签名验签门禁 | IMPLEMENTED | BLOCKED | stage3 后端探针 | 签名链代码在；外部权威验签闭环未在本机复测 |
| A5 | 联网授权激活（服务端校验） | IMPLEMENTED | BLOCKED | — | 缺外网与服务端；`selftest_api_activation` 需 `HCSP_TEST_NETWORK=1` |

## 2. 模型中心

| ID | 能力 | 代码状态 | 验证状态 | 证据 / 测试 | 阻塞 · 备注 |
| --- | --- | --- | --- | --- | --- |
| M1 | 模型安装状态、完整性、SHA256 校验 | IMPLEMENTED | VERIFIED | `test_model_install_status` 11 PASS；stage2 台账；`verify_bundled_assets` PASS | — |
| M2 | 统一加载 / 卸载 / 热切换 | IMPLEMENTED | TESTING | `selftest_model_hotswap`、`selftest_session_lifecycle` PASS | UI 层是否走统一加载未单独验证 |
| M3a | 下载完整性哈希校验 | IMPLEMENTED | VERIFIED | M1 同 | — |
| M3b | 下载中断 / 断点续传 | NOT_STARTED | BLOCKED | — | 未见续传实现；需真实网络与下载任务复测 |
| M3c | 下载前磁盘空间检查 | NOT_STARTED | BLOCKED | — | 未见空间预检实现 |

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
| V3 | 音画同步 | NOT_STARTED | BLOCKED | — | stage5 音频校验有限；未做成片音画同步验收 |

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
| O1 | 结果登记、类型分类、媒体探测 | IMPLEMENTED | VERIFIED | stage8 成果台账；artifact_service 适配 | — |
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
| D1 | 安装 / 修复安装 / 升级 / 卸载脚本 | IMPLEMENTED | NOT VERIFIED | `installer/app_installer.py`、`uninstaller.py`、`packaging/build_release.py` | 未在本机做真实安装与卸载 |
| D2 | 快捷方式、注册表/虚拟摄像头清理、不误删他软件与用户项目 | IMPLEMENTED | NOT VERIFIED | 同上 | 卸载数据保留/清理策略待实机验证 |

## 18. 三项工程整改（跨模块）

| ID | 整改项 | 当前状态 | 证据 / 缺口 | 下一步 |
| --- | --- | --- | --- | --- |
| X1 | 统一服务入口：UI 全部经 ServiceContainer（Image/Video/Realtime/Project/Artifact）调用，消除 UI 自有业务、双实现、双状态 | GAP：service 层 IMPLEMENTED，UI 未收敛 | stage6 第三节：`camera_page.py` 自持 VideoCapture/LiveSwapper/VirtualCamera，未引用 `RealtimeService` | 先画 UI→服务调用清单，再把采集/换脸链路收敛到 Application Service |
| X2 | 统一模型与任务状态：模型中心、AI 工作台、状态栏共享同一模型记录；视频/AI/普通任务共享同一任务记录与错误信息 | GAP：状态枚举已统一（T1），记录来源待收敛 | stage8 台账 | 建单一状态存储与订阅，去除各端私有状态副本 |
| X3 | 统一成果交付标准：执行成功 → 文件存在 → 可重读 → 格式尺寸正确 → 质量门禁通过 → 成果登记成功 → 界面可重开 → 项目记录关联 → 交付成功 | IMPLEMENTED（部分）：离线闸门 W3/T3/O1 已验证；端到端未 VERIFIED | stage7/stage8 | 按九步闸门补端到端用例，把每一步落成可断言检查 |
