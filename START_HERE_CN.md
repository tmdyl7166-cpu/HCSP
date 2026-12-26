# HCSP Windows 本机版 — 使用前必读

## 1. 当前交付性质

这是基于用户提供的 `HCSP-main (2).zip` 制作的整理修复候选包。它包含源代码、应用资源、安装脚本、测试与诊断工具；不是已经在用户 Windows 电脑上完成摄像头、OBS、GPU、全部模型和云 API 实测的最终验收包。

## 2. Windows 启动

1. 解压整个目录到不含中文/特殊符号的路径，例如 `D:\HCSP`。
2. 安装 64 位 Python 3.12（建议 3.12.x），安装时勾选 Add Python to PATH。
3. 双击 `setup.bat`，等待虚拟环境、Python 依赖和模型安装流程结束。
4. 确认安装窗口最后没有 `[失败]`，再双击 `run_console.bat` 首次启动并检查完整日志。
5. 确认正常后可使用 `run.bat` 启动。

如果模型下载被跳过或失败，软件界面中的相应 AI/换脸功能不会因此自动具备可用模型。请在「设置/模型管理」中检查模型状态；不要把“程序窗口能打开”视为模型推理已通过。

## 3. 模型与外部环境

本压缩包的 `Models` 目录不含模型权重（只有 `.gitkeep`）。模型需由安装器/模型管理器下载，或按模型管理器要求放入指定目录并通过哈希校验。CPU 环境可以运行部分流程，但速度和可用能力取决于模型、内存及媒体分辨率。实时虚拟摄像头还需要 Windows 驱动/权限及 OBS 或其他消费者的实际验证。

云端 AI 功能还需要用户自行配置有效 API 凭据和网络访问；本包不包含任何云 API 密钥。

## 4. 本轮代码修复

- 修正 `app.main` 中业务初始化函数的调用签名不匹配。
- 补齐 `QDialog` 导入，避免启动门禁判断时出现 `NameError`。
- TOTP 验证成功后写入本机激活记录，启动入口随后重新读取记录确认激活状态。
- 成果索引读取损坏或写入失败时不再错误返回 `registered=True`；使用临时文件替换索引，失败时返回明确原因。
- 增加 TOTP 激活记录持久化单元测试。

## 5. 当前验证结果与限制

在制作环境中执行：

- `python -m compileall -q app tools tests`：通过。
- `python -m unittest tests.unit.test_login_auth -v`：10 项通过。
- `tests.integration.test_p0_startup_contracts`：因制作环境未安装 PySide6，涉及应用服务导入的 5 项报错，2 项 Qt 窗口测试跳过；这不是通过结果，必须在 Windows 安装依赖后重跑。

## 6. 授权记录安全边界

当前授权实现是客户端本地 TOTP/固定激活码白名单与本地 JSON 激活记录。TOTP 激活记录可持久化，但该 JSON 记录没有密码学完整性保护，也没有在本轮补齐可靠的设备绑定/反篡改机制。因此不能把它描述为强防破解授权。请勿将本包用于需要强授权防复制的商业发布，直到设备绑定、记录完整性和完整启动门禁在 Windows 真机上通过独立验收。

## 7. 建议的 Windows 验收命令

在项目根目录 PowerShell 执行：

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tools tests
.\.venv\Scripts\python.exe -m unittest tests.unit.test_login_auth -v
.\.venv\Scripts\python.exe -m unittest tests.integration.test_p0_startup_contracts -v
.\.venv\Scripts\python.exe -m tools.diagnostics.environment.env_check
```

将以上命令的完整输出、`run_console.bat` 启动日志、模型管理器状态、实际图片/视频样例结果、摄像头与 OBS 消费端测试结果保存到 `validation/evidence/`。只有实际运行通过的项目才能标记为 `REAL_VERIFIED`。
