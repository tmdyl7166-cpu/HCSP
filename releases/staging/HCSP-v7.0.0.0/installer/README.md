# installer/ 安装与卸载程序

> 职责：安装器主程序与卸载器逻辑（打包配置在 `packaging/`，不在这里）。

## 1. 文件

| 文件 | 作用 |
| --- | --- |
| `app_installer.py` | 安装器主程序：路径选择、许可协议、组件检查、写注册表、创建快捷方式、调用卸载器注册 |
| `uninstaller.py` | 卸载逻辑：停止进程、清理安装目录、保留用户数据（可勾选）、清理注册表与快捷方式 |

## 2. 改动时必须同步

- `packaging/installer.spec`、`packaging/uninstaller.spec` 的入口与 `hiddenimports`；
- `packaging/version_installer.txt`、`packaging/version_uninstaller.txt` 的版本；
- 安装器界面用例：`tests/acceptance/test_installer_safety.py`；
- 验收判据：`docs/testing/INSTALLER_GUI_ACCEPTANCE.md`（界面逐项）与 `docs/deployment/CLEAN_MACHINE_ACCEPTANCE.md`（干净机器全流程）。

## 3. 安全红线

- 卸载**默认不删** `Projects/`、`Outputs/`、`Settings/`，删除必须由用户显式勾选；
- 安装过程不得静默写系统级 PATH、不得关闭杀软、不得联网下载未校验文件；
- 任何对 `Program Files` 之外的写入必须记录到安装日志。

## 4. 验证

```powershell
python tools\\verification\\manual\\test_install.py   # 安装路径与注册表检查
python -m pytest tests/acceptance -q
```
