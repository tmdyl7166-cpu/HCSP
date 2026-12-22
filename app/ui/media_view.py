"""中央预览区：输入素材 / 合成预览 / 最终输出 / 原始对比 四个视图 + 播放控制。

所有画面统一按「一个固定规格的画框」（默认 720×1080 竖屏）呈现：
上传的图片、视频帧、合成结果与虚拟摄像头推送使用同一套规格与同一套裁切规则，
屏幕上看到的内容和别人在虚拟摄像头里看到的内容完全一致。
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QSlider, QStyle, QTabWidget, QVBoxLayout, QWidget,
)

from ..core import result_log
from ..core.media import FrameReader, fit_frame, imread_unicode, probe
from ..core.settings import settings
from . import theme
from ..core.error_log import note_swallowed

# 只对“自绘且没有子控件”的画框使用；容器 widget 一律不要设 widget 级样式表，
# 否则会级联到所有子控件，把卡片/按钮/输入框的底色一起抹掉。
EMPTY_STYLE = "background:#0B1017;border-radius:10px;"

# ---------------------------------------------------------------- 统一画面规格
FRAME_PRESETS: dict[str, tuple[int, int]] = {
    "720x1080": (720, 1080),      # 竖屏 2:3，默认
    "1080x720": (1080, 720),      # 横屏 3:2
    "1080x1920": (1080, 1920),    # 竖屏高清 9:16
}
DEFAULT_FRAME_SIZE = "720x1080"
# v6.0.1：画布比例（720×1080 = 2:3）；所有预览控件的容器都按这个比例呈现
CANVAS_W, CANVAS_H = 720, 1080
CANVAS_RATIO = CANVAS_W / float(CANVAS_H)
THUMB_W, THUMB_H = 120, 180
MEDIA_MIN_W = 120  # 主画框容器最小宽（随可用高度自适应缩放）


def stage_dims() -> tuple[int, int]:
    """当前统一的画面规格（宽, 高）。"""
    key = str(settings.get("frame_size", DEFAULT_FRAME_SIZE) or DEFAULT_FRAME_SIZE)
    return FRAME_PRESETS.get(key, FRAME_PRESETS[DEFAULT_FRAME_SIZE])


def stage_fit() -> str:
    """fill=填满窗口（裁切多余）/ fit=完整显示（补黑边）。"""
    return "fit" if str(settings.get("frame_fit", "fill")).lower() == "fit" else "fill"


def stage_size_label() -> str:
    w, h = stage_dims()
    return f"{w}×{h}"


def stage_rect(rect: QRectF, margin: float = 0.0) -> QRectF:
    """在可用区域里取一个符合规格比例、并且尽可能大的居中画框。"""
    sw, sh = stage_dims()
    ratio = sw / float(sh)
    w = max(1.0, rect.width() - margin * 2)
    h = max(1.0, rect.height() - margin * 2)
    if w / h > ratio:
        nw, nh = h * ratio, h
    else:
        nw, nh = w, w / ratio
    return QRectF(rect.x() + margin + (w - nw) / 2,
                  rect.y() + margin + (h - nh) / 2, nw, nh)


def compose_stage_frame(frame: np.ndarray | None) -> np.ndarray | None:
    """把任意画面变成统一规格的帧（虚拟摄像头推送 / 录制 / 导出复用）。"""
    sw, sh = stage_dims()
    return fit_frame(frame, sw, sh, stage_fit())


def bgr_to_qimage(frame: np.ndarray) -> QImage:
    """BGR / 灰度 / BGRA numpy 图片 → 拥有独立内存的 QImage。

    兼容横图、竖图、单通道与带 alpha 的 PNG；任何不支持的输入返回空 QImage，
    由调用方判断 ``isNull()`` 并给出具体原因，而不是让异常吞掉显示。
    """
    if frame is None or getattr(frame, "size", 0) == 0:
        return QImage()
    try:
        arr = np.asarray(frame)
        if arr.ndim == 2:
            arr = cv2.cvtColor(arr, cv2.COLOR_GRAY2RGB)
        elif arr.ndim == 3 and arr.shape[2] == 1:
            arr = cv2.cvtColor(arr[:, :, 0], cv2.COLOR_GRAY2RGB)
        elif arr.ndim == 3 and arr.shape[2] == 3:
            arr = cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)
        elif arr.ndim == 3 and arr.shape[2] == 4:
            arr = cv2.cvtColor(arr, cv2.COLOR_BGRA2RGB)
        else:
            return QImage()
        arr = np.ascontiguousarray(arr)
        h, w, ch = arr.shape
        if h <= 0 or w <= 0:
            return QImage()
        # .copy() 让 QImage 拥有独立的数据内存，避免 numpy 数据生命周期导致显示异常
        return QImage(arr.data, int(w), int(h), int(ch * w),
                      QImage.Format.Format_RGB888).copy()
    except Exception as exc:
        note_swallowed("app/ui/media_view.py:bgr_to_qimage", exc)
        return QImage()


class CanvasBox(QWidget):
    """把画框放进一个 2:3 画布容器（默认 720×1080 比例，等比缩放居中）。

    说明：以前 ``FrameCanvas`` 只在“绘制层”画一个 720×1080 的画框，控件本身
    仍是任意宽高的横向矩形，周围大片空白；v6.0.1 起容器本身的宽高比就是 2:3，
    选图后看到的窗口即 720×1080 画布。

    v6.2.2：``fill=True`` 时画布铺满整个容器（与所在窗口同宽同高），不再套 2:3
    比例框；用于 AR 页左栏「身份源照片选择窗口」「目标图片/视频选择窗口」，
    选图后画布与窗口一致化。
    """

    def __init__(self, canvas: QWidget, *, max_w: int = CANVAS_W,
                 max_h: int = CANVAS_H, min_w: int = MEDIA_MIN_W, thumb: bool = False,
                 fill: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.canvas = canvas
        self._max_w = max(40, int(max_w))
        self._max_h = max(60, int(max_h))
        self._min_w = max(40, int(min_w))
        self._fill = bool(fill)
        self._thumb = bool(thumb) and not self._fill
        self.setObjectName("CanvasBox")
        canvas.setParent(self)
        canvas.show()
        if self._thumb:
            self.setFixedSize(self._max_w, self._max_h)
            canvas.setFixedSize(self._max_w, self._max_h)
            canvas.move(0, 0)
        else:
            canvas.setMinimumSize(1, 1)
            canvas.setMaximumSize(16777215, 16777215)
            canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            if self._fill:
                self.setMinimumSize(80, 60)

    def set_thumb_size(self, w: int, h: int) -> None:
        """缩略图随页面密度改尺寸（不重建画框，保留当前画面）。"""
        if not self._thumb:
            return
        self._max_w = max(40, int(w))
        self._max_h = max(60, int(h))
        self.setFixedSize(self._max_w, self._max_h)
        self.canvas.setFixedSize(self._max_w, self._max_h)
        self.canvas.move(0, 0)

    def _ratio(self) -> float:
        try:
            sw, sh = stage_dims()
            if sh > 0:
                return sw / float(sh)
        except Exception as exc:
            note_swallowed('app/ui/media_view.py:138 CanvasBox._ratio', exc)
        return CANVAS_RATIO

    def minimumSizeHint(self):  # noqa: N802
        if self._thumb:
            return self.sizeHint()
        if self._fill:
            # 铺满模式：画布可以跟着窗口一起收缩，但保证一个可读下限，
            # 且不把所在卡片的 minimumSizeHint 撑大（避免小窗口被迫滚动）。
            return QSize(80, max(72, self.canvas.minimumHeight()))
        ratio = self._ratio()
        return QSize(self._min_w, int(round(self._min_w / max(0.1, ratio))))

    def sizeHint(self):  # noqa: N802
        if self._thumb:
            return QSize(self._max_w, self._max_h)
        if self._fill:
            # 期望尺寸只做温和参考，实际尺寸由所在布局的 stretch 分配决定。
            return QSize(160, 120)
        # v6.2：不再返回 720×1080（会把舞台期望高度撑到 1300+）；
        # 期望尺寸给一个温和值，实际大小由 Expanding + _relayout 决定。
        return QSize(min(self._max_w, 360), min(self._max_h, 540))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._relayout()

    def _relayout(self) -> None:
        if self._thumb:
            self.canvas.setGeometry(0, 0, self._max_w, self._max_h)
            return
        if self._fill:
            w, h = self.width(), self.height()
            if w >= 2 and h >= 2:
                self.canvas.setGeometry(0, 0, w, h)
            return
        w, h = self.width(), self.height()
        if w < 2 or h < 2:
            return
        ratio = max(0.1, self._ratio())
        cw = min(self._max_w, w, int(round(h * ratio)))
        if cw < 1:
            return
        ch = int(round(cw / ratio))
        if ch > min(self._max_h, h):
            ch = min(self._max_h, h)
            cw = int(round(ch * ratio))
        self.canvas.setGeometry((w - cw) // 2, (h - ch) // 2, max(1, cw), max(1, ch))


class FrameCanvas(QWidget):
    """按统一规格画框显示一帧，支持缩放、人脸框叠加、提示条与文件拖入。"""

    fileDropped = Signal(str)

    def __init__(self, placeholder: str = "等待导入素材", parent=None,
                 min_height: int = 220, show_stage_hint: bool = True,
                 role: str = "main"):
        super().__init__(parent)
        self.setStyleSheet(EMPTY_STYLE)
        self.setAcceptDrops(True)
        self._drag_over = False
        self._pix: QPixmap | None = None
        self._frame: np.ndarray | None = None
        self._render_error = ""
        self._placeholder = placeholder
        self._banner = ""
        self._boxes: list[dict] = []
        self._selected: list[int] = []
        self._show_boxes = True
        self._zoom = 0            # 0=适应窗口；1.0=100%；2.0=200%
        self._caption = ""
        self._tag = ""
        self._base_min_h = max(120, int(min_height))
        self._show_stage_hint_default = bool(show_stage_hint)
        self._show_stage_hint = bool(show_stage_hint)
        self._role = "main"
        self._fit_override: str | None = None
        self._stage_fill = False
        self.set_role(role)

    def set_stage_fill(self, on: bool = True) -> None:
        """v6.2.2：画布铺满整个控件（不再在内部强制画 2:3 竖屏画框）。

        AR 页左栏两个选择窗口用它把「选图后的画布」与窗口一致化：画布与窗口同宽，
        图片按完整显示（fit）缩放到画布内居中；主舞台与缩略图仍走统一 2:3 画框。
        """
        self._stage_fill = bool(on)
        if self._stage_fill:
            self.setMinimumSize(80, 60)
        self.update()

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._set_drag_over(True)
            return
        super().dragEnterEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drag_over(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        urls = event.mimeData().urls()
        self._set_drag_over(False)
        if urls:
            path = urls[0].toLocalFile()
            if path:
                self.fileDropped.emit(path)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def _set_drag_over(self, on: bool) -> None:
        on = bool(on)
        if on == self._drag_over:
            return
        self._drag_over = on
        self.update()

    def is_drag_over(self) -> bool:
        return bool(self._drag_over)

    def stage_fill(self) -> bool:
        return bool(self._stage_fill)

    # ---- 画面角色：主舞台画框优先占满高度；缩略画框保持小尺寸 ----
    def set_role(self, role: str) -> None:
        self._role = role if role in ("main", "thumb") else "main"
        if self._role == "thumb":
            self._show_stage_hint = False
            self.setMinimumSize(96, 96)
            self.setMaximumSize(16777215, 16777215)
            self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            return
        self._show_stage_hint = self._show_stage_hint_default
        self.setMinimumSize(80, 60)
        self.setMaximumSize(16777215, 16777215)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def role(self) -> str:
        return self._role

    def pixmap(self) -> QPixmap:
        """兼容旧调用：返回当前画面；没有画面时返回空 QPixmap。"""
        return self._pix if self._pix is not None else QPixmap()

    def set_frame(self, frame: np.ndarray | None, caption: str = "",
                  task_id: str = "") -> None:
        self._frame = frame
        self._render_error = ""
        if frame is None or getattr(frame, "size", 0) == 0:
            self._pix = None
        else:
            pix = QPixmap()
            try:
                qimg = bgr_to_qimage(frame)
                if qimg.isNull():
                    self._render_error = "画面转换失败：无法生成 QImage"
                else:
                    pix = QPixmap.fromImage(qimg)
                    if pix.isNull():
                        self._render_error = "QImage 已生成，但 QPixmap 为空（画面无法绘制）"
            except Exception as exc:
                self._render_error = f"画面转换异常：{exc}"
                note_swallowed("app/ui/media_view.py:FrameCanvas.set_frame", exc)
            self._pix = pix if not pix.isNull() else None
            if task_id:
                height, width = (frame.shape[0], frame.shape[1]) if getattr(frame, "ndim", 0) >= 2 else (0, 0)
                result_log.log_stage(
                    task_id, "pixmap_created",
                    width=int(width), height=int(height),
                    status="ok" if self._pix is not None else "failed",
                    error=self._render_error)
        if caption:
            self._caption = caption
        # 更新后必须触发重绘，确保输出画布立即显示最新结果
        self.update()
        try:
            self.repaint()
        except Exception:
            pass

    def render_error(self) -> str:
        """最近一次 set_frame 失败的具体原因（空串表示正常）。"""
        return str(getattr(self, "_render_error", "") or "")

    def set_overlay(self, boxes: list[dict], selected: list[int], show: bool) -> None:
        self._boxes = boxes or []
        self._selected = selected or []
        self._show_boxes = show
        self.update()

    def set_banner(self, text: str) -> None:
        self._banner = text
        self.update()

    def set_caption(self, text: str) -> None:
        self._caption = text
        self.update()

    def set_tag(self, text: str) -> None:
        self._tag = text
        self.update()

    def set_zoom(self, zoom: int) -> None:
        self._zoom = zoom
        self.update()

    def set_fit_mode(self, mode: str | None) -> None:
        """覆盖本画框的呈现方式：``fit`` 完整显示，``fill`` 填满裁切。

        AI 工作台的结果图可能是横图或任意比例；沿用全局竖屏 ``fill`` 会把
        左右人物裁掉，用户看到的结果和实际文件不一致。缩略图默认完整显示，
        主舞台由页面按素材类型显式选择。
        """
        mode = str(mode or "").lower()
        self._fit_override = mode if mode in ("fit", "fill") else None
        self.update()

    def fit_mode(self) -> str:
        if self._fit_override:
            return self._fit_override
        if self._role == "thumb":
            return "fit"
        return stage_fit()

    def clear(self, placeholder: str = "") -> None:
        self._frame = None
        self._pix = None
        if placeholder:
            self._placeholder = placeholder
        self.update()

    def _layout(self, stage: QRectF) -> tuple[QRectF, QRectF, float]:
        """返回（画框内的目标矩形，源图中的取样矩形，缩放比例）。"""
        pix = self._pix
        pw, ph = float(pix.width()), float(pix.height())
        if self._zoom > 0:
            scale = float(self._zoom)
            dw, dh = pw * scale, ph * scale
            return (QRectF(stage.x() + (stage.width() - dw) / 2,
                           stage.y() + (stage.height() - dh) / 2, dw, dh),
                    QRectF(0, 0, pw, ph), scale)
        sw, sh = stage.width(), stage.height()
        if self.fit_mode() == "fit":
            scale = min(sw / pw, sh / ph)
            dw, dh = pw * scale, ph * scale
            return (QRectF(stage.x() + (sw - dw) / 2, stage.y() + (sh - dh) / 2, dw, dh),
                    QRectF(0, 0, pw, ph), scale)
        # 填满窗口：等比放大到覆盖画框，居中裁掉多余部分
        scale = max(sw / pw, sh / ph)
        src_w, src_h = sw / scale, sh / scale
        src = QRectF((pw - src_w) / 2, (ph - src_h) / 2, src_w, src_h)
        return QRectF(stage), src, scale

    def _draw_placeholder(self, p: QPainter) -> None:
        """空画框的占位文字：按可用宽度自动缩字号 + 换行，避免被画框裁掉。

        以前固定 QFont(..., 11) 居中绘制，窄画框（虚拟摄像头 2:3 小画框）
        会把“选择目标素材后显示目标画面”这类长句左右各裁掉一半。
        """
        text = self._placeholder or ""
        if not text:
            return
        margin = 8 if self._role == "thumb" else 24
        box = QRectF(self.rect().adjusted(margin, 8 if self._role == "thumb" else 16,
                                          -margin, -8 if self._role == "thumb" else -16))
        if box.width() <= 8 or box.height() <= 8:
            return
        flags = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
        size = 10 if self._role == "thumb" else 11
        while size > 8:
            font = QFont(theme.FONT_FAMILY, size)
            need = QFontMetrics(font).boundingRect(box.toRect(), flags, text)
            if need.width() <= box.width() and need.height() <= box.height():
                break
            size -= 1
        p.setPen(QColor(theme.MUTED_2))
        p.setFont(QFont(theme.FONT_FAMILY, size))
        p.drawText(box, flags, text)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect().adjusted(1, 1, -1, -1))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0B1017"))
        p.drawRoundedRect(rect, 10, 10)

        # v6.2.2：铺满模式下画布就是整个控件（与所在窗口一致化），不再套 2:3 画框
        stage = rect.adjusted(2, 2, -2, -2) if self._stage_fill else stage_rect(rect, 2.0)

        if self._pix is None:
            self._draw_placeholder(p)
            if self._banner:
                self._draw_banner(p, stage, self._banner)
            self._draw_drop_hint(p, rect)
            return

        target, source, scale = self._layout(stage)
        p.save()
        p.setClipRect(stage)
        p.drawPixmap(target, self._pix, source)
        p.restore()

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(theme.BORDER_SOFT), 1))
        p.drawRoundedRect(stage, 8, 8)

        if self._show_boxes and self._boxes and self._frame is not None:
            # 人脸框按源图坐标映射到当前画框（填满模式会带偏移）
            ox = target.x() - source.x() * scale
            oy = target.y() - source.y() * scale
            p.save()
            p.setClipRect(stage)
            for b in self._boxes:
                pid = int(b.get("pid", 0))
                x, y, w, h = b.get("bbox", [0, 0, 0, 0])
                on = pid in self._selected
                color = QColor(theme.OK if on else theme.MUTED)
                pen = QPen(color, 2 if on else 1, Qt.PenStyle.SolidLine)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                bx, by = ox + x * scale, oy + y * scale
                p.drawRect(QRectF(bx, by, w * scale, h * scale))
                txt = b.get("label", f"人物 {pid:02d}")
                p.setFont(QFont(theme.FONT_FAMILY, 8, QFont.Weight.DemiBold))
                fm = p.fontMetrics()
                tw2 = fm.horizontalAdvance(txt) + 10
                box = QRectF(bx, max(stage.y(), by - 18), tw2, 18)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(theme.OK if on else theme.MUTED))
                p.drawRoundedRect(box, 4, 4)
                p.setPen(QColor("#0B1020"))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, txt)
            p.restore()

        if self._caption:
            p.setFont(QFont(theme.FONT_FAMILY, 9))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(stage.x() + 12, stage.bottom() - 26,
                              stage.width() - 24, 20),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       self._caption)

        if self._show_stage_hint:
            p.setFont(QFont(theme.FONT_FAMILY, 8))
            p.setPen(QColor(theme.MUTED_2))
            p.drawText(QRectF(stage.right() - 96, stage.bottom() - 24, 84, 18),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{stage_size_label()} · {'填满' if self.fit_mode() == 'fill' else '完整'}")

        if self._tag:
            p.setFont(QFont(theme.FONT_FAMILY, 8, QFont.Weight.DemiBold))
            fm = p.fontMetrics()
            tw2 = fm.horizontalAdvance(self._tag) + 16
            tag = QRectF(stage.x() + 12, stage.y() + 12, tw2, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(245, 181, 68, 230))
            p.drawRoundedRect(tag, 5, 5)
            p.setPen(QColor("#1A1200"))
            p.drawText(tag, Qt.AlignmentFlag.AlignCenter, self._tag)

        if self._banner:
            self._draw_banner(p, stage, self._banner)

        self._draw_drop_hint(p, rect)

    def _draw_drop_hint(self, p: QPainter, rect: QRectF) -> None:
        """文件拖到画布上方时的落点提示（v6.2.5）。"""
        if not self._drag_over:
            return
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(theme.ACCENT), 2, Qt.PenStyle.DashLine))
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 10, 10)
        text = "松开即可导入"
        p.setFont(QFont(theme.FONT_FAMILY, 10, QFont.Weight.DemiBold))
        fm = p.fontMetrics()
        w = min(max(60.0, rect.width() - 24), fm.horizontalAdvance(text) + 28)
        box = QRectF(rect.center().x() - w / 2, rect.center().y() - 16, w, 32)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(108, 139, 255, 235))
        p.drawRoundedRect(box, 8, 8)
        p.setPen(QColor("#0B1020"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_banner(self, p: QPainter, rect, text: str) -> None:
        p.setFont(QFont(theme.FONT_FAMILY, 9, QFont.Weight.DemiBold))
        fm = p.fontMetrics()
        w = min(rect.width() - 24, fm.horizontalAdvance(text) + 28)
        h = 30
        box = QRectF(rect.center().x() - w / 2, rect.bottom() - h - 12, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(245, 181, 68, 235))
        p.drawRoundedRect(box, 8, 8)
        p.setPen(QColor("#1A1200"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)


class BeforeAfterCanvas(QWidget):
    """原图 / 合成结果拖拽滑动对比画布（Before / After Split View）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.SplitHCursor)
        self._before: QPixmap | None = None
        self._after: QPixmap | None = None
        self._split: float = 0.5
        self._dragging = False
        self._b_label = "原图"
        self._a_label = "合成结果"

    def set_labels(self, before: str = "", after: str = "") -> None:
        if before:
            self._b_label = before
        if after:
            self._a_label = after
        self.update()

    def set_frames(self, before: np.ndarray | None, after: np.ndarray | None) -> None:
        self._before = QPixmap.fromImage(bgr_to_qimage(before)) if before is not None else None
        self._after = QPixmap.fromImage(bgr_to_qimage(after)) if after is not None else None
        self.update()

    def set_split(self, ratio: float) -> None:
        self._split = max(0.02, min(0.98, float(ratio)))
        self.update()

    def split(self) -> float:
        return float(self._split)

    def is_empty(self) -> bool:
        return ((self._before is None or self._before.isNull())
                and (self._after is None or self._after.isNull()))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._update_split(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            self._update_split(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._dragging = False
        super().mouseReleaseEvent(event)

    def _update_split(self, x: float) -> None:
        w = max(1, self.width())
        self.set_split(x / w)

    @staticmethod
    def _fit_rect(pix: QPixmap, rect: QRectF) -> QRectF:
        """按比例放进画布并居中（原图与结果尺寸不一致时不拉伸）。"""
        sc = min(rect.width() / max(1, pix.width()), rect.height() / max(1, pix.height()))
        dw, dh = pix.width() * sc, pix.height() * sc
        return QRectF(rect.x() + (rect.width() - dw) / 2,
                      rect.y() + (rect.height() - dh) / 2, dw, dh)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect().adjusted(1, 1, -1, -1))
        p.setBrush(QColor("#070A0F"))
        p.setPen(QPen(QColor(theme.BORDER_SOFT), 1))
        p.drawRoundedRect(rect, 10, 10)
        before = self._before if (self._before is not None and not self._before.isNull()) else None
        after = self._after if (self._after is not None and not self._after.isNull()) else None
        if before is None and after is None:
            p.setPen(QColor(theme.MUTED_2))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "合成完成后可在此左右拖动对比原图与结果")
            return
        dest_b = self._fit_rect(before, rect) if before is not None else None
        dest_a = self._fit_rect(after, rect) if after is not None else None
        ref = dest_a or dest_b
        sx = ref.x() + ref.width() * self._split
        top, bottom = ref.top(), ref.bottom()

        if before is not None and dest_b is not None:
            p.save()
            p.setClipRect(QRectF(dest_b.x(), dest_b.y(),
                                 max(0.0, sx - dest_b.x()), dest_b.height()))
            p.drawPixmap(dest_b, before, QRectF(before.rect()))
            p.restore()
        if after is not None and dest_a is not None:
            p.save()
            p.setClipRect(QRectF(sx, dest_a.y(),
                                 max(0.0, dest_a.right() - sx), dest_a.height()))
            p.drawPixmap(dest_a, after, QRectF(after.rect()))
            p.restore()

        p.setPen(QPen(QColor("#E8EEF8"), 2))
        p.drawLine(int(sx), int(top), int(sx), int(bottom))
        cy = ref.center().y()
        p.setBrush(QColor("#6C8BFF"))
        p.setPen(QPen(QColor("#FFFFFF"), 1.5))
        p.drawEllipse(QRectF(sx - 11, cy - 11, 22, 22))
        p.setPen(QPen(QColor("#0B1020"), 1.8))
        p.drawText(QRectF(sx - 11, cy - 11, 22, 22), Qt.AlignmentFlag.AlignCenter, "↔")

        p.setFont(QFont(theme.FONT_FAMILY, 9, QFont.Weight.DemiBold))
        p.setPen(QColor("#E8EEF8"))
        if sx - ref.x() > 46:
            p.drawText(QRectF(ref.x() + 8, ref.y() + 8, 80, 20),
                       Qt.AlignmentFlag.AlignLeft, self._b_label)
        if ref.right() - sx > 68:
            p.drawText(QRectF(ref.right() - 88, ref.y() + 8, 80, 20),
                       Qt.AlignmentFlag.AlignRight, self._a_label)


