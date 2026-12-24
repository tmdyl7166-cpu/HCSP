# 阶段五 · 视频合成完整业务验收报告

- 验收时间：2026-12-24
- 运行环境：Windows 本机，Python 3.12.10，ONNX Runtime CPU，FFmpeg 可用
- 验收方式：`.tmp/probe_stage5_video.py` 真实探测本地视频、逐帧检测/跟踪/时序质评，并直接调用 `_Worker._run_video()` 跑通最短端到端任务；状态机与输出校验方法在真实文件上实测
- 证据总表：`stage5_report.json`；端到端台账：`video_validation/case_tiny/`

## 一、验收结论

| 分组 | 结论 | 说明 |
| --- | --- | --- |
| 输入类型矩阵 | 部分 PASS | 5s / 1080P / 30fps / 有音轨 / 无音轨 本地有样本；30s、1min、4K、24fps、60fps、镜头切换 本机无样本，NOT RUN |
| 逐帧检测 + 跨帧跟踪 | PASS | 5 人脸在 13 个抽样帧中计数稳定为 5，跟踪人数 5 |
| 时序质评 | PASS（方法级） | identity_min 0.397 / avg 0.423 / std 0.015，帧间闪烁 5.1/255，遮挡 0 |
| 断点续跑判定 | PASS | 回读/损坏/缺失报错、输出变/参数变/素材指纹变 均不复用；`is_resumable` 边界正确 |
| 分段/音画/成片校验 | PASS | 真实分段可解码；0 字节/缺失分段拒绝；空成片/缺失成片拒绝；真实成片音画一致 |
| 端到端合成 | PASS | 5 帧最短视频跑通，输出可完整解码复验 |

## 二、输入类型矩阵（`input_matrix.categories`）

| 类别 | 结论 | 本地样本 |
| --- | --- | --- |
| 5 秒视频 | PASS | 169858…mp4（3.27s，720×888，30fps，无音轨） |
| 30 秒视频 | NOT RUN | 本机无样本 |
| 1 分钟视频 | NOT RUN | 本机无样本 |
| 1080P 视频 | PASS | speed1080.mp4（1920×1080，25fps） |
| 4K 视频 | NOT RUN | 本机无样本 |
| 24FPS | NOT RUN | 本机样本为 10/20.04/25/30fps |
| 30FPS | PASS | 169858…mp4 / 17186407…mp4 |
| 60FPS | NOT RUN | 本机无样本 |
| 有音轨视频 | PASS | IMG_0554.MP4 / src_with_audio.mp4 / muxed.mp4 |
| 无音轨视频 | PASS | target_video.mp4 / speed1080.mp4 / motion/mask/tiny |
| 多人视频 | PASS | target_video.mp4、src_with_audio.mp4（5 人脸） |
| 镜头切换视频 | NOT RUN | 本机无明确场景切换样本 |

## 三、逐帧检测 / 跟踪 / 时序质评（target_video.mp4，5 人脸，13 抽样帧）

| 指标 | 取值 | 判读 |
| --- | --- | --- |
| 抽样帧 | 13 | 均匀抽样 |
| 每帧人脸计数 | 全为 5 | 抽样段无掉脸 |
| 跟踪人数 | 5 | 跨帧串成 5 条轨迹 |
| identity_min / avg | 0.397 / 0.423 | 来源为单人，与目标 5 人逐一比对，属预期偏低 |
| identity_std | 0.015 | 帧间身份漂移很小 |
| flicker | 5.1 / 255 | 无明显面部闪烁 |
| occlusion_ratio | 0.0 | 抽样段无遮挡 |
| expression_consistency | 0.802 | 表情一致性可接受 |
| verdict | retry | 触发“身份相似度偏低”提示；强证据身份丢失 `strong_identity_loss=false` |

> 说明：时序质评把来源单人身份与目标画面中每张脸逐一比对，目标群像内非本人脸分数天然偏低；`std` 与 `flicker` 用于判断“帧间是否换人/闪烁”，本轮未见身份漂移或帧间跳变。

## 四、断点续跑与任务管理（`state_machine.checks`）

| 方法 | 实测结论 |
| --- | --- |
| `load_checked` | 正常断点回读成功；损坏 JSON 报“断点文件损坏”；缺失文件报“断点文件不存在” |
| `matches` | 同输入/输出/参数 → 可续跑；输出路径变 → 不复用；参数变 → 不复用；素材指纹变（size/mtime/head_sha256）→ 不复用 |
| `is_resumable` | 处理中且有完成段 → 可续跑；准备阶段 → 不可；无完成段 → 不可 |
| `validate_segment` | 真实分段可解码；0 字节分段拒绝；缺失分段拒绝；帧数偏差 ±2 帧容忍 |
| `validate_audio_video` | 真实成片音画时长一致；空文件拒绝 |
| `validate_output` | 真实成片可播放；缺失成片拒绝；空成片拒绝（无视频流/时长过短拦截） |

worker 层实测（`stage5_repro_worker.py`）：素材指纹变化后旧断点作废，生成新 `task_id`，`checkpoint_note` 记录“输入素材或任务参数已变化，旧断点已作废并重新开始”，输入签名更新为当前素材。

## 五、端到端产物（`video_validation/case_tiny/`）

| 文件 | 内容 |
| --- | --- |
| `final.mp4` | 5 帧、10fps、468×596，复验可完整解码 |
| `pipeline.json` | 入参/选项/输出复验结果 |
| `final_probe.json` | 解码复验：时长/帧率/分辨率/帧数/音轨/大小 |
| `audio_validation.json` | 音轨校验（本探针 `keep_audio=False`，按无声链路验收） |
| `samples/` | 首/尾帧抽样图 |
| `segments/` | 成片校验通过后由产品逻辑自动清理分段，目录留空 |

> 说明：产品在成片校验通过后会清理分段与断点（`jobs.py` 收尾），因此成功交付的成片目录默认不留中间分片；返工/失败时分段与断点保留以便续跑。

## 六、未覆盖 / 残留

- NOT RUN：30s/1min/4K/24fps/60fps/镜头切换/多人交叉/快速运动/侧脸变化等长任务与复杂场景；外网 CDN 参考帧未纳入本机实测。
- 真实“运行中中断 → 重启 → 断点续跑复用已完成分段”的端到端注入未在本轮跑通；续跑判定与分段复用由现有单元测试 `tests.media.test_video_task`（22 项全过）覆盖，方法级守卫已实测。
- 本机 CPU，长视频未压测；音轨合并、多段拼接与输出复验在现有 `audio_test` 样本上方法级通过，未在本轮新增长视频全链路。
- 既有基线失败：`tests.unit.test_quality_loop.test_rejects_regression_and_stops` 断言文案漂移（代码返回“没有匹配当前缺陷的修复策略”，用例期望“没有改善”），与本轮图片/视频验收改动无关，属历史遗留。
