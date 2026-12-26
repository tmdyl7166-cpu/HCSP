# 阶段六 · 实时摄像头 / 虚拟摄像头验收报告

- 验收时间：2026-12-24
- 运行环境：Windows 本机（offscreen 虚拟机），Python 3.12.10，OpenCV 4.14.0，NumPy 2.5.5，PySide6 6.12.1，ONNX Runtime CPU
- 验收方式：`.tmp/probe_stage6.py` 静态核查 + 本机可自动化项实测；报告台账 `stage6_report.json`
- 边界声明：本阶段清单明确要求“在物理 Windows 环境验证”。offscreen 虚拟机无物理摄像头、未安装 OBS，凡依赖真实设备/真人/消费者端识别的项一律标 **NOT RUN**，不冒充通过。

## 一、验收结论

| 分组 | 结论 | 说明 |
| --- | --- | --- |
| 摄像头枚举与可用探测 | PASS（方法级） | `vcam.enumerate_devices()` 正常返回；本机枚举到 0 台设备，归类为“没有检测到摄像头”，未把“打不开”混成“无设备” |
| 虚拟摄像头 DLL 存在性 | PASS | `vendor/obs-virtualcam/obs-virtualcam-module64.dll`，239 888 字节 |
| DLL 完整性哈希 | PASS | SHA-256 `cd6585…9311`，与 `vendor/obs-virtualcam/sha256.txt` 清单一致；`verify_vendor_assets()` 通过 |
| 内置滤镜注册表状态 | WARN（本机未注册） | `registered()=false`：HKCU/HKLM 均无该滤镜 InprocServer32；属安装器/首启注册步骤，非本轮打包环境状态 |
| OBS Studio 安装探测 | WARN（本机未装） | `_obs_installed()=false`；builtin 共享内存后端不依赖 OBS，OBS 仅为 pyvirtualcam 回退后端 |
| NV12 色彩布局 | PASS（方法级） | 640×360：Y 平面 230 400 字节、交错 UV 平面 115 200 字节，帧字节 345 600；三槽队列偏移计算正确 |
| 共享内存生命周期 | PASS | 同名映射占用保护生效；写入 11 帧后 close，`OpenFileMappingW` 取不到已释放句柄；close 幂等 |
| RealtimeService 空闲行为 | PASS | 未运行时 inference_fps / camera_frames / processed / avg_ms 全为 0，不编造帧率；非法索引打开失败且不崩溃；shutdown 释放正常 |
| UI 复用共享服务 | WARN（架构一致性缺口） | 见第三节：界面层未走 `RealtimeService`，保留自有采集与换脸实例 |
| 物理摄像头 / 真人实时换脸 / 性能 / OBS·浏览器识别 | NOT RUN | 需物理设备、真人出镜与消费者端实测，见第五节 |

台账统计：**PASS 10 · WARN 3 · FAIL 0 · NOT RUN 7**（`stage6_report.json`）。

## 二、虚拟摄像头链路（代码 + 实测）

### 2.1 后端选择

`app/core/realtime.py:VirtualCamera` 两个后端：

1. **builtin（主）**：`app/core/vcam.py:ObsSharedCam` 直接写 OBS 虚拟摄像头共享内存（`OBSVirtualCamVideo`，3 个 NV12 帧槽，头部 80 字节），**不需要 OBS 主程序**；滤镜 DLL 为随包提取的 `obs-virtualcam-module64.dll`。
2. **obs（回退）**：`pyvirtualcam` + 本机 OBS Studio。本机 **未安装 `pyvirtualcam`**，该回退后端当前不可用；builtin 是唯一可用路径。

### 2.2 实测记录

| 检查项 | 结果 | 证据 |
| --- | --- | --- |
| DLL 存在 | PASS | 239 888 字节 |
| DLL 哈希匹配 | PASS | expected/actual 均为 `cd6585bc6baf4189ca77d8e57e8b18482f31fccef1cf7722159cd179dfca9311` |
| 哈希不符拒绝注册 | 代码保证 | `vcam.registered()` / `ensure_registered()` 先过 `verify_vendor_assets()`，哈希不符不注册 |
| 同名共享内存占用 | PASS | 第二次 `open()` 抛 `RuntimeError` |
| 停止后映射释放 | PASS | close 后重开同名映射句柄为空 |
| close 幂等 | PASS | 重复调用不抛错 |
| NV12 转换 | PASS（布局） | BGR→I420 后拆 Y / 交错 UV，平面尺寸符合 NV12；观感色彩仍需消费者端复测 |

### 2.3 注册与首启

- `app/main.py:251` 先 `ensure_vendor_assets()` 复制 DLL，`:260` 调 `vcam.ensure_registered()` 写 **HKCU**（不需要管理员），幂等；已机器级注册则不重复写 HKCU。
- 本机探针未走 `main.py` 启动流程，故 `registered()=false`；正式安装/首启后应再读一次注册表确认。安装脚本：`tools/install_virtualcam.py`。

## 三、代码架构核查（用户点名项）

### 3.1 UI 是否统一复用共享服务 —— 存在重复采集逻辑（WARN）

