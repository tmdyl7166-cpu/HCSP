# 夜灵 AI Face Studio 回滚步骤

**版本：4.2 · 2026-12-21 · 适用于 v6.2.3 / v6.2.2 / v6.2.1 / v6.1.0 / v6.0.1 / v6.0.0 → v5.2.2 回滚（v5.2.2 → v5.2.1 回滚保留在文末）**

> **v6.2.3 补充（2026-12-21）**：v6.2.3 回滚方式与 v6.2.2 相同（同一卸载器卸载、安装上一版安装包；上一版建议用 v6.2.2）。v6.2.3 只在 `Settings/app.json` 新增 `image_ai_y4_api_key` 与 `image_ai_api_activated/verified/base_url/model` 四个字典里的 `YL4API` 条目，旧版会忽略未知键、不影响启动；`settings_schema` 仍为 621，未新增或改动项目文件字段、输出格式与随包模型，回滚无需迁移配置或删除 `Models/` 文件（旧版会忽略已保存的 YL4API 密钥，重新安装 v6.2.3 后仍可用）。

> **v6.2.2 补充（2026-12-20）**：v6.2.2 回滚方式与 v6.2.1 完全相同（同一卸载器卸载、安装上一版安装包；上一版建议用 v6.2.1）。v6.2.2 相对 v6.2.1 只改了 AR 左栏画布排版（界面层）与版本号，未新增或改动任何 `Settings/app.json` 键、项目文件字段或随包模型，回滚无需迁移配置或删除 `Models/` 文件。

> **v6.2.1 补充（2026-12-20）**：v6.2.1 回滚方式与 v6.1.0 相同（同一卸载器卸载、安装上一版安装包；上一版建议用 v6.1.0）。`Settings/app.json` 新增 `settings_schema`（一次性迁移标记），旧版会忽略该字段；迁移已写入的 `restore_auto_select`、`identity_fallback_enabled`、`ort_intra_op_threads` 以及设置页补齐的 `swap_boost_auto`、`swap_pixel_boost_realtime`、`realtime_max_side`、`upscale_scale`、`tracking_key_every`、`perf_parallel_tiles`、`segmentation_backend` 等键在旧版中无副作用。v6.2.1 不新增随包模型，回滚无需删除 `Models/` 文件。

> **v6.1.0 补充（2026-12-20）**：v6.1.0 回滚方式与 v6.0.x 相同（同一卸载器卸载、安装上一版安装包；上一版建议用 v6.0.1 或 v5.2.2）。  
> v6.1.0 新增的 `Settings/app.json` 字段（`landmarker_backend`、`face_parsing_backend`、`swap_face_parsing`、`swap_face_parsing_realtime`、`illumination_match_enabled`、`illumination_match_strength`、`illumination_shadow_aware`、`smart_scheduler_enabled`、`quality_report_enabled`、`restore_auto_select`、`restore_auto_trigger`、`upscale_auto`、`upscale_use_model`、`upscale_scale`、`segmentation_backend`、`tracking_hold_frames`、`tracking_redetect_every`、`realtime_quality_preview`）在旧版中会被忽略（不影响启动）；  
> v6.1.0 可选放置的 `Models/mediapipe/`、`Models/face_parsing/`、`Models/upscaler/`、`Models/sam2/`（及 CodeFormer 权重）在旧版中不会被使用，可保留或手动删除；  
> v6.1.0 的换脸/质量报告/跟踪状态机改动不影响项目文件与输出格式兼容性。

> **v6.0.1 补充（2026-12-20）**：v6.0.1 与 v6.0.0 的回滚方式完全相同（卸载用同一卸载器、安装 v5.2.2 安装包）。
> 仅需额外注意：v6.0.1 新增的 `Settings/app.json` 字段 `image_ai_api_verified`、`image_ai_api_base_url`、
> `image_ai_api_model`、`image_ai_proxy`、`image_ai_use_system_proxy` 在 v6.0.0 / v5.2.2 中会被忽略（不影响启动），
> 回滚后如仍要用 API 作图 AI，请在旧版的模型中心重新激活一次密钥。

> **v6.0.0 回滚到 v5.2.2 的补充说明（2026-12-20）**
>
> - v6.0.0 卸载/安装 v5.2.2 的步骤与下文一致（`卸载.exe --target` + 上一版安装包），用户数据目录保留；
> - v6.0.0 新增的 `Models/llama/`（Qwen3-VL-2B）与 `Models/generation/`（本地 YL 模型 1/2/3）在 v5.2.2 中不会被使用，可保留（占磁盘）或手动删除；
> - `Settings/app.json` 中 v6.0.0 新增字段（`ai_engine` / `ai_analysis_*` / `image_ai_*`）在 v5.2.2 中会被忽略；v5.2.2 的 `ai_provider` / `ai_model` / `ai_api_key` 等字段在 v6.0.0 中保留但不再生效；
> - v5.2.2 依赖 Ollama，回滚后如仍需本机语言模型，请恢复 Ollama 运行时；
> - v6.0.0 的 `Settings/app.json` 中 API 密钥为 DPAPI 密文，v5.2.2 的模型中心可读取 `ai_api_key`，但 `image_ai_y1/y2/y3_api_key` 需要重新在模型中心填写。

