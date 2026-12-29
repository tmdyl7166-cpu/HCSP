# HCSP 目标目录结构说明（DIRECTORY_STRUCTURE.md）

> 阶段 D 交付物。目标架构目录树，仅用于设计与规划，**本阶段不立即移动业务代码**。
> 现有目录以 `workspace_scan.py` 扫描结果为准；目标结构是未来迁移的参考，迁移时须分批完成，避免一次性大规模移动导致项目无法启动。
> 版本：v8.0 基线。

---

## 1. 目标目录树

```
HCSP/
│
├── README.md                      # 项目总入口（权威）
├── PRODUCT_OVERVIEW.md            # 产品最终目标说明书（需求权威来源）
├── SYSTEM_ARCHITECTURE.md         # 全局系统架构说明
├── PROJECT_STATUS.md              # 项目真实状态（→ docs/operations/PROJECT_EXECUTION_TRACKER.md）
├── DEVELOPMENT_GUIDE.md           # 开发统一规范
├── DEPLOYMENT_GUIDE.md            # 部署指南
├── RELEASE_GUIDE.md               # 发布指南
├── CHANGELOG.md                   # 变更记录
├── CONTRIBUTING.md                # 贡献指南
├── LICENSE
├── EULA.md
├── requirements.txt               # Python 依赖
├── run.bat                        # GUI 启动（登记入口，根目录允许）
├── run_console.bat                # 控制台启动（登记入口，根目录允许）
├── setup.bat                      # 安装向导（登记入口，根目录允许）
├── run_tests.bat                  # 测试入口（登记入口，根目录允许）
│
├── app/                           # 用户端程序（独立运行，不含管理端功能，入用户安装包）
│   ├── main.py                    # 主入口，单实例、启动门禁、服务容器启动
│   ├── ui/                        # 界面层（PySide6）
│   │   ├── pages/                 # 页面：AR 合成、AI 生成、虚拟摄像头、项目与成果、运行监控、设置
│   │   ├── panels/                # 面板组件
│   │   ├── dialogs/               # 对话框
│   │   └── components/            # 通用 UI 组件
│   ├── application/               # 业务服务层
│   │   ├── services/              # 图片/视频/实时/项目/成果/模型服务
│   │   ├── use_cases/             # 业务用例
│   │   ├── task_manager/          # 任务管理
│   │   └── project_manager/       # 项目管理
│   ├── ai/                        # AI 规划与工具调用（智能任务调度系统核心）
│   │   ├── agent.py               # 任务理解与分析
│   │   ├── planner.py             # 任务规划器
│   │   ├── toolcall.py            # 工具调用与白名单策略
│   │   ├── policy.py              # 工具调用策略
│   │   └── model_router.py        # 模型路由（分析 AI / 生成 AI）
│   ├── engines/                   # 引擎注册表与合成执行
│   │   ├── registry.py            # 统一工具注册中心
│   │   ├── image/                 # 图片处理引擎
│   │   ├── video/                 # 视频处理引擎
│   │   ├── ar/                    # AR 合成引擎
│   │   └── virtual_camera/        # 虚拟摄像头
│   ├── core/                      # 核心服务层（七大系统的底层实现）
│   │   ├── device/                # 设备检测（设备初始化系统）
│   │   ├── models/                # 模型管理（模型与 API 管理系统）
│   │   ├── detection/             # 人脸检测
│   │   ├── identity/              # 身份特征
│   │   ├── segmentation/          # 分割与遮挡
│   │   ├── fusion/                # 融合与光照
│   │   ├── illumination/          # 光照匹配
│   │   ├── restoration/           # 细节恢复
│   │   ├── tracking/              # 跟踪与时序稳定
│   │   ├── quality/               # 质量评估（质量评估系统）
│   │   └── media/                 # 媒体处理（FFmpeg/OpenCV/音轨）
│   ├── pipeline/                  # 任务流水线（图片/视频/AR 任务、重试、结果）
│   │   ├── image_task.py
│   │   ├── video_task.py
│   │   ├── ar_task.py
│   │   ├── task_planner.py
│   │   ├── retry_manager.py
│   │   └── result_manager.py
│   ├── runtime/                   # 运行时初始化与自检
│   │   ├── bootstrap/             # 启动引导
│   │   ├── capability/            # 能力检测
│   │   ├── dependency/            # 依赖检查
│   │   ├── model_installer/       # 模型安装
│   │   └── health_check/          # 健康检查
│   ├── models/                    # 模型运行时资源（运行期数据，部分随包）
│   ├── config/                    # 用户配置
│   └── resources/                 # 静态资源（图标、UI 文件）
│
├── admin_console/                 # 管理端程序（与 app 隔离，不入用户安装包）
│   ├── main.py
│   ├── ui/
│   ├── application/
│   ├── services/
│   ├── configuration/             # 产品配置文件、用户版功能配置
│   ├── model_management/          # 模型配置
│   ├── tool_management/           # 工具组配置
│   ├── license_issuer/            # 授权签发
│   ├── build_manager/             # 用户版构建
│   ├── release_manager/           # 发布管理
│   └── profiles/                  # 产品配置文件
│
├── shared/                        # 跨模块契约（仅数据结构、接口、Schema、构建配置结构）
│   ├── contracts/                 # 接口协议
│   ├── schemas/                   # 通用 Schema
│   ├── events/                    # 跨模块事件
│   ├── interfaces/                # 跨模块接口定义
│   └── build_profiles/            # 不敏感的构建配置结构
│   > 禁止放入：管理员私钥、管理员账户逻辑、授权签发权限、管理后台实现
│
├── packaging/                     # 打包配置与安装器
│   ├── app_onedir.spec
│   ├── app.spec
│   ├── installer.iss
│   ├── build_release.py           # 用户版构建脚本（仅收集 app/，不收集 admin_console/）
│   ├── build_source_release.py
│   ├── manifests/                 # 产物清单
│   ├── profiles/                  # 打包产物配置
│   └── validation/                # 打包校验
│
├── tools/                         # 诊断、验证、构建、维护工具（开发侧，不入用户包）
│   ├── diagnostics/               # 设备诊断
│   ├── verification/              # 验证脚本
│   ├── model_management/          # 模型管理工具
│   ├── build/                     # 构建辅助
│   └── maintenance/               # 维护脚本
│
├── tests/                         # 测试体系
│   ├── unit/                      # 单元测试
│   ├── integration/               # 集成测试
│   ├── end_to_end/                # 端到端测试
│   ├── performance/               # 性能测试
│   ├── quality/                   # 质量测试
│   └── packaging/                 # 打包测试
│
├── docs/                          # 文档体系（见 docs/README.md 索引）
│   ├── README.md
│   ├── product/                   # 产品需求、用户体验、特性矩阵、验收标准
│   ├── architecture/              # 系统架构、模块架构、目录结构、数据流、依赖图、接口契约、文档盘点、冲突清单、架构决策
│   ├── ai/                        # AI 系统概览、分析 AI、生成 AI、Agent、Planner、Toolcall、Model Router、Tool Registry、AI 策略
│   ├── engines/                   # 引擎概览、图片/视频/AR、人脸处理、分割遮挡、融合光照、恢复超分、跟踪时序、虚拟摄像头
│   ├── models/                    # 模型管理、模型目录、本地部署、API 提供商配置、兼容性、资源策略
│   ├── runtime/                   # 设备检测、环境初始化、能力检测、任务执行、任务恢复、日志监控、项目输出
│   ├── quality/                   # 质量系统、图片/视频质量、身份一致性、时序质量、返工策略、验收测试
│   ├── admin/                     # 管理端系统、产品配置、工具组配置、授权管理、发布配置
│   ├── deployment/                # Windows 环境、开发环境搭建、用户安装、首次启动初始化、模型安装、离线部署、打包、发布验证
│   ├── testing/                   # 测试策略、单元/集成/端到端、视频全帧验证、构建验证、新设备验收
│   ├── operations/                # 项目状态、执行台账、操作记录、Windows 验证追踪、已知问题、发布历史
│   └── archive/                   # 历史设计、历史审计、已失效文档（只读追溯，不再更新）
│
├── Models/                        # 模型存放（用户运行数据，不入版本库，升级不删除）
├── Projects/                      # 用户项目（用户运行数据，不入版本库，升级不删除）
├── Outputs/                       # 处理输出（用户运行数据，不入版本库，升级不删除）
├── Settings/                      # 用户设置（用户运行数据，不入版本库，升级不删除）
├── Logs/                          # 运行日志（用户运行数据，不入版本库，升级不删除）
├── Backups/                       # 备份（用户运行数据，不入版本库，升级不删除）
├── sp/                            # 验证素材（受保护，不得删除，不入版本库）
│
├── vendor/                        # 第三方二进制（obs-virtualcam DLL 等）
├── assets/                        # 静态资源（图标、UI 文件）
├── releases/                      # 发行版本说明
├── reports/                       # 运行期报告（不入版本库）
├── validation/                    # 验收证据（不入版本库）
├── Cache/                         # 运行期临时缓存（运行期清理）
├── .kilo/                         # Kilo 工具配置（工具内部，不入产品包）
├── .git/
└── .gitignore
```

