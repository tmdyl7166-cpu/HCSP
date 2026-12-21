# 回归测试报告（v6.3.0）

**范围**：`--suite unit`、`--suite pipeline`、`--suite ai`、`--suite integration`、`--suite regression`
**数据来源**：`reports/test_results.json`（由 `tools/test_runner.py` 生成）、`reports/test_summary.md`

---

## 一、回归关注点（本次改动涉及面）

| 改动 | 回归关注 | 覆盖 |
| --- | --- | --- |
| `core/realtime.py` 接入跟踪状态机 | 实时链路是否仍能出帧、预览字段是否兼容 | `test_tracking_fsm`（13）、`selftest_realtime_tracking`（需模型）、`selftest_ui_new` 等 |
| `core/jobs.py` 视频分段导出 | 导出仍返回原字段、音轨保留、取消语义 | `test_video_task`（9）、`selftest_cancel`、`selftest_audio` |
| `core/job_scheduler.py` 优先级/暂停 | 串行语义、FIFO（同优先级）、重试、重启恢复 | `test_task_manager`（9）、`selftest_serial_queue`、`selftest_queue` |
| `ai/agent.py` 接入质量闭环 | 优化返回键不变、不越修越差 | `test_quality_loop`（9）、`selftest_opt`（28） |
| `ai/assistant.py` 追加镜头表 | 视频流水线状态文件仍可识别 | `test_shot_plan`（7）、`selftest_pipeline`、`selftest_resume` |
| `core/temporal_smoothing.py` 修正 alpha=0 | 平滑强度不变、直通生效 | `selftest_temporal`（7，原失败已转通过） |
| `installer/uninstaller.py` 删除死代码 | 卸载逻辑不变（安全版本原本就是生效版本） | 静态检查重复定义 0；实机卸载待外部环境 |
| 版本号 6.3.0 | `APP_VERSION` / `version_*.txt` / 功能说明书一致 | `tools.verify_versions`（通过） |

## 二、`_verify_v601` 29 项修订记录

| 项 | 原断言 | 修订后断言 | 依据 |
| --- | --- | --- | --- |
| 1 | AI 参考照片盒尺寸 == 120×180 | 2:3 比例且 ≤120×180 | `ai_page.py` 紧凑缩略 56×84 |
| 2 | AR `source_view` 为 2:3 | `stage_fill()` + `CanvasBox._fill` 为真 | v6.2.2 `CanvasBox` 文档 |
| 3 | AR `target_view` 为 2:3 | 同上 | 同上 |
| 4 | 窄屏右栏并入 `rail_layout` | 右栏并入 `ai_tab_lay`（左栏第二个页签） | `ai_page._apply_three_col` |
| 5 | `STUDIO_THREE_COL_W == 1020` | 常量存在且位于 `WINDOW_MIN_W..WINDOW_DEFAULT_W` | `layout_tokens.py`（1340） |

修订后实跑：**29/29 通过**（`python tools/verification/_verify_v601.py`）。

## 三、结果摘要

- 在审计过程中已实际验证通过的项目（单元测试 62 项、`selftest_policy` 14、
  `selftest_temporal` 7、`selftest_opt` 28、`selftest_identity` 7、`selftest_hardware` 18、
  `selftest_degradation` 12、`selftest_quality` 5、`selftest_ai`/`selftest_audio`/`selftest_model_hotswap`/
  `selftest_session_lifecycle` 退出码 0、`_verify_v601` 29/29）见 `docs/audit/FINAL_AUDIT_REPORT.md` §三。
- 全量套件的最终逐项结果（通过/失败/错误/未执行 + 原因）由 `reports/test_summary.md` 给出。
- **未执行项**均为外部环境前提不满足（缺模型/缺设备/内存不足/需要网络），在报告中单列，
  不会被记成“通过”。
