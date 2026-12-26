# app/core/ 核心能力层

> 职责：与界面无关的全部实现——人脸与视觉引擎、媒体编解码、模型生命周期、质量评估、数据持久化、安全授权、运行监控。

## 1. 模块分组（65 个 .py）

| 组 | 模块 |
| --- | --- |
| 人脸与视觉 | `faces` `swap` `swap_models` `landmarker` `tracking` `occlusion` `face_parsing` `identity` `scene_change` `temporal_smoothing` `illumination_match` `motion_blur` `upscaler` `sam2_segmenter` |
| 媒体处理 | `media` `video_write` `audio` |
| 实时 | `realtime` `vcam` `live_optimizer` |
| 模型与资源 | `model_manager` `models` `model_specs` `model_service` `model_download` `model_install` `model_capability` `restore_models` `gpu` `hardware` `resources` `cache` |
| 任务与调度 | `job_scheduler` `jobs` `scheduler` `processing_planner` |
| 质量与结果 | `quality_assessment` `quality_expression` `result_log` |
| 数据与状态 | `project` `task_state` `task_status` `atomic` |
| AI 与 API | `image_ai` `api_providers` `api_usage` `ai_presets` `material_analyzer` `estimate` |
| 配置与安全 | `settings` `secret_store` `auth_config` `licensing` `login_auth` `net_ssl` `envcheck` `health` |
| 运行支撑 | `paths` `error_log` `performance_monitor` `subprocess_win` `support` `branding` `help_doc` |

## 2. 硬约束

- 目录与路径统一由 `paths.py` 派生（`APP_ROOT` 可写、`BUNDLE_ROOT` 只读、`HCSP_HOME` 覆盖），**禁止在其它模块里写死盘符或相对路径**。
- 写盘必须走 `atomic.py` 的原子写；异常不得静默吞掉（`error_log.note_swallowed` 只用于确实可忽略的场景）。
- 新增模块前先在 `app/README.md` 的层级表里确认它属于哪一层，避免 core 变成杂物间。

## 3. 验证

```powershell
python -m tools.quality_gates.static_check     # 语法/导入/危险调用扫描
python -m tools.test_runner --suite unit       # 单元测试
```

## 4. 相关文档

- 分层职责与模块对照：根《逻辑设计说明书.md》§一、附录 A
- 模型清单与目录结构：`docs/MODEL_MANAGEMENT.md`
- 性能基线：`docs/performance/性能与画质基线.md`
