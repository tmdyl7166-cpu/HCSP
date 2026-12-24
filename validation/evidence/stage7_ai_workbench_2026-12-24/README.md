# 阶段七 · AI 自动工作台完整验收报告

- 验收时间：2026-12-24
- 运行环境：Windows 本机 offscreen，Python 3.12.10，OpenCV 4.14.0，NumPy 2.5.5，ONNX Runtime CPU
- 验收方式：`.tmp/probe_stage7.py` 静态核查 + 本机离线闭环实测；台账 `stage7_report.json`
- 边界声明：工作台闭环用**假执行器**验证状态机与调度语义；真实权重、真人素材、云端密钥+外网相关项如实标 **NOT RUN**，不冒充通过。

## 一、验收结论

台账统计：**PASS 18 · WARN 3 · FAIL 0 · NOT RUN 6**。

| 分组 | 结论 | 证据要点 |
| --- | --- | --- |
| 引擎注册表与真实动作接线 | PASS | 8 个引擎全部在注册表可定位，`run` 可调用；检测/身份提取/换脸/修复/融合/背景/跟踪/质评齐全 |
| 规则规划：步骤因果顺序 | PASS | 检测 → 换脸 → 质评；视频多人插入跟踪；背景步骤落在换脸之后 |
| 规划口径：全部人脸 / 只换最大脸 | PASS | `swap_all=True` 时清掉 `only_largest`；显式“只换最大”才收窄 |
| 规划校验：未知工具丢弃、参数消毒 | PASS | 命令类工具被 `_validate` 丢弃；`path/cmd` 等路径/命令字段不进入步骤参数 |
| 工具白名单 | PASS | 非白名单工具拒绝；无来源照片拒绝质评；Agent 工具集与 `AGENT_TOOLS` 一致 |
| 闭环：合格成果交付复验 | PASS | 假执行器产出文件，`deliver()` 复验通过 |
| 闭环：首轮不达标自动返工 | PASS | verdict=retry → 返工计数 ≥1，返工后复验交付 |
| 闭环：返工耗尽不交付 | PASS | `max_reworks=0` 持续失败 → 镜头 `failed`，`deliver()` 抛错，不合格成果不交付 |
| 闭环：执行前取消不调用引擎 | PASS | 取消后置位，执行器调用记录为空 |
| 闭环：生成式阻塞不回退换脸 | PASS | 生成式服务不可用 → 镜头 `blocked`，传统换脸执行器零调用 |
| detect_faces 真实调用 | PASS | 合成随机图上真实执行引擎，返回 `count` 与检测结果结构 |
| 本地 llama.cpp 运行时 | WARN | 未安装 CPU 运行时（缺 `llama-server.exe`），`Models/llama` 为空 |
| 云端文字规划供应商 | WARN | 5 个供应商均未配置密钥，`llm_available=false` |
| 云端供应商登记（不联网） | PASS | YL1 vidu / YL2 gemini / YL3 gpt / YL4 alibaba / YL5 alibaba_cloud 配置项齐全，均无密钥 |

## 二、AI 分析与规划链路（代码 + 规则实测）

### 2.1 规划产物字段（可执行任务契约）

规则计划 `Plan` / `PlanStep` 落到可执行引擎上，每个镜头在工作台 `Workbench` 层具备：输入（参考照片、目标素材、镜头起止帧）、输出目录（`out_dir/shots`）、模型依赖（注册表引擎 + `model_key`）、质量要求（`threshold`、`quality.verdict`）、失败策略（失败/返工/阻塞/取消四类状态）。

实测：
- 步骤顺序受 `_ORDER` 约束：检测/身份/跟踪(0) → 换脸(10) → 融合/修复(20) → 背景(25) → 质评(30)；
- 背景诉求由关键词识别，`replace_background` 插在换脸/融合之后、质评之前；
- AI 规划产出经 `_validate`：不在白名单的引擎直接丢弃，未知参数经策略层消毒。

### 2.2 本地 / 云端 AI 分流

- 优先云端（`cloud_llm.chat_with_fallback` / `generate_json_with_fallback`），未配置/失败/返回非 JSON 时回退本地 llama.cpp；两条路径在同一规划入口收敛到同构 `Plan`。
- 本轮本机状态：本地运行时与权重未就绪；云端 5 个供应商均无密钥。**规则兜底规划路径已实测通过，AI 规划路径需在装好本地运行时或填入云端密钥后复测。**

## 三、工具真实动作核对（用户清单逐项）

