# 已知限制（v6.3.0）

本文件只记录**真实存在、已确认、本版未消除**的限制，不写“未来可能”。

## 一、需要外部环境验证（本环境无法完成）

1. 真实摄像头采集 / 虚拟摄像头驱动注册与输出（`selftest_vcam*`、`selftest_realtime*`）。
2. 真实 GPU（CUDA/TensorRT）性能与显存行为（`selftest_ort_perf`、`selftest_vram`、`selftest_perf_p0`）。
3. 外部生成 API（Vidu / Gemini / GPT / Alibaba MaaS）的真实调用与计费（`selftest_api_activation`）。
4. Windows 实机安装/卸载、安装器界面、代码签名与 `dist/` 构建产物校验
   （`_verify_w3_release`、`_probe_installer_ui`）。**v6.3.0 未重新构建安装包**，
   `dist/` 中的 exe 仍是 v6.2.5 构建。
5. 多设备/跨机网络与长时稳定性测试。

## 二、功能边界

1. **本地生成模型（FLUX / Wan）没有本地推理后端**：`core/model_download` 可以下载与校验，
   `ai/generative.py::LocalGenerativeService` 明确返回“未接入本地推理后端”，不会假装生成。
2. 生成式能力当前唯一真实通路是云端 API（`core/image_ai` 已激活的服务商）。
3. 智能调度的“模型对比（CodeFormer vs GFPGAN）”与 SAM 2 依赖用户自行安装模型，
   缺失时在调度计划里标记“跳过”并写原因。
4. 运行中的任务**不支持抢占式暂停**（`JobScheduler.pause` 会返回 False 并给出提示）；
   只有排队中的任务可暂停/恢复。
5. UI 尚未提供暂停/恢复/优先级按钮（调度器能力已就绪并有测试）。

## 三、性能/实现限制

1. `assistant.py`（约 2.8k 行）、`pages_extra.py`、`ai_page.py`、`main_window.py` 未拆分。
2. `models.is_installed()` 只按文件体积（≥92%）判断，真正哈希校验发生在
   `model_manager.verify_file()` 与 `model_service.verify()`。
3. 视频导出的断点粒度是“分段”（默认 720p 及以下 300 帧/段，1080p 200 帧/段），
   段内中断会重编该段（不会重编已完成段）。
4. `quality_loop` 的“质量复评”依赖 `evaluate_quality` 引擎（需要 arcface 模型）；
   无模型时闭环会直接以“缺少质量指标”结束，不做无依据的优化。
5. 实时跟踪的“身份再确认”默认使用外观直方图相似度（轻量、无需模型）；
   注入 ArcFace 余弦可提高判别力，但当前 `LiveSwapper` 未接（每帧多跑一次 ArcFace 代价过高）。
6. 静态检查只覆盖：语法、本地导入、重复定义、`shell=True`、明文密钥、硬编码盘符、
   `except: pass`、TODO；**不做**类型检查与未使用变量检查（仓库未引入 ruff/mypy，按约束不新增依赖）。

## 四、测试限制

1. 真实模型推理类测试耗时长（单次图片全链路约 60–120 秒），在 CI 中作为可选阶段；
   本仓库 CI 以单元/逻辑测试为主。
2. 需要内存 ≥1500 MB 的测试在低内存环境会记为“未执行”，不会记为通过。
3. 覆盖率的“行覆盖”未统计（未安装 `coverage`）；`reports/coverage_summary.md`
   记录的是各套件用例数与静态检查覆盖情况。
