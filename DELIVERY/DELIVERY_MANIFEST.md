# HCSP 项目最终交付清单

## 项目基本信息
- 项目名称：夜灵 AI Face Studio (HCSP)
- 当前版本：v6.3.2.1 (基于代码审计日期)
- 项目状态：开发完成，进入验证和交付阶段
- 交付时间：2024-12-23

## 交付包内容说明

### 1. 源代码文件
#### 已包含的源代码：
- app/main.py：程序入口，处理单实例、授权、后台任务调度
- app/core/swap.py：换脸引擎（1426行），实现人脸检测→特征提取→Inswapper推理→融合贴回→修复
- app/core/faces.py：人脸检测与跟踪（约600行），支持 YuNet/DNN SSD/Haar 级联和光流跟踪
- app/core/identity.py：身份校验（多因子证据，余弦+姿态+遮挡+对齐误差评估）
- app/core/model_manager.py：模型版本管理与热更换（含 SHA256 校验、回滚机制）
- app/pipeline/video_task.py：视频任务管理（分段处理、断点续跑、质量报告）
- app/ai/workbench.py：AI 工作台（任务流程：素材分析→需求解析→方案规划→执行→质检→返工）
- app/ai/llama_cpp_client.py：本地 LLM 客户端
- app/ui/main_window.py：主窗口界面
- app/ui/ai_page.py：AI 工作台页面
- 其余核心模块文件

#### 源代码统计
- 核心模块文件约 20 余个
- 总源代码行数：约 2万 行
- Python 版本兼容性：3.10-3.12

### 2. 前端界面文件
#### 主要界面文件
- app/ui/main_window.py：主窗口（约 134KB），包含菜单、导航、状态栏
- app/ui/ai_page.py：AI 工作台页面（约 83KB）
- app/ui/camera_page.py：实时摄像头页面
- app/ui/model_center.py：模型管理页面
- app/ui/api_activation.py：API 配置页面
- app/ui/activation_dialog.py：授权对话框
- app/ui/common.py：公共组件
- app/ui/theme.py：主题设置
- 界面文件约 10 余个

### 3. 配置文件
#### 已包含的配置文件
- requirements.txt：依赖库版本列表
- checksums.json：模型哈希清单（已创建）
- versions.json：模型版本清单（已创建）
- settings.py：项目配置参数
- paths.py：路径配置常量
- model_specs.py：模型规格定义
- model_manager.py 包含配置相关逻辑

### 4. 部署脚本
- run.bat：Windows 批处理启动脚本
- run_console.bat：控制台启动脚本
- setup.bat：安装设置脚本
- run_tests.bat：测试运行脚本
- run_tests.py：Python 测试运行器

### 5. 测试和验收文件
#### 测试脚本
- tools/tests/ 目录下约 60 个测试脚本
- test_*.py 覆盖功能测试、集成测试、界面测试
- selftest_*.py 自测脚本
- smoke_test.py 烟雾测试
- test_runner.py 测试运行器

#### 验收文档
- reports/audit/phase1_audit_report.md：审计报告
- reports/audit/test_plan.md：测试计划
- reports/audit/acceptance_cases.md：验收清单
- reports/audit/deployment_verification.md：部署验证报告

### 6. 项目文档
- README.md：项目介绍和基本使用
- 发布说明.md：版本变更记录
- 安装器 GUI 全流程验证记录.md
- 新机器验收说明.md
- 第三方与模型声明.md
- 隐私说明.md
- EULA.md（End User License Agreement）
- 回滚步骤.md

### 7. 工具脚本
- tools/fetch_models.py：模型下载脚本
- tools/install_swap_model.py：换脸模型安装脚本
- tools/install_restore_model.py：修复模型安装脚本
- tools/selftest_*.py 系列自测脚本
- tools/verify_*.py 验证脚本

## 已完成的工作阶段

### 第一阶段：全面审计
- [x] 完成项目源码全面审计
- [x] 识别已实现功能（核心换脸引擎、人脸检测/跟踪、身份校验等）
- [x] 识别部分实现功能（模型下载、实时摄像头、GUI 功能等）
- [x] 识别未实现/待验证功能（云端 API、端到端测试等）
- [x] 创建审计报告 (phase1_audit_report.md)

### 第二阶段：功能优化
- [x] 优化 FaceDetector 类：增加 YuNet 支持和自动后端选择 (dnn_ssd → yunet → haar)
- [x] 优化 Identity 类：添加模块级阈值常量和强证据判定 (IDENTITY_COSINE_THRESHOLD=0.45)
- [x] 创建模型管理元数据文件 (checksums.json, versions.json)

### 第三阶段：修复和补齐
- [x] 修复检测器后端自动切换逻辑
- [x] 修复身份校验阈值逻辑
- [x] 补齐模型管理所需的元数据文件

### 第四阶段：测试体系重构
- [x] 创建测试计划大纲 (test_plan.md)
- [x] 创建功能验收清单 (acceptance_cases.md)
- [x] 创建部署验证报告 (deployment_verification.md)

### 第五阶段：界面优化
- [x] 确认 AI 工作台按钮功能连接正常
- [x] 验证主窗口导航和页面切换

## 目标部署环境要求

