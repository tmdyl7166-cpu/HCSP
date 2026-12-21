# 已知限制（v6.3.1）

本文件只记录**真实存在、已确认、本版未消除**的限制，不写“未来可能”。

## 一、需要外部环境验证（本环境无法完成）

1. 真实摄像头采集 / 虚拟摄像头驱动注册与输出（`selftest_vcam*`、`selftest_realtime*`）。
2. 真实 GPU（CUDA/TensorRT）性能与显存行为（`selftest_ort_perf`、`selftest_vram`、`selftest_perf_p0`）。
3. 外部生成 API（Vidu / Gemini / GPT / Alibaba MaaS）的真实调用与计费（`selftest_api_activation`）。
4. Windows 实机安装/卸载、安装器界面、代码签名与 `dist/` 构建产物校验
   （`_verify_w3_release`、`_probe_installer_ui`）。**v6.3.1 未重新构建安装包**，
   `dist/` 中的 exe 仍是 v6.2.5 构建。
5. 多设备/跨机网络与长时稳定性测试。

## 二、功能边界

1. **本地生成模型（FLUX / Wan）没有本地推理后端**：`core/model_download` 可以下载与校验，
   `ai/generative.py::LocalGenerativeService` 明确返回“未接入本地推理后端”，不会假装生成。
2. 生成式能力当前唯一真实通路是云端 API（`core/image_ai` 已激活的服务商）。
3. 智能调度的“模型对比（CodeFormer vs GFPGAN）”与 SAM 2 依赖用户自行安装模型，
   缺失时在调度计划里标记“跳过”并写原因。
4. 运行中的任务**不支持抢占式暂停**（`JobScheduler.pause` 返回 False；任务页会弹出明确提示）；
   只有排队中的任务可暂停/恢复。
5. **AI 工作台（`app/ai/workbench.py`）是新增的流程编排层**：已完成流程编排、镜头级状态、
   生成式边界、重规划、项目保存/续跑与自动化测试；**AI 页面尚未整体切换到该工作台 UI**
   （现有 AI 页面继续使用 `assistant` 的单任务入口），多参考照片 / 多镜头编辑暂无界面入口。
6. 视频导出的“镜头”等于分段（默认 720p 及以下 300 帧/段→逻辑分段，物理落盘按微片）；
   任务页展示的镜头级状态基于分段表，不提供手工拆分镜头入口（`ShotPlan.split` 已有并有单测）。

## 三、性能/实现限制

1. `assistant.py`（约 3k 行）、`pages_extra.py`、`ai_page.py`、`main_window.py` 未拆分。
2. `models.is_installed()` 只按文件体积（≥92%）判断，真正哈希校验发生在
   `model_manager.verify_file()` 与 `model_service.verify()`（生成式模型显式校验已启用严格哈希模式）。
3. 视频导出的断点粒度是“分段”，段内中断会重编该段（不会重编已完成段）；失败段独立返工只重跑该段。
4. `quality_loop` 的“质量复评”依赖 `evaluate_quality` 引擎（需要 arcface 模型）；
   无模型时闭环会直接以“缺少质量指标”结束，不做无依据的优化。
5. 实时跟踪的“身份再确认”默认使用外观直方图相似度（轻量、无需模型，已改为
   相关性 + Bhattacharyya 融合）；注入 ArcFace 余弦可提高判别力，但当前 `LiveSwapper` 未接
   （每帧多跑一次 ArcFace 代价过高）。
6. 静态检查只覆盖：语法、本地导入、重复定义、`shell=True`、明文密钥、硬编码盘符、
   `except: pass`（含带类型 except，按类别汇总）、TODO；**不做**类型检查与未使用变量检查
   （仓库未引入 ruff/mypy，按约束不新增依赖）。剩余 `except: pass` 警告集中在 UI / 安装器 /
   历史自测脚本的尽力清理路径，已在 `reports/static_check.md` 分类列出，未逐条改写。
7. 实时链路的单帧处理已拆为 `LiveSwapper._process_frame()` 便于测试；真实摄像头帧率/延迟
   仍需在目标机器上验证。

## 四、测试限制

1. 真实模型推理类测试耗时长（单次图片全链路约 60–120 秒），在 CI 中作为可选阶段；
   本仓库 CI 以单元/逻辑测试为主。
2. 需要内存 ≥2500 MB 的测试在低内存环境会记为“未执行”，不会记为通过。
3. 测试运行器已区分 T1（轻量）/ T2（重型），T2 超时后会自动延长超时重试一次；
   超时仍记为“未执行”并在报告中单独统计（`timed_out`）。
4. 覆盖率的“行覆盖”未统计（未安装 `coverage`）；`reports/coverage_summary.md`
   记录的是各套件用例数与静态检查覆盖情况。
5. 报告一致性门禁默认只校验静态检查事实（可跨平台复现）；测试数量需本机执行
   `python -m tools.verify_reports --strict-tests` 校验。
6. **跨平台/无显示环境差异（v6.3.1 实测记录）**：在 Linux 无显示（offscreen）环境运行
   `--suite all` 时，`selftest_no_scroll`（142 项中 AI 页 1024×640 纵向滚动 1 项）与
   `selftest_ui_layout_v2`（1024×680 左栏宽度/主画框高度 6 项）因字体度量与屏幕 DPI 与 Windows
   不同而失败；这些是**目标平台（Windows）之外的环境差异**，不是本轮改动引入的回归
   （涉及页面与断言均未改动），需在 Windows 实机复验。`selftest_ai_page` 为“真实界面/线程/引擎”
   端到端自检，登记 `requires=("models","demo")` 后在本环境记为未执行（缺少随包模型）。
   `smoke_test` 需要本机已保存的 5 人项目；`selftest_v623` 需要 Windows DPAPI；
   `verify_v601`/`selftest_policy`/`selftest_backend` 需要随包模型——上述均已登记为
   客观前置条件（`project`/`win`/`models`），缺条件时记为“未执行（原因）”。
