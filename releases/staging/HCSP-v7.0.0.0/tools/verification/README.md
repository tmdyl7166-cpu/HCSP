# 验证脚本（从 Cache 迁出）

> **v6.3.0 更新**：统一入口为 `python -m tools.test_runner --suite all|unit|integration|pipeline|ai|regression`
> （`_verify_v601.py` 已作为 `regression`/`integration` 套件成员登记，5 项断言漂移已修订，29/29 通过）。
> 下面列出的历史版本脚本（v5.0.1 等）仅作历史证据，不纳入统一入口。

这些脚本原位于 `Cache/`，属于一次性/发布专项验证，不是产品运行时依赖。
`Cache/` 会被 `app/core/cache.py::auto_clean(days=30)` 自动清理，因此脚本统一迁到这里。

- 当前可复用：`_verify_ai_workbench.py`、`_verify_ai_video.py`、`_verify_ar_manual.py`、`_verify_w3_release.py`
- 历史版本脚本：`_verify_v501.py`、`_verify_v501_win.py`、`_verify_w1_layout.py`、`_verify_v501_fixes.py`
  - 其中的版本断言仍锁定 v5.0.1，仅作历史证据，不应作为 v5.2.1 的回归入口。
- 探针脚本：`_probe_*.py`，需要真实窗口/安装器环境，默认不纳入 CI。

运行示例：

```powershell
.\.venv\Scripts\python.exe tools\verification\_verify_ai_workbench.py
.\.venv\Scripts\python.exe tools\verification\_verify_w3_release.py
```

脚本内的测试临时文件仍写入 `Cache/`；运行后可再次清空 `Cache/`，不影响脚本本身。
