# HCSP P0 桌面成果闭环验收证据

- 日期：2026-12-22
- UI 项目：`UI 成果闭环验收`（隔离 `HCSP_HOME`）
- 正式 AR 任务：`pipeline_20261222_212808`
- 质检结论：`pass`，94 / 100，等级 A
- 合成脸数：5
- 最终文件：[`outputs/final_result.jpg`](outputs/final_result.jpg)

## 证据内容

- `inputs/`：本次输入的仓库演示素材副本；原路径与 SHA256 见 `ui_acceptance.json`。
- `outputs/final_result.jpg`：产品 pipeline 生成、桌面成果回调登记的实际图像。
- `outputs/pipeline.json`：正式产品阶段流水线记录。
- `outputs/quality_report.md` / `.json`：本次运行报告和质检指标。
- `outputs/comparison.jpg`：正式流程输出的前后对比图。
- `model_versions.json` / `model_hashes.json`：产品模型清单与实测 SHA256/加载执行状态。当前四个核心模型条目的期望 sha256 为空，因此只保存实际值，不声称可信哈希匹配。
- `project_scene.json`：重启后仍能读取的真实项目场景成果记录。
- `ui_acceptance.json`：UI 进度、重启、错误/重复/取消路径证据。

## 验收边界

使用了 PySide6 主窗口、AR 页、正式 worker、`assistant.run_image`、`MainWindow.register_output`、项目序列化和 `OutputsPage`。窗口在 offscreen Qt 中显示，输入经正式素材回调提供；没有人工操作 OS 文件对话框，也不是显示器实机截图。素材为仓库演示图。GFPGAN 本次未加载/推理。
