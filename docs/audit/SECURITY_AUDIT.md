# 安全与数据完整性审计（SECURITY_AUDIT）

> **v6.3.1 更新**：本文件主体为 v6.3.0 基线审计。v6.3.1 的安全加固与复核
> （模型 SHA256 严格校验、卸载路径越权拦截、`secret_store.redact_secrets` 日志脱敏、
> 子进程参数列表、临时文件/用户素材边界）已写入 `FINAL_AUDIT_REPORT.md` §7，
> 并由 `tools/tests/test_security.py`（11 用例）覆盖；静态检查文件数由 206 → 212，
> `except: pass` 由 19 → 193（新增强制检测带类型 except），见 `reports/static_check.md`。

**方式**：逐项核对源码 + `tools.static_check`（明文密钥 / `shell=True` / 硬编码路径）。
**结论**：未发现明文密钥、命令注入或路径穿越型漏洞；数据破坏类操作都有边界或备份。
本次对“卸载模型”新增了明确的安全边界。

---

## 一、17 项检查清单

| # | 检查项 | 结论 | 源码依据 |
| --- | --- | --- | --- |
| 1 | 用户输入校验 | 通过 | 计划/参数字段由 `ai/policy.sanitize_params` 白名单 + 类型/范围收敛；URL 由 `core/image_ai.validate_base_url` 校验（仅 http/https、禁凭据内嵌） |
| 2 | 文件上传与路径处理 | 通过 | 文件选择走系统对话框；`core/media` 统一处理中文路径（`np.fromfile`/`imdecode`） |
| 3 | 路径穿越风险 | 通过 | `core/cache._real_inside` 保证删除只在 Cache/Outputs 内；v6.3.0 `core/model_service._inside_models` 保证卸载只操作 `Models/` 内文件（`test_model_service.test_path_guard`） |
| 4 | 临时文件处理 | 通过 | `TEMPM D`（`Cache/tmp`）、`artifacts_*` 由 `cache.clean_artifacts` 定期清理；ffmpeg 探测文件用完即删 |
| 5 | 文件删除/覆盖行为 | 通过 | 覆盖走“写临时文件 → 原子替换”（`core/atomic.replace_with_retry`）；`model_service.uninstall` 先备份到 `Backups/models/<时间戳>/` 再移出；输出文件失败时不覆盖已有成片（导出先写临时文件） |
| 6 | 模型下载来源 | 通过（需外部验证） | 全部为官方 HTTPS 地址（GitHub releases / HuggingFace / OpenCV）；`net_ssl.build_opener` 追加随包 Amazon Root CA 1，不走系统代理 |
| 7 | 模型文件哈希验证 | **部分** | `model_manager.verify_file` 对已登记 SHA256 做校验（加载/热更换前）；`model_download.verify` 校验生成模型；`paths.verify_vendor_assets` 强制校验虚拟摄像头 DLL 且无清单即拒绝注册。**弱点是 `models.is_installed` 只按体积 ≥92% 判断**（`model_service.verify` 提供显式强校验） |
| 8 | API 密钥保存方式 | 通过 | `core/secret_store` 用 Windows DPAPI 加密；`image_ai` 只存密文；明文不落盘 |
| 9 | 日志是否泄露密钥 | 通过 | `image_ai._sanitize` 脱敏密钥后写错误信息；`support.log` 只写路径/阶段；静态检查未发现形似密钥的字符串 |
| 10 | 外部命令调用 | 通过 | 仅 `ffmpeg`（`core/video_write.py`、`core/audio.py`）与 `nvidia-smi`/`powershell` 探测（`core/gpu.py`），参数全部以列表传入 |
| 11 | subprocess 参数处理 | 通过 | 无 `shell=True`（`static_check` 规则）；stderr 重定向到日志文件，避免管道阻塞；创建时加 `CREATE_NO_WINDOW` |
| 12 | 网络请求超时与异常 | 通过 | `image_ai.DEFAULT_TIMEOUT=12s`、生成 180s、下载 60s + 分块读 + 取消回调；异常统一转中文提示 |
| 13 | 授权校验逻辑 | 通过 | `core/licensing` 离线校验；`main.py` 启动门禁；`--shot` 截图旁路在打包版需 `HCSP_ALLOW_UNLICENSED_SHOT=1` 才生效（源码运行允许） |
| 14 | 反序列化风险 | 通过 | 仅 `json.loads`；`np.load` 默认 `allow_pickle=False`（`swap.py` 读 `inswapper_emap.npy`）；无 `pickle`/`eval`/`exec` 业务调用（`msg.exec()` 是 Qt 对话框） |
| 15 | 配置文件权限 | 通过 | 配置写 `Settings/`；密钥密文 + DPAPI 用户级保护；`Settings/app.json` 原子写 |
| 16 | 用户数据迁移 | 通过 | `settings_schema` 未变（621）；`image_ai.migrate_api_type_defaults` 幂等只补新键；`task_state.options_from_dict` / `job_from_record` 对新增字段有默认值 |
| 17 | 任务取消时资源释放 | 通过 | `job_scheduler.shutdown` 取消并等待 worker；`LiveSwapper.stop` 释放状态机/参考帧；`jobs._run_video` 的 `finally` 关闭 `VideoCapture`，取消时保留断点但**不留半成品成片**（`test_cancel_keeps_checkpoint`） |

