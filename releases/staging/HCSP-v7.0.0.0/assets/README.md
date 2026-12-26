# assets/ 素材与品牌资源

> 职责：程序自用与演示用的图片素材。**不是用户产出**（用户产出在 `Outputs/`）。

## 1. 结构

| 目录 | 内容 | 谁在用 |
| --- | --- | --- |
| `brand/` | `yl.jpg` —— 应用图标源图 | `tools/make_icon.py` 生成 `packaging/yl.ico` |
| `demo/` | `source_face.jpg`、`target_group.jpg` —— 演示用源脸/目标图 | 演示与文档截图 |
| `screenshots/` | `overview.jpg`、`ai_page.png`、`camera.png`、`persons.jpg`、`workspace.jpg` | 文档与 README 配图 |
| `testset/` | `frontal.jpg` `side_face.jpg` `small_face.jpg` `blur.jpg` `low_light.jpg` `glasses.jpg` `occlusion.jpg` + `README.md` | 画质与鲁棒性基准测试集 |

## 2. 规矩

- `brand/yl.jpg` 是**图标唯一源图**：改图标只改这里，再跑 `python tools/make_icon.py`；不要再往根目录放图；
- `testset/` 的每张图对应一个工况，命名即工况，新增图必须同步 `testset/README.md` 说明；
- 素材涉及人像的，必须确认可分发（见 `docs/legal/PRIVACY.md`）；
- 二进制素材不入 git 时要在下表的文档里写明获取方式。

## 3. 相关文档

- 图标生成与打包：`app/core/branding.py`、`packaging/README.md`
- 画质基准：`docs/performance/性能与画质基线.md`
