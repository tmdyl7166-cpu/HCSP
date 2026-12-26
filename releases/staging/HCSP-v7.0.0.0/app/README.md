# app/ 源码总览

> 职责：HCSP 的运行时源码。安装包里跑的就是这里的代码，**不放自检脚本、验收脚本和一次性探针**。

## 1. 放什么

| 子包 | 职责 | 规模 |
| --- | --- | --- |
| `ui/` | PySide6 界面层，只收集操作与展示结果，不直接跑模型 | 20 个模块 |
| `application/` | 业务服务层，封装 core/engines 能力，管理服务生命周期 | 8 个模块 |
| `ai/` | AI 规划、策略校验、工具调用建议、工作台执行 | 13 个模块 |
| `core/` | 引擎与基础设施：人脸/媒体/模型/质量/数据/安全/监控 | 65 个模块 |
| `engines/` | 统一工具注册中心与外部引擎适配 | 6 个模块 |
| `pipeline/` | 任务流水线：账本、镜头计划、质量闭环、视频任务 | 5 个模块 |
| `resources/` | 图标、证书、内置说明书等随包资源 | — |
| `main.py` | 程序入口（`python -m app.main`） | — |

## 2. 不放什么

- 任何 `selftest_*`、`_verify_*`、`_probe_*` 脚本 → 进 `tools/`。
- pytest 用例 → 进 `tests/`。
- 模型文件 → `Models/`；第三方二进制 → `vendor/`。
- 运行期产物（日志、缓存、输出）→ `Logs/`、`Cache/`、`Outputs/`。

## 3. 层级约束（来自《逻辑设计说明书》§一）

- L1 `ui/` 不得直接调用 L5–L9 的引擎实现，必须经 `application/` 服务；
- L3 `ai/` 只产出计划与工具调用建议，**不得判定任务成功**；
- 所有能力必须经 `engines/registry.py` 注册，禁止在 UI 里新开旁路调用。

## 4. 验证方式

```powershell
python -m tools.quality_gates.static_check
python -m tools.test_runner --suite unit
```

## 5. 相关文档

- 架构与分层权威定义：根《逻辑设计说明书.md》
- 接口与数据结构：`docs/api/前后端接口文档.md`
- 已知限制：`docs/development/KNOWN_LIMITATIONS.md`
