"""实时摄像头页面：采集 → 实时检测 → 实时换脸 → 内置虚拟摄像头输出。"""
from __future__ import annotations

import os
import queue
import time
from pathlib import Path

import cv2
from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from ..core import vcam
from ..application.service_container import service_container
from ..core.faces import FaceDetector, headshot_from_image
from ..core.live_optimizer import LiveOptimizer
from ..core.media import imread_unicode, imwrite_unicode, make_thumbnail
from ..core.paths import OUTPUTS_DIR, TEMP_DIR
from ..core.realtime import FrameStats, LiveSwapper, VirtualCamera
from ..core.settings import settings
from . import layout_tokens as T
from .common import Card, ElidedLabel, Pill, label
from .media_view import CanvasBox, FrameCanvas, compose_stage_frame, stage_dims
from .pages import BasePage, page_header
from .studio import StagePanel, StudioActionBar, StudioShell, rail_host
from ..core.support import button_guard, require_model_ready
from ..core.error_log import note_swallowed


# A native VideoCapture.read() can remain blocked after stop() on some drivers.
# Keep its QThread alive until Qt reports completion instead of destroying a
# running QThread with its page.
_KEEP_ALIVE_GRABBERS: set[QThread] = set()


def _is_solid_placeholder(frame) -> bool:
    """输入画面是否整帧近乎纯色（虚拟机无物理摄像头时，VirtualBox Webcam 等会输出纯蓝占位）。"""
    try:
        if frame is None or getattr(frame, "size", 0) == 0:
            return False
        small = frame[::16, ::16]
        _mean, std = cv2.meanStdDev(small)
        return float(max(float(v[0]) for v in std)) < 3.0
    except Exception:
        return False


class _SourceLoader(QThread):
    """后台把来源照片变成“身份”，期间界面不卡。"""

    done = Signal(object, str)

    def __init__(self, engine, path: str, box, parent=None) -> None:
        super().__init__(parent)
        self.engine = engine
        self.path = path
        self.box = box

    def run(self) -> None:
        try:
            src = self.engine.prepare_source(self.path, self.box)
            self.done.emit(src, "" if src else "照片里没有找到清晰的人脸")
        except Exception as exc:
            self.done.emit(None, f"读取来源照片失败：{exc}")


class _DeviceScanWorker(QThread):
    """摄像头枚举后台线程：VideoCapture 打开+读帧每台可达数百毫秒，
    同步枚举 6 台会让进入虚拟摄像头页时界面冻结数秒。"""

    done = Signal(list, str)

    def run(self) -> None:
        from ..core import vcam
        names = vcam.directshow_names()
        if not names:
            try:
                from PySide6.QtMultimedia import QMediaDevices
                names = [d.description() for d in QMediaDevices.videoInputs()]
            except Exception:
                names = []
        seen, uniq = set(), []
        for n in names:
            if n not in seen:
                seen.add(n)
                uniq.append(n)
        found: list[tuple[int, str]] = []
        for i, name in enumerate(uniq[:6]):
            low = name.lower()
            if "obs virtual" in low or "hcsp" in low or "虚拟摄像头" in low:
                continue
            cap = cv2.VideoCapture(i, cv2.CAP_DSHOW)
            ok = False
            try:
                if cap.isOpened():
                    ok, _ = cap.read()
            except Exception:
                ok = False
            finally:
                try:
                    cap.release()
                except Exception as exc:
                    note_swallowed('app/ui/camera_page.py:_DeviceScanWorker.run', exc)
            if ok:
                found.append((i, name))
        if found:
            status = f"检测到 {len(found)} 个摄像头"
        elif any("obs virtual" in n.lower() for n in uniq):
            status = f"{vcam.DEVICE_NAME} 已作为输出设备就绪；请连接一个物理摄像头用于采集"
        else:
            status = "本机没有检测到摄像头（虚拟机上属于正常情况）"
        self.done.emit(found, status)


class _LiveAdviceWorker(QThread):
    """把实时画面指标交给大模型，拿回调参建议（一次几秒，不阻塞采集）。"""

    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, metrics: dict, current: dict, parent=None) -> None:
        super().__init__(parent)
        self.metrics = dict(metrics or {})
        self.current = dict(current or {})

    def run(self) -> None:
        try:
            from ..ai import agent
            self.done.emit(agent.advise_live(self.metrics, self.current))
        except Exception as exc:
            self.failed.emit(str(exc))


