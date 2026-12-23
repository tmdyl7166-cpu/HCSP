"""AR 手动合成：左上是来源、左下是目标，右上是预览、右下是输出进度。"""
from __future__ import annotations

import os
import time
from threading import Event
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal, QTimer
from PySide6.QtGui import QDesktopServices, QPixmap, QImage
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ..ai import assistant
from ..application.service_container import service_container
from ..core.faces import FaceDetector, analyze_target, headshot_from_image
from ..core.media import FrameReader, imread_unicode, make_thumbnail, probe
from ..core.paths import OUTPUTS_DIR, TEMP_DIR
from ..core.settings import settings
from . import layout_tokens as T
from . import theme
from .common import Card, DropCard, ElidedLabel, Pill, label
from .media_view import BeforeAfterCanvas, CanvasBox, FrameCanvas
from .pages import BasePage, page_header
from .studio import StagePanel, StudioActionBar, StudioShell, rail_host
from ..core.support import require_model_ready
from ..core.error_log import note_swallowed


IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif")
VIDEO_EXT = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")


class _AnalyzeWorker(QThread):
    """目标素材人物识别；视频抽样识别可能耗时，不能卡界面。"""

    progress = Signal(int, int)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, path: str, out_dir: str, parent=None):
        super().__init__(parent)
        self.path = path
        self.out_dir = out_dir

    def run(self) -> None:
        try:
            res = analyze_target(
                self.path, self.out_dir, detector=FaceDetector(),
                samples=12, progress=lambda a, b: self.progress.emit(a, b))
            self.done.emit(res)
        except Exception as exc:
            self.failed.emit(f"识别人物失败：{exc}")


class _RunWorker(QThread):
    """手动合成任务：不走 AI 规划，直接使用规则方案执行。"""

    progress = Signal(int, str)
    done = Signal(dict)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, source: str, target: str, out_dir: str, parent=None):
        super().__init__(parent)
        self.source = source
        self.target = target
        self.out_dir = out_dir
        self._cancel_requested = Event()

    def cancel(self) -> None:
        """Request cooperative cancellation at the next pipeline checkpoint."""
        self._cancel_requested.set()

    def _report_progress(self, pct: int, message: str) -> None:
        # assistant.run_image checks progress between real pipeline stages. Do
        # not cancel after its export checkpoint: the output may already exist.
        if self._cancel_requested.is_set() and int(pct) < 84:
            raise assistant.Cancelled("用户取消了图片合成")
        self.progress.emit(int(pct), str(message))

    def run(self) -> None:
        try:
            req = "手动合成：把来源照片里的脸换到目标画面的全部人脸上，保持自然"
            if Path(self.target).suffix.lower() in VIDEO_EXT:
                res = assistant.run_video(
                    self.source, self.target, req, self.out_dir,
                    progress=self._report_progress,
                    use_ai=False, threshold_override=0.45, quality_mode="sample",
                    force_restore=False)
            else:
                res = assistant.run_image(
                    self.source, self.target, req, self.out_dir,
                    progress=self._report_progress,
                    use_ai=False, threshold_override=0.45, optimize=False)
            self.done.emit(res)
        except assistant.Cancelled as exc:
            self.cancelled.emit(str(exc) or "用户取消了合成任务")
        except Exception as exc:
            self.failed.emit(str(exc))


