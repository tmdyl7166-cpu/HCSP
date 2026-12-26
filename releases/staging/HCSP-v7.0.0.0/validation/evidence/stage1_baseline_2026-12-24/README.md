# 第一阶段基线检查 · Windows 环境与代码基础

- 检查日期：2026-12-24
- 工程根：`D:\A\HCSP`（工作树 HEAD `e78c4fd`，24 条未提交改动）
- 检查范围：开发环境 / 依赖与资源完整性 / 全量编译 / 静态门禁 / 47 个吞异常警告分类
- 检查方式：本机真实执行命令与离屏构造探针，无 mock、无桩替身；本轮**未修改任何业务代码**
- 判定口径：PASS=真实执行成功且产物可回读；FAIL=执行即报错或与声明不符；BLOCKED=被上游缺陷/硬件阻断；NOT RUN=本轮未执行，不折算为通过

---

## 1. 开发环境核验（本机实测）

| 检查项 | 实测值 | 结论 |
|---|---|---|
| `py -3.12` | Python 3.12.10（AMD64） | PASS，3.12 x64 |
| 系统 `python` | 3.13.16（sandbox_runtime，PATH 最前） | 勿误用；运行一律走 `.venv` |
| `.venv\Scripts\python.exe` | 存在，3.12.10 64bit | PASS |
| PySide6 | 6.12.1 | PASS，可导入 |
| OpenCV | 4.14.0 | PASS，可导入 |
| NumPy | 2.5.5 | PASS，可导入 |
| ONNX Runtime | 1.32.0 | PASS，可导入 |
| ORT Providers | `['AzureExecutionProvider', 'CPUExecutionProvider']` | CPU-only；**无 CUDA、无 DirectML**（当前 VirtualBox 显卡事实，硬件不具备，不判失败） |
| FFmpeg | 内置 `imageio_ffmpeg` v9.0.2（`ffmpeg-win-x86_64-v9.0.2.exe`），文件存在可执行 | PASS；系统 PATH 无独立 ffmpeg，应用走内置静态包 |
| `pip check` | No broken requirements found | PASS |
| `llama_cpp` | `find_spec('llama_cpp') is None` | **未安装**；`requirements.txt` 未收录，本地 LLM 推理环境不具备，运行依赖安装 ≠ AI 功能就绪 |
| `pygrabber` | 已安装（True） | PASS |

### 模型资产（`Models/` 递归清点）

| 文件 | 大小 |
|---|---|
| `face_detection_yunet_2023mar.onnx` | 232 KB |
| `gfpgan_1.4.onnx` | 340.3 MB |
| `inswapper_128.onnx` | 555.3 MB |
| `insightface/arcface_w600k_r50.onnx` | 174.4 MB |
| `opencv_faces/res10_300x300_ssd_iter_140000.caffemodel` + `deploy.prototxt` | 10.7 MB |
| `inswapper_emap.npy` | 1.0 MB |
| `versions.json` / `README.md` | 清单与说明 |

运行数据目录计数：`Cache/=99`、`Logs/=41`、`Outputs/=12`、`Projects/=4`、`Settings/=2`。

> 边界：模型权重哈希/完整性校验属 WIN-002；本轮只清点存在性与体量，未做哈希比对。

---

## 2. 编译与静态门禁（实测命令与输出）

| 命令 | 结果 |
|---|---|
| `python -m compileall -q app installer tools packaging` | 退出码 **0**，无编译错误 |
| `python -m tools.quality_gates.static_check` | 扫描 **308** 文件 / 79017 行，**错误 0 · 警告 47**（全部为 `except: pass` 吞异常），报告写入 `reports/static_check.md` |
| `python -m tools.quality_gates.verify_versions` | **PASS**：`APP_VERSION=7.0.0 → 7.0.0.0 / v7.0.0` |
| `python -m tools.quality_gates.verify_reports` | **PASS**：审计事实区块与 `reports/static_check.json` 吻合 |

### 2.1 unit 套件基线（本机实测，原始日志 `baseline_unit.txt`）

