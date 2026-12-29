# tests/ 自动化测试

> 职责：pytest 可收集的自动化测试。**手动验收步骤不进这里**（见 `docs/testing/手动验证清单.md`）。

## 1. 结构（45 个 .py）

| 目录 | 覆盖范围 |
| --- | --- |
| `unit/` | 纯逻辑单测：质量闭环、跟踪状态机、安全、F1 外层融合与实心接缝/姿态保护、F2 GFPGAN 强度自适应与防二次恢复、F3 光照高光/侧脸保护、F4 人脸/背景清晰度与不可用指标、F5 错误码/重试/trace 与 AAC 零丢帧合并 |
| `integration/` | 跨层集成：AI 工作台、备份恢复、持久化安全、实时换脸、工作台流程 |
| `gui/` | 界面行为（offscreen Qt）：任务 UI、工作台 UI |
| `api/` | 云 API 与生成式调用：API 中心、生成式、图片 AI |
| `media/` | 媒体链路：摄像头生命周期、视频任务、虚拟摄像头 |
| `model/` | 模型生命周期：llama.cpp 下载与状态、模型安装、模型服务 |
| `acceptance/` | 安装器安全等验收型用例 |

## 2. 运行方式

```powershell
python -m tools.test_runner --suite unit
python -m tools.test_runner --suite pipeline
python -m tools.test_runner --suite ai
python -m tools.test_runner --suite regression
```

环境要求：`QT_QPA_PLATFORM=offscreen`（GUI 用例无头运行）；Windows + Python 3.12。

## 3. 新增用例的约定

- 需要真实模型才能跑的用例，必须能被跳过（`pytest.mark.skipif`），不得让 CI 因缺模型失败；
- 不得把"未执行"写成通过：跳过要给出原因；
- 夹具放各目录内的 `conftest.py`，不放到仓库根。

## 4. 与 tools/ 的分界

| 想做的事 | 放哪 |
| --- | --- |
| 可重复、可断言、进 CI | `tests/` |
| 一次性人工看结果的自检 | `tools/selftest_*.py` |
| 版本/发布验收流程 | `tools/verification/` |

## 5. 相关文档

- 测试策略：`docs/development/TESTING_STRATEGY.md`
- 测试计划与结果分类：`docs/TEST_PLAN.md`
