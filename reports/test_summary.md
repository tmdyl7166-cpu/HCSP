# 自动化测试报告（suite=all）

- 生成时间：2026-12-22 17:25:58
- 测试项：69（通过 27 / 失败 5 / 错误 0 / 未执行 37；其中超时 0）
- 用例计数：819
- 耗时：150.93 秒

| 测试项 | 套件 | 级别 | 结果 | 用例数 | 耗时(s) | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| test_tracking_fsm | unit,pipeline | T1 | 通过 | 23 | 0.32 | 实时跟踪状态机 |
| test_realtime_liveswapper | unit,pipeline | T1 | 通过 | 11 | 0.79 | LiveSwapper 实时接入 |
| test_video_task | unit,pipeline | T1 | 通过 | 22 | 2.71 | 视频分段/续跑/镜头级状态 |
| test_quality_loop | unit,ai,pipeline | T1 | 通过 | 9 | 0.4 | 质量闭环与 Agent 规则优化 |
| test_model_service | unit | T1 | 通过 | 9 | 0.2 | 统一模型服务 |
| test_generative | unit,ai | T1 | 通过 | 6 | 0.47 | 生成式服务接口（不伪造成功） |
| test_shot_plan | unit,ai,pipeline | T1 | 通过 | 12 | 0.34 | 多镜头任务管理 |
| test_task_manager | unit | T1 | 通过 | 13 | 0.89 | 统一任务状态与队列 |
| test_task_ui | unit,integration | T1 | 通过 | 5 | 1.24 | 任务管理界面（离屏 Qt） |
| test_ai_workbench | unit,ai,pipeline | T1 | 失败 | 8 | 0.34 | AI 工作台全流程 |
| test_workbench_flow | unit,ai,pipeline | T1 | 失败 | 31 | 35.33 | AI 工作台闭环与异常治理（v6.3.2） |
| test_workbench_ui | unit,integration,ai | T1 | 失败 | 6 | 57.79 | AI 工作台界面集成（离屏 Qt） |
| test_security | unit | T1 | 失败 | 17 | 2.01 | 安全与数据完整性 |
| test_camera_lifecycle | unit,integration | T1 | 失败 | 12 | 7.87 | 摄像头生命周期（mock 设备） |
| test_virtual_camera | unit,integration | T1 | 通过 | 14 | 1.59 | 虚拟摄像头（mock 内核对象） |
| selftest_policy | unit,ai | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_scene_change | unit | T1 | 通过 | 6 | 0.26 |  |
| selftest_ai_presets | unit,ai | T1 | 通过 | 15 | 0.08 |  |
| selftest_report | unit | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_diagnose | unit | T1 | 通过 | 4 | 0.15 |  |
| selftest_hardware | unit | T1 | 通过 | 18 | 0.72 |  |
| selftest_quality | unit | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_identity | unit | T1 | 通过 | 7 | 0.27 |  |
| selftest_temporal | unit | T1 | 通过 | 7 | 0.26 |  |
| selftest_occlusion_gate | unit | T1 | 通过 | 9 | 0.45 |  |
| selftest_opt | unit,pipeline | T1 | 通过 | 28 | 0.48 |  |
| selftest_backend | unit | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_ai | unit,ai | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_audio | unit,pipeline | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_performance_monitor | unit | T1 | 通过 | 8 | 5.04 |  |
| selftest_model_hotswap | unit | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_degradation | unit | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_session_lifecycle | unit | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_pipeline | pipeline | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_resume | pipeline | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_rework | pipeline | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_micro | pipeline | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_cancel | pipeline | T1 | 通过 | 10 | 1.18 |  |
| selftest_queue | pipeline | T1 | 通过 | 17 | 1.88 |  |
| selftest_serial_queue | pipeline,integration | T1 | 通过 | 0 | 1.29 |  |
| selftest_video_ai | pipeline | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_replan | ai | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_retry_auto | ai | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_fallback | ai | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_ai_page | ai,integration | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_analysis | ai | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| smoke_test | integration | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_ui_new | integration | T1 | 通过 | 72 | 2.03 |  |
| selftest_layout_fit | integration | T1 | 通过 | 181 | 2.76 |  |
| selftest_no_scroll | integration | T1 | 通过 | 142 | 15.4 |  |
| selftest_ui_layout_v2 | integration | T1 | 通过 | 57 | 2.06 |  |
| verify_v601 | regression,integration | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_v61 | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_v621 | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_v623 | regression | T1 | 未执行 | 0 | 0.0 | 需要 Windows 平台（DPAPI 密钥加密等仅 Windows 可用） |
| selftest_v625 | regression | T1 | 通过 | 40 | 4.33 |  |
| verify_ai_workbench | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_vcam | integration | T1 | 未执行 | 0 | 0.0 | 未注册虚拟摄像头驱动，需要真实环境验证 |
| selftest_vcam_app | integration | T1 | 未执行 | 0 | 0.0 | 未注册虚拟摄像头驱动，需要真实环境验证 |
| selftest_realtime | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_realtime_tracking | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_ort_perf | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_perf_p0 | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_vram | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_tracking | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_swap | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_person | regression | T2 | 未执行 | 0 | 0.0 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_api_activation | regression | T1 | 未执行 | 0 | 0.0 | 需要外部网络/API（设置 HCSP_TEST_NETWORK=1 才执行） |
| selftest_chrome_vcam | regression | T1 | 未执行 | 0 | 0.0 | 需要外部网络/API（设置 HCSP_TEST_NETWORK=1 才执行） |

