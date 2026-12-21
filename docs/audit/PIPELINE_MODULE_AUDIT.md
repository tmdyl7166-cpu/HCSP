# 流水线模块审计（PIPELINE_MODULE_AUDIT）

**范围**：`app/pipeline/{ledger,video_task,quality_loop,shot_plan}.py` + `app/ai/assistant.py` 内的
分段/返工/合并/报告函数 + `app/core/jobs.py::_Worker` 的导出流水线。

---

## 一、完整执行路径（视频）

```
输入素材
  → analyze_source / analyze_target / analyze_video         （素材分析、人物聚类）
  → planner.make_plan + policy.validate_plan                （任务规划 + 策略审查）
  → _process_segments                                       （分段编码：每 segment_frames 一片）
       ├─ TrackedDetector 逐帧检测/跟踪
       ├─ engine.swap + blend_fusion（+ restore/usm）
       ├─ 每片落盘 → state["segments"].append → _sync_shots → _save_state
       └─ 采样帧写入 state["samples"]（供后续质评）
  → _concat_segments（ffmpeg -c copy，失败则逐帧重编码）
  → _mux_audio_stage（保留原音轨，失败输出无声并说明）
  → _evaluate_samples + quality_assessment（质量评价）
  → _bad_segments / _rework_micro / _rework_segments（定向返工，最多 max_replans 轮）
  → _record_shot_rework（镜头表记录返工次数与原因）
  → _output_check（成片自检：可播放、时长/帧数）
  → _write_report + 对比图 + resume_*.json
```

**导出流水线（`jobs._run_video`，v6.3.0 升级）**：
```
JobOptions(resume, segment_frames)
  → VideoTaskState(输入/参数/模型版本/分段/阶段) → <out>.task.json
  → 逐段编码 seg_XXXX.mp4（已完成分段直接复用，校验后可跳过）
  → 每段 validate_segment（可解码 + 帧数 ±2）
  → _concat_segments → 音轨 → validate_output（时长 ≥ 95%）
  → 成功：清理分段目录与断点；取消/失败：保留断点，resume=True 可续跑
```

---

## 二、逐项检查结果

| 检查项 | 结论 | 依据 |
| --- | --- | --- |
| 分片边界不一致 | **修复** | `jobs._run_video` 旧实现用 `cap.set(POS_FRAMES, f0)` 单次定位；新实现按段 `_open_at()`，seek 不精确时顺序重读，且按实际写入帧数校验分段 |
| 任务重复执行 | 未发现 | `job_scheduler._duplicate` 按 out/target 去重；`resume` 只复用已完成分段 |
| 输出文件覆盖 | 有边界 | 输出写到 `out_path`；中途文件 `_video_only.mp4` / `_segments/` 在同目录，成功后才 `shutil.move`；`assistant` 返工写到 `alt_path` 再替换 |
| 中间文件无法清理 | 有清理 | `cache.clean_artifacts` 清 `artifacts_*` 与已完成的 `resume_*.json`；导出成功后删除分段与断点 |
| 失败后状态未更新 | 未发现 | 失败/取消都写 `task.mark(STAGE_FAILED/CANCELLED)` 并落盘 |
| 断点恢复参数丢失 | **修复** | `VideoTaskState.matches()` 比对输入/输出/13 个关键参数；参数变了视为新任务（`test_resume_ignored_when_params_changed`） |
| 完成但输出不完整 | **修复** | 旧导出无校验；新增 `validate_output`（时长阈值 95%），不达标判失败 |
| 返工破坏已通过结果 | 未发现 | `assistant` 返工后重新质评；`quality_loop` 只在分数变好时采纳否则回退 |
| 音频保留逻辑 | 保留 | `audio.mux_audio` 失败回退无声并写说明；`task.audio_kept` 记录结果 |
| 返工次数/终止 | 保留 + 增强 | `assistant`: 同动作连续 2 次失败即停；`quality_loop`: `max_rounds/max_seconds/max_no_improve/max_failures` |

---

## 三、发现的问题

| 编号 | 级别 | 位置 | 问题 | 处理 |
| --- | --- | --- | --- | --- |
| PL-1 | P1 | `core/jobs.py::_run_video` | 导出任务无法续跑、无输出校验、取消丢弃全部进度 | v6.3.0 分段 + 断点 + 双重校验（`tools/tests/test_video_task.py` 9 项） |
| PL-2 | P2 | `core/jobs.py::_run_video` | seek 不精确会静默丢帧（`cap.set` 后直接读） | 新增 `_open_at()`：seek 偏差回退顺序读；分段校验按实际写入帧数 |
| PL-3 | P2 | `ai/assistant.py` | 分段状态只有 `segments/done_frames`，没有“镜头”粒度（起止/来源/要求/质量/返工次数） | 新增 `pipeline/shot_plan.py` 并同步到 `state["shots"]` / `state["shots_stats"]` |
| PL-4 | P2 | `ai/agent.py`（规则优化循环） | 缺预算/失败上限/结构化报告（详见 AI 审计） | 抽出 `pipeline/quality_loop.py` |
| PL-5 | P3 | `assistant._concat_segments` 与 `jobs._concat_segments` | 两处拼接实现相似 | 保留（上下文不同），记录技术债 |
| PL-6 | P3 | `pipeline/ledger.py` | `retries()` 依赖阶段名以 `retry_` 开头，属于隐式约定 | 保留，未改动调用方 |

---

## 四、v6.3.0 流水线新增能力

1. **`VideoTaskState`**：输入/参数/模型版本/阶段/分段（含每段状态、路径、帧数、重试次数、
   错误）/失败分段/续跑帧/输出/音轨/质量/返工/错误/阶段历史；原子写 JSON；
   `validate_segment` / `validate_output` 静态校验。
2. **`ShotPlan` / `Shot`**：镜头 ID、起止（帧与秒）、素材来源、目标要求、工具、状态
   （pending/running/done/failed/reworked/skipped）、质量、返工次数、尝试次数；可落盘。
3. **`quality_loop`**：见 AI 审计与 `docs/development/TESTING_STRATEGY.md`。
4. **返工与镜头同步**：`assistant._record_shot_rework()` 在微片返工与分片返工后更新镜头表。

---

## 五、验证

- `tools/tests/test_video_task.py`：状态模型 5 项 + 流水线 4 项（分段导出/续跑跳过已完成段/
  参数变化不复用断点/取消保留断点）。
- `tools/tests/test_shot_plan.py`：镜头表 6 项 + assistant 同步 1 项。
- 既有：`selftest_pipeline`、`selftest_resume`、`selftest_rework`、`selftest_micro`（需要模型，见 `reports/`）。
