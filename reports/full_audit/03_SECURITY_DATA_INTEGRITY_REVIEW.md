# 安全与数据完整性复核（第三部分）

复核日期：2026-12-22  
范围：本次直接复核 `app/core/model_service.py`、`app/core/secret_store.py`、`app/core/cache.py`、`app/core/task_state.py` 与 `tools/tests/test_virtual_camera.py`。这是分批审计记录，不代表 229 个 Python 文件均已逐行人工审阅；全仓静态扫描另见 `../static_check.md`。

## 结论摘要

- 本次抽查范围内未发现可直接确认的路径越权删除、明文密钥持久化或不安全反序列化问题。
- 模型卸载的边界检查与备份策略、DPAPI 密钥存储、缓存清理的符号链接防护均有明确实现；这些判断仅覆盖下列代码路径，不替代 Windows 实机验证。
- 发现 2 项低优先级测试质量问题，建议修正以减少误导与跨测试污染。

## 已核对控制

| 控制 | 代码依据 | 结论 / 限制 |
| --- | --- | --- |
| 核心模型卸载范围 | `model_service._inside_models` 对解析后的路径做 `Models/` 子路径判断；卸载拒绝当前 active 版本，并先备份 | 代码边界存在；本次未执行删除/恢复操作，也未评估并发符号链接替换竞态 |
| 生成模型卸载 | `model_download.remove` 仅删除目录清单登记的模型文件、续传临时文件和本模型清单；不会递归删除用户自定义目录 | 已修复并用隔离临时目录验证保留其他文件；真实模型目录未触碰 |
| 生成模型下载路径 | `_safe_target` 拒绝绝对路径、`..` 穿越、模型目录/文件路径中的符号链接；模型清单通过临时文件原子替换 | 已修复；测试为本地临时目录及受控响应，不是外部模型源下载 |
| API 密钥存储 | `secret_store.protect/unprotect` 使用 Windows DPAPI；非 Windows 明确失败；不接受未加密格式 | 实现意图明确；本次未在真实 Windows 用户账户上验证 DPAPI 行为 |
| 日志密钥脱敏 | `redact_secrets` 对常见 OpenAI/Google/Bearer/query 参数模式掩码 | 属于模式匹配，不保证覆盖任意供应商密钥格式；写日志调用点仍需逐条确认 |
| 缓存清理路径 | `cache.clean_artifacts` 对目录联接/符号链接与真实路径进行限制，并保留可续跑任务产物 | 已读到的 `artifacts_*` 清理分支采取保守跳过；其他清理分支及 Windows junction 行为需专项实机验证 |
| 任务状态恢复 | JSON 读取失败返回空；活动任务重启后标记中断；保存采用临时文件 + 原子替换 | 读取损坏文件不会阻止启动，但可能隐藏历史状态损坏；需确认调用方检查 `save()` 返回值 |

## 发现

| 编号 | 级别 | 发现 | 证据 | 建议 |
| --- | --- | --- | --- | --- |
| T-1 | P3 | 虚拟摄像头测试模块导入时直接 `os.environ.pop("HCSP_HOME", None)`，会修改整个 Python 进程环境，影响同进程运行的其他测试及其导入配置 | `tools/tests/test_virtual_camera.py` 模块顶层 | 待处理：恢复原值或将环境设置隔离至子进程 |
| T-2 | P3 | `test_available_when_not_registered` 的名字暗示未注册时必须不可用，但断言仅检查返回类型，没有验证可用性结果 | 同文件 `VirtualCameraTest.test_available_when_not_registered` | 待处理：改名或明确 mock 注册状态并断言不可用，避免测试名与覆盖范围不一致 |

## 本模块修复与验证记录

- 修改：`app/core/model_download.py`、`app/core/model_service.py`、`tools/tests/test_security.py`。
- 修复：模型路径穿越/符号链接目标拒绝；自定义目录卸载改为逐文件删除并保留无关文件；忽略 HTTP Range 的响应从头重下，防止重复拼接后被自生成哈希误认可；模型清单原子替换；调用方对无效路径返回不可用而非异常冒泡。
- 测试：`python -m unittest tools.tests.test_security tools.tests.test_model_service -v`，24 项通过（部分测试使用受控 fake response/manager，不能视为真实模型服务或下载验证）。
- 静态检查：`.venv\\Scripts\\python.exe -m tools.static_check`，0 errors、29 warnings；生成的快照已更新。剩余 warning 为既有显式 swallow 分支，需横向排查是否有遗漏的错误边界。

## 后续增量：项目 / 缓存边界

- `Project.load_project` 以前静默跳过损坏的 scene JSON；现优先尝试其 `.bak`，没有有效备份则报错并保留损坏原件，不再把不完整项目当作正常项目打开。新建项目现在检查初次保存结果；Windows 文件替换复用重试 helper，失败清理本次临时文件。
- `cache.clean` 现在在任务状态/项目引用索引无法读取时整轮跳过，避免因无法判断引用关系而删缓存；拒绝负保留天数。`clean_artifacts` 在续跑索引不确定时跳过清理。
- 验证：`python -m unittest tools.tests.test_persistence_safety -v`，7 项通过（仅临时目录，不代表真实用户目录清理）。

