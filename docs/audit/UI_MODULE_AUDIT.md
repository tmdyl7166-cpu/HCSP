# UI 模块审计（UI_MODULE_AUDIT）

**范围**：`app/ui/*`（16 个文件，约 9.9k 行）
**方法**：读取页面/画布/主题/布局实现，结合 `_verify_v601` 与 UI 自测的实际输出。

---

## 一、页面与外壳结构

| 文件 | 职责 | 备注 |
| --- | --- | --- |
| `main_window.py` | 组装 11 个页面（overview/ai/scenes/sources/targets/persons/workspace/camera/tasks/outputs/settings）+ `ar`；顶栏、侧栏、底部 Dock、状态栏、项目快照/撤销重做、任务提交与回调 | 体量最大；本次未改逻辑 |
| `ai_page.py` | AI 创作工作台：素材卡、舞台 5 页签、右栏（AI 选择 + 方案反馈）、宽/窄屏三栏切换 | 本次只被 `_verify_v601` 断言覆盖 |
| `ar_page.py` | AR 实时/图片合成页：身份源/目标卡（铺满舞台）、预览/输出页签、滑动对比 | 同上 |
| `camera_page.py` | 摄像头与虚拟摄像头：枚举、预览、实时换脸、质量预览文本 | 依赖真实设备（外部验证） |
| `pages.py` | overview/scenes/sources/targets/persons 等业务页 | 通过 `MainWindow` 的方法访问数据 |
| `pages_extra.py` | workspace/camera 之外的 tasks/outputs/settings 三页；设置页 5 个页签 | 含 API 密钥配置、模型下载、自检、缓存清理 |
| `media_view.py` | `FrameCanvas` / `CanvasBox` / `CompareCanvas` / `BeforeAfterCanvas` / `PreviewArea` | 「fill=铺满 / fit=完整显示」是 v6.2.2 后的设计 |
| `studio.py` / `hubs.py` / `layout_tokens.py` | 舞台外壳、Hub 页、布局常量（`STUDIO_THREE_COL_W=1340` 等） | 常量是 UI 断言的单一来源 |
| `common.py` / `theme.py` / `inspector.py` / `timeline.py` / `model_center.py` / `model_download_dialog.py` / `activation_dialog.py` / `api_activation.py` | 通用控件、主题与 SVG 图标、检视器、时间轴、模型中心、下载与授权对话框 | `DropCard` 支持整卡拖入 |

---

## 二、重点检查项

| 检查项 | 结论 | 依据 |
| --- | --- | --- |
| 页面与业务逻辑耦合 | **部分耦合但可控** | 页面通过 `MainWindow` 暴露的方法（`import_source`/`export_final`/`analyze_target` 等）与 `assistant`/`job_scheduler` 交互；未见页面直接操作模型会话 |
| 页面直接执行耗时任务 | 未发现（离屏） | 耗时活都在 `QThread`（`_Worker`、`_HealthWorker`、`_PrewarmWorker`、`LiveSwapper`、分析线程）；设置页下载走 `model_download_dialog` 后台 |
| 页面重复实现业务功能 | 局部 | `pages_extra` 的“运行环境自检/模型校验/缓存清理”直接调 `health`/`models`/`cache`（是编排，不是重写算法） |
| UI 状态与任务状态同步 | 一致 | 任务页通过 `JobScheduler.changed` 信号刷新；调度器状态取值已统一到 `task_status`（v6.3.0） |
| 异步任务更新界面 | 正确 | worker 通过 Qt 信号（`tick/done/fail`）回主线程；`LiveSwapper` 用锁保护槽位、界面轮询（不跨线程信号） |
| 页面关闭后后台任务残留 | 已处理 | `MainWindow.closeEvent`/`job_scheduler.shutdown()` 取消并等待 worker；`LiveSwapper.stop()` 释放状态机与参考帧 |
| 错误提示准确性 | 良好 | 错误多为中文原因（如“来源照片里没有检测到人脸”）；`support.show_error` 统一弹窗 |
| 用户操作状态限制 | 存在 | AR 页「确认合成」默认禁用；AI 页按钮随状态联动；设置页“模型校验/安装”有互斥 |

---

## 三、发现的问题

| 编号 | 级别 | 位置 | 问题 | 处理 |
| --- | --- | --- | --- | --- |
| U-1 | P3 | `ai_page.py` / `pages_extra.py` / `main_window.py` | 单文件过大（2.0k / 2.1k / 1.8k 行），改动易冲突 | 记录技术债，不在本版拆分（拆分需同步所有 selftest 的控件属性名） |
| U-2 | P3 | 任务页 | 未暴露 v6.3.0 新增的“暂停/恢复/优先级”能力 | 调度器已支持并有测试；UI 留待下一版（避免无 UI 测试覆盖的改动） |
| U-3 | P3 | 设置页 | 部分新配置项（跟踪置信度、质量闭环耗时预算）未做界面控件，仅走默认值/settings | 默认值已保守，写入 `docs/development/KNOWN_LIMITATIONS.md` |
| U-4 | P3 | `_verify_v601` 5 项 UI 断言 | 与 v6.2 布局变更漂移 | 已修订（详见 `TEST_MODULE_AUDIT.md`） |

---

## 四、UI 相关验证结果（本环境，离屏）

- `tools/verification/_verify_v601.py`：**29/29**（修订后）。
- `selftest_v625.py` / `selftest_v623.py` / `selftest_ui_new.py` / `selftest_layout_fit.py` /
  `selftest_no_scroll.py` / `smoke_test.py`：在 `test_runner --suite integration` 中运行，
  结果见 `reports/test_summary.md`。
- 真实窗口/高 DPI/多屏与安装器界面：**外部环境验证待办**（与源码无直接关系）。