## 未执行项（需要外部环境验证 / 超时）

- **selftest_policy**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_report**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_quality**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_backend**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_ai**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_audio**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_model_hotswap**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_degradation**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_session_lifecycle**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_pipeline**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_resume**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_rework**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_micro**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_video_ai**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_replan**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_retry_auto**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_fallback**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_ai_page**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_analysis**：缺少随包模型文件（Models/），需要外部环境准备
- **smoke_test**：缺少随包模型文件（Models/），需要外部环境准备
- **verify_v601**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_v61**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_v621**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_v623**：需要 Windows 平台（DPAPI 密钥加密等仅 Windows 可用）
- **verify_ai_workbench**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_vcam**：未注册虚拟摄像头驱动，需要真实环境验证
- **selftest_vcam_app**：未注册虚拟摄像头驱动，需要真实环境验证
- **selftest_realtime**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_realtime_tracking**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_ort_perf**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_perf_p0**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_vram**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_tracking**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_swap**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_person**：缺少随包模型文件（Models/），需要外部环境准备
- **selftest_api_activation**：需要外部网络/API（设置 HCSP_TEST_NETWORK=1 才执行）
- **selftest_chrome_vcam**：需要外部网络/API（设置 HCSP_TEST_NETWORK=1 才执行）

## 失败项

- **test_ai_workbench**（rc=1）：详见 reports/test_results.json
- **test_workbench_flow**（rc=1）：详见 reports/test_results.json
- **test_workbench_ui**（rc=1）：详见 reports/test_results.json
- **test_security**（rc=1）：详见 reports/test_results.json
- **test_camera_lifecycle**（rc=-6）：详见 reports/test_results.json

## 测试项登记（目标 / 输入 / 预期）