命令：`python -m tools.test_runner --suite unit`；结果：**38 项 · 通过 27 / 失败 8 / 错误 3 / 用例 362 · 673.18s**（`reports/test_summary.md`、`reports/test_results.json`）。

| 类别 | 测试项 | 现象 | 初判 |
|---|---|---|---|
| 登记路径错位（集合/导入失败，0 用例或 ERR） | `test_phase_e_cloudgen`（ERR，1 用例） | 登记 `tests.integration.test_phase_e_cloudgen`，实际 `tools/tests/test_phase_e_cloudgen.py` | 测试登记路径错位，WIN-001 修 |
| 登记路径错位 | `test_task_manager`（ERR，1 用例） | 登记 `tests.unit.test_task_manager`，实际 `tools/tests/test_task_manager.py` | 登记路径错位，WIN-001 修 |
| 登记路径错位（rc=2，0 用例） | `selftest_diagnose` / `selftest_hardware` / `selftest_backend` / `selftest_performance_monitor` / `selftest_degradation` | 登记 `tools/selftest_*.py`，实际位于 `tools/diagnostics/{environment,hardware,backend,performance,models}/` | 登记路径错位，WIN-001 修 |
| 真实断言/装配失败 | `test_quality_loop`（FAIL，9 用例）、`test_model_install_status`（FAIL，11 用例）、`test_workbench_ui`（ERR，6 用例）、`selftest_report`（FAIL，15 用例） | 文件真实存在，失败为断言或 setUp 装配问题 | 根因留待 WIN-001 逐条归因 |

> `test_p0_startup_contracts`（18 用例）PASS，已覆盖 ImageService.swap_ready 契约、VideoService 无假依赖、RealtimeService 枚举、MainWindow 可构造；旧快照中的启动契约类 P0 在该用例集内不复现。pipeline / ai / regression 三套件本轮未执行（NOT RUN）。

---

## 3. 47 个吞异常警告分类

分级口径：
- **P0**：失败被包装为成功，或关键业务错误不可见 —— 必须修复，不允许现状放行。
- **P1**：关键降级被静默，应接入 `note_swallow(..., level="warning")` 使其可追踪，保留原兜底。
- **P2**：清理 / 回调 / 探测类容错，保留容错，建议补 `note_swallow` 便于排查。
- **NP**：非生产代码（测试 / 归档探针 / 手动探针），不计入产品缺陷。

### 3.1 P0 — 失败被包装成功 / 关键业务错误不可见（4 处）

| # | 位置 | 焦点归类 | 现状与风险 | 处置方向 |
|---|---|---|---|---|
| 1 | `app/application/artifact_service.py:172` | 任务 / 成果保存 | 成果清单写入 `artifact_index.json` 失败时 `except Exception: pass`，随后仍返回 `{"registered": True, "record": record}`；同文件 144 行「输出文件不存在」分支已返回 `registered: False, reason`，此处行为不对称 —— **保存失败被报成成功** | 写盘失败应返回 `registered: False, reason` 并 `note_swallow(error)`，不允许静默成功 |
| 2 | `app/ai/cloud_llm.py:280` | AI 请求失败 | 云端 `chat` / JSON 解析异常被吞后静默回退本地 llama.cpp；未 `api_usage.record(..., ok=False)`；异常类型与信息丢失，本地 `llama_cpp` 又未安装时调用方拿到的是本地错误，云端失败原因无从追溯 | 捕获后 `note_swallow(warning)` + 记录 `ok=False`；回退链路在返回结果中显式标注「云端失败已降级本地」 |
| 3 | `app/ui/activation_dialog.py:332` | 授权校验 | Ed25519 `verify` 异常被 `except Exception: pass`，仅落到 337 行通用「许可证签名验证失败」，具体异常类型/原因无日志、不可诊断 | `except` 内 `note_swallow(error)`，兜底提示附具体原因；不得把校验异常与「签名不匹配」混为一谈 |
| 4 | `app/ai/llama_cpp_client.py:1565` | 图片读取 | `cv2/numpy` `ImportError` 分支 `pass` 后继续走到 1569 行 `return True, "", width=0, height=0` —— **解码器缺失被包装成 0×0 读取成功**；同层 `except Exception` 已能返回真实解码错误，唯独 ImportError 漏网 | ImportError 分支应返回 `False, "图像解码器不可用", 0, 0`，禁止零尺寸成功 |

