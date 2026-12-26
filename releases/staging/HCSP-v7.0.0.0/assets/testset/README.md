# v6.2.1 多条件回归素材库

由 `python -m tools.make_test_assets` 从 `assets/demo/source_face.jpg` 确定性生成。

| 文件 | 条件 | 生成方式 |
| --- | --- | --- |
| frontal.jpg | 正脸基准 | 演示素材人脸外扩裁剪 |
| side_face.jpg | 侧脸 | 透视压缩一侧模拟偏转 |
| low_light.jpg | 低光照 | 伽马 2.4 + 0.62 亮度 |
| glasses.jpg | 眼镜 | 眼周深色镜框/镜片（鼻梁连续暗线） |
| occlusion.jpg | 遮挡 | 深蓝灰布料覆盖下半脸 |
| blur.jpg | 模糊 | 高斯模糊 sigma=3.6 |
| small_face.jpg | 小脸 | 宽高减半 |

`tools/selftest_v621.py` 会读取这些素材验证调度触发条件。
