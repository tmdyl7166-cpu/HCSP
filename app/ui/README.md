# app/ui/ 界面层

> 职责：收集用户操作、展示状态与结果。**不执行模型推理、不直接调引擎实现**。

## 1. 结构（20 个模块）

| 类别 | 模块 |
| --- | --- |
| 主框架 | `main_window.py` `hubs.py` `pages.py` `pages_extra.py` `studio.py` |
| 业务页 | `ai_page.py` `ar_page.py` `camera_page.py` `model_center.py` `workbench_panel.py` `timeline.py` `inspector.py` `media_view.py` |
| 授权与模型 | `login_dialog.py`（内嵌门禁面板 `GatePanel`）`activation_dialog.py`（旧许可证弹窗，不可达遗留）`api_activation.py` `model_download_dialog.py` |
| 样式与布局 | `theme.py` `layout_tokens.py` `common.py` |

## 2. 约定

- 所有颜色、间距、字号从 `layout_tokens.py` 取，禁止硬编码像素；
- 长任务必须显示真实进度（来自任务状态），禁止用假进度条；
- 界面组件通过 `application/service_container.py` 拿服务，不 import `app.core.swap` 之类的引擎实现。

## 3. 验证

```powershell
python -m tools.test_runner --suite regression   # 含 UI 回归
python tools/selftest_layout_fit.py              # 布局不溢出
python tools/selftest_no_scroll.py               # 目标分辨率下无滚动条
```

## 4. 相关文档

- 布局规范：`docs/architecture/界面布局优化.md`
- 历史重构方案（已归档）：`docs/archive/界面布局重构方案_v6.2.md`