| 文件 | 引用 RealtimeService | 引用 CameraCapture | 自有 VideoCapture | 自建 LiveSwapper | 自建 VirtualCamera |
| --- | --- | --- | --- | --- | --- |
| `app/ui/camera_page.py` | 否 | 否 | 是 | 是 | 是 |
| `app/ui/pages_extra.py` | 否 | 否 | 否 | 是（实为回调 `page_camera.live`） | 是（导入） |
| `app/ui/main_window.py` | 否 | 否 | 否 | 否 | 否 |

- 服务层 `RealtimeService`（`app/application/realtime_service.py`）封装了 `CameraCapture` / `LiveSwapper` / `VirtualCamera`，但 **UI 没有引用它**；`CameraCapture` 目前仅被 `RealtimeService` 使用，界面层实际是一条独立链路。
- `camera_page.py` 自己维护：枚举后台线程 `_DeviceScanWorker`、`cv2.VideoCapture`、抓帧线程 `_FrameGrabber`、`LiveSwapper`、`VirtualCamera`。
- **影响**：采集/释放/错误归类/统计在两处各写一份，后续摄像头行为变更容易只改一边。建议后续把界面采集收敛到 `RealtimeService`（或明确 service 层为唯一采集入口、UI 只做展示与信号绑定）。本轮为验收，未改生产代码。

### 3.2 设备枚举顺序：DShow 与 Qt 序号一致性

- 主路径：`vcam.directshow_names()`（pygrabber/DirectShow）取名字，`_probe_camera_index` 与 `CameraCapture.open()` 均以 **CAP_DSHOW** 后端按同一序号打开；`camera_page.py` 枚举线程也是先 DShow 名字、再 `cv2.VideoCapture(i, CAP_DSHOW)`。名字↔序号在同一套 DShow 枚举内对齐。
- 回退路径风险：DShow 枚举为空时退到 `QMediaDevices.videoInputs()`（只有名字、无序号），而打开仍走 DSHOW 序号。两套枚举顺序在个别机器上可能不一致，**此时“选中的设备名”与“真正打开的序号”存在错位风险**。本机两类枚举均为 0，无法实测对齐，留作物理机复核项。

## 四、现有自动化测试回归

| 测试套件 | 结果 | 说明 |
| --- | --- | --- |
| `tests.media.test_virtual_camera`（12 项） | PASS | 共享内存布局、占用保护、并发 push/close、关闭后不写入、stop 复位后端 |
| `tests.integration.test_realtime_liveswapper`（11 项） | PASS | 连续换脸、遮挡重现身份新建轨迹、新人进入、场景切换重置、超时清理、错误计数、停止释放资源 |
| `tests.media.test_camera_lifecycle`（12 项，FakeCapture mock） | 隔离运行 PASS | 正常启停、重复启动不多开线程、打开失败、断开恢复、阻塞读取保护、无 VideoCapture 泄漏、退出释放 |

> 备注：三个套件合并一次性运行时，在 `test_app_exit_releases_all` 收尾出现一次 0xC0000409 崩溃；单独运行 `test_camera_lifecycle` 12 项全过，判断为 offscreen 下跨套件 Qt 线程/应用退出交互，非用例断言失败，物理机复测时一并观察。

## 五、NOT RUN（必须物理 Windows 环境补测）

| 项 | 所需条件 |
| --- | --- |
| 内置/USB 摄像头：列表、名称、可用性、被占用、打开、真实画面、关闭重开、断开重连 | 接物理摄像头，另一软件占用设备模拟 |
| 实时换脸：单人静止/移动、左右转头、多人、遮挡、离开清轨迹、重现、光线变化 | 真人出镜，实时预览逐场景核对身份不串位、轨迹不漂移 |
| 性能：FPS、每帧/检测/换脸耗时、CPU/GPU/显存/内存、读取失败次数 | 真实连续采集 + 真实引擎负载采样；注意**采集帧率 ≠ 换脸处理帧率**，`performance_stats.fps` 为处理侧帧率 |
| OBS 取景识别、浏览器取景识别虚拟摄像头 | 安装 OBS 并在 OBS/浏览器摄像头选择器确认 |
| 画面冻结、NV12 色彩观感、边缘/色差 | 消费者端实际画面比对 |
| 停止后消费者侧共享内存释放、退出软件重开 OBS 仍识别 | OBS/浏览器作为消费者在线复测 |

## 六、残留与建议

1. **架构收敛（P2）**：界面层与 service 层双采集栈，建议后续统一到 `RealtimeService`，消除 `CameraCapture` 与 UI 自有 `VideoCapture` 的重复维护。
2. **枚举回退错位（P2）**：Qt 回退枚举拿到名字后用 DSHOW 序号打开，物理机多设备时需核对“选中名称 = 打开设备”；必要时回退路径也应按名称匹配设备序号。
3. **物理机验收前置**：正式打包安装后先确认 `registered()=true`、DLL 哈希仍匹配，再在 OBS/浏览器里看得到 “OBS Virtual Camera”，最后做真人实时换脸与连续长时稳定性观察。
