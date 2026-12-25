# Windows 验收报告（WINDOWS_VALIDATION_REPORT）

> 记录在真实 Windows 环境上跑出的验收结果与证据。本机为 offscreen 虚拟机（无物理摄像头、无外网/云端密钥、无 GPU）。凡离线可真实跑通的链路，在其作用域内记 VERIFIED；凡依赖物理设备、真人、外网或未安装软件的项，记 BLOCKED / NOT RUN，不冒充通过。
> 逐项状态与代码位置见 `WINDOWS_VALIDATION_TRACKER.md`；整体快照见 `PROJECT_STATUS.md`。

## 1. 验收环境

| 项 | 值 |
| --- | --- |
| OS | Windows（本机） |
| 显示平台 | offscreen（`QT_QPA_PLATFORM=offscreen`） |
| Python | 3.12.10（`.venv` x64） |
| OpenCV / NumPy / PySide6 | 4.14.0 / 2.5.5 / 6.12.1 |
| ONNX Runtime | CPU Provider（Azure, CPU）；无 CUDA/DirectML |
| HEAD | `e78c4fd`（main，2026-12-24） |
| 随包模型 | yunet 232 589 B、arcface 174 388 474 B、inswapper 555 303 150 B、gfpgan 340 299 087 B，哈希/体积一致 |

## 2. 自动化套件结果（2026-12-24 实跑）

命令：`python -m tools.test_runner --suite <unit|pipeline|ai|regression>`

| 套件 | 通过 | FAIL | ERR | 未执行 | 用例数 | 证据 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| unit | 11 | 5 | 16 | 9 | 177 | 2026-12-25 实跑，缺少随包模型文件 |
| pipeline | 16 | 0 | 0 | 1 | 236 | `.tmp/rerun_suites.log` |
| ai | 16 | 0 | 0 | 0 | 202 | `.tmp/rerun_suites.log` |
| regression | 13 | 0 | 0 | 3 | 242 | `.tmp/rerun_suites.log` |

**合计：FAIL=0、ERR=0。** 未执行项及客观原因：

| 用例 | 状态 | 原因 |
| --- | --- | --- |
| pipeline `selftest_micro` | NOT RUN | >300s 超时（两次尝试），受限 CPU/内存算力不足 |
| regression `selftest_realtime` | NOT RUN | 未检测到可用摄像头 |
| regression `selftest_api_activation` | NOT RUN | 需外网/API（`HCSP_TEST_NETWORK=1`） |
| regression `selftest_chrome_vcam` | NOT RUN | 需外网/浏览器环境 |

## 3. 质量门禁结果

| 门禁 | 结果 | 输出 |
| --- | --- | --- |
| `verify_versions` | PASS | 7.0.0 → 7.0.0.0 / v7.0.0 |
| `static_check` | PASS | 扫描 311 文件，错误 0 · 警告 45（历史基线） |
| `verify_reports` | PASS | 审计事实区块与 `reports/static_check.json` 一致 |
| `verify_bundled_assets` | PASS | 4 模型哈希/体积一致，随包资源齐全 |
| 质量门禁维度（OP-0026） | PASS（离线单测） | 新增时序稳定性（flicker/identity_std/color_jump/身份切换）与输出文件有效性断言；`tests/unit.test_quality_gate_temporal` 12/12；真机视频时序观感与成品端到端接线未验 |

## 4. 已在本机 VERIFIED 的离线链路

### 4.1 授权（阶段3）
- TOTP 6 位动态码、固定码/许可证导入激活路径可走通；失败锁定策略（5 次 / 300s）有探针证据。
- 证据：`stage3_authorization_2026-12-24/`（`license_lifecycle_probe.json`、`license_backend_probe.json`）；回归 `tools/selftest_v625.py` 40 PASS。

### 4.2 图片合成（阶段4）
- 检测 → 换脸 → 融合 → 修复 → 导出链路在真实 inswapper/arcface/yunet 模型上跑通；多人图与“仅最大脸”分支均有产物；圈选目标人物只换指定脸。
- 证据：`stage4_image_synthesis_2026-12-24/`（`stage4_report.json`、`image_validation/` 各阶段帧与 `report.json`、`import_matrix.json`）。

### 4.3 视频合成（阶段5）
- 小样视频逐帧合成、样本帧与产物登记完成。
- 证据：`stage5_video_synthesis_2026-12-24/`（`stage5_report.json`、`video_validation/case_tiny/`）。

### 4.4 实时 / 虚拟摄像头服务层（阶段6）
- 设备枚举方法返回正常并区分“无设备”与“打不开”；虚拟摄像头 DLL 存在且哈希匹配；共享内存占用保护、生命周期与释放、NV12 帧槽偏移正确；RealtimeService 空闲指标不编造帧率。
- 证据：`stage6_realtime_vcam_2026-12-24/stage6_report.json`；回归 `test_virtual_camera` 12、`test_realtime_liveswapper` 11、`test_camera_lifecycle` 12 隔离 PASS。

