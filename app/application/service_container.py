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
from app.core.error_log import note_swallowed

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
        """按依赖逆序释放所有服务资源。程序退出前调用。"""
        # 先停止实时服务（可能占用摄像头）
        if self._realtime_service is not None:
            try:
                self._realtime_service.shutdown()
            except Exception as exc:
                note_swallowed("app/application/service_container.py:shutdown.realtime", exc)
        # 停止任务调度器
        if self._scheduler is not None:
            try:
                self._scheduler.shutdown()
            except Exception as exc:
                note_swallowed("app/application/service_container.py:shutdown.scheduler", exc)
        # 释放换脸引擎持有的 ORT 会话，让 ModelManager 卸载全部已加载模型；
        # 调度器已停、不再有 worker 使用会话，此时回收最安全。
        try:
            from app.engines import registry as _engine_registry
            eng = _engine_registry.engine()
            if hasattr(eng, "release_sessions"):
                eng.release_sessions()
        except Exception as exc:
            note_swallowed("app/application/service_container.py:shutdown.engine_sessions", exc)
        # 释放独立的人脸解析会话（BiSeNet）。
        try:
            from app.core import face_parsing
            face_parsing.release_session()
        except Exception as exc:
            note_swallowed("app/application/service_container.py:shutdown.face_parsing", exc)
        # 关闭项目与成果服务
        for svc in (self._project_service, self._artifact_service):
            if svc is not None:
                try:
                    svc.shutdown()
                except Exception as exc:
                    note_swallowed("app/application/service_container.py:shutdown.service", exc)


service_container = ServiceContainer()  # 延迟创建由主程序在授权后进行，这里提前创建单例以支持导入