## 后续增量：相机 / 实时线程生命周期

- `camera_page._FrameGrabber.run()` 不再覆盖早于线程入口发生的 stop；stop 有限等待并在超时后释放 capture、再次等待，仍阻塞时将 QThread 脱离页面并保活至 finished，避免页面销毁运行中 QThread。采集打开失败和设备扫描读帧异常均确保 release。
- `LiveSwapper` 在调用 QThread.start 前发布运行意图，run 不再重置它，修复 start/stop 紧邻竞态。
- 验证：camera lifecycle + virtual camera 26 项通过；LiveSwapper 11 项通过。前者使用 FakeCapture/MockKernel32，后者使用 FakeEngine/合成帧，不代表真实硬件、OBS 或模型推理。
- 真实限制：原生摄像头 read 是否可被 release 中断取决于驱动；无法在本机无真实摄像头的条件下验证。

## 后续增量：核心模型清单 / 版本事务

- `_resolve` 现在拒绝版本清单里的相对路径、`Models/` 绝对路径 traversal 及解析后越出 Models 的 symlink。外部绝对路径仍允许用于用户显式导入模型，卸载由 `model_service._inside_models` 再次限定。
- 损坏的 `versions.json` 在 bootstrap 前按原字节备份；清单 write 使用原子重试并清除本次临时文件。版本注册/删除/切换/回滚发生持久化失败时恢复内存数据和 active 状态；核心模型卸载注销失败会将备份文件移回源位置。
- 同名不同 SHA256 的 ONNX 导入使用内容哈希后缀版本名，不覆盖旧登记；验证失败仅清理新版本。
- 验证：新增 `test_model_manager_safety` 5 项通过，覆盖临时目录清单备份、路径 traversal/symlink、注册和切换写失败状态回滚。另有模型服务/安全测试早先 26 项通过；事务修复后待合并重跑。
- 未验证：真实 ONNX/ORT 会话、许可证授权设备、真实核心模型备份/卸载（未执行任何真实卸载）。

## 后续增量：发布 / 测试隔离边界

- 发布前置门禁现在正确支持当前四段版本 `6.3.2.1`。后续随包资源门禁实际失败，因为版本清单里 4 个核心模型的 SHA256 为空；未运行 stamp 命令，避免改写模型配置/manifest。完整 build 会清理 build/build_payload/dist，因此没有运行；只执行无清理的 preflight-only。
- 安装器相同长度模型不再直接跳过：会逐块比较内容；模型目标根及子路径拒绝 symlink，防止写到安装目录外。测试仅临时目录。
- 测试隔离复核发现图像 API 测试 mock 错层、对外产生真实请求；fake key 请求返回真实 401，未成功生成/未收费。测试现 mock `_open_json` 和下载边界，避免外连。另发现基础模型坏 SHA 测试曾尝试在工作区真实 `Models/llama/...gguf` 上写入/删除；现在严格改为临时目录，并只读重算真实文件 SHA256 与清单值一致，确认文件未损坏。
- llama.cpp runtime/tool tests 补齐真实校验需要的 mock DLL、版本进程和消息契约；工具参数类型/未知字段记录错误并过滤字段，不因一个无效 optional field 丢弃其余合法参数。
- 构建期 `model_install.download` 的续传同样修复 Range ignored/416；安装器把授权删除推迟到载荷复制后，授权 gate 失败恢复原授权状态。
- `llama_cpp_client.install_runtime` 原先在新运行时校验前递归删除旧运行时；现在新 ZIP 哈希 + 必需 DLL 检查后才暂存替换，旧目录保留为 sibling backup，post-install 校验失败恢复旧目录。fake runtime 测试覆盖新包缺 DLL与 post-validation 失败。
- `assistant.resume_video` 现在在消费外部可编辑的 resume JSON 前校验 segment/sample 路径均位于本任务 artifact 目录，已完成结果输出/报告位于指定 output 目录；越界立即拒绝，避免续跑返工删除任意状态文件指定的路径。
- 全量测试：`python -m unittest discover -s tools/tests -v`，299 项通过。静态检查 0 errors、30 warnings（主要显式 `except: pass`，尚未逐个判定是否可改进）。

## 未覆盖 / 后续审计项

1. 逐个检查 `model_install.register_local_model`、`model_manager` 版本切换及备份恢复的路径解析、覆盖与失败回滚。
2. 追踪所有密钥解密与日志写入调用点，确认脱敏在持久化前发生，并补充非主流 token 格式的边界测试。
3. 对缓存清理的目录联接、junction、硬链接及 TOCTOU 行为做 Windows 定向复核；本次不据静态代码推断其运行时安全性。
4. 核对任务状态保存失败的调用方处理、并发写入及损坏 JSON 的可恢复性。
5. 报告仅包含截至上述模块的针对性测试，不代表完整测试套件或全项目完成。
