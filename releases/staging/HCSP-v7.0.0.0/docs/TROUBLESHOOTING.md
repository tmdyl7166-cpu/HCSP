# 故障排查 (TROUBLESHOOTING.md)

**版本**：v6.3.2.1  
**基线**：最终落地声明.md §十七、逻辑设计说明书.md

## 一、常见问题与排查

| 问题 | 可能原因 | 排查方法 |
|------|----------|----------|
| 程序无法启动 | Python 环境缺失、依赖未安装 | 运行 `setup.bat` 重新安装 |
| 启动后界面空白 | PySide6 问题、显卡驱动 | 使用 `run_console.bat` 查看错误输出 |
| 模型无法加载 | 模型文件缺失、损坏、哈希不匹配 | 在模型中心重新下载/校验模型 |
| 换脸效果差 | 来源人脸检测失败、模型未就绪 | 检查 YuNet/ArcFace/Inswapper 状态 |
| 视频导出失败 | FFmpeg 缺失、音轨编码问题 | 检查 `app/core/video_write.py` 日志 |
| 摄像头打不开 | 设备被占用、驱动问题 | 检查设备管理器，关闭其他占用摄像头的程序 |
| 虚拟摄像头不可见 | DLL 未注册、驱动未加载 | 运行 `tools\install_virtualcam.bat`，重启目标应用 |
| 内存无限增长 | 模型会话未释放、任务未取消 | 重启程序，检查 `app/core/job_scheduler.py` |
| 授权验证失败 | TOTP 时钟不同步、激活码错误 | 检查系统时间，重新输入激活码 |

## 二、日志位置

| 日志 | 路径 | 说明 |
|------|------|------|
| 应用日志 | `Logs/application.log` | 主程序运行日志 |
| 任务日志 | `Logs/task.log` | 任务执行日志 |
| 模型日志 | `Logs/model.log` | 模型加载和推理日志 |
| API 日志 | `Logs/api.log` | API 调用日志 |
| 错误日志 | `Logs/error.log` | 异常和错误日志 |
| 性能日志 | `Logs/perf_*.json` | 帧级性能指标 |
| VRAM 日志 | `Logs/vram.log` | 显存监控日志 |

## 三、环境自检命令

```powershell
# 语法检查
.venv\Scripts\python.exe -m compileall -q app installer tools packaging

# 环境自检
.venv\Scripts\python.exe -m tools.env_check

# 随包资源校验
.venv\Scripts\python.exe -m tools.verify_bundled_assets

# 构建前预检
.venv\Scripts\python.exe packaging\build_release.py --preflight-only
```

## 四、关联文档

- [最终落地声明.md](../最终落地声明.md)：§十七 最终需要消除的项目问题
- [开发/KNOWN_LIMITATIONS.md](./development/KNOWN_LIMITATIONS.md)：当前版本已知限制
- [性能与画质基线.md](performance/性能与画质基线.md)：性能监控与基准