> 2026-12-20：v5.2.2 第 9 次构建（`dist/夜灵 AI Face Studio 安装程序.exe` 1,191,291,510 B / SHA256 `6d42caed…`，2026-12-20 06:33:34）仍为 v5.2.2，回滚对象与步骤如下不变。

## 一、回滚适用场景

当 v5.2.2 安装包在真机上出现以下情况时，可执行回滚：
- 安装后无法启动或首启崩溃；
- 核心功能（换脸、修复、质量检测、虚拟摄像头）出现广泛回归；
- 卸载器 `--target` 校验或 `--purge` 行为异常；
- 其他阻塞用户正常使用的严重缺陷。

## 二、回滚前准备

1. 确认已下载上一版 v5.2.1 安装包（`dist/夜灵 AI Face Studio 安装程序.exe`，历史版本备份）。
2. 确认 v5.2.2 安装目录（默认 `%LOCALAPPDATA%\NightSpiritAIFaceStudio`）。
3. 用户个人数据（`Projects/`、`Outputs/`、`Models/`、`Cache/`、`Settings/`、`Backups/`、`Logs/`）在普通卸载时会被保留，无需额外备份；如执行 `--purge` 彻底卸载，这些目录会被删除，建议事先备份。

## 三、回滚步骤

### 步骤 1：卸载 v5.2.2

**方式 A：普通卸载（推荐，保留用户数据）**

```powershell
# 以当前用户权限运行，无需管理员
<安装目录>\卸载.exe --target "<安装目录>" --quiet
```

示例：
```powershell
%LOCALAPPDATA%\NightSpiritAIFaceStudio\卸载.exe --target "%LOCALAPPDATA%\NightSpiritAIFaceStudio" --quiet
```

预期结果：
- 程序文件、授权文件、快捷方式、卸载登记被删除；
- `Projects/`、`Outputs/`、`Models/` 等用户数据目录被保留；
- 退出码 0。

**方式 B：彻底卸载（删除全部用户数据，不可恢复）**

```powershell
<安装目录>\卸载.exe --target "<安装目录>" --purge --yes
```

预期结果：
- 除程序文件外，`Projects/`、`Outputs/`、`Models/`、`Cache/`、`Settings/`、`Backups/`、`Logs/` 均被删除；
- 退出码 0。

### 步骤 2：验证卸载完成

- 确认安装目录不再包含 `夜灵 AI Face Studio.exe`、`卸载.exe`、`install.json`。
- 确认 `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\NightSpiritAIFaceStudio` 注册表项已删除。
- 如执行了普通卸载，确认 `Projects/`、`Outputs/` 等用户数据目录仍存在。

### 步骤 3：安装上一版 v5.2.1

```powershell
# CLI 安装（需 TOTP 动态码或永久激活码）
dist\夜灵 AI Face Studio 安装程序.exe --code <验证码> --target %LOCALAPPDATA%\NightSpiritAIFaceStudio --no-shortcuts --no-registry
```

预期结果：
- `install.json` 版本为 5.2.1；
- `Settings\license.dat` 存在；
- `Models/` 下 8 个随包模型文件齐全；
- 退出码 0。

### 步骤 4：首启验证

- 双击安装目录下的 `夜灵 AI Face Studio.exe`，主程序正常启动；
- 六个入口（项目概览、AI 智能合成工作台、AR 手动合成、成果内容、虚拟摄像头、系统设置）均可进入；
- 换脸、修复等核心功能可正常执行。

## 四、回滚后检查清单

| 检查项 | 预期结果 |
|--------|---------|
| 安装目录版本 | `install.json` 中 `version` 为 `5.2.1` |
| 授权状态 | `Settings\license.dat` 存在，启动无授权弹窗（若之前永久激活） |
| 随包模型 | `Models/` 下 8 个文件存在，`versions.json` 中 `sha256` 非空 |
| 六个入口 | 均能进入，无空白页 |
| 照片换脸 | 可正常产出结果，身份相似度达标 |
| 虚拟摄像头 | 可注册并输出，无蓝屏 |

## 五、注意事项

1. **版本不兼容**：v5.2.2 的 `install.json` 与 v5.2.1 不完全兼容，回滚前务必先卸载 v5.2.2，再安装 v5.2.1，避免版本文件混淆。
2. **用户数据保留**：普通卸载不删除 `Projects/`、`Outputs/`、`Models/`，回滚后可继续使用；如执行 `--purge`，用户数据将被永久删除，无法恢复。
3. **授权绑定**：永久激活与本机指纹绑定，回滚到同一台机器不影响；如更换硬盘或改盘符，永久授权会失效，需重新激活。
4. **证据留存**：回滚操作请保留卸载退出码、安装退出码、首启截图，作为回滚记录归档。

---

© 2026 夜灵工作室（NightSpirit Studio）。保留所有权利。