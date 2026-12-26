# app/pipeline/ 任务流水线

> 职责：把一次任务从"拆解 → 执行 → 质检 → 返工 → 出片"串成可中断、可续跑、可追溯的流水线。

## 1. 结构（5 个模块）

| 文件 | 作用 |
| --- | --- |
| `shot_plan.py` | 镜头/片段切分与处理计划 |
| `video_task.py` | 视频任务主体：分片、逐帧、封装、续跑 |
| `quality_loop.py` | 质量闭环：检查 → 定位问题片 → 定向返工 |
| `ledger.py` | 账本：记录每片处理结果与证据，供续跑与审计 |
| `__init__.py` | 导出 |

## 2. 与其他层的关系

- 上游：`application/*_service` 发起任务，`core/job_scheduler.py` 串行调度；
- 下游：`core/media`、`core/video_write`、`core/quality_assessment`；
- 状态：统一使用 `docs/EXECUTION_FLOW.md` §二 的 18 个状态，不得自定义新状态。

## 3. 关键约束

- 任务"跑完"≠"交付成功"：必须满足 `docs/EXECUTION_FLOW.md` §三 的 10 条完成条件才能置为 `succeeded`；
- 续跑依赖 `ledger` 的落盘记录，崩溃恢复测试见 `tests/integration/test_persistence_safety.py`。

## 4. 验证

```powershell
python -m tools.test_runner --suite pipeline
python tools/selftest_pipeline.py
```

## 5. 相关文档

- 执行逻辑权威定义：根《逻辑设计说明书.md》§六
- 质量门槛：`docs/ACCEPTANCE.md`
