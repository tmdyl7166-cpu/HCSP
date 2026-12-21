# 最终审计报告（FINAL_AUDIT_REPORT）

**基准**：v6.2.5（本地工作区）→ **交付目标**：v6.3.0
**日期**：2026-12-21
**说明**：所有结论均来自实际读取源码与在本环境运行的测试；未做真实硬件/外部 API 验证的部分单列。

---

## 一、审计规模

| 项目 | 数量 |
| --- | --- |
| 仓库 Python 文件（`app/ tools/ installer/ packaging/`） | **206** |
| 代码行合计 | **56,663 行**（见 `docs/audit/SOURCE_INVENTORY.md`） |
| 逐个读取/审计的源码文件 | **业务源码全部**（`app/` 90 个、`installer/` 2 个、`packaging/` 1 个）+ 关键测试脚本（`tools/` 中 30+ 个）+ 全部测试/工具清单（其余按自动清单核对） |
| 审计文档 | 9 份（本目录） |
| 开发文档 | 5 份（`docs/development/`） |
| 新增模块 | 8 个（含 7 个单元测试文件） |
| 修改文件 | 14 个（含版本文件、文档） |
| 删除死代码 | 1 处（`installer/uninstaller.py`） |

## 二、问题统计

| 级别 | 总数 | 已修复 | 记录/未改 |
| --- | ---: | ---: | ---: |
| P0（核心不可用 / 数据损坏 / 安全漏洞） | **0** | 0 | 0 |
| P1（核心功能缺陷） | **2** | 2 | 0 |
| P2（功能不完整 / 架构风险） | **14** | 12 | 2 |
| P3（体验 / 文档 / 技术债） | **17** | 2 | 15 |
| 合计 | **33** | 16 | 17 |

> P0 为 0 的原因：本次审计未发现“核心功能无法使用 / 数据损坏 / 可利用的安全漏洞”级别的问题；
> 存在的高风险点（过期身份复用、导出无校验）按 P1 记录并修复。

### P1（已修复）

| 编号 | 位置 | 问题 | 修复 | 验证 |
| --- | --- | --- | --- | --- |
| P1-1 | `app/core/realtime.py`（原逻辑依赖 `TrackedDetector.state`） | 人脸丢失后重新出现时，几何关联命中即复用旧轨迹的 box/landmark，**过期身份与过期关键点**会导致遮挡解除/镜头移动后无法正确恢复 | 新增 `app/core/tracking.py` 状态机：**先身份再确认（外观相似度，缺失退化 IoU）**，确认通过才用当前观测覆盖旧状态，否则另起新轨迹；恢复后清平滑器 + 收敛平滑 | `tools/tests/test_tracking_fsm.py` 13/13 |
| P1-2 | `app/core/jobs.py::_run_video` | 导出任务无断点续跑、无输出校验、取消丢弃全部进度；`cap.set` seek 不精确会静默丢帧 | 分段编码 + 每段校验 + 断点 + 成片校验 + `_open_at()` 精确 seek；取消保留断点、不留半成品 | `tools/tests/test_video_task.py` 9/9 |

### P2