class _FrameGrabber(QThread):
    """后台持续抓帧，避免 cap.read() 阻塞 GUI 线程。

    只保留最新一帧，旧帧被丢弃；读取失败时短暂休眠后重试，
    避免空转占 CPU。视频模式下读到末尾会循环回到首帧。
    """

    frame_ready = Signal(object, bool)  # frame, ok

    def __init__(self, cap, video_mode: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.cap = cap
        self._video_mode = video_mode
        # Set before start(): stop() may be called before run() begins.
        self._run = True

    def run(self) -> None:
        while self._run and self.cap is not None:
            try:
                ok, frame = self.cap.read()
            except Exception:
                ok, frame = False, None
            self.frame_ready.emit(frame, ok)
            if not ok:
                if self._video_mode:
                    try:
                        self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        ok2, frame2 = self.cap.read()
                        self.frame_ready.emit(frame2, ok2)
                    except Exception:
                        pass
                time.sleep(0.01)

    def stop(self, timeout_ms: int = 3000) -> bool:
        self._run = False
        return not self.isRunning() or self.wait(timeout_ms)


class CameraPage(BasePage):
    def build(self) -> None:
        self.v.setContentsMargins(0, 0, 0, 0)
        self.live: LiveSwapper | None = None
        self.vcam = VirtualCamera()
        self.source = None
        self._source_path = ""
        self._loader: _SourceLoader | None = None
        self._pending_source: tuple[str, object, object] | None = None
        self._loading_sig: object = None
        self._scene_sig: object = None
        self._stats = FrameStats()
        self._last_frame = None
        self._swap_ms = 0.0
        self._faces = 0
        self._video_path = ""
        self._video_mode = False
        self._refreshing_sources = False
        self._headshot_cache: dict = {}
        self._headshot_detector = None
        self._optimizer = LiveOptimizer(interval_s=float(settings.get("ai_live_analyze_s", 6.0) or 6.0))
        self._tuning: dict = {"feather": 0.22, "color": True, "only_largest": True}
        self._ai_worker: _LiveAdviceWorker | None = None
        self._placeholder_warned = False
        # 采集/录制状态必须在 build() 里就绪：closeEvent / hideEvent 会直接调用 stop()，
        # 放到 reset_scroll() 里会导致未进过该页时退出崩溃（AttributeError: timer）。
        self.cap: cv2.VideoCapture | None = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._grabber_queue: "queue.Queue[np.ndarray | None]" = queue.Queue(maxsize=1)
        self._grabber: _FrameGrabber | None = None
        self.detector = FaceDetector()
        self._scan_worker: _DeviceScanWorker | None = None
        self._writer: cv2.VideoWriter | None = None
        self._record_path = ""
        self._frame_no = 0
        self._last_boxes: list[dict] = []
        self._t0 = 0.0
        self._scanned = False

        head = page_header(
            "虚拟摄像头",
            "实时换脸并推送到 Telegram / Chrome / Zoom / Teams 虚拟摄像头")
        rail, rail_lay = rail_host()
        self.rail = rail

        # 来源（合并：来源列表 + 自动裁剪的大头照 + 操作按钮）
        self.source_card = Card("来源")
        self.sources_card = self.source_card  # 兼容旧引用
        src_row = QHBoxLayout()
        src_row.setSpacing(8)
        self.source_list = QListWidget()
        self.source_list.setMinimumHeight(56)
        self.source_list.setMaximumHeight(96)
        self.source_list.currentRowChanged.connect(self._on_source_row)
        src_row.addWidget(self.source_list, 1)
        self.source_view = FrameCanvas("还没有选择场景来源", min_height=84, role="thumb")
        self.source_view_box = CanvasBox(self.source_view, max_w=64, max_h=96, thumb=True)
        src_row.addWidget(self.source_view_box, 0, Qt.AlignmentFlag.AlignTop)
        self.source_card.box.addLayout(src_row)
        sh2 = QHBoxLayout()
        sh2.setSpacing(4)
        self.src_pill = Pill("未选择", "muted")
        sh2.addWidget(self.src_pill)
        self.src_label = ElidedLabel("从上方列表选择一张来源照片", "Muted2")
        self.src_label.hide()
        sh2.addWidget(self.src_label, 0)
        self.btn_import_source = QPushButton("导入")
        self.btn_import_source.setObjectName("Ghost")
        self.btn_import_source.setFixedHeight(28)
        self.btn_import_source.setToolTip("导入来源照片")
        self.btn_import_source.clicked.connect(self.mw.import_source)
        self.src_btn = QPushButton("临时")
        self.src_btn.setFixedHeight(28)
        self.src_btn.setToolTip("临时选择照片")
        self.src_btn.clicked.connect(self.choose_source)
        self.scene_btn = QPushButton("场景")
        self.scene_btn.setFixedHeight(28)
        self.scene_btn.setToolTip("用场景里的来源")
        self.scene_btn.clicked.connect(self.use_scene_source)
        sh2.addStretch(1)
        sh2.addWidget(self.btn_import_source)
        sh2.addWidget(self.src_btn)
        sh2.addWidget(self.scene_btn)
        self.source_card.box.addLayout(sh2)
        rail_lay.addWidget(self.source_card)

        # 目标场景（视频或实时摄像头）
        self.target_card = Card("目标场景")
        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        mode_row.addWidget(label("目标类型", "Muted2"))
        self.target_mode = QComboBox()
        self.target_mode.addItem("实时摄像头", "camera")
        self.target_mode.addItem("视频文件", "video")
        self.target_mode.currentIndexChanged.connect(self._on_target_mode)
        mode_row.addWidget(self.target_mode, 1)
        self.refresh_btn = QPushButton("刷新设备")
        self.refresh_btn.setFixedHeight(28)
        self.refresh_btn.clicked.connect(self.scan_devices)
        mode_row.addWidget(self.refresh_btn)
        self.target_card.box.addLayout(mode_row)

        self.device_wrap = QWidget()
        dev = QHBoxLayout(self.device_wrap)
        dev.setContentsMargins(0, 0, 0, 0)
        dev.setSpacing(6)
        dev.addWidget(label("输入摄像头", "Muted2"))
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(120)
        # 先放占位项：枚举摄像头是后台线程，空白下拉框看起来像界面没加载完
        self.device_combo.addItem("正在检测摄像头…", -1)
        dev.addWidget(self.device_combo, 1)
        self.target_card.box.addWidget(self.device_wrap)

        self.video_wrap = QWidget()
        vv = QHBoxLayout(self.video_wrap)
        vv.setContentsMargins(0, 0, 0, 0)
        vv.setSpacing(6)
        self.video_path_label = ElidedLabel("还没有选择视频", "Muted2")
        vv.addWidget(self.video_path_label, 1)
        self.target_video_btn = QPushButton("选择视频")
        self.target_video_btn.setFixedHeight(28)
        self.target_video_btn.clicked.connect(self.choose_target_video)
        vv.addWidget(self.target_video_btn)
        self.target_card.box.addWidget(self.video_wrap)
        self.video_wrap.hide()

        # 目标首帧缩略图：目标预览已在舞台 Tab 中，这里保留隐藏对象兼容旧逻辑
        self.target_thumb = FrameCanvas("目标首帧", min_height=64, role="thumb")
        self.target_thumb_box = CanvasBox(self.target_thumb, max_w=48, max_h=72, thumb=True)
        self.target_thumb_box.hide()
        rail_lay.addWidget(self.target_card)

        self.out_card = Card("实时合成输出")
        tools = QHBoxLayout()
        tools.setSpacing(4)
        self.swap_check = QCheckBox("换脸")
        self.swap_check.setToolTip("实时换脸")
        self.swap_check.setChecked(True)
        self.swap_check.toggled.connect(self._on_swap_toggled)
        self.only_big_check = QCheckBox("最大脸")
        self.only_big_check.setToolTip("只换最大的人脸")
        self.only_big_check.setChecked(True)
        self.only_big_check.toggled.connect(self._on_opt_changed)
        self.box_check = QCheckBox("人脸框")
        self.box_check.setToolTip("显示人脸框")
        self.box_check.setChecked(True)
        for w in (self.swap_check, self.only_big_check, self.box_check):
            tools.addWidget(w)
        tools.addStretch(1)
        self.out_card.box.addLayout(tools)
        self.status = ElidedLabel("摄像头未启动", "Muted2")
        self.out_card.box.addWidget(self.status)
        # v6.1：实时质量预览（检测/跟踪/质量/模型/FPS/延迟）
        self.quality_preview = ElidedLabel("实时质量预览：等待画面", "Muted2")
        self.out_card.box.addWidget(self.quality_preview)

        # AI 优化：本地规则自动调参 + 一键让大模型看画面给建议
        ai_row = QHBoxLayout()
        ai_row.setSpacing(6)
        self.ai_check = QCheckBox("AI 调参")
        self.ai_check.setChecked(bool(settings.get("ai_live_optimize", True)))
        self.ai_check.setToolTip(
            "开启后按画面亮度、运动、清晰度自动调整羽化与颜色匹配；"
            "只调参数，不改换脸对象")
        self.ai_check.toggled.connect(self._on_ai_toggled)
        ai_row.addWidget(self.ai_check)
        self.ai_btn = QPushButton("AI 分析")
        self.ai_btn.setFixedHeight(28)
        self.ai_btn.setToolTip("把当前画面指标交给本机或云端大模型，给出调参建议并自动应用")
        self.ai_btn.clicked.connect(self.ask_ai_analyze)
        ai_row.addWidget(self.ai_btn)
        ai_row.addStretch(1)
        self.out_card.box.addLayout(ai_row)
        self.ai_hint = ElidedLabel("AI 会在开播后按画面自动优化参数", "Muted2")
        self.ai_hint.hide()
        self._ai_check_tip = self.ai_check.toolTip()

        # 虚拟摄像头输出状态
        vh = QHBoxLayout()
        vh.setSpacing(6)
        self.vcam_pill = Pill("未检测", "muted")
        vh.addWidget(self.vcam_pill)
        self.vcam_hint = ElidedLabel("", "Muted2")
        vh.addWidget(self.vcam_hint, 1)
        self.btn_help = QPushButton("说明")
        self.btn_help.setObjectName("Ghost")
        self.btn_help.setFixedHeight(24)
        self.btn_help.setToolTip("查看虚拟摄像头输出说明")
        self.btn_help.clicked.connect(self._show_vcam_help)
        vh.addWidget(self.btn_help)
        self.out_card.box.addLayout(vh)
        self.vcam_note = label(
            "输出规格固定为统一画框（默认 720×1080）；输出内容跟随所选目标（实时摄像头或视频文件）。"
            "虚拟机/没有物理摄像头时，实时摄像头可能只有纯色占位画面，请把左栏「目标类型」改为「视频文件」；"
            "桌面版 Telegram / WhatsApp / Chrome / Zoom / Teams 可直接选择 OBS Virtual Camera。",
            "Muted2", wrap=True)
        self.vcam_note.hide()
        rail_lay.addWidget(self.out_card)
        rail_lay.addStretch(1)

        self.canvas = FrameCanvas("选择目标场景后点「开启摄像头」", min_height=120)
        self.target_view = FrameCanvas("实时摄像头目标场景", min_height=120)
        stage_panel = StagePanel(
            [("实时输出", CanvasBox(self.canvas)), ("目标预览", CanvasBox(self.target_view))],
            title="虚拟摄像头输出", subtitle="")
        self.stage_panel = stage_panel

        action = StudioActionBar()
        self.start_btn = QPushButton("开启摄像头")
        self.start_btn.setObjectName("Primary")
        self.start_btn.setFixedHeight(34)
        self.start_btn.setMinimumWidth(150)
        self.start_btn.setToolTip("开启后在中央实时输出显示画面")
        self.start_btn.clicked.connect(self.toggle)
        action.add(self.start_btn)
        self.snap_btn = QPushButton("截图")
        self.snap_btn.setFixedHeight(34)
        self.snap_btn.clicked.connect(self.snapshot)
        action.add(self.snap_btn)
        self.rec_btn = QPushButton("开始录制")
        self.rec_btn.setFixedHeight(34)
        self.rec_btn.clicked.connect(self.toggle_record)
        action.add(self.rec_btn)
        action.add_stretch(1)
        self.vcam_btn = QPushButton("启动输出")
        self.vcam_btn.setFixedHeight(34)
        self.vcam_btn.clicked.connect(self.toggle_vcam)
        action.add(self.vcam_btn)
        self.compat_btn = QPushButton("应用可见性")
        self.compat_btn.setFixedHeight(34)
        self.compat_btn.clicked.connect(self.check_compat)
        action.add(self.compat_btn)
        self.win_btn = QPushButton("权限设置")
        self.win_btn.setFixedHeight(34)
        self.win_btn.clicked.connect(self.open_windows_camera_settings)
        action.add(self.win_btn)

        shell = StudioShell(head, rail, stage_panel, action,
                            rail_width=T.STUDIO_CAMERA_RAIL_W,
                            rail_min_width=T.STUDIO_RAIL_MIN_W,
                            stage_min_width=T.STUDIO_STAGE_MIN_W,
                            stage_min_height=T.STUDIO_STAGE_MIN_H)
        self.shell = shell
        self.area = shell
        self.v.addWidget(shell)

    def _set_ai_hint(self, text: str) -> None:
        """AI 提示不再常驻占一行：写入隐藏标签，并把全文放进「AI 自动调参」的 tooltip。"""
        raw = str(text or "")
        try:
            self.ai_hint.setText(raw)
        except Exception as exc:
            note_swallowed('app/ui/camera_page.py:373 CameraPage._set_ai_hint', exc)
        tip = self._ai_check_tip
        self.ai_check.setToolTip((tip + "\n" + raw).strip() if raw else tip)

    def _show_vcam_help(self) -> None:
        QMessageBox.information(self, "虚拟摄像头说明", self.vcam_note.text())

    def apply_density(self, density: str) -> None:
        m = T.density_metrics(density)
        shell = getattr(self, "shell", None)
        if shell is not None:
            shell.apply_density(density)
        th = T.thumb_size(density)
        if density != "comfort":
            th = (48, 72)
        box = getattr(self, "source_view_box", None)
        if box is not None:
            box.set_thumb_size(*th)
        pad_v, pad_h = m["card_pad"]
        for card in self.findChildren(Card):
            card.apply_density(pad_v, pad_h, int(m["gap"]) // 2 or 6)
        lst = getattr(self, "source_list", None)
        if lst is not None:
            lst.setMaximumHeight(96 if density == "comfort" else 56)

    def reset_scroll(self) -> None:
        shell = getattr(self, "shell", None)
        sc = getattr(shell, "rail_scroll", None) if shell is not None else None
        if sc is not None:
            try:
                sc.verticalScrollBar().setValue(0)
            except Exception as exc:
                note_swallowed('app/ui/camera_page.py:405 CameraPage.reset_scroll', exc)

    # ------------------------------------------------------------------ 设备
    def scan_devices(self) -> None:
        """后台枚举摄像头；结果通过信号回到 UI 线程更新下拉框。"""
        if getattr(self, "_scan_worker", None) is not None and self._scan_worker.isRunning():
            return
        # 离屏自测/自动化没有真实摄像头，跳过 DShow 探测（也避免线程在解释器退出时被销毁）
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            self._on_devices_scanned([], "本机没有检测到摄像头（离屏自测）")
            return
        self.status.setText("正在检测摄像头…")
        self._scan_worker = _DeviceScanWorker(self)
        self._scan_worker.done.connect(self._on_devices_scanned)
        self._scan_worker.start()

    def _on_devices_scanned(self, found: list, status: str) -> None:
        self.device_combo.clear()
        if found:
            for i, name in found:
                self.device_combo.addItem(f"摄像头 {i} · {name}", i)
        else:
            self.device_combo.addItem("未检测到可用摄像头", -1)
        self.status.setText(status)

    def _camera_names(self) -> list[str]:
        """优先用 DirectShow 枚举：Qt/Media Foundation 经常看不到虚拟摄像头。"""
        names = vcam.directshow_names()
        if names:
            # 去重但保留 DirectShow 的顺序，索引才能和 OpenCV 对上
            seen, out = set(), []
            for n in names:
                if n not in seen:
                    seen.add(n)
                    out.append(n)
            return out
        try:
            from PySide6.QtMultimedia import QMediaDevices
            return [d.description() for d in QMediaDevices.videoInputs()]
        except Exception:
            return []

    @staticmethod
    def _is_output_name(name: str) -> bool:
        low = name.lower()
        return "obs virtual" in low or "hcsp" in low or "虚拟摄像头" in low

    # ------------------------------------------------------------------ 场景来源
    def _refresh_sources(self) -> None:
        prj = self.mw.project
        self._refreshing_sources = True
        self.source_list.clear()
        if not prj:
            it = QListWidgetItem("未打开项目，点击下方导入来源照片")
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.source_list.addItem(it)
        else:
            for s in prj.sources:
                path = str(s.get("path") or "")
                if not path:
                    continue
                it = QListWidgetItem(s.get("name") or Path(path).name)
                it.setData(Qt.ItemDataRole.UserRole, path)
                it.setData(Qt.ItemDataRole.UserRole + 1, s.get("face_box"))
                it.setData(Qt.ItemDataRole.UserRole + 2, s.get("id", ""))
                it.setData(Qt.ItemDataRole.UserRole + 3, s.get("headshot") or "")
                self.source_list.addItem(it)
            if self.source_list.count() == 0:
                it = QListWidgetItem("场景里还没有来源照片")
                it.setFlags(Qt.ItemFlag.NoItemFlags)
                self.source_list.addItem(it)
            sid = self.mw.scene.source_id if self.mw.scene else ""
            for i in range(self.source_list.count()):
                if self.source_list.item(i).data(Qt.ItemDataRole.UserRole + 2) == sid:
                    self.source_list.setCurrentRow(i)
                    break
        self._refreshing_sources = False

    def _on_source_row(self, row: int) -> None:
        if self._refreshing_sources or row < 0:
            return
        item = self.source_list.item(row)
        path = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not path or not Path(path).exists():
            return
        box = item.data(Qt.ItemDataRole.UserRole + 1)
        sid = str(item.data(Qt.ItemDataRole.UserRole + 2) or "")
        head = str(item.data(Qt.ItemDataRole.UserRole + 3) or "")
        self._show_source_preview({"path": path, "face_box": box, "headshot": head})
        if sid and self.mw.scene and self.mw.scene.source_id != sid:
            self.mw.use_source(sid)
        self._load_source(path, box, scene_sig=("list", sid or path))

    def _load_preview(self, canvas: FrameCanvas, path: str, caption: str = "") -> None:
        """把图片 / 视频首帧装进统一画框；视频先抽一帧再显示。"""
        if not path or not Path(path).exists():
            return
        p = Path(path)
        thumb = path
        if p.suffix.lower() in (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"):
            dst = TEMP_DIR / "ui_previews" / f"cam_{p.stem}_{abs(hash(path))}.jpg"
            thumb = make_thumbnail(path, dst) or ""
        frame = imread_unicode(thumb) if thumb else None
        if frame is None:
            return
        canvas.set_frame(frame, caption or p.name)
        canvas.setToolTip(str(path))

    def _make_headshot(self, path: str, box=None):
        """现场识别并裁出大头照（老项目没有存过大头照时使用）。"""
        key = f"{path}|{box}"
        if key in self._headshot_cache:
            return self._headshot_cache[key]
        img = imread_unicode(path)
        if self._headshot_detector is None:
            try:
                self._headshot_detector = FaceDetector()
            except Exception:
                self._headshot_detector = False
        crop, _found = headshot_from_image(img, box, self._headshot_detector or None)
        self._headshot_cache[key] = crop
        return crop

    def _show_source_preview(self, src: dict | None) -> None:
        """来源预览只呈现自动识别后裁出的那 1 张大头照。"""
        src = src or {}
        head = str(src.get("headshot") or "")
        if head and Path(head).exists():
            self._load_preview(self.source_view, head, "自动识别人脸 · 大头照")
            return
        path = str(src.get("path") or "")
        if not path or not Path(path).exists():
            self.source_view.clear("还没有选择场景来源")
            return
        frame = self._make_headshot(path, src.get("face_box"))
        if frame is not None:
            self.source_view.set_frame(frame, "现场识别人脸 · 大头照")
            return
        self._load_preview(self.source_view, path, "未识别到清晰人脸，暂显示整张照片")

    # ------------------------------------------------------------------ 目标场景
    def _on_target_mode(self, _index: int = -1) -> None:
        is_video = self.target_mode.currentData() == "video"
        self._video_mode = is_video
        self.device_wrap.setVisible(not is_video)
        self.video_wrap.setVisible(is_video)
        self.refresh_btn.setVisible(not is_video)
        self.start_btn.setText(
            ("停止播放" if is_video else "关闭摄像头") if self.cap is not None
            else ("播放视频" if is_video else "开启摄像头"))
        if is_video:
            self.target_view.clear("选择视频后显示首帧；处理结果会推送到虚拟摄像头")
            self.target_thumb.clear("目标首帧")
            if self._video_path:
                self._load_preview(self.target_view, self._video_path, "目标视频 · 首帧")
                self._load_preview(self.target_thumb, self._video_path, "目标视频 · 首帧")
        else:
            self.target_view.clear("实时摄像头目标场景")
            self.target_thumb.clear("目标首帧")

    def choose_target_video(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择目标视频", str(OUTPUTS_DIR),
            "视频 (*.mp4 *.mov *.mkv *.avi *.webm *.m4v)")
        if not path:
            return
        self._video_path = path
        self.video_path_label.setText(Path(path).name)
        self._load_preview(self.target_view, path, "目标视频 · 首帧")
        self._load_preview(self.target_thumb, path, "目标视频 · 首帧")
        self.mw.status_message(f"目标视频已选择：{Path(path).name}")

    def check_compat(self) -> None:
        names = vcam.directshow_names()
        visible = any(self._is_output_name(n) for n in names)
        if visible:
            self.compat_btn.setText("应用可见")
            self.vcam_note.setText(
                f"已确认桌面应用能看到 “{vcam.DEVICE_NAME}”。在 Telegram / Facebook / WhatsApp / "
                "Chrome / Zoom / Teams 的视频设置里选它即可；如果列表里没有，先完全退出该应用再重开。")
            self.mw.status_message(f"桌面应用可见：{vcam.DEVICE_NAME}")
        else:
            self.compat_btn.setText("未检测到")
            self.vcam_note.setText(
                f"桌面应用暂时看不到 “{vcam.DEVICE_NAME}”。先点“启动输出”，再完全退出并重开目标应用；"
                "仍不显示时，用管理员权限做一次系统级注册。")
            self.mw.status_message("桌面应用暂时看不到虚拟摄像头")

    def open_windows_camera_settings(self) -> None:
        QDesktopServices.openUrl(QUrl("ms-settings:privacy-webcam"))
        self.mw.status_message("已打开 Windows 摄像头权限设置：请允许桌面应用访问摄像头")

    # ------------------------------------------------------------------ 开关
    def _on_swap_toggled(self, on: bool) -> None:
        if on and self.live is None and self.cap is not None:
            self._start_live()

    def _on_opt_changed(self, _checked: bool = False) -> None:
        if self.live is not None:
            self.live.set_options(restore=False,
                                  color=bool(self._tuning.get("color", True)),
                                  feather=float(self._tuning.get("feather", 0.22)),
                                  only_largest=self.only_big_check.isChecked())

    # ---- AI 实时优化 ----
    def _on_ai_toggled(self, on: bool) -> None:
        settings.set("ai_live_optimize", bool(on))
        if not on:
            self._optimizer.reset()
            self._tuning = {"feather": 0.22, "color": True,
                            "only_largest": self.only_big_check.isChecked()}
            if self.live is not None:
                self.live.set_options(restore=False, color=True, feather=0.22,
                                      only_largest=self.only_big_check.isChecked())
            self._set_ai_hint("已关闭 AI 自动调参，恢复默认参数")
        else:
            self._set_ai_hint("AI 自动调参已开启：开播后按画面自动优化参数")

    def _apply_tuning(self, feather: float, color: bool, only_largest: bool,
                      note: str = "") -> None:
        """把一组参数应用到实时链路，并记下当前状态。"""
        self._tuning = {"feather": float(feather), "color": bool(color),
                        "only_largest": bool(only_largest)}
        if self.live is not None:
            self.live.set_options(restore=False, color=bool(color),
                                  feather=float(feather),
                                  only_largest=bool(only_largest))
        if note:
            self.mw.status_message(note)

    def _auto_tune(self, frame, boxes) -> None:
        """每帧调用，内部按 interval 限频；只在 AI 自动调参开启时生效。"""
        if not self.ai_check.isChecked() or self.live is None:
            return
        if not boxes and self._optimizer.due():
            try:
                boxes = [{"pid": i, "label": f"人物 {i:02d}", "bbox": b.as_list()}
                         for i, b in enumerate(self.detector.detect(frame, 0.5), start=1)]
            except Exception:
                boxes = []
        tuning = self._optimizer.analyze(frame, boxes,
                                         self.only_big_check.isChecked())
        if tuning is None:
            return
        self._apply_tuning(tuning.feather, tuning.color, tuning.only_largest)
        self._set_ai_hint(f"{tuning.as_text()}\n"
                            f"画面指标：{self._optimizer.metrics.as_text()}")

    @button_guard("camera_ai_analyze", cooldown_ms=1000)
    def ask_ai_analyze(self) -> None:
        """把当前画面指标交给大模型，拿回建议并自动应用。"""
        if self._last_frame is None:
            self.mw.status_message("还没有画面，先开启摄像头或播放视频")
            return
        if self._ai_worker is not None and self._ai_worker.isRunning():
            self.mw.status_message("AI 正在分析画面，请稍候")
            return
        self._optimizer.analyze(self._last_frame, self._last_boxes,
                                self.only_big_check.isChecked(), force=True)
        metrics = self._optimizer.metrics.as_dict()
        self._set_ai_hint(f"AI 正在分析画面……\n画面指标：{self._optimizer.metrics.as_text()}")
        self.ai_btn.setEnabled(False)
        self._ai_worker = _LiveAdviceWorker(metrics, dict(self._tuning), self)
        self._ai_worker.done.connect(self._on_ai_advice)
        self._ai_worker.failed.connect(self._on_ai_failed)
        self._ai_worker.start()

    def _on_ai_advice(self, advice: dict) -> None:
        self._ai_worker = None
        self.ai_btn.setEnabled(True)
        self._apply_tuning(advice.get("feather", 0.22), advice.get("color", True),
                           advice.get("only_largest", self.only_big_check.isChecked()))
        self._set_ai_hint(
            f"AI（{advice.get('source', '大模型')}）建议：{advice.get('note')}\n"
            f"已应用：羽化 {float(advice.get('feather', 0.22)):.2f} · "
            f"颜色匹配 {'开' if advice.get('color') else '关'}")
        self.mw.status_message(f"AI 调参建议已应用：{advice.get('note')}")

    def _on_ai_failed(self, msg: str) -> None:
        self._ai_worker = None
        self.ai_btn.setEnabled(True)
        self._set_ai_hint(f"AI 分析失败：{msg}；已保留本地规则参数")
        self.mw.status_message(f"AI 分析失败：{msg}")

    @button_guard("camera_toggle", cooldown_ms=1000)
    def toggle(self) -> None:
        if self.cap is not None:
            self.stop()
            return
        # 模型就绪检查：未就绪时弹引导对话框，跳转设置页检查随包模型
        if not require_model_ready(self, self.mw.engine,
                                   lambda: self.mw.navigate("settings")):
            return
        if self._video_mode:
            if not self._video_path or not Path(self._video_path).exists():
                self.mw.status_message("请先选择一段目标视频")
                return
            cap = cv2.VideoCapture(str(self._video_path))
            if not cap.isOpened():
                cap.release()
                self.mw.status_message("目标视频打开失败，文件可能已损坏或格式不受支持")
                return
            self.status.setText("目标视频已开始播放（循环）")
        else:
            idx = self.device_combo.currentData()
            if idx is None or int(idx) < 0:
                # 占位项（data=-1）可能是“正在检测摄像头…”，此时不能报“没有设备”
                scanning = (getattr(self, "_scan_worker", None) is not None
                            and self._scan_worker.isRunning())
                self.mw.status_message(
                    "正在检测摄像头，请稍候再试" if scanning else "没有可用摄像头设备")
                return
            cap = cv2.VideoCapture(int(idx), cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap.release()
                self.mw.status_message("摄像头打开失败，可能被其他程序占用")
                return
            # 采集端调优：把内部缓冲压到 1 帧，避免缓存积压导致画面延迟；
            # 请求 30fps，消费端 timer 以 33ms 取帧，两者对齐。
            try:
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                cap.set(cv2.CAP_PROP_FPS, 30)
            except Exception as exc:
                note_swallowed('app/ui/camera_page.py:726 CameraPage.toggle', exc)
            self.status.setText("摄像头已打开")
        self.cap = cap
        self.start_btn.setText("关闭摄像头" if not self._video_mode else "停止播放")
        # 若用户要求换脸但模型未就绪，先不打开定时器，避免半初始化状态
        if self.swap_check.isChecked() and not self.mw.engine.status.swap_ready:
            self.swap_check.setChecked(False)
            self.cap.release()
            self.cap = None
            self.start_btn.setText("开启摄像头")
            self.mw.status_message(self.mw.engine.status.detail or "换脸功能还没准备好，请到设置页检查随包模型")
            return
        self.timer.start(33)
        # 启动后台抓帧线程，避免 cap.read() 阻塞 GUI 线程
        self._grabber = _FrameGrabber(cap, self._video_mode, self)
        self._grabber.frame_ready.connect(self._on_frame_ready)
        self._grabber.start()
        self._t0 = time.time()
        self._frame_no = 0
        self._optimizer.reset()
        if self.ai_check.isChecked():
            self._set_ai_hint("AI 自动调参已开启：正在按画面优化参数…")
        if self.swap_check.isChecked():
            self._start_live()

    def _start_live(self) -> None:
        st = self.mw.engine.status
        if not st.swap_ready:
            self.swap_check.setChecked(False)
            self.mw.status_message(st.detail or "换脸功能还没准备好，请到设置页检查随包模型")
            return
        self.live = LiveSwapper(self.mw.engine, self)
        self.live.set_options(restore=False,
                              color=bool(self._tuning.get("color", True)),
                              feather=float(self._tuning.get("feather", 0.22)),
                              only_largest=self.only_big_check.isChecked())
        self.live.start()
        if not self.source:
            self.use_scene_source(silent=True)
        if self.source is not None:
            self.live.set_source(self.source)
            self.src_pill.setText("已就绪")
            self.src_pill.set_kind("ok")
        elif self._loader is None:
            self.src_pill.setText("未选择身份")
            self.src_pill.set_kind("warn")
            self.mw.status_message("还没有换脸身份：请选择一张正脸照片，否则摄像头画面不会换脸")

    def stop(self) -> None:
        timer = getattr(self, "timer", None)
        if timer is not None:
            timer.stop()
        # 停止后台抓帧线程
        grabber = getattr(self, "_grabber", None)
        if grabber is not None:
            stopped = grabber.stop(3000)
            if not stopped:
                # Releasing capture is the available way to interrupt a native
                # blocking read. Some drivers still do not return promptly.
                cap = getattr(self, "cap", None)
                if cap is not None:
                    try:
                        cap.release()
                    except Exception as exc:
                        note_swallowed('app/ui/camera_page.py:CameraPage.stop', exc)
                stopped = grabber.stop(1000)
            if not stopped:
                try:
                    grabber.setParent(None)
                except RuntimeError:
                    pass
                _KEEP_ALIVE_GRABBERS.add(grabber)
                grabber.finished.connect(lambda g=grabber: _KEEP_ALIVE_GRABBERS.discard(g))
            self._grabber = None
        # 清空抓帧队列
        while True:
            try:
                self._grabber_queue.get_nowait()
            except queue.Empty:
                break
        if getattr(self, "_scan_worker", None) is not None and self._scan_worker.isRunning():
            self._scan_worker.wait(3000)
        if getattr(self, "cap", None) is not None:
            try:
                self.cap.release()
            except Exception as exc:
                note_swallowed('app/ui/camera_page.py:CameraPage.stop', exc)
            self.cap = None
        if self.live is not None:
            self.live.stop()
            self.live = None
        self.start_btn.setText("开启摄像头")
        self.canvas.clear("摄像头已关闭")
        self.canvas.set_overlay([], [], False)
        self.target_view.clear("实时摄像头目标场景")
        self.target_thumb.clear("目标首帧")
        if self._writer is not None:
            self._writer.release()
            self._writer = None
            self.rec_btn.setText("开始录制")
        self.vcam.stop()
        self.vcam_btn.setText("启动输出")
        self._optimizer.reset()
        if hasattr(self, "ai_hint"):
            self._set_ai_hint("摄像头已关闭；重新开播后 AI 会继续自动优化")

    def _on_frame_ready(self, frame, ok: bool) -> None:
        """后台抓帧线程回调：把最新帧放入队列，供 _tick() 消费。"""
        try:
            self._grabber_queue.put_nowait(frame)
        except queue.Full:
            # 队列满则丢弃旧帧，只保留最新
            try:
                self._grabber_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._grabber_queue.put_nowait(frame)
            except queue.Full:
                pass

    # ------------------------------------------------------------------ 每帧
    def _tick(self) -> None:
        if self.cap is None:
            return
        # 从后台抓帧队列获取最新帧（非阻塞），避免 cap.read() 阻塞 GUI 线程
        try:
            frame = self._grabber_queue.get_nowait()
        except queue.Empty:
            return
        if frame is None:
            if self._video_mode:
                try:
                    self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    frame = self.cap.read()[1]
                except Exception:
                    frame = None
            if frame is None:
                self.stop()
                self.mw.status_message(
                    "目标视频读取失败" if self._video_mode else "摄像头读取失败")
                return
        self._frame_no += 1
        self._stats.tick()
        if not self._video_mode and _is_solid_placeholder(frame):
            if not self._placeholder_warned:
                self._placeholder_warned = True
                self._set_ai_hint(
                    "输入摄像头当前是纯色占位画面（虚拟机/无物理摄像头时常见，例如 VirtualBox Webcam）。"
                    "请把左栏「目标类型」改为「视频文件」并选择一段视频，或连接真实摄像头后重新开播；"
                    "虚拟摄像头会原样输出输入画面。")
                self.mw.status_message("输入摄像头只有纯色占位画面：请改用「视频文件」目标或连接真实摄像头")
        elif self._placeholder_warned:
            self._placeholder_warned = False
            if self.ai_check.isChecked():
                self._set_ai_hint("AI 自动调参已开启：正在按画面优化参数…")
            else:
                self._set_ai_hint("AI 会在开播后按画面自动优化参数")
        # 本地摄像头内容显示在目标窗口（每 3 帧更新一次，降低开销）
        if self._frame_no % 3 == 1:
            self._show_local_preview(frame)
        if self.box_check.isChecked() and self._frame_no % 5 == 1:
            self._last_boxes = []
            for i, b in enumerate(self.detector.detect(frame, 0.5), start=1):
                self._last_boxes.append({"pid": i, "label": f"人物 {i:02d}",
                                         "bbox": b.as_list(), "score": b.score})
        # AI 自动调参：按画面情况调整羽化/颜色匹配（内部限频，~几秒一次）
        self._auto_tune(frame, self._last_boxes)
        staged_frame = None
        if self.live is not None and self.source is not None:
            self.live.submit(frame)          # 换脸在后台线程做
            item = self.live.poll()
            if item is not None:
                self._faces = item[1]
                self._swap_ms = item[2] * 1000.0
                staged_frame = item[0]
            err = self.live.pop_error()
            if err:
                self.mw.status_message(err)
        else:
            staged_frame = frame
        # 无论是否换脸，只要有 staging 帧就更新界面并推送虚拟摄像头，
        # 避免后台线程暂时未产出导致虚拟摄像头长时间无新帧而回退占位图。
        if staged_frame is not None:
            self._show(staged_frame, self._faces if self.live is not None else 0)
        elif self.vcam.active:
            # 后台线程暂时无产出，仍需推送最近一帧保持 OBS 滤镜活跃
            if self._last_frame is not None:
                staged = compose_stage_frame(self._last_frame)
                if staged is not None:
                    self.vcam.send(staged)

    def _on_swapped(self, frame, faces: int, dt: float) -> None:  # 兼容旧信号
        self._faces = faces
        self._swap_ms = dt * 1000.0
        self._show(frame, faces)

    def _show_local_preview(self, frame) -> None:
        """把本地摄像头原始画面显示在目标窗口（同一套统一画框）。"""
        if frame is None:
            return
        try:
            self.target_view.set_frame(frame, "本地摄像头原始画面")
            self.target_thumb.set_frame(frame, "本地摄像头原始画面")
        except Exception as exc:
            note_swallowed('app/ui/camera_page.py:874 CameraPage._show_local_preview', exc)

    def _show(self, frame, faces: int) -> None:
        self._last_frame = frame
        self.canvas.set_frame(frame)
        self.canvas.set_overlay(self._last_boxes, [], self.box_check.isChecked())
        # 虚拟摄像头与录制都用同一份「统一规格」画面，界面看到什么就推送什么
        staged = compose_stage_frame(frame)
        if self.vcam.active and staged is not None:
            self.vcam.send(staged)
        cam_fps = self._stats.fps
        bits = [f"采集 {cam_fps:0.1f} fps"]
        if self.live is not None and self.source is not None:
            bits.append(f"换脸 {1000.0 / max(1.0, self._swap_ms):0.1f} 帧/秒"
                        if self._swap_ms else "换脸准备中")
            bits.append(f"本帧换脸 {faces} 张")
        if self.vcam.active:
            bits.append(f"已推送 {self.vcam.frames} 帧")
        bits.append(f"第 {self._frame_no} 帧")
        self.status.setText(" · ".join(bits))
        mw = getattr(self, "mw", None)
        if (self.live is not None and self.source is not None
                and bool(settings.get("realtime_quality_preview", True))):
            try:
                preview_text = self.live.preview_text()
                self.quality_preview.setText("实时质量预览：" + preview_text)
                if mw is not None and hasattr(mw, "live_preview_label"):
                    mw.live_preview_label.setText(preview_text)
            except Exception as exc:
                note_swallowed('app/ui/camera_page.py:903 CameraPage._show', exc)
        elif mw is not None and hasattr(mw, "live_preview_label"):
            try:
                mw.live_preview_label.setText("")
            except Exception as exc:
                note_swallowed('app/ui/camera_page.py:908 CameraPage._show', exc)
        if self._writer is not None and staged is not None:
            self._writer.write(staged)

    # ------------------------------------------------------------------ 来源
    def choose_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择来源照片", str(OUTPUTS_DIR),
                                             "图片 (*.jpg *.jpeg *.png *.webp *.bmp)")
        if path:
            # 临时选择的照片同样只呈现裁剪后的大头照
            self._show_source_preview({"path": path})
            self._load_source(path, None)

    def use_scene_source(self, silent: bool = False) -> None:
        prj, sc = self.mw.project, self.mw.scene
        src = prj.source(sc.source_id) if (prj and sc) else None
        if not src or not Path(src.get("path", "")).exists():
            if not silent:
                self.mw.status_message("场景里还没有来源照片，请先导入或临时选一张")
            return
        path = str(src["path"])
        box = src.get("face_box")
        self._show_source_preview(src)
        sig = (path, repr(box))
        # 场景身份换人、或之前加载失败/未选择时必须重新加载；
        # 旧代码只在 self.source is None 时加载，选完身份后状态仍会停在“未选择”。
        if self.source is not None and self._scene_sig == sig:
            if self.live is not None:
                self.live.set_source(self.source)
            self.refresh()
            return
        if not silent:
            self.mw.status_message("正在读取场景来源照片的人脸…")
        self._load_source(path, box, scene_sig=sig)

    def _load_source(self, path: str, box, scene_sig: object = None) -> None:
        req = (str(path), box, scene_sig)
        if self._loader is not None and self._loader.isRunning():
            self._pending_source = req
            return
        st = self.mw.engine.status
        if not st.swap_ready:
            self.mw.status_message(st.detail or "换脸功能还没准备好，请到设置页检查随包模型")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self.src_pill.setText("读取中")
        self.src_pill.set_kind("warn")
        self.src_label.setText("正在读取来源照片的人脸…")
        self._loading_sig = scene_sig
        self._loader = _SourceLoader(self.mw.engine, str(path), box, self)
        self._loader.done.connect(self._source_ready)
        self._loader.start()

    def _source_ready(self, src, err: str) -> None:
        QApplication.restoreOverrideCursor()
        self._loader = None
        if src is None:
            self.source = None
            self._scene_sig = self._loading_sig
            self.src_pill.setText("加载失败")
            self.src_pill.set_kind("warn")
            self.src_label.setText(err or "来源照片不可用，请重新选择一张正脸照片")
            self.mw.status_message(err or "来源照片不可用")
        else:
            self.source = src
            self._scene_sig = self._loading_sig
            if self.live is not None:
                self.live.set_source(src)
            self.src_pill.setText("已就绪")
            self.src_pill.set_kind("ok")
            h, w = getattr(src, "preview", None).shape[:2] if getattr(src, "preview", None) is not None else (0, 0)
            self.src_label.setText(f"已从照片中锁定一张人脸（参考尺寸 {w}×{h}）。"
                                   "换脸时会在画面里自动找到人脸并替换。")
            if self.cap is not None:
                self.mw.status_message("换脸身份已就绪，画面会实时合成")
        pending = self._pending_source
        self._pending_source = None
        if pending and pending[2] != self._loading_sig:
            QTimer.singleShot(0, lambda: self._load_source(pending[0], pending[1], pending[2]))

    # ------------------------------------------------------------------ 拍摄
    def snapshot(self) -> None:
        frame = self._last_frame
        if frame is None:
            self.mw.status_message("摄像头未启动")
            return
        prj = self.mw.project
        out_dir = (prj.previews_dir if prj else OUTPUTS_DIR)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"camera_{time.strftime('%Y%m%d_%H%M%S')}.jpg"
        if imwrite_unicode(path, frame, 95):
            self.mw.status_message(f"已保存截图：{path.name}")
            self.mw.register_output("camera", str(path), "摄像头截图" +
                                    ("（已换脸）" if self.live is not None else ""), "preview")

    def toggle_record(self) -> None:
        if self.cap is None:
            self.mw.status_message("请先开始实时")
            return
        if self._writer is not None:
            self._writer.release()
            self._writer = None
            self.rec_btn.setText("开始录制")
            self.mw.status_message(f"录制完成：{self._record_path}")
            if self._record_path:
                self.mw.register_output("camera", self._record_path, "摄像头录制", "preview")
            return
        prj = self.mw.project
        out_dir = prj.outputs_dir if prj else OUTPUTS_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"camera_record_{time.strftime('%Y%m%d_%H%M%S')}.mp4"
        # 录制尺寸与虚拟摄像头输出一致（统一画框），画面不拉伸
        w, h = stage_dims()
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 25, (w, h))
        if not writer.isOpened():
            self.mw.status_message("录制编码器初始化失败")
            return
        self._writer = writer
        self._record_path = str(path)
        self.rec_btn.setText("停止录制")

    # ------------------------------------------------------------------ 虚拟摄像头
    @button_guard("camera_vcam_toggle", cooldown_ms=1000)
    def toggle_vcam(self) -> None:
        if self.vcam.active:
            self.vcam.stop()
            self.vcam_btn.setText("启动输出")
            self.mw.status_message("已停止虚拟摄像头输出")
            self.refresh()
            return
        # 输入只有纯色占位画面时不要推给虚拟摄像头，避免对端只看到蓝屏/灰屏
        if not self._video_mode and _is_solid_placeholder(self._last_frame):
            self.mw.status_message("输入摄像头只有纯色占位画面：请把「目标类型」改为「视频文件」，或连接真实摄像头")
            self._set_ai_hint(
                "无法启动输出：输入摄像头当前输出纯色占位画面（虚拟机/无物理摄像头时常见）。"
                "请把左栏「目标类型」改为「视频文件」并选择一段视频，或连接真实摄像头后重新开播。")
            self.vcam_btn.setText("启动输出")
            self.refresh()
            return
        # 输出规格固定为统一画框（默认 720×1080），消费端看到的尺寸始终一致
        w, h = stage_dims()
        ok, msg = self.vcam.start(w, h, 30)
        if not ok:
            self.mw.status_message(msg)
            self.vcam_btn.setText("重试启动")
            self.refresh()
            return
        # 确保首帧有有效内容：优先用已缓存的 _last_frame，若无则从摄像头读一帧。
        # 避免在摄像头尚未读到首帧时就启动虚拟摄像头，导致对方持续看到灰底/蓝色占位图。
        frame = self._last_frame
        if frame is None and self.cap is not None and self.cap.isOpened():
            ok_read, frame = self.cap.read()
            if not ok_read or frame is None:
                frame = None
        if frame is None:
            # 无法获取有效首帧，停止已启动的虚拟摄像头并提示用户
            self.vcam.stop()
            self.mw.status_message("无法获取摄像头画面，请先确认摄像头已打开并能正常读取帧")
            self.vcam_btn.setText("启动输出")
            self.refresh()
            return
        staged = compose_stage_frame(frame)
        if staged is not None:
            self.vcam.send(staged)   # 立即推一帧，避免对方先看到灰底
        self.vcam_btn.setText("停止输出")
        self.mw.status_message(msg)
        self.refresh()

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

    def refresh(self) -> None:
        if not self._scanned:
            self._scanned = True
            self.scan_devices()
        self._refresh_sources()
        prj, sc = self.mw.project, self.mw.scene
        scene_src = prj.source(sc.source_id) if (prj and sc) else None
        if scene_src:
            path = str(scene_src.get("path") or "")
            if path and not self._source_path:
                self._source_path = path
            if path:
                self._show_source_preview(scene_src)
        st = self.mw.engine.status
        self.swap_check.setEnabled(st.swap_ready)
        if not st.swap_ready:
            self.swap_check.setChecked(False)
        if self.source is not None:
            self.src_pill.setText("已就绪")
            self.src_pill.set_kind("ok")
        elif self._loader is not None and self._loader.isRunning():
            self.src_pill.setText("读取中")
            self.src_pill.set_kind("warn")
        elif scene_src:
            self.src_pill.setText("待加载")
            self.src_pill.set_kind("warn")
            self.src_label.setText("开始实时时自动识别人脸")
        else:
            self.src_pill.setText("未选择")
            self.src_pill.set_kind("muted")
        ok, msg = self.vcam.available()
        if self.vcam.active:
            self.vcam_pill.setText("推送中")
            self.vcam_pill.set_kind("ok")
            self.vcam_hint.setText(f"{self.vcam.device} · {self.vcam.width}×{self.vcam.height}")
        else:
            self.vcam_pill.setText("可用" if ok else "不可用")
            self.vcam_pill.set_kind("ok" if ok else "muted")
            self.vcam_hint.setText(msg)
            self.vcam_btn.setEnabled(ok)

    def hideEvent(self, event) -> None:  # noqa: N802
        """离开虚拟摄像头页面时停止采集，释放设备，避免后台持续占 CPU（缓解切换卡顿）。"""
        try:
            if self.cap is not None:
                self.stop()
        except Exception as exc:
            note_swallowed('app/ui/camera_page.py:1137 CameraPage.hideEvent', exc)
        super().hideEvent(event)

