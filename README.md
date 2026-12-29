# HCSP（夜灵 AI Face Studio）

本地智能合成工作站（Local Intelligent Synthesis Workstation）

**版本**：`APP_VERSION = "7.0.0.2"`（v7.0.0.2，文件版本 7.0.0.2；以 `app/core/paths.py` 为唯一版本源）  
**运行平台**：Windows 10 / 11 x64（不支持 ARM64、32 位、Windows 7/8）  
**开发方**：NightSpirit Studio  
**文档基线**：v8.0 文档与架构重构阶段

---

## 1. HCSP 是什么

HCSP 是一套面向普通用户的一体化本地智能合成工作站。

HCSP **不是**一个需要用户理解模型、算法和工具链的 AI 技术平台，也不是把多个 AI 模型、工具和界面简单堆叠在一起的桌面程序。

用户只需：

1. 打开软件。
2. 选择人物。
3. 导入照片或视频。
4. 选择合成目标。
5. 点击开始。
6. 等待自动处理。
7. 查看最终结果和处理报告。
8. 保存到项目和成果管理。

底层模型选择、工具调度、处理顺序、参数调整、质量检查和返工，均由软件自动完成。用户不需要了解任何底层算法，也不需要知道每次处理到底调用了什么工具。

## 2. 产品组成（三个层次，一套产品）

| 层次 | 面向人群 | 职责 | 是否进入用户安装包 |
|---|---|---|---|
| **管理员配置与发布中心** | 管理员、开发人员 | 产品功能配置、基础工具组、模型配置、API 配置、本地模型配置、处理流程、质量标准、授权管理、用户版构建、发布管理 | 否 |
| **用户智能合成工作站** | 最终用户 | AR 合成、AI 生成、虚拟摄像头、项目与成果、运行监控、设置 | 是 |
| **智能处理引擎** | 供两端调用的共享内核 | 设备能力识别、任务理解、任务规划、工具调度、图片/视频/AR 合成、融合、恢复、质量评估、自动返工、成果输出 | 是（用户端内核） |

- 管理员负责配置和构建产品；用户负责使用产品；智能处理引擎把用户操作自动转化为实际处理结果。
- 管理员功能不得进入普通用户安装包。

## 3. 用户端六个主要入口

1. **AR 合成**：人物选择、素材导入、自动合成、实时预览。
2. **AI 生成**：生成任务、素材理解、生成结果和管理。
3. **虚拟摄像头**：摄像头选择、实时画面、运行状态。
4. **项目与成果**：项目、素材、任务记录、最终成果。
5. **运行监控**：设备状态、处理进度、模型状态、异常报告。
6. **设置**：模型下载、API 配置、本地模型、基本偏好。

普通用户不应看到复杂的底层工具注册表、算法参数和模型内部名称。

## 4. 基础能力与增强 AI

- **基础合成能力**：用户安装后应当具备的最低可用能力，安装时自动准备，缺失则基础 AR 合成不可用。
- **分析 AI**：理解素材、分析人物、制定处理计划、检查质量。可选配置 API 或本地模型。
- **生成 AI**：用户主动发起的内容生成任务。可选配置 API 或本地模型。

分析 AI 与生成 AI 为两个独立能力配置，不强制绑定到同一个模型。未配置增强 AI 时，基础合成仍可使用。

## 5. 快速开始

### 5.1 开发环境（源码运行）

```powershell
# 1. 克隆仓库
git clone https://github.com/tmdyl7166-cpu/HCSP.git
cd HCSP

# 2. 创建虚拟环境
python -m venv .venv
.\.venv\Scripts\activate

# 3. 安装开发依赖
pip install -r requirements.txt

# 4. 验证环境
python -c "import app; from app.core.paths import APP_VERSION; print(f'Version: {APP_VERSION}')"

# 5. 运行单元测试
python -m tools.test_runner --suite unit

# 6. 启动开发模式
python -m app.main
```

### 5.2 用户安装包

用户下载 EXE 安装包，安装完成后首次启动，程序自动执行设备检测、基础能力初始化与自检，然后进入主界面。详见 `docs/deployment/USER_INSTALLATION.md` 与 `docs/deployment/FIRST_START_INITIALIZATION.md`。

构建用户安装包由管理员端完成，详见 `docs/deployment/PACKAGING.md`。

## 6. 项目目录说明

```
HCSP/
├── README.md                      # 本文件，项目总入口
├── PRODUCT_OVERVIEW.md            # 产品最终目标说明书（需求权威来源）
├── SYSTEM_ARCHITECTURE.md         # 全局系统架构说明
├── PROJECT_STATUS.md              # 项目真实状态（已迁移至 docs/operations/）
├── DEVELOPMENT_GUIDE.md           # 开发统一规范
├── DEPLOYMENT_GUIDE.md            # 部署指南
├── RELEASE_GUIDE.md               # 发布指南
├── CHANGELOG.md                   # 变更记录
├── CONTRIBUTING.md                # 贡献指南
├── LICENSE
├── EULA.md
├── requirements.txt               # Python 依赖
├── run.bat                        # GUI 启动（登记入口）
├── run_console.bat                # 控制台启动（登记入口）
├── setup.bat                      # 安装向导（登记入口）
├── run_tests.bat                  # 测试入口（登记入口）
├── app/                           # 用户端程序（独立运行，不含管理端功能）
├── admin_console/                 # 管理端程序（与 app 隔离，不入用户包）
├── shared/                        # 跨模块契约：数据结构、接口、Schema
├── packaging/                     # 打包配置与安装器
├── tools/                         # 诊断、验证、构建、维护工具
├── tests/                         # 单元/集成/端到端/质量/打包测试
├── docs/                          # 文档体系（见 docs/README.md 索引）
├── Models/                        # 模型存放（用户运行数据，不入版本库）
├── Projects/                      # 用户项目（用户运行数据，不入版本库）
├── Outputs/                       # 处理输出（用户运行数据，不入版本库）
├── Settings/                      # 用户设置（用户运行数据，不入版本库）
├── Logs/                          # 运行日志（用户运行数据，不入版本库）
├── Backups/                       # 备份（用户运行数据，不入版本库）
├── sp/                            # 验证素材（受保护，不得删除）
├── vendor/                        # 第三方二进制（obs-virtualcam 等）
├── assets/                        # 静态资源（图标、UI 文件）
├── releases/                      # 发行版本说明
├── reports/                       # 运行期报告（不入版本库）
├── validation/                    # 验收证据（不入版本库）
├── Cache/                         # 临时缓存（运行期）
├── Backups/                       # 运行期备份
└── .kilo/                         # Kilo 配置（工具内部，不入产品包）
```

