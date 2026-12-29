# HCSP 部署指南（DEPLOYMENT_GUIDE.md）

> 阶段 E 交付物。部署与验收规范。
> 版本：v8.0 基线。适用平台：Windows 10 / 11 x64。
> 本文明确两条不同的工作流程：Windows 开发环境流程、用户安装版流程。
> 所有命令均以当前项目真实存在的脚本为准，不得写入未经检查的虚构命令。

---

## 1. 概述

HCSP 有两类部署场景，必须严格区分：

1. **Windows 开发环境**：面向开发人员，源码运行，需 Python 虚拟环境与依赖。
2. **用户安装版**：面向最终用户，EXE 安装包，首次启动自动初始化，无需用户了解模型与工具链。

基础合成能力与增强 AI（分析 AI / 生成 AI）明确区分：基础合成能力安装时自动准备，增强 AI 由用户主动选择。

---

## 2. Windows 开发环境流程

### 2.1 环境要求

| 项目 | 要求 |
|---|---|
| 操作系统 | Windows 10 / 11 x64 |
| Python | 3.10+（推荐 3.12，x64） |
| 依赖 | `requirements.txt` |
| 虚拟环境 | `python -m venv .venv` |

### 2.2 初始化步骤

```powershell
# 1. 克隆仓库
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

# 5. 运行单元测试
python -m tools.test_runner --suite unit

# 6. 启动开发模式
python -m app.main
```

### 2.3 常用验证命令

```powershell
# 版本一致性检查
python -m tools.quality_gates.verify_versions

# 静态代码检查
python -m tools.quality_gates.static_check

# 报告一致性检查
python -m tools.quality_gates.verify_reports

# 各测试套件
python -m tools.test_runner --suite unit
python -m tools.test_runner --suite pipeline
python -m tools.test_runner --suite ai
python -m tools.test_runner --suite regression
```

### 2.4 开发目录与数据

- `Models/`、`Projects/`、`Outputs/`、`Settings/`、`Logs/`、`Backups/`、`sp/` 为运行数据目录，由 `app/core/paths.py` 派生，不入版本库。
- 开发环境下 `HCSP_HOME` 环境变量可覆盖根目录。
- 升级或重新打包不得删除上述用户数据目录。

---

## 3. 用户安装版流程

### 3.1 安装与首次启动（两层）

#### 第一层：基础安装与自动初始化

用户下载 EXE 安装包，安装完成后首次启动，程序自动执行：

1. 检测 Windows 版本和系统架构。
2. 检测 CPU、内存、GPU、显存和可用磁盘空间。
3. 检测运行环境、必要组件和系统依赖。
4. 检测现有模型、模型版本和文件完整性。
5. 根据设备能力选择适用的基础合成配置。
6. 安装或补齐基础合成工具及必要模型。
7. 验证模型加载、工具调用和基本合成链路。
8. 生成设备能力报告。
9. 初始化完成后进入主界面。

**基础合成能力**：用户安装后应当具备的最低可用能力，安装时自动准备。
**增强 AI 能力**：分析 AI、生成 AI，以及可选的更高级本地模型和 API，由用户主动选择。

不能因为用户没有安装分析 AI 或生成 AI，就导致基本 AR 合成功能不可用。

#### 第二层：用户自主选择增强 AI

- **分析 AI**：负责理解素材、分析人物、制定处理计划、检查质量。可选配置 API 或本地模型。
- **生成 AI**：负责用户主动发起的内容生成任务。可选配置 API 或本地模型。
- **基础合成引擎**：负责实际的人物处理、融合、恢复、视频处理和质量检查。安装时自动准备。

分析 AI 和生成 AI 为两个独立能力配置，不强制绑定到同一个模型。例如，用户可以使用 API 分析素材，同时使用本地模型执行生成任务；也可以完全使用本地模型，或者暂时不启用增强 AI。

### 3.2 用户安装包内置资源与下载策略

