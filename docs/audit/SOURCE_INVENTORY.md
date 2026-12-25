# 源码清单（SOURCE_INVENTORY）

- 生成时间：2026-12-22 18:16:03
- 扫描范围：`app`, `tools`, `installer`, `packaging`（Python 文件）
- 文件总数：**230** · 代码行合计：**70943**

## 分类统计

| 分类 | 文件数 |
| --- | --- |
| 工具脚本 / 自测 | 83 |
| 核心服务层 | 59 |
| 单元测试 | 26 |
| UI 层 | 20 |
| 验收/探针脚本 | 16 |
| AI 层 | 12 |
| 流水线层 | 5 |
| 引擎层 | 4 |
| 其他 | 2 |
| 安装/卸载器 | 2 |
| 打包构建 | 1 |

## 逐文件清单

> 「作用」取模块文档字符串首行（自动生成）；详细调用关系与审计结论见同目录各模块审计报告。

| 路径 | 行数 | 分类 | 顶层类 | 顶层函数 | 作用 |
| --- | ---: | --- | --- | --- | --- |
| `app/__init__.py` | 2 | 其他 | — | — | — |
| `app/ai/__init__.py` | 2 | AI 层 | — | — | AI 调度层：Ollama 客户端、规划器、任务编排。 |
| `app/ai/agent.py` | 327 | AI 层 | — | _score、_metrics_text、_evaluate、_background_params、_rule_action、_assistant_tool_message、_ai_pass、optimize_image… | 合成结果自动优化：本地规则优先，大模型通过「工具调用」深度参与。 |
| `app/ai/assistant.py` | 3084 | AI 层 | Cancelled | _segment_frames_for、_noop、analyze_source、_video_meta、analyze_video、analyze_target、_prepare_face、_step_params… | 任务编排：素材分析 → AI 计划 → 插件执行 → 质量门禁 → 自动返工 → 报告。 |
| `app/ai/diagnose.py` | 99 | AI 层 | — | _facts、_rule、explain | 任务诊断：把台账 + 质量结论翻译成“哪里出了问题、下一步怎么办”。 |
| `app/ai/generative.py` | 293 | AI 层 | Capability、GenerativeRequest、GenerativeResult、GenerativeService、ApiGenerativeService、LocalGenerativeService | register、services、find、status、generate、describe | 生成式 AI 服务接口（v6.3.0 §5.3）。 |
| `app/ai/llama_cpp_client.py` | 2175 | AI 层 | — | runtime_required_dlls、_set_error、_clear_error、_reset_probe_cache、_check_gguf_header、_compute_sha256、_verify_file、_verify_downloaded_file… | 统一 AI 调用层：基于 llama.cpp 的本地推理（v6.3.2.1）。 |
| `app/ai/planner.py` | 443 | AI 层 | MaterialFacts、PlanStep、Plan | background_step、_user_questions、_wants_only_largest、normalize_swap_scope、_rule_plan、_catalog、_validate、make_plan… | AI 调度中心：把“用户一句话 + 素材事实”变成一份可执行、可校验的计划。 |
| `app/ai/policy.py` | 247 | AI 层 | PolicyError、Rule、Audit | _is_forbidden、_coerce、sanitize_params、merge、audit_plan_raw、ensure_executable、limits_note、validate_plan | 策略与权限层：大模型只能说“想做什么”，能不能做由这里裁决。 |
| `app/ai/replanner.py` | 370 | AI 层 | FailureFacts | classify、_available、_step、_set_step、_drop_step、_params、_set_param、rule_replan… | 失败重规划：把一次失败变成一份“有证据的修正计划”。 |
| `app/ai/toolcall.py` | 185 | AI 层 | ToolContext | tool_schemas、describe_tools、_summary、execute_tool | 工具调用层：把注册表里的引擎暴露成大模型可以直接调用的函数。 |
| `app/ai/workbench.py` | 1772 | AI 层 | ReferenceMaterial、TargetMaterial、ShotSpec、WorkbenchError、WorkbenchCancelled、Workbench | _now、_kind_of、detect_capability、default_analyze_reference、default_analyze_target、default_executor、executor_accepts_cancel | AI 工作台（v6.3.1）：自然语言创作流程编排。 |
| `app/ai/workbench_runner.py` | 180 | AI 层 | WorkbenchJob | submit_workbench | AI 工作台统一任务执行器（v6.3.2）。 |
| `app/core/__init__.py` | 2 | 核心服务层 | — | — | — |
| `app/core/ai_presets.py` | 196 | 核心服务层 | LocalModelPreset、Assessment | get、by_tag、installed、models_dir、model_file、free_disk_gb、_platform_key、assess… | 基础分析 AI 预设：llama.cpp + Qwen3-VL-2B（v6.0.0）。 |
| `app/core/atomic.py` | 23 | 核心服务层 | — | replace_with_retry | Windows 友好的原子替换。 |
| `app/core/audio.py` | 184 | 核心服务层 | — | ffmpeg_exe、available、probe、concat_videos、mux_audio | 音轨探测与合并。 |
| `app/core/auth_config.py` | 40 | 核心服务层 | — | get_totp_secret_base32 | 离线授权常量（生成文件，勿手工改写）。 |
| `app/core/branding.py` | 13 | 核心服务层 | — | — | 开发者与授权界面共用文案。 |
| `app/core/cache.py` | 322 | 核心服务层 | — | _walk_strings、referenced_paths、scan、_real_inside、clean、auto_clean、clean_artifacts | 缓存清理：只动 Cache 下的临时产物，不碰模型、示例素材和用户项目。 |
| `app/core/envcheck.py` | 193 | 核心服务层 | Check | _mem_total_gb、_cameras、_win_release、collect、camera_status、worst_level、summary_line、write_report | 运行环境自检：把技术状态翻译成普通用户能看懂的中文结论。 |
| `app/core/error_log.py` | 117 | 核心服务层 | — | configure、_auto_log_path、_append_line、note_swallowed、recent、counts、summary、clear | 受控异常记录（v6.3.2 异常治理）。 |
| `app/core/estimate.py` | 147 | 核心服务层 | — | _boost_for、_tile_ms、_restore_ms、snapshot、per_face_seconds、video_estimate、format_seconds、video_hint… | 换脸/修复任务的耗时估算：给视频任务一个"画质档 → 预计耗时"的量级参考。 |
| `app/core/face_parsing.py` | 441 | 核心服务层 | — | release_session、model_path、status、_get_session、_run_bisenet、_default_landmarks、_fill_ellipse、_heuristic_labels… | 人脸解析（Face Parsing）：BiSeNet ONNX + 启发式分区兜底（v6.1）。 |
| `app/core/faces.py` | 654 | 核心服务层 | FaceBox、FaceDetector、TrackedFace、TrackedDetector | _nms、_descriptor、_hist_sim、_iou、_save_face_crop、_crop_padded、headshot、save_headshot… | 人脸检测与人物聚类。 |
| `app/core/gpu.py` | 165 | 核心服务层 | — | _run、_smi_candidates、probe、ready、snapshot、warm_async、summary | 设备与推理后端探测（只读，不修改系统）。 |
| `app/core/hardware.py` | 344 | 核心服务层 | HardwareProfile、Recommendation | physical_cores、total_memory_gb、sys_platform、_cpu_name、classify、detect、refresh、recommendation… | 跨设备硬件画像与 AI 使用方式推荐。 |
| `app/core/health.py` | 167 | 核心服务层 | _MEMORYSTATUSEX | _memory、_cpu_percent、snapshot、short_text、log、latest | 运行健康度：CPU/内存/显存、模型、队列、缓存、磁盘、输出完整性。 |
| `app/core/help_doc.py` | 29 | 核心服务层 | — | manual_path、open_manual | 本地功能说明书：离线 HTML 的定位与打开。 |
| `app/core/identity.py` | 121 | 核心服务层 | IdentityEvidence | face_pose、alignment_error、assess_identity | 身份校验的多因子证据，不把单一余弦阈值当成“换脸失败”判决。 |
| `app/core/illumination_match.py` | 300 | 核心服务层 | — | _clamp、_to_lab、_from_lab、_weights、_wstats、_delta_e、enabled、_strength… | 人脸颜色与光照匹配（v6.1）。 |
| `app/core/image_ai.py` | 988 | 核心服务层 | ApiImageAI | api_types、local_types、get_api、get_local、api_key_setting、clean_api_key、api_key_problem、_dict_setting… | 作图 AI 选择列表：API 接口类型 + 本地部署类型（v6.0.1，v6.2.3 新增 YL4API）。 |
| `app/core/job_scheduler.py` | 723 | 核心服务层 | JobScheduler | _clamp_concurrent、release_threshold_mb、should_release_sessions、maybe_release_engine | 统一任务队列：严格单任务串行，资源不足时排队，不并发。 |
| `app/core/jobs.py` | 587 | 核心服务层 | Job、JobOptions、_Worker | _now、_get_engine、_prepare_source、write_sidecar | 本地处理任务队列：图片导出 / 视频导出，带进度、取消与结果记录。 |
| `app/core/landmarker.py` | 320 | 核心服务层 | — | _clamp、_empty_blendshapes、_get_impl、reset、status、_label、pose_from_five、_pose_from_mesh… | 人脸关键点与姿态分析（v6.1）。 |
| `app/core/licensing.py` | 425 | 核心服务层 | LicenseError | mark_session_verified、session_verified、_totp_secret、totp_secret_base32、_hotp、normalize_totp、verify_totp、current_totp… | 完全离线的安装门禁与永久授权。 |
| `app/core/live_optimizer.py` | 166 | 核心服务层 | LiveMetrics、LiveTuning、LiveOptimizer | measure、recommend | 实时画面自动优化：把"看得见的画面问题"变成可执行的参数调整。 |
| `app/core/media.py` | 331 | 核心服务层 | MediaWriteError、MediaInfo、FrameReader | imread_unicode、imwrite_unicode、write_image_verified、verify_image_file、is_image、is_video、probe、make_thumbnail… | 媒体探测、缩略图与帧读取（全部本地处理，无网络依赖）。 |
| `app/core/model_download.py` | 491 | 核心服务层 | GenerationModel | catalog、get、model_dir、manifest_path、_sha256_file、_sync_flag、verify、is_installed… | 本地生成型模型（FLUX / Wan）一键下载与校验（v6.0.0）。 |
| `app/core/model_install.py` | 277 | 核心服务层 | — | download、_emit、verify_bundled_detection、verify_bundled_swap、verify_bundled_restore、install_detection、install_swap、install_restore… | 随包人脸模型的校验与构建期下载。 |
| `app/core/model_manager.py` | 847 | 核心服务层 | RuntimeConfig、ModelError、ModelManager | _auto_intra_threads、build_session_options、runtime_from_settings、_ensure_ort、_portable_rel、_resolve、_now | 模型版本清单与热更换。 |
| `app/core/model_service.py` | 415 | 核心服务层 | ModelRecord、ModelService | _inside_models | 统一模型服务（v6.3.0 §5.4）：所有模块只通过这里查询/安装/校验/切换模型。 |
| `app/core/model_specs.py` | 43 | 核心服务层 | — | _entry_family、_active_name、active_swap_spec、active_restore_spec | 解析"当前实际生效"的模型规格（单一事实来源）。 |
| `app/core/models.py` | 429 | 核心服务层 | ModelItem | item_by_key、_active_path、_license_manifest_source、license_manifest、license_info、license_status、commercial_allowed、model_block_reason… | 模型清单与安装状态：所有界面只读取这里的中文状态，不暴露路径细节给普通用户。 |
| `app/core/motion_blur.py` | 66 | 核心服务层 | — | _sharp、flow_consistency、classify | 全局 vs 主体运动模糊分类：背景清晰度、脸区清晰度、稀疏光流一致性。 |
| `app/core/net_ssl.py` | 64 | 核心服务层 | — | amazon_root_ca_path、load_extra_ca_pem、ssl_context、https_handler、build_opener、urlopen | HTTPS 信任配置：保留系统证书存储，并追加随包的 Amazon Root CA 1。 |
| `app/core/occlusion.py` | 152 | 核心服务层 | — | skin_mask、_local_frame、_poly、_ratio、regions、lower_face_polygon、cheek_polygon、analyze_face… | 轻量遮挡估计：肤色掩膜 + 五点关键点，不引入新的重型模型。 |
| `app/core/paths.py` | 179 | 核心服务层 | — | _source_root、_frozen_root、_resolve_app_root、resource_path、display_text、ensure_dirs、sha256_file、_vendor_hash_map… | 全局路径与版本定义。 |
| `app/core/performance_monitor.py` | 402 | 核心服务层 | _FILETIME、_ResourceProbe、ProcessingMode、FrameMetric、PerformanceMonitor | _filetime_seconds、_percentile、_stage_summary | 帧级性能监控：只记录，不阻塞推理线程。 |
| `app/core/project.py` | 381 | 核心服务层 | Scene、Project | now_str、new_id、default_params、merge_params、version_folder、create_project、load_project、backup_project | 项目 / 场景数据模型与磁盘持久化。 |
| `app/core/quality_assessment.py` | 494 | 核心服务层 | — | clamp01、laplacian_var、sharpness_score、exposure_metrics、blend_edge_metrics、seam_metrics、color_consistency、pose_metrics… | 多维度质量评估与五阶段质量报告（v6.1）。 |
| `app/core/quality_expression.py` | 85 | 核心服务层 | — | _dist、_patch_stats、metrics、compare | 轻量表情一致性：只用 YuNet 五点关键点 + 眼/嘴局部纹理，不引入新模型。 |
| `app/core/realtime.py` | 1110 | 核心服务层 | RedetectState、TemporalFuser、LiveSwapper、VirtualCamera、FrameStats | _appearance_similarity、_tracking_key_every、_resize、_obs_installed | 实时换脸与虚拟摄像头输出。 |
| `app/core/resources.py` | 366 | 核心服务层 | _MEMORYSTATUSEX、VramMonitor | available_mb、video_need_mb、check_capacity、_mb、parse_nvidia_smi、_smi_path、_smi_candidates、_run_smi… | 运行资源预检：任务开始前判断可用内存/显存是否够，避免跑到一半被系统杀掉。 |
| `app/core/restore_models.py` | 108 | 核心服务层 | RestoreModelSpec | get、_match_by_name、spec_for、supported_keys | 人脸修复（增强）模型族规格。 |
| `app/core/result_log.py` | 84 | 核心服务层 | — | new_task_id、_sanitize、log_stage、read_stages | AI 合成结果链路诊断日志（v6.3.2.1）。 |
| `app/core/sam2_segmenter.py` | 198 | 核心服务层 | — | model_path、available、status、_get_session、_ellipse_mask、_grabcut_mask、_sam2_mask、segment_person | SAM 2 图像分割集成（v6.1，可选）+ GrabCut 降级。 |
| `app/core/scene_change.py` | 43 | 核心服务层 | SceneChangeDetector | — | 场景切换检测：基于灰度图下采样帧差，检测视频场景突变。 |
| `app/core/scheduler.py` | 395 | 核心服务层 | Decision、SchedulePlan | _num、_setting、_bool、_illumination_cap、illumination_decision、parsing_needed、decide | 智能工具调度（v6.1）：按素材条件决定是否调用增强模块。 |
| `app/core/secret_store.py` | 127 | 核心服务层 | SecretError、_DATA_BLOB | _blob、_dpapi、protect、unprotect、masked、is_encrypted、safe_unprotect、clear… | 敏感配置存储：Windows 用 DPAPI 加密，避免 API Key 明文落盘。 |
| `app/core/settings.py` | 514 | 核心服务层 | AppSettings | _default_ort_threads、_portable_value、migrate_portable_paths、migrate_legacy_provider、migrate_v621_defaults、migrate_api_type_defaults | 应用级设置（与项目无关的全局配置）。 |
| `app/core/subprocess_win.py` | 62 | 核心服务层 | — | run、Popen | Windows 子进程包装器：统一静默创建（不闪控制台窗口）。 |
| `app/core/support.py` | 353 | 核心服务层 | — | _rotate、_sanitize、log、write_crash、friendly_error、show_error、qt_critical_pending、_open_logs… | 统一日志与异常提示：技术细节写进日志，界面上只给普通用户看得懂的话。 |
| `app/core/swap.py` | 1427 | 核心服务层 | EngineStatus、DetectedFace、SourceFace、SwapEngine | _ensure_runtime、_get_tile_pool、_template_points、_dst_points、_pixel_boost、_implode_tiles、_explode_tiles、_postprocess_restore… | 换脸推理引擎：人脸对齐 → 特征提取 → 换脸 → 融合贴回 → 可选修复。 |
| `app/core/swap_models.py` | 140 | 核心服务层 | SwapModelSpec | _spec、get、_match_by_name、spec_for、supported_keys | 换脸模型族规格：决定裁剪模板、单块推理尺寸、归一化与来源输入形式。 |
| `app/core/task_state.py` | 210 | 核心服务层 | JobStateStore | _json_safe、options_to_dict、options_from_dict、job_to_record、job_from_record | 任务队列持久化：只保存可序列化的任务描述，不保存引擎会话/线程。 |
| `app/core/task_status.py` | 121 | 核心服务层 | — | normalize、from_stage、key_of、is_active、is_pending、is_terminal、is_retryable、is_cancellable… | 统一任务状态定义（v6.3.0 §5.6）。 |
| `app/core/temporal_smoothing.py` | 130 | 核心服务层 | FaceSmoother、MultiFaceSmoother | — | 人脸关键点与检测框时域平滑：消除帧间抖动，避免换脸位置跳变。 |
| `app/core/tracking.py` | 837 | 核心服务层 | FailureReason、TrackingState、TrackingConfig、Track、TrackingUpdate、TrackingStateMachine | _iou、_center_dist、_landmark、_shape_distance、_box_center、_predict_box | 实时人脸跟踪状态机（v6.3.0 引入，v6.3.1 增强恢复与可观测性）。 |
| `app/core/upscaler.py` | 186 | 核心服务层 | — | model_path、available、status、_get_session、_infer_tile、_upscale_model、upscale | 输出超分辨率（v6.1）：Real-ESRGAN ONNX + Lanczos 降级。 |
| `app/core/vcam.py` | 408 | 核心服务层 | _Kernel32Stub、ObsSharedCam | _load_kernel32、_align、queue_layout、bgr_to_nv12、appdata_res_file、publish_default_format、registered、ensure_registered… | 内置虚拟摄像头：直接使用 OBS 的 DirectShow 输出滤镜 + 自研共享内存帧写入。 |
| `app/core/video_write.py` | 266 | 核心服务层 | FFmpegWriter、CvWriter | _log_path、available、usable、_close_stderr、_popen、open_writer、encoder_name | 视频写入：优先走 ffmpeg/libx264 管道，不可用时退回 OpenCV 的 mp4v。 |
| `app/engines/__init__.py` | 2 | 引擎层 | — | — | 专业引擎插件层。 |
| `app/engines/base.py` | 148 | 引擎层 | EngineSpec、EngineError、Engine、FuncEngine | — | 专业引擎插件层：所有能力的统一接口。 |
| `app/engines/external.py` | 241 | 引擎层 | ExternalEngine | _sha256_file、_resolve_command、load_external_plugins | 外部插件接口：用户自行取得授权的引擎可以按配置注册，不改核心代码。 |
| `app/engines/registry.py` | 995 | 引擎层 | — | engine、_use_version、_detect_ready、_detect、_embed_ready、_embed、_swap_ready、_swap… | 内置引擎插件注册表：把人脸检测、识别、合成、修复、追踪、融合、质评统一成插件。 |
| `app/main.py` | 375 | 其他 | — | shot_mode_enabled、_activate_main_window、_handle_instance_socket、_serve_single_instance、_notify_existing_instance、_acquire_single_instance、_release_single_instance、main | 程序入口：夜灵 AI Face Studio。 |
| `app/pipeline/__init__.py` | 5 | 流水线层 | — | — | 流水线与台账：控制层自己的执行骨架，不交给大模型自由编排。 |
| `app/pipeline/ledger.py` | 151 | 流水线层 | Ledger | _quality_number | 任务台账：把流水线每一步的输入、输出、状态、耗时、失败原因落盘。 |
| `app/pipeline/quality_loop.py` | 245 | 流水线层 | RepairStrategy、QualityBudget、QualityStep、QualityLoopResult | default_score、run_quality_loop | 质量评估与自动优化的闭环控制（v6.3.0 §5.5）。 |
| `app/pipeline/shot_plan.py` | 372 | 流水线层 | Shot、ShotPlan | _now | 多镜头任务管理（v6.3.0 §5.3）：把视频拆成镜头并逐镜头追踪状态。 |
| `app/pipeline/video_task.py` | 529 | 流水线层 | SegmentState、VideoTaskState | _now、cleanup、cleanup_segments | 视频任务状态模型（v6.3.0）：分段、断点续跑、输出校验与返工记录。 |
| `app/ui/__init__.py` | 2 | UI 层 | — | — | — |
| `app/ui/activation_dialog.py` | 331 | UI 层（不可达遗留） | ActivationDialog | format_lock、ensure_licensed | 旧 Ed25519 许可证 / 永久码弹窗，主流程已摘除、不再被调用；现行启动门禁见 `app/ui/login_dialog.py` 的 `GatePanel` 内嵌面板。 |
| `app/ui/ai_page.py` | 2302 | UI 层 | _DiagWorker、_Worker、_PreviewWorker、_OptWorker、_ResumeWorker、_AiJobAdapter… | apply_restore_constraint | AI 一键处理页：用户只做两件事——上传素材、写一句话。 |
| `app/ui/api_activation.py` | 279 | UI 层 | ApiActivateWorker、ApiActivateDialog、ApiEndpointDialog | run_api_activation、open_endpoint_dialog | API 密钥验证 / 激活 / 端点设置（v6.0.1）。 |
| `app/ui/ar_page.py` | 961 | UI 层 | _AnalyzeWorker、_RunWorker、_OptimizeWorker、ArPage | — | AR 手动合成：左上是来源、左下是目标，右上是预览、右下是输出进度。 |
| `app/ui/camera_page.py` | 1255 | UI 层 | _SourceLoader、_DeviceScanWorker、_LiveAdviceWorker、_FrameGrabber、CameraPage | _is_solid_placeholder | 实时摄像头页面：采集 → 实时检测 → 实时换脸 → 内置虚拟摄像头输出。 |
| `app/ui/common.py` | 764 | UI 层 | ElidedLabel、Card、DropCard、Pill、StatTile、CollapsibleGroup… | label、hline、thumbnail_pixmap、thumbnail_contain、field_pair、field_grid | 通用界面控件：卡片、折叠参数组、参数行、徽标、空状态、素材卡片。 |
| `app/ui/hubs.py` | 63 | UI 层 | _HubPage、WorkbenchPage、ResultsPage | — | 两大产品入口：智能合成工作台、成果与场景。 |
| `app/ui/inspector.py` | 418 | UI 层 | TextRow、Inspector | — | 右侧参数中心：六组可折叠参数，全部写回当前场景。 |
| `app/ui/layout_tokens.py` | 176 | UI 层 | — | density_for_height、density_metrics、thumb_size、rail_width、right_width、nav_text | 界面排版令牌：间距、字号、区域尺寸统一在这里定义，QSS 与各页面共用。 |
| `app/ui/main_window.py` | 2042 | UI 层 | _HealthWorker、_PrewarmWorker、MainWindow | compute_default_geometry | 主窗口：顶部工具栏 / 左侧导航 / 中央工作区 / 右侧参数 / 底部时间线与任务 / 状态栏。 |
| `app/ui/media_view.py` | 1339 | UI 层 | CanvasBox、FrameCanvas、BeforeAfterCanvas、CompareCanvas、PreviewArea | stage_dims、stage_fit、stage_size_label、stage_rect、compose_stage_frame、bgr_to_qimage、kind_cn、fmt_time | 中央预览区：输入素材 / 合成预览 / 最终输出 / 原始对比 四个视图 + 播放控制。 |
| `app/ui/model_center.py` | 666 | UI 层 | _TestWorker、_PullWorker、_StatusWorker、ModelCenterDialog | — | 模型中心（v6.0.0）。 |
| `app/ui/model_download_dialog.py` | 255 | UI 层 | _DownloadWorker、LocalModelDownloadDialog、AnalysisInstallWorker、AnalysisInstallDialog | start_local_model_download、start_analysis_install | 本地 YL 模型（FLUX / Wan）一键下载进度对话框（v6.0.0）。 |
| `app/ui/pages.py` | 948 | UI 层 | PageHeader、AdaptiveGrid、_CenterHost、ColumnSwitcher、BasePage、FitPage… | clear_layout、page_header、scroll_host | 左侧工作台各页面：概览 / 场景 / 来源 / 目标 / 人物。 |
| `app/ui/pages_extra.py` | 2615 | UI 层 | WorkspacePage、TasksPage、OutputsPage、SettingsPage、_CacheScanWorker、_ModelWorker… | — | 工作区 / 摄像头 / 任务 / 输出 / 设置 页面。 |
| `app/ui/studio.py` | 297 | UI 层 | StudioActionBar、StagePanel、StudioShell | rail_host | 工作台页面外壳：左输入栏 + 中央主舞台 + 固定操作条。 |
| `app/ui/theme.py` | 543 | UI 层 | — | ensure_font、base_font、toast、_delete_quietly、nav_icon、apply_theme | 深色专业工作站配色与全局 QSS。 |
| `app/ui/timeline.py` | 204 | UI 层 | TimelineWidget | — | 底部多轨道时间线：来源 / 目标 / 人脸映射 / 处理区间 / 预览 / 输出。 |
| `app/ui/workbench_panel.py` | 1037 | UI 层 | WorkbenchPanel | — | AI 工作台面板（v6.3.2）：把 ``ai.workbench.Workbench`` 真正接到界面上。 |
| `tools/__init__.py` | 2 | 工具脚本 / 自测 | — | — | — |
| `tools/_bench_infer_tmp.py` | 28 | 工具脚本 / 自测 | — | bench | — |
| `tools/_smoke_layout.py` | 39 | 工具脚本 / 自测 | — | — | — |
| `tools/bench_realtime.py` | 191 | 工具脚本 / 自测 | — | _synthetic_frame、_load_frame、_stats、bench、main | 实时换脸帧率基线：同一素材下对比 max_side=480/720/1080 的真实帧率。 |
| `tools/bench_restore_quality.py` | 98 | 工具脚本 / 自测 | — | _sharp、main | 修复模型横向对比：同一张脸分别用 GFPGAN / CodeFormer / GPEN 修复，输出清晰度与耗时。 |
| `tools/bench_stages.py` | 52 | 工具脚本 / 自测 | — | timed、main | 测各阶段单帧耗时，给“跳帧检测能省多少”提供实测依据（CPU 环境同样可跑）。 |
| `tools/bench_startup.py` | 124 | 工具脚本 / 自测 | — | _run_once、measure、main | 启动耗时对照：onefile / onedir / 源码三种运行方式的相对启动成本。 |
| `tools/bench_swap_quality.py` | 97 | 工具脚本 / 自测 | — | _face_sharpness、main | 换脸画质/耗时对比：同一素材跑不同像素增强，输出清晰度指标与结果图。 |
| `tools/env_check.py` | 26 | 工具脚本 / 自测 | — | main | 运行环境检测：生成中文报告到 Logs/环境检测报告.txt，并在控制台输出结论。 |
| `tools/fetch_models.py` | 90 | 工具脚本 / 自测 | — | _print_progress、main | 开发机构建脚本：把发布包需要的人脸模型下载到 Models 目录。 |
| `tools/gen_source_inventory.py` | 144 | 工具脚本 / 自测 | — | _docline、_scan、_category、build、main | 生成源码清单 docs/audit/SOURCE_INVENTORY.md（v6.3.0 §3）。 |
| `tools/install_restore_model.py` | 199 | 工具脚本 / 自测 | — | _remote_size、_progress、_sharp、list_models、register、verify_demo、main | 安装/登记更强的人脸修复模型（CodeFormer / GPEN）。 |
| `tools/install_swap_model.py` | 228 | 工具脚本 / 自测 | — | _remote_size、_progress、list_models、register、_active_name、verify_demo、main | 安装/登记更大的换脸模型（画质升级通道）。 |
| `tools/install_virtualcam.py` | 143 | 工具脚本 / 自测 | — | _is_admin、_set、_write、install、_print_format、_delete_hkcu、uninstall、_delete_tree… | 注册内置虚拟摄像头模块。 |
| `tools/make_demo.py` | 161 | 工具脚本 / 自测 | — | make_zoom_video、ensure_demo_assets、import_source、import_target、add_preview、main | 生成示例项目：把 Cache/demo 下的演示素材导入项目结构并做真实人脸分析。 |
| `tools/make_icon.py` | 34 | 工具脚本 / 自测 | — | main | 由项目根目录 yl.jpg 生成窗口图标和多尺寸 Windows ICO。 |
| `tools/make_test_assets.py` | 179 | 工具脚本 / 自测 | — | imread、imwrite、main_face、make_low_light、make_blur、make_small、make_glasses、make_occlusion… | 生成 v6.2.1 多条件回归素材库（assets/testset/）。 |
| `tools/perf_baseline.py` | 86 | 工具脚本 / 自测 | — | make_parser、save_result、compare_latency、percentile_stats | 性能基准共享工具：保存/加载/对比 JSON 基准，供 selftest_* 系列使用。 |
| `tools/run_m1_regression.py` | 139 | 工具脚本 / 自测 | — | run_one、machine_load、main | M1 性能回归套件：串行执行全部自检并汇总 JSON。 |
| `tools/selftest_ai.py` | 54 | 工具脚本 / 自测 | — | main | 引擎插件与 AI 调度自检：打印插件清单、跑一次真实换脸并输出报告。 |
| `tools/selftest_ai_page.py` | 144 | 工具脚本 / 自测 | — | check、main、_stub_message_boxes | AI 一键处理页的端到端自检：走真实界面、真实线程、真实引擎。 |
| `tools/selftest_ai_presets.py` | 80 | 工具脚本 / 自测 | — | check、profile、main | 基础分析 AI 预设自测（v6.0.0）：llama.cpp + Qwen3-VL-2B，不触发真实下载。 |
| `tools/selftest_analysis.py` | 237 | 工具脚本 / 自测 | — | check、_read、_faces、_write、_poly、_scaled、part_occlusion、part_motion… | M13 素材分析自检：逐帧遮挡、全局/主体运动模糊、事件触发抽样。 |
| `tools/selftest_api_activation.py` | 281 | 工具脚本 / 自测 | Handler | check、main | API 密钥真实验证自测（v6.0.1）：本地 mock 服务覆盖三家接口 + 错误分类 + 生成。 |
| `tools/selftest_audio.py` | 129 | 工具脚本 / 自测 | — | check、ffmpeg_version、add_tone、main | 音轨链路自测：ffmpeg 解析 → 探测 → 合并 → 降级 → 端到端视频。 |
| `tools/selftest_backend.py` | 155 | 工具脚本 / 自测 | — | gpu_memory_mb、parse_node_assignment、probe、main | 推理后端分层验证：CUDA / TensorRT / DML / CPU 独立尝试，不伪造 GPU 结果。 |
| `tools/selftest_cancel.py` | 134 | 工具脚本 / 自测 | — | check、wait_until、main | 安全取消专项：AI QThread、统一队列、重规划循环三处都必须尊重取消。 |
| `tools/selftest_chrome_vcam.py` | 189 | 工具脚本 / 自测 | — | _find_browser、_ws_send、_ws_recv、_connect、main | 用 Chrome/Chromium 实际打开虚拟摄像头，验证海外浏览器通道。 |
| `tools/selftest_degradation.py` | 261 | 工具脚本 / 自测 | — | check、_face、test_provider_chain、test_cuda_runtime_fallback、test_gfpgan_failure_keeps_swap、_fuse_case、test_fusion_quality_fallback、test_key_every_fallback… | 自动降级与新旧算法并存自测。 |
| `tools/selftest_diagnose.py` | 77 | 工具脚本 / 自测 | — | check、_fake_failed_ledger、main | 任务诊断自测：台账 → 中文原因 → 建议（规则与 AI 两条路径）。 |
| `tools/selftest_fallback.py` | 77 | 工具脚本 / 自测 | — | check、main | 备用修复路径与插件健康卡自测。 |
| `tools/selftest_gfpgan_gate.py` | 61 | 工具脚本 / 自测 | — | check、main | GFPGAN 遮挡门禁：遮挡分 >0.45 必须跳过修复，且不因跳过而加载 GFPGAN。 |
| `tools/selftest_hardware.py` | 88 | 工具脚本 / 自测 | — | check、fake、main | 硬件画像与 AI 推荐自测：纯函数分档 + 当前电脑实机探测。 |
| `tools/selftest_identity.py` | 62 | 工具脚本 / 自测 | — | check、main | 身份多因子证据单测：低余弦不再单独判失败，只有高质量低分才允许返工。 |
| `tools/selftest_layout_fit.py` | 185 | 工具脚本 / 自测 | — | check、rgb、clipped_labels、field_pairs、button_fill、card_fill、placeholder_fit、main | 布局落地自检：文字裁切 / 名称-控件成对 / 控件底色 / 画框占位文字。 |
| `tools/selftest_micro.py` | 251 | 工具脚本 / 自测 | — | check、build_clip、add_tone、probe、frame_at、main、finish | 问题 7 微片返工专项自检：帧级质量图、连续微片、定向重跑、无提升停止、音轨同步。 |
| `tools/selftest_model_hotswap.py` | 122 | 工具脚本 / 自测 | — | sha、main | 模型热更换/坏版本回滚真实测试（不重启进程）。 |
| `tools/selftest_no_scroll.py` | 123 | 工具脚本 / 自测 | — | check、spin、main | v6.2 无滚动单屏自检：功能页不出现页面级滚动，卡片/画框自适应，窗口默认居中。 |
| `tools/selftest_occlusion_gate.py` | 84 | 工具脚本 / 自测 | — | _face_frame、main | 换脸遮挡门禁测试：合成肤色脸 vs 下半脸遮挡脸，验证门禁判定与开关。 |
| `tools/selftest_opt.py` | 193 | 工具脚本 / 自测 | FakeLandmark、FakeFace、FakeSource、FakeEngine | main | 本轮优化的单元自测：去重复检测、来源只准备一次、阈值自适应、分片定位、哈希与显存探针。 |
| `tools/selftest_ort_perf.py` | 328 | 工具脚本 / 自测 | FILETIME | process_cpu_seconds、pct、gpu_memory_mb、measure、measure_mem_pattern、main | ORT 执行模式/线程梯度基准：SEQUENTIAL vs PARALLEL × intra 1/2/4/8。 |
| `tools/selftest_perf_p0.py` | 403 | 工具脚本 / 自测 | — | check、legacy_paste、legacy_restore、face_matrix、diff_stats、test_paste_equivalence、test_restore_equivalence、test_roi_geometry… | P0 性能优化的等价性与收益自检（换脸 ROI 贴回 / ffmpeg 编码 / NV12 缓存）。 |
| `tools/selftest_performance_monitor.py` | 134 | 工具脚本 / 自测 | — | check、busy、main | 性能监控器自检：环形缓存、后台写盘、监控开销。 |
| `tools/selftest_person.py` | 165 | 工具脚本 / 自测 | — | check、iou、emb_of、cos、pick_project_image、pick_project_video、first_frame、test_video… | 按人物选择自测：只换勾选的人，其他人保持原样。 |
| `tools/selftest_pipeline.py` | 186 | 工具脚本 / 自测 | — | check、_imread、_assets、test_retry_mapping、test_quality_dims、test_pipeline_and_targeted_retry、test_video_ledger、main | 流水线 / 定向返工 / 质量维度自测。 |
| `tools/selftest_policy.py` | 112 | 工具脚本 / 自测 | — | check、main | 策略层自测：证明“AI 输出再离谱，也进不了执行层”。 |
| `tools/selftest_quality.py` | 153 | 工具脚本 / 自测 | Check | imread、imwrite、biggest_face、make_mask、make_wide_mouth、main | 问题 6 质量评估专项自检：遮挡、表情突变、全帧 1080p 明细。 |
| `tools/selftest_queue.py` | 111 | 工具脚本 / 自测 | FakeWorker | check、main | 资源预检 + 队列排队自测。 |
| `tools/selftest_realtime.py` | 137 | 工具脚本 / 自测 | — | similarity、main | 实时链路自检：帧队列 → 换脸线程 → 输出帧 → 虚拟摄像头（无硬件时如实说明）。 |
| `tools/selftest_realtime_tracking.py` | 172 | 工具脚本 / 自测 | — | check、paste、make_frames、main | 实时跟踪自检：快速运动、遮挡、场景切换、TrackedDetector 接入 LiveSwapper。 |
| `tools/selftest_replan.py` | 170 | 工具脚本 / 自测 | — | check、one_face、with_restore、main | 问题 2 专项自检：重规划、策略校验、GFPGAN 降级与停止条件。 |
| `tools/selftest_report.py` | 99 | 工具脚本 / 自测 | — | check、main | 报告自动诊断 / 对比图 / 缓存清理自测。 |
| `tools/selftest_resume.py` | 171 | 工具脚本 / 自测 | — | check、count_frames、make_clip、read_state、test_fresh、test_crash_and_resume、main | 分片输出与断点续跑自测： |
| `tools/selftest_retry_auto.py` | 96 | 工具脚本 / 自测 | — | frames_of、main | 自动返工链路：抽检只有中间样帧不达标时，只重跑那一片而不是整段。 |
| `tools/selftest_rework.py` | 97 | 工具脚本 / 自测 | — | sha、frames_of、main | 分片级返工自测：只重跑指定分片，别的分片字节不变，拼片后帧数不丢。 |
| `tools/selftest_scene_change.py` | 54 | 工具脚本 / 自测 | — | main | 场景切换检测测试：突变触发、静止不误报、reset 清空历史。 |
| `tools/selftest_serial_queue.py` | 164 | 工具脚本 / 自测 | FakeWorker | wait、main | 严格单任务队列与失败重试的真实验收脚本（不依赖 GUI）。 |
| `tools/selftest_session_lifecycle.py` | 82 | 工具脚本 / 自测 | — | check、main | Session 生命周期自检：参数切换后旧 Session 引用必须失效，加载失败返回原帧。 |
| `tools/selftest_swap.py` | 87 | 工具脚本 / 自测 | — | cosine、main | 换脸引擎自检：真实跑一遍检测→特征→换脸→贴回→修复，并给出量化结论。 |
| `tools/selftest_temporal.py` | 87 | 工具脚本 / 自测 | — | _lm、main | 时域平滑测试：静止人脸抖动抑制、低置信度更强平滑、reset/丢失清理。 |
| `tools/selftest_tracking.py` | 217 | 工具脚本 / 自测 | — | check、finish、write_clip、build_200、count_frames、verify_200、main | 问题 5 专项自检：关键帧检测+光流跟踪、20 帧微片、按帧区间续跑。 |
| `tools/selftest_ui_layout_v2.py` | 154 | 工具脚本 / 自测 | — | check、main | 工作台布局 v5.2.0 自检：主舞台尺寸、左栏宽度、断点与播放条收放。 |
| `tools/selftest_ui_new.py` | 252 | 工具脚本 / 自测 | — | check、main、_stub_message_boxes | v6.0.0 界面控件自测：六大主入口、AI 5 窗口、AR 3 窗口、设置页卡片与模型中心。 |
| `tools/selftest_v61.py` | 373 | 工具脚本 / 自测 | Check | imread、main | v6.1 质量增强模块自检：关键点/解析/光照匹配/质量报告/智能调度/超分/分割/台账/实时跟踪。 |
| `tools/selftest_v621.py` | 389 | 工具脚本 / 自测 | Check | imread、_with_settings、main | v6.2.1 优化自检：默认值/迁移、调度阈值、修复模型选择、实时条件触发、UI 与资源释放。 |
| `tools/selftest_v623.py` | 274 | 工具脚本 / 自测 | Handler | check、core_checks、ui_checks、main | v6.2.3 自检：YL4API（Alibaba MaaS）+ 作图 AI 密钥激活根因修复 + 7 个选项。 |
| `tools/selftest_v625.py` | 280 | 工具脚本 / 自测 | — | check、spin、_mime、_drag_enter、_drop、main、_stub_message_boxes | v6.2.5 自检：拖拽上传、Before/After 滑动对比、SVG 导航图标、设置页签、授权窗与安装器文案。 |
| `tools/selftest_vcam.py` | 84 | 工具脚本 / 自测 | — | main | 内置虚拟摄像头端到端自检：写入共享内存 → 用 DirectShow 当普通摄像头读回。 |
| `tools/selftest_vcam_app.py` | 96 | 工具脚本 / 自测 | — | main | 按程序真实调用路径验证虚拟摄像头：VirtualCamera.start → send → 用摄像头读回比对。 |
| `tools/selftest_video_ai.py` | 105 | 工具脚本 / 自测 | — | check、make_clip、readback、main | 视频链路自检：素材分析 → 可读方案 → 用户确认后执行 → 质评与成片自检。 |
| `tools/selftest_vram.py` | 274 | 工具脚本 / 自测 | _FakeWorker | check、skip、_fake_gpu、_wait、test_parser、test_check_vram、test_monitor、test_scheduler… | 问题 8 自测：nvidia-smi 兼容、显存预检、探针与严格单任务队列。 |
| `tools/shots.py` | 95 | 工具脚本 / 自测 | — | pump、main | 批量生成界面截图（离屏渲染）。 |
| `tools/shots_auth.py` | 31 | 工具脚本 / 自测 | — | main | 生成授权窗口截图（不触发真实授权写入）。 |
| `tools/shots_auto.py` | 66 | 工具脚本 / 自测 | — | pump、main | 生成“跨设备自动推荐”验收截图。 |
| `tools/shots_presets.py` | 70 | 工具脚本 / 自测 | — | pump、main | 生成本机模型预设验收截图。 |
| `tools/smoke_test.py` | 144 | 工具脚本 / 自测 | — | check、wait_for_jobs、app_process、main | 端到端冒烟测试：不依赖人工点击，直接驱动主窗口完成真实流程。 |
| `tools/stamp_model_hashes.py` | 151 | 工具脚本 / 自测 | — | sha256_file、resolve、iter_versions、main | 回填 / 校验 ``Models/versions.json`` 的 SHA256 与体积。 |
| `tools/stamp_vendor_hash.py` | 86 | 工具脚本 / 自测 | — | sha256_file、declared_hash、main | 回填 / 校验内置虚拟摄像头模块的 SHA256 清单（P1-5）。 |
| `tools/static_check.py` | 256 | 工具脚本 / 自测 | — | iter_py_files、_module_for、_local_target_exists、check_file、run、write_report、main | 静态检查（v6.3.0 引入，v6.3.1 增强）：语法 / 本地导入 / 重复定义 / 危险写法 / 敏感信息 / 吞异常。 |
| `tools/test_runner.py` | 631 | 工具脚本 / 自测 | Entry | _e、_models_present、_vcam_present、_gpu_present、_camera_present、_network_allowed、_demo_present、_project_present… | HCSP 统一测试入口（v6.3.0 引入，v6.3.1 增强隔离/分级/分类）。 |
| `tools/tests/__init__.py` | 2 | 单元测试 | — | — | HCSP 单元测试包（v6.3.0 统一测试入口 ``python -m tools.test_runner`` 使用）。 |
| `tools/tests/test_ai_workbench.py` | 360 | 单元测试 | FakeGenerative、RecordingExecutor、WorkbenchTest | make_output、ref_analyzer、target_analyzer、build | AI 工作台流程测试（v6.3.1）。 |
| `tools/tests/test_camera_lifecycle.py` | 344 | 单元测试 | FakeCapture、FakeEngine、FakeMainWindow、CameraLifecycleTest | — | 摄像头生命周期代码级测试（mock 设备，不使用真实摄像头）。 |
| `tools/tests/test_generative.py` | 114 | 单元测试 | FakeGenerative、GenerativeServiceTest | — | 生成式服务接口测试（v6.3.0 §5.3）。 |
| `tools/tests/test_image_ai_api.py` | 313 | 单元测试 | _MockResponse、ApiConfigTest | _patch_urlopen、_result、call_count_update | 作图 AI API 连接与生成测试。 |
| `tools/tests/test_installer_safety.py` | 114 | 单元测试 | InstallerSafetyTest | _load_build_release | 安装载荷拷贝安全测试；仅使用临时目录，不运行安装/卸载。 |
| `tools/tests/test_llama_cpp_download.py` | 343 | 单元测试 | _MockResponse、PullModelTest、VerifyTest、LlamaCppAvailabilityTest | _make_gguf_file、_make_html_error、_sha256_of | Qwen3-VL-2B 模型下载与校验测试。 |
| `tools/tests/test_llama_runtime_status.py` | 556 | 单元测试 | _MockResponse、_FakeProc、_Base、RuntimeTest、ModelStatusTest、ServiceTest… | _sha、_gguf_bytes | 基础分析 AI 运行时/模型/视觉推理状态回归测试（v6.3.2.1，CPU-only）。 |
| `tools/tests/test_model_install_download.py` | 80 | 单元测试 | Response、ModelInstallDownloadTest | — | 构建期随包模型下载器续传测试；全程使用 fake response 和临时目录。 |
| `tools/tests/test_model_manager_safety.py` | 86 | 单元测试 | ModelManagerSafetyTest | — | 模型版本清单路径与损坏恢复测试；仅使用隔离临时目录。 |
| `tools/tests/test_model_service.py` | 118 | 单元测试 | ModelServiceTest | — | 统一模型服务测试（v6.3.0 §5.4）。 |
| `tools/tests/test_persistence_safety.py` | 132 | 单元测试 | ProjectPersistenceSafetyTest、CacheCleanupSafetyTest、ResumeArtifactPathSafetyTest | — | 项目与缓存清理边界的本地临时目录测试；不触碰用户项目或缓存。 |
| `tools/tests/test_quality_loop.py` | 194 | 单元测试 | QualityLoopTest、AgentOptimizeTest | img | 质量闭环与 Agent 规则优化测试（v6.3.0 §5.5）。 |
| `tools/tests/test_realtime_liveswapper.py` | 324 | 单元测试 | ScriptedTracker、FakeEngine、LiveSwapperIntegrationTest | make_frame、face、build_swapper、_preview_filled | LiveSwapper 实时接入测试（v6.3.1）。 |
| `tools/tests/test_realtime_queue_perf.py` | 218 | 单元测试 | ScriptedTracker、FakeEngine、RealtimeQueuePerfTest | make_frame、face、build_swapper | 实时帧队列统计与性能记录测试（v6.3.2.1 任务五 / 任务九）。 |
| `tools/tests/test_redetect_state_machine.py` | 365 | 单元测试 | _DetectedFace、FullDetectTracker、FakeEngine、RedetectStateMachineTest | make_frame、face、build_swapper | 实时重新检测状态机与合成恢复链路测试（v6.3.2.1 第四阶段）。 |
| `tools/tests/test_security.py` | 247 | 单元测试 | SecretRedactionTest、ModelVerifyAndPathGuardTest、SubprocessAndStaticCheckTest | — | 安全与数据完整性测试（v6.3.1）。 |
| `tools/tests/test_shot_plan.py` | 214 | 单元测试 | ShotPlanTest、AssistantShotSyncTest | segments | 多镜头任务管理测试（v6.3.0 §5.3）。 |
| `tools/tests/test_synthesis_result_display.py` | 281 | 单元测试 | _MediaTest、_QtBase、PreviewDisplayTest、WorkerResultTest | _image | 合成结果写入/回传/预览显示链路回归测试（v6.3.2.1，CPU-only）。 |
| `tools/tests/test_task_manager.py` | 248 | 单元测试 | FakeWorker、TaskStatusTest、TaskStateFailureTest、SchedulerOrderTest | wait | 统一任务管理测试（v6.3.0 §5.6）。 |
| `tools/tests/test_task_ui.py` | 214 | 单元测试 | FakeWorker、FakeMainWindow、TasksPageTest | wait | 统一任务管理界面测试（v6.3.1，离屏 Qt）。 |
| `tools/tests/test_tracking_fsm.py` | 337 | 单元测试 | TrackingStateMachineTest | face、machine | 实时跟踪状态机单元测试（纯逻辑，不需要模型 / 摄像头 / GPU）。 |
| `tools/tests/test_video_task.py` | 450 | 单元测试 | VideoTaskStateTest、VideoPipelineTest | make_clip | 视频任务状态模型与分段流水线测试（v6.3.0 §5.2）。 |
| `tools/tests/test_virtual_camera.py` | 297 | 单元测试 | MockK32、MockKernel32、ObsSharedCamTest、VirtualCameraTest | make_bgr_frame | 内置虚拟摄像头（ObsSharedCam / VirtualCamera）代码级测试。 |
| `tools/tests/test_workbench_flow.py` | 740 | 单元测试 | FakeExecutor、FakeGenerative、WorkbenchTestBase、ProjectManagementTest、MaterialGovernanceTest、MultiShotAndDeliveryTest… | make_clip、make_image、fake_ref_analyzer、fake_target_analyzer | AI 工作台闭环与异常治理测试（v6.3.2）。 |
| `tools/tests/test_workbench_ui.py` | 321 | 单元测试 | WorkbenchUITestBase、WorkbenchModeAndFlowTest、ProjectAndTaskUIControlTest | spin、wait_until | AI 工作台界面与编排层集成测试（v6.3.2）。 |
| `tools/verification/_probe_ar_preview.py` | 61 | 验收/探针脚本 | DummyMW | main | 临时探针：离屏验证 AR 视频预览循环是否真的在推进帧。 |
| `tools/verification/_probe_cache_clean.py` | 62 | 验收/探针脚本 | — | main | 临时探针：中间产物清理的时间语义与保留规则。 |
| `tools/verification/_probe_installer_ui.py` | 64 | 验收/探针脚本 | — | check_installer、check_uninstaller | 临时探针：安装器/卸载器 Tk 窗口能否正常构建、按钮是否完整可见。 |
| `tools/verification/_probe_license.py` | 54 | 验收/探针脚本 | — | make_payload | 临时探针：复现安装器写永久授权的落盘路径。 |
| `tools/verification/_verify_ai_video.py` | 90 | 验收/探针脚本 | — | check、make_video、main | 单独进程验证 AI 视频链路，避免图片任务的模型内存占用影响容量准入。 |
| `tools/verification/_verify_ai_workbench.py` | 230 | 验收/探针脚本 | — | check、wait、stage_outputs、make_video、main、_stub_message_boxes | AI 工作台真实回归：GUI 选图 → 预览 → 执行 → 结果呈现 → 持久化。 |
| `tools/verification/_verify_ar_manual.py` | 155 | 验收/探针脚本 | — | check、main、_stub_message_boxes | AR 自动合成真实回归（v6.0.0）：选来源/目标 → 自动合成 → 默认优化增强 → 结果呈现。 |
| `tools/verification/_verify_v501.py` | 167 | 验收/探针脚本 | — | check、check_version、check_settings、check_wiring、check_dry_run、check_sandbox、check_scheduler、check_ui | v5.0.1 / W4A 验证：版本号、设置键、clean_artifacts、离屏设置页、调度器生命周期。 |
| `tools/verification/_verify_v501_fixes.py` | 223 | 验收/探针脚本 | — | check、make_payload、case_license、case_cache、case_restore、case_shot_gate、_tk_available、case_uninstaller_ui… | v5.0.1 真机缺陷修复复验：授权落盘 / 中间产物清理 / 修复开关 / --shot 门禁 / Tk 窗口。 |
| `tools/verification/_verify_v501_win.py` | 133 | 验收/探针脚本 | — | _restore_vcam、check、check_dpapi、check_licensing、check_vcam、check_installer | v5.0.1 / W4B：Windows 专属链路本机验证（DPAPI / 授权 / 虚拟摄像头 / 安装器）。 |
| `tools/verification/_verify_v600.py` | 242 | 验收/探针脚本 | — | check、core_checks、ui_checks、main | v6.0.0 验收自检：逐项核对 docs/v6/v6.0.0_final_state.md §10 验收标准。 |
| `tools/verification/_verify_v601.py` | 226 | 验收/探针脚本 | — | check、ratio_ok、core_checks、ui_checks、main | v6.0.1 验收自检：AR 确认按钮 / 2:3 画布 / API 真实验证 / 三栏布局。 |
| `tools/verification/_verify_w1_layout.py` | 122 | 验收/探针脚本 | — | _restore_vcam、check、make_payload、run_case、run_switch_case | W1 验证：安装器/卸载器对 onedir（_internal）与 onefile 两种载荷的处理。 |
| `tools/verification/_verify_w3_release.py` | 159 | 验收/探针脚本 | — | check、sha256、file_version、toc_names、c_size、c_sha、payload_app、c_version… | W3 验证：重建后的发布包大小 / SHA256 / 文件版本 / 归档内容。 |
| `tools/verification/legacy/selftest_auto_provider.py` | 118 | 验收/探针脚本 | — | check、main | 自动 provider 解析与模型中心保存自测。 |
| `tools/verification/legacy/selftest_cloud_models.py` | 302 | 验收/探针脚本 | _Handler、_NoModelsHandler、_FakePageAI、_FakeMW、_QuietBox | check、_serve、_wait、main | 云端外接模型自检：填好 API 地址+密钥后，是否自动列出可选模型。 |
| `tools/verify_bundled_assets.py` | 203 | 工具脚本 / 自测 | — | check、_sha、check_models、check_tools、check_packaging、check_runtime_policy、main | 发布前自检：确认“除 Ollama 与 Ollama 大模型外，全部随包内置”。 |
| `tools/verify_reports.py` | 132 | 工具脚本 / 自测 | — | _parse_facts、_actual_facts、check、main | 报告一致性门禁（v6.3.1）。 |
| `tools/verify_versions.py` | 89 | 工具脚本 / 自测 | — | _version、check、main | 版本一致性门禁：APP_VERSION / Windows 版本资源 / 发布资料一致。 |
| `installer/app_installer.py` | 1158 | 安装/卸载器 | InstallerUI | _focus_existing_installer、_acquire_single_instance、payload_dir、default_target、_known_folder、desktop_dir、start_menu_dir、_shortcut… | 夜灵 AI Face Studio Windows 安装器（Tkinter，完全离线 TOTP 门禁）。 |
| `installer/uninstaller.py` | 417 | 安装/卸载器 | UninstallUI | _known_folder、shortcut_paths、_delete_tree、_remove、_schedule_cleanup、_registered_target、_same_path、_is_inside… | 夜灵 AI Face Studio 卸载器：默认保留用户项目/模型，删除授权与程序文件。 |
| `packaging/build_release.py` | 294 | 打包构建 | — | _sha256、verify_versions、verify_bundled_assets、stage_models、run、_flatten_onedir、_prepare_output_dir、main | 构建 Windows 安装包：主程序 + 卸载器 + TOTP 安装器。 |

