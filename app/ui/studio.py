"""工作台页面外壳：左输入栏 + 中央主舞台 + 固定操作条。

设计约束：
- 只有左栏内部滚动；主舞台始终优先占用高度，避免 2:3 画框被压成缩略图；
- 窄屏只调整布局方向与栏宽，不重建控件、不移动父子关系（信号与状态保持）；
- 所有背景由 objectName + 全局 QSS 负责，容器上不调用 widget 级 setStyleSheet。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QBoxLayout, QFrame, QHBoxLayout, QScrollArea, QSizePolicy, QTabWidget,
    QVBoxLayout, QWidget,
)

from . import layout_tokens as T


def rail_host(spacing: int = T.CARD_GAP) -> tuple[QWidget, QVBoxLayout]:
    """创建一个透明左栏容器；内容超出时由 StudioShell 的滚动区承接。"""
    host = QWidget()
    host.setObjectName("StudioRailBody")
    lay = QVBoxLayout(host)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    return host, lay


class StudioActionBar(QFrame):
    """底部常驻操作条：主操作永远完整可见，不随左栏滚动。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StudioAction")
        self.setMinimumHeight(T.STUDIO_ACTION_H)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(T.SPACE_L, T.SPACE_S, T.SPACE_L, T.SPACE_S)
        self.box.setSpacing(T.SPACE_XS)
        self.row = QHBoxLayout()
        self.row.setSpacing(T.SPACE_S)
        self.box.addLayout(self.row)

    def add(self, widget: QWidget, stretch: int = 0) -> None:
        self.row.addWidget(widget, stretch)

    def add_layout(self, layout, stretch: int = 0) -> None:
        self.row.addLayout(layout, stretch)

    def add_stretch(self, stretch: int = 1) -> None:
        self.row.addStretch(stretch)