| 资源类型 | 来源 | 说明 |
|---|---|---|
| 安装包内置资源 | 随 EXE 打包 | 基础合成模型与工具（YuNet、ArcFace、Inswapper、GFPGAN 等随包模型）、FFmpeg、OBS 虚拟摄像头 DLL、Qt/OpenCV/ONNX Runtime |
| 首次启动自动下载资源 | 根据设备能力补齐 | 基础合成工具及必要模型的缺失部分 |
| 用户手动选择资源 | 用户在设置中配置 | 分析 AI 本地模型、生成 AI 本地模型、API 密钥 |
| 下载失败处理 | 重试、隔离、报错 | 下载失败不阻塞基础合成，提示用户并保留可重试入口 |
| 离线部署 | 无网络环境 | 仅使用安装包内置资源，增强 AI 显示未配置，基础合成可用 |
| 磁盘空间管理 | 检测可用空间 | 空间不足时提示，拒绝安装超出空间的模型 |
| 模型校验 | SHA256 | 下载或内置模型均按可信清单校验哈希，校验不通过拒绝使用 |
| 安装修复 | 首次启动自检 | 缺失或损坏的基础模型在首次启动时自动补齐 |
| 升级数据保护 | 用户数据目录保留 | 升级时 `Projects/`、`Outputs/`、`Settings/`、`Models/` 等不被删除 |

### 3.3 用户进入工作台后

10. 用户进入工作台（六个入口）。
11. 任务执行（AR 合成 / AI 生成 / 虚拟摄像头）。
12. 成果保存（自动保存到项目和成果管理）。

---

## 4. 首次启动初始化流程（FIRST_START_INITIALIZATION）

详见 `docs/deployment/FIRST_START_INITIALIZATION.md`。核心内容：

- 基础安装包已经包含的资源：基础合成模型、工具、FFmpeg、虚拟摄像头 DLL、运行库。
- 首次启动需要下载的资源：根据设备能力补齐的基础模型缺失部分。
- 用户自行选择安装的增强资源：分析 AI 本地模型、生成 AI 本地模型、API 配置。
- 不能把所有模型都默认塞入安装包。

---

## 5. 模型管理与部署

- 基础合成模型：安装时自动准备，随包内置，SHA256 校验。
- 分析 AI 本地模型：用户在设置中下载/安装，可选。
- 生成 AI 本地模型：用户在设置中下载/安装，可选。
- API 配置：用户在设置中填写密钥与 Base URL，可选。
- 模型状态分：not_downloaded / downloading / downloaded / verified / installed / loading / loaded / testing / ready / failed / unloaded；仅 `ready` 标记为可用于正式任务。

---

## 6. 用户版构建与发布验证

由管理员端完成，不在用户安装包中暴露。

1. 管理员选择配置，确定用户版功能（基础合成、视频处理等）。
2. 一键构建独立用户 EXE（`packaging/build_release.py`）。
3. 依赖收集：仅收集 `app/`，不收集 `admin_console/`、`installer/`、`tools/`。
4. 版本信息写入（`APP_VERSION` 以 `app/core/paths.py` 为准）。
5. 发布校验：版本一致、随包资源哈希、静态检查、测试套件。
6. 发布管理：版本、依赖、安装资源和发布验证。

管理员端还应能查看用户版本的实际能力清单（基础合成已包含、视频处理已包含、本地分析模型用户自行安装、API 分析用户自行配置、AI 生成用户自行选择配置）。

---

## 7. 验收标准

- 开发环境和用户安装环境明确区分。
- 基础模型和增强 AI 明确区分。
- 首次启动初始化流程完整（9 步）。
- 模型下载和 API 配置流程明确。
- 用户版构建边界明确（管理端代码不入用户包）。
- 离线部署策略明确（无网络时基础合成仍可用）。

---

**文档版本**：v8.0 基线  
**关联文档**：`docs/deployment/FIRST_START_INITIALIZATION.md`、`docs/deployment/USER_INSTALLATION.md`、`docs/development/DEVELOPMENT_SETUP.md`、`docs/deployment/PACKAGING.md`、`docs/deployment/RELEASE_VALIDATION.md`
