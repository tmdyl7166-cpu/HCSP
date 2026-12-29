# HCSP 开发环境搭建（DEVELOPMENT_SETUP.md）

> 阶段 E 交付物。面向开发人员的源码运行环境搭建说明。
> 版本：v8.0 基线。内容迁移自 `START_HERE_CN.md`，命令以当前项目真实存在的脚本为准。

---

## 1. 环境要求

| 项目 | 要求 |
|---|---|
| 操作系统 | Windows 10 / 11 x64 |
| Python | 3.10+（推荐 3.12，x64） |
| 依赖 | `requirements.txt` |
| 测试依赖 | `pytest pytest-cov` |

## 2. 搭建步骤

```powershell
# 1. Fork & Clone
git clone https://github.com/tmdyl7166-cpu/HCSP.git
cd HCSP

# 2. 创建虚拟环境
python -m venv .venv
.\.venv\Scripts\activate

# 3. 安装开发依赖
pip install -r requirements.txt
pip install pytest pytest-cov

# 4. 验证环境
python -c "import app; from app.core.paths import APP_VERSION; print(f'Version: {APP_VERSION}')"

# 5. 运行测试
python -m tools.test_runner --suite unit

# 6. 启动开发模式
python -m app.main
```

## 3. 常用命令

| 命令 | 说明 |
|---|---|
| `run.bat` | GUI 模式，优先使用 `pythonw.exe`，单实例检测 |
| `run_console.bat` | 控制台模式，始终使用 `python.exe`，适合调试 |
| `setup.bat` | 全新安装向导，包含依赖、模型下载向导 |
| `python -m app.main` | 直接 Python 启动（需已安装依赖） |
| `python -m tools.test_runner --suite unit` | 单元测试 |
| `python -m tools.test_runner --suite pipeline` | 视频任务流水线测试 |
| `python -m tools.test_runner --suite ai` | AI 模型与推理测试 |
| `python -m tools.test_runner --suite regression` | 回归测试 |
| `python -m tools.quality_gates.verify_versions` | 版本一致性检查 |
| `python -m tools.quality_gates.static_check` | 静态代码检查 |
| `python -m tools.quality_gates.verify_reports` | 报告一致性检查 |

## 4. 目录与数据

- `Models/`、`Projects/`、`Outputs/`、`Settings/`、`Logs/`、`Backups/`、`sp/` 为运行数据目录，由 `app/core/paths.py` 派生，不入版本库。
- 根目录可由环境变量 `HCSP_HOME` 覆盖。
- 升级或重新打包不得删除上述用户数据目录。

## 5. 发布流程（管理员端）

1. 确认 `app/core/paths.py` 中 `APP_VERSION` 与 `APP_BUILD_DATE` 正确。
2. 运行 `packaging/build_release.py --layout onefile` 生成单文件 EXE。
3. 运行 `verify_versions()` 确保版本文本一致。
4. 运行 `verify_bundled_assets()` 确保 DLL SHA256 校验。
5. 运行 `stage_models()` 将必需模型打入包内。
6. 生成安装包并上传至 releases。

管理员功能不入用户安装包；打包仅收集 `app/`，不收集 `admin_console/`、`installer/`、`tools/`。

---

**关联文档**：`docs/deployment/DEPLOYMENT_GUIDE.md`、`docs/deployment/PACKAGING.md`、`docs/deployment/RELEASE_VALIDATION.md`
