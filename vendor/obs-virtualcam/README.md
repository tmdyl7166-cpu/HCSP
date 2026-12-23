# 内置虚拟摄像头模块（来自 OBS Studio）

本目录里的 `obs-virtualcam-module64.dll` 是 **OBS Studio 的 Windows 虚拟摄像头输出滤镜**，
不是本项目自己编译的代码。为了做到“装好即用、不需要再装 OBS 主程序”，这里只内嵌了这一个模块，
并由本项目用 Python 实现 OBS 的帧写入端。

## 来源与版本

- 工程：https://github.com/obsproject/obs-studio
- 版本：OBS Studio 33.0.3（Windows x64 官方发布包）
- 原路径：`OBS-Studio-33.0.3-Windows-x64.zip` → `core/win-dshow/data/obs-virtualcam-module64.dll`
- 源文件：`plugins/win-dshow/virtualcam-module/`（`virtualcam-module.cpp`、`virtualcam-filter.cpp`、
  `placeholder.cpp`、`sleepto.c` 等），构建时链接
  `shared/obs-tiny-nv12-scale`、`shared/obs-shared-memory-queue`、`deps/libdshowcapture`。
- 校验：文件 239,888 字节；CLSID `{A3FCE0F5-3493-419F-958A-ABA1250EC20B}`；
  设备名 `OBS Virtual Camera`；注册到 DirectShow 的 `VideoInputDeviceCategory`。
- **设备名不能改**：模块内部会校验 `OBS Virtual Camera` 这个名称，改成别的名字（例如品牌名）会导致读回黑屏；产品界面只用它作为兼容标识，不代表需要安装 OBS。
- **Windows 系统相机/设置列表看不到它**：Windows「相机」应用和系统设置相机列表使用 Media Foundation，OBS 虚拟摄像头是 DirectShow 滤镜，按设计不会出现在那里；桌面通讯软件和浏览器可以通过 DirectShow 选择。

## 许可

该 DLL 及其源码遵循 **GPL-2.0**（OBS Studio 的许可，全文见同目录 `COPYING`）。
本项目不修改该 DLL，只把它作为独立组件随包分发；按 GPL-2.0 要求：

- 本目录保留完整许可文本；
- 对应源码可从上面的工程地址与版本标签获取；
- 若你需要再分发本程序，请一并遵守 GPL-2.0 对“该组件”的要求（保留许可与来源说明）。

## 它怎么工作（为什么不需要 OBS 进程）

OBS 的虚拟摄像头是“共享内存 + DirectShow 滤镜”两段式：

1. 滤镜 DLL 注册成系统摄像头，被 Telegram Desktop / WhatsApp / Facebook 网页 / Chrome / Zoom / Teams 等当作普通摄像头打开；
2. 滤镜每帧从共享内存 `OBSVirtualCamVideo` 读取 NV12 画面（协议见
   `plugins/win-dshow/shared-memory-queue.c`）；
3. 原版由 OBS 主程序写这块共享内存；本项目用 `app/core/vcam.py` 直接写入，
   所以不启动 OBS 也能出画面。

共享内存布局（与 C 结构体一致，80 字节头 + 3 个 32 字节对齐的帧槽）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| write_idx / read_idx | u32 | 写入/读取帧序号 |
| state | u32 | 0 无效 / 1 启动中 / 2 就绪 / 3 停止 |
| offsets[3] | u32×3 | 三个帧槽偏移 |
| type | u32 | 0 = 视频 |
| cx / cy | u32 | 宽高 |
| interval | u64 | 帧间隔（100ns） |
| 每槽 | u64 时间戳 + NV12(Y 全尺寸 + 交错 UV) | |

## 注册方式（无需管理员）

官方脚本用 `regsvr32` 写 `HKLM\SOFTWARE\Classes`，需要管理员。本项目改为
**当前用户注册**（`HKCU\Software\Classes`）：写 CLSID、InprocServer32（ThreadingModel=Both）、
以及 `CLSID\{860BB310-5D01-11D0-BD3B-00A0C911CE86}\Instance\{...}` 下的 FriendlyName/CLSID。
同机同用户的 64 位程序即可枚举到该摄像头。程序启动时会自动完成这一步（`vcam.ensure_registered()`），
也可以手动执行 `tools/install_virtualcam.py`（带枚举验证）或双击 `tools\install_virtualcam.bat`。

卸载：`python -m tools.install_virtualcam --uninstall`。

## 已知边界

- 只内嵌 64 位模块；32 位程序（少数老软件）看不到该摄像头。
- 需要 64 位 Windows；Windows 7 未测试。
- 同一时间只能有一个程序占用共享内存（第二个程序启动会提示“共享内存已被占用”）。
- 摄像头输出格式默认 1280×720@30，实际以消费端协商为准（滤镜会自动缩放 NV12）。

