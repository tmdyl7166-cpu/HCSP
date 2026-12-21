# 测试策略（v6.3.1）

## 一、测试金字塔（当前仓库的真实结构）

| 层 | 工具 | 运行方式 | 典型耗时 |
| --- | --- | --- | --- |
| 单元测试（纯逻辑/模拟） | `tools/tests/*.py`（unittest，v6.3.1 共 11 个文件、约 130 用例） | `python -m tools.test_runner --suite unit` | 单文件 1–10s |
| 逻辑自测（脚本） | `tools/selftest_*.py` | 同上（作为 unit/pipeline/ai 套件成员） | 1–140s |
| 流水线/集成 | `selftest_pipeline/resume/rework/micro/video_ai`、`selftest_serial_queue` | `--suite pipeline` | 视模型而定 |
| UI 集成（离屏 Qt） | `smoke_test`、`selftest_ui_new`、`selftest_layout_fit`、`selftest_no_scroll`、`_verify_v601`、`test_task_ui` | `--suite integration` | 20–120s |
| 回归（历史验收） | `selftest_v61/v621/v623/v625`、`_verify_ai_workbench` | `--suite regression` | 数十秒起 |
| 静态检查 | `tools/static_check.py` | 单独执行 | < 3s |
| 报告一致性门禁 | `tools/verify_reports.py` | `python -m tools.verify_reports [--strict-tests]` | < 1s |

## 二、统一入口

```bash
python -m tools.test_runner --suite all
python -m tools.test_runner --suite unit
python -m tools.test_runner --suite integration
python -m tools.test_runner --suite pipeline
python -m tools.test_runner --suite ai
python -m tools.test_runner --suite regression
python -m tools.test_runner --only test_tracking_fsm --only verify_v601
python -m tools.test_runner --list
python -m tools.test_runner --timeout 120      # 调试时覆盖超时
python -m tools.test_runner --suite all --tier 1   # 只跑轻量（T1）用例
python -m tools.static_check
python -m tools.verify_reports                 # 报告事实与审计报告一致性（静态事实）
python -m tools.verify_reports --strict-tests  # 交付前：同时校验测试数量
```

### 分级与超时（v6.3.1）

- `Entry.tier`：**T1** 轻量逻辑（模拟/临时文件/离屏 Qt），**T2** 重型（依赖
  `models`/`gpu` 或清单超时 ≥ 420s 的自动归入 T2）；
- 超时策略：T2 用例超时后按 `max(timeout, 60) × 2` 再跑一次（可重复执行），
  仍超时记为 `not_run`、`timed_out=True`，并在报告总结单独统计“其中超时 N”；
- 每条登记用例可填写 `objective / inputs / expected`，报告自动生成“测试项登记表”，
  逐项列出**测试名称 / 目标 / 输入 / 执行路径（清单 target）/ 预期 / 是否执行 / 实际结果**。

## 三、结果分类与“不造假”规则

| 状态 | 含义 | 产生条件 |
| --- | --- | --- |
| `passed` | 通过 | 子进程返回 0 |
| `failed` | 失败 | 非 0 返回码且不属于环境前提问题 |
| `error` | 错误 | 单元测试只有 errors；脚本返回 2/3 且输出含“缺少/缺失/未安装/不可用” |
| `not_run` | 未执行 | **仅当** `requires` 中声明的客观前提不满足 |

`requires` 支持的客观前提：
- `models`：`Models/` 下 yunet / inswapper / inswapper_emap / arcface 齐全；
- `demo`：`Cache/demo` 三件套存在（缺失时用 `tools.make_demo.ensure_demo_assets()` 本地生成）；
- `memory`：可用内存 ≥ 2500 MB（真实推理需要；产品自身在 <900 MB 时会拒绝换脸，Windows 可用内存会波动）；
- `vcam`：内置虚拟摄像头 DLL 存在且哈希校验通过；
- `camera`：需要 `HCSP_TEST_CAMERA=1` 且设备可打开；
- `gpu`：`core.gpu.snapshot()` 报告可用；
- `network`：需要 `HCSP_TEST_NETWORK=1`（默认**不**访问外部网络）。

> 失败测试不会被改成跳过；只有“缺模型/缺设备/缺网络/内存不足”这类**外部条件**才记 `not_run`，
> 并写明中文原因，报告里单列“未执行项（需要外部环境验证）”。

## 四、测试隔离

- 每个测试项独立子进程（避免 onnxruntime / Qt 全局状态互相影响）；
- 统一环境：`QT_QPA_PLATFORM=offscreen`、移除 `HCSP_HOME`、`PYTHONUTF8=1`；
- 测试写入的临时文件都在 `Cache/` 或系统临时目录，不污染 `Models/`、`Outputs/`、`Settings/`；
- `test_model_service` 只做 `dry_run` 卸载，不真实删除任何模型文件。

## 五、新增测试的放置规则

| 新功能 | 测试位置 |
| --- | --- |
| `app/core/*` 纯逻辑 | `tools/tests/test_<模块>.py`（unittest） |
| `app/pipeline/*` | `tools/tests/test_<模块>.py` + 需要真实素材的放 `tools/selftest_*.py` |
| `app/ai/*` | `tools/tests/test_<模块>.py`（用注入的假 evaluate/apply） |
| UI 布局/交互 | `tools/selftest_ui_*.py` 或 `tools/verification/_verify_*.py` |
| 新增测试登记 | `tools/test_runner.py::ENTRIES` |

## 六、CI（`.github/workflows/ci.yml`）

1. 安装 `requirements.txt`（不含 onnx 训练依赖之外的额外包）；
2. `python -m tools.verify_versions`（版本一致性：APP_VERSION / 三个 `version_*.txt` / 功能说明书 / README / 发布说明）；
3. `python -m tools.static_check`；
4. `python -m tools.verify_reports`（静态检查事实与审计报告自动比对）；
5. `python -m tools.test_runner --suite unit` / `--suite pipeline` / `--suite ai` / `--suite regression`（无模型环境下相关项自动记 `not_run`）；
6. 归档 `reports/` 为构建产物。

> 说明：`resources.available_mb()` 在 Windows 走 `GlobalMemoryStatusEx`，在 Linux 读取
> `/proc/meminfo` 的 `MemAvailable`，因此 Linux 环境也能执行内存前置条件判断；
> 其它平台返回 0（视为未知，不拦截）。

## 七、覆盖率说明

仓库未安装 `coverage`/`pytest-cov`（按“不盲目增加依赖”约束），
`reports/coverage_summary.md` 记录的是**用例数、模块覆盖清单与静态检查覆盖文件数**，
不声称行覆盖率百分比。