| 编号 | 位置 | 问题 | 处理 |
| --- | --- | --- | --- |
| P2-1 | `realtime.LiveSwapper` | 低置信度帧直接进入换脸，抖动框造成闪烁 | 状态机置信度 EMA + 低置信度闸门（`low_confidence_skipped`）；✅ |
| P2-2 | `ai/agent.optimize_image` | 规则优化循环无耗时预算 / 连续失败上限 / 结构化过程记录 | 抽出 `pipeline/quality_loop.py`；✅ |
| P2-3 | `app/ai/` | 缺生成式能力抽象，容易被误当成换脸能力 | 新增 `ai/generative.py`（能力枚举/服务/状态/明确不可用）；✅ |
| P2-4 | `core/` 模型管理 | 入口分散；缺少统一卸载入口与安全边界 | 新增 `core/model_service.py`（统一注册表 + 动作 + 备份/路径守卫）；✅ |
| P2-5 | `core/job_scheduler.py` / `task_state.py` | 任务状态 5 处各自维护；队列无优先级/暂停/恢复 | 新增 `core/task_status.py`；调度器支持优先级/暂停/恢复/调整优先级；✅ |
| P2-6 | `core/jobs.py` | 分段 seek 不精确丢帧 | `_open_at()` + 按实际写入帧数校验；✅ |
| P2-7 | `ai/assistant.py` | 只有分段状态，无镜头级追踪（起止/要求/工具/质量/返工次数） | 新增 `pipeline/shot_plan.py` 并同步 `state["shots"]`；✅ |
| P2-8 | `core/temporal_smoothing.py` | `alpha=0`（关闭平滑）被运动自适应抬到 0.15，并非直通 | 目标值改为 `min(a, 0.15)`；✅（`selftest_temporal` 由 FAIL 转 PASS） |
| P2-9 | `core/models.py::is_installed` | 只按文件体积 ≥92% 判断，等大坏文件会被视为已安装 | **未改**（性能取舍；加载时 `verify_file` 做 SHA256，`model_service.verify` 提供显式强校验） |
| P2-10 | `installer/uninstaller.py` | 重复定义 `_remove_vcam_registration`，旧版会**无条件删除 CLSID**（被安全版覆盖而从未生效的死代码） | 删除死代码；✅（静态检查重复定义） |
| P2-11 | 无统一测试入口 | 测试靠手工逐个运行 | 新增 `tools/test_runner.py`；✅ |
| P2-12 | 无静态检查 | 重复定义/坏导入只能运行期暴露 | 新增 `tools/static_check.py`；✅ |
| P2-13 | 无 CI | 回归靠人工 | 新增 `.github/workflows/ci.yml`；✅ |
| P2-14 | `engines/base.py::describe` | 每次刷新都重复调用 `available()`/`model_block_reason()` | **未改**（仅 stat 文件，可接受） |

### P3（记录，未改）

`assistant.py/pages_extra.py/ai_page.py/main_window.py/engines/registry.py` 单文件过大；
UI 未暴露暂停/恢复/优先级；新配置项无界面控件；`planner` 规则覆盖有限；`llama_cpp_client` 可选依赖；
外部插件无签名校验；两处 `_concat_segments` 相似实现；`ledger.retries()` 隐式命名约定；
`except: pass` 较多（19 处警告）；vendor DLL 位于用户可写目录（已有哈希校验）；
报告保留本机输出路径（设计）；`gpu/realtime/resources` 硬编码系统路径；
`selftest_report` 在 `run_video` 失败时取 `res['resume']` 会抛 KeyError；
`tools/verification/legacy/*` 与 v5.x 脚本已不适用当前版本；`_verify_v601` 5 项断言漂移（已修订，✅）；
`selftest_v625` 把版本号写死为 6.2.5（升级后 3 项断言失败，已改为以 `APP_VERSION` 为单一来源校验，✅ 40/40）。

---

## 三、自动化测试结果（本环境）

- 统一入口：`python -m tools.test_runner --suite all`
- 结果文件：`reports/test_results.json`、`reports/test_summary.md`
- 静态检查：`python -m tools.static_check` → **0 error**，19 warn（`reports/static_check.md`）
- 版本门禁：`python -m tools.verify_versions` → 一致（6.3.0 / 6.3.0.0 / v6.3.0）

**逐项结果见 `reports/test_summary.md`（由运行器生成，包含通过/失败/错误/未执行四类与原因）。**

最终一次 `--suite all` 汇总（61 个测试项）：

| 结果 | 数量 | 说明 |
| --- | ---: | --- |
| 通过 | **33** | 用例合计 811 |
| 失败 | **0** | — |
| 错误 | **0** | — |
| 未执行 | **28** | 全部为外部环境前提：可用内存 < 2500 MB（真实模型推理）、未注册虚拟摄像头、无摄像头、需要外部网络/API |

> 说明：本机 8 GB 内存、运行期可用内存常在 400–1900 MB，产品自身在 <900 MB 时会拒绝换脸，
> 因此真实模型推理类测试在最终这一轮被运行器记为“未执行（内存不足）”。
> 这些测试在审计过程中**曾于内存充足（约 2.7 GB）时实际执行并通过**（见下表），
> 以及 `selftest_v61`/`selftest_v621`/`verify_ai_workbench`/`selftest_realtime_tracking`
> 在最终这一轮也实际通过。

