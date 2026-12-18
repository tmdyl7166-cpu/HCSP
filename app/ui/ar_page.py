"""AR 手动合成：左上是来源、左下是目标，右上是预览、右下是输出进度。"""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal, QTimer
from PySide6.QtGui import QDesktopServices, QPixmap, QImage
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ..ai import assistant
from ..core.faces import FaceDetector, analyze_target, headshot_from_image
from ..core.media import FrameReader, imread_unicode, make_thumbnail, probe
from ..core.paths import OUTPUTS_DIR, TEMP_DIR
from ..core.settings import settings
from . import layout_tokens as T
from .common import Card, Pill, label
from .media_view import FrameCanvas
from .pages import BasePage, page_header
from .studio import StagePanel, StudioActionBar, StudioShell, rail_host
from ..core.support import require_model_ready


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

    def __init__(self, source: str, target: str, out_dir: str, parent=None):
        super().__init__(parent)
        self.source = source
        self.target = target
        self.out_dir = out_dir

    def run(self) -> None:
        try:
            req = "手动合成：把来源照片里的脸换到目标画面的全部人脸上，保持自然"
            if Path(self.target).suffix.lower() in VIDEO_EXT:
                res = assistant.run_video(
                    self.source, self.target, req, self.out_dir,
                    progress=lambda p, m: self.progress.emit(int(p), str(m)),
                    use_ai=False, threshold_override=0.45, quality_mode="sample",
                    force_restore=False)
            else:
                res = assistant.run_image(
                    self.source, self.target, req, self.out_dir,
                    progress=lambda p, m: self.progress.emit(int(p), str(m)),
                    use_ai=False, threshold_override=0.45, optimize=False)
            self.done.emit(res)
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

        head = page_header(
            "AR手动合成",
            "左侧选择来源与目标，中央预览目标与结果，底部开始合成")

        rail, rail_lay = rail_host()
        self.rail = rail
        # 来源素材（只呈现自动识别后裁出的大头照）
        self.source_card = Card("来源素材", "选择照片后自动识别人脸，只裁出一张竖版大头照")
        self.source_view = FrameCanvas("还没有来源照片", min_height=120, role="thumb")
        self.source_card.box.addWidget(self.source_view)
        sh = QHBoxLayout()
        self.source_pill = Pill("未选择", "muted")
        sh.addWidget(self.source_pill)
        self.source_info = label("选择一张正脸照片作为身份来源", "Muted2", wrap=True)
        sh.addWidget(self.source_info, 1)
        self.source_card.box.addLayout(sh)
        self.btn_source = QPushButton("选择来源照片")
        self.btn_source.clicked.connect(self.choose_source)
        self.source_card.box.addWidget(self.btn_source)
        rail_lay.addWidget(self.source_card)

        # 目标素材 + 识别结果
        self.target_card = Card("目标素材")
        self.target_view = FrameCanvas("还没有目标素材", min_height=120, role="thumb")
        self.target_card.box.addWidget(self.target_view)
        th = QHBoxLayout()
        th.setSpacing(T.SPACE_S)
        self.target_pill = Pill("未选择", "muted")
        th.addWidget(self.target_pill)
        self.target_info = label("支持图片或视频", "Muted2", wrap=True)
        self.target_info.setToolTip("上传后点「识别」查看目标画面里的人物参数")
        th.addWidget(self.target_info, 1)
        self.target_card.box.addLayout(th)
        tb = QHBoxLayout()
        tb.setSpacing(T.SPACE_S)
        self.btn_target = QPushButton("选择目标素材")
        self.btn_target.clicked.connect(self.choose_target)
        tb.addWidget(self.btn_target, 1)
        self.btn_detect = QPushButton("识别")
        self.btn_detect.setObjectName("Primary")
        self.btn_detect.setEnabled(False)
        self.btn_detect.clicked.connect(self.detect_persons)
        tb.addWidget(self.btn_detect)
        self.target_card.box.addLayout(tb)
        self.person_view = QPlainTextEdit()
        self.person_view.setReadOnly(True)
        self.person_view.setMaximumHeight(110)
        self.person_view.setPlaceholderText("识别到的人物参数会显示在这里")
        self.target_card.box.addWidget(self.person_view)
        rail_lay.addWidget(self.target_card)

        # 中央舞台：目标预览 / 合成结果
        self.preview_view = FrameCanvas("选择目标素材后显示目标画面", min_height=260)
        self.out_view = FrameCanvas("合成结果会显示在这里", min_height=260)
        # 手动合成同样可能输出横图；结果必须完整可见，不能按竖屏画框裁掉两侧。
        self.preview_view.set_fit_mode("fit")
        self.out_view.set_fit_mode("fit")
        self.face_strip = QWidget()
        self.face_strip_layout = QHBoxLayout(self.face_strip)
        self.face_strip_layout.setContentsMargins(0, 0, 0, 0)
        self.face_strip_layout.setSpacing(T.SPACE_S)
        self.face_strip_layout.addStretch(1)
        self.face_strip.hide()
        self.preview_hint = label("预览会循环显示目标画面和已识别的人脸", "Muted2", wrap=True)

        # 左栏信息卡：进度、时间、耗时、输出路径、AI 优化
        self.out_card = Card("处理结果", "输出文件、内容时间与处理进度")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.out_card.box.addWidget(self.progress)
        self.time_label = label("输出时长：— · 处理进度：待开始", "Muted2", wrap=True)
        self.out_card.box.addWidget(self.time_label)
        self.cost_hint = label("", "Muted2", wrap=True)
        self.cost_hint.setToolTip(
            "按当前换脸模型与像素增强估算；CPU 实测基线，实际随素材与机器波动")
        self.out_card.box.addWidget(self.cost_hint)
        self.out_path = label("", "Hint", wrap=True)
        self.out_card.box.addWidget(self.out_path)
        self.ai_note = label("合成完成后会自动做一次 AI 优化检查", "Muted2", wrap=True)
        self.out_card.box.addWidget(self.ai_note)

        # 进度/耗时/输出信息放左栏（可滚动），主舞台只保留画面，避免信息卡挤压画框
        rail_lay.addWidget(self.out_card)
        rail_lay.addStretch(1)
        footer = QWidget()
        fv = QVBoxLayout(footer)
        fv.setContentsMargins(0, 0, 0, 0)
        fv.setSpacing(T.SPACE_XS)
        fv.addWidget(self.face_strip)
        fv.addWidget(self.preview_hint)

        stage_panel = StagePanel(
            [("目标预览", self.preview_view), ("合成结果", self.out_view)],
            title="预览 / 结果", subtitle="视频目标会循环播放；切换标签查看合成输出",
            footer=footer)
        self.preview_card = stage_panel
        self.stage_panel = stage_panel

        action = StudioActionBar()
        self.ai_check = QCheckBox("合成后自动 AI 优化")
        self.ai_check.setChecked(bool(settings.get("ai_auto_optimize", True)))
        self.ai_check.setToolTip(
            "合成完成后，本地 AI 会检查边缘、清晰度与颜色，并只保留更好的那一版")
        action.add(self.ai_check)
        self.ai_opt_btn = QPushButton("AI 优化结果")
        self.ai_opt_btn.setObjectName("Ghost")
        self.ai_opt_btn.setToolTip("对当前结果再跑一次优化；可选让大模型自己调用工具")
        self.ai_opt_btn.clicked.connect(lambda: self.run_optimize())
        action.add(self.ai_opt_btn)
        self.btn_open = QPushButton("打开输出目录")
        self.btn_open.setObjectName("Ghost")
        self.btn_open.clicked.connect(self.open_output)
        action.add(self.btn_open)
        action.add_stretch(1)
        self.btn_run = QPushButton("开始手动合成")
        self.btn_run.setObjectName("Primary")
        self.btn_run.setMinimumHeight(38)
        self.btn_run.setMinimumWidth(148)
        self.btn_run.setEnabled(False)
        self.btn_run.clicked.connect(self.run_manual)
        action.add(self.btn_run, 2)

        shell = StudioShell(head, rail, stage_panel, action,
                            rail_width=T.STUDIO_AR_RAIL_W,
                            rail_min_width=T.STUDIO_RAIL_MIN_W,
                            stage_min_width=T.STUDIO_STAGE_MIN_W,
                            stage_min_height=T.STUDIO_STAGE_MIN_H)
        self.shell = shell
        self.area = shell.scroll
        self.v.addWidget(shell)

    # ------------------------------------------------------------------
    def _pick_image(self, title: str) -> str:
        path, _ = QFileDialog.getOpenFileName(
            self, title, str(OUTPUTS_DIR),
            "图片 (*.jpg *.jpeg *.png *.webp *.bmp *.tif)")
        return path

    def choose_source(self) -> None:
        path = self._pick_image("选择来源照片")
        if not path:
            return
        self._source_path = path
        self.source_pill.setText("已选择")
        self.source_pill.set_kind("ok")
        self.source_info.setText(Path(path).name)
        self._show_source_headshot(path)

    def _show_source_headshot(self, path: str) -> None:
        """来源照片：自动识别人脸后只呈现裁剪出来的那一张竖版大头照。"""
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
        self._target_path = path
        self._persons = []
        self._target_info = probe(path)
        self.target_pill.setText("视频" if self._is_video(path) else "图片")
        self.target_pill.set_kind("info")
        self.target_info.setText(Path(path).name)
        self.btn_detect.setEnabled(True)
        self.person_view.setPlainText("")
        self._clear_face_strip()
        self._show_image(self.target_view, path)
        # 视频在预览区循环播放；图片直接显示
        if self._is_video(path):
            self._start_preview_loop(path)
        else:
            self._stop_preview_loop()
            self._show_image(self.preview_view, path)
        self.preview_hint.setText("目标已选择；视频会循环播放，点击「识别」查看人物参数")
        self._update_run_state()
        self._refresh_cost_hint()

    def _refresh_cost_hint(self) -> None:
        """手动合成也给出预计耗时（不含修复，AR 默认不修复）。"""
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
            except Exception:
                pass
            self._preview_reader = None

    def _preview_tick(self) -> None:
        if self._preview_reader is None:
            self._preview_timer.stop()
            return
        frame = self._preview_reader.read_next()
        if frame is None:
            # 循环从头播放
            frame = self._preview_reader.read_at(0)
            if frame is None:
                self._preview_timer.stop()
                return
        self._show_preview_frame(frame, keep_size=True)

    def _ensure_preview_loop(self) -> None:
        """页面重新可见 / 识别完成后，确保视频预览定时器仍在跑。

        QTimer 可能被 hideEvent、长耗时识别或系统节流停掉；只要目标仍是
        视频且定时器未激活，就恢复播放，避免画面停在首帧。
        """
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
        except Exception:
            pass

    @staticmethod
    def _is_video(path: str) -> bool:
        return Path(path).suffix.lower() in VIDEO_EXT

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

    def detect_persons(self) -> None:
        if not self._target_path:
            return
        if self._analyzer is not None and self._analyzer.isRunning():
            self.mw.status_message("正在识别目标人物，请稍候")
            return
        prj = self.mw.project
        out_dir = (prj.previews_dir / "ar_faces") if prj else (OUTPUTS_DIR / "ar_faces")
        out_dir.mkdir(parents=True, exist_ok=True)
        self.btn_detect.setEnabled(False)
        self.target_pill.setText("识别中")
        self.person_view.setPlainText("正在抽样识别人物……")
        self._analyzer = _AnalyzeWorker(self._target_path, str(out_dir), self)
        self._analyzer.progress.connect(
            lambda a, b: self.target_info.setText(f"识别人物 {a}/{b}"))
        self._analyzer.done.connect(self._on_detected)
        self._analyzer.failed.connect(self._on_detect_failed)
        self._analyzer.start()

    def _on_detected(self, res: dict) -> None:
        self._analyzer = None
        self._persons = res.get("persons") or []
        self.btn_detect.setEnabled(True)
        self.target_pill.setText(f"{len(self._persons)} 人")
        self.target_pill.set_kind("ok" if self._persons else "warn")
        if not self._persons:
            self.person_view.setPlainText("没有识别到清晰人脸；换一张正脸明显的素材再试。")
            self.preview_hint.setText("未识别到人物")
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
        self.person_view.setPlainText("\n".join(lines))
        self._show_face_strip(self._persons)
        self._refresh_cost_hint()
        self._ensure_preview_loop()
        self.preview_hint.setText(
            f"识别到 {len(self._persons)} 个人物；处理时会替换画面中的全部人脸")
        self.mw.status_message(f"AR 手动合成：识别到 {len(self._persons)} 个人物")

    # ---- 人脸缩略图 ----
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
        self.btn_detect.setEnabled(True)
        self.target_pill.setText("识别失败")
        self.target_pill.set_kind("warn")
        self.person_view.setPlainText(msg)
        self.mw.status_message(msg)

    # ------------------------------------------------------------------
    def _update_run_state(self) -> None:
        st = self.mw.engine.status
        ready = bool(self._source_path and self._target_path and st.swap_ready)
        busy = self._runner is not None and self._runner.isRunning()
        self.btn_run.setEnabled(ready and not busy)
        if not st.swap_ready:
            self.btn_run.setText("换脸引擎未就绪")
            self.btn_run.setToolTip(st.detail or st.reason or "请先安装换脸模型")
        elif busy:
            self.btn_run.setText("正在合成……")
        else:
            self.btn_run.setText("开始手动合成")
            self.btn_run.setToolTip("")

    def run_manual(self) -> None:
        if not self._source_path or not self._target_path:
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
        self.out_view.clear("正在处理……")
        self.out_path.setText("")
        self.progress.setValue(0)
        self.time_label.setText("输出时长：— · 处理进度：0%")
        self.btn_run.setEnabled(False)
        self.btn_run.setText("正在合成……")
        self.btn_target.setEnabled(False)
        self.btn_source.setEnabled(False)
        self._runner = _RunWorker(self._source_path, self._target_path,
                                  str(out_dir), self)
        self._runner.progress.connect(self._on_progress)
        self._runner.done.connect(self._on_run_done)
        self._runner.failed.connect(self._on_run_failed)
        self._runner.start()

    def _on_progress(self, pct: int, msg: str) -> None:
        self.progress.setValue(max(0, min(100, int(pct))))
        elapsed = time.time() - self._t0
        info = self._target_info
        total = f"{info.duration:.1f}s" if (info and info.duration) else "—"
        self.time_label.setText(
            f"输出时长：{total} · 已用 {elapsed:.1f}s · 进度 {pct}% · {msg}")

    def _on_run_done(self, res: dict) -> None:
        self._runner = None
        self._result = res or {}
        out = str(self._result.get("output") or "")
        self.progress.setValue(100)
        self.btn_source.setEnabled(True)
        self.btn_target.setEnabled(True)
        self.btn_run.setEnabled(True)
        self.btn_run.setText("开始手动合成")
        if not out or not Path(out).exists():
            self.out_view.clear("任务结束但没有找到输出文件")
            self.time_label.setText("输出时长：— · 处理进度：完成")
            self.mw.status_message("AR 手动合成结束，但未找到输出文件")
            return
        self.out_path.setText(f"输出文件：{out}")
        self._show_image(self.out_view, out)
        if hasattr(self, "stage_panel"):
            self.stage_panel.tabs.setCurrentIndex(1)
        info = probe(out)
        duration = f"{info.duration:.1f}s" if (info and info.duration) else "图片"
        elapsed = time.time() - self._t0
        self.time_label.setText(
            f"输出时长：{duration} · 总用时 {elapsed:.1f}s · 处理进度：100%")
        self.mw.status_message(f"AR 手动合成完成：{Path(out).name}")
        self.mw.register_output(
            "image" if not self._is_video(out) else "video", out,
            "AR 手动合成", "final")
        # 合成完成后按设置自动做一次 AI 优化（只保留更好的那一版）
        if self.ai_check.isChecked() and not self._is_video(out):
            self.run_optimize(out)
        else:
            self.ai_note.setText("未开启自动优化：可点「AI 优化结果」手动执行")

    def _on_run_failed(self, msg: str) -> None:
        self._runner = None
        self.progress.setValue(0)
        self.btn_source.setEnabled(True)
        self.btn_target.setEnabled(True)
        self.btn_run.setEnabled(True)
        self.btn_run.setText("开始手动合成")
        self.out_view.clear("合成失败")
        self.time_label.setText("输出时长：— · 处理进度：失败")
        self.out_path.setText(msg)
        self.mw.status_message("AR 手动合成失败：请查看输出区的错误信息")

    # ---- AI 二次优化 ----
    def run_optimize(self, path: str = "") -> None:
        """合成完成后让 AI 检查并优化结果；只保留更好的一版，另存新文件。"""
        target = path or str(self._opt_result.get("output") or self._result.get("output") or "")
        if not target or not Path(target).exists():
            self.mw.status_message("还没有可优化的合成结果")
            return
        if self._is_video(target):
            self.mw.status_message("视频结果暂不支持二次优化，请用照片合成后优化")
            return
        if self._opt_worker is not None and self._opt_worker.isRunning():
            self.mw.status_message("AI 优化正在进行，请稍候")
            return
        self.ai_note.setText("AI 正在检查合成效果（边缘、清晰度、颜色）……")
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

    def _on_opt_progress(self, pct: int, msg: str) -> None:
        self.progress.setValue(max(0, min(100, int(pct))))
        self.ai_note.setText(f"AI 优化中：{msg}")

    def _on_opt_done(self, res: dict) -> None:
        self._opt_worker = None
        self._opt_result = dict(res or {})
        self.progress.setValue(100)
        out = str(self._opt_result.get("output") or "")
        note = str(self._opt_result.get("note") or "")
        if self._opt_result.get("saved") and out and Path(out).exists():
            self._show_image(self.out_view, out)
            if hasattr(self, "stage_panel"):
                self.stage_panel.tabs.setCurrentIndex(1)
            self.out_path.setText(f"优化结果：{out}")
            self.mw.register_output("image", out, "AR 手动合成 · AI 优化", "final")
            self.ai_note.setText(f"AI 优化已应用：{note}")
            self.mw.status_message(f"AI 优化完成：{note}")
            return
        self.ai_note.setText(f"AI 检查完成，原结果已是最佳：{note}")
        self.mw.status_message(f"AI 优化检查完成：{note}")

    def _on_opt_failed(self, msg: str) -> None:
        self._opt_worker = None
        self.progress.setValue(100)
        self.ai_note.setText(f"AI 优化失败：{msg}；原始合成结果已保留")
        self.mw.status_message(f"AI 优化失败：{msg}")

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
            w = self.area.viewport().width()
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

