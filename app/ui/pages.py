"""左侧工作台各页面：概览 / 场景 / 来源 / 目标 / 人物。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..core import ai_presets, gpu, health, models
from ..core.faces import best_face
from ..core.project import Scene
from . import layout_tokens as T
from . import theme
from .common import (Card, EmptyState, MediaCard, PersonCard, Pill, StatTile,
                     label, thumbnail_pixmap)


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            # 先断开父级再排队销毁，避免动画期间旧控件残留叠在界面上
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


class PageHeader(QWidget):
    """统一页面头部：固定高度，标题 + 可选单行副标题 + 右侧操作/胶囊。

    高度由页面密度控制（44 / 40 / 36），致密模式隐藏副标题，避免长文把
    功能页的垂直空间吃掉。
    """

    def __init__(self, title: str, subtitle: str = "",
                 actions: list | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("PageHeader")
        self._subtitle_text = str(subtitle or "")
        self._sub_visible_pref = True
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(T.SPACE_S)
        self.title_label = label(title, "PageTitle")
        row.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch(1)
        for b in actions or []:
            if b is not None:
                row.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        v.addLayout(row)
        self.sub_label = None
        if self._subtitle_text:
            self.sub_label = label(self._subtitle_text, "PageSub", wrap=False)
            self.sub_label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                         QSizePolicy.Policy.Preferred)
            self.sub_label.setMinimumWidth(0)
            v.addWidget(self.sub_label)
        self.setFixedHeight(T.PAGE_HEAD_H)

    def apply_density(self, header_h: int, show_subtitle: bool) -> None:
        self.setFixedHeight(int(header_h))
        if self.sub_label is not None:
            self.sub_label.setVisible(bool(show_subtitle and self._subtitle_text))


def page_header(title: str, subtitle: str = "",
                actions: list[QPushButton] | None = None) -> QWidget:
    """兼容旧调用：返回带密度适配能力的 PageHeader。"""
    return PageHeader(title, subtitle, actions)


class AdaptiveGrid(QWidget):
    """自适应卡片网格：按自身宽度自动 1～max_cols 列，列数变化时只重排不重建。

    用于概览（2×2 等高卡片）与设置页两列排布；行高用 stretch 平均分配，
    保证同行卡片高度一致。
    """

    def __init__(self, min_card_w: int = 380, max_cols: int = 2,
                 gap: int = T.CARD_GAP, parent: QWidget | None = None):
        super().__init__(parent)
        self._min_w = max(120, int(min_card_w))
        self._max_cols = max(1, int(max_cols))
        self._gap = max(0, int(gap))
        self._items: list[QWidget] = []
        self._cols = 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(self._gap)
        self.grid.setVerticalSpacing(self._gap)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_items(self, items: list[QWidget]) -> None:
        self._items = [w for w in items if w is not None]
        self._cols = 0
        self._reflow()

    def _reflow(self) -> None:
        w = max(self.width(), 1)
        cols = max(1, min(self._max_cols,
                          (w + self._gap) // (self._min_w + self._gap)))
        if cols == self._cols:
            return
        for item in self._items:
            if self.grid.indexOf(item) >= 0:
                self.grid.removeWidget(item)
        self._cols = cols
        for i, item in enumerate(self._items):
            r, c = divmod(i, cols)
            self.grid.addWidget(item, r, c)
        for c in range(self._max_cols):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        rows = (len(self._items) + cols - 1) // cols if self._items else 0
        # 清掉旧行/列的 stretch，否则切到 2 列后原先 4 行留下的 stretch 会把空白留在底部
        for r in range(max(len(self._items), rows, 1)):
            self.grid.setRowStretch(r, 1 if r < rows else 0)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._reflow()


class _CenterHost(QWidget):
    """内容宿主：宽度上限内水平居中，窗口变窄时自动铺满（不用三分 stretch，避免被压窄）。

    注意：内层容器是手工定位的，没有 layout 帮我们传播尺寸变化。页面里的文字
    （状态、提示、按钮文字）经常在建好之后才写入，内容一变高，QScrollArea
    不会自己重新测量宿主，于是宿主停在旧高度，卡片被压到最小高度以下，
    QLayout 只能让子项互相重叠 —— 界面上就是“文字重影”。所以这里监听内层的
    LayoutRequest，内容需要多高就把宿主撑多高。
    """

    def __init__(self, max_width: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._max_width = max_width
        self._fitting = False
        self.inner = QWidget(self)
        self.inner.installEventFilter(self)

    # ---- 内容尺寸同步 ----
    def _content_height(self) -> int:
        """内容需要的高度：带有换行文字的页面要按当前宽度算 heightForWidth。"""
        lay = self.inner.layout()
        need = self.inner.minimumSizeHint().height()
        if lay is not None:
            need = max(need, lay.minimumSize().height())
            w = min(self.width(), self._max_width)
            if w > 0 and lay.hasHeightForWidth():
                hfw = lay.totalHeightForWidth(w)
                if hfw > 0:
                    need = max(need, hfw)
        return max(need, 0)

    def _fit(self) -> None:
        """把宿主撑到内容高度，再按居中规则摆放内层容器。"""
        if self._fitting:
            return
        self._fitting = True
        try:
            need = self._content_height()
            viewport = self.parentWidget()
            target = max(need, viewport.height() if viewport is not None else 0)
            if target != self.height() and self.width() > 0:
                self.resize(self.width(), target)
            if self.minimumHeight() != need:
                self.setMinimumHeight(need)
            w = min(self.width(), self._max_width)
            self.inner.setGeometry((self.width() - w) // 2, 0, w, max(self.height(), need))
        finally:
            self._fitting = False

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.inner and event.type() in (
                QEvent.Type.LayoutRequest, QEvent.Type.Resize):
            self._fit()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.inner.sizeHint()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        """页面可以被压窄（内容靠换行/滚动适配），避免窄窗口下整页被裁掉右侧。"""
        hint = self.inner.minimumSizeHint()
        return QSize(min(hint.width(), 640), hint.height())


class ColumnSwitcher:
    """宽屏两栏 / 窄屏单栏：只移动控件的布局归属，不重建控件（状态与信号都保留）。

    用法：
        cols = ColumnSwitcher(lay)              # lay 是 scroll_host() 返回的页面竖直布局
        cols.setup([source, target], [preview, out], left_stretch=3, right_stretch=4)
        # 页面 resizeEvent 里调用 cols.auto(self.width())
    """

    def __init__(self, host_layout: QVBoxLayout, min_width: int = 1000) -> None:
        self._host = host_layout
        self.min_width = min_width
        self.left = QVBoxLayout()
        self.left.setSpacing(T.CARD_GAP)
        self.right = QVBoxLayout()
        self.right.setSpacing(T.CARD_GAP)
        self.box = QHBoxLayout()
        self.box.setSpacing(T.CARD_GAP)
        self.box.addLayout(self.left, 1)
        self.box.addLayout(self.right, 1)
        self._left: list[QWidget] = []
        self._right: list[QWidget] = []
        self._two: bool | None = None
        self._stretch = (1, 1)

    def setup(self, left: list[QWidget], right: list[QWidget],
              left_stretch: int = 1, right_stretch: int = 1) -> None:
        self._left = list(left)
        self._right = list(right)
        self._stretch = (max(0, left_stretch), max(0, right_stretch))
        for w in self._left + self._right:
            w.setParent(None)
        self._two = None
        self._rebuild(True)
        self._host.addLayout(self.box)

    def setup_layouts(self, left_layout: QVBoxLayout, right_layout: QVBoxLayout,
                      left_stretch: int = 1, right_stretch: int = 1) -> None:
        """从两个已经填好控件的竖向布局接管（页面按惯性 addWidget 时最省改动）。"""
        def take(lay: QVBoxLayout) -> list[QWidget]:
            out: list[QWidget] = []
            while lay.count():
                item = lay.takeAt(0)
                w = item.widget()
                if w is not None:
                    out.append(w)
            return out
        self.setup(take(left_layout), take(right_layout), left_stretch, right_stretch)

    def _clear_tail(self) -> None:
        """清掉上一次追加的尾部弹簧，避免反复切换后弹簧堆积。"""
        for lay in (self.left, self.right):
            while lay.count():
                item = lay.itemAt(lay.count() - 1)
                if item is not None and item.spacerItem() is not None:
                    lay.takeAt(lay.count() - 1)
                else:
                    break

    def _rebuild(self, two: bool) -> None:
        for w in self._left + self._right:
            self.left.removeWidget(w)
            self.right.removeWidget(w)
        self._clear_tail()
        if two:
            for w in self._left:
                w.show()
                self.left.addWidget(w)
            for w in self._right:
                w.show()
                self.right.addWidget(w)
            self.left.addStretch(1)
            self.right.addStretch(1)
        else:
            for w in self._left + self._right:
                w.show()
                self.left.addWidget(w)
            self.left.addStretch(1)
        # 单栏时右列留空也要把宽度还给左列，否则卡片只占一半宽
        self.box.setStretch(0, self._stretch[0] or 1)
        self.box.setStretch(1, self._stretch[1] if two else 0)
        self._host.invalidate()

    def apply(self, two: bool) -> None:
        if self._two == two:
            return
        self._two = two
        self._rebuild(two)

    def min_two_width(self) -> int:
        """两栏排版真正需要的最小宽度（各列最宽卡片的 minimumSizeHint 之和）。"""
        lm = max((w.minimumSizeHint().width() for w in self._left), default=0)
        rm = max((w.minimumSizeHint().width() for w in self._right), default=0)
        return lm + rm + T.CARD_GAP

    def auto(self, width: int) -> None:
        # 除了设定阈值，还要确认两栏的最小宽度真的放得下：否则宁可用单栏，
        # 也不要把卡片压到 minimumSizeHint 以下（那就是文字重叠/重影的根源）。
        need = max(self.min_width, self.min_two_width())
        self.apply(width >= need)


def scroll_host() -> tuple[QScrollArea, QVBoxLayout]:
    """页面滚动容器：统一 24/20 外边距与 8pt 栅格，内容最宽 1180px 并居中。"""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    host = _CenterHost(T.CONTENT_MAX_W)
    lay = QVBoxLayout(host.inner)
    lay.setContentsMargins(T.PAGE_MARGIN_L, T.PAGE_MARGIN_T,
                           T.PAGE_MARGIN_R, T.PAGE_MARGIN_B)
    lay.setSpacing(T.PAGE_GAP)
    area.setWidget(host)
    # QScrollArea 会给内容 widget 打开 autoFillBackground，默认用 Fusion 的浅灰底，
    # 浅色标题压在浅底上就看不清。透明背景统一交给全局 QSS
    # （QScrollArea > QWidget > QWidget { background: transparent }）；
    # 千万不能在这里对宿主 widget 调 setStyleSheet("background: transparent")：
    # widget 级样式表会向所有子控件级联，把卡片、按钮、输入框的底色一起抹掉
    # （表现为主按钮只剩蓝框、深色字压在深色底上完全看不见）。
    for w in (host, host.inner, area.viewport()):
        w.setAutoFillBackground(False)
    return area, lay


class BasePage(QWidget):
    def __init__(self, mw, parent=None):
        super().__init__(parent)
        self.mw = mw
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(0, 0, 0, 0)
        self.v.setSpacing(0)
        self.build()

    def build(self) -> None:
        raise NotImplementedError

    def refresh(self) -> None:
        pass

    def apply_density(self, density: str) -> None:
        """按页面高度应用密度（默认空实现，功能页按需覆写）。"""
        pass

    def reset_scroll(self) -> None:
        """把页面内滚动条复位到顶部（默认空实现）。"""
        pass


class FitPage(BasePage):
    """整屏功能页：固定高度头部 + 弹性内容区，不使用页面级滚动。"""

    PAGE_TITLE_TEXT = ""
    PAGE_SUBTITLE_TEXT = ""

    def header_actions(self) -> list:
        return []

    def build(self) -> None:
        from .common import Card

        self.header = page_header(self.PAGE_TITLE_TEXT, self.PAGE_SUBTITLE_TEXT,
                                  self.header_actions())
        self.v.addWidget(self.header)
        self.body = QWidget()
        self.body.setObjectName("FitHost")
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(T.PAGE_MARGIN_L, T.PAGE_MARGIN_T,
                                         T.PAGE_MARGIN_R, T.PAGE_MARGIN_B)
        self.body_lay.setSpacing(T.PAGE_GAP)
        self.v.addWidget(self.body, 1)
        self.build_body()

    def build_body(self) -> None:
        raise NotImplementedError

    def apply_density(self, density: str) -> None:
        m = T.density_metrics(density)
        margin = int(m["margin"])
        self.body_lay.setContentsMargins(margin, margin, margin, margin)
        self.body_lay.setSpacing(int(m["gap"]))
        if hasattr(self, "header") and hasattr(self.header, "apply_density"):
            self.header.apply_density(m["header"], m["subtitle"])
        from .common import Card
        pad_v, pad_h = m["card_pad"]
        for card in self.findChildren(Card):
            card.apply_density(pad_v, pad_h, int(m["gap"]) // 2 or 6)


# ----------------------------------------------------------------------
class OverviewPage(FitPage):
    """只读概览：自检、模型工具、当前配置、AI 模型选择（2×2 等高卡片、无滚动）。"""

    PAGE_TITLE_TEXT = "项目概览"
    PAGE_SUBTITLE_TEXT = ""

    def build_body(self) -> None:
        from .common import ElidedLabel

        self.grid = AdaptiveGrid(min_card_w=380, max_cols=2, gap=T.CARD_GAP)

        self.health_card = Card("项目自检内容")
        tiles = QGridLayout()
        tiles.setHorizontalSpacing(T.SPACE_S)
        tiles.setVerticalSpacing(T.SPACE_S)
        self.tile_level = StatTile("总体状态", "检查中", "自检时间 —", compact=True)
        self.tile_cpu = StatTile("CPU 负载", "—", "— 核 · 队列 0", compact=True)
        self.tile_mem = StatTile("可用内存", "—", "内存占用 —", compact=True)
        self.tile_disk = StatTile("磁盘剩余", "—", "缓存 —", compact=True)
        for i, t in enumerate((self.tile_level, self.tile_cpu,
                               self.tile_mem, self.tile_disk)):
            tiles.addWidget(t, 0, i)
            tiles.setColumnStretch(i, 1)
        self.health_card.box.addLayout(tiles)
        self.health_body = QVBoxLayout()
        self.health_body.setSpacing(2)
        self.health_card.box.addLayout(self.health_body)
        self.health_card.box.addStretch(1)

        self.model_card = Card("模型工具管理")
        self.model_body = QVBoxLayout()
        self.model_body.setSpacing(2)
        self.model_card.box.addLayout(self.model_body)
        self.model_card.box.addStretch(1)
        self.model_btn = QPushButton("打开模型管理")
        self.model_btn.setFixedHeight(32)
        self.model_btn.clicked.connect(lambda: self.mw.navigate("settings"))
        self.model_card.box.addWidget(self.model_btn)

        self.config_card = Card("当前配置")
        self.config_body = QGridLayout()
        self.config_body.setHorizontalSpacing(T.SPACE_M)
        self.config_body.setVerticalSpacing(2)
        self.config_card.box.addLayout(self.config_body)
        self.config_card.box.addStretch(1)

        self.ai_card = Card("AI 模型选择")
        self.ai_body = QVBoxLayout()
        self.ai_body.setSpacing(6)
        self.ai_card.box.addLayout(self.ai_body)

        self.ai_model_combo = QComboBox()
        for preset in ai_presets.PRESETS:
            # 按硬件配置命名，不显示模型名称；底层仍保存 tag
            self.ai_model_combo.addItem(preset.config_label, preset.tag)
        self.ai_model_combo.currentIndexChanged.connect(self._save_ai_model)
        self.ai_body.addWidget(self.ai_model_combo)
        self.ai_info_body = QVBoxLayout()
        self.ai_info_body.setSpacing(2)
        self.ai_body.addLayout(self.ai_info_body)
        self.ai_status = ElidedLabel("", "Muted")
        self.ai_info_body.addWidget(self.ai_status)
        self.ai_hint = label("", "Muted2", wrap=True)
        self.ai_hint.hide()
        self.ai_info_body.addWidget(self.ai_hint)
        self.ai_card.box.addStretch(1)
        self.ai_btn = QPushButton("打开 AI 模型中心")
        self.ai_btn.setFixedHeight(32)
        self.ai_btn.clicked.connect(self._open_ai_center)
        self.ai_card.box.addWidget(self.ai_btn)

        for card in (self.health_card, self.model_card, self.config_card, self.ai_card):
            card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            card.setMinimumHeight(0)
        self.grid.set_items([self.health_card, self.model_card,
                             self.config_card, self.ai_card])
        self.body_lay.addWidget(self.grid, 1)

    def _row(self, layout: QVBoxLayout, key: str, value: str, width: int = 96,
             tooltip: str | None = None) -> None:
        from .common import ElidedLabel
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        kl = label(key, "KeyName")
        kl.setFixedWidth(max(width, min(150, QFontMetrics(kl.font()).horizontalAdvance(key) + 6)))
        h.addWidget(kl)
        vl = ElidedLabel(value, "ValueText")
        if tooltip:
            vl.setToolTip(tooltip)
        h.addWidget(vl, 1)
        layout.addWidget(row)

    def _pair_cell(self, key: str, value: str, tooltip: str | None = None) -> QWidget:
        from .common import ElidedLabel
        cell = QWidget()
        h = QHBoxLayout(cell)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        kl = label(key, "KeyName")
        kl.setFixedWidth(64)
        h.addWidget(kl)
        vl = ElidedLabel(value, "ValueText")
        if tooltip:
            vl.setToolTip(tooltip)
        h.addWidget(vl, 1)
        return cell

    def _open_ai_center(self) -> None:
        from .model_center import ModelCenterDialog
        ModelCenterDialog(self.mw, self).exec()
        self.refresh()

    def _save_ai_model(self, _index: int = -1) -> None:
        tag = self.ai_model_combo.currentData()
        if not tag:
            return
        self.mw.settings.set("ai_model", tag)
        self.mw.settings.set("ai_analysis_model", tag)
        self.mw.status_message(f"基础分析 AI 已选择：{tag}")

    def refresh(self) -> None:
        prj = self.mw.project
        # 使用后台巡检的缓存快照；首次尚无结果时显示占位，不阻塞页面切换
        snap = getattr(self.mw, "_last_health", None) or {}
        if not snap:
            snap = {"level": "ok", "issues": [],
                    "cpu_percent": 0, "cpu_count": 0,
                    "memory": {"percent": 0, "available_mb": 0},
                    "disk_free_gb": 0, "cache": {"mb": 0, "files": 0},
                    "models": {"ready": models.swap_stack_ready()},
                    "queue": {"active": 0, "queued": 0},
                    "time": "检查中…"}
            if hasattr(self.mw, "_health_tick"):
                self.mw._health_tick()
        clear_layout(self.health_body)
        level_text = {"ok": "运行正常", "warn": "需注意",
                      "critical": "有异常"}.get(snap.get("level"), "未知")
        mem = snap.get("memory") or {}
        cache = snap.get("cache") or {}
        queue = snap.get("queue") or {}
        # 4 个大数字指标：状态 / CPU / 可用内存 / 磁盘
        self.tile_level.set_value(level_text, f"自检时间 {snap.get('time', '')}")
        self.tile_cpu.set_value(f"{float(snap.get('cpu_percent', 0) or 0):.0f}%",
                                f"{snap.get('cpu_count', 0)} 核 · 队列 {queue.get('active', 0)}"
                                f"/{queue.get('queued', 0)}")
        self.tile_mem.set_value(f"{int(float(mem.get('available_mb', 0) or 0))} MB",
                                f"内存占用 {float(mem.get('percent', 0) or 0):.0f}%")
        self.tile_disk.set_value(f"{float(snap.get('disk_free_gb', 0) or 0):.1f} GB",
                                 f"缓存 {cache.get('mb', 0)} MB · {cache.get('files', 0)} 个临时文件")
        self._row(self.health_body, "模型就绪",
                  "是，可以直接开始合成" if snap.get("models", {}).get("ready")
                  else "否 · 缺少必需模型，请到「设置」检查随包模型")
        issues = snap.get("issues") or []
        if issues:
            self._row(self.health_body, "需要处理",
                      "；".join(i.get("text", "") for i in issues[:3]))
        else:
            self._row(self.health_body, "检查结果", "未发现异常，可以直接开始合成")

        clear_layout(self.model_body)
        try:
            inv = models.inventory()
        except Exception:
            inv = []
        for item in inv:
            if not item.get("required"):
                continue
            ready = bool(item.get("ready"))
            self._row(self.model_body, item.get("name", ""),
                      "已安装" if ready else "未安装")
        if not any(i.get("required") for i in inv):
            self.model_body.addWidget(label("没有可用的模型清单。", "Muted2"))
        self._row(self.model_body, "换脸栈",
                  "可用" if snap.get("models", {}).get("ready") else "不完整")

        clear_layout(self.config_body)
        # 概览是启动后第一屏，绝不能在这里调 gpu.probe()（跑 nvidia-smi/powershell，首次 1~8 秒）
        info = gpu.snapshot()
        st = self.mw.engine.status
        project_text = f"{prj.name} · {len(prj.scenes)} 个场景" if prj else "未打开项目"
        scene_text = (prj.scene() or Scene(id="x", name="")).name if prj else "—"
        device_text = (
            f"{info.get('device', 'CPU')} · {info.get('gpu_name') or 'CPU 模式'}"
            if info.get("ready") is not False else "正在检测…")
        engine_text = "就绪" if st.swap_ready else (st.detail or st.reason or "未就绪")
        out_text = str(prj.outputs_dir if prj else "Outputs/")
        gate_text = "开启" if self.mw.settings.get("perf_gfpgan_gate", True) else "关闭"
        gate_tip = ("遮挡严重时自动跳过 GFPGAN 修复，防止口罩/手/头发被“修复”成五官。"
                    "实时模式下 GFPGAN 默认不加载。")
        cells = [
            ("项目", project_text, None),
            ("当前场景", scene_text, None),
            ("运算方式", device_text, None),
            ("换脸引擎", engine_text, None),
            ("输出目录", out_text, out_text),
            ("修复门禁", gate_text, gate_tip),
        ]
        for i, (k, v, tip) in enumerate(cells):
            r, c = divmod(i, 2)
            self.config_body.addWidget(self._pair_cell(k, v, tip), r, c)
            self.config_body.setColumnStretch(c, 1)
        # 设备探测在后台完成：未就绪时补刷一次（最多 3 次），避免概览长期显示“检测中”
        if info.get("ready") is False and getattr(self, "_gpu_refresh_tries", 0) < 3:
            self._gpu_refresh_tries = getattr(self, "_gpu_refresh_tries", 0) + 1
            QTimer.singleShot(1500, self.refresh)

        local = str(self.mw.settings.get("ai_analysis_model", "qwen3-vl-2b")
                    or "qwen3-vl-2b")
        try:
            _preset = ai_presets.by_tag(local) or ai_presets.get(local)
            local_label = _preset.config_label if _preset else local
        except Exception:
            local_label = local
        self.ai_status.setText(local_label)
        self.ai_status.setToolTip(
            f"基础分析 AI：{local_label}（llama.cpp 本地推理，首次启动自动安装 Qwen3-VL-2B）\n"
            "作图 AI（API 或本地模型）在「AI 自动合成工作台 → 做图 AI 选择列表」中配置。"
            "人脸模型与运行工具已随包内置。")
        self.ai_hint.setText("")
        self.ai_model_combo.blockSignals(True)
        idx = self.ai_model_combo.findData(local)
        if idx < 0:
            self.ai_model_combo.addItem(f"{local} · 自定义", local)
            idx = self.ai_model_combo.count() - 1
        self.ai_model_combo.setCurrentIndex(idx)
        self.ai_model_combo.blockSignals(False)



# ----------------------------------------------------------------------
class ScenesPage(BasePage):
    def build(self) -> None:
        area, lay = scroll_host()
        self.v.addWidget(area)
        acts = [self._btn("新建场景", self._new), self._btn("复制场景", self._dup),
                self._btn("重命名", self._rename), self._btn("删除", self._delete, danger=True)]
        lay.addWidget(page_header("场景管理", "每个场景独立保存来源、目标、人物与参数", acts))

        bar = Card()
        bh = QHBoxLayout()
        bh.setSpacing(8)
        bh.addWidget(label("场景模板", "Muted2"))
        self.template = QComboBox()
        self.template.addItems(["空白场景", "图片处理模板", "视频处理模板", "摄像头预览模板"])
        bh.addWidget(self.template, 1)
        self.new_btn2 = QPushButton("按模板新建")
        self.new_btn2.setObjectName("Primary")
        self.new_btn2.clicked.connect(self._new_from_template)
        bh.addWidget(self.new_btn2)
        bar.box.addLayout(bh)
        lay.addWidget(bar)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["场景", "模式", "来源", "目标", "已选人物", "输出版本", "更新时间"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(360)
        self.table.itemSelectionChanged.connect(self._select_row)
        self.table.itemDoubleClicked.connect(lambda _i: self.mw.navigate("workspace"))
        lay.addWidget(self.table, 1)
        lay.addStretch(1)

    def _btn(self, text: str, cb, danger: bool = False) -> QPushButton:
        b = QPushButton(text)
        if danger:
            b.setObjectName("Danger")
        b.clicked.connect(cb)
        return b

    def _new(self) -> None:
        self.mw.new_scene(self.template.currentText())

    def _new_from_template(self) -> None:
        self.mw.new_scene(self.template.currentText())

    def _dup(self) -> None:
        sc = self.mw.scene
        if sc:
            self.mw.duplicate_scene(sc.id)

    def _rename(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        sc = self.mw.scene
        if not sc:
            return
        text, ok = QInputDialog.getText(self, "重命名场景", "场景名称", text=sc.name)
        if ok and text.strip():
            sc.name = text.strip()
            self.mw.mark_dirty()
            self.refresh()

    def _delete(self) -> None:
        sc = self.mw.scene
        if sc:
            self.mw.delete_scene(sc.id)

    def _select_row(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        sid = self.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        if sid and sid != self.mw.scene_id:
            self.mw.activate_scene(sid)
            self.refresh()

    def refresh(self) -> None:
        prj = self.mw.project
        self.table.setRowCount(0)
        if not prj:
            return
        for sc in prj.scenes:
            r = self.table.rowCount()
            self.table.insertRow(r)
            src = prj.source(sc.source_id) or {}
            tgt = prj.target(sc.target_id) or {}
            values = [sc.name, {"image": "图片", "video": "视频", "camera": "摄像头"}.get(sc.mode, sc.mode),
                      src.get("name", "—"), tgt.get("name", "—"),
                      str(len(sc.selected)), str(len(sc.outputs)), sc.updated]
            for c, v in enumerate(values):
                item = QTableWidgetItem(str(v))
                if c == 0:
                    item.setData(Qt.ItemDataRole.UserRole, sc.id)
                    if sc.id == self.mw.scene_id:
                        item.setText(f"● {sc.name}")
                self.table.setItem(r, c, item)
            self.table.setRowHeight(r, 32)
        widths = [170, 64, 140, 140, 72, 72, 140]
        for i, w in enumerate(widths):
            self.table.setColumnWidth(i, w)


# ----------------------------------------------------------------------
class SourcesPage(BasePage):
    def build(self) -> None:
        area, lay = scroll_host()
        self.v.addWidget(area)
        acts = [self._btn("导入来源照片", self.mw.import_source, primary=True),
                self._btn("重新识别人脸", self._reanalyze)]
        lay.addWidget(page_header(
            "来源素材", "导入后自动识别人脸，只裁剪出最大最清晰的一张竖版大头照", acts))
        self.info = label("选择一张来源照片作为当前场景的人脸来源。", "Muted2")
        lay.addWidget(self.info)

        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setSpacing(12)
        lay.addWidget(self.grid_host)
        self.empty = EmptyState("◍", "还没有来源素材",
                                "支持 JPG / PNG / BMP / WEBP。导入后会立即识别人脸，"
                                "并只保留一张 720×1080 的大头照用于展示与换脸。",
                                "导入来源照片", self.mw.import_source)
        lay.addWidget(self.empty)
        lay.addStretch(1)

    def _btn(self, text: str, cb, primary: bool = False) -> QPushButton:
        b = QPushButton(text)
        if primary:
            b.setObjectName("Primary")
        b.clicked.connect(cb)
        return b

    def _reanalyze(self) -> None:
        self.mw.reanalyze_source(self.mw.scene.source_id if self.mw.scene else "")

    def refresh(self) -> None:
        prj = self.mw.project
        clear_layout(self.grid)
        srcs = prj.sources if prj else []
        self.empty.setVisible(not srcs)
        self.grid_host.setVisible(bool(srcs))
        if not srcs:
            return
        for i, s in enumerate(srcs):
            faces = s.get("faces") or []
            pick = best_face(faces) or {}
            head = s.get("headshot") or pick.get("portrait") or ""
            if head:
                meta = "已识别 · 只呈现 1 张 720×1080 大头照"
                badge, kind, thumb = "大头照", "ok", head
            else:
                meta = f"{s.get('width', 0)}×{s.get('height', 0)} · {len(faces)} 张人脸"
                badge = "未生成大头照（无清晰正脸）" if faces else "未识别"
                kind, thumb = "warn", s.get("thumb", "")
            c = MediaCard(s.get("id", ""), s.get("name", "来源"), meta, thumb,
                          badge, kind, cover=bool(head))
            c.set_selected(bool(self.mw.scene and self.mw.scene.source_id == s.get("id")))
            c.clicked.connect(self.mw.use_source)
            self.grid.addWidget(c, i // 4, i % 4)
        for col in range(4):
            self.grid.setColumnStretch(col, 1)
        self.info.setText(f"共 {len(srcs)} 张来源照片 · 当前场景来源："
                          f"{(prj.source(self.mw.scene.source_id).get('name') if (self.mw.scene and prj.source(self.mw.scene.source_id)) else '未选择')}")


# ----------------------------------------------------------------------
class TargetsPage(BasePage):
    def build(self) -> None:
        area, lay = scroll_host()
        self.v.addWidget(area)
        acts = [self._btn("导入目标素材", self.mw.import_target, primary=True),
                self._btn("重新分析人物", self._reanalyze)]
        lay.addWidget(page_header("目标素材", "自动扫描目标照片/视频中的人物，并生成人物编号与缩略图", acts))
        self.progress = label("", "Muted2")
        lay.addWidget(self.progress)

        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setSpacing(12)
        lay.addWidget(self.grid_host)
        self.empty = EmptyState("▤", "还没有目标素材",
                                "支持照片与常见视频格式。导入后可扫描出全部人物，供你选择需要处理的对象。",
                                "导入目标素材", self.mw.import_target)
        lay.addWidget(self.empty)
        lay.addStretch(1)

    def _btn(self, text: str, cb, primary: bool = False) -> QPushButton:
        b = QPushButton(text)
        if primary:
            b.setObjectName("Primary")
        b.clicked.connect(cb)
        return b

    def _reanalyze(self) -> None:
        self.mw.analyze_target(self.mw.scene.target_id if self.mw.scene else "")

    def refresh(self) -> None:
        prj = self.mw.project
        clear_layout(self.grid)
        tgts = prj.targets if prj else []
        self.empty.setVisible(not tgts)
        self.grid_host.setVisible(bool(tgts))
        if not tgts:
            return
        for i, t in enumerate(tgts):
            persons = t.get("persons") or []
            meta = (f"{t.get('duration', 0):.1f}s · {t.get('width', 0)}×{t.get('height', 0)}"
                    if t.get("kind") == "video" else
                    f"{t.get('width', 0)}×{t.get('height', 0)}")
            badge = f"{len(persons)} 人" if persons else "未分析"
            c = MediaCard(t.get("id", ""), t.get("name", "目标"), meta, t.get("thumb", ""),
                          badge, "ok" if persons else "warn")
            c.set_selected(bool(self.mw.scene and self.mw.scene.target_id == t.get("id")))
            c.clicked.connect(self.mw.use_target)
            self.grid.addWidget(c, i // 4, i % 4)
        for col in range(4):
            self.grid.setColumnStretch(col, 1)


# ----------------------------------------------------------------------
class PersonsPage(BasePage):
    def build(self) -> None:
        area, lay = scroll_host()
        self.v.addWidget(area)
        acts = [self._btn("扫描当前目标", self._scan, primary=True),
                self._btn("全选", self._select_all), self._btn("清空", self._clear)]
        lay.addWidget(page_header("人物管理", "选择需要处理的人物；未选中的人物在合成后保持原样", acts))

        bar = Card()
        bh = QHBoxLayout()
        bh.setSpacing(8)
        bh.addWidget(label("目标素材", "Muted2"))
        self.target_combo = QComboBox()
        self.target_combo.currentIndexChanged.connect(self._on_target)
        bh.addWidget(self.target_combo, 1)
        self.mapping = Pill("未选择人物", "muted")
        bh.addWidget(self.mapping)
        bar.box.addLayout(bh)
        lay.addWidget(bar)

        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setSpacing(12)
        lay.addWidget(self.grid_host)
        self.empty = EmptyState("◎", "尚未扫描到人物",
                                "在“目标素材”导入视频或照片后，这里会显示检测到的所有人物。",
                                "扫描当前目标", self._scan)
        lay.addWidget(self.empty)
        lay.addStretch(1)

    def _btn(self, text: str, cb, primary: bool = False) -> QPushButton:
        b = QPushButton(text)
        if primary:
            b.setObjectName("Primary")
        b.clicked.connect(cb)
        return b

    def _scan(self) -> None:
        self.mw.analyze_target(self.target_combo.currentData() or "")

    def _select_all(self) -> None:
        prj = self.mw.project
        sc = self.mw.scene
        if not (prj and sc):
            return
        persons = prj.persons(sc.target_id)
        sc.selected = [int(p["pid"]) for p in persons]
        sc.touch()
        self.mw.mark_dirty()
        self.mw.refresh_all()

    def _clear(self) -> None:
        sc = self.mw.scene
        if sc:
            sc.selected = []
            sc.touch()
            self.mw.mark_dirty()
            self.mw.refresh_all()

    def _on_target(self, _i: int) -> None:
        if self._loading_combo:
            return
        tid = self.target_combo.currentData()
        sc = self.mw.scene
        if sc and tid and sc.target_id != tid:
            sc.target_id = tid
            sc.selected = []
            sc.touch()
            self.mw.mark_dirty()
            self.mw.refresh_all()

    _loading_combo = False

    def refresh(self) -> None:
        prj = self.mw.project
        sc = self.mw.scene
        self._loading_combo = True
        self.target_combo.clear()
        for t in (prj.targets if prj else []):
            self.target_combo.addItem(t.get("name", "目标"), t.get("id"))
        if sc:
            idx = self.target_combo.findData(sc.target_id)
            if idx >= 0:
                self.target_combo.setCurrentIndex(idx)
        self._loading_combo = False

        clear_layout(self.grid)
        persons = prj.persons(sc.target_id) if (prj and sc) else []
        selected = sc.selected if sc else []
        self.empty.setVisible(not persons)
        self.grid_host.setVisible(bool(persons))
        for i, p in enumerate(persons):
            card = PersonCard(p, int(p.get("pid", 0)) in selected)
            card.toggled.connect(self.mw.toggle_person)
            card.activated.connect(lambda pid, c=card: self.mw.toggle_person(pid, not c.cb.isChecked()))
            self.grid.addWidget(card, i // 5, i % 5)
        for col in range(5):
            self.grid.setColumnStretch(col, 1)
        if persons:
            self.mapping.setText(f"{len(selected)}/{len(persons)} 人物已选")
            self.mapping.set_kind("info" if selected else "muted")
        else:
            self.mapping.setText("未选择人物")