| 用户清单工具 | 注册表引擎 | 本机核对 |
| --- | --- | --- |
| 图片检测 | `detect_faces` | PASS：合成图真实调用引擎，返回人脸计数与框结构 |
| 身份提取 | `embed_identity` | 已接线（`analyze_source` 调用）；真实身份相似度需人脸素材复测（NOT RUN） |
| 图片换脸 | `swap_faces` | 已接线；真实 InSwapper 产物 NOT RUN |
| 视频换脸 | `swap_faces`（视频路径）+ `track_faces` | 已接线；真实视频产物 NOT RUN |
| 人脸修复 | `restore_faces` | 已接线（GFPGAN，缺失降级 USM）；真实修复产物 NOT RUN |
| 画质评估 | `evaluate_quality` | 已接线；无来源照片时工具层拒绝 |
| 模型管理 | `core.model_manager` | 回归 `tests.model.test_model_manager_safety` / `test_model_service` 14 项通过（1 skipped） |
| 项目管理 | `Workbench.save/load_checked` | 回归 `test_workbench_flow` 项目保存/恢复/损坏/备份/并发写入 全过 |
| 文件管理 | 素材登记 + 变更重检 + 输出复验 | 回归覆盖素材校验、签名变更重检、输出文件存在性/完整性复验 |
| API 调用 | `core.image_ai` / `cloud_llm` | 配置登记与错误分类路径已核；真实请求 NOT RUN |

> 说明：工具执行结果以引擎返回的图像/计数/质评 dict 为准，不只检查返回 JSON；白名单外工具与路径/命令参数在策略层拦截。

## 四、自动返工闭环（状态机实测）

闭环路径：分析 → 计划 → 执行 → 结果 → 质评 → 是否达标 → 是则交付；否则分析问题 → 返工方案（降阈值、补修复、放宽容差）→ 再次执行 → 重新评估。

实测场景（假执行器）：
1. 首轮 `pass`：直接交付复验；
2. 首轮 `retry`：自动返工一次，返工后 `pass`，交付；
3. 持续失败：`max_reworks` 耗尽 → 镜头 `failed`，`deliver()` 拒绝交付；
4. 执行前取消：零引擎调用；
5. 生成式服务阻塞：镜头 `blocked`，**不**自动回退传统换脸。

既有回归另覆盖：镜头间取消、断点续跑不重复执行已完成镜头、素材变更使相关镜头回到待执行、任务重试计数、失败 job 错误记录。

## 五、回归测试记录

| 套件 | 结果 |
| --- | --- |
| `tests.integration.test_workbench_flow`（工作台闭环/项目/素材/多镜头/交付/取消/续跑/调度） | 31 项 OK |
| `tests.integration.test_ai_workbench` | OK |
| `tests.api.test_generative`（生成式图片/视频分离与阻塞） | OK |
| `tests.api.test_api_center`（API 中心探测/错误分类） | OK |
| `tests.model.test_model_manager_safety` / `test_model_service` | 14 项 OK（1 skipped） |

## 六、NOT RUN（需真实权重 / 真人素材 / 云端密钥+外网）

1. 导入人物/目标照片/视频后的真实身份、人数、画面内容与质量判断（需检测/特征模型权重与真人素材）。
2. 云端 LLM 生成规划、推荐模型与合成参数（需密钥+外网）。
3. 真实素材上的图片/视频换脸、修复、背景处理产物。
4. 云端：模型列表、真实图片/视频生成、超时、断网、错误响应、额度耗尽、密钥失效、代理异常、重试。
5. 本地模型接收图片/视频输入、输出结构化方案、CPU 长时运行内存压力下不崩溃（运行时/权重未就绪）。
6. 真实引擎产物上不合格成果的自动返工收敛（状态机已验，真实模型收敛需权重复测）。

## 七、残留与建议

1. **本地 AI 未就绪**：`Models/llama` 为空、缺 `llama-server.exe`；打包/首启应能按既有下载流程拉取运行时与 `qwen3-vl-2b`，就绪后补测图片/视频输入与结构化输出。
2. **云端未配置**：5 个供应商密钥均为空；填入密钥后按 `probe_levels` 五级（连接/Key/模型权限/文字推理/图片理解）逐级实测，再验真实图片/视频生成与断网、额度、重试分支。
3. **真实权重闭环**：检测/身份/换脸/修复链路在阶段 4、5 已用真实模型跑通图片与短视频；工作台自动返工在真实产物上的收敛效果留待模型权重齐备后复测。