## 人工结论：保留 / 修改 / 合并 / 删除

- **保留（业务主干）**：`app/core/*`（除下列待改项）、`app/engines/*`、`app/ai/*`、`app/ui/*`、`app/pipeline/*`、`installer/*`、`packaging/*`。
- **保留并升级（v6.3.0 修改）**：`app/core/realtime.py`（接入跟踪状态机）、`app/core/jobs.py`（分段/续跑/校验）、`app/ai/agent.py`（复用质量闭环）、`app/ai/assistant.py`（镜头表同步）、`app/core/job_scheduler.py`（优先级/暂停）、`app/core/task_state.py`（统一状态常量）、`app/core/temporal_smoothing.py`（alpha=0 直通修复）。
- **新增（v6.3.0）**：`app/core/tracking.py`、`app/core/model_service.py`、`app/core/task_status.py`、`app/pipeline/video_task.py`、`app/pipeline/quality_loop.py`、`app/pipeline/shot_plan.py`、`app/ai/generative.py`、`tools/test_runner.py`、`tools/static_check.py`、`tools/tests/*`。
- **删除（死代码）**：`installer/uninstaller.py` 中重复且会无条件删除 CLSID 的 `_remove_vcam_registration()`（被同名的安全版本覆盖，从不生效）。
- **历史/归档（不删除、不纳入当前回归）**：`tools/verification/legacy/*`、`tools/verification/_verify_v501*.py`、`tools/_bench_infer_tmp.py`、`tools/_smoke_layout.py`（一次性调试脚本，保留作历史证据）。
- **未发现重复实现的功能模块**：人脸检测/特征/换脸/修复各自只有一条主链路；模型清单（`core/models.py`）、版本清单（`core/model_manager.py`）、生成模型下载（`core/model_download.py`）职责不重叠，v6.3.0 用 `core/model_service.py` 统一对外，不搬迁旧实现。
