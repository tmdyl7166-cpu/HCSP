# 测试模块审计（TEST_MODULE_AUDIT）

> **v6.3.1 更新**：本文件主体为 v6.3.0 基线审计。v6.3.1 新增
> `test_realtime_liveswapper / test_task_ui / test_ai_workbench / test_security`，
> 扩充 `test_tracking_fsm / test_video_task / test_shot_plan / test_task_manager`，
> 总测试项 61 → 65；测试运行器新增分级（T1/T2）、超时重试、超时独立统计与测试项登记；
> 新增报告一致性门禁 `tools/verify_reports.py`；结果与说明见 `reports/test_summary.md`、
> `docs/development/TESTING_STRATEGY.md` 与 `FINAL_AUDIT_REPORT.md` §8。

**范围**：`tools/`（约 100 个脚本）+ `tools/tests/`（v6.3.0 新增）+ `tools/verification/`

---

## 一、现有测试分类（按真实内容判断，不看文件名）

| 分类 | 位置 | 特征 |
| --- | --- | --- |
| 单元测试（v6.3.0 新增） | `tools/tests/test_*.py`（7 个文件，62 个用例） | `unittest`，纯逻辑/模拟/临时文件，不依赖模型与显示器 |
| 逻辑自测（脚本） | `tools/selftest_{policy,scene_change,ai_presets,report,diagnose,hardware,quality,identity,temporal,occlusion_gate,opt,backend,ai,audio,performance_monitor,model_hotswap,degradation,session_lifecycle}.py` | 自带 `PASS/FAIL` 输出，返回码 0/非 0 |
| 流水线自测 | `selftest_{pipeline,resume,rework,micro,cancel,queue,serial_queue,video_ai}.py` | 部分需要真实模型/演示素材 |
| 回归验收 | `tools/verification/_verify_v601.py`（29 项）、`selftest_v61/v621/v623/v625`、`_verify_ai_workbench.py` | 历史版本验收，部分断言已与现行 UI 漂移 |
| 性能/基准 | `bench_*.py`、`selftest_{ort_perf,perf_p0,vram}.py`、`perf_baseline.py` | 输出到 `Cache/perf_baseline` / `docs/performance` |
| 真实环境脚本 | `selftest_{vcam,vcam_app,realtime,realtime_tracking,chrome_vcam,api_activation}.py` | 需要虚拟摄像头驱动 / 摄像头 / 网络 |
| 工具脚本 | `make_demo.py`、`make_test_assets.py`、`make_icon.py`、`fetch_models.py`、`install_*_model.py`、`stamp_*_hash.py`、`verify_bundled_assets.py` | 资源准备与校验 |
| 历史/临时 | `verification/legacy/*`、`verification/_verify_v501*.py`、`_bench_infer_tmp.py`、`_smoke_layout.py` | 保留作历史证据，不纳入当前回归 |

**结论**：不是所有 `tools/*.py` 都是测试；上表按实际内容区分了业务测试、工具脚本与历史脚本。

---

## 二、`_verify_v601` 的 29 项与 5 项断言漂移

**实测（v6.2.5 源码，离屏 Qt）**：`24/29` 通过，5 项失败。逐项核对源码后的结论：

| # | 原断言 | 源码现状（证据） | 判定 | v6.3.0 处理 |
| --- | --- | --- | --- | --- |
| 1 | AI 参考照片盒子尺寸 `120×180` | `ai_page.py`：`CanvasBox(self.prev_source, max_w=56, max_h=84, thumb=True)`；实测 `96×144`（2:3） | **测试过时**（v6.2 紧凑左栏把缩略图改小，比例仍是 2:3） | 改为「2:3 比例且 ≤120×180」 |
| 2 | AR `source_view` 是 2:3 画布 | `ar_page.py`：`set_stage_fill(True)` + `CanvasBox(fill=True)`；`media_view.CanvasBox` 文档明确「v6.2.2 起 fill=True 铺满容器，不再套 2:3」；实测 `685×144` | **测试过时**（设计已变更） | 改为校验「铺满模式」（`stage_fill()` + `_fill`） |
| 3 | AR `target_view` 是 2:3 画布 | 同上 | **测试过时** | 同上 |
| 4 | 窄屏：右栏并入 `rail_layout` | `ai_page._apply_three_col(False)` 把 `right_body` 放进 `ai_tab_lay`（左栏第二个页签），不再直接进 `rail_layout`；`right_scroll` 隐藏 | **测试过时**（实现方式变更，且新方式更合理） | 改为校验页签归属 `ai_tab_lay` |
| 5 | 三栏阈值 `STUDIO_THREE_COL_W == 1020` | `layout_tokens.py`：`STUDIO_THREE_COL_W = 1340` | **测试过时**（阈值上调） | 改为校验「常量存在且位于 `WINDOW_MIN_W..WINDOW_DEFAULT_W`」 |

**判定依据**：5 项都属于**设计有意变更后的断言漂移**，不是当前 UI 缺陷（对应的 2:3 画布、
右栏归属、阈值常量在源码里都自洽且被其他检查覆盖）。按“不删除检查、按当前实际功能更新”
的原则修订，检查项数量仍为 **29**，修订后 **29/29 通过**。

---

## 三、v6.3.0 新建的测试基础设施

