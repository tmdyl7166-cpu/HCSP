# 运行数据目录说明

> 覆盖 `Projects/`、`Outputs/`、`Cache/`、`Logs/`、`Backups/`、`Settings/` 六个运行期目录。
> 这些目录**由代码自动创建**，全部来自 `app/core/paths.py`，不入版本库，卸载时按用户选择保留。
> 因为它们的规则完全一致，统一在本文件说明，不再每个目录各写一份 README。

## 1. 总表

| 目录 | 常量（`app/core/paths.py`） | 放什么 | 可删 |
| --- | --- | --- | --- |
| `Projects/` | `PROJECTS_DIR` | 用户项目：素材索引、任务参数、处理中间态 | 会丢项目，删除前导出 |
| `Outputs/` | `OUTPUTS_DIR` | 最终产物：成片、导出图、报告 | 会丢成果 |
| `Cache/` | `CACHE_DIR` | 可重建缓存；`Cache/tmp/` = `TEMP_DIR` 临时中间文件 | 可随时删 |
| `Logs/` | `LOGS_DIR` | 运行日志、错误日志、崩溃记录 | 可删，排障时要先留证 |
| `Backups/` | `BACKUPS_DIR` | 自动备份与恢复点 | 可删，但会失去回滚能力 |
| `Settings/` | `SETTINGS_DIR` | 用户配置、预设、密钥引用（`secret_store` 加密） | **不可随手删**，会丢配置 |

## 2. 路径解析规则（必须理解）

`app/core/paths.py` 的三个根：

| 根 | 含义 |
| --- | --- |
| `BUNDLE_ROOT` | 只读：程序本体（源码态 = 仓库根，冻结态 = 安装目录）。`RESOURCES_DIR`、`ASSETS_DIR` 挂在这里 |
| `APP_ROOT` | 可写：六个运行数据目录都挂在它下面；可用环境变量 `HCSP_HOME` 覆盖 |
| `VENDOR_DIR` | `APP_ROOT/vendor`，第三方二进制 |

推论：

- 装到 `Program Files` 时 `APP_ROOT` 必须是可写位置（`HCSP_HOME` 指向用户目录），否则写盘会失败；
- 任何模块都不得自己拼 `Path.cwd() / "Outputs"`，必须用常量；
- `ensure_dirs()` 负责启动时建目录，新增目录要同时加常量与调用点。

## 3. 清理与排障

```powershell
# 安全清理：只清缓存与临时文件
Remove-Item -Recurse -Force .\Cache\*
# 查看最近错误
Get-Content .\Logs\error.log -Tail 100
```

排障顺序：先看 `Logs/`，再看 `Cache/tmp/` 里最后一次的中间文件，最后动 `Settings/`（改前先备份）。

## 4. 相关文档

- 打包与安装路径：`docs/deployment/打包与发布.md`
- 干净机器验收：`docs/deployment/CLEAN_MACHINE_ACCEPTANCE.md`
- 排障手册：`docs/TROUBLESHOOTING.md`

## 5. 可选增强工具（v7.0.1 起）

十项增强工具的权重**不进安装包**，统一落用户数据目录，安装到 `Program Files` 也可写：

| 常量 | 路径 | 用途 |
| --- | --- | --- |
| `USER_DATA_ROOT` | `%LOCALAPPDATA%\HCSP`（可用 `HCSP_USER_DATA` 覆盖） | 用户数据根 |
| `TOOLS_DIR` | `%LOCALAPPDATA%\HCSP\Tools\<tool_id>\` | 运行时补齐的工具权重 |
| `TOOL_RUNTIME_DIR` | `%LOCALAPPDATA%\HCSP\Runtime\` | Sidecar 等运行时组件状态 |
| `TOOL_DOWNLOAD_DIR` | `%LOCALAPPDATA%\HCSP\Cache\downloads\` | `.part` 续传与原始来源文件（含 pkl） |
| `TOOL_MANIFESTS_DIR` | `%LOCALAPPDATA%\HCSP\Manifests\` | 工具状态与清单镜像 |
| `TOOL_LOG_DIR` | `%LOCALAPPDATA%\HCSP\Logs\tool_*.log` | 安装/运行/探活/升级日志 |

例外：**BiSeNet 人脸解析**按用户决策内嵌，落 `Models\face_parsing\bisenet_face_parsing.onnx`，只读、随安装包。
`MediaPipeWorker` 是随包组件目录（`{app}\MediaPipeWorker`），其 `.task` 模型仍走 `Tools\mediapipe\`。

写法约束：新增工具一律通过 `app/core/tools/tool_paths.py` 解析路径，禁止各模块自己拼字符串；
详见 `docs/operations/TOOL_ASSET_LOCK.md`。