---

## 二、本次审计发现与处理

| 编号 | 级别 | 发现 | 处理 |
| --- | --- | --- | --- |
| S-1 | P2 | 缺少统一的模型卸载入口与边界（历史上可能出现误删当前模型或 `Models/` 外文件） | `model_service.uninstall`：当前版本拒绝、必须先指定版本、备份到 `Backups/models/`、`_inside_models` 路径守卫、支持 `dry_run` |
| S-2 | P2 | `models.is_installed` 仅按体积判断 | 保留（性能考虑，加载时仍做 SHA256），文档与 `model_service.verify()` 明确强校验入口 |
| S-3 | P3 | `except: pass` 较多（静态检查 19 条警告） | 记录为技术债；新增代码不新增吞异常，`static_check` 持续告警 |
| S-4 | P3 | 虚拟摄像头 DLL 走用户可写目录（`APP_ROOT/vendor`） | 已有 `verify_vendor_assets` 哈希校验 + 无清单拒绝注册；本次未改 |
| S-5 | P3 | `installer/uninstaller.py` 存在旧版无条件删除 CLSID 的重复定义 | 删除死代码（`static_check` 重复定义检查发现） |
| S-6 | **隐私** | 报告/日志含本机绝对路径 | `paths.display_text` 会压成相对名；报告里的输出路径按设计保留（用户自己的文件），无外部上传 |

---

## 三、静态检查快照（v6.3.0 交付时）

- 扫描：`app/`、`tools/`、`installer/`、`packaging/` 共 206 个 Python 文件；
- **error 0**（语法、本地导入、重复定义、`shell=True`、明文密钥）；
- 警告 19 条（`except: pass`、硬编码系统路径、TODO），明细见 `reports/static_check.md`。

## 四、残留风险（诚实记录）

1. 未对第三方下载源做证书固定（只做系统校验 + 随包根证书 + SHA256 校验）。
2. 外部 API 密钥仅受 DPAPI 保护（同用户可解密，属 Windows 用户级隔离）。
3. 安装器/卸载器写注册表与删除安装目录的行为未在本环境实测（外部环境验证待办）。

---

## 五、v6.3.2.1 安全整改补充

- `model_download._safe_target()` 在所有平台拒绝 Windows 盘符（`X:...`）与 UNC（`//...`）路径，
  并继续拒绝 `..`、绝对路径、符号链接与目录逃逸；修复了 POSIX 上盘符路径相对化绕过问题。
- `model_download.verify(..., require_hash=True)` 严格模式要求清单记录 `hash_source == "trusted_catalog"`；
  仅本地下载后计算的 `download_observed` 哈希不得作为可信发布哈希通过。
- `job_scheduler._on_done()` 补齐 `import json`，恢复工作台任务完成前的输出/报告边界校验。
- 验证：`tools/tests/test_security.py` 18 项通过（含路径穿越、符号链接、可信哈希、本地哈希拒绝、密钥脱敏等）；
  `tools/static_check.py` 0 error / 29 warnings。
- 限制：真实模型发布方哈希清单、真实下载源 TLS 与 Windows 安装器/注册表边界仍需在目标环境验收。
