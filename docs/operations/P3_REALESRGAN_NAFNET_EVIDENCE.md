# P3 证据报告：Real-ESRGAN（P3-A）与 NAFNet（P3-B）分别接入与验证

> 阶段：P3（2026-12-30）｜执行者：AI｜对应记录：OP-0055
> 原则：两个工具**分别实施、分别测试、分别取证**，不合并成一条无法定位问题的处理链。
> 结论来源只有本机真实权重 + 真实 CPU 推理 + 真实图片；没有 Mock，也不把形状校验当语义验证。

## 0. 结论速览

| 工具 | 真实权重 | CPU 真实推理 | 实际链路调用 | 失败回退 | 独立画质证据 | 自检 |
|---|---|---|---|---|---|---|
| Real-ESRGAN（P3-A） | ✅ 67,051,650 B / SHA256 一致 / BSD-3-Clause | ✅ 256×256→1024×1024 23.4 s | ✅ `app/core/upscaler.py` 优先工具权重（产品入口 `assistant.py` 调度器门控） | ✅ Lanczos，`ai=False` | ✅ GT/Lanczos/ESRGAN 三联 + 面部 4× + 产品图 | 15/15 PASS |
| NAFNet（P3-B） | ✅ 117,085,438 B / SHA256 一致 / MIT | ✅ 256×256 σ25 去噪 1.0–2.3 s | ✅ `registry._restore` 在检测前整图降噪（`denoise` 字段落结果） | ✅ 原图不降噪，修复照常 | ✅ 干净/噪声/混合/全强度四联 + 面部 3× + 开/关产品图 | 21/21 PASS |

已知限制（如实记录，不在 P3 范围内修复）：

- Real-ESRGAN 对真值的 PSNR 低于 Lanczos（33.14 vs 37.68 dB）——GAN 类模型以感知质量换插值保真度，不是缺陷；细节能量 5.1× 于 Lanczos。
- NAFNet 是 SIDD 去噪模型，**不支持去模糊**：9×9 均匀模糊后锐度 251→163（-35%）。
- NAFNet 混合 0.5 后仍有残余噪声（高频 std 8.9，干净图 5.3），身份余弦相对干净图 0.706（噪声基线 0.731）。
- P2 的 MODNet 发丝细节不足保持为已知限制，未在 P3 中扩大范围处理。

## 1. P3-A：Real-ESRGAN 超分

### 1.1 权重与许可

| 项 | 实测 |
|---|---|
| 落位 | `C:\Users\Y\AppData\Local\HCSP\Tools\upscaler\RealESRGAN_x4plus.onnx` |
| 体积 | 67,051,650 B（与清单锁定一致） |
| SHA256 | `4851ec156207d271…9291`（与锁定一致，逐字节实测） |
| 许可 | BSD-3-Clause，`license_commercial=ok`，无授权门禁 |
| 状态 | READY（真实下载 + 语义探活均通过） |

### 1.2 真实 IO 与 CPU 推理

- 输入 `input: float32 ['batch',3,'height','width']`（动态轴）；输出固定 4×。
- 256×256 → 1024×1024：23,450 ms；64×64 → 256×256：1,083 ms；产品入口 150×150 ×2：5,285 ms。
- 进程私有内存峰值：975 MB（< 2500 MB 门槛）。

### 1.3 分块与接缝

`upscale(tile, overlap)` 重叠区按权重平均。对比 tile=128/overlap=32 与整块 tile=512/overlap=0：

- 接缝处平均绝对差 **0.34**，块内平均 **0.39**，最大差 3/255 —— 无可定位的拼接缝。
- 该参数化同时支撑大图内存控制（默认 tile=256/overlap=32）。

### 1.4 画质（真实人像 256×256 GT）

| 指标 | Real-ESRGAN | Lanczos |
|---|---|---|
| PSNR vs GT（128→256） | 33.14 dB | 37.68 dB |
| 细节（Laplacian 方差） | 3,619 | 714 |

视觉证据：`reports/p3_realesrgan/compare_gt_lanczos_esrgan.jpg`（左 GT / 中 Lanczos / 右 Real-ESRGAN），面部特写 `compare_face_zoom.jpg`：ESRGAN 皮肤纹理、牙齿与发缘更清晰；Lanczos 边缘干净但细节糊。身份余弦相对 GT 0.9012（>0.90 可接受）。

### 1.5 产品链与回退

- `upscaler.status()` → `backend="realesrgan", source="tool"`；`upscaler.upscale()` 真实产出 `realesrgan` 结果图（`product_upscale_x2.jpg`）。
- 权重不可用/推理失败 → `backend="lanczos", ai=False, fallback=True`，`note` 明写“非 AI 超分”。

## 2. P3-B：NAFNet 降噪

### 2.1 权重与许可