class CompareCanvas(QWidget):
    """原始 / 合成 并排对比。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(EMPTY_STYLE)
        self.setMinimumHeight(220)
        self._left: QPixmap | None = None
        self._right: QPixmap | None = None
        self._ltext = "原始画面"
        self._rtext = "合成画面"

    def set_labels(self, left: str = "", right: str = "") -> None:
        if left:
            self._ltext = left
        if right:
            self._rtext = right
        self.update()

    def set_frames(self, left: np.ndarray | None, right: np.ndarray | None) -> None:
        self._left = QPixmap.fromImage(bgr_to_qimage(left)) if left is not None else None
        self._right = QPixmap.fromImage(bgr_to_qimage(right)) if right is not None else None
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = QRectF(self.rect().adjusted(1, 1, -1, -1))
        p.setBrush(QColor("#0B1017"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(rect, 10, 10)
        if self._left is None and self._right is None:
            p.setPen(QColor(theme.MUTED_2))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "导入素材后可对比原始与合成画面")
            return
        gap = 8
        stacked = rect.width() < 720      # 窄舞台上下排列，避免两张 2:3 画框被压成细条
        if stacked:
            half_h = (rect.height() - gap) / 2
            subs = [QRectF(rect.x(), rect.y() + i * (half_h + gap), rect.width(), half_h)
                    for i in range(2)]
        else:
            half_w = (rect.width() - gap) / 2
            subs = [QRectF(rect.x() + i * (half_w + gap), rect.y(), half_w, rect.height())
                    for i in range(2)]
        for sub, pm, text in zip(subs, (self._left, self._right),
                                 (self._ltext, self._rtext)):
            stage = stage_rect(sub.adjusted(4, 4, -4, -26), 0.0)
            p.setBrush(QColor("#070A0F"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(stage, 8, 8)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(theme.BORDER_SOFT), 1))
            p.drawRoundedRect(stage, 8, 8)
            if pm is not None:
                # 对比视图只做整体等比显示，不裁切，方便逐处比对
                sc = min(stage.width() / pm.width(), stage.height() / pm.height())
                dw, dh = pm.width() * sc, pm.height() * sc
                p.save()
                p.setClipRect(stage)
                p.drawPixmap(QRectF(stage.x() + (stage.width() - dw) / 2,
                                    stage.y() + (stage.height() - dh) / 2, dw, dh),
                             pm, QRectF(pm.rect()))
                p.restore()
            p.setFont(QFont(theme.FONT_FAMILY, 9, QFont.Weight.DemiBold))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(sub.x(), stage.bottom() + 4, sub.width(), 18),
                       Qt.AlignmentFlag.AlignCenter, text)


class PreviewArea(QWidget):
    """预览区整体：标签页 + 统一的播放控制条。"""

    positionChanged = Signal(int, int, float)      # 当前帧, 总帧数, 秒
    requestParams = Signal()
    snapshotRequested = Signal()

    TABS = ("输入素材", "合成预览", "最终输出", "原始对比", "滑动对比")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.reader: FrameReader | None = None
        self.target: dict | None = None
        self.persons: list[dict] = []
        self.selected: list[int] = []
        self._img_frame: np.ndarray | None = None
        self._last_frame: np.ndarray | None = None
        self._playing = False
        self._speed = 1.0
        self._cur_frame = 0
        self._output_path = ""
        self._output_tag = ""
        self._output_error = ""
        self._banner = ""
        self._audio_on = True

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.scene_label = QLabel("未选择场景")
        self.scene_label.setObjectName("Muted")
        # 窄屏（三栏/2:3 画布）下文件名可能超宽：允许换行并释放最小宽度，避免文字被裁切
        self.scene_label.setWordWrap(True)
        self.scene_label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                       QSizePolicy.Policy.Preferred)
        self.scene_label.setMinimumWidth(0)
        head.addWidget(self.scene_label)
        head.addStretch(1)
        self.box_check = QCheckBox("显示人脸框")
        self.box_check.setChecked(True)
        self.box_check.toggled.connect(self._refresh_overlay)
        head.addWidget(self.box_check)
        self.snap_btn = QPushButton("截图")
        self.snap_btn.setObjectName("Ghost")
        self.snap_btn.clicked.connect(self.snapshotRequested)
        head.addWidget(self.snap_btn)
        v.addLayout(head)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.canvas_input = FrameCanvas("导入目标素材后在此预览")
        self.canvas_preview = FrameCanvas("合成预览将在此显示")
        self.canvas_output = FrameCanvas("尚未生成正式输出")
        self.canvas_compare = CompareCanvas()
        # v6.2.5：原图 / 结果 拖拽滑动对比（与 AR 页同一组件）
        self.canvas_before_after = BeforeAfterCanvas()
        self.canvas_before_after.set_labels("原图", "合成结果")
        for name, w in zip(self.TABS, (self.canvas_input, self.canvas_preview,
                                       self.canvas_output, self.canvas_compare,
                                       self.canvas_before_after)):
            page = QWidget()
            pl = QVBoxLayout(page)
            pl.setContentsMargins(8, 8, 8, 8)
            if isinstance(w, FrameCanvas):
                pl.addWidget(CanvasBox(w, max_w=CANVAS_W, max_h=CANVAS_H, min_w=MEDIA_MIN_W))
            else:
                pl.addWidget(w)
            self.tabs.addTab(page, name)
        v.addWidget(self.tabs, 1)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # ---- 控制条 ----
        bar = QFrame()
        bar.setObjectName("PlayerBar")
        bar.setStyleSheet("QFrame#PlayerBar{background:#11161E;border:1px solid #1A222B;"
                          "border-radius:9px;}")
        h = QHBoxLayout(bar)
        h.setContentsMargins(10, 6, 10, 6)
        h.setSpacing(8)

        self.play_btn = QPushButton()
        self.play_btn.setFixedSize(34, 30)
        self.play_btn.setObjectName("Primary")
        self.play_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.play_btn.setIconSize(QSize(14, 14))
        self.play_btn.clicked.connect(self.toggle_play)
        h.addWidget(self.play_btn)

        self.prev_btn = QPushButton()
        self.prev_btn.setFixedWidth(34)
        self.prev_btn.setToolTip("上一帧")
        self.prev_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaSkipBackward))
        self.prev_btn.setIconSize(QSize(14, 14))
        self.prev_btn.clicked.connect(lambda: self.step(-1))
        h.addWidget(self.prev_btn)

        self.next_btn = QPushButton()
        self.next_btn.setFixedWidth(34)
        self.next_btn.setToolTip("下一帧")
        self.next_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaSkipForward))
        self.next_btn.setIconSize(QSize(14, 14))
        self.next_btn.clicked.connect(lambda: self.step(1))
        h.addWidget(self.next_btn)

        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.sliderMoved.connect(self._seek_to)
        h.addWidget(self.seek, 1)

        self.time_label = QLabel("00:00:00 / 00:00:00")
        self.time_label.setObjectName("Muted2")
        self.time_label.setMinimumWidth(130)
        h.addWidget(self.time_label)

        self.speed = QComboBox()
        self.speed.addItems(["0.5×", "1.0×", "1.5×", "2.0×"])
        self.speed.setCurrentText("1.0×")
        self.speed.setFixedWidth(74)
        self.speed.currentTextChanged.connect(self._on_speed)
        h.addWidget(self.speed)

        self.zoom = QComboBox()
        self.zoom.addItems(["适应窗口", "100%", "200%"])
        self.zoom.setFixedWidth(96)
        self.zoom.currentIndexChanged.connect(self._on_zoom)
        h.addWidget(self.zoom)

        self.audio_btn = QPushButton()
        self.audio_btn.setFixedWidth(34)
        self.audio_btn.setToolTip("预览音频开关（导出时是否保留音轨由参数决定）")
        self.audio_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaVolume))
        self.audio_btn.setIconSize(QSize(14, 14))
        self.audio_btn.clicked.connect(self._toggle_audio)
        h.addWidget(self.audio_btn)
        v.addWidget(bar)

        # ---- 播放器 ----
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.audio = QMediaPlayer(self)
        self.audio_out = QAudioOutput(self)
        self.audio_out.setVolume(0.8)
        self.audio.setAudioOutput(self.audio_out)
        self._set_transport_enabled(False)

    # ------------------------------------------------------------------
    def resizeEvent(self, event) -> None:  # noqa: N802
        """播放条随舞台宽度收放：窄舞台先收起倍速/缩放/音量，保住时间与进度。"""
        super().resizeEvent(event)
        if not hasattr(self, "speed"):
            return
        compact = self.width() < 760
        for w in (self.speed, self.zoom, self.audio_btn):
            w.setVisible(not compact)

    def _set_transport_enabled(self, on: bool) -> None:
        for w in (self.play_btn, self.prev_btn, self.next_btn, self.seek,
                  self.speed, self.audio_btn):
            w.setEnabled(on)

    def load_target(self, target: dict | None, source_path: str = "") -> None:
        self.stop()
        # 页面 refresh() 会反复调用本方法。目标没换时保留最后一次正式输出，
        # 否则用户切到别的页面再回来，结果画框会被清空（实际文件还在）。
        old = self.target or {}
        new_path = str((target or {}).get("path") or "")
        old_path = str(old.get("path") or "")
        same_target = bool(target and new_path and new_path == old_path
                           and str(target.get("kind") or "image")
                           == str(old.get("kind") or "image"))
        self.target = target
        # 刷新素材预览时（target 为 None）不得清除当前有效输出；
        # 只有切换到“另一个目标素材”才重置输出画布。
        if target is not None and not same_target:
            self._output_path = ""
            self._output_tag = ""
            self._output_error = ""
            self.canvas_output.clear("尚未生成正式输出")
            self.canvas_output.set_tag("")
            self.canvas_compare.set_frames(None, None)
            self.canvas_before_after.set_frames(None, None)
        if not target:
            for c in (self.canvas_input, self.canvas_preview):
                c.clear("导入目标素材后在此预览")
                c.set_banner("")
            self.canvas_before_after.set_frames(None, None)
            self.scene_label.setText("未选择场景")
            self._set_transport_enabled(False)
            return
        path = target.get("path", "")
        kind = target.get("kind", "image")
        # 图片素材完整显示；视频仍沿用全局画框策略（虚拟摄像头链路需要 fill）。
        for c in (self.canvas_input, self.canvas_preview):
            c.set_fit_mode("fit" if kind == "image" else None)
        self.scene_label.setText(f"{target.get('name', '')} · {kind_cn(kind)}")
        if kind == "video":
            self.reader = FrameReader(path)
            if not self.reader.is_open:
                self.canvas_input.clear("视频无法打开")
                return
            self._cur_frame = 0
            frame = self.reader.read_at(0)
            self._img_frame = None
            self._last_frame = frame
            self.canvas_input.set_frame(frame)
            self.canvas_preview.set_frame(frame)
            self.canvas_compare.set_frames(frame, frame)
            self.canvas_before_after.set_frames(frame, None)
            self.seek.setRange(0, max(0, self.reader.frame_count - 1))
            self.seek.setValue(0)
            self._update_time()
            self._set_transport_enabled(True)
            self._setup_audio(path)
        else:
            self.reader = None
            frame = imread_unicode(path)
            self._img_frame = frame
            self.canvas_input.set_frame(frame)
            self.canvas_preview.set_frame(frame)
            self.canvas_compare.set_frames(frame, frame)
            self.canvas_before_after.set_frames(frame, None)
            self.canvas_input.set_caption(f"{frame.shape[1]}×{frame.shape[0]}" if frame is not None else "")
            self.canvas_preview.set_caption(self.canvas_input._caption)
            self.seek.setRange(0, 0)
            self.time_label.setText("静态图片")
            self._set_transport_enabled(False)
            self.audio.stop()
        self._refresh_overlay()

    def set_display_fit(self, mode: str | None) -> None:
        """设置主舞台三个画框的呈现方式（AI 图片工作台用 fit 完整显示）。"""
        for c in (self.canvas_input, self.canvas_preview, self.canvas_output):
            c.set_fit_mode(mode)
        self.update()

    def set_persons(self, persons: list[dict], selected: list[int]) -> None:
        self.persons = persons or []
        self.selected = selected or []
        self._refresh_overlay()

    def _refresh_overlay(self) -> None:
        show = self.box_check.isChecked()
        for c in (self.canvas_input, self.canvas_preview):
            c.set_overlay(self.persons, self.selected, show)
        self._render_compare()

    def _render_compare(self) -> None:
        frame = None
        if self._img_frame is not None:
            frame = self._img_frame
        elif self.reader is not None and self._frame_cache is not None:
            frame = self._frame_cache
        if frame is None:
            return
        right = frame
        if self.box_check.isChecked() and self.persons:
            right = frame.copy()
            for b in self.persons:
                pid = int(b.get("pid", 0))
                x, y, w, h = b.get("bbox", [0, 0, 0, 0])
                color = (80, 220, 120) if pid in self.selected else (140, 150, 165)
                cv2.rectangle(right, (x, y), (x + w, y + h), color, 2)
        self.canvas_compare.set_frames(frame, right)

    @property
    def _frame_cache(self) -> np.ndarray | None:
        return getattr(self, "_last_frame", None)

    def _compare_before(self) -> np.ndarray | None:
        """滑动对比里的「原图」：静态图取目标图，视频取当前预览帧。"""
        if self._img_frame is not None:
            return self._img_frame
        return self._frame_cache

    def set_banner(self, text: str) -> None:
        self._banner = text
        self.canvas_preview.set_banner(text)

    def set_tag(self, text: str) -> None:
        self.canvas_input.set_tag(text)
        self.canvas_preview.set_tag(text)
        self.canvas_compare.set_labels("原始画面",
                                       "合成画面（未换脸）" if text else "合成画面")

    def show_output_error(self, message: str, tag: str = "") -> None:
        """结果显示失败时给出具体原因，不把失败伪装成成功。"""
        text = str(message or "结果无法显示")
        self._output_error = text
        self.canvas_output.clear(text)
        self.canvas_output.set_tag(tag)
        self.canvas_output.set_caption(text)
        self.canvas_output.update()

    def show_output(self, path: str, tag: str = "", task_id: str = "",
                    switch_tab: bool = True) -> bool:
        """显示最终输出；返回是否成功显示，并把失败原因写到画布与诊断日志。"""
        self._output_path = str(path or "")
        self._output_tag = tag
        self._output_error = ""
        if not path:
            self.canvas_output.clear("尚未生成正式输出")
            self.canvas_output.set_tag("")
            return False
        p = Path(path)
        if task_id:
            result_log.log_stage(task_id, "output_path_received",
                                 output_path=str(p), status="received")
        if not p.exists():
            msg = f"输出文件不存在：{p.name}"
            self.show_output_error(msg, tag)
            if task_id:
                result_log.log_stage(task_id, "output_file_verified",
                                     output_path=str(p), status="failed", error=msg)
            return False
        try:
            size = p.stat().st_size
        except OSError as exc:
            msg = f"输出文件无法访问：{p.name}（{exc}）"
            self.show_output_error(msg, tag)
            if task_id:
                result_log.log_stage(task_id, "output_file_verified",
                                     output_path=str(p), status="failed", error=msg)
            return False
        if size <= 0:
            msg = f"输出文件为空（0 字节）：{p.name}"
            self.show_output_error(msg, tag)
            if task_id:
                result_log.log_stage(task_id, "output_file_verified",
                                     output_path=str(p), file_size=size,
                                     status="failed", error=msg)
            return False
        if task_id:
            result_log.log_stage(task_id, "output_file_verified",
                                 output_path=str(p), file_size=size, status="ok")
        is_video = p.suffix.lower() in {".mp4", ".mov", ".mkv", ".avi", ".wmv",
                                        ".flv", ".m4v", ".mpg", ".mpeg", ".webm"}
        frame = None
        decode_error = ""
        if is_video:
            cap = cv2.VideoCapture(str(p))
            if cap.isOpened():
                ok, f = cap.read()
                frame = f if (ok and f is not None) else None
            cap.release()
            if frame is None:
                decode_error = "输出视频无法打开或没有可读取的画面"
        else:
            frame = imread_unicode(p)
            if frame is None or getattr(frame, "size", 0) == 0:
                frame = None
                decode_error = "输出图片无法解码（格式错误或文件损坏）"
        if frame is None:
            msg = decode_error or "输出文件无法读取"
            self.show_output_error(msg, tag)
            if task_id:
                result_log.log_stage(task_id, "output_image_decoded",
                                     output_path=str(p), file_size=size,
                                     status="failed", error=msg)
            return False
        height, width = int(frame.shape[0]), int(frame.shape[1])
        if task_id:
            result_log.log_stage(task_id, "output_image_decoded",
                                 output_path=str(p), file_size=size,
                                 width=width, height=height, status="ok")
        if is_video:
            self.canvas_output.set_fit_mode(None)
        else:
            # 结果图片必须完整可见；横图不能因全局竖屏 fill 被裁掉两侧。
            self.canvas_output.set_fit_mode("fit")
        cap_text = f"{width}×{height}"
        if is_video:
            info = probe(p)
            if info is not None:
                cap_text += f" · {info.duration:.1f}s · {info.fps:.2f}fps"
        caption = f"{p.name} · {cap_text}"
        self.canvas_output.set_frame(frame, caption, task_id=task_id)
        self.canvas_output.set_tag(tag)
        if self.canvas_output.pixmap().isNull():
            msg = (self.canvas_output.render_error()
                   or "输出文件已读取，但画布无法创建 QPixmap")
            self.show_output_error(msg, tag)
            if task_id:
                result_log.log_stage(task_id, "preview_updated",
                                     output_path=str(p), file_size=size,
                                     width=width, height=height,
                                     status="failed", error=msg)
            return False
        # v6.2.5：滑动对比——左边是目标素材原图，右边是刚生成的输出
        self.canvas_before_after.set_frames(self._compare_before(), frame)
        self.canvas_output.set_caption(caption)
        self.canvas_output.update()
        if switch_tab:
            self.tabs.setCurrentIndex(2)
        if task_id:
            result_log.log_stage(task_id, "preview_updated",
                                 output_path=str(p), file_size=size,
                                 width=width, height=height, status="ok")
        return True

    # ------------------------------------------------------------------
    def _setup_audio(self, path: str) -> None:
        try:
            self.audio.stop()
            self.audio.setSource(QUrl.fromLocalFile(path))
            self.audio.setPosition(0)
        except Exception as exc:
            note_swallowed('app/ui/media_view.py:1019 PreviewArea._setup_audio', exc)

    def _toggle_audio(self) -> None:
        self._audio_on = not self._audio_on
        icon = (QStyle.StandardPixmap.SP_MediaVolume if self._audio_on
                else QStyle.StandardPixmap.SP_MediaVolumeMuted)
        self.audio_btn.setIcon(self.style().standardIcon(icon))
        try:
            self.audio_out.setMuted(not self._audio_on)
        except Exception as exc:
            note_swallowed('app/ui/media_view.py:1029 PreviewArea._toggle_audio', exc)

    def toggle_play(self) -> None:
        if self.reader is None:
            return
        if self._playing:
            self.pause()
        else:
            self.play()

    def play(self) -> None:
        if self.reader is None or not self.reader.is_open:
            return
        if self._cur_frame >= self.reader.frame_count - 1:
            self._cur_frame = 0
            self.reader.read_at(0)
        self._playing = True
        self.play_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPause))
        interval = max(12, int(1000 / (self.reader.fps * self._speed)))
        self.timer.start(interval)
        try:
            if self._audio_on and self.audio.source().isValid():
                self.audio.play()
                self.audio.setPosition(int(self._cur_frame / self.reader.fps * 1000))
        except Exception as exc:
            note_swallowed('app/ui/media_view.py:1054 PreviewArea.play', exc)

    def pause(self) -> None:
        self._playing = False
        self.play_btn.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.timer.stop()
        try:
            self.audio.pause()
        except Exception as exc:
            note_swallowed('app/ui/media_view.py:1063 PreviewArea.pause', exc)

    def stop(self) -> None:
        self.pause()
        if self.reader is not None:
            self.reader.release()
            self.reader = None
        try:
            self.audio.stop()
        except Exception as exc:
            note_swallowed('app/ui/media_view.py:1073 PreviewArea.stop', exc)
        self._last_frame = None

    def step(self, delta: int) -> None:
        if self.reader is None:
            return
        self.pause()
        self._seek_to_index(self._cur_frame + delta)

    def _tick(self) -> None:
        if self.reader is None:
            return
        frame = self.reader.read_next()
        if frame is None:
            self.pause()
            self._cur_frame = max(0, self.reader.frame_count - 1)
            return
        self._cur_frame = self.reader.index
        self._last_frame = frame
        self._render_pair(frame)
        self.seek.blockSignals(True)
        self.seek.setValue(self._cur_frame)
        self.seek.blockSignals(False)
        self._update_time()
        self.positionChanged.emit(self._cur_frame, self.reader.frame_count,
                                  self._cur_frame / max(1e-6, self.reader.fps))

    def _render_pair(self, frame: np.ndarray) -> None:
        self.canvas_input.set_frame(frame)
        self.canvas_preview.set_frame(frame)
        self._render_compare()

    def _seek_to(self, value: int) -> None:
        self._seek_to_index(value)

    def _seek_to_index(self, idx: int) -> None:
        if self.reader is None:
            return
        idx = max(0, min(idx, self.reader.frame_count - 1))
        frame = self.reader.read_at(idx)
        if frame is None:
            return
        self._cur_frame = idx
        self._last_frame = frame
        self._render_pair(frame)
        self._update_time()
        try:
            if self._audio_on and self._playing:
                self.audio.setPosition(int(idx / self.reader.fps * 1000))
        except Exception as exc:
            note_swallowed('app/ui/media_view.py:1123 PreviewArea._seek_to_index', exc)
        self.positionChanged.emit(idx, self.reader.frame_count, idx / max(1e-6, self.reader.fps))

    def _update_time(self) -> None:
        if self.reader is None:
            return
        fps = self.reader.fps
        cur = self._cur_frame / fps
        total = self.reader.frame_count / fps
        self.time_label.setText(f"{fmt_time(cur)} / {fmt_time(total)}")

    def _on_speed(self, text: str) -> None:
        try:
            self._speed = float(text.replace("×", ""))
        except Exception:
            self._speed = 1.0
        if self._playing:
            self.pause()
            self.play()

    def _on_zoom(self, index: int) -> None:
        z = {0: 0, 1: 1.0, 2: 2.0}.get(index, 0)
        for c in (self.canvas_input, self.canvas_preview, self.canvas_output):
            c.set_zoom(z)

    def _on_tab_changed(self, index: int) -> None:
        if index == 1:
            self.set_banner(self._banner)
        if index == 3:
            self._render_compare()
        if index == 2 and self._output_path:
            self.show_output(self._output_path, self._output_tag, switch_tab=False)
        if index == 4 and self._output_path and self.canvas_before_after.is_empty():
            self.show_output(self._output_path, self._output_tag, switch_tab=False)

    def _capture_frame(self) -> np.ndarray | None:
        if self._img_frame is not None:
            return self._img_frame
        if self.reader is None:
            return None
        return self.reader.read_at(self._cur_frame)

    def bind_scene_label(self, text: str) -> None:
        self.scene_label.setText(text)

    # ---- 对外接口 ----
    def capture_frame(self) -> np.ndarray | None:
        return self._capture_frame()

    def seek_seconds(self, seconds: float) -> None:
        if self.reader is None:
            return
        self._seek_to_index(int(seconds * self.reader.fps))


def kind_cn(kind: str) -> str:
    return {"image": "照片", "video": "视频", "camera": "摄像头"}.get(kind, kind)


def fmt_time(seconds: float) -> str:
    s = int(max(0, seconds))
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"