用户数据与程序代码分离：`Models/`、`Projects/`、`Outputs/`、`Settings/`、`Logs/`、`Backups/`、`sp/` 等用户资源和运行数据必须有清晰的存储策略，升级或重新打包不得删除这些数据。

## 7. 开发环境要求

| 项目 | 要求 |
|---|---|
| 操作系统 | Windows 10 / 11 x64 |
| Python | 3.10+（推荐 3.12） |
| 依赖 | `requirements.txt` |
| UI 框架 | PySide6 |
| 模型推理 | ONNX Runtime CPU（基础），可选 CUDA/DirectML |

## 8. 如何运行测试

```powershell
python -m tools.test_runner --suite unit
python -m tools.test_runner --suite pipeline
python -m tools.test_runner --suite ai
python -m tools.test_runner --suite regression
```

静态检查与版本验证：
```powershell
python -m tools.quality_gates.verify_versions
python -m tools.quality_gates.static_check
python -m tools.quality_gates.verify_reports
```

## 9. 当前开发状态

当前处于 **v8.0 第一阶段：文档体系与目录结构重构**。本阶段只处理文档和架构规划，不修改业务功能代码。

当前真实实现状态见 `docs/operations/PROJECT_EXECUTION_TRACKER.md` 唯一台账。各模块状态按 IMPLEMENTED / TESTED / RUNTIME_VERIFIED / PARTIAL / INTERFACE_ONLY / UI_ONLY / CONFIG_ONLY / PLANNED / BLOCKED / NOT_RUN 分类，并标注证据。不得将规划功能或仅有接口的模块标记为已完成。

## 10. 文档入口与阅读顺序

新开发人员应按以下顺序阅读：

1. `README.md`：项目总入口（本文件）。
2. `PRODUCT_OVERVIEW.md`：产品最终目标。
3. `SYSTEM_ARCHITECTURE.md`：系统总体架构与七大系统职责。
4. `docs/architecture/DIRECTORY_STRUCTURE.md`：目标目录结构与迁移映射。
5. `docs/README.md`：文档索引，定位所有核心设计。
6. `docs/operations/PROJECT_EXECUTION_TRACKER.md`：当前还缺什么、已完成什么。
7. 对应模块设计文档：具体接口与验收条件。

根目录最重要的五份入口文件：
- `README.md`：项目总说明（本文件）。
- `PRODUCT_OVERVIEW.md`：产品最终目标说明书。
- `SYSTEM_ARCHITECTURE.md`：全局系统架构说明。
- `PROJECT_STATUS.md`（→ `docs/operations/PROJECT_EXECUTION_TRACKER.md`）：项目真实状态。
- `DEVELOPMENT_GUIDE.md`：开发统一规范。

---

## 11. 本阶段严格禁止事项（v8.0 第一阶段）

本阶段只处理文档和架构规划，禁止：

1. 修改业务功能代码。
2. 重写 AI Agent、Planner、Toolcall。
3. 修改模型调用逻辑、AR 合成流程、视频处理逻辑。
4. 修改授权实现、模型文件。
5. 删除或替换模型资源。
6. 修改用户安装器、打包配置。
7. 升级项目版本号。
8. 执行正式安装包发布。
9. 批量移动现有 Python 模块。
10. 删除未知目录、历史审计和验收证据。

特别保护目录：`sp/`、`Models/`、`Projects/`、`Outputs/`、`Settings/`、`Logs/`、`Backups/`、现有源代码、正式资源、旧安装包。

如发现目录结构需要调整，只能先形成迁移方案，不得直接移动。

---

## 12. 文档维护

- 根目录只放权威入口文档 + 发布说明 + 许可 + 依赖清单 + 登记入口脚本；新文档一律进 `docs/` 并按职责入子目录。
- 新文档必须在 `docs/README.md` 索引登记，未登记视为孤儿文档。
- 版本号以 `app/core/paths.py` 的 `APP_VERSION` 为准。
- 产品目标变更必须先修改 `PRODUCT_OVERVIEW.md`，再同步架构与代码。

---

> **最终状态标记**：本阶段完成后标记 `DOCUMENTATION_BASELINE_COMPLETE` / `READY_FOR_ARCHITECTURE_IMPLEMENTATION`。这只代表文档和架构基线完成，不代表产品功能已经完成，也不代表正式安装包已经通过真实设备验收。
