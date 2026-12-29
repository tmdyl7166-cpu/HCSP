# HCSP 文档冲突清单（DOCUMENT_CONFLICTS.md）

> 阶段 A 交付物。记录现有文档之间以及文档与实际代码之间的冲突，并注明最终采用的权威文档。

| 冲突项 | 冲突依据 | 权威采用（v8.0 基线） |
|---|---|---|
| 产品定位 | `README.md` 与 `最终落地声明.md` 将 HCSP 定位为"AI 人脸合成与智能影像创作桌面平台"；新需求将 HCSP 定位为"开箱即用、自动化运行、由 AI 辅助调度的本地智能合成工作站"，用户无需理解模型、算法和工具链 | `docs/product/PRODUCT_OVERVIEW.md` 为产品定义权威；旧定位作为历史背景保留在 `docs/archive/` |
| 版本号口径 | `README.md` / `发布说明.md` 为 v7.0.0.2；`docs/README.md` 声明 v7.0.0；`docs/operations/PROJECT_STATUS.md` 声明 `APP_VERSION=7.0.0` | 以 `app/core/paths.py` 的 `APP_VERSION` 为唯一版本源，全文档统一引用 |
| 用户端与管理端边界 | 现有 UI 在用户主界面包含模型中心、API 配置；新要求管理端代码与用户端完全隔离，管理员功能不得进入普通用户安装包 | `admin_console/` 独立于 `app/`；用户端仅保留 AR 合成、AI 生成、虚拟摄像头、项目与成果、运行监控、设置六个入口 |
| 基础能力 vs 增强 AI | 部分现有文档将 Qwen3-VL-2B/生成大模型视为基础能力；新要求基础合成能力自动就绪，分析 AI/生成 AI 为可选独立配置 | 基础合成引擎安装时自动准备；分析 AI（API 或本地）与生成 AI（API 或本地）两个独立可选配置，互不绑定 |
| AI 规划判断 vs 真实合成结果 | 部分文档可能把 AI 规划/文字判断当作合成完成 | AI 仅负责调度，工具负责执行；最终结果必须来自实际工具执行和实际文件产出；质量评估基于实际文件 |
| 安装与首次启动流程 | `setup.bat`/PyInstaller 配置与部分文档描述不一致，首次启动自动初始化未在文档中完整定义 | `docs/deployment/FIRST_START_INITIALIZATION.md` 定义基础安装与自动初始化 9 步，以 `setup.bat` 实际行为为准 |
| 授权方式 | Ed25519 许可证链 vs 本地 TOTP/固定激活码，两套授权描述并存 | 以 `app/core/login_auth.py` 本地授权 + `app/core/licensing.py` 兼容外壳为当前实现；Ed25519 管理端工具已移至 `license_authority_ed25519_deprecated/`，不入客户端包 |
| 已完成 vs 只有接口/只有界面 | `planner.py`、`quality_assessment.py`、`envcheck.py` 等文件存在，可能被误读为功能已完成 | 状态严格按 IMPLEMENTED / TESTED / RUNTIME_VERIFIED / PARTIAL / INTERFACE_ONLY / UI_ONLY / CONFIG_ONLY / PLANNED / BLOCKED / NOT_RUN 分类，并标注证据，不虚报 |
| 抽帧验证 vs 视频全帧验证 | 视频处理部分验证为抽帧小样，文档可能暗示全帧通过 | 明确标注：抽帧验证 ≠ 视频全帧验证；全帧验证标记为 NOT_RUN/BLOCKED，不冒充通过 |
| 已安装 vs 可推理 | 模型文件存在被误读为模型可用 | 模型状态分：not_downloaded/downloading/downloaded/verified/installed/loading/loaded/testing/ready/failed/unloaded；仅 `ready` 标记为可用于正式任务 |
| 历史版本文档被误认为当前版本 | `docs/history/`、`docs/archive/` 中的旧版本路径、测试计数、内部链接可能被误用 | 归档区链接不保证可用，以文件名为准；不为修归档链接改动历史内容 |