| 项 | 实测 |
|---|---|
| 落位 | `C:\Users\Y\AppData\Local\HCSP\Tools\nafnet\nafnet_sidd_w32.onnx` |
| 体积 | 117,085,438 B（与锁定一致） |
| SHA256 | `092dc37894ee36f3…4647a`（与锁定一致） |
| 许可 | MIT（NAFNet 官方），`license_commercial=ok`，无门禁 |

### 2.2 真实 IO 与 CPU 推理

- 输入 `input: float32 [1,3,'h','w']`（batch 固定 1，HW 动态），输出同尺寸。
- 256×256：混合 0.5 约 2,320 ms、全强度约 1,027 ms（首调含会话 5.2 s）。
- `_pad` 按 32 对齐；>512 图整图失败时按 512/32 重叠分块（代码路径，本轮未触发）。

### 2.3 降噪效果（σ=25，固定种子 20261230）

| 指标 | 数值 |
|---|---|
| PSNR（干净 vs 噪声） | 20.50 dB |
| PSNR（干净 vs 混合 0.5） | 25.48 dB（+4.99） |
| 高通噪声 std | 15.61 → 8.91 |
| 结构相关性（Sobel 幅值） | 0.798 → 0.898 |
| 细节能量（Laplacian 方差，相对干净 1837） | 混合 7001（含残余噪声，口径不可直接比）/ 全强度 803（44%） |

### 2.4 过度平滑与身份特征

- 全强度：身份余弦 0.565（相对干净），细节只剩 44%，且视觉上出现偏色（见 `compare_face_zoom.jpg` 最右）→ **不作为默认**。
- 混合 0.5：身份余弦 0.706（噪声图 0.731），PSNR/结构均改善 → 作为默认 `restore_nafnet_strength=0.5`。
- 结论：必须混合使用；默认开关 `restore_nafnet=True`，工具未装时无行为变化。

### 2.5 修复链真实接入

- `restore_faces` 结果新增 `denoise={backend:"nafnet", strength:0.5, ms:3749}`，`note` 标注“NAFNet 前置降噪（强度 0.50）”，同次修复 14,018 ms、修复 1 张脸、回退 0。
- 关闭 `restore_nafnet` → `backend="none"`，修复照常（1 张脸）。
- 开/关降噪的修复输出平均差 > 0.5（证明不是只加字段不生效）。
- 模拟权重缺失 → 修复仍完成（1 张脸），`reason="NAFNet 未安装或未探活通过"`。

### 2.6 去模糊实测（如实记录）

9×9 均匀模糊：锐度 251 → NAFNet 163（**-35%**）。SIDD 去噪模型不具备去模糊能力，模糊恢复仍由 GFPGAN/USM 路径承担；该结论写入工具台账 §9 已知限制。

## 3. 复现命令

```powershell
D:\A\HCSP\.venv-build\Scripts\python.exe -X utf8 tools/verification/p3_realesrgan_check.py
D:\A\HCSP\.venv-build\Scripts\python.exe -X utf8 tools/verification/p3_nafnet_check.py
D:\A\HCSP\.venv-build\Scripts\python.exe -X utf8 -m unittest tests.tools.test_realesrgan_backend tests.tools.test_nafnet_backend
D:\A\HCSP\.venv-build\Scripts\python.exe -X utf8 -m tools.quality_gates.verify_tool_contracts
```

两个验收脚本只读真实权重与 `assets/` 素材，输出到各自 `reports/p3_*/`，失败即以非 0 退出。

## 4. 产物清单

| 路径 | 说明 |
|---|---|
| `reports/p3_realesrgan/report.json` / `summary.md` | 15 项检查逐条结果、耗时、内存、接缝与画质数据 |
| `reports/p3_realesrgan/compare_gt_lanczos_esrgan.jpg` | GT / Lanczos / Real-ESRGAN 三联 |
| `reports/p3_realesrgan/compare_face_zoom.jpg` | 面部 4× 细节特写 |
| `reports/p3_realesrgan/product_upscale_x2.jpg` | 产品入口真实 2× 输出 |
| `reports/p3_realesrgan/native_input_256.jpg` / `lowres_input_128.jpg` | 输入对照 |
| `reports/p3_nafnet/report.json` / `summary.md` | 21 项检查逐条结果 + 已知限制 |
| `reports/p3_nafnet/compare_clean_noisy_denoise.jpg` | 干净 / σ25 噪声 / 混合 0.5 / 全强度 四联 |
| `reports/p3_nafnet/compare_face_zoom.jpg` | 面部 3× 平滑差异特写 |
| `reports/p3_nafnet/product_restore_on.jpg` / `product_restore_off.jpg` | 修复链开/关真实输出 |
| `tests/tools/test_realesrgan_backend.py` | 8 用例：权重锁/接缝/回退/倍率二次缩放 |
| `tests/tools/test_nafnet_backend.py` | 11 用例：权重锁/混合/32 对齐/三种回退/结果字段 |
| `tools/verification/p3_realesrgan_check.py` | P3-A 一键真实验收 |
| `tools/verification/p3_nafnet_check.py` | P3-B 一键真实验收 |