### 3.2 P1 — 关键降级被静默，应可追踪（12 处）

| # | 位置 | 焦点归类 | 现状与风险 | 处置方向 |
|---|---|---|---|---|
| 5 | `app/core/material_analyzer.py:244` | 图片分析（遮挡） | 遮挡分析子模型失败默认 `0.0`/空类型，失败不可见，遮挡信号被静默抹平 | `note_swallow(warning)`，保留默认值 |
| 6 | `app/core/material_analyzer.py:255` | 图片分析（眼镜/头发解析） | 人脸解析失败默认 `0.0`，同上 | `note_swallow(warning)`，保留默认值 |
| 7 | `app/core/model_capability.py:172` | 引擎状态 / 模型加载 | 引擎状态查询异常被吞，静默默认 `CPU`，可能掩盖引擎未加载/加载失败 | `note_swallow(warning)`，保留 CPU 兜底 |
| 8 | `app/core/processing_planner.py:444` | 引擎状态 / 模型加载 | 同上，状态查询失败默认 `CPU` | `note_swallow(warning)`，保留兜底 |
| 9 | `app/core/image_ai.py:987` | 遥测持久化 | 用量记录写库失败被吞；业务结果不受影响，但调用量台账丢失不可见 | `note_swallow(warning)` |
| 10 | `app/core/api_usage.py:41` | 遥测读取 | 用量文件损坏/读取失败返回空默认，静默 | `note_swallow(warning)` |
| 11 | `app/core/api_usage.py:53` | 遥测持久化 | 用量落盘失败被吞，台账丢失不可见 | `note_swallow(warning)` |
| 12 | `app/ai/llama_cpp_client.py:608` | 安全（密钥脱敏） | 日志尾文脱敏失败后兜底返回原文，敏感串可能进入日志；安全相关 | 脱敏失败应 `note_swallow(error)` 并降级为掩串，不得回退原文 |
| 13 | `app/ui/activation_dialog.py:334` | 授权（降级） | `cryptography` 缺失兜底；本属可选依赖降级，但静默使「为何只能走 TOTP」不可诊断 | `note_swallow(warning)` |
| 14 | `app/application/service_container.py:98` | 资源清理 | 实时服务（可能占用摄像头）`shutdown` 异常被吞，释放失败不可追踪 | `note_swallow(warning)` |
| 15 | `app/application/service_container.py:104` | 资源清理 | 调度器 `shutdown` 异常被吞 | `note_swallow(warning)` |
| 16 | `app/application/service_container.py:111` | 资源清理 | 项目/成果服务 `shutdown` 异常被吞 | `note_swallow(warning)` |

### 3.3 P2 — 清理 / 回调 / 探测容错（27 处）

保留容错现状，建议补 `note_swallow` 便于排查：

| 分组 | 位置 | 说明 |
|---|---|---|
| 下载临时文件清理（OSError） | `llama_cpp_client.py:336 / 358 / 372 / 421 / 432 / 702` | 分片/安装包 `unlink` 失败兜底，不影响主流程 |
| 下载元数据解析回退 | `llama_cpp_client.py:382`（Content-Length）、`358` 段 Content-Range | 解析失败回退未知长度，续传判定降级 |
| 响应/句柄/进程关闭清理 | `llama_cpp_client.py:414 / 789 / 912 / 984 / 899 / 903` | `resp.close()`、日志句柄 `close()`、进程 `terminate/kill/wait` 清理 |
| 进度回调异常 | `llama_cpp_client.py:331 / 404 / 440`；`video_service.py:187` | 进度回调抛错不打断下载/提交主链路 |
| 进程启动参数回退 | `llama_cpp_client.py:855` | Windows `STARTUPINFO` 构建失败回退普通参数 |
| JSON 二次解析降级 | `llama_cpp_client.py:1509 / 1518` | 首次 `json.loads` 失败后截取花括号重试；最终仍 `raise RuntimeError`，不吞终错 |
| 数值夹紧回退 | `llama_cpp_client.py:1695` | 阈值类型/数值异常时跳过夹紧 |
| UI 画布/队列/信号 | `camera_page.py:167`（读帧重试）、`854`（控件 `setParent` RuntimeError）、`899 / 903`（队列 Empty/Full）；`media_view.py:352`（`repaint`）；`model_center.py:662`（信号 `disconnect`） | 界面层容错 |

