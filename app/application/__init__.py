"""业务服务层：为 UI 提供统一的业务入口，封装 core/engines/pipeline 的实际能力。

设计原则：
- 每个服务只负责一个业务域（图片、视频、实时、项目、成果）。
- 服务之间不直接调用 UI 类，只通过数据对象和信号通信。
- 所有对外方法返回标准 dict，便于 UI 层统一处理进度和结果。
"""
from __future__ import annotations

from .service_container import ServiceContainer, service_container

__all__ = ["ServiceContainer", "service_container"]