class StagePanel(QFrame):
    """主舞台容器：可选标题行 + 标签页 + 可选底部信息区。

    标签页只负责承载画面控件；调用方保留所有画面控件引用，不改变原有信号。
    """

    def __init__(self, tabs: list[tuple[str, QWidget]], *,
                 title: str = "", subtitle: str = "",
                 footer: QWidget | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StudioStage")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        v = QVBoxLayout(self)
        v.setContentsMargins(T.SPACE_M, T.SPACE_M, T.SPACE_M, T.SPACE_M)
        v.setSpacing(T.SPACE_S)

        self.head = QWidget()
        hv = QVBoxLayout(self.head)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(2)
        if title:
            from .common import label
            hv.addWidget(label(title, "CardTitle"))
        if subtitle:
            from .common import label
            hv.addWidget(label(subtitle, "Muted2", wrap=True))
        self.head.setVisible(bool(title or subtitle))
        v.addWidget(self.head)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        for name, widget in tabs:
            page = QWidget()
            pl = QVBoxLayout(page)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.setSpacing(0)
            pl.addWidget(widget)
            self.tabs.addTab(page, name)
        v.addWidget(self.tabs, 1)

        self.footer = footer
        if footer is not None:
            v.addWidget(footer)
        self.setMinimumSize(T.STUDIO_STAGE_MIN_W, T.STUDIO_STAGE_MIN_H - 48)


class StudioShell(QWidget):
    """页面级三区布局：标题 + (输入栏 | 舞台) + 操作条。

    宽度断点按页面可用宽度计算：
    - >= 1080：左栏 360；
    - 860~1079：左栏 320；
    - < 860：舞台在上、输入栏在下（输入栏内部滚动，最大 240 高）。
    """

    def __init__(self, header: QWidget, rail: QWidget, stage: QWidget,
                 actionbar: QWidget | None = None, *,
                 rail_width: int = T.STUDIO_RAIL_W,
                 rail_min_width: int = T.STUDIO_RAIL_MIN_W,
                 stage_min_width: int = T.STUDIO_STAGE_MIN_W,
                 stage_min_height: int = T.STUDIO_STAGE_MIN_H,
                 right: QWidget | None = None,
                 right_width: int = T.STUDIO_RIGHT_W,
                 right_min_width: int = T.STUDIO_RIGHT_MIN_W,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StudioShell")
        self._rail_width = max(T.STUDIO_RAIL_MIN_W, int(rail_width))
        self._rail_min_width = max(200, int(rail_min_width))
        self._stage_min_width = max(200, int(stage_min_width))
        self._stage_min_height = max(200, int(stage_min_height))
        self._right_width = max(260, int(right_width))
        self._right_min_width = max(240, int(right_min_width))
        self._compact: bool | None = None
        self._three_col = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(header)

        self.rail = rail
        self.rail_scroll = QScrollArea()
        self.rail_scroll.setObjectName("StudioRail")
        self.rail_scroll.setWidgetResizable(True)
        self.rail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.rail_scroll.setWidget(rail)
        for w in (self.rail_scroll, self.rail_scroll.viewport()):
            w.setAutoFillBackground(False)

        self.stage = stage
        self.stage.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._body = QWidget()
        self._body.setObjectName("StudioBody")
        self._body_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self._body)
        self._body_layout.setContentsMargins(T.PAGE_MARGIN_L, T.PAGE_MARGIN_T,
                                             T.PAGE_MARGIN_R, T.PAGE_MARGIN_B)
        self._body_layout.setSpacing(T.PAGE_GAP)
        # v6.0.1：可选右侧控制栏（AI 页：做图 AI 选择 + 生成方案反馈）
        self.right_scroll: QScrollArea | None = None
        self.right_host: QWidget | None = None
        self.right_lay = None
        if right is not None:
            # v6.0.1：右栏由 StudioShell 创建宿主 + 布局；页面把内容控件挂到 right_lay
            self.right_host = QWidget()
            self.right_host.setObjectName("StudioRailBody")
            self.right_host.setAutoFillBackground(False)
            self.right_lay = QVBoxLayout(self.right_host)
            self.right_lay.setContentsMargins(0, 0, 0, 0)
            self.right_lay.setSpacing(T.CARD_GAP)
            self.right_lay.addWidget(right)
            self.right_scroll = QScrollArea()
            self.right_scroll.setObjectName("StudioRight")
            self.right_scroll.setWidgetResizable(True)
            self.right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.right_scroll.setFrameShape(QFrame.Shape.NoFrame)
            self.right_scroll.setWidget(self.right_host)
            for w in (self.right_scroll, self.right_scroll.viewport()):
                w.setAutoFillBackground(False)
        self._body_layout.addWidget(self.rail_scroll, 0)
        self._body_layout.addWidget(self.stage, 1)
        if self.right_scroll is not None:
            self._body_layout.addWidget(self.right_scroll, 0)
        self.right_scroll_ref = self.right_scroll

        self.scroll = QScrollArea()
        self.scroll.setObjectName("StudioScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidget(self._body)
        for w in (self.scroll, self.scroll.viewport(), self._body):
            w.setAutoFillBackground(False)
        root.addWidget(self.scroll, 1)

        self.actionbar = actionbar
        if actionbar is not None:
            root.addWidget(actionbar)

        self.setMinimumWidth(0)
        self._apply_mode(False)

    def _available_width(self) -> int:
        try:
            return max(self.width(), self.scroll.viewport().width())
        except Exception:
            return self.width()

    def _apply_mode(self, compact: bool) -> None:
        """应用断点；同一断点内窗口继续变宽时也要把左栏从 320 调到 360。"""
        changed = self._compact != compact
        self._compact = compact
        avail = self._available_width()
        three = (not compact) and self.right_scroll is not None and avail >= T.STUDIO_THREE_COL_W
        self._three_col = bool(three)
        if compact:
            if changed:
                self._body_layout.setDirection(QBoxLayout.Direction.TopToBottom)
            self.rail_scroll.setMinimumWidth(0)
            self.rail_scroll.setMaximumWidth(16777215)
            self.rail_scroll.setMinimumHeight(0)
            self.rail_scroll.setMaximumHeight(T.STUDIO_RAIL_COMPACT_H)
            self.stage.setMinimumSize(0, min(self._stage_min_height, 300))
        else:
            if changed:
                self._body_layout.setDirection(QBoxLayout.Direction.LeftToRight)
            width = (self._rail_width if avail >= T.STUDIO_WIDE_W
                     else self._rail_min_width)
            if three and avail < T.STUDIO_WIDE_W:
                # 三栏 + 中等宽度：左栏略收窄（300），把空间让给 2:3 画布
                width = max(280, width - 20)
            self.rail_scroll.setMinimumWidth(width)
            self.rail_scroll.setMaximumWidth(width)
            self.rail_scroll.setMinimumHeight(0)
            self.rail_scroll.setMaximumHeight(16777215)
            self.stage.setMinimumSize(self._stage_min_width, self._stage_min_height)
        if three:
            # 三栏时画布列可以略窄于默认两栏最小宽，保证 1020 宽以上不裁切
            self.stage.setMinimumSize(min(self._stage_min_width, 360), self._stage_min_height)
        if self.right_scroll is not None:
            self.right_scroll.setVisible(bool(three))
            if three:
                rw = (self._right_width if avail >= T.STUDIO_WIDE_W + 160
                      else self._right_min_width)
                self.right_scroll.setMinimumWidth(rw)
                self.right_scroll.setMaximumWidth(rw)
                self.right_scroll.setMinimumHeight(0)
                self.right_scroll.setMaximumHeight(16777215)
            else:
                self.right_scroll.setMinimumWidth(0)
                self.right_scroll.setMaximumWidth(0)
        if changed:
            self._body_layout.setStretch(0, 0)
            self._body_layout.setStretch(1, 1)
            if self.right_scroll is not None:
                self._body_layout.setStretch(2, 0)
            self._body_layout.invalidate()

    def set_compact(self, compact: bool) -> None:
        self._apply_mode(bool(compact))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply_mode(self._available_width() < T.STUDIO_BREAKPOINT_W)

    @property
    def compact(self) -> bool:
        return bool(self._compact)

    @property
    def three_col(self) -> bool:
        return bool(self._three_col)

    def available_width(self) -> int:
        return self._available_width()
