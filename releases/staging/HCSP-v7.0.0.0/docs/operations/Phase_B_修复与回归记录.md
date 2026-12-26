# Phase B · 修复与回归记录（HCSP v6.3.2.1）

> 口径：只记录本轮真实执行过的命令、日志与结果。`reports/archive_phaseA/fixB_*.log`、`fixF_*.log` 为本轮产物；Phase A 日志保留在 `reports/archive_phaseA/` 原位置。
> 运行口径：`QT_QPA_PLATFORM=offscreen`、`PYTHONUTF8=1`、清除外部 `HCSP_HOME`、`.venv\Scripts\python.exe -m ...`。

## 1. 产品侧修复（真实缺陷）

| 编号 | 缺陷 | 修复位置 | 修复内容 | 验证证据 |
|---|---|---|---|---|
| **D1** | 调度器 `_on_done` 解析 ai_workbench 交付报告时 `NameError: json`，任务被拒标 DONE | `app/core/job_scheduler.py` 导入区 | 补 `import json` | `test_workbench_flow` 31/31、`test_workbench_ui` 6/6、`test_ai_workbench` 8/8 全 PASS |
| **D2** | `model_download.verify()` 严格模式未把「下载后本地计算的哈希」视为不可信；原信任分支为不可达死代码 | `app/core/model_download.py` `verify()` | 删除死代码；`require_hash=True` 时哈希匹配后强制 `hash_source == "trusted_catalog"`，否则拒绝并给出「只有下载后本地计算的哈希，缺少可信发布清单」；默认模式保持兼容 | `test_security` + `test_model_service` 27 OK（1 skip：符号链接权限） |
| **D3** | 随包 4 个模型 `sha256` 为空，运行时哈希校验悬空 | 新建 `tools/backfill_model_hashes.py`；回填 `Models/versions.json`；`app/core/model_service.py` `verify()` | 工具只回填空 sha256、体积不符/缺文件不动、原子写；`--write` 实跑写入 4 个哈希；`verify()` 文案区分「SHA256 已核对」与「清单未记录 SHA256，未做哈希核对」（`ok` 仍 True 保兼容） | 回填值见 §3；`test_model_service` PASS |
| **D4** | 拼接成片重开项目后 `verified` 永远被撤销（`reconcile_after_load` 用 `s.output == video` 匹配，拼接成片是新文件必失配） | `app/ai/workbench.py` `reconcile_after_load` | 先查文件存在；以 done 视频镜头为 base，用交付时记录的 `frames_expected` / `fps` 直接复验成片本身 | `test_ai_workbench` / `test_workbench_flow` / `test_workbench_ui` 全 PASS |
| 增强 | 交付失败定位不足 | `app/ai/workbench.py` `deliver()` | 全镜头失败时在「没有可交付的镜头结果…」后追加各失败镜头真实原因（前 3 个 + 计数） | `test_workbench_ui` 等 PASS |

回填后的 SHA256（写入 `Models/versions.json`）：

- yunet：`8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`
- arcface：`f1f79dc3b0b79a69f94799af1fffebff09fbd78fd96a275fd8f0cbbea23270d1`
- inswapper：`a290273ed497312095dac48cdef20feec9d5208298223dd01288ab202b54bea7`
- gfpgan：`accc4757b26bdb89b32b4d3500d4f79c9dff97c1dd7c7104bf9dcb95e3311385`

## 2. 测试侧修复（夹具/口径漂移，非产品缺陷）

