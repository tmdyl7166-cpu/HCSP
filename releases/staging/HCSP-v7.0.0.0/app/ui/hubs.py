"""两大产品入口：智能合成工作台、成果与场景。

不复制旧页面、不删除能力：把原有页面作为同一入口内的标签页，
侧边栏从 11 项收敛到 4 项，完整流程不再需要来回切换导航。
"""
from __future__ import annotations

from PySide6.QtWidgets import QTabWidget, QVBoxLayout

from .common import Pill
from .pages import BasePage, page_header


class _HubPage(BasePage):
    def __init__(self, mw, pages: dict[str, object], title: str, subtitle: str,
                 badges: list[Pill] | None = None, parent=None):
        self._pages = pages
        self._title = title
        self._subtitle = subtitle
        self._badges = badges or []
        super().__init__(mw, parent)

    def build(self) -> None:
        # BasePage 已经装好了 self.v；若再 QVBoxLayout(self) 会变成孤儿布局，
        # 标签页不会显示（2026-12-10 真机发现，工作台首屏空白）。
        lay = self.v
        lay.setContentsMargins(12, 10, 12, 8)
        lay.setSpacing(8)
        lay.addWidget(page_header(self._title, self._subtitle, self._badges))
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        for key, page in self._pages.items():
            title = getattr(page, "PAGE_TITLE", None) or {
                "ai": "一键处理", "sources": "来源素材", "targets": "目标素材",
                "persons": "人物管理", "workspace": "合成与预览", "tasks": "任务队列",
                "outputs": "输出历史", "scenes": "场景管理", "camera": "实时摄像头",
            }.get(key, key)
            self.tabs.addTab(page, title)
        lay.addWidget(self.tabs, 1)

    def show_page(self, key: str) -> None:
        page = self._pages.get(key)
        if page is not None:
            self.tabs.setCurrentWidget(page)

    def current_key(self) -> str:
        page = self.tabs.currentWidget()
        return next((k for k, p in self._pages.items() if p is page), "")

    def refresh(self) -> None:
        for page in self._pages.values():
            refresh = getattr(page, "refresh", None)
            if callable(refresh):
                refresh()


class WorkbenchPage(_HubPage):
    PAGE_TITLE = "智能合成工作台"


class ResultsPage(_HubPage):
    PAGE_TITLE = "成果与场景"
