# validation/ 验收证据

> 职责：存放"能证明功能真的跑通了"的证据，而不是主观描述。**证据只增不改**，历史留痕。

## 1. 结构

| 位置 | 内容 |
| --- | --- |
| `evidence/Phase_A_基线证据矩阵.md` | 基线阶段：能力—证据—结论对照 |
| `evidence/p0_ui_closure_2026-12-22/` | P0 界面闭环证据（含 `outputs/final_result.jpg` 实拍结果与 `README.md` 说明） |
| `compile_check.py` | 编译期检查脚本（导入与语法层面） |

按日期建目录，格式 `evidence/<阶段或主题>_<YYYY-MM-DD>/`，目录内必须有 `README.md` 说明：做了什么、怎么跑、看到什么、结论是什么。

## 2. 证据的最低要求

1. **可复现**：写明命令与输入文件；
2. **可核对**：图片/日志/JSON 原件在目录里，不用外链；
3. **有结论**：PASS / FAIL / BLOCKED，FAIL 要写原因与是否阻塞发布。

不符合这三条的内容不进 `validation/`。

## 3. 与其他目录的分界

| 内容 | 归属 |
| --- | --- |
| 验收证据、截图、哈希记录 | `validation/evidence/` |
| 自动生成的检查报告 | `reports/`（不入版本库） |
| 发布产物 | `releases/` |
| 人工验收步骤说明 | `docs/testing/手动验证清单.md` |

## 4. 相关文档

- 验收判据：根《最终落地声明.md》
- 测试计划：`docs/TEST_PLAN.md`