### 3.4 NP — 非生产代码（4 处）

| 位置 | 说明 |
|---|---|
| `tests/media/test_camera_lifecycle.py:157` | 测试 `tearDown` 清理容错 |
| `tools/experiments/archive/phase_F/_probe_phase_f.py:117 / 122` | 归档实验探针 |
| `tools/verification/manual/landing_probe_stage5b.py:66` | 手动探针 |

**计数核对：P0=4 · P1=12 · P2=27 · NP=4，合计 47。**

---

## 4. 七个焦点类别逐项结论

| 焦点类别 | 本轮结论 | 证据位置 |
|---|---|---|
| 模型加载失败 | 引擎加载主路径未发现裸 `except: pass` 吞错；但两处引擎状态查询失败被静默默认 CPU（#7/#8），可能掩盖引擎未就绪，需在 WIN-002 结合真实加载复核 | P1 #7、#8 |
| AI 请求失败 | 云端 LLM 请求/解析异常被静默回退本地（#2，P0）；本地 `llama_cpp` 未安装，本地链路本轮 NOT RUN | P0 #2 |
| 图片读取失败 | 解码器缺失被报成 0×0 成功（#4，P0）；遮挡/解析子模型失败静默（#5/#6，P1） | P0 #4；P1 #5/#6 |
| 视频编码失败 | 编码/封装主路径未发现裸 `except: pass`；`video_service.py:187` 仅进度回调异常（P2）。视频编码真实成败待 WIN-006 用 jobs.py 校验链路实测复核 | P2 `video_service.py:187` |
| 任务保存失败 | 成果清单写盘失败仍报成功（#1，P0）；用量落盘/读取失败静默（#9/#11，P1） | P0 #1；P1 #9/#11 |
| 摄像头资源释放 | 服务容器三处 `shutdown` 释放异常被吞（#14/#15/#16，P1）；相机页 `release/setParent` 与队列容错为 P2 | P1 #14–16；P2 camera_page |
| 授权校验失败 | 签名校验异常被吞（#3，P0）；cryptography 降级静默（#13，P1）；另见 §5 授权链路断链 | P0 #3；P1 #13 |

---

## 5. WIN-003 授权链路断链（运行时实测）

> 本节为本阶段在吞异常分类之外，新定位到的授权门禁阻断缺陷，归 WIN-003。

### 5.1 `licensing` 缺失公共符号（`hasattr` 实测）

`app/core/licensing.py` 当前**缺失**以下被安装器/校验脚本调用的公共符号：

- `verify_totp`、`current_totp`、`TOTP_DIGITS`、`normalize_activation_code`、`verify_activation_code`

现存公共符号：`totp_seconds_left`、`record_failure`、`clear_failures`、`license_status_at`、`mark_session_verified` 等。

调用点（当前工作树）：

| 调用点 | 引用符号 |
|---|---|
| `installer/app_installer.py:818` | `current_totp()` |
| `installer/app_installer.py:843` | `TOTP_DIGITS` |
| `installer/app_installer.py:845 / 1132` | `normalize_activation_code(...)` |
| `installer/app_installer.py:865 / 1132` | `verify_activation_code(...)` |
| `installer/app_installer.py:868 / 874 / 1134` | `verify_totp(...)` |
| `tools/verification/_verify_v501_fixes.py:200–203` | `current_totp` / `verify_totp` |
| `tools/verification/current/_probe_installer_ui.py:43` | `current_totp()` |

