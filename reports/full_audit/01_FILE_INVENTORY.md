# 文件资产清单

来源：`git ls-files -co --exclude-standard`（Git 跟踪文件及未忽略文件；排除 `.git` 与被忽略运行时内容）。截至本次扫描共 **398** 项。逐项路径/分类/大小/运行时/测试/历史判断及导入根清单见同目录 `full_file_inventory.json`。分类为静态启发式，不代表已逐个打开审读；二进制内容不做反编译。

| 类型 | 数量 |
|---|---:|
| binary-or-model | 1 |
| config | 21 |
| documentation | 81 |
| other | 7 |
| script-or-build | 7 |
| source | 229 |
| ui-resource | 52 |

用户数据目录不在 Git 清单范围时不会被盘点或改动。运行时/测试使用标记由路径约定估算，`conditional` / `no/unknown` 需要按调用关系复核。