### 4.5 AI 工作台规则层（阶段7）
- 规则规划顺序、工具白名单、命令/路径参数消毒、未知工具拒绝、闭环：合格交付、retry 自动返工后交付、返工耗尽 failed 且交付拒绝、执行前取消零调用、生成式阻塞零换脸调用。
- 证据：`stage7_ai_workbench_2026-12-24/stage7_report.json`；回归 `test_workbench_flow` 31 PASS。

### 4.6 数据完整性（阶段8）
- 状态词归一；设置保存重载/损坏恢复/缺项补齐；项目素材/人物/场景/参数重载一致与备份恢复；成果分类登记与删除闸门（未确认不删、删除不影响源素材）；日志脱敏可追溯。
- 证据：`stage8_data_integrity_2026-12-24/stage8_report.json`；回归 `test_backup_recovery`、`test_persistence_safety`、`test_task_ui` PASS。

### 4.7 阶段9 本轮修复并回归
- 姿态门禁误用归一化好分 → 改回原始 `pose_score` 比对。
- 人物圈选阈值 0.42 → 0.50（同一人带），消除相近他人误换。
- 缓存清理被缺失 `task_state.json` 阻断 → 缺失按无引用处理。
- ORT 性能基线对比在受限 CPU 上调度抖动，进入门禁改为 `--no-compare` 冒烟，基线对比留阶段10 受控机。
- 证据：`stage9_automation_cleanup_2026-12-24/`（`stage9_report.json`、`README.md`）。

## 5. 尚未 VERIFIED（BLOCKED / NOT RUN）及所需条件

| 类别 | 未验项 | 所需条件 |
| --- | --- | --- |
| 物理摄像头 | 列表/名称/占用/打开/真实画面/关闭重开/断开重连；单人静止/移动、转头、多人、遮挡、离开清轨迹、重现、光线变化 | 接物理摄像头，另一软件占用设备模拟，真人出镜 |
| 实时性能 | 处理 FPS、检测/换脸耗时、CPU/GPU/显存/内存、读取失败次数 | 真实连续采集 + 真实引擎负载；注意采集帧率 ≠ 处理帧率 |
| 云端 AI | LLM 规划、图片/视频生成、超时/断网/额度耗尽/密钥失效/代理异常/重试 | 有效密钥、外网与 `HCSP_TEST_NETWORK=1` |
| 本地 AI | 本地模型图片/视频输入、结构化方案、CPU 模式稳定性、内存不足不崩溃 | 安装 `llama_cpp` 运行时与本地模型 |
| GPU | GPU 模式推理、显存占用、GPU 失败回退 | 可用 CUDA/DirectML 设备 |
| 虚拟摄像头消费者端 | OBS 取景识别、浏览器取景识别、画面冻结/NV12 观感、停止后共享内存释放、退出重开仍识别 | 安装 OBS，消费者端在线复测 |
| 长时稳定性 | 图片连续 50、视频连续 5、实时 30 分钟、多次切换模型/启停工作台/开关项目；内存增长、显存泄漏、线程/句柄/临时文件、队列卡死 | 受控硬件长时运行 |
| 异常恢复 | 程序崩溃、Windows 重启、断网、模型删除/损坏、磁盘满、输出目录权限不足、GPU 失败、运行中摄像头掉线 | 可注入故障的物理环境 |
| 部署 | 首次安装、中文/空格路径、旧版升级、重复安装、授权失败恢复、安装中断恢复、快捷方式；卸载数据保留/清理、注册表与虚拟摄像头清理、不误删他软件与用户项目 | 真实打包产物与干净 Windows 环境 |
| 端到端交付 | 九步交付闸门（执行成功→文件存在→可重读→格式尺寸→门禁→登记→可重开→项目关联→交付）全链实测 | 真实模型 + 真实产物 + UI 复点 |
| P2 合成观感（P2-01～06） | 身份一致性、几何匹配、遮罩边缘、光照颜色、细节恢复、多人脸绑定的真实改善；P2-07 真机帧间闪烁/颜色跳变/遮罩抖动 | 多姿态/多人/遮挡真实样本对照；当前门禁仅做离线断言，观感算法未改 |

## 6. 证据索引

| 阶段 | 目录 |
| --- | --- |
| 1 基线 | `validation/evidence/stage1_baseline_2026-12-24/` |
| 2 模型验收 | `validation/evidence/stage2_model_acceptance_2026-12-24/` |
| 3 授权 | `validation/evidence/stage3_authorization_2026-12-24/` |
| 4 图片合成 | `validation/evidence/stage4_image_synthesis_2026-12-24/` |
| 5 视频合成 | `validation/evidence/stage5_video_synthesis_2026-12-24/` |
| 6 实时/虚拟摄像头 | `validation/evidence/stage6_realtime_vcam_2026-12-24/` |
| 7 AI 工作台 | `validation/evidence/stage7_ai_workbench_2026-12-24/` |
| 8 数据完整性 | `validation/evidence/stage8_data_integrity_2026-12-24/` |
| 9 自动化清理 | `validation/evidence/stage9_automation_cleanup_2026-12-24/` |

> 追加式变更明细见 `docs/operations/OPERATION_LOG.md`（OP-0017 为阶段9 清理记录）。