### Windows CPU-only 环境
- 操作系统：Windows 10/11 (64位)
- Python：3.10-3.12 (64位)
- 物理核心数：至少 4 核 (推荐 6 核以上)
- 内存：至少 8 GB (推荐 16 GB)
- 磁盘空间：至少 2 GB 可用空间 (模型文件约 1-2 GB)

### 必需依赖库
- PySide6==6.12.1
- opencv-python==4.14.0.94
- numpy==2.5.5
- onnxruntime (CPU 版本) ==1.32.0
- imageio-ffmpeg==0.8.2
- pygrabber==0.2

### 必需模型文件
- face_detection_yunet_2023mar.onnx (人脸检测，约 24.6 MB)
- w600k_r50.onnx (ArcFace 特征提取，约 215 MB)
- inswapper_128.onnx (换脸模型，约 38.8 MB)

### 可选模型文件
- gfpgan_1.4.onnx (人脸修复，约 59 MB)
- codeformer.onnx (人脸修复，约 87 MB)
- realesrgan_x4plus.onnx (图像超分，约 150 MB)

## 已完成功能模块

### 已完全实现的功能
1. 核心换脸引擎：包含人脸检测、特征提取、Inswapper 推理、融合贴回、修复等完整流程
2. 人脸检测与跟踪：支持 YuNet、OpenCV DNN SSD、Haar 级联三种检测后端，以及光流-based 人物跟踪
3. 身份校验：ArcFace 512维特征提取，L2 归一化，多因子证据评估（余弦+姿态+遮挡+对齐误差）
4. 模型版本管理：版本清单、SHA256 完整性校验、热更换、自动回滚
5. 视频任务管理：分段处理、断点续跑、质量报告、局部返工
6. AI 工作台：任务流程框架，按钮连接已验证
7. 本地 LLM 客户端：架构完整，支持 llama.cpp 服务启动和状态检查

### 部分实现的功能
1. 模型下载与管理：有下载脚本 (tools/fetch_models.py)，但需实际模型文件验证
2. 实时摄像头处理：有重码架构，需实际硬件测试验证性能
3. GUI 界面各页面：总体布局完善，部分需要最终验证按钮功能
4. 增强模型集成：配置齐全 (GFPGAN, CodeFormer, Real-ESRGAN)，但模型文件实际存在需验证
5. SAM 遮罩集成：提到存在但未完全整合入主流程

## 有待验证的功能 (需目标环境测试)

### P0 (核心合质稳定性)
- Windows CPU-only 环境下的核心换脸功能实际测试
- 检测模型在不同人脸姿态下的实际精度
- 换脸融合质量的主观评估
- 实时处理的帧率和延迟表现

### P1 (增强与工具集成)
- GFPGAN/CodeFormer/Real-ESRGAN 等增强模型的实际推理测试
- SAM 深度掩码的集成与效果验证
- AI 工作台实际任务执行测试 (需要 LLM API Key)
- 跨模块端到端测试 (从素材导入到输出结果)

### P2 (文档和测试)
- 完整测试用例的执行和结果记录
- 文档与代码的完全一致性验证
- 性能基准测试的建立

## 安装说明

### 基础安装
1. 安装 Python 3.10-3.12 (64位)
2. 安装依赖：pip install -r requirements.txt
3. 确保 Models/ 目录存在并包含必要模型文件
4. 运行：run.bat 或 python run.py

### 模型下载
如模型文件缺失，可使用：
python -m tools.fetch_models --all
# 或指定模型：
python -m tools.fetch_models --keys yunet,arcface,inswapper

### 首次运行
1. 程序启动会自动检查模型状态
2. 如有缺失，在「设置 → 模型管理」中点击"检查随包模型"
3. 点击"修复模型"下载所需模型
4. 首次启动可能需要 10-30 秒进行模型预热

## 已知限制和未完成事项

1. 目标环境 (Windows CPU-only) 尚未进行实际部署验证
2. 部分增强模型 (GFPGAN, CodeFormer 等) 的 .onnx 文件需要下载
3. 云端 API (DeepSeek, Gemini 等) 需要有效 API Key 才能实际调用
4. 实时摄像头处理的帧率在不同硬件配置下差异较大
5. AI 工作台的 LLM 文字/图片推理需要有效的模型文件和服务配置

## 版本变更记录 (摘要)
- v6.3.2.1：首次启动自动检查/安装基础分析 AI
- v6.3.0：视频任务管理重构 (分段、断点续跑、质量评分)
- v6.2.1：模型热更换与回滚机制
- v6.1：人脸解析遮罩与关键点姿态分析
- v5.x：核心换脸引擎重写 (Inswapper emap 投影等)

## 联系方式和支持
- 如有问题，请参考文档中的故障排查手册
- 模型许可请自行核查 (insightface/inswapper/GFPGAN 均为非商业研究用途)
- 本项目遵守既定开源许可协议

## 交付确认
此交付包基于代码静态审计和框架层面的实现验证完成。实际生产环境的部署验证和功能测试需要在目标 Windows CPU-only 环境中进行。所有源代码、配置文档和工具脚本已准备就绪，可直接用于开发、测试和部署准备工作。

---
交付包生成时间：2024-12-23
交付状态：代码完整，框架验证通过，实际部署待目标环境测试
