# tools/ 开发者工具

> 职责：不随安装包运行的开发期工具——质量门禁、自检、验收、模型管理、基准与实验。
> 判断标准：**只被人手动跑或 CI 跑，不被 `app/` 导入**。

## 1. 目录结构

| 位置 | 放什么 | 谁能跑 |
| --- | --- | --- |
| `quality_gates/` | CI 门禁：`verify_versions` `static_check` `verify_reports` `verify_bundled_assets` `gen_source_inventory`；画质基线采集 `qo_baseline` | CI + 本地 |
| `test_runner.py` | 统一测试入口（`--suite unit/pipeline/ai/regression`） | CI + 本地 |
| `selftest_*.py`（47 个，本层） | 单人可跑的功能自检；命名即范围（`selftest_vcam`、`selftest_identity`…） | 本地 |
| `verification/` | 版本/发布验收（`current/` 现行、`legacy/` 旧版本、`manual/` 人工） | 本地 |
| `diagnostics/` | 环境与依赖诊断（`environment/` `backend/` `hardware/` `models/` `performance/`） | 本地 |
| `model_management/` | 模型下载、哈希盖章、安装校验 | 本地 |
| `benchmarks/` | 启动/分阶段/实时/画质基准 | 本地 |
| `screenshots/` | 界面截图与布局冒烟 | 本地 |
| `licensing/` | 授权调试与数据写入（`debug_license` `write_license` `selftest_licensing`） | 本地 |
| `experiments/archive/` | 探针与实验产物；`root_cleanup_2026-12/` 存放 2026-12-24 从根目录归档的一次性脚本 | 只读 |

## 2. 已知约束（重要）

`selftest_*.py` 里有 **19 个用 `Path(__file__).resolve().parents[1]` 推断项目根**，所以它们必须留在 `tools/` 本层。
若要收进 `tools/selftest/`，必须先统一改为 `parents[2]` 或引入 `tools/_root.py` 常量，再整体移动——这是独立批次，不要顺手做。

## 3. 常用命令

```powershell
python -m tools.quality_gates.verify_versions
python -m tools.quality_gates.static_check
python -m tools.quality_gates.verify_reports
python -m tools.test_runner --suite unit
python tools/selftest_pipeline.py
```

## 4. 新增脚本的落位判断

1. 被 CI 调用 → `quality_gates/`；
2. 单个功能的一次性人工自检 → `tools/selftest_*.py`（本层，注意 `parents[1]` 约定）；
3. 版本/发布验收 → `verification/`；
4. 只是探针或实验 → `experiments/`，产物不要留在仓库。
