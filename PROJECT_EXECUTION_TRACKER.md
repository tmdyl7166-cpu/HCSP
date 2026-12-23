# HCSP 全项目结构重构跟踪文档

## 1. 当前工程基线

仓库：HCSP
分支：main
基准 HEAD：1aed52661fb80e3a136075dfa161f305b3a7370e (V7.0更新)
目标版本：V7.0
当前目录数量：约 50+
当前文件数量：约 600+

## 2. 重构目标

源码目录：按职责重组，消除重复入口
测试目录：全部归入 tests/，工具脚本归入 tools/
工具目录：按功能分类（诊断、基准、验证等）
文档目录：建立唯一权威来源，分类清晰
报告目录：只保存正式执行结果
部署结构：路径契约保持不变

## 3. 任务清单

| ID | 任务 | 状态 | 修改文件 | 验证方式 |
|---|---|---|---|---|
| DIR-001 | 根目录文档迁移 | 已完成 | 根目录 → docs/ | 链接检查 |
| DIR-002 | docs 分类重组 | 进行中 | docs/ | 索引检查 |
| DIR-003 | tools 分类迁移 | 进行中 | tools/ | 导入验证 |
| DIR-004 | tests 正式迁移 | 进行中 | tests/ | 测试执行 |
| DIR-005 | application 接线 | 进行中 | app/application/ | bootstrap + service_container 集成验证 |

| DIR-010 | CI 和打包更新 | 进行中 | .github/ packaging/ | CI 脚本路径修复 |

| DIR-010a | setup.bat 修复 | 已完成 | setup.bat | 模型/环境检查模块路径已更新 |

| DIR-010b | 质量工具根路径修复 | 已完成 | tools/quality_gates/ | 5个工具 parents[1]→parents[2] |

| DIR-010c | setup.bat 模块路径更新 | 已完成 | setup.bat | 模型/环境检查迁移路径已更新 |

| DIR-011 | application 接线就绪 | 进行中 | app/ui/main_window.py | service_container 集成就绪（main_window.py） |

| DIR-012 | AI 页服务层迁移 | 待处理 | app/ui/ai_page.py | 导入已添加，业务逻辑待重构 |

### 测试运行器问题已记录：见后续任务 DIR-015
| DIR-006 | engines 解耦 | 进行中 | app/engines/ | 结构就绪，待模块迁移 |
| DIR-007 | reports 整理 | 进行中 | reports/ | 当前/发布/归档分类 |
| DIR-008 | validation 整理 | 待处理 | validation/ | 证据核对 |
| DIR-009 | 根目录清理 | 待处理 | 根目录 | 目录检查 |
| DIR-010 | CI 和打包更新 | 待处理 | .github/ packaging/ | 构建测试 |
| DIR-011 | 文档重建 | 待处理 | docs/ README.md | 链接检查 |
| DIR-012 | 完整回归 | 待处理 | 全部 | 测试报告 |

## 4. 文件迁移记录

原始路径：
目标路径：
迁移原因：
调用关系：
修改日期：
迁移提交：

## 5. 测试记录

测试编号：
测试命令：
实际输出：
退出码：
测试环境：
测试状态：

## 6. 尚未解决的问题

问题：
影响：
阻塞原因：
下一步：

## 7. 最终交付检查

状态必须区分：
- 未开始。
- 进行中。
- 已迁移。
- 已完成修改。
- 静态检查通过。
- 功能测试通过。
- 集成验收通过。
- 受外部条件限制。
- 失败。
- 已归档。
不能将文件已经移动视为重构完成。

### 最终结构重构验收标准

| 验收项目 | 最终标准 |
|---|---|
| 根目录 | 只保留必要入口文件和一级正式目录 |
| 源码目录 | 职责清楚，没有重复业务入口 |
| Application | 真正被主程序初始化和使用 |
| Engines | 注册表和具体引擎职责分离 |
| AI | 规划、工具调用和任务执行分离 |
| UI | 不直接管理模型会话和底层推理 |
| Tools | 各类工具按实际用途分类 |
| Tests | 正式测试全部归入 tests |
| Test Runner | 能正确发现和执行迁移后的测试 |
| Reports | 不再存放测试源码和随意生成的临时文件 |
| Validation | 正式保存可追溯的验收证据 |
| Docs | 分类清楚，文档有唯一权威来源 |
| History | 旧版本资料有独立归档位置 |
| README | 只保留当前真实有效的内容 |
| CI | 所有脚本迁移后仍然正常执行 |
| Installer | Windows 安装流程不受影响 |
| Packaging | onefile 和 onedir 均通过构建检查 |
| Paths | 所有资源路径正确 |
| Regression | 原有有效功能没有因为迁移损坏 |

### 最终根目录结构预期

HCSP/
├── .github/
├── .skills/
├── .vscode/
├── app/
├── assets/
├── Models/
├── vendor/
├── installer/
├── packaging/
├── scripts/
├── tools/
├── tests/
├── validation/
├── reports/
├── DELIVERY/
├── docs/
│

├── README.md
├── LICENSE
├── EULA.md
├── PROJECT_EXECUTION_TRACKER.md
├── requirements.txt
├── requirements-dev.txt
├── setup.bat
├── run.bat
├── run_console.bat
├── run_tests.bat
├── .gitignore
├── .gitattributes
└── skills-lock.json
