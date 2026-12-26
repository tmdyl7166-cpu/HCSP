# 阶段八 · 项目 / 成果 / 设置 / 任务中心 数据完整性验收报告

- 验收时间：2026-12-24
- 运行环境：Windows 本机 offscreen，Python 3.12.10，隔离 `HCSP_HOME` 临时目录（不污染真实配置）
- 验收方式：`.tmp/probe_stage8.py` 离线实测 + 既有回归套件；台账 `stage8_report.json`
- 边界声明：真实进程重启、GUI 展示与交互属物理/界面项，如实标 **NOT RUN**；底层磁盘持久化与服务层逻辑以离线实测为准。

## 一、验收结论

台账统计：**PASS 18 · WARN 0 · FAIL 0 · NOT RUN 5**。

| 分组 | 结论 | 证据要点 |
| --- | --- | --- |
| 任务状态枚举 | PASS | 清单 8 个状态词（pending/queued/running/paused/completed/failed/cancelled/interrupted）全部收敛到统一状态；历史中文取值兼容；终态/可重试/可取消集合自洽 |
| 设置保存→重读→重载 | PASS | 设备、输出目录、分析模型、ORT 线程等写入后重新构造实例可恢复 |
| 设置损坏恢复 | PASS | 主配置损坏从 `.bak` 写前备份恢复；无主文件无备份回落默认值；旧配置缺项补齐默认值且保留已存值 |
| 项目保存→重载 | PASS | 素材、人物信息、场景、人物选择、融合参数重载一致；项目文件损坏从备份恢复；备份目录可生成 |
| 成果类型分类与媒体探测 | PASS | 图片/视频扩展名分类正确；核心层 `media.probe` 返回宽高/帧率/时长 |
| 成果登记 / 清单 / 预检 | PASS | 写入 `artifact_index.json`；包装层返回结构含宽高/帧率/时长；登记记录可回溯 |
| 删除确认闸门 | PASS | 未确认不删；确认后删除成果文件；源素材副本不受影响 |
| 链路日志追溯 | PASS | 任务开始→合成→解码→完成分阶段落盘；错误信息经脱敏，密钥不落日志 |

## 二、任务中心统一状态

代码唯一来源：`app/core/task_status.py`。

| 用户清单词 | 规范状态 | 英文键 |
| --- | --- | --- |
| pending / queued | 排队中 | queued |
| running | 处理中 | running |
| paused | 已暂停 | paused |
| completed | 已完成 | done |
| failed | 失败 | failed |
| cancelled | 已取消 | cancelled |
| interrupted | 已中断 | interrupted |

补充状态：`重试中（retrying）` 为进行中的子状态，计入占用资源；调度器 `retry()` 只对失败/已取消/已中断开放，`cancel()` 只对排队/暂停/运行/重试开放，已完成任务既不可重试也不可取消。进度由 `tick` 更新，完成时输出文件存在性 + 可解码 + 报告 `verified=true` 三项齐备才置 `已完成`；全过程写入 `job.history` 可追溯。

## 三、项目与设置持久化

- **项目**：`Projects/<name>/project.json` + `scenes/*.json`，原子写（tmp→fsync→replace）+ 写前 `.bak`；主文件或场景文件损坏优先从备份恢复，无备份才报错。素材（sources/targets）、场景参数、已选人物编号均随磁盘文件重载。
- **设置**：`Settings/app.json`，内存即时生效、后台防抖落盘，退出强制冲刷；`.bak` 为写前备份；旧版本配置经 `migrate_*` 补齐新增默认值，不覆盖用户已保存的选择；绝对路径迁移为相对路径。
- 本次离线用“重新构造实例从磁盘读取”模拟重启；真实进程退出重启列入安装包复测。

## 四、成果中心

- 服务层 `ArtifactService`：扫描输出目录 → 按扩展名分类（image/video/report/other）→ 媒体探测 → 登记 `artifact_index.json`；删除必须 `confirm=True`，且只删成果文件，不动源素材。
- **本轮修复**：`media.probe` 返回的是 `MediaInfo` 数据对象，而服务层原先按字典 `.get` 取值、登记时又把对象直接塞进 JSON，导致清单/预检/登记取值或序列化失败。已在 `app/application/artifact_service.py` 统一改为 `to_dict()` 适配（None 安全），复测清单、预检、登记全部通过。
- 界面层（图片显示、视频首帧缩略图、详情面板、系统文件夹定位、删除确认弹窗）尚未在本阶段接入，属 GUI 复测项。

## 五、回归测试记录

| 套件 | 结果 |
| --- | --- |
| `tests.integration.test_backup_recovery` | OK |
| `tests.integration.test_persistence_safety` | OK |
| `tests.gui.test_task_ui` | OK |
| `tests.integration.test_workbench_flow`（项目/素材/交付/续跑） | 31 项 OK（阶段 7 已跑） |
| 静态门禁 `static_check` | 错误 0 · 警告 45（基线未变） |

## 六、NOT RUN（需真实进程 / GUI）

1. 真实软件退出重启后项目与设置自动恢复（探针以磁盘重读模拟）。
2. 成果图片/视频界面显示、视频首帧缩略图渲染、详情面板。
3. 系统文件管理器定位、删除确认弹窗与人工确认流程。
4. 任务中心进度条实时刷新、错误文案、暂停/取消按钮的界面联动。
5. 多任务串行排队与长任务进度推进（调度器状态/历史由集成测试覆盖）。

## 七、残留与建议

1. **成果中心界面未接入**：`ArtifactService` 已在容器装配，但 UI 尚无页面调用清单/预检/登记；接入后需在 GUI 复测缩略图、首帧与详情。
2. **设置到底层的逐项影响**：设备选择、ORT 线程、各类阈值在引擎/模型管理器处读取；本阶段验证了持久化与读取一致性，逐项“改设置→底层行为变化”的对照建议在真机/真实模型上抽测。
3. **真实重启复验**：打包安装后复验“退出→重开→最近项目/设置仍在”，以及损坏配置下的首启恢复路径。