## 2. 目录设计原则

### 2.1 管理员端隔离

管理员功能必须独立于用户程序。管理员代码放在 `app` 之外（`admin_console/`）。用户 EXE 不得因为打包时收集 `app/` 子模块而意外包含管理员功能。打包收集规则仅收集 `app/`，不收集 `admin_console/`、`installer/`、`tools/`。

### 2.2 共享层隔离

`shared/` 只存放数据结构、接口协议、通用 Schema、不敏感的构建配置结构、必要的跨模块契约。不得在 `shared/` 中放入管理员私钥、管理员账户逻辑、授权签发权限或管理后台实现。

### 2.3 用户端独立运行

`app/` 应当能够在不启动 `admin_console/` 的情况下独立运行。用户端不能依赖管理员开发环境才能启动。

### 2.4 用户数据与程序代码分离

`Models/`、`Projects/`、`Outputs/`、`Settings/`、`Logs/`、`Backups/`、`sp/` 等用户资源和运行数据必须有清晰的存储策略，不能因为升级软件、重新打包或目录整理而删除这些数据。

### 2.5 兼容现有项目

上述目录是目标架构，不是立即搬迁指令。必须先分析现有模块、导入路径、测试路径、打包配置和资源引用。未来迁移时要分批完成，不能一次性大规模移动导致项目无法启动。

