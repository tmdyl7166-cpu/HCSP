# packaging/ 打包配置

> 职责：把 `app/` 打成可分发产物（onedir / 安装器 / 卸载器）。**只放构建配置，不放业务代码。**

## 1. 文件

| 文件 | 作用 |
| --- | --- |
| `build_release.py` | 发布构建入口：读版本 → 跑 PyInstaller → 产物归位 |
| `app.spec` | 应用主体打包（onefile） |
| `app_onedir.spec` | 应用主体打包（onedir，安装包内使用） |
| `installer.spec` / `uninstaller.spec` | 安装器 / 卸载器打包 |
| `version_app.txt` / `version_installer.txt` / `version_uninstaller.txt` | PyInstaller 版本资源（与 `APP_VERSION` 对齐，由 `verify_versions` 校验） |
| `requirements-build.txt` | 仅构建期依赖 |
| `yl.ico` | 产物图标 |

## 2. 构建纪律

- 版本号唯一来源是 `app/core/branding.py` 的 `APP_VERSION`；改版本必须同步三个 `version_*.txt`，否则 `python -m tools.quality_gates.verify_versions` 会失败；
- 新增隐式导入（插件、子模块）必须同步 `.spec` 的 `hiddenimports`，否则打包后运行时报 `ModuleNotFoundError`；
- 新增随包资源（模型、证书、说明书）必须同步 `.spec` 的 `datas` 与 `tools/quality_gates/verify_bundled_assets.py` 的清单；
- **图标源**：应用图标由 `tools/make_icon.py` 从 `assets/brand/yl.jpg` 生成，不再从根目录取图。

## 3. 验证

```powershell
python -m tools.quality_gates.verify_versions
python -m tools.quality_gates.verify_bundled_assets
```

## 4. 相关文档

- 打包与发布流程：`docs/deployment/打包与发布.md`
- 内置化与离线交付：`docs/deployment/内置化与离线交付.md`
- 干净机器验收：`docs/deployment/CLEAN_MACHINE_ACCEPTANCE.md`