### 1. `tools/test_runner.py`（统一入口）
```bash
python -m tools.test_runner --suite all|unit|integration|pipeline|ai|regression
python -m tools.test_runner --list
python -m tools.test_runner --only test_tracking_fsm
```
- 每个测试项**独立子进程**运行，统一 `QT_QPA_PLATFORM=offscreen`、清除 `HCSP_HOME`；
- 结果四分类：`passed / failed / error / not_run`，只有**客观前提不满足**才记 `not_run`
  并写明原因（缺模型、缺演示素材、内存不足、无摄像头/虚拟摄像头/网络）；
- 报告写入 `reports/test_results.json` 与 `reports/test_summary.md`；
- 清单内联在 `ENTRIES`，新增测试只需登记一行。

### 2. `tools/static_check.py`
- 语法、本地导入目标是否存在、同模块重复定义、`subprocess(..., shell=True)`、
  形似明文密钥（`sk-…` / `AIza…` / `AKIA…` / 私钥头）、硬编码盘符（仅警告）、
  `except: pass`（警告）、TODO/FIXME（警告）。
- 实测：**0 error**（曾发现并修复 `installer/uninstaller.py` 的重复定义）。
- 报告写入 `reports/static_check.md` / `.json`。

### 3. `tools/tests/*`（7 个文件）
| 文件 | 用例 | 覆盖 |
| --- | --- | --- |
| `test_tracking_fsm.py` | 13 | 检测→跟踪、保持、重检节流、身份拒绝/接受、几何退化、多目标隔离、置信度闸门、超时重置、场景重置、转换日志、释放、配置读取 |
| `test_video_task.py` | 9 | 状态落盘往返、参数比对、分段边界、分段/成片校验、取消可续跑、分段导出、续跑跳过、参数变化不复用、取消保留断点 |
| `test_quality_loop.py` | 9 | 只采纳改善、拒绝回退、失败上限、轮次上限、耗时预算、缺指标跳过、空图报错、默认分数、Agent 契约 |
| `test_model_service.py` | 9 | 注册表字段完整、核心模型、状态一致、可用性、依赖、校验、拒绝卸载当前版本、dry-run、路径守卫 |
| `test_generative.py` | 6 | 默认服务诚实不可用、本地生成明确未接入、未配置 API、未知能力、模拟服务路由、能力清单不含换脸 |
| `test_shot_plan.py` | 7 | 分段→镜头、状态流转、质量/返工、帧边界、新增与失败、落盘往返、脏数据容错、assistant 同步 |
| `test_task_manager.py` | 9 | 状态常量/别名、判定函数、阶段映射、优先级持久化、优先级排序、暂停恢复、取消暂停任务、重排优先级 |

### 4. CI
`.github/workflows/ci.yml`：安装依赖 → `tools.static_check` → 版本一致性检查 →
`test_runner --suite unit` → `--suite pipeline` / `--suite ai` → 归档 `reports/`。

---

## 四、发现的问题

| 编号 | 级别 | 问题 | 处理 |
| --- | --- | --- | --- |
| T-1 | P3 | `_verify_v601` 5 项断言漂移 | 已按当前功能修订（29/29） |
| T-7 | P3 | `selftest_v625` 把版本号写死为 `6.2.5`，升级到 6.3.0 后 3 项断言失败 | 改为以 `APP_VERSION` 为单一来源校验安装器版本文件与功能说明书（40/40） |
| T-2 | P2 | 没有统一测试入口，测试靠手工逐个跑 | 新增 `tools/test_runner.py` |
| T-3 | P2 | 没有静态检查，重复定义/坏导入只能靠运行期暴露 | 新增 `tools/static_check.py` |
| T-4 | P2 | 没有 CI，回归靠人工 | 新增 `.github/workflows/ci.yml` |
| T-5 | P3 | 部分自测脚本在失败路径会抛 `KeyError`（如 `selftest_report` 在 `run_video` 失败时取 `res['resume']`） | 记录；已在运行器用 `memory` 前置条件规避并发误判，脚本本身未改 |
| T-6 | P3 | `tools/verification/legacy/*` 与 v5.x 脚本已不适用于当前版本 | 在 `tools/verification/README.md` 与本文标注，不纳入 `test_runner` |

## 五、外部环境验证待办

| 脚本 | 需要 |
| --- | --- |
| `selftest_vcam.py` / `selftest_vcam_app.py` | 已注册的虚拟摄像头驱动 |
| `selftest_realtime.py` / `selftest_realtime_tracking.py` | 真实摄像头 / 模型（tracking 只需模型） |
| `selftest_api_activation.py` | 真实外部 API 密钥与网络 |
| `selftest_chrome_vcam.py` | 浏览器 + 虚拟摄像头 + 网络 |
| `_probe_installer_ui.py` / `_verify_w3_release.py` | 构建产物（`dist/`）与安装器实机环境 |

---

## 六、v6.3.2.1 测试整改补充

- 修复工作台回归：`test_ai_workbench` 8 项、`test_workbench_flow` 31 项、`test_workbench_ui` 6 项、`test_security` 18 项全部通过。
- `test_ai_workbench.py` 假执行器/假生成式服务改为写出真实临时图片/视频，匹配产品输出文件校验；未降低原有断言。
- `test_workbench_flow.py` 补齐两/三参数执行器真实输出与首轮质量脚本；`test_security.py` 增加本地哈希不得冒充可信哈希断言。
- `test_camera_lifecycle.py` 阻塞读取用例等待脱离线程在读取返回后退出，消除子进程退出时 QThread 崩溃（rc=-6）。
- 最终 `test_runner --suite all`：69 项，通过 32，失败 0，错误 0，未执行 37（均为缺少模型/摄像头/Windows/外部网络前提），用例 820。
