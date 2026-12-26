"""服务容器：统一管理所有业务服务的生命周期与依赖注入。

设计目标：
- 避免循环依赖：所有服务通过容器获取依赖，不直接互相 import 实现。
- 延迟初始化：服务在首次使用时才创建，避免启动时一次性加载所有模型。
- 统一关闭：程序退出时按依赖逆序释放所有服务资源。
"""
from __future__ import annotations

from typing import Optional

from app.core.paths import APP_ROOT
from app.core.settings import settings
from app.core.job_scheduler import JobScheduler
from app.core.resources import VramMonitor

from .image_service import ImageService
from .video_service import VideoService
from .realtime_service import RealtimeService
from .project_service import ProjectService
from .artifact_service import ArtifactService


class ServiceContainer:
    """业务服务容器，单例模式。"""

    _instance: Optional["ServiceContainer"] = None

    def __new__(cls) -> "ServiceContainer":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        self._initialized = True

        self._scheduler: Optional[JobScheduler] = None
        self._image_service: Optional[ImageService] = None
        self._video_service: Optional[VideoService] = None
        self._realtime_service: Optional[RealtimeService] = None
        self._project_service: Optional[ProjectService] = None
        self._artifact_service: Optional[ArtifactService] = None
        self._shutdown_done: bool = False

    # ------------------------------------------------------------------
    # 基础设施
    # ------------------------------------------------------------------
    @property
    def scheduler(self) -> JobScheduler:
        if self._scheduler is None:
            self._scheduler = JobScheduler()
        return self._scheduler

    # ------------------------------------------------------------------
    # 业务服务
    # ------------------------------------------------------------------
    @property
    def image_service(self) -> ImageService:
        if self._image_service is None:
            self._image_service = ImageService(container=self)
        return self._image_service

    @property
    def video_service(self) -> VideoService:
        if self._video_service is None:
            self._video_service = VideoService(container=self)
        return self._video_service

    @property
    def realtime_service(self) -> RealtimeService:
        if self._realtime_service is None:
            self._realtime_service = RealtimeService(container=self)
        return self._realtime_service

    @property
    def project_service(self) -> ProjectService:
        if self._project_service is None:
            self._project_service = ProjectService(container=self)
        return self._project_service

    @property
    def artifact_service(self) -> ArtifactService:
        if self._artifact_service is None:
            self._artifact_service = ArtifactService(container=self)
        return self._artifact_service

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        """按依赖逆序释放所有服务资源。程序退出前调用（幂等）。"""
        if getattr(self, "_shutdown_done", False):
            return
        self._shutdown_done = True
        # 先停止实时服务（可能占用摄像头）
        if self._realtime_service is not None:
            try:
                self._realtime_service.shutdown()
            except Exception:
                pass
        # 停止任务调度器
        if self._scheduler is not None:
            try:
                self._scheduler.shutdown()
            except Exception:
                pass
        # 关闭项目与成果服务
        for svc in (self._project_service, self._artifact_service):
            if svc is not None:
                try:
                    if hasattr(svc, "shutdown"):
                        svc.shutdown()
                except Exception:
                    pass
        # 关闭图片与视频服务（若已创建）
        for svc in (self._image_service, self._video_service):
            if svc is not None:
                try:
                    if hasattr(svc, "shutdown"):
                        svc.shutdown()
                except Exception:
                    pass


service_container = ServiceContainer()  # 延迟创建由主程序在授权后进行，这里提前创建单例以支持导入
