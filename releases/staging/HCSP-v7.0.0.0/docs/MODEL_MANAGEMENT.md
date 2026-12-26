# 模型管理说明 (MODEL_MANAGEMENT.md)

**版本**：v6.3.2.1  
**基线**：逻辑设计说明书.md §六、最终落地声明.md §三

## 一、模型状态定义

模型中心必须成为整个项目的模型生命周期管理系统。模型状态不能只有“已安装”和“未安装”，而应使用以下状态：

| 状态 | 判定标准 |
|------|----------|
| `not_downloaded` | 文件不存在 |
| `downloading` | 下载中 |
| `downloaded` | 下载完成，但未校验 |
| `verified` | 哈希检查通过 |
| `installed` | 已正确安装 |
| `loading` | 正在加载 |
| `loaded` | 推理引擎加载成功 |
| `testing` | 正在执行实际测试 |
| `ready` | 测试推理通过，可用于正式任务 |
| `failed` | 下载、安装或加载失败 |
| `unloaded` | 已卸载 |

**只有 `ready` 才应该标记为可用于正式任务。**

## 二、基础模型清单

| 模型 | 作用 | 说明 |
|------|------|------|
| YuNet | 人脸检测 | 轻量人脸定位，提供可靠的人脸框 |
| ArcFace | 人脸身份特征 | 提取身份特征向量，支持身份相似度比较 |
| Inswapper | 人脸交换 | 核心换脸模型 |
| GFPGAN | 人脸修复 | 可选增强，修复人脸细节 |
| CodeFormer | 人脸修复 | 可选增强 |
| Real-ESRGAN | 超分辨率 | 可选增强 |
| SAM2 | 精细分割 | 可选能力 |

下载完成、安装完成、加载成功、推理成功是四个不同的环节，任何一个环节失败都不能显示整个模型完全可用。

## 三、模型实际加载流程

```
获取模型清单 → 检查下载地址 → 下载模型 → 计算 SHA256 → 验证来源 →
移至正式模型目录 → 加载 ONNX/PyTorch → 检查输入输出规格 →
选择 CPU/GPU Provider → 执行真实测试推理 → 检查输出张量 → 标记 READY
```

## 四、模型目录结构

```
Models/
├── detection/      # 检测模型（YuNet 等）
├── recognition/    # 识别模型（ArcFace 等）
├── swap/           # 换脸模型（inswapper 等）
├── restore/        # 修复模型（GFPGAN 等）
├── enhance/        # 增强模型（Real-ESRGAN 等）
├── generation/     # 生成模型（FLUX/Wan，用户按需下载）
└── external/       # 外部插件
```

## 五、关联文档

- [内置化与离线交付.md](deployment/内置化与离线交付.md)：随包模型清单、哈希、离线交付边界
- [本地模型预设与安装.md](user/本地模型预设与安装.md)：llama.cpp + Qwen3-VL-2B、作图 AI 预设
- [TOOL_REGISTRY.md](./TOOL_REGISTRY.md)：工具注册表说明
- [最终落地声明.md](../最终落地声明.md)：§三 AI 模型中心