本次审计过程中，以下测试已被实际执行并确认：

| 测试 | 结果 |
| --- | --- |
| `tools/tests/test_tracking_fsm.py` | 13/13 通过 |
| `tools/tests/test_video_task.py` | 9/9 通过 |
| `tools/tests/test_quality_loop.py` | 9/9 通过 |
| `tools/tests/test_model_service.py` | 9/9 通过 |
| `tools/tests/test_generative.py` | 6/6 通过 |
| `tools/tests/test_shot_plan.py` | 7/7 通过 |
| `tools/tests/test_task_manager.py` | 9/9 通过 |
| `tools/verification/_verify_v601.py` | **29/29**（修订 5 项断言后） |
| `tools/selftest_policy.py` | 14/14 |
| `tools/selftest_ai.py`（真实模型） | 退出码 0（质量结论 pass，相似度 0.865） |
| `tools/selftest_quality.py`（真实模型） | 5/5（耗时约 143 s） |
| `tools/selftest_audio.py`（真实素材+模型） | 14/14（耗时约 227 s） |
| `tools/selftest_temporal.py` | 7/7（修复 `alpha=0` 后） |
| `tools/selftest_opt.py` | 28/28 |
| `tools/selftest_identity.py` / `occlusion_gate` / `degradation` / `model_hotswap` / `session_lifecycle` / `performance_monitor` | 全部通过（用例数见 `reports/test_summary.md`） |
| `tools/selftest_report.py` | **失败（环境原因）**：本机 8 GB 内存、可用内存约 784 MB，产品自身的内存门禁（<900 MB 拒绝换脸）拦下了换脸任务，导致报告为“失败报告”；非代码缺陷。已有 `memory` 前置条件（≥2500 MB 才执行），低内存环境记为未执行 |

## 四、需要真实环境验证的内容（外部环境待办）

1. 真实摄像头采集、虚拟摄像头驱动注册与接收端画面（`selftest_vcam*`、`selftest_realtime*`）。
2. GPU / CUDA / TensorRT 路径与显存准入（`selftest_ort_perf`、`selftest_vram`、`selftest_perf_p0`）。
3. 外部生成 API（Vidu / Gemini / GPT / Alibaba MaaS）真实调用与计费（`selftest_api_activation`）。
4. Windows 实机安装/卸载、安装器界面、打包产物校验（`_verify_w3_release`、`_probe_installer_ui`）。
5. **v6.3.0 未重新构建安装包**：`dist/` 中的 exe 仍是 v6.2.5 构建；需按 `docs/打包与发布.md` 重建。

## 五、v6.3.0 交付判定

| 验收项 | 状态 |
| --- | --- |
| 核心代码结构清晰（新增能力集中在 `pipeline/` 与 `core/tracking.py`、`core/model_service.py`） | ✅ |
| 模块接口统一（模型/任务状态/质量闭环/生成式能力均有唯一入口） | ✅ |
| AI 规划与工具调用链完整（策略白名单 + 可执行性校验 + 审计留痕，未改动既有安全边界） | ✅ |
| 实时处理状态管理可靠（7 状态机 + 身份再确认 + 超时 + 资源释放，13 项单测） | ✅ |
| 视频处理流程可恢复（分段 + 断点 + 校验 + 取消保留，9 项单测） | ✅ |
| 模型管理集中统一（`model_service` 统一视图与动作） | ✅ |
| 质量评价与自动优化形成闭环（预算 + 无改善终止 + 报告） | ✅ |
| 任务管理机制统一（状态常量 + 优先级 + 暂停/恢复） | ✅ |
| 测试体系可自动执行（`test_runner` 6 套件 + `static_check` + CI） | ✅ |
| 版本与文档一致（6.3.0 / 6.3.0.0 / v6.3.0，门禁校验通过） | ✅ |
| 安装包构建与实机验证 | ⏳ 待外部环境 |

**结论**：**达到 v6.3.0 源码交付标准**；安装包重建、真实设备/外部 API 验证属于外部环境待办，
已在 `README.md`、`发布说明.md`、`docs/development/KNOWN_LIMITATIONS.md` 中明确标注。
