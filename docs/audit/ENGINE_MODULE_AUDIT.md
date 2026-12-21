# 引擎模块审计（ENGINE_MODULE_AUDIT）

**范围**：`app/engines/{base,registry,external}.py`

---

## 一、统一接口（`base.py`）

- `EngineSpec`：`id / name / capability / source / license_note / desc / inputs / outputs /
  cost / version / fallback / model_key / hot_swap`。
- `Engine`：`available() -> (bool, 中文原因)`、`run(**kwargs) -> dict`、
  `describe() -> dict`（含许可、模型版本/SHA256、`available`、`reason`、`blocked`）。
- `FuncEngine`：用函数 + 探测函数包装成插件，统一捕获异常并转成 `EngineError(engine_id, msg)`。
- `blocked_reason()`：模型被许可策略禁用时统一返因，`available()` 会先看它。

**结论**：接口是统一且足够表达能力的；没有“每个引擎一套接口”的问题。
`describe()` 同时承担“给 AI 调度中心看的能力清单”和“给设置页看的健康卡”，
是合理的收敛点。

## 二、内置引擎（8 个）

| id | capability | 实现要点 | 依赖模型 |
| --- | --- | --- | --- |
| `detect_faces` | detect | `SwapEngine.detect`（YuNet） | `yunet` |
| `embed_identity` | embed | ArcFace 特征；`box` 可指定人脸 | `arcface` |
| `swap_faces` | swap | 对齐 + inswapper + 颜色/羽化 | `inswapper` + `arcface` |
| `restore_faces` | restore | GFPGAN/CodeFormer；缺失时可用 USM 降级 | `gfpgan` |
| `blend_fusion` | blend | 颜色/光照匹配 + 羽化融合 | 无 |
| `replace_background` | background | GrabCut 人像分割 + 背景合成（blur/color/gradient） | 无 |
| `track_faces` | track | IoU/中心距关联 | 无 |
| `evaluate_quality` | evaluate | ArcFace 相似度 + 清晰度 + 边缘/遮挡指标 | `arcface` |

- `registry.evaluate_sequence(frames, source_path, ...)`：逐帧质评并返回最差位置，
  来源照片只准备一次（`selftest_opt` 有断言）。
- `registry.register_external_plugins(path)`：从插件目录动态注册外部插件（异常不影响内置）。

## 三、异常与降级路径

| 场景 | 行为 | 结论 |
| --- | --- | --- |
| 模型缺失 | `available()` 返回 `False` + 中文原因；`run()` 抛 `EngineError` | 正确，不伪造成功 |
| 模型许可被禁 | `blocked_reason()` 非空 → `available()` 直接不可用 | 正确 |
| 模型热更换失败 | `model_manager.swap_model` 预加载失败即回滚，旧会话保留 | 正确 |
| 推理异常 | `model_manager.run` 有 fallback 时回滚并重试一次 | 正确 |
| 解析/修复模块缺失 | `assistant`/`swap` 各自有 fallback（椭圆羽化 / USM） | 正确 |

## 四、发现的问题

| 编号 | 级别 | 位置 | 问题 | 处理 |
| --- | --- | --- | --- | --- |
| E-1 | P3 | `engines/registry.py`（869 行） | 插件注册与 8 个引擎的实现函数放在同一个文件，修改任一引擎都要动大文件 | 记录技术债；不在本版拆分（拆分需同步 `registry.get` 的导入与测试） |
| E-2 | P3 | `engines/external.py` | 外部插件只做目录扫描，没有签名/许可校验 | 记录；外部插件默认关闭（需要显式传目录） |
| E-3 | P2 | `engines/base.py::describe()` | 每次 `describe()` 都会调用 `available()` 与 `model_block_reason()`，在列表刷新时对每个引擎重复探测模型文件 | 可接受（仅 stat 文件，不加载模型）；未改 |

## 五、对 v6.3.0 新模块的支撑关系

- `pipeline/quality_loop.py` 不直接依赖引擎，只通过 `ai/toolcall.execute_tool` 进入 registry，
  保持“AI/流水线不能绕过策略层”的既有边界。
- `core/tracking.py` 不依赖引擎：检测函数由 `LiveSwapper` 注入（`self.engine.detect`），
  因此纯逻辑可单测。
- `ai/generative.py` 明确**不注册**到 `engines/registry.py`：生成式服务与传统插件是两套能力，
  避免在能力清单里被混为一谈（`test_generative` 有断言）。

## 六、验证

- `tools/selftest_policy.py` 14 项（含未知插件/不可用插件必须被拦截）。
- `tools/selftest_ai.py` 打印插件清单并跑一次真实图片全链路（需要模型，见 `reports/`）。
- `tools/tests/test_generative.py::test_capability_list_excludes_traditional_swap`
  确认 `swap_faces` 在引擎注册表、而不在生成式能力列表。
