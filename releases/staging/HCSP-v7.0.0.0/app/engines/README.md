# app/engines/ 统一工具注册与调用中心

> 职责：把"能力"注册成可被规划层调用的工具，统一参数校验、能力检查与结果标准化。这是《逻辑设计说明书》§五的代码载体。

## 1. 结构（6 个模块）

| 文件 | 作用 |
| --- | --- |
| `registry.py` | 工具注册表：注册、查找、能力声明（`EngineSpec`） |
| `base.py` | 引擎基类与统一返回结构（成功/失败/降级、产物路径、指标） |
| `external.py` | 外部引擎（子进程/第三方工具）适配 |
| `adapters/` | 对内适配器，把 core 能力包装成统一工具接口 |
| `builtin/` | 内置工具的具体实现入口 |
| `__init__.py` | 注册入口（导入即注册） |

## 2. 新增一个工具的最小步骤

1. 在 `builtin/` 或 `adapters/` 实现执行函数，返回统一结果结构；
2. 在 `registry.py` 注册并补 `EngineSpec`（能力标签、输入输出、资源需求、降级策略）；
3. 在 `docs/TOOL_REGISTRY.md` 补一行说明；
4. 跑 `python -m tools.quality_gates.static_check` 与 `python -m tools.test_runner --suite unit`；
5. 若涉及新依赖，更新 `requirements.txt` 与 `packaging/*.spec` 的 hiddenimports。

## 3. 禁止事项

- 禁止在 `ui/` 或 `application/` 里绕过注册表直接调引擎实现；
- 禁止返回"看起来成功"的结果：失败必须带原因码，降级必须显式标记。

## 4. 相关文档

- 工具注册表说明：`docs/TOOL_REGISTRY.md`
- 执行流程与完成条件：`docs/EXECUTION_FLOW.md`
