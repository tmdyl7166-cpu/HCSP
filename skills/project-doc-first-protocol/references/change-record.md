# 变更记录格式

## 存放

`docs/CHANGELOG-ops.md`（或项目既有位置）。只追加，不改历史条目；改错了追加一条修正记录，说明覆盖了哪条。

## 单条格式

```markdown
## OP-0007 2026-12-23 fix 修复导出脚本在空数据时的崩溃

- 目标：导出接口在无数据时返回空文件而不是抛异常
- 落位：`scripts/export.py`（修改），`tests/test_export.py`（新增）
- 改动：
  - `scripts/export.py` | 修改 | 空结果提前返回空文件
  - `tests/test_export.py` | 新增 | 覆盖空数据与正常数据
- 验证：`python -m pytest tests/test_export.py -q` | PASS | 2 passed
- 回滚：`git checkout -- scripts/export.py && rm tests/test_export.py`
- 文档同步：`README.md` 用法段补充空数据说明
- 状态：DONE
- 编号来源：上一条为 OP-0006
```

## 字段要求

| 字段 | 要求 |
| --- | --- |
| 编号 | `OP-` + 四位自增，全局唯一，不复用 |
| 日期与类型 | `YYYY-MM-DD`；类型取 `feat/fix/refactor/docs/build/deploy/chore` |
| 目标 | 一句话说清这次要达到什么，不写实现手段 |
| 落位 | 每个文件标注新增/修改/删除 |
| 验证 | 命令 + 结果 + 判读，不能只写“已测试” |
| 回滚 | 可复制执行的命令 |
| 文档同步 | 列出实际改动的文档与联动脚本，没有就写“无，原因” |
| 状态 | `DONE` 需验证证据；`BLOCKED` 需写明阻塞点；`PARTIAL` 需写明剩余项 |

## 反模式

- 一条记录里塞多个不相关改动。
- 状态写 `DONE`，验证栏是“手动确认可用”。
- 改完记录又去改历史条目，导致同一编号两种说法。