| 编号 | 套件 | 修复内容 |
|---|---|---|
| F1 | `test_ai_workbench.py` / `test_workbench_flow.py` | 新增 `_materialize()` 写真实可解码 png/mp4 夹具（视频 64×64 mp4v，图片 cv2.imwrite，`/tmp` 沿用仓库既有 Windows 约定）；FakeGenerative 按 `request.capability == "video_generation"` 产出；取消等待超时 10→20s（8GB 环境抖动加固） |
| F2 | `selftest_pipeline.py` | `_assets()` 在 Projects 缺演示素材时回退 `Cache/demo`（先 `ensure_demo_assets()`） |
| F3 | `selftest_swap.py` | 导入 app 前注入 ROOT 到 `sys.path` |
| F4 | `selftest_person.py` | 在 `Cache/person_test/fixture_projects` 自建 5 人示例项目（不动用户项目/设置） |
| F5 | `smoke_test.py` | ① `HCSP_HOME` 指向临时沙箱，先 `make_demo.main()` 造示例项目并写沙箱 last_project；② **本轮修正**：沙箱内用 `mklink /J` 把真实只读 `Models/` 以目录联接映射进沙箱——首版注释「模型仍走随包目录」与 `paths.py` 实现（`MODELS_DIR = APP_ROOT / "Models"`）不符，导致检测降级为 `haar` 并 FAIL；映射后 `dnn_ssd` 恢复；③ 本轮复跑退出码 0（Phase A 记录的 `0xC0000409` 未复现） |
| F6 | `selftest_v621.py` | 版本断言兼容 3/4 段（与 `6.3.2.1` 对齐） |
| F7 | `selftest_policy.py` | 静态扫描白名单 `llama_cpp_client.py`（合法本地 llama-server 子进程），白名单文件改为仅拦 `os.system/shell=True/eval/exec` |
| F8 | `selftest_perf_p0.py` | vcam 夹具补 `cam._run = True`（`_write` 运行门禁早退是 0 次转换根因；产品 NV12 缓存逻辑经复测正确） |
| F9 | `selftest_v623.py` | 断言更新为 5 个云端供应商（YL1–YL5）/8 选项 |
| **F10** | `selftest_layout_fit.py` / `selftest_no_scroll.py` / `selftest_ui_layout_v2.py` | **根因**：三套件直接读用户真实 `Settings`；本机偏好 `ui_nav_manual=true` 会让 `main_window._apply_nav_responsive` 跳过侧栏自动折叠，于是 1024 宽时页面可用宽只少 200px 左右，左栏按比例算出 820px、画框被压到 87×130 —— 非布局代码回归，是测试口径被用户设置污染。**修复**：三套件在导入 app 前将 `HCSP_HOME` 指向 `tempfile.mkdtemp(prefix="hcsp_layout_home_")` 默认设置沙箱（同时避免测试写回用户设置）。 |

## 3. 修复后复测结果（本轮实测）

| 套件 | 结果 | 日志 |
|---|---|---|
| selftest_policy | PASS（退出码 0，AI 层 12 个文件无命令执行入口） | 控制台复跑（本轮重跑） |
| selftest_v621 | PASS 16/16 | 控制台复跑 |
| selftest_v623 | PASS 24/24 | 控制台复跑 |
| selftest_perf_p0 | PASS（含 vcam 3 例：缓存命中 2 次转换一致） | 控制台复跑 |
| selftest_swap | PASS EXIT=0：换脸后最大脸与来源相似度 0.845（换脸前 0.137；与原始目标 0.128）；带修复 5 张 42.32s | `fixB_selftest_swap.log` |
| selftest_pipeline | PASS：定向返工只重跑 `retry_swap`、返工上限 2、视频质量含时序指标 `identity_min 0.808 / flicker 5.37`、视频输出真实存在 | `fixB_selftest_pipeline.log` |
| selftest_person | PASS 9/9：只换指定人物，选中人物身份 0.16→0.57，其他人不变，输出 3 帧 | `fixB_selftest_person.log` |
| smoke_test | PASS **18/18**，退出码 0（视频导出 1280×720 0.60s 25fps、图片导出 1600×900、项目保存成功） | `fixB_smoke_test.log` |
| selftest_layout_fit | PASS **181/181** | `fixF_selftest_layout_fit.log` |
| selftest_no_scroll | PASS **142/142** | `fixF_selftest_no_scroll.log` |
| selftest_ui_layout_v2 | PASS **57/57** | `fixF_selftest_ui_layout_v2.log` |
| test_security + test_model_service | 27 OK（1 skip 符号链接权限） | 本轮前期运行 |
| test_workbench_flow | 31/31 | 本轮前期运行 |
| test_workbench_ui | 6/6 | 本轮前期运行 |
| test_ai_workbench | 8/8 | 本轮前期运行 |

## 4. 结论与遗留

- Phase A 基线中 8 个 FAIL 套件全部转绿；F10 三套布局套件经隔离口径后全绿。
- 未在本阶段重跑全量 Tier-1/Tier-2 回归（Phase G 执行），重跑结果以 `reports/Phase_G_最终验收报告.md` 为准。
- 未改动授权链、打包脚本、既有启动命令；用户既有 `Projects / Settings / Models / Outputs` 未做破坏性修改（`Models/versions.json` 为产品清单回填，属 Phase B 计划内）。