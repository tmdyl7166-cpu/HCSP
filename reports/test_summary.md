# 自动化测试报告（suite=all）

- 生成时间：2026-12-21 08:16:06
- 测试项：61（通过 33 / 失败 0 / 错误 0 / 未执行 28）
- 用例计数：811
- 耗时：821.35 秒

| 测试项 | 套件 | 结果 | 用例数 | 耗时(s) | 说明 |
| --- | --- | --- | --- | --- | --- |
| test_tracking_fsm | unit,pipeline | 通过 | 13 | 1.72 | 实时跟踪状态机 |
| test_video_task | unit,pipeline | 通过 | 9 | 7.49 | 视频分段/续跑/输出校验 |
| test_quality_loop | unit,ai,pipeline | 通过 | 9 | 2.48 | 质量闭环与 Agent 规则优化 |
| test_model_service | unit | 通过 | 9 | 1.67 | 统一模型服务 |
| test_generative | unit,ai | 通过 | 6 | 2.64 | 生成式服务接口（不伪造成功） |
| test_shot_plan | unit,ai,pipeline | 通过 | 7 | 1.71 | 多镜头任务管理 |
| test_task_manager | unit | 通过 | 9 | 4.89 | 统一任务状态与队列 |
| selftest_policy | unit,ai | 通过 | 14 | 2.49 |  |
| selftest_scene_change | unit | 通过 | 6 | 1.05 |  |
| selftest_ai_presets | unit,ai | 通过 | 15 | 0.39 |  |
| selftest_report | unit | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_diagnose | unit | 通过 | 4 | 0.97 |  |
| selftest_hardware | unit | 通过 | 18 | 4.98 |  |
| selftest_quality | unit | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_identity | unit | 通过 | 7 | 1.1 |  |
| selftest_temporal | unit | 通过 | 7 | 1.9 |  |
| selftest_occlusion_gate | unit | 通过 | 9 | 1.81 |  |
| selftest_opt | unit,pipeline | 通过 | 28 | 2.69 |  |
| selftest_backend | unit | 通过 | 0 | 4.37 |  |
| selftest_ai | unit,ai | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_audio | unit,pipeline | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_performance_monitor | unit | 通过 | 8 | 7.74 |  |
| selftest_model_hotswap | unit | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_degradation | unit | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_session_lifecycle | unit | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_pipeline | pipeline | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_resume | pipeline | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_rework | pipeline | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_micro | pipeline | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_cancel | pipeline | 通过 | 10 | 4.06 |  |
| selftest_queue | pipeline | 通过 | 17 | 3.76 |  |
| selftest_serial_queue | pipeline,integration | 通过 | 0 | 2.56 |  |
| selftest_video_ai | pipeline | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_replan | ai | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_retry_auto | ai | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_fallback | ai | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_ai_page | ai,integration | 未执行 | 0 | 146.67 | 执行超时（>150s），需要更充裕的运行环境 |
| selftest_analysis | ai | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| smoke_test | integration | 未执行 | 0 | 99.97 | 执行超时（>150s），需要更充裕的运行环境 |
| selftest_ui_new | integration | 通过 | 72 | 8.03 |  |
| selftest_layout_fit | integration | 通过 | 181 | 22.77 |  |
| selftest_no_scroll | integration | 通过 | 142 | 26.02 |  |
| selftest_ui_layout_v2 | integration | 通过 | 57 | 7.6 |  |
| verify_v601 | regression,integration | 通过 | 29 | 6.61 | v6.0.1 验收 29 项 |
| selftest_v61 | regression | 通过 | 17 | 167.21 |  |
| selftest_v621 | regression | 通过 | 16 | 12.6 |  |
| selftest_v623 | regression | 通过 | 24 | 2.61 |  |
| selftest_v625 | regression | 通过 | 40 | 7.67 |  |
| verify_ai_workbench | regression | 通过 | 16 | 71.61 |  |
| selftest_vcam | integration | 未执行 | 0 | 0.0 | 未注册虚拟摄像头驱动，需要真实环境验证 |
| selftest_vcam_app | integration | 未执行 | 0 | 0.0 | 未注册虚拟摄像头驱动，需要真实环境验证 |
| selftest_realtime | regression | 未执行 | 0 | 0.0 | 未检测到可用摄像头，需要真实环境验证 |
| selftest_realtime_tracking | regression | 通过 | 12 | 12.29 |  |
| selftest_ort_perf | regression | 通过 | 0 | 167.22 |  |
| selftest_perf_p0 | regression | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_vram | regression | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_tracking | regression | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_swap | regression | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_person | regression | 未执行 | 0 | 0.0 | 可用内存低于 2500 MB，真实推理测试需在内存充足时执行 |
| selftest_api_activation | regression | 未执行 | 0 | 0.0 | 需要外部网络/API（设置 HCSP_TEST_NETWORK=1 才执行） |
| selftest_chrome_vcam | regression | 未执行 | 0 | 0.0 | 需要外部网络/API（设置 HCSP_TEST_NETWORK=1 才执行） |

## 未执行项（需要外部环境验证）

- **selftest_report**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_quality**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_ai**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_audio**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_model_hotswap**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_degradation**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_session_lifecycle**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_pipeline**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_resume**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_rework**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_micro**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_video_ai**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_replan**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_retry_auto**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_fallback**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_ai_page**：执行超时（>150s），需要更充裕的运行环境
- **selftest_analysis**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **smoke_test**：执行超时（>150s），需要更充裕的运行环境
- **selftest_vcam**：未注册虚拟摄像头驱动，需要真实环境验证
- **selftest_vcam_app**：未注册虚拟摄像头驱动，需要真实环境验证
- **selftest_realtime**：未检测到可用摄像头，需要真实环境验证
- **selftest_perf_p0**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_vram**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_tracking**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_swap**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_person**：可用内存低于 2500 MB，真实推理测试需在内存充足时执行
- **selftest_api_activation**：需要外部网络/API（设置 HCSP_TEST_NETWORK=1 才执行）
- **selftest_chrome_vcam**：需要外部网络/API（设置 HCSP_TEST_NETWORK=1 才执行）
