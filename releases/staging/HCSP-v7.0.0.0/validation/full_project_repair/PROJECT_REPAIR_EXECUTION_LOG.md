# HCSP 工程接管修复 · 执行日志（EXECUTION LOG）

> 追加式记录，每条含：目标 / 变更（路径｜新增·修改·删除｜说明）/ 验证（命令｜PASS·FAIL·BLOCKED｜摘要）/ 回滚 / 状态 / 执行者。

## 阶段 1 · 2026-12-26 · 基线与备份

- 目标：确认根目录、登记 Git/版本/用户数据与授权记录；生成文件 SHA256 清单；按排除规则备份；建立主记录。
- 变更：
  - `validation/full_project_repair/baseline_metadata.json`｜新增｜Git 分支/提交、Python、OS、文件与备份计数。
  - `validation/full_project_repair/baseline_files_sha256.csv`｜新增｜982 文件相对路径、大小、SHA256、纳入范围。
  - `D:\HCSP_BACKUP\HCSP_PRE_REPAIR_20261226_2139\`｜新增｜复制 835 个正式文件（源码/配置/资源/用户数据/授权记录/证据/脚本）。
  - `.tmp/baseline_backup.py`｜新增（临时）｜基线清单与备份脚本，交付前按临时文件清理规则处置。
- 验证：
  - 备份关键文件存在性：`app/main.py`、`app/core/login_auth.py`、`Settings/activation.json`、`requirements.txt`、`setup.bat`、`Models/versions.json` 均为 True。
  - 备份大小 28.7 MB；D 盘可用 4.35 GB。
- 边界：模型权重（`.gguf/.onnx/.dll/.exe`，58 个，约 2.57 GB）因 D 盘空间不足保留原位未复制，已全部计入 SHA256 清单；未改动任何业务代码。
- 回滚：删除备份目录即可，源目录未改。
- 状态：DONE。
- 执行者：ai