### 5.2 授权对话框构造即崩（离屏探针实测）

```
$env:QT_QPA_PLATFORM="offscreen"
python -c "from PySide6.QtWidgets import QApplication; ...; ActivationDialog()"
AttributeError: 'ActivationDialog' object has no attribute '_temporary'
```

- `activation_dialog.py:151 / 161` 把 `returnPressed` / `clicked` 连到 `self._temporary`，但类内**不存在** `def _temporary`；信号连接时即求值属性，构造阶段直接抛 `AttributeError`。
- 残留已删除控件引用：`_apply_lock`（252 行）遍历 `self.activate_btn`、`self.code_edit`，二者在当前 `_build` 中已不存在（现存控件为 `license_path_edit / import_btn / totp_edit / temp_btn`）；`_format_activation_code`（202 行）为孤儿方法，内部仍引用 `self.code_edit`。
- 影响：未激活机器上授权窗口构造即崩；安装器 TOTP / 永久码门禁在上述调用点 `AttributeError`。

### 5.3 旧快照结论核对（不沿用）

2026-12-24 早前差距报告中的下列 P0，在当前工作树 `e78c4fd` 已核对源码**不复现**：`licensing.py` 裸 `import settings`（现为包内导入）、`ImageService.swap_ready()` 缺失（方法已存在）、`VideoTask` / `CameraCapture` / `vcam.enumerate_devices` 缺失（类与函数均已存在）。旧快照为历史记录，不以其作为当前状态依据。

---

## 6. 边界与未验证项

- **GPU 链路 BLOCKED**：硬件为 VirtualBox 显卡，ORT 仅 CPU + Azure provider；CUDA / DirectML 可用性本轮无法验证。
- **本地 LLM NOT RUN**：`llama_cpp` 未安装，本地文本/视觉推理未实测；`requirements.txt` 未收录该可选依赖，需单独决策安装与隔离。
- **测试基线**：unit 套件已实测（27/8/3，见 §2.1）；pipeline / ai / regression 本轮 NOT RUN，旧离线前基线不作为当前证据。
- **后续阶段未覆盖**：模型权重哈希与完整性（WIN-002）、授权门禁闭环（WIN-003/004）、图片/视频/工作台真机闭环（WIN-005/006/007）、摄像头/虚拟摄像头（WIN-008）、前后端集成（WIN-009）、持久化（WIN-010）、性能稳定性（WIN-011）、安装/升级/卸载/离线包（WIN-012）、文档与版本同步（WIN-013）。
- 本轮为只读检查，未改动业务代码；所有结论可由 §7 命令复现。

---

## 7. 复现命令

```powershell
cd D:\A\HCSP
$py = ".venv\Scripts\python.exe"

# 环境与依赖
& $py --version
& $py -c "import PySide6, cv2, numpy, onnxruntime; print(PySide6.__version__, cv2.__version__, numpy.__version__, onnxruntime.__version__, onnxruntime.get_available_providers())"
& $py -m pip check
& $py -c "import importlib.util as u; print('llama_cpp:', u.find_spec('llama_cpp') is not None)"

# 编译与门禁
& $py -m compileall -q app installer tools packaging
& $py -m tools.quality_gates.static_check
& $py -m tools.quality_gates.verify_versions
& $py -m tools.quality_gates.verify_reports

# 授权对话框构造探针（离屏）
$env:QT_QPA_PLATFORM="offscreen"
& $py -c "import sys; from PySide6.QtWidgets import QApplication; a=QApplication(sys.argv); from app.ui.activation_dialog import ActivationDialog; ActivationDialog()"

# 四套件基线
& $py -m tools.test_runner --suite unit
& $py -m tools.test_runner --suite pipeline
& $py -m tools.test_runner --suite ai
& $py -m tools.test_runner --suite regression
```
