"""通用界面控件：卡片、折叠参数组、参数行、徽标、空状态、素材卡片。"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QSlider, QSpinBox,
    QToolButton, QVBoxLayout, QWidget,
)

from . import layout_tokens as T
from . import theme


class ElidedLabel(QLabel):
    """单行省略标签：按当前宽度自动 ElideMiddle，tooltip 始终显示全文。"""

    def __init__(self, text: str = "", obj: str = "", parent=None):
        super().__init__(parent)
        if obj:
            self.setObjectName(obj)
        self._full = str(text or "")
        self._custom_tip = False
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setWordWrap(False)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._refresh_elide()

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = str(text or "")
        self._refresh_elide()

    def full_text(self) -> str:
        return self._full

    def setToolTip(self, tip: str) -> None:  # noqa: N802
        self._custom_tip = bool(str(tip or "").strip())
        super().setToolTip(str(tip or ""))

    def set_full_tooltip(self, tip: str) -> None:
        self.setToolTip(str(tip or ""))

    def _refresh_elide(self) -> None:
        text = self._full
        if not self._custom_tip and text:
            QLabel.setToolTip(self, text)
        w = self.width()
        if w > 4 and text:
            fm = QFontMetrics(self.font())
            text = fm.elidedText(text, Qt.TextElideMode.ElideMiddle, max(20, w - 2))
        QLabel.setText(self, text)

    def minimumSizeHint(self):  # noqa: N802
        """不参与最小宽度竞争：长文本只省略，不把所在栏撑宽。"""
        return QSize(0, max(12, self.fontMetrics().height()))

    def sizeHint(self):  # noqa: N802
        return QSize(min(60, max(0, self.fontMetrics().horizontalAdvance(self._full))),
                     max(12, self.fontMetrics().height()))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refresh_elide()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._refresh_elide()


def label(text: str, obj: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if obj:
        lb.setObjectName(obj)
    lb.setWordWrap(wrap)
    if wrap:
        # v6.0.1：可换行文字不参与“最小宽度”竞争，避免长句把卡片/左栏撑宽
        # （以前长副标题/状态文字会按整句宽度计算 minimumSizeHint，左栏被撑到 386px）
        lb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lb.setMinimumWidth(0)
    return lb


def hline() -> QFrame:
    ln = QFrame()
    ln.setFixedHeight(1)
    ln.setStyleSheet(f"background:{theme.BORDER_SOFT};")
    return ln


def thumbnail_pixmap(path: str, w: int, h: int, radius_text: str = "") -> QPixmap:
    """按比例裁切填充到固定尺寸，避免缩略图拉伸变形。"""
    pm = QPixmap(path)
    if pm.isNull():
        pm = QPixmap(w, h)
        pm.fill(Qt.GlobalColor.transparent)
        return pm
    scaled = pm.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                       Qt.TransformationMode.SmoothTransformation)
    x = max(0, (scaled.width() - w) // 2)
    y = max(0, (scaled.height() - h) // 2)
    return scaled.copy(x, y, w, h)


def thumbnail_contain(path: str, w: int, h: int) -> QPixmap:
    """完整显示整张画面（按比例缩放居中，深色留边），适合竖构图人像。"""
    pm = QPixmap(path)
    if pm.isNull():
        out = QPixmap(w, h)
        out.fill(QColor("#0B1017"))
        return out
    scaled = pm.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
    canvas = QPixmap(w, h)
    canvas.fill(QColor("#0B1017"))
    painter = QPainter(canvas)
    painter.drawPixmap((w - scaled.width()) // 2, (h - scaled.height()) // 2, scaled)
    painter.end()
    return canvas


class Card(QFrame):
    def __init__(self, title: str = "", subtitle: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Card")
        # v6.0.1：卡片内边距/间距收紧；标题独占一行，副标题在下一行（避免与标题挤成竖排）
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(T.CARD_PAD_L, T.CARD_PAD_T, T.CARD_PAD_R, T.CARD_PAD_B)
        self.box.setSpacing(8)
        self._density_pad = (T.CARD_PAD_T, T.CARD_PAD_L)
        if title:
            head = QVBoxLayout()
            head.setSpacing(2)
            head.addWidget(label(title, "CardTitle"))
            # v6.2：卡片副标题不再常驻占高，原文案挂到卡片 tooltip
            if subtitle:
                self.setToolTip(str(subtitle))
            self.subtitle = None
            self.head = head
            self.box.addLayout(head)
        else:
            self.subtitle = None
            self.head = None

    def apply_density(self, pad_v: int, pad_h: int, gap: int = 8) -> None:
        """按页面密度重设卡片内边距与间距（不重建控件）。"""
        self._density_pad = (int(pad_v), int(pad_h))
        self.box.setContentsMargins(int(pad_h), int(pad_v), int(pad_h), int(pad_v))
        self.box.setSpacing(int(gap))
        # 运行期改内边距/间距后，父布局里的 QWidgetItem 仍缓存旧的最小尺寸，
        # 不主动失效的话滚动区会按旧高度算出多余滚动条。
        self.box.invalidate()
        self.updateGeometry()

    def add_stretch(self, stretch: int = 1) -> None:
        self.box.addStretch(stretch)


class DropCard(Card):
    """整张卡片都能接收文件拖入（v6.2.5）。

    - 拖入时边框高亮（QSS：``QFrame#Card[dragActive="true"]``）；
    - 松手后发出 ``fileDropped(path)``，由页面决定怎么处理；
    - ``accept`` 传逗号分隔的扩展名（如 ``"jpg,png,mp4"``），为空则不限制。
    """

    fileDropped = Signal(str)

    def __init__(self, title: str = "", subtitle: str = "", parent: QWidget | None = None,
                 accept: str = ""):
        super().__init__(title, subtitle, parent)
        self._accept = {e.strip().lower().lstrip(".")
                        for e in str(accept or "").split(",") if e.strip()}
        self._drag_over = False
        self.setAcceptDrops(True)

    def _first_path(self, event) -> str:
        md = event.mimeData()
        if md is None or not md.hasUrls():
            return ""
        for url in md.urls():
            path = url.toLocalFile()
            if not path:
                continue
            if self._accept and Path(path).suffix.lower().lstrip(".") not in self._accept:
                continue
            return path
        return ""

    def _set_drag_over(self, on: bool) -> None:
        on = bool(on)
        if on == self._drag_over:
            return
        self._drag_over = on
        self.setProperty("dragActive", on)
        style = self.style()
        style.unpolish(self)
        style.polish(self)
        self.update()

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self._first_path(event):
            event.acceptProposedAction()
            self._set_drag_over(True)
            return
        super().dragEnterEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drag_over(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        path = self._first_path(event)
        self._set_drag_over(False)
        if path:
            event.acceptProposedAction()
            self.fileDropped.emit(path)
            return
        super().dropEvent(event)

    def is_drag_over(self) -> bool:
        return bool(self._drag_over)


def field_pair(text: str, widget: QWidget, label_width: int = 96) -> QWidget:
    """名称 + 控件成对的一小块：名称定宽右对齐，控件紧贴其右侧。

    以前把名称和控件分别放进栅格的不同列，控件列一旦拿到多余空间就会把
    名称和控件拉开（“修复强度”离自己的输入框几百像素）。成对封装后，
    多余空间只留在每一对的末尾，视觉上永远是“名称-控件”一组。
    """
    host = QWidget()
    h = QHBoxLayout(host)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(8)
    if str(text):
        name = label(str(text), "Muted2")
        name.setFixedWidth(label_width)
        name.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(name)
    h.addWidget(widget)
    h.addStretch(1)
    return host


def field_grid(fields, columns: int = 2, label_width: int = 96,
               h_gap: int = 16, v_gap: int = 8) -> QGridLayout:
    """把 (名称, 控件) 排成对齐的字段栅格，列数随宽度收放。

    设置页参数很多，一行塞 5 个控件在窄窗口会互相挤压；统一用字段栅格，
    名称列固定宽度、名称与控件成对，视觉上永远对齐且不会被拉散。
    名称为空字符串时只放控件（用于复选框之类的无标题字段）。
    """
    grid = QGridLayout()
    grid.setHorizontalSpacing(h_gap)
    grid.setVerticalSpacing(v_gap)
    columns = max(1, int(columns))
    # 名称列宽度按最长名称自适应（封顶 160）：定宽 96 会把
    # “CodeFormer 保真度”这种长名称左边裁掉，只剩“deFormer 保真度”。
    fm = QFontMetrics(QApplication.font())
    need = max((fm.horizontalAdvance(str(t)) for t, _ in fields if str(t)), default=0)
    label_width = max(int(label_width), min(need + 6, 160))
    for i, (text, widget) in enumerate(fields):
        r, c = divmod(i, columns)
        if widget is None:
            widget = label("", "Muted")
        grid.addWidget(field_pair(str(text), widget, label_width), r, c)
    for c in range(columns):
        grid.setColumnStretch(c, 1)
    return grid


class Pill(QLabel):
    KINDS = {
        "ok": (theme.OK, "rgba(52,211,153,0.14)"),
        "warn": (theme.WARN, "rgba(245,181,68,0.14)"),
        "err": (theme.ERR, "rgba(248,113,113,0.14)"),
        "info": (theme.ACCENT, "rgba(108,139,255,0.14)"),
        "muted": (theme.MUTED, "rgba(139,153,172,0.12)"),
    }

    def __init__(self, text: str = "", kind: str = "muted", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.set_kind(kind)

    def set_kind(self, kind: str, text: str | None = None) -> None:
        fg, bg = self.KINDS.get(kind, self.KINDS["muted"])
        if text is not None:
            self.setText(text)
        self.setStyleSheet(
            f"color:{fg}; background:{bg}; border-radius:10px;"
            f"padding:2px 9px; font-size:12px; font-weight:600;")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)


class StatTile(QFrame):
    VALUE_PX = 22        # 与 QSS QLabel#StatValue 的字号保持一致

    def __init__(self, title: str, value: str = "0", caption: str = "",
                 parent=None, compact: bool = False):
        super().__init__(parent)
        self.setObjectName("StatCard")
        self._compact = bool(compact)
        if self._compact:
            self.VALUE_PX = 20
        v = QVBoxLayout(self)
        v.setContentsMargins(8 if self._compact else 14,
                             7 if self._compact else 10,
                             8 if self._compact else 14,
                             7 if self._compact else 10)
        v.setSpacing(2 if self._compact else 4)
        v.addWidget(label(title, "Muted2"))
        self.value = label(value, "StatValue")
        v.addWidget(self.value)
        self.caption = label(caption, "Hint")
        self.caption.setWordWrap(True)
        v.addWidget(self.caption)

    def set_value(self, value: str, caption: str | None = None) -> None:
        self.value.setText(value)
        if caption is not None:
            self.caption.setText(caption)
        self._fit_value()

    def _fit_value(self) -> None:
        """大数字按可用宽度自动降字号：窄窗口下“1126.0 MB”曾被裁掉尾巴。"""
        value = getattr(self, "value", None)
        if value is None:
            return
        text, avail = value.text(), value.width()
        if not text or avail <= 0:
            return
        px = self.VALUE_PX
        while px > 12:
            f = QFont(theme.FONT_FAMILY)
            f.setPixelSize(px)
            f.setWeight(QFont.Weight.Bold)
            if QFontMetrics(f).horizontalAdvance(text) <= avail:
                break
            px -= 1
        # QSS 的 font-size 优先级高于 setFont，只能用样式表覆盖；
        # QLabel 是叶子控件，这里的 widget 级样式表不会级联到别的控件。
        style = f"font-size:{px}px;"
        if value.styleSheet() != style:
            value.setStyleSheet(style)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_value()


class CollapsibleGroup(QWidget):
    """右侧参数面板的分组，可展开/折叠。"""

    toggled = Signal(bool)

    def __init__(self, title: str, body: QWidget, badge: str = "", parent=None):
        super().__init__(parent)
        self._body = body
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        head = QFrame()
        head.setObjectName("GroupHead")
        head.setStyleSheet(
            "QFrame#GroupHead{background:#141B24;border:1px solid #1E2733;border-radius:8px;}")
        h = QHBoxLayout(head)
        h.setContentsMargins(8, 6, 8, 6)
        self.btn = QToolButton()
        self.btn.setText("▼")
        self.btn.setAutoRaise(True)
        self.btn.setFixedSize(18, 18)
        self.btn.setStyleSheet(
            "QToolButton{border:none;color:#8B99AC;font-size:12px;}"
            "QToolButton:hover{color:#E8EEF8;}")
        h.addWidget(self.btn)
        h.addWidget(label(title, "SectionTitle"))
        h.addStretch(1)
        if badge:
            h.addWidget(Pill(badge, "muted"))
        v.addWidget(head)

        self._body_wrap = QWidget()
        body_l = QVBoxLayout(self._body_wrap)
        body_l.setContentsMargins(2, 8, 2, 8)
        body_l.addWidget(body)
        v.addWidget(self._body_wrap)

        self.btn.clicked.connect(self.toggle)
        self._collapsed = False

    def toggle(self) -> None:
        self._collapsed = not self._collapsed
        self._body_wrap.setVisible(not self._collapsed)
        self.btn.setText("▲" if self._collapsed else "▼")
        self.toggled.emit(self._collapsed)

    def set_badge_text(self, text: str) -> None:
        pass


class RowBase(QWidget):
    """参数行基类：名称列在 84~120px 之间自适应，窄面板（右侧参数中心）也不会把控件挤出边界。"""

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.h = QHBoxLayout(self)
        self.h.setContentsMargins(0, 0, 0, 0)
        self.h.setSpacing(10)
        self.name = label(name, "Muted")
        self.name.setMinimumWidth(84)
        self.name.setMaximumWidth(120)
        self.name.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.h.addWidget(self.name)


class SliderRow(RowBase):
    changed = Signal(float)

    def __init__(self, name: str, minimum: float, maximum: float, value: float,
                 step: float = 0.01, suffix: str = "", parent=None):
        super().__init__(name, parent)
        self._step = step
        self._suffix = suffix
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setMinimum(int(minimum / step))
        self.slider.setMaximum(int(maximum / step))
        self.slider.setValue(int(value / step))
        self.slider.setMinimumWidth(90)
        self.h.addWidget(self.slider, 1)
        self.value_label = label(self._fmt(value), "Muted2")
        self.value_label.setFixedWidth(46)
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.h.addWidget(self.value_label)
        self.slider.valueChanged.connect(self._on_change)

    def _fmt(self, v: float) -> str:
        return f"{v:.2f}{self._suffix}" if self._step < 0.1 else f"{int(v)}{self._suffix}"

    def _on_change(self, raw: int) -> None:
        val = raw * self._step
        self.value_label.setText(self._fmt(val))
        self.changed.emit(val)

    def value(self) -> float:
        return self.slider.value() * self._step

    def set_value(self, v: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(v / self._step))
        self.value_label.setText(self._fmt(v))
        self.slider.blockSignals(False)


class ComboRow(RowBase):
    changed = Signal(str)

    def __init__(self, name: str, items: list[str], current: str = "",
                 editable: bool = False, parent=None):
        super().__init__(name, parent)
        self.combo = QComboBox()
        self.combo.addItems(items)
        if editable:
            self.combo.setEditable(True)
        if current:
            i = self.combo.findText(current)
            if i >= 0:
                self.combo.setCurrentIndex(i)
        self.h.addWidget(self.combo, 1)
        self.combo.currentTextChanged.connect(self.changed)

    def value(self) -> str:
        return self.combo.currentText()

    def set_value(self, text: str) -> None:
        i = self.combo.findText(text)
        if i >= 0:
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(i)
            self.combo.blockSignals(False)


class CheckRow(QWidget):
    changed = Signal(bool)

    def __init__(self, name: str, checked: bool = False, hint: str = "", parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        h = QHBoxLayout()
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self.cb = QCheckBox(name)
        self.cb.setChecked(checked)
        h.addWidget(self.cb)
        h.addStretch(1)
        v.addLayout(h)
        if hint:
            # 说明文字单独一行，窄面板里也不会把标题挤变形
            tip = label(hint, "Hint", wrap=True)
            tip.setContentsMargins(24, 0, 0, 0)
            v.addWidget(tip)
        self.cb.toggled.connect(self.changed)

    def value(self) -> bool:
        return self.cb.isChecked()

    def set_value(self, v: bool) -> None:
        self.cb.blockSignals(True)
        self.cb.setChecked(bool(v))
        self.cb.blockSignals(False)


class NumberRow(RowBase):
    changed = Signal(float)

    def __init__(self, name: str, minimum: float, maximum: float, value: float,
                 step: float = 1.0, decimals: int = 0, suffix: str = "", parent=None):
        super().__init__(name, parent)
        if decimals:
            self.spin: QDoubleSpinBox | QSpinBox = QDoubleSpinBox()
            self.spin.setDecimals(decimals)
            self.spin.setSingleStep(step)
        else:
            self.spin = QSpinBox()
            self.spin.setSingleStep(int(step))
        if suffix:
            self.spin.setSuffix(suffix)
        self.spin.setRange(minimum, maximum)
        self.spin.setValue(value)
        self.h.addWidget(self.spin, 1)
        self.spin.valueChanged.connect(lambda v: self.changed.emit(float(v)))

    def value(self) -> float:
        return float(self.spin.value())

    def set_value(self, v: float) -> None:
        self.spin.blockSignals(True)
        self.spin.setValue(v)
        self.spin.blockSignals(False)


class PathRow(RowBase):
    changed = Signal(str)

    def __init__(self, name: str, value: str = "", mode: str = "dir",
                 filter_text: str = "", parent=None):
        super().__init__(name, parent)
        self._mode = mode
        self._filter = filter_text
        self.setAcceptDrops(True)
        self.edit = QLineEdit(value)
        self.edit.setAcceptDrops(False)
        self.edit.setPlaceholderText("默认为项目输出目录（支持拖入文件）")
        self.h.addWidget(self.edit, 1)
        btn = QPushButton("浏览")
        btn.setObjectName("Ghost")
        btn.setFixedWidth(52)
        btn.clicked.connect(self._browse)
        self.h.addWidget(btn)
        self.edit.textChanged.connect(self.changed)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        urls = event.mimeData().urls()
        if urls:
            path = urls[0].toLocalFile()
            if path:
                self.edit.setText(path)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def _browse(self) -> None:
        if self._mode == "dir":
            p = QFileDialog.getExistingDirectory(self, "选择文件夹", self.edit.text() or "")
        else:
            p, _ = QFileDialog.getOpenFileName(self, "选择文件", self.edit.text() or "",
                                              self._filter or "所有文件 (*.*)")
        if p:
            self.edit.setText(p)

    def value(self) -> str:
        return self.edit.text().strip()

    def set_value(self, v: str) -> None:
        self.edit.setText(v)


class EmptyState(QWidget):
    def __init__(self, glyph: str, title: str, hint: str, action: str = "",
                 on_action: Callable[[], None] | None = None, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 40, 0, 40)
        v.setSpacing(10)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)
        g = QLabel(glyph)
        g.setAlignment(Qt.AlignmentFlag.AlignCenter)
        g.setStyleSheet(f"font-size:34px;color:{theme.ACCENT_DIM};")
        v.addWidget(g)
        t = label(title, "CardTitle")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(t)
        h = label(hint, "Muted2", wrap=True)
        h.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h.setMaximumWidth(420)
        v.addWidget(h)
        if action and on_action:
            b = QPushButton(action)
            b.setObjectName("Primary")
            b.setFixedWidth(168)
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(b)
            row.addStretch(1)
            v.addSpacing(6)
            v.addLayout(row)
            b.clicked.connect(on_action)


class MediaCard(QFrame):
    """素材卡片：缩略图 + 名称 + 元信息，可点击选中。"""
    clicked = Signal(str)

    def __init__(self, item_id: str, title: str, meta: str, thumb: str = "",
                 badge: str = "", kind: str = "muted", cover: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._id = item_id
        self._selected = False
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 10, 10, 10)
        v.setSpacing(7)

        # v6.0.1：缩略图统一 2:3 画布（120×180），与主舞台 720×1080 同比例
        self.thumb_label = QLabel()
        self.thumb_label.setFixedSize(120, 180)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setStyleSheet("background:#0B1017;border-radius:7px;")
        v.addWidget(self.thumb_label, 0, Qt.AlignmentFlag.AlignHCenter)
        if thumb and Path(thumb).exists():
            # 大头照按裁切填充显示（人像占满画布）；其他素材保持完整显示
            self.thumb_label.setPixmap(
                thumbnail_pixmap(thumb, 120, 180) if cover
                else thumbnail_contain(thumb, 120, 180))
        else:
            self.thumb_label.setText("无缩略图")
            self.thumb_label.setStyleSheet(
                "background:#0B1017;border-radius:7px;color:#4A5666;font-size:12px;")

        name = label(title, "CardTitle")
        name.setToolTip(title)
        fm = name.fontMetrics()
        name.setText(fm.elidedText(title, Qt.TextElideMode.ElideMiddle, 210))
        v.addWidget(name)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        bottom.addWidget(label(meta, "Muted2"))
        bottom.addStretch(1)
        if badge:
            bottom.addWidget(Pill(badge, kind))
        v.addLayout(bottom)

    def set_selected(self, on: bool) -> None:
        self._selected = on
        border = theme.ACCENT if on else theme.BORDER_SOFT
        bg = "#16203A" if on else theme.PANEL_2
        self.setStyleSheet(
            f"QFrame#Card{{background:{bg};border:1px solid {border};border-radius:10px;}}")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.clicked.emit(self._id)
        super().mousePressEvent(event)


class PersonCard(QFrame):
    """人物卡片：人脸缩略图 + 编号 + 置信度 + 勾选。"""
    toggled = Signal(int, bool)
    activated = Signal(int)

    def __init__(self, person: dict, selected: bool = False, parent=None):
        super().__init__(parent)
        self.pid = int(person.get("pid", 0))
        self.setObjectName("Card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 10, 10, 10)
        v.setSpacing(8)

        thumb = QLabel()
        thumb.setFixedSize(84, 126)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tpath = person.get("thumb") or ""
        if tpath and Path(tpath).exists():
            thumb.setPixmap(thumbnail_pixmap(tpath, 84, 126))
        else:
            thumb.setText("无人脸图")
        thumb.setStyleSheet("background:#0B1017;border-radius:8px;color:#4A5666;font-size:12px;")
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(thumb)
        row.addStretch(1)
        v.addLayout(row)

        name = label(person.get("label", f"人物 {self.pid:02d}"), "CardTitle")
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(name)

        conf = float(person.get("score", 0.0))
        bar = QFrame()
        bar.setFixedHeight(4)
        bar.setStyleSheet("background:#232C38;border-radius:2px;")
        inner = QFrame(bar)
        inner.setGeometry(0, 0, int(84 * max(0.05, min(1.0, conf))), 4)
        inner.setStyleSheet(f"background:{theme.OK if conf > 0.8 else theme.WARN};border-radius:2px;")
        bw = QHBoxLayout()
        bw.addStretch(1)
        bw.addWidget(bar)
        bw.addStretch(1)
        bar.setFixedWidth(84)
        v.addLayout(bw)

        meta = QHBoxLayout()
        meta.setSpacing(4)
        meta.addWidget(label(f"置信度 {conf:.2f}", "Hint"))
        meta.addStretch(1)
        meta.addWidget(label(f"{person.get('samples', 1)} 帧", "Hint"))
        v.addLayout(meta)

        self.cb = QCheckBox("选择此人物")
        self.cb.setChecked(selected)
        self.cb.setStyleSheet("font-size:12px;")
        v.addWidget(self.cb)
        self.cb.toggled.connect(lambda on: self.toggled.emit(self.pid, on))
        self.set_selected(selected)

    def set_selected(self, on: bool) -> None:
        border = theme.ACCENT if on else theme.BORDER_SOFT
        bg = "#16203A" if on else theme.PANEL_2
        self.setStyleSheet(
            f"QFrame#Card{{background:{bg};border:1px solid {border};border-radius:10px;}}")
        self.cb.blockSignals(True)
        self.cb.setChecked(on)
        self.cb.blockSignals(False)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.activated.emit(self.pid)
        super().mousePressEvent(event)
