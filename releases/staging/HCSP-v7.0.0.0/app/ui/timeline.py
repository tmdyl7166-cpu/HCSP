"""底部多轨道时间线：来源 / 目标 / 人脸映射 / 处理区间 / 预览 / 输出。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from . import theme

TRACKS = [
    ("来源照片", "#3D5399"),
    ("目标素材", "#2C6E63"),
    ("人脸映射", "#5A4A8C"),
    ("处理区间", "#7A5B2A"),
    ("预览版本", "#2F5D7A"),
    ("输出版本", "#3A6B45"),
]

HEAD_W = 88
ROW_H = 26
RULER_H = 20


class TimelineWidget(QWidget):
    seekRequested = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(150)
        self.setMouseTracking(True)
        self._duration = 10.0
        self._pos = 0.0
        self._kind = ""
        self._scene_name = ""
        self._source_name = ""
        self._target_name = ""
        self._segments: list[list[float]] = []
        self._range: tuple[float, float] = (0.0, 0.0)
        self._previews: list[str] = []
        self._outputs: list[str] = []
        self._thumb: QPixmap | None = None
        self._dragging = False

    # ------------------------------------------------------------------
    def set_context(self, scene, target: dict | None, source: dict | None,
                    thumb_path: str = "") -> None:
        self._scene_name = scene.name if scene else ""
        self._source_name = (source or {}).get("name", "")
        self._target_name = (target or {}).get("name", "")
        self._kind = (target or {}).get("kind", "")
        self._duration = float((target or {}).get("duration") or 0.0)
        if self._kind == "image" or self._duration <= 0:
            self._duration = 1.0 if self._kind == "image" else 10.0
        self._segments = []
        if scene:
            for pid in scene.selected:
                p = next((x for x in (target or {}).get("persons", [])
                          if int(x.get("pid", 0)) == int(pid)), None)
                if p:
                    for a, b in p.get("times", []):
                        self._segments.append([float(a), max(float(b), float(a) + 0.2)])
            s = float(scene.params.get("video", {}).get("start", 0) or 0)
            e = float(scene.params.get("video", {}).get("end", 0) or 0)
            if e <= 0:
                e = self._duration
            self._range = (s, e)
            self._previews = [o.get("name", "") for o in scene.outputs if o.get("type") == "preview"]
            self._outputs = [o.get("name", "") for o in scene.outputs if o.get("type") == "final"]
        self._thumb = None
        if thumb_path and Path(thumb_path).exists():
            self._thumb = QPixmap(thumb_path)
        self.update()

    def set_position(self, seconds: float) -> None:
        self._pos = max(0.0, min(seconds, self._duration))
        self.update()

    def _x_for(self, seconds: float) -> float:
        left = HEAD_W + 6
        width = max(1, self.width() - left - 10)
        return left + width * (seconds / self._duration)

    def _seconds_for(self, x: float) -> float:
        left = HEAD_W + 6
        width = max(1, self.width() - left - 10)
        return max(0.0, min(self._duration, (x - left) / width * self._duration))

    # ------------------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#0D1219"))

        left = HEAD_W + 6
        width = max(1, self.width() - left - 10)
        # 标尺
        p.setPen(QColor(theme.MUTED_2))
        p.setFont(QFont(theme.FONT_FAMILY, 8))
        for i in range(0, 9):
            x = left + width * i / 8
            t = self._duration * i / 8
            p.setPen(QPen(QColor("#1D2632"), 1))
            p.drawLine(int(x), RULER_H - 4, int(x), self.height() - 4)
            p.setPen(QColor(theme.MUTED_2))
            short = self._duration <= 12
            label = (f"{t:0.1f}s" if short else f"{int(t // 60):02d}:{int(t % 60):02d}")
            p.drawText(QRectF(x + 2, 0, 60, RULER_H - 4),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       label)

        row_h = max(18.0, (self.height() - RULER_H - 6) / len(TRACKS))
        for i, (name, color) in enumerate(TRACKS):
            y = RULER_H + i * row_h
            p.fillRect(QRectF(0, y, self.width(), row_h), QColor("#0F151D" if i % 2 == 0 else "#0C1117"))
            p.setPen(QColor(theme.MUTED))
            p.setFont(QFont(theme.FONT_FAMILY, 8))
            p.drawText(QRectF(10, y, HEAD_W - 12, row_h),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
            p.setPen(QPen(QColor("#1A222B"), 1))
            p.drawLine(left, y + row_h, left + width, y + row_h)
            self._draw_track(p, i, y, color, left, width, row_h)

        # 播放头
        x = self._x_for(self._pos)
        p.setPen(QPen(QColor(theme.ACCENT), 2))
        p.drawLine(int(x), RULER_H - 2, int(x), self.height() - 4)
        p.setBrush(QColor(theme.ACCENT))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(x - 4, RULER_H - 6, 8, 8), 2, 2)

    def _draw_track(self, p: QPainter, idx: int, y: float, color: str, left: float,
                    width: float, row_h: float) -> None:
        h = row_h - 6
        top = y + 3
        base = QColor(color)

        def block(x0: float, x1: float, text: str, alpha: int = 190, thumb: bool = False):
            r = QRectF(x0, top, max(56, x1 - x0), h)
            c = QColor(base)
            c.setAlpha(alpha)
            p.setBrush(c)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(r, 4, 4)
            p.setPen(QColor("#E8EEF8"))
            fnt = QFont(theme.FONT_FAMILY, 8)
            p.setFont(fnt)
            fm = p.fontMetrics()
            if thumb and self._thumb is not None:
                pm = self._thumb.scaledToHeight(int(h) - 2, Qt.TransformationMode.SmoothTransformation)
                p.drawPixmap(QRectF(r.x() + 1, r.y() + 1, pm.width(), h - 2), pm, QRectF(pm.rect()))
                p.drawText(QRectF(r.x() + pm.width() + 6, r.y(), r.width() - pm.width() - 8, h),
                           Qt.AlignmentFlag.AlignVCenter,
                           fm.elidedText(text, Qt.TextElideMode.ElideRight,
                                         int(max(10, r.width() - pm.width() - 10))))
            else:
                p.drawText(r.adjusted(6, 0, -4, 0),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                           fm.elidedText(text, Qt.TextElideMode.ElideRight, int(r.width() - 10)))

        if idx == 0:
            if self._source_name:
                block(left, left + 40, self._source_name, 200)
        elif idx == 1:
            if self._target_name:
                label = (f"{self._target_name}（单帧图片）" if self._kind == "image"
                         else f"{self._target_name}  （{self._duration:.1f}s）")
                block(left, left + width, label, 150, True)
        elif idx == 2:
            if not self._segments:
                p.setPen(QColor(theme.MUTED_2))
                p.setFont(QFont(theme.FONT_FAMILY, 8))
                p.drawText(QRectF(left + 6, top, width, h),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                           "未选择人物" if not self._scene_name else "尚未选择需要处理的人物")
            for a, b in self._segments[:6]:
                block(self._x_for(a), self._x_for(b), "映射", 210)
        elif idx == 3:
            if self._range[1] > self._range[0]:
                block(self._x_for(self._range[0]), self._x_for(self._range[1]),
                      f"处理 {self._range[0]:.1f}s – {self._range[1]:.1f}s", 160)
        elif idx == 4:
            for i, name in enumerate(self._previews[:5]):
                x = left + i * 96
                block(x, x + 88, name or f"预览 {i + 1}", 170)
        elif idx == 5:
            for i, name in enumerate(self._outputs[:5]):
                x = left + width - 96 * (i + 1)
                block(x, x + 88, name or f"输出 {i + 1}", 180)

    # ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.position().x() >= HEAD_W:
            self._dragging = True
            self.seekRequested.emit(self._seconds_for(event.position().x()))

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            self.seekRequested.emit(self._seconds_for(event.position().x()))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._dragging = False
