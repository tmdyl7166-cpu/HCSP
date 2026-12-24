# 阶段四 · 图片合成完整业务验收报告

- 验收时间：2026-12-24
- 运行环境：Windows 本机，Python 3.12.10，ONNX Runtime CPU（Azure/CPU），OpenCV 4.14，NumPy 2.5.5
- 验收方式：` .tmp/probe_stage4_image.py` 真实调用 `ImageService` → `engines.registry` → `SwapEngine` 全链路，产物落本目录
- 证据总表：`stage4_report.json`；单图台账：`image_validation/case_01/report.json`

## 一、验收结论

| 分组 | 结论 | 说明 |
| --- | --- | --- |
| 导入矩阵 | PASS | 13 类用例，10 类正确解码，3 类（损坏/空/缺失）被正确拒绝 |
| 来源人脸检测 + 身份特征 | PASS | 来源 1 人脸（score 0.941），特征可用 |
| 目标多人脸检测 + 选择 | PASS | 目标 5 人脸，支持全员替换与只换最大脸 |
| InSwapper 替换 → 融合 → 修复 → 质评 | PASS | 5 脸全员替换，融合 5 脸，修复 5 脸 |
| 六维质量评估 | PASS（Grade A） | 身份 best 0.752 / avg 0.660，清晰度 126.8，边缘/肤色见下 |
| 失败处理 | PASS | 硬错误服务层拒绝；无目标脸由作业层守卫拒绝；既有成果未被破坏 |

## 二、导入矩阵（`import_matrix.json`）

| 用例 | 结论 | 实测 |
| --- | --- | --- |
| JPG / JPEG / PNG / WEBP / BMP | PASS | 1024×1024 解码正常 |
| 中文文件名 + 空格 | PASS | `来源 照片 中文.jpg` 经 `imread_unicode` 解码正常 |
| 空格目录 + 中文文件 | PASS | `out 目录/图片 空格.png` 解码正常 |
| 透明 PNG（RGBA） | PASS | 4 通道读入；业务层统一转 BGR 处理 |
| 超大图 4000×3000 | PASS | 解码并记录尺寸 |
| 损坏图（随机字节） | 拒绝 | 格式错误 |
| 空文件 0 字节 | 拒绝 | 空文件 |
| 缺失路径 | 拒绝 | 路径不存在 |
| EXIF 方向=6 | 注意 | OpenCV `imdecode` 默认忽略 EXIF 方向，解码层不主动转正（已知行为，非崩溃） |

> 说明：本轮本机仅 2 张 demo 素材（来源 1 人、目标 5 人群像）。用户清单中的侧脸/低头抬头/戴眼镜/遮挡/模糊脸/极小脸/无人脸等姿态样本，本机未提供，标注 NOT RUN；外网 OpenAI CDN 素材未纳入本次本机实测。

## 三、完整链路留证（`image_validation/case_01/`）

```
source.jpg      来源照片
target.jpg      目标群像
01_detect.jpg   来源+目标人脸框标注
02_swap.jpg     InSwapper 全员替换原始结果
03_blend.jpg    颜色/光照匹配 + 椭圆羽化
04_restore.jpg  可选人脸修复（GFPGAN/USM 兜底）
05_final.jpg    最终输出
comparison.jpg  来源 | 目标 | 最终 对照
report.json     逐指标质评台账
```

链路顺序（与代码 `registry._swap/_blend/_restore/_evaluate` 一致）：
YuNet 检测 → ArcFace 身份特征 → 目标人脸检测 → InSwapper 推理 → 人脸区域融合 → 颜色匹配 → 边缘羽化 → 可选修复 → 质量评估 → 导出。

`case_02_largest_only/final.jpg`：只换最大脸（1 脸），其余人脸保持不变。

## 四、六维质量（`report.json`）

| 维度 | 指标 | 取值 | 判读 |
| --- | --- | --- | --- |
| 身份 | identity_best / avg | 0.752 / 0.660 | 最佳脸相似度达标 |
| 五官结构 | structure（质评子项） | 1.0 | 通过 |
| 边缘 | edge_stop / blended_ratio | 0.853 / 0.186 | 边缘改动集中在人脸区，未外溢 |
| 光照/肤色 | color_delta_e / color_score | 5.72 / 0.78 | 色差在可接受范围 |
| 清晰度 | sharpness | 126.8 | 通过 |
| 遮挡 | occlusion_ratio | 0.0 | 无遮挡 |
| 综合 | quality_grade / verdict | A / pass | 质量达标 |

> 限制：六维评分来自内置质评器（ArcFace 相似度 + 清晰度 + 边缘梯度 + 遮挡 + 表情）。额头/发际线/眉/眼/鼻翼/嘴角/下巴/脸颊/耳旁/遮挡交界等局部细节，需在多姿态样本上人工对照；本轮单群像样本不足以覆盖全部局部，未逐项出具局部结论。

## 五、失败处理（`failure_cases`）

| 用例 | 行为 | 结论 |
| --- | --- | --- |
| 无来源脸 | 服务层 `EngineError`：来源照片里没有找到可用的人脸 | 拒绝 |
| 来源文件缺失 | `ValueError`：无法读取来源图片 | 拒绝 |
| 来源损坏 | `ValueError`：无法读取来源图片 | 拒绝 |
| 无目标脸 | 服务层返回未替换图 `faces=0`；作业层 `jobs.py:183` 对 `n<=0` 抛错拒绝 | 端到端拒绝 |
| 目标文件缺失 | `ValueError`：无法读取目标图片 | 拒绝 |
| 既有成果 | 失败调用前后，已导出的 `prior_artifact.jpg` 未被改写 | 保持完整 |

## 六、未覆盖 / 残留

- NOT RUN：侧脸/俯仰/眼镜/遮挡/模糊/极小脸/无人脸等姿态样本；外网 CDN 素材下载与多人物素材对照。
- 服务层 `ImageService.swap_faces` 对“无目标脸”返回 `faces=0` 未替换图（未抛异常），拒绝发生在作业层 `_run_image`；属纵深防御层级，建议后续在服务层也补一条“faces=0 即报错”的守卫。
- 本机为 CPU 推理，未做真机打包后的图片链路复验。