| 测试项 | 测试目标 | 输入数据 | 预期结果 | 是否执行 | 实际结果 |
| --- | --- | --- | --- | --- | --- |
| test_tracking_fsm | 验证跟踪状态机 7 状态流转、身份再确认、低置信度策略、超时清理与结构化原因 | 构造的关键点/检测框序列、假身份相似度 matcher | 所有断言通过（23 用例） | 是 | 通过 |
| test_realtime_liveswapper | 验证 LiveSwapper 真实接入跟踪状态机（参考帧、平滑器清理、多脸、场景切换、错误计数） | 合成 160×120 模拟帧 + 脚本化检测器 + 假引擎 | 所有场景断言通过（10 用例） | 是 | 通过 |
| test_video_task | 验证视频任务分段、断点校验、镜头级质量/返工、音画一致性、失败保留恢复数据与清理 | 临时目录合成的 64×64 小视频与断点文件 | 所有断言通过（16 用例） | 是 | 通过 |
| test_shot_plan | 验证镜头表重建/保真、镜头级独立需求与参数、返工历史、评分统计与拆分 | 内存构造的分段表与镜头表 JSON | 所有断言通过（12 用例） | 是 | 通过 |
| test_task_manager | 验证统一状态、优先级、暂停/恢复/取消、耗时与历史记录持久化 | 临时状态文件 + 假 worker（QTimer 延迟完成） | 所有断言通过（11 用例） | 是 | 通过 |
| test_task_ui | 验证任务页列表/暂停/恢复/优先级/取消/重试/历史记录与运行中任务暂停提示 | 离屏 QApplication + 假主窗口 + 假 worker | 所有断言通过（5 用例） | 是 | 通过 |
| test_ai_workbench | 验证多参考照片/混合素材/多镜头/确认门禁/生成式边界/失败重规划/自动返工/保存续跑/报告 | 假分析器、假执行器、假生成式服务 | 所有断言通过（8 用例） | 是 | 失败 |
| test_workbench_flow | 验证项目管理/损坏恢复/并发保存、素材变更重检、多镜头操作、一致性、交付拼接校验、取消续跑、统一任务中心调度与受控异常记录 | 临时目录合成小视频/小图 + 假执行器/假生成式服务/JobScheduler | 所有断言通过（25 用例） | 是 | 失败 |
| test_workbench_ui | 验证 AI 页面工作台模式切换、界面完整闭环、失败不显示虚假成功、项目保存恢复、取消续跑、任务中心定位项目/镜头与 1024×640 布局 | 离屏 QApplication + MainWindow + 假执行器/假分析器/假生成式 | 所有断言通过（6 用例） | 是 | 失败 |
| test_security | 验证密钥日志脱敏、模型 SHA256 严格校验、卸载路径越权拦截、子进程无 shell、静态检查 0 error | 临时模型文件 + 假模型管理器 | 所有断言通过（11 用例） | 是 | 失败 |
| test_camera_lifecycle | 验证 CameraPage 采集/启动/停止/释放/重新启动、线程退出、资源释放、阻塞读取保护 | FakeCapture 模拟设备 + QApplication 离屏 | 所有断言通过（11 用例） | 是 | 失败 |
| test_virtual_camera | 验证 ObsSharedCam 线程安全、资源释放、共享内存结构、停止后不再写入 | MockK32 模拟 kernel32 共享内存 API | 所有断言通过（12 用例） | 是 | 通过 |
| selftest_policy | 验证策略层拦截命令/路径字段、夹紧越界参数、纠正类型（需要换脸引擎可用） | 构造的恶意/越界计划 JSON | 14 项检查全部通过 | 否 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_quality | 验证质量评估（需要真实模型与素材） | 演示素材 + 随包模型 | 质量评估各项指标与结论符合基线 | 否 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_opt | 验证优化路径（嵌入复用、质评、分片策略、峰值内存可读等） | 构造的统计/分段/素材参数 | 28 项检查全部通过 | 是 | 通过 |
| selftest_backend | 验证推理后端可用性（需要 arcface 等随包模型） | 随包模型目录 | 后端检查全部通过；缺模型时记为未执行 | 否 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_audio | 验证视频换脸 + 音轨合并（需要真实模型与演示素材） | 演示视频 + 随包模型 | 音轨保留且成片校验通过 | 否 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_model_hotswap | 验证模型热更换/回滚（需要随包模型） | Models/ 下的模型版本 | 热更换与回滚流程通过 | 否 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_ai_page | AI 一键处理页端到端自检（真实界面/线程/引擎：预览方案→改参→确认执行） | assets/demo 演示素材 + 随包模型 | 页面流程、确认门禁与执行结果检查全部通过 | 否 | 缺少随包模型文件（Models/），需要外部环境准备 |
| smoke_test | 端到端冒烟：项目加载 → 场景切换 → 人物选择 → 预览 → 视频/图片导出 | 本地已保存的 5 人合影/视频项目 + 随包模型 | 冒烟检查全部通过；缺项目或模型时记为未执行 | 否 | 缺少随包模型文件（Models/），需要外部环境准备 |
| verify_v601 | v6.0.1 界面/交互验收 29 项（含确认合成按钮需换脸引擎就绪） | 离屏主窗口 + 随包模型 | 29/29 通过 | 否 | 缺少随包模型文件（Models/），需要外部环境准备 |
| selftest_v623 | 验证 Alibaba MaaS（YL4API）激活与生成（密钥走 Windows DPAPI） | 离屏界面 + 模拟 API 响应（需要 Windows 平台） | 24/24 通过 | 否 | 需要 Windows 平台（DPAPI 密钥加密等仅 Windows 可用） |