## 3. 现有目录到目标目录映射表

| 现有路径 | 现有主要内容 | 目标路径 | 迁移说明 | 是否允许迁移（本阶段） |
|---|---|---|---|---|
| `app/` | 用户端全部代码（ui/ai/core/engines/pipeline/application/） | `app/` | 保留根位置，内部子目录按目标结构调整 | 否（本阶段仅规划） |
| `app/ai/` | agent.py/planner.py/toolcall.py/policy.py/workbench.py 等 | `app/ai/` | 保留，按七大系统职责细化 | 否 |
| `app/engines/` | registry.py/base.py/builtin/adapters/external.py | `app/engines/` | 保留，细分 image/video/ar/virtual_camera | 否 |
| `app/core/` | 67 个核心模块（envcheck/hardware/model_*/quality_*/swap/tracking/realtime/vcam/media/...） | `app/core/` → 细分为 device/models/detection/identity/segmentation/fusion/illumination/restoration/tracking/quality/media | 按职责拆分子目录 | 否 |
| `app/pipeline/` | video_task.py/quality_loop.py/shot_plan.py/ledger.py | `app/pipeline/` | 细分 image_task/video_task/ar_task/task_planner/retry_manager/result_manager | 否 |
| `app/application/` | service_container/image_service/video_service/realtime_service/artifact_service/... | `app/application/` | 细分 services/use_cases/task_manager/project_manager | 否 |
| `app/ui/` | 22 个 UI 模块 | `app/ui/pages/panels/dialogs/components` | 按六个入口重组页面 | 否 |
| `admin_console/` | （现代码库中未单独分离，管理功能散落） | `admin_console/` | 新建，从 app/ 中拆出管理功能 | 否 |
| `shared/` | （现代码库中未单独） | `shared/` | 新建，仅放契约 | 否 |
| `packaging/` | app.spec/app_onedir.spec/installer.iss/build_release.py/version_*.txt | `packaging/` | 保留，明确仅收集 app/ | 否 |
| `installer/` | app_installer.py/uninstaller.py | `installer/` → 并入 packaging/ 或保留 | 安装器逻辑 | 否 |
| `tools/` | test_runner.py/quality_gates/selftest_*/model_management/diagnostics/verification | `tools/` | 保留，开发侧工具 | 否 |
| `tests/` | unit/integration/... | `tests/` | 保留，按 suite 细分 | 否 |
| `docs/` | 136 个 md + 附件 | `docs/` | 按新子目录体系（product/architecture/ai/engines/models/runtime/quality/admin/deployment/testing/operations/archive/）重组 | 否 |
| `Models/` | 模型文件 | `Models/` | 保留，用户运行数据，不入版本库 | 否（受保护） |
| `Projects/` | 用户项目 | `Projects/` | 保留，用户运行数据，不入版本库 | 否（受保护） |
| `Outputs/` | 处理输出 | `Outputs/` | 保留，用户运行数据，不入版本库 | 否（受保护） |
| `Settings/` | 用户设置 | `Settings/` | 保留，用户运行数据，不入版本库 | 否（受保护） |
| `Logs/` | 运行日志 | `Logs/` | 保留，用户运行数据，不入版本库 | 否（受保护） |
| `Backups/` | 备份 | `Backups/` | 保留，用户运行数据，不入版本库 | 否（受保护） |
| `sp/` | 验证素材 | `sp/` | 保留，受保护，不得删除 | 否（受保护） |
| `vendor/` | 第三方二进制 | `vendor/` | 保留 | 否 |
| `assets/` | 静态资源 | `assets/` | 保留 | 否 |
| `releases/` | 发行版本说明 | `releases/` | 保留 | 否 |
| `reports/` | 运行期报告 | `reports/` | 保留，不入版本库 | 否 |
| `validation/` | 验收证据 | `validation/` | 保留，不入版本库 | 否 |
| `Cache/` | 临时缓存 | `Cache/` | 保留，运行期清理 | 否 |
| `.kilo/` | Kilo 配置 | `.kilo/` | 保留，工具内部 | 否 |
| 根目录脚本 run.bat/setup.bat/run_console.bat/run_tests.bat | 登记入口 | 根目录 | 保留，为登记的正式入口 | 否 |
| `docs/operations/PROJECT_EXECUTION_TRACKER.md` | 项目执行台账 | 根目录 → `docs/operations/PROJECT_EXECUTION_TRACKER.md` | 迁移为唯一权威台账 | 文档可迁移 |

## 4. 不允许迁移的用户资源目录（特别保护）

以下目录属于用户运行数据或受保护资源，迁移方案中不得移动、不得删除、不得覆盖：

- `sp/`（验证素材，受保护）
- `Models/`（用户模型数据）
- `Projects/`（用户项目）
- `Outputs/`（处理输出）
- `Settings/`（用户设置）
- `Logs/`（运行日志）
- `Backups/`（备份）

如需调整，只能先形成迁移方案，不得直接移动。

## 5. 打包收集规则对目录隔离的影响

- `packaging/app.spec` / `app_onedir.spec` 使用 `collect_submodules("app")`，仅收集 `app/` 下全部模块。
- `admin_console/`、`installer/`、`tools/`、`tests/`、`docs/` 不入用户安装包。
- 管理员代码隔离验证：构建产物中不得出现 `admin_console/`、`tools/admin/` 等管理端实现。
- `shared/` 中不得含管理员私钥或授权签发逻辑。

---

**文档版本**：v8.0 基线  
**下一步**：阶段 E 部署与验收规范（DEPLOYMENT_GUIDE.md + 首次启动初始化流程）
