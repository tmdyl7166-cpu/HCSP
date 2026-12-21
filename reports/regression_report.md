# 回归测试报告（v6.3.1）

**范围**：`--suite unit`、`--suite pipeline`、`--suite ai`、`--suite integration`、`--suite regression`（`--suite all`）
**数据来源**：`reports/test_results.json`、`reports/test_summary.md`（由 `tools/test_runner.py` 生成，事实数字与审计报告机器校验）

---

## 一、回归关注点（v6.3.1 改动涉及面）

| 改动 | 回归关注 | 覆盖 |
| --- | --- | --- |
| `core/tracking.py` 运动预测/形状判据/低置信度/拒绝上限/结构化原因 | 原 7 状态流转与身份接受/拒绝语义不变；多目标隔离不被破坏；旧 4 参 matcher 兼容 | `test_tracking_fsm`（23，原 13 全部保留并通过）、`test_realtime_liveswapper`（10） |
| `core/realtime.py` 参考帧身份再确认、`_process_frame` 拆分、清理 | 实时链路字段向后兼容（`tracking_state`/`tracking_label` 保留）；保持态不贴图；单帧异常不终止链路 | `test_realtime_liveswapper`、`selftest_realtime_tracking`（需模型/真机） |
| `pipeline/video_task.py` + `core/jobs.py` 镜头级状态/返工/断点/音画校验 | 原导出字段不变（`output/kind/frames/resolution/fps/swap/note/task`）；取消/续跑/参数变化语义兼容；成功清理、失败保留 | `test_video_task`（16，原 9 保留并通过）、`selftest_cancel`（10）、`selftest_queue`（17） |
| `pipeline/shot_plan.py` 镜头级独立需求/参数/返工历史/保真/拆分 | 既有 `from_segments`/`mark`/`record_*`/落盘往返兼容；`assistant._sync_shots` 不丢数据 | `test_shot_plan`（12，原 7 保留并通过） |
| `core/job_scheduler.py` + `task_state.py` 耗时/历史/脱敏 | 串行语义、优先级 FIFO、暂停/恢复/取消/重试、重启恢复 | `test_task_manager`（12，原 9 保留并通过）、`selftest_serial_queue`、`selftest_queue` |
| `ui/pages_extra.py::TasksPage` 重写 | 任务列表/控制/历史正常；运行中任务暂停明确提示 | `test_task_ui`（5）、`selftest_ui_new`/`selftest_layout_fit`/`selftest_no_scroll`（既有 UI 套件） |
| `ai/workbench.py` 新增 | 不影响既有 AI 页面/assistant 入口 | `test_ai_workbench`（8）、`selftest_ai_presets`、`_verify_v601` |
| `core/model_download/model_service/secret_store` 安全加固 | 默认校验行为不变（`require_hash` 默认 False）；密钥读写路径不变 | `test_security`（11）、`test_model_service`（9）、`test_generative`（6） |
| `core/resources.py` 可用内存跨平台读取 + `assistant._peak_mb` 跨平台 | Windows 行为不变（GlobalMemoryStatusEx / psapi 仍优先） | `selftest_queue`（内存 3 项在 Linux 也通过）、`selftest_opt`（28） |
| `core/vcam.py` 延迟加载 kernel32 | Windows 行为不变；非 Windows 导入不再崩 | `test_task_ui`（导入 `pages_extra` → `camera_page` → `vcam` 通过） |
| 版本号 6.3.1 | `APP_VERSION` / `version_*.txt` / 功能说明书 / README / 发布说明一致 | `tools.verify_versions`（通过） |
| 报告事实一致性 | 审计报告与生成报告一致 | `tools.verify_reports`（通过） |

## 二、既有断言修订记录（保留历史）

`_verify_v601` 在 v6.3.0 修订的 5 项断言（窄屏右栏并入 `ai_tab_lay`、参考照片盒 2:3 比例、
`CanvasBox._fill`、`STUDIO_THREE_COL_W` 位于窗口区间）继续保留，本版实测 **29/29 通过**。

## 三、结果摘要

- 全量套件逐项结果（PASS / FAIL / ERROR / NOT_RUN + 原因 + 耗时 + 用例数 + 目标/输入/预期登记）
  见 `reports/test_summary.md`；机器可读结果见 `reports/test_results.json`。
- 未执行项全部为客观前提不满足：缺少随包模型（`Models/`）、未注册虚拟摄像头、无摄像头、
  可用内存不足、需要外部网络/API；**没有被改成通过的未执行项，没有删除失败断言**。
- 测试清单共 65 项（新增 `test_realtime_liveswapper`、`test_task_ui`、`test_ai_workbench`、`test_security`）。

