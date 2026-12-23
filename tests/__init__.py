"""HCSP 测试包。

目录划分：
- unit/      单元测试：不依赖 UI、模型文件、网络，纯逻辑验证
- integration/ 集成测试：多模块协作，可能依赖测试素材
- gui/       GUI 测试：离屏渲染、页面布局、交互
- media/     媒体处理测试：图片/视频读写、编解码
- model/     模型测试：加载、推理、哈希校验
- api/       API 测试：服务商适配器、密钥管理、连接测试
- acceptance/ 验收测试：端到端场景，与最终落地声明对齐
"""
from __future__ import annotations

__all__ = []
