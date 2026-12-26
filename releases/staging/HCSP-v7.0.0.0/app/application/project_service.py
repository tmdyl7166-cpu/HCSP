"""项目服务：封装项目创建、打开、保存、删除、复制、归档、恢复等能力。

对外提供统一的项目管理入口，供 UI 层和 AI 工作台调用。
底层复用 app/core/project.py 的项目数据模型与磁盘持久化能力。
"""
from __future__ import annotations

from typing import Any

from app.core.project import Project, Scene, create_project, load_project, new_id
from app.core.paths import PROJECTS_DIR
from app.core.job_scheduler import JobScheduler


class ProjectService:
    """项目管理业务服务。"""

    def __init__(self, container=None) -> None:
        self._container = container
        self._scheduler: JobScheduler | None = None
        self._current_project: Project | None = None

    @property
    def scheduler(self) -> JobScheduler:
        if self._scheduler is None:
            self._scheduler = (
                self._container.scheduler if self._container else JobScheduler()
            )
        return self._scheduler

    @property
    def current_project(self) -> Project | None:
        return self._current_project

    # ------------------------------------------------------------------
    # 项目 CRUD
    # ------------------------------------------------------------------
    def create_project(self, name: str) -> Project:
        """新建项目并落盘基础目录结构。"""
        prj = create_project(name=name, parent=PROJECTS_DIR)
        self._current_project = prj
        return prj

    def open_project(self, path: str) -> Project:
        """打开已有项目。"""
        prj = load_project(path)
        self._current_project = prj
        return prj

    def save_project(self, project: Project | None = None) -> bool:
        """保存项目到磁盘。"""
        prj = project or self._current_project
        if prj is None:
            return False
        return prj.save()

    def close_project(self) -> None:
        """关闭当前项目（不删除磁盘数据）。"""
        self._current_project = None

    def delete_project(self, project: Project, confirm: bool = False) -> bool:
        """删除项目（需确认，避免误删用户数据）。"""
        if not confirm:
            return False
        try:
            import shutil

            if project.root.exists():
                shutil.rmtree(project.root, ignore_errors=True)
            if self._current_project is project:
                self._current_project = None
            return True
        except Exception:
            return False

    def duplicate_project(self, project: Project, new_name: str) -> Project | None:
        """复制项目。"""
        try:
            import shutil
            from app.core.paths import PROJECTS_DIR

            dst_root = PROJECTS_DIR / new_name
            if dst_root.exists():
                return None
            shutil.copytree(project.root, dst_root)
            prj = load_project(str(dst_root))
            prj.name = new_name
            prj.save()
            return prj
        except Exception:
            return None

    # ------------------------------------------------------------------
    # 场景管理
    # ------------------------------------------------------------------
    def add_scene(self, project: Project, name: str, mode: str = "video") -> Scene:
        """为项目添加场景。"""
        scene = project.add_scene(name=name, mode=mode)
        project.save()
        return scene

    def delete_scene(self, project: Project, scene_id: str) -> bool:
        """删除场景。"""
        ok = project.delete_scene(scene_id)
        if ok:
            project.save()
        return ok

    def set_active_scene(self, project: Project, scene_id: str) -> bool:
        """设置当前活跃场景。"""
        if project.scene(scene_id) is None:
            return False
        project.active_scene = scene_id
        project.save()
        return True

    # ------------------------------------------------------------------
    # 素材管理
    # ------------------------------------------------------------------
    def add_source(self, project: Project, source_info: dict[str, Any]) -> str:
        """向项目添加来源素材，返回素材 ID。"""
        source_id = source_info.get("id") or new_id("src")
        project.sources.append(source_info)
        project.save()
        return source_id

    def add_target(self, project: Project, target_info: dict[str, Any]) -> str:
        """向项目添加目标素材，返回素材 ID。"""
        target_id = target_info.get("id") or new_id("tgt")
        project.targets.append(target_info)
        project.save()
        return target_id