class _OptimizeWorker(QThread):
    """合成完成后交给 AI 做二次优化（本地规则 + 可选大模型工具调用）。"""

    progress = Signal(int, str)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, path: str, *, source_path: str = "", goal: str = "",
                 out_dir: str = "", use_ai: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.path = path
        self.source_path = source_path
        self.goal = goal
        self.out_dir = out_dir
        self.use_ai = use_ai

    def run(self) -> None:
        try:
            res = assistant.optimize_output(
                self.path, source_path=self.source_path, goal=self.goal,
                out_dir=self.out_dir, use_ai=self.use_ai,
                progress=lambda p, m: self.progress.emit(int(p), str(m)))
            self.done.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class ArPage(BasePage):
    """AR 自动合成（v6.0.0）：3 个窗口 + 全自动合成 + 默认优化增强。

    窗口：
    1. 身份源照片选择窗口：选择正脸照片后自动识别人脸并裁剪大头照；
    2. 目标图片/视频选择窗口：选择目标后自动识别人物；
    3. 最终合成照片窗口：合成结果自动展示（默认优化增强）。

    流程：选好两者后自动分析 → 自动调用本地换脸引擎替换全部人脸 →
    自动执行画质修复 / 身份校验 / 边缘融合，保留更好的一版。
    界面不再提供「识别」按钮、人物勾选框、AI 优化复选框、手动合成按钮。
    """

    def build(self) -> None:
        self.v.setContentsMargins(0, 0, 0, 0)
        self._source_path = ""
        self._target_path = ""
        self._persons: list[dict] = []
        self._target_info = None
        self._analyzer: _AnalyzeWorker | None = None
        self._runner: _RunWorker | None = None
        self._result: dict = {}
        self._t0 = 0.0
        # 视频循环预览
        self._preview_reader: FrameReader | None = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._preview_timer.timeout.connect(self._preview_tick)
        self._face_cards: list[QWidget] = []
        self._face_detector = None
        self._opt_worker: _OptimizeWorker | None = None
        self._opt_result: dict = {}
        self._result_stale = False

        head = page_header(
            "AR 自动合成",
            "① 身份源 ② 目标素材 ③ 合成结果（自动优化）")

        rail, rail_lay = rail_host()
        self.rail = rail

        # ---- 卡片 1：身份源照片 ----
        self.source_card = DropCard("身份源照片", accept="jpg,jpeg,png,webp,bmp")
        self.source_card.fileDropped.connect(self.set_source)
        self.source_view = FrameCanvas("还没有身份源照片（可把图片拖到这里）", min_height=84, role="thumb")
        # v6.2.2：选图后的画布与窗口一致化（铺满卡片宽度并随窗口高度放大），
        # 不再固定 96×144 的小缩略图居中显示
        self.source_view.set_stage_fill(True)
        self.source_view.fileDropped.connect(self.set_source)
        self.source_view_box = CanvasBox(self.source_view, fill=True)
        self.source_card.box.addWidget(self.source_view_box, 1)
        sh = QHBoxLayout()
        sh.setSpacing(6)
        self.source_pill = Pill("未选择", "muted")
        sh.addWidget(self.source_pill)
        self.source_info = ElidedLabel("选择一张正脸照片作为身份来源", "Muted2")
        sh.addWidget(self.source_info, 1)
        self.source_card.box.addLayout(sh)
        self.btn_source = QPushButton("选择身份源照片")
        self.btn_source.setFixedHeight(30)
        self.btn_source.clicked.connect(self.choose_source)
        self.source_card.box.addWidget(self.btn_source)
        # v6.2.2：两张卡平分左栏高度，画布随卡片一起长高（无滚动、不留空白）
        rail_lay.addWidget(self.source_card, 1)

        # ---- 卡片 2：目标图片/视频 ----
        self.target_card = DropCard("目标图片/视频", accept="jpg,jpeg,png,webp,bmp,mp4,mov,mkv,avi,webm")
        self.target_card.fileDropped.connect(self.set_target)
        self.target_view = FrameCanvas("还没有目标素材（可把图片/视频拖到这里）", min_height=84, role="thumb")
        # v6.2.2：同上，画布铺满窗口（与身份源窗口同宽、同策略）
        self.target_view.set_stage_fill(True)
        self.target_view.fileDropped.connect(self.set_target)
        self.target_view_box = CanvasBox(self.target_view, fill=True)
        self.target_card.box.addWidget(self.target_view_box, 1)
        th = QHBoxLayout()
        th.setSpacing(6)
        self.target_pill = Pill("未选择", "muted")
        th.addWidget(self.target_pill)
        self.target_info = ElidedLabel("支持图片或视频", "Muted2")
        self.target_info.setToolTip("选择目标素材后会自动识别人物并开始合成")
        th.addWidget(self.target_info, 1)
        self.target_card.box.addLayout(th)
        tb = QHBoxLayout()
        tb.setSpacing(6)
        self.btn_target = QPushButton("选择目标素材")
        self.btn_target.setFixedHeight(30)
        self.btn_target.clicked.connect(self.choose_target)
        tb.addWidget(self.btn_target, 1)
        self.target_card.box.addLayout(tb)
        self.person_summary = ElidedLabel("未识别人物", "Muted2")
        self.target_card.box.addWidget(self.person_summary)
        # 兼容旧引用：人物文本仍写入隐藏控件，不占布局高度
        self.person_view = QPlainTextEdit()
        self.person_view.hide()
        self.person_view.setReadOnly(True)
        rail_lay.addWidget(self.target_card, 1)

        # ---- 卡片 3：最终合成照片（中央舞台）----
        self.preview_view = FrameCanvas("选择目标素材后显示目标画面", min_height=160)
        self.out_view = FrameCanvas("合成结果会显示在这里", min_height=160)
        self.preview_view.set_fit_mode("fit")
        self.out_view.set_fit_mode("fit")
        self.face_strip = QWidget()
        self.face_strip_layout = QHBoxLayout(self.face_strip)
        self.face_strip_layout.setContentsMargins(0, 0, 0, 0)
        self.face_strip_layout.setSpacing(T.SPACE_S)
        self.face_strip_layout.addStretch(1)
        self.face_strip.hide()
        self.preview_hint = label("", "Muted2", wrap=False)
        self.preview_hint.hide()
        # 进度条：舞台 footer 单行（进度 + 时间 + 预估）
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(140)
        self.time_label = ElidedLabel("输出时长：— · 处理进度：待开始", "Muted2")
        self.time_label.setMinimumWidth(200)
        self.cost_hint = ElidedLabel("", "Muted2")
        self.cost_hint.setToolTip(
            "按当前换脸模型与像素增强估算；CPU 实测基线，实际随素材与机器波动")
        self.out_path = label("", "Hint", wrap=False)
        self.out_path.hide()
        self.ai_note = label("", "Muted2", wrap=False)
        self.ai_note.hide()
        self.out_card = Card()
        orow = QHBoxLayout()
        orow.setContentsMargins(0, 0, 0, 0)
        orow.setSpacing(8)
        orow.addWidget(self.progress)
        orow.addWidget(self.time_label, 1)
        orow.addWidget(self.cost_hint, 1)
        self.out_card.box.addLayout(orow)
        footer = QWidget()
        fv = QVBoxLayout(footer)
        fv.setContentsMargins(0, 0, 0, 0)
        fv.setSpacing(4)
        fv.addWidget(self.face_strip)
        fv.addWidget(self.out_card)
        self.compare_view = BeforeAfterCanvas()
        self.compare_view.set_labels("目标原图", "最终合成")
        stage_panel = StagePanel(
            [("目标预览", CanvasBox(self.preview_view)),
             ("最终合成照片", CanvasBox(self.out_view)),
             ("滑动对比", self.compare_view)],
            title="最终合成照片",
            subtitle="",
            footer=footer)
        self.preview_card = stage_panel
        self.stage_panel = stage_panel

        action = StudioActionBar()
        self.auto_hint = ElidedLabel("请选择身份源和目标素材", "Muted2")
        action.row.addWidget(self.auto_hint, 1)
        self.btn_open = QPushButton("打开输出目录")
        self.btn_open.setObjectName("Ghost")
        self.btn_open.setFixedHeight(34)
        self.btn_open.clicked.connect(self.open_output)
        action.add(self.btn_open)
        self.btn_run = QPushButton("确认合成")
        self.btn_run.setObjectName("Primary")
        self.btn_run.setFixedHeight(34)
        self.btn_run.setMinimumWidth(140)
        self.btn_run.setToolTip("确认素材无误后点击开始合成；合成完成后自动做优化增强")
        self.btn_run.setEnabled(False)
        self.btn_run.clicked.connect(self.run_auto)
        action.add(self.btn_run)
        self.btn_cancel_run = QPushButton("取消合成")
        self.btn_cancel_run.setObjectName("Ghost")
        self.btn_cancel_run.setFixedHeight(34)
        self.btn_cancel_run.setVisible(False)
        self.btn_cancel_run.clicked.connect(self.cancel_run)
        action.add(self.btn_cancel_run)

        shell = StudioShell(head, rail, stage_panel, action,
                            rail_width=T.STUDIO_AR_RAIL_W,
                            rail_min_width=T.STUDIO_RAIL_MIN_W,
                            stage_min_width=T.STUDIO_STAGE_MIN_W,
                            stage_min_height=T.STUDIO_STAGE_MIN_H)
        self.shell = shell
        self.area = shell
        self.v.addWidget(shell)

    def _set_person_info(self, text: str) -> None:
        """人物信息同时写入隐藏的旧文本框与可见单行摘要。"""
        raw = str(text or "")
        try:
            self.person_view.setPlainText(raw)
        except Exception as exc:
            note_swallowed('app/ui/ar_page.py:297 ArPage._set_person_info', exc)
        self.person_summary.setText(raw.replace("\n", " · "))

    def apply_density(self, density: str) -> None:
        m = T.density_metrics(density)
        shell = getattr(self, "shell", None)
        if shell is not None:
            shell.apply_density(density)
        # v6.2.2：两张卡的画布已改为铺满窗口（CanvasBox fill 模式），不再设固定缩略图
        # 尺寸；这里只把该密度的缩略图高度作为画布的最小高度下限，避免小窗口把画布压扁。
        th = T.thumb_size(density)
        for attr in ("source_view", "target_view"):
            view = getattr(self, attr, None)
            if view is not None:
                view.setMinimumHeight(int(th[1]))
                box = view.parentWidget()
                if box is not None:
                    box.updateGeometry()
        pad_v, pad_h = m["card_pad"]
        for card in self.findChildren(Card):
            card.apply_density(pad_v, pad_h, int(m["gap"]) // 2 or 6)
        rail_lay = getattr(self.rail, "layout", lambda: None)()
        if rail_lay is not None:
            rail_lay.setSpacing(int(m["gap"]))

    def reset_scroll(self) -> None:
        shell = getattr(self, "shell", None)
        sc = getattr(shell, "rail_scroll", None) if shell is not None else None
        if sc is not None:
            try:
                sc.verticalScrollBar().setValue(0)
            except Exception as exc:
                note_swallowed('app/ui/ar_page.py:329 ArPage.reset_scroll', exc)

    # ------------------------------------------------------------------
    def _pick_image(self, title: str) -> str:
        path, _ = QFileDialog.getOpenFileName(
            self, title, str(OUTPUTS_DIR),
            "图片 (*.jpg *.jpeg *.png *.webp *.bmp *.tif)")
        return path

    def choose_source(self) -> None:
        path = self._pick_image("选择身份源照片")
        if not path:
            return
        self.set_source(path)

    def set_source(self, path: str) -> None:
        """设置身份源照片（自动识别人脸并裁大头照；不自动开始合成）。"""
        if not path:
            return
        self._source_path = str(path)
        self.source_pill.setText("已选择")
        self.source_pill.set_kind("ok")
        self.source_info.setText(Path(path).name)
        self._show_source_headshot(path)
        self._refresh_cost_hint()
        self._mark_stale()
        self._update_run_state()

    def _show_source_headshot(self, path: str) -> None:
        """身份源照片：自动识别人脸后只呈现裁剪出来的那一张竖版大头照。"""
        img = imread_unicode(path)
        if self._face_detector is None:
            try:
                self._face_detector = FaceDetector()
            except Exception:
                self._face_detector = False
        crop, found = headshot_from_image(img, None, self._face_detector or None)
        if crop is not None and found:
            self.source_view.set_frame(crop, "已自动识别人脸 · 大头照")
            self.source_pill.setText("大头照已就绪")
            self.source_pill.set_kind("ok")
            return
        self._show_image(self.source_view, path)
        self.source_pill.setText("未识别到正脸")
        self.source_pill.set_kind("warn")
        self.source_info.setText(
            f"{Path(path).name} · 未识别到清晰正脸，建议换一张正脸照片")

    def choose_target(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择目标素材", str(OUTPUTS_DIR),
            "图片或视频 (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.mp4 *.mov *.mkv *.avi *.webm)")
        if not path:
            return
        self.set_target(path)

    def set_target(self, path: str) -> None:
        """设置目标图片/视频（自动识别人物；不自动开始合成）。"""
        if not path:
            return
        self._target_path = str(path)
        self._persons = []
        self._target_info = probe(path)
        self.target_pill.setText("视频" if self._is_video(path) else "图片")
        self.target_pill.set_kind("info")
        self.target_info.setText(Path(path).name)
        self._set_person_info("正在自动识别人物……")
        self._clear_face_strip()
        self._show_image(self.target_view, path)
        # 视频在预览区循环播放；图片直接显示
        if self._is_video(path):
            self._start_preview_loop(path)
        else:
            self._stop_preview_loop()
            self._show_image(self.preview_view, path)
        self.preview_hint.setText("目标已选择：正在自动识别人物，识别完成后点「确认合成」")
        self._refresh_cost_hint()
        self._mark_stale()
        self._update_run_state()
        # 目标选好后仍自动识别人物（不需要用户点「识别」），但不会自动合成
        self.detect_persons()

    def _refresh_cost_hint(self) -> None:
        """自动合成也给出预计耗时（不含修复，AR 默认按需修复）。"""
        from ..core import estimate
        if not hasattr(self, "cost_hint"):
            return
        path = getattr(self, "_target_path", "")
        if not path or not Path(path).exists():
            self.cost_hint.setText("")
            return
        info = getattr(self, "_target_info", None) or probe(path)
        faces = max(1, len(getattr(self, "_persons", []) or []))
        if info is not None and getattr(info, "kind", "") == "video":
            self.cost_hint.setText(estimate.video_hint(
                int(info.frames or 0), faces, fps=float(info.fps or 0),
                with_restore=False))
        else:
            self.cost_hint.setText(estimate.image_hint(with_restore=False))

    # ---- 视频循环预览 ----
    def _start_preview_loop(self, path: str) -> None:
        self._stop_preview_loop()
        reader = FrameReader(path)
        if not reader.is_open:
            self._show_image(self.preview_view, path)
            return
        self._preview_reader = reader
        self._preview_view_frame = None
        self._show_preview_frame(reader.read_at(0))
        fps = max(1.0, float(getattr(reader, "fps", 0) or 25.0))
        self._preview_timer.start(max(40, int(1000 / fps)))

    def _stop_preview_loop(self) -> None:
        self._preview_timer.stop()
        if self._preview_reader is not None:
            try:
                self._preview_reader.release()
            except Exception as exc:
                note_swallowed('app/ui/ar_page.py:448 ArPage._stop_preview_loop', exc)
            self._preview_reader = None

    def _preview_tick(self) -> None:
        if self._preview_reader is None:
            self._preview_timer.stop()
            return
        frame = self._preview_reader.read_next()
        if frame is None:
            frame = self._preview_reader.read_at(0)
            if frame is None:
                self._preview_timer.stop()
                return
        self._show_preview_frame(frame, keep_size=True)

    def _ensure_preview_loop(self) -> None:
        """页面重新可见或识别完成后，确保视频预览定时器仍在跑。"""
        path = getattr(self, "_target_path", "")
        if not path or not self._is_video(path):
            return
        if self._preview_timer.isActive():
            return
        if self._preview_reader is None:
            self._start_preview_loop(path)
        else:
            fps = max(1.0, float(getattr(self._preview_reader, "fps", 0) or 25.0))
            self._preview_timer.start(max(40, int(1000 / fps)))

    def _show_preview_frame(self, frame, keep_size: bool = False) -> None:
        if frame is None:
            return
        try:
            self.preview_view.set_frame(frame, "目标画面预览（循环播放）")
        except Exception as exc:
            note_swallowed('app/ui/ar_page.py:482 ArPage._show_preview_frame', exc)

    @staticmethod
    def _is_video(path: str) -> bool:
        return Path(path).suffix.lower() in VIDEO_EXT

    @staticmethod
    def _first_frame(path: str):
        """取图片本身或视频首帧（滑动对比用）。"""
        if not path or not Path(path).exists():
            return None
        if not ArPage._is_video(path):
            return imread_unicode(path)
        dst = TEMP_DIR / "ui_previews" / f"cmp_{Path(path).stem}_{abs(hash(path))}.jpg"
        thumb = make_thumbnail(path, dst) or ""
        return imread_unicode(thumb) if thumb else None

    def _update_compare_view(self, out: str) -> None:
        """v6.2.5：把目标原图与合成结果放进滑动对比（视频取各自首帧）。"""
        view = getattr(self, "compare_view", None)
        if view is None or not out:
            return
        try:
            if self._is_video(out):
                view.set_labels("目标首帧", "合成首帧")
            else:
                view.set_labels("目标原图", "最终合成")
            before = self._first_frame(self._target_path) if self._target_path else None
            view.set_frames(before, self._first_frame(out))
        except Exception as exc:
            note_swallowed('app/ui/ar_page.py:512 ArPage._update_compare_view', exc)

    def _show_image(self, view: FrameCanvas, path: str) -> None:
        """把图片 / 视频首帧装进统一画框显示（视频先抽一帧缩略图）。"""
        if not path or not Path(path).exists():
            return
        thumb = path
        if self._is_video(path):
            dst = TEMP_DIR / "ui_previews" / f"ar_{Path(path).stem}_{abs(hash(path))}.jpg"
            thumb = make_thumbnail(path, dst) or ""
        if not thumb:
            view.clear(Path(path).name)
            return
        frame = imread_unicode(thumb)
        if frame is None:
            view.clear(Path(path).name)
            return
        view.set_frame(frame, Path(path).name)
        view.setToolTip(str(path))

    # ---- 自动分析 / 自动合成 ----
    def detect_persons(self) -> None:
        """自动分析目标画面人物（无需用户点按钮）。"""
        if not self._target_path:
            return
        if self._analyzer is not None and self._analyzer.isRunning():
            return
        prj = self.mw.project
        out_dir = (prj.previews_dir / "ar_faces") if prj else (OUTPUTS_DIR / "ar_faces")
        out_dir.mkdir(parents=True, exist_ok=True)
        self.target_pill.setText("自动识别中")
        self._set_person_info("正在自动抽样识别人物……")
        self._analyzer = _AnalyzeWorker(self._target_path, str(out_dir), self)
        self._analyzer.progress.connect(
            lambda a, b: self.target_info.setText(f"自动识别人物 {a}/{b}"))
        self._analyzer.done.connect(self._on_detected)
        self._analyzer.failed.connect(self._on_detect_failed)
        self._analyzer.start()
        self._update_run_state()

    def _on_detected(self, res: dict) -> None:
        self._analyzer = None
        self._persons = res.get("persons") or []
        self.target_pill.setText(f"{len(self._persons)} 人")
        self.target_pill.set_kind("ok" if self._persons else "warn")
        if not self._persons:
            self._set_person_info("没有识别到清晰人脸；换一张正脸明显的素材再试。")
            self.preview_hint.setText("未识别到人物：请更换目标素材后再确认合成")
            self._update_run_state()
            return
        lines = []
        for p in self._persons:
            bbox = p.get("bbox") or [0, 0, 0, 0]
            times = p.get("times") or []
            span = f"{times[0][0]:.1f}–{times[-1][1]:.1f}s" if times else "—"
            lines.append(
                f"{p.get('label') or '人物'}｜bbox=({bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]})"
                f"｜置信度 {float(p.get('score') or 0):.2f}｜出现 {p.get('samples', 0)} 次"
                f"｜{span}")
        self._set_person_info("\n".join(lines))
        self._show_face_strip(self._persons)
        self._refresh_cost_hint()
        self._ensure_preview_loop()
        self.preview_hint.setText(
            f"识别到 {len(self._persons)} 个人物；点「确认合成」后会替换画面中的全部人脸")
        self.mw.status_message(f"AR 自动合成：识别到 {len(self._persons)} 个人物")
        self._update_run_state()

    def _clear_face_strip(self) -> None:
        while self.face_strip_layout.count():
            item = self.face_strip_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.face_strip_layout.addStretch(1)
        self.face_strip.hide()
        self._face_cards.clear()

    def _show_face_strip(self, persons: list[dict]) -> None:
        self._clear_face_strip()
        if not persons:
            return
        for p in persons[:8]:
            thumb = p.get("thumb") or ""
            card = QWidget()
            v = QVBoxLayout(card)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(2)
            img = QLabel()
            img.setFixedSize(72, 72)
            img.setAlignment(Qt.AlignmentFlag.AlignCenter)
            img.setStyleSheet("background:#0B1017;border:1px solid #263041;border-radius:6px;")
            if thumb and Path(thumb).exists():
                pix = QPixmap(thumb)
                if not pix.isNull():
                    img.setPixmap(pix.scaled(72, 72, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                             Qt.TransformationMode.SmoothTransformation))
            else:
                img.setText(str(p.get("label") or "人物")[:3])
            v.addWidget(img)
            conf = float(p.get("score") or 0.0)
            cap = label(f"{p.get('label') or '人物'} {conf:.2f}", "Hint")
            cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v.addWidget(cap)
            self.face_strip_layout.insertWidget(self.face_strip_layout.count() - 1, card)
            self._face_cards.append(card)
        self.face_strip.show()

    def _on_detect_failed(self, msg: str) -> None:
        self._analyzer = None
        self.target_pill.setText("识别失败")
        self.target_pill.set_kind("warn")
        self._set_person_info(msg)
        self.mw.status_message(msg)
        self._update_run_state()

    # ------------------------------------------------------------------
    def _mark_stale(self) -> None:
        """素材发生变更：提示上次结果已过期（不清空画面）。"""
        if self._result:
            self._result_stale = True
            self.ai_note.setText("素材已变更：上次合成结果已过期，可重新点击「确认合成」")
            if hasattr(self, "preview_hint"):
                self.preview_hint.setText("素材已变更：确认无误后点击「确认合成」重新合成")

    def _update_run_state(self) -> None:
        """v6.0.1：只刷新「确认合成」按钮与提示，绝不自动开始合成。"""
        if not hasattr(self, "btn_run"):
            return
        analyzing = bool(self._analyzer is not None and self._analyzer.isRunning())
        running = bool(self._runner is not None and self._runner.isRunning())
        optimizing = bool(self._opt_worker is not None and self._opt_worker.isRunning())
        try:
            swap_ready = bool(self.mw.engine.status.swap_ready)
        except Exception:
            swap_ready = False
        has_both = bool(self._source_path and self._target_path)
        if running:
            self.btn_run.setText("合成中…")
            self.btn_run.setEnabled(False)
            self.btn_run.setToolTip("")
            self.btn_cancel_run.setVisible(True)
            can_cancel = self.progress.value() < 84
            self.btn_cancel_run.setEnabled(can_cancel)
            self.btn_cancel_run.setText("取消合成" if can_cancel else "正在收尾…")
            self.btn_cancel_run.setToolTip(
                "在下一业务阶段边界停止；进入输出保存阶段后不可取消" if can_cancel
                else "已进入结果保存阶段，等待文件校验与登记")
            self.auto_hint.setText("正在合成；完成后会自动做一次优化增强")
            return
        self.btn_cancel_run.setVisible(False)
        if optimizing:
            self.btn_run.setText("优化增强中…")
            self.btn_run.setEnabled(False)
            self.btn_run.setToolTip("")
            self.auto_hint.setText("合成完成，正在做优化增强（画质修复 + 身份校验 + 边缘融合）")
            return
        if analyzing:
            self.btn_run.setText("正在识别人物…")
            self.btn_run.setEnabled(False)
            self.btn_run.setToolTip("正在自动识别目标画面中的人物，完成后即可确认合成")
            self.auto_hint.setText("正在自动识别人物……")
            return
        if not has_both:
            self.btn_run.setText("确认合成")
            self.btn_run.setEnabled(False)
            missing = "身份源照片与目标素材" if not (self._source_path or self._target_path) else (
                "身份源照片" if not self._source_path else "目标素材")
            self.btn_run.setToolTip(f"还需选择{missing}")
            self.auto_hint.setText(f"还需选择{missing}；选好后会自动识别人物，点击「确认合成」开始")
            return
        if not swap_ready:
            self.btn_run.setText("换脸引擎未就绪")
            self.btn_run.setEnabled(False)
            self.btn_run.setToolTip("请到系统设置检查随包模型")
            self.auto_hint.setText("换脸引擎未就绪：请到系统设置检查随包模型")
            return
        self.btn_run.setText("确认合成")
        self.btn_run.setEnabled(True)
        self.btn_run.setToolTip("确认素材无误后点击开始合成；合成完成后自动做优化增强")
        if self._result:
            self.auto_hint.setText("素材已就绪：点击「确认合成」可重新合成（上次结果仍保留在最终合成照片）")
        else:
            self.auto_hint.setText("素材已就绪：点击「确认合成」开始；合成后自动优化增强")

    def run_auto(self) -> None:
        """确认后合成：合成完成后默认做一次优化增强（由「确认合成」按钮触发）。"""
        if not self._source_path or not self._target_path:
            self.mw.status_message("请先选择身份源照片与目标素材")
            return
        if self._runner is not None and self._runner.isRunning():
            return
        if self._analyzer is not None and self._analyzer.isRunning():
            self.mw.status_message("正在识别人物，请稍候再确认合成")
            return
        # 模型就绪检查：未就绪时弹引导对话框，跳转设置页检查随包模型
        if not require_model_ready(self, self.mw.engine,
                                   lambda: self.mw.navigate("settings")):
            return
        if not self.mw.engine.status.swap_ready:
            self.mw.status_message("换脸引擎未就绪，请到系统设置检查随包模型")
            return
        prj = self.mw.project
        out_dir = prj.outputs_dir / f"ar_{time.strftime('%Y%m%d_%H%M%S')}" \
            if prj else OUTPUTS_DIR / f"ar_{time.strftime('%Y%m%d_%H%M%S')}"
        out_dir.mkdir(parents=True, exist_ok=True)
        # 合成时停止预览循环，避免与合成读同一视频文件互相拖慢
        self._stop_preview_loop()
        self._t0 = time.time()
        self._result = {}
        self.out_view.clear("正在自动合成……")
        self.out_path.setText("")
        self.progress.setValue(0)
        self.time_label.setText("输出时长：— · 处理进度：0%")
        self._result_stale = False
        self.btn_target.setEnabled(False)
        self.btn_source.setEnabled(False)
        self._runner = _RunWorker(self._source_path, self._target_path,
                                  str(out_dir), self)
        self._runner.progress.connect(self._on_progress)
        self._runner.done.connect(self._on_run_done)
        self._runner.failed.connect(self._on_run_failed)
        self._runner.cancelled.connect(self._on_run_cancelled)
        self._runner.start()
        self._update_run_state()

    def cancel_run(self) -> None:
        worker = self._runner
        if worker is None or not worker.isRunning():
            return
        if self.progress.value() >= 84:
            self.btn_cancel_run.setEnabled(False)
            self.btn_cancel_run.setText("正在收尾…")
            self.mw.status_message("已进入结果保存阶段，当前任务将完成文件校验与登记")
            return
        worker.cancel()
        self.btn_cancel_run.setEnabled(False)
        self.btn_cancel_run.setText("正在取消…")
        self.time_label.setText("合成任务：正在取消，等待当前模型调用到达安全检查点")
        self.mw.status_message("已请求取消；当前不可中断的模型调用结束后会停止后续阶段")

    def _on_run_cancelled(self, message: str) -> None:
        self._runner = None
        self.btn_cancel_run.setVisible(False)
        self.btn_source.setEnabled(True)
        self.btn_target.setEnabled(True)
        self.progress.setValue(0)
        self.time_label.setText("输出时长：— · 处理进度：已取消")
        self.out_path.setText(str(message or "用户取消了合成任务"))
        self.out_view.clear("合成任务已取消；未登记成果")
        self.mw.status_message("AR 图片合成已取消，未登记为成果")
        self._update_run_state()

    # 兼容旧调用名（历史脚本/文档仍可能调用 run_manual）
    def run_manual(self) -> None:
        self.run_auto()

    def _on_progress(self, pct: int, msg: str) -> None:
        self.progress.setValue(max(0, min(100, int(pct))))
        if int(pct) >= 84:
            self.btn_cancel_run.setEnabled(False)
            self.btn_cancel_run.setText("正在收尾…")
        elapsed = time.time() - self._t0
        info = self._target_info
        total = f"{info.duration:.1f}s" if (info and info.duration) else "—"
        self.time_label.setText(
            f"输出时长：{total} · 已用 {elapsed:.1f}s · 进度 {pct}% · {msg}")

    def _on_run_done(self, res: dict) -> None:
        self._runner = None
        self.btn_cancel_run.setVisible(False)
        self._result = res or {}
        out = str(self._result.get("output") or "")
        self.progress.setValue(100)
        self.btn_source.setEnabled(True)
        self.btn_target.setEnabled(True)
        try:
            output_file = Path(out) if out else None
            info = (probe(output_file) if output_file and output_file.is_file()
                    and output_file.stat().st_size > 0 else None)
        except Exception as exc:
            info = None
            output_error = f"（{type(exc).__name__}: {exc}）"
        else:
            output_error = ""
        if info is None:
            self._on_run_failed(
                "合成任务未生成可读取的最终文件；没有登记成果" + output_error)
            return
        self.out_path.setText(f"输出文件：{out}")
        self._show_image(self.out_view, out)
        self._update_compare_view(out)
        if hasattr(self, "stage_panel"):
            self.stage_panel.tabs.setCurrentIndex(1)
        duration = f"{info.duration:.1f}s" if (info and info.duration) else "图片"
        elapsed = time.time() - self._t0
        self.time_label.setText(
            f"输出时长：{duration} · 总用时 {elapsed:.1f}s · 处理进度：100%")
        self.mw.status_message(f"AR 自动合成完成：{Path(out).name}")
        theme.toast(self, f"AR 自动合成完成：{Path(out).name}", "ok")
        pipeline_path = str(self._result.get("pipeline") or "")
        task_id = Path(pipeline_path).stem if pipeline_path else ""
        self.mw.register_output(
            "image" if not self._is_video(out) else "video", out,
            "AR 自动合成", "final", task_id=task_id,
            report_path=str(self._result.get("report") or ""))
        # v6.0.0：每次默认优化增强（不再由用户勾选），只保留更好的那一版
        if not self._is_video(out):
            self.run_optimize(out)
        else:
            self.ai_note.setText("视频结果已完成合成；画面增强已包含在合成阶段")
        self._update_run_state()

    def _on_run_failed(self, msg: str) -> None:
        self._runner = None
        self.btn_cancel_run.setVisible(False)
        self.progress.setValue(0)
        self.btn_source.setEnabled(True)
        self.btn_target.setEnabled(True)
        self.out_view.clear("合成失败")
        self.time_label.setText("输出时长：— · 处理进度：失败")
        self.out_path.setText(msg)
        self.mw.status_message("AR 自动合成失败：请查看输出区的错误信息")
        self._update_run_state()

    # ---- 默认优化增强 ----
    def run_optimize(self, path: str = "") -> None:
        """合成完成后自动做优化增强；只保留更好的一版，另存新文件。"""
        target = path or str(self._opt_result.get("output") or self._result.get("output") or "")
        if not target or not Path(target).exists():
            self.mw.status_message("还没有可优化的合成结果")
            return
        if self._is_video(target):
            self.mw.status_message("视频结果暂不支持二次优化，请用照片合成后优化")
            return
        if self._opt_worker is not None and self._opt_worker.isRunning():
            return
        self.ai_note.setText("正在优化增强（画质修复 / 身份校验 / 边缘融合）……")
        self.progress.setValue(0)
        self._opt_worker = _OptimizeWorker(
            target, source_path=self._source_path,
            goal="让合成结果更真实自然",
            out_dir=str(Path(target).parent),
            use_ai=bool(settings.get("ai_optimize_use_model", False)), parent=self)
        self._opt_worker.progress.connect(self._on_opt_progress)
        self._opt_worker.done.connect(self._on_opt_done)
        self._opt_worker.failed.connect(self._on_opt_failed)
        self._opt_worker.start()
        self._update_run_state()

    def _on_opt_progress(self, pct: int, msg: str) -> None:
        self.progress.setValue(max(0, min(100, int(pct))))
        self.ai_note.setText(f"优化增强中：{msg}")

    def _on_opt_done(self, res: dict) -> None:
        self._opt_worker = None
        self._opt_result = dict(res or {})
        self.progress.setValue(100)
        out = str(self._opt_result.get("output") or "")
        note = str(self._opt_result.get("note") or "")
        if self._opt_result.get("saved") and out and Path(out).exists():
            self._show_image(self.out_view, out)
            self._update_compare_view(out)
            if hasattr(self, "stage_panel"):
                self.stage_panel.tabs.setCurrentIndex(1)
            self.out_path.setText(f"优化结果：{out}")
            pipeline_path = str(self._result.get("pipeline") or "")
            task_id = Path(pipeline_path).stem if pipeline_path else ""
            self.mw.register_output(
                "image", out, "AR 自动合成 · 默认优化增强", "final",
                task_id=task_id, report_path=str(self._result.get("report") or ""))
            self.ai_note.setText(f"默认优化增强已应用：{note}")
            self.mw.status_message(f"AR 优化增强完成：{note}")
            self._update_run_state()
            return
        self.ai_note.setText(f"优化增强检查完成，原结果已是最佳：{note}")
        self.mw.status_message(f"AR 优化增强检查完成：{note}")
        self._update_run_state()

    def _on_opt_failed(self, msg: str) -> None:
        self._opt_worker = None
        self.progress.setValue(100)
        self.ai_note.setText(f"优化增强失败：{msg}；原始合成结果已保留")
        self.mw.status_message(f"优化增强失败：{msg}")
        self._update_run_state()

    def open_output(self) -> None:
        path = str(self._result.get("output") or "")
        folder = Path(path).parent if path else (self.mw.project.outputs_dir
                                                 if self.mw.project else OUTPUTS_DIR)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def refresh(self) -> None:
        self._update_run_state()
        if self._source_path and not self.source_info.text():
            self.source_info.setText(Path(self._source_path).name)
        if self._target_path and not self.target_info.text():
            self.target_info.setText(Path(self._target_path).name)
        self._refresh_cost_hint()

    def _available_width(self) -> int:
        """当前页面可用宽度（优先取滚动视口，布局未完成时退回页面宽度）。"""
        try:
            w = self.shell.available_width()
        except Exception:
            w = 0
        return w if w > 200 else self.width()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        shell = getattr(self, "shell", None)
        if shell is not None:
            shell.set_compact(shell.available_width() < T.STUDIO_BREAKPOINT_W)

    def hideEvent(self, event) -> None:  # noqa: N802
        """离开页面时停止视频预览循环，避免后台持续解码占 CPU。"""
        self._stop_preview_loop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        """回到页面时，若目标是视频则恢复循环预览。"""
        super().showEvent(event)
        self._ensure_preview_loop()
