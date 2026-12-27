"""主窗口：顶部工具栏 / 左侧导航 / 中央工作区 / 右侧参数 / 底部时间线与任务 / 状态栏。"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor, QAction, QDesktopServices, QGuiApplication, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QProgressDialog, QPushButton,
    QSizePolicy, QStackedWidget, QTabWidget, QTableWidget, QTableWidgetItem, QToolButton,
    QVBoxLayout, QWidget, QScrollArea, QMenu,
)

from ..core import branding, gpu, health, result_log
from ..core.faces import FaceDetector, analyze_source, analyze_target, best_face
from ..core.jobs import JobOptions, write_sidecar
from ..core.media import imread_unicode, imwrite_unicode, make_thumbnail, probe
from ..core.paths import (APP_NAME, APP_SUBTITLE, APP_VERSION, BACKUPS_DIR, MODELS_DIR,
                          OUTPUTS_DIR, PROJECTS_DIR, TASK_STATE_FILE, TEMP_DIR, ensure_dirs)
from ..core.project import (Project, backup_project, create_project, load_project, new_id)
from ..core.settings import settings
from ..core.support import qt_critical_pending, show_error
from ..application.service_container import service_container
from ..core.swap import EngineStatus
from . import layout_tokens as T
from . import theme
from .common import ElidedLabel, Pill, label
from .inspector import Inspector
from .media_view import PreviewArea
from .ai_page import AiPage
from .ar_page import ArPage
from .pages import OverviewPage, PersonsPage, ScenesPage, SourcesPage, TargetsPage
from .pages_extra import (CameraPage, OutputsPage, SettingsPage, TasksPage, WorkspacePage)
from .timeline import TimelineWidget
from ..core.error_log import note_swallowed

NAV = [
    ("overview", "项目概览"),
    ("ai", "AI 自动合成工作台"),
    ("ar", "AR 自动合成"),
    ("outputs", "成果内容"),
    ("camera", "虚拟摄像头"),
    ("settings", "系统设置"),
]

# 旧页面 key → 新侧边栏入口（旧入口保留兼容，不再有二级标签页）
PAGE_ROUTE = {
    "overview": ("overview", ""),
    "ai": ("ai", ""),
    "workbench": ("ai", ""),
    "sources": ("ai", ""),
    "targets": ("ai", ""),
    "persons": ("ai", ""),
    "workspace": ("ai", ""),
    "tasks": ("ai", ""),
    "ar": ("ar", ""),
    "ar_manual": ("ar", ""),
    "outputs": ("outputs", ""),
    "results": ("outputs", ""),
    "scenes": ("outputs", ""),
    "camera": ("camera", ""),
    "settings": ("settings", ""),
}


# 关窗时若后台 QThread 仍未结束，脱离父对象后在这里保活，
# 避免 QThread 随窗口销毁时仍在运行导致 qFatal（0xC0000409）。
_KEEP_ALIVE_THREADS: list = []


class _HealthWorker(QThread):
    """健康巡检后台线程：cache 扫描/磁盘查询/模型清单不再阻塞 UI 线程。"""

    done = Signal(dict)

    def __init__(self, jobs, project, parent=None) -> None:
        super().__init__(parent)
        self._jobs = jobs
        self._project = project

    def run(self) -> None:
        try:
            snap = health.snapshot(self._jobs, self._project)
            health.log(snap)
            self.done.emit(snap)
        except Exception as exc:
            self.done.emit({"level": "warn", "issues": [
                {"level": "warn", "text": f"健康检查异常：{exc}"}]})


class _PrewarmWorker(QThread):
    """后台预热检测/特征/换脸 Session，完成后回主线程更新状态栏。"""

    done = Signal(bool, str)

    def __init__(self, engine, parent=None) -> None:
        super().__init__(parent)
        self._engine = engine

    def run(self) -> None:
        try:
            ok = bool(self._engine.prewarm(include_restore=False))
            detail = "" if ok else (self._engine.status.detail or "未知原因")
            self.done.emit(ok, detail)
        except Exception as exc:
            self.done.emit(False, f"{type(exc).__name__}: {exc}")


def compute_default_geometry(avail: QRect) -> QRect:
    """按屏幕可用区计算默认窗口：完整落在工作区内并居中。

    纯函数，供启动与自测复用；WINDOW_MAX_* 只限制宽屏上的默认上限，
    小屏优先保证不越界（可用区比最小尺寸更小时直接铺满可用区）。
    """
    if avail.width() <= 0 or avail.height() <= 0:
        return QRect(0, 0, T.WINDOW_DEFAULT_W, T.WINDOW_DEFAULT_H)
    mx = max(40, min(160, int(avail.width() * 0.10)))
    my = max(32, min(90, int(avail.height() * 0.08)))
    w = min(max(avail.width() - mx, 960), T.WINDOW_MAX_W, avail.width())
    h = min(max(avail.height() - my, 560), T.WINDOW_MAX_H, avail.height())
    x = avail.x() + (avail.width() - w) // 2
    y = avail.y() + (avail.height() - h) // 2
    return QRect(x, y, w, h)


class MainWindow(QMainWindow):
    def __init__(self, container=None, authorized: bool = False, on_unlock=None) -> None:
        super().__init__()
        ensure_dirs()
        # 使用传入的 container，否则回退到模块级 service_container
        from ..application.service_container import service_container as _sc
        self._container = container or _sc
        self._authorized = bool(authorized)
        self._on_unlock = on_unlock
        self._gate_panel = None
        self._gate_rejected = False
        self.settings = settings
        self.project: Project | None = None
        self.scene_id: str = ""
        # 检测器 / 引擎 / 调度器一律懒加载：未授权前不构造、不加载模型、不起后台线程。
        self._detector = None
        self._engine = None
        self._jobs = None
        self.job_logs: list[str] = []
        self._loaded_target: str = ""
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self._snapshot_ready = True
        self._last_health: dict = {}
        self._health_worker: _HealthWorker | None = None
        self._dirty_pages: set = set()  # 待刷新的非可见页面，切换到时再懒加载
        self.all_outputs: list[dict] = []  # 全局输出记录，用于无项目/无场景时的成果显示

        self.setWindowTitle(APP_NAME)
        # v6.2.4：窗口图标使用随包的真实产品图标（找不到资源时保持系统默认）
        _icon_pm = self._app_icon_pixmap(64)
        if _icon_pm is not None:
            self.setWindowIcon(QIcon(_icon_pm))
        # 布局状态：侧栏折叠 / 参数面板收起 / 底部 Dock 展开，均写入设置持久化
        self._nav_compact = bool(self.settings.get("ui_nav_compact", False))
        # v5.2.0：参数面板默认收起（只有宽屏且用户手动打开才常驻）；底部 Dock 默认折叠
        self._inspector_hidden = bool(self.settings.get("ui_inspector_hidden", True))
        self._inspector_manual = bool(self.settings.get("ui_inspector_manual", False))
        self._dock_expanded = bool(self.settings.get("ui_dock_expanded", False))
        self._density = ""
        self._geo_restored = False
        self._screen_wired = False
        self._build()
        self._wire()
        self._restore_or_center_geometry()

        self.undo_timer = QTimer(self)
        self.undo_timer.setSingleShot(True)
        self.undo_timer.timeout.connect(self._push_snapshot)

        # 低频轮询 Qt Critical 消息：不在 Qt 消息处理器内部弹窗（会重入事件循环），
        # 统一由主窗口在事件循环空闲时展示，避免嵌套模态框导致卡死。
        self._qt_critical_timer = QTimer(self)
        self._qt_critical_timer.setInterval(1000)
        self._qt_critical_timer.timeout.connect(self._check_qt_critical)
        self._qt_critical_timer.start()

        self._prewarm_worker: _PrewarmWorker | None = None
        self._prewarm_timer = None

        if self._authorized:
            self._start_runtime()
        else:
            self._attach_gate_overlay()

    # ---------------- 懒加载业务组件（解锁后首次使用才构造） ----------------
    @property
    def detector(self):
        if self._detector is None:
            self._detector = FaceDetector()
        return self._detector

    @property
    def engine(self):
        if self._engine is None:
            self._engine = self._container.image_service.engine
        return self._engine

    @property
    def jobs(self):
        if self._jobs is None:
            self._jobs = self._container.scheduler
        return self._jobs

    # ---------------- 启动门禁（内嵌面板，非独立弹窗） ----------------
    def _attach_gate_overlay(self) -> None:
        """在主窗口内铺一层门禁面板，遮挡业务界面；解锁后移除。"""
        from .login_dialog import GatePanel

        self._gate_panel = GatePanel(self)
        self._gate_panel.setObjectName("GateOverlay")
        self._gate_panel.setAutoFillBackground(True)
        self._gate_panel.accepted.connect(self._on_gate_accepted)
        self._gate_panel.rejected.connect(self._on_gate_rejected)
        self._gate_panel.resize(self.size())
        self._gate_panel.raise_()
        self._gate_panel.show()
        QTimer.singleShot(100, self._gate_panel.focus_input)

    def _start_runtime(self) -> None:
        """授权通过后启动后台巡检、预热、恢复上次项目与界面刷新。"""
        self.jobs.changed.connect(self._on_jobs_changed)
        self.jobs.log.connect(self._on_job_log)
        self._health_timer = QTimer(self)
        self._health_timer.setInterval(int(self.settings.get("health_interval_s", 8)) * 1000)
        self._health_timer.timeout.connect(self._health_tick)
        self._health_timer.start()
        QTimer.singleShot(1200, self._health_tick)

        # 启动 6s 后在后台预热模型 Session：把首次任务的冷加载挪到空闲期，
        # 同时用状态栏反馈进度；--shot 自动化截图跳过，避免拖慢出图。
        headless = os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"
        if "--shot" not in sys.argv and not headless:
            self._prewarm_timer = QTimer(self)
            self._prewarm_timer.setSingleShot(True)
            self._prewarm_timer.timeout.connect(self._prewarm_models)
            self._prewarm_timer.start(6000)
            self.status_engine.setText("运算 就绪中···")

        last = self.settings.get("last_project", "")
        if last and Path(last).exists():
            self.open_project(last, silent=True)
        self.refresh_all()

    def _on_gate_accepted(self, code: str, method: str) -> None:
        # 仅固定激活码写入本机激活记录；TOTP 不落盘。
        if method == "fixed":
            from ..core import login_auth
            login_auth.persist_activation(code)
        self._authorized = True
        if self._gate_panel is not None:
            self._gate_panel.close()
            self._gate_panel.deleteLater()
            self._gate_panel = None
        self._start_runtime()
        try:
            if self._on_unlock is not None:
                self._on_unlock()
        except Exception as exc:
            note_swallowed("app/ui/main_window.py:MainWindow._on_gate_accepted", exc)

    def _on_gate_rejected(self) -> None:
        self._gate_rejected = True
        self.close()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._gate_panel is not None:
            self._gate_panel.resize(self.size())

    # ------------------------------------------------------------------
    @property
    def scene(self):
        return self.project.scene(self.scene_id) if self.project else None

    def root_dir(self) -> Path:
        return PROJECTS_DIR.parent

    # ---------------- 窗口几何（居中默认 + 记忆恢复 + 换屏/DPI 保护） ----------------
    @staticmethod
    def _primary_avail() -> QRect:
        scr = QGuiApplication.primaryScreen() or QApplication.primaryScreen()
        if scr is not None:
            return scr.availableGeometry()
        return QRect(0, 0, 1280, 720)

    def _apply_min_size(self, avail: QRect) -> None:
        """最小尺寸按逻辑工作区动态钳制，避免最小尺寸比屏幕还大。"""
        mw = min(T.WINDOW_MIN_W, max(640, avail.width()))
        mh = min(T.WINDOW_MIN_H, max(480, avail.height()))
        self.setMinimumSize(mw, mh)

    def _saved_geometry(self, screens: list) -> QRect | None:
        """读取并校验上次保存的几何；越界/比例异常/旧版本一律返回 None。"""
        try:
            if int(self.settings.get("ui_geo_version", 0) or 0) < T.WINDOW_GEO_VERSION:
                return None
        except Exception:
            return None
        raw = str(self.settings.get("ui_window_geo", "") or "")
        if not raw:
            return None
        try:
            x, y, w, h = (int(v) for v in raw.split(","))
        except Exception:
            return None
        if w < 600 or h < 400:
            return None
        rect = QRect(x, y, w, h)
        best, best_area = None, 0
        for scr in screens or []:
            avail = scr.availableGeometry()
            inter = avail.intersected(rect)
            area = max(0, inter.width()) * max(0, inter.height())
            if area > best_area:
                best, best_area = scr, area
        if best is None or best_area < rect.width() * rect.height() * 0.4:
            return None
        avail = best.availableGeometry()
        # 换屏/改 DPI：保存的窗口比当前工作区明显大，丢弃旧值并按当前屏重新居中
        if rect.width() > avail.width() * 1.10 or rect.height() > avail.height() * 1.10:
            return None
        w = min(w, avail.width())
        h = min(h, avail.height())
        x = max(avail.left(), min(x, avail.right() - w + 1))
        y = max(avail.top(), min(y, avail.bottom() - h + 1))
        return QRect(x, y, w, h)

    def _restore_or_center_geometry(self) -> None:
        screens = list(QGuiApplication.screens())
        avail = self._primary_avail()
        self._apply_min_size(avail)
        geo = self._saved_geometry(screens)
        self._geo_was_default = geo is None
        if geo is None:
            scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            avail = scr.availableGeometry() if scr is not None else avail
            self._apply_min_size(avail)
            geo = compute_default_geometry(avail)
        self.setGeometry(geo)
        self._apply_nav_compact()
        if bool(self.settings.get("ui_window_maximized", False)) and not ("--size" in sys.argv):
            self.showMaximized()

    def _center_frame(self) -> None:
        """按真实窗口边框（含标题栏）居中，避免标题栏落在工作区外。"""
        try:
            scr = self.screen() or QGuiApplication.primaryScreen()
            if scr is None:
                return
            avail = scr.availableGeometry()
            frame = self.frameGeometry()
            fm_w = frame.width() - self.width()
            fm_h = frame.height() - self.height()
            if frame.width() > avail.width() or frame.height() > avail.height():
                nw = min(self.width(), max(640, avail.width() - fm_w))
                nh = min(self.height(), max(480, avail.height() - fm_h))
                self.resize(nw, nh)
                frame = self.frameGeometry()
            dx = avail.center().x() - frame.center().x()
            dy = avail.center().y() - frame.center().y()
            if dx or dy:
                self.move(self.x() + dx, self.y() + dy)
        except Exception as exc:
            note_swallowed('app/ui/main_window.py:297 MainWindow._center_frame', exc)

    def _wire_screen_watch(self) -> None:
        app = QApplication.instance()
        if app is not None:
            try:
                app.screenAdded.connect(self._on_screens_changed)
                app.screenRemoved.connect(self._on_screens_changed)
            except Exception as exc:
                note_swallowed('app/ui/main_window.py:306 MainWindow._wire_screen_watch', exc)
        scr = self.screen() or QGuiApplication.primaryScreen()
        if scr is not None:
            try:
                scr.availableGeometryChanged.connect(self._on_screens_changed)
            except Exception as exc:
                note_swallowed('app/ui/main_window.py:312 MainWindow._wire_screen_watch', exc)

    def _on_screens_changed(self, *_args) -> None:
        if not hasattr(self, "_screen_timer"):
            self._screen_timer = QTimer(self)
            self._screen_timer.setSingleShot(True)
            self._screen_timer.timeout.connect(self._ensure_on_screen)
        self._screen_timer.start(80)

    def _ensure_on_screen(self) -> None:
        """窗口当前屏幕变化/分辨率变化后，保证窗口仍完整可见。"""
        try:
            if self.isMaximized() or self.isFullScreen():
                return
            screens = list(QGuiApplication.screens())
            if not screens:
                return
            avail = self._primary_avail()
            self._apply_min_size(avail)
            g = self.geometry()
            best, best_area = None, 0
            for scr in screens:
                a = scr.availableGeometry()
                inter = a.intersected(g)
                area = max(0, inter.width()) * max(0, inter.height())
                if area > best_area:
                    best, best_area = scr, area
            if best is None or best_area < g.width() * g.height() * 0.4:
                scr = self.screen() or QGuiApplication.primaryScreen()
                avail = scr.availableGeometry() if scr is not None else avail
                self.setGeometry(compute_default_geometry(avail))
                return
            avail = best.availableGeometry()
            frame = self.frameGeometry()
            fm_w = frame.width() - g.width()
            fm_h = frame.height() - g.height()
            w = min(g.width(), max(640, avail.width() - fm_w))
            h = min(g.height(), max(480, avail.height() - fm_h))
            x, y = g.x(), g.y()
            # 以真实边框（含标题栏）为准，保证标题栏与底边都在工作区内
            fx, fy = x, y - fm_h if fm_h else y
            if fx < avail.left():
                x += avail.left() - fx
            elif fx + w + fm_w > avail.right() + 1:
                x -= (fx + w + fm_w) - (avail.right() + 1)
            if fy - 0 < avail.top():
                y += avail.top() - fy
            elif fy + h + fm_h > avail.bottom() + 1:
                y -= (fy + h + fm_h) - (avail.bottom() + 1)
            if (w, h, x, y) != (g.width(), g.height(), g.x(), g.y()):
                self.setGeometry(x, y, w, h)
        except Exception as exc:
            note_swallowed('app/ui/main_window.py:364 MainWindow._ensure_on_screen', exc)

    def _save_geometry(self) -> None:
        try:
            g = self.normalGeometry() if (self.isMaximized() or self.isFullScreen()) else self.geometry()
            self.settings.set("ui_window_geo", f"{g.x()},{g.y()},{g.width()},{g.height()}")
            self.settings.set("ui_window_maximized", bool(self.isMaximized()))
            self.settings.set("ui_geo_version", T.WINDOW_GEO_VERSION)
        except Exception as exc:
            note_swallowed('app/ui/main_window.py:373 MainWindow._save_geometry', exc)

    # ------------------------------------------------------------------
    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self._top_bar())

        body = QWidget()
        body.setObjectName("BodyHost")
        body_lay = QHBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(0)
        body_lay.addWidget(self._side_bar())

        self.stack = QStackedWidget()
        # 工作区允许收窄；最窄时仍保证 2:3 画框可显示
        self.stack.setMinimumWidth(320)
        # 页面构造只建界面；摄像头枚举、模型清单等重活放在各页 refresh()/showEvent 中
        # 首次可见时执行（refresh_all 只刷新当前可见页，其余标记脏页懒加载）。
        self.page_overview = OverviewPage(self)
        self.page_ai = AiPage(self)
        self.page_scenes = ScenesPage(self)
        self.page_sources = SourcesPage(self)
        self.page_targets = TargetsPage(self)
        self.page_persons = PersonsPage(self)
        self.page_workspace = WorkspacePage(self)
        self.page_camera = CameraPage(self)
        self.page_tasks = TasksPage(self)
        self.page_outputs = OutputsPage(self)
        self.page_settings = SettingsPage(self)
        self.page_ar = ArPage(self)

        for p in (self.page_overview, self.page_ai, self.page_ar, self.page_outputs,
                  self.page_camera, self.page_settings):
            self.stack.addWidget(p)
        body_lay.addWidget(self.stack, 1)

        self.inspector = Inspector()
        self.inspector.setFixedWidth(T.INSPECTOR_W)
        self.inspector.setVisible(False)
        body_lay.addWidget(self.inspector)
        self.body_splitter = body  # 兼容旧引用名（不再是 QSplitter）
        v.addWidget(body, 1)

        self.bottom_dock = self._bottom_dock()
        self.bottom_dock.setVisible(False)
        v.addWidget(self.bottom_dock)
        self.setCentralWidget(root)
        self._apply_nav_compact()
        self._apply_inspector_state()

        self.preview: PreviewArea = self.page_workspace.preview
        self._status_bar()
        self._menus()

    # ------------------------------------------------------------------
    @staticmethod
    def _app_icon_pixmap(size: int) -> QPixmap | None:
        """加载随包的真实产品图标；找不到资源时返回 None（调用方回退到字母块）。"""
        cands = [Path(__file__).resolve().parents[1] / "resources" / "icon.png"]
        if getattr(sys, "frozen", False):
            base = Path(getattr(sys, "_MEIPASS", ""))
            cands.append(base / "app" / "resources" / "icon.png")
            cands.append(base / "resources" / "icon.png")
        for p in cands:
            try:
                if not p.is_file():
                    continue
                pm = QPixmap(str(p))
                if pm.isNull():
                    continue
                return pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
            except Exception:
                continue
        return None

    def _top_bar(self) -> QWidget:
        """顶栏只留品牌、项目状态与主操作；其余入口收进「⋯」菜单，窄窗口也不拥挤。"""
        bar = QFrame()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(T.TOPBAR_H)
        h = QHBoxLayout(bar)
        h.setContentsMargins(T.SPACE_M, 0, T.SPACE_M, 0)
        h.setSpacing(T.SPACE_S)

        # v6.2.4：顶栏用真实产品图标（透明底圆角 PNG），不再用「夜」字色块；
        # 找不到资源时回退到渐变字母块，保证离线/裁剪版也能正常显示。
        mark = QLabel()
        mark.setFixedSize(26, 26)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_pm = self._app_icon_pixmap(26)
        if icon_pm is not None:
            mark.setPixmap(icon_pm)
        else:
            mark.setText("夜")
            mark.setStyleSheet(
                f"background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {theme.ACCENT},"
                f"stop:1 {theme.ACCENT_2});border-radius:7px;color:#0B1020;"
                "font-size:14px;font-weight:700;")
        h.addWidget(mark)

        brand = QVBoxLayout()
        brand.setSpacing(0)
        b1 = QLabel(APP_NAME)
        b1.setObjectName("Brand")
        b1.setStyleSheet("font-size:17px;font-weight:700;")
        # 副标题为离线本地工作台；宣传语与开发者署名取自统一品牌资料。
        b2 = QLabel(APP_SUBTITLE)
        b2.setObjectName("BrandSub")
        b2.setStyleSheet("font-size:12px;color:#7C8AA0;")
        b3 = QLabel(branding.SLOGAN)
        b3.setObjectName("BrandSlogan")
        b3.setStyleSheet("font-size:11px;color:#C084FC;letter-spacing:1px;")
        contact = QLabel(
            f"开发者：{branding.DEVELOPER}　·　"
            f"<a href=\"{branding.TELEGRAM_URL}\" style=\"color:#7C99FF\">"
            f"{branding.TELEGRAM_LABEL}</a>")
        contact.setOpenExternalLinks(True)
        contact.setObjectName("BrandContact")
        contact.setStyleSheet("font-size:11px;color:#7C8AA0;")
        brand.addWidget(b1)
        brand.addWidget(b2)
        brand.addWidget(b3)
        brand.addWidget(contact)
        h.addLayout(brand)
        h.addSpacing(T.SPACE_S)

        self.project_pill = Pill("未打开项目", "muted")
        self.project_pill.setToolTip("当前项目")
        h.addWidget(self.project_pill)
        self.save_pill = Pill("已保存", "ok")
        self.save_pill.setToolTip("项目改动是否已保存（自动保存已开启时通常为“已保存”）")
        h.addWidget(self.save_pill)
        h.addStretch(1)

        # 唯一主操作：保存
        self.btn_save = QPushButton("保存")
        self.btn_save.setObjectName("Primary")
        self.btn_save.setToolTip("保存当前项目（Ctrl+S）")
        self.btn_save.setFixedHeight(32)
        self.btn_save.setMinimumWidth(72)
        h.addWidget(self.btn_save)

        # 其余入口进「⋯」菜单（快捷键仍由窗口级 QAction 提供）
        self.btn_more = QToolButton()
        self.btn_more.setObjectName("IconBtn")
        self.btn_more.setText("⋯")
        self.btn_more.setFixedHeight(30)
        self.btn_more.setMinimumWidth(40)
        self.btn_more.setToolTip("更多操作：新建项目 / 打开项目 / 功能说明书 / 设置")
        self.btn_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        self.act_new = QAction("新建项目    Ctrl+N", self)
        self.act_open = QAction("打开项目    Ctrl+O", self)
        self.act_help = QAction("功能说明书", self)
        self.act_settings = QAction("设置", self)
        self.act_inspector = QAction("高级参数", self)
        for a in (self.act_new, self.act_open, None, self.act_help,
                  self.act_inspector, self.act_settings):
            if a is None:
                menu.addSeparator()
            else:
                menu.addAction(a)
        self.btn_more.setMenu(menu)
        h.addWidget(self.btn_more)
        return bar

    def _side_bar(self) -> QWidget:
        side = QFrame()
        side.setObjectName("SideBar")
        width = T.SIDEBAR_COMPACT_W if self._nav_compact else T.SIDEBAR_W
        side.setFixedWidth(width)
        self.side_bar = side
        v = QVBoxLayout(side)
        v.setContentsMargins(0, T.SPACE_S, 0, T.SPACE_S)
        v.setSpacing(T.SPACE_XS)

        nav = QListWidget()
        nav.setObjectName("NavList")
        nav.setFrameShape(QFrame.Shape.NoFrame)
        nav.setSpacing(2)
        nav.setIconSize(QSize(16, 16))
        self._nav_icons: dict[str, QIcon] = {}
        for i, (key, text) in enumerate(NAV, start=1):
            ico = theme.nav_icon(key, 16)
            self._nav_icons[key] = ico
            if not ico.isNull():
                it = QListWidgetItem(ico, "" if self._nav_compact else text)
            else:
                it = QListWidgetItem(T.nav_text(i, key, text, self._nav_compact))
            it.setData(Qt.ItemDataRole.UserRole, key)
            it.setSizeHint(QSize(0, T.NAV_ITEM_H))
            if self._nav_compact:
                it.setToolTip(text)
            nav.addItem(it)
        nav.setCurrentRow(0)
        nav.currentRowChanged.connect(self._on_nav)
        self.nav = nav
        v.addWidget(nav, 1)

        foot = QWidget()
        fl = QVBoxLayout(foot)
        fl.setContentsMargins(T.SPACE_M, 0, T.SPACE_S, 0)
        fl.setSpacing(T.SPACE_XS)
        self.side_project = ElidedLabel("未打开项目", "Muted2")
        fl.addWidget(self.side_project)
        self.side_storage = label("", "Hint", wrap=False)
        self.side_storage.hide()
        fl.addWidget(self.side_storage)
        self.btn_nav_toggle = QToolButton()
        self.btn_nav_toggle.setObjectName("NavToggle")
        self.btn_nav_toggle.clicked.connect(self._toggle_nav_compact)
        fl.addWidget(self.btn_nav_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.side_foot = foot
        v.addWidget(foot)
        self._apply_nav_compact()
        return side

    def _toggle_nav_compact(self) -> None:
        self._nav_compact = not self._nav_compact
        self.settings.set("ui_nav_compact", self._nav_compact)
        # 手动选择后不再跟随窗口尺寸自动折叠
        self.settings.set("ui_nav_manual", True)
        self._apply_nav_compact()
        self.status_message("侧边栏已收起为图标" if self._nav_compact else "侧边栏已展开")

    def showEvent(self, event) -> None:  # noqa: N802
        """首次显示后连接屏幕变化监听并应用响应式；几何已在 show() 前完成。"""
        super().showEvent(event)
        if not self._screen_wired:
            self._screen_wired = True
            self._wire_screen_watch()
        if not self._geo_restored:
            self._geo_restored = True
            self._apply_responsive_layout()
            if not self.isMaximized() and "--size" not in sys.argv:
                QTimer.singleShot(0, self._center_frame if self._geo_was_default
                                  else self._ensure_on_screen)

    def _apply_nav_responsive(self) -> None:
        """按窗口宽度即时切换侧栏折叠（便宜操作，决定页面可用宽度）。

        v6.3.2：原先只在 80ms 防抖回调里更新，窗口尺寸剧变时（尤其窄屏 1024）
        工作台会按“侧栏仍展开”的旧宽度算断点，导致本应 272px 的左栏被铺满。
        这里把侧栏折叠改为 resize 时立即应用；密度等较重变化仍走防抖。
        """
        if bool(self.settings.get("ui_nav_manual", False)):
            return
        want_compact = self.width() < T.RESPONSIVE_COMPACT_W
        if want_compact != bool(self._nav_compact):
            self._nav_compact = want_compact
            self.settings.set("ui_nav_compact", want_compact)
            self._apply_nav_compact()

    def _apply_responsive_layout(self) -> None:
        """按实际窗口尺寸做自适应（窗口尺寸变化时调用，带 80ms 防抖）。

        规则：
        - 窗口宽 < 1120：侧栏自动收起为 60px 图标栏（用户手动改过后不再覆盖）；
        - 参数面板：不再随窗口宽度自动展开（只能从「高级参数」手动打开）；
        - 底部 Dock 默认隐藏，按需从状态栏按钮展开；
        - 页面高度驱动三档密度（舒适/紧凑/致密），下发给所有页面。
        """
        self._apply_nav_responsive()
        self._apply_inspector_state()
        self._apply_dock_state()
        density = T.density_for_height(max(1, self.stack.height()))
        if density != self._density:
            self._density = density
            for page in [self.stack.widget(i) for i in range(self.stack.count())]:
                fn = getattr(page, "apply_density", None)
                if callable(fn):
                    try:
                        fn(density)
                    except Exception as exc:
                        note_swallowed('app/ui/main_window.py:695 MainWindow._apply_responsive_layout', exc)

    def resizeEvent(self, event) -> None:  # noqa: N802
        """窗口尺寸变化后防抖重排；只改布局方向/宽度，不重建页面控件。"""
        super().resizeEvent(event)
        # 侧栏折叠立即生效，避免窄屏下工作台按旧可用宽度算错断点
        self._apply_nav_responsive()
        if not hasattr(self, "_responsive_timer"):
            self._responsive_timer = QTimer(self)
            self._responsive_timer.setSingleShot(True)
            self._responsive_timer.timeout.connect(self._apply_responsive_layout)
        self._responsive_timer.start(80)

    def _apply_nav_compact(self) -> None:
        """按折叠状态刷新导航项文字、底部信息与宽度（状态持久化）。"""
        compact = bool(self._nav_compact)
        width = T.SIDEBAR_COMPACT_W if compact else T.SIDEBAR_W
        if hasattr(self, "btn_nav_toggle"):
            self.btn_nav_toggle.setText("»" if compact else "« 收起")
            self.btn_nav_toggle.setToolTip(
                "展开侧边栏" if compact else "收起侧边栏（只保留图标）")
        for name in ("side_project", "side_storage"):
            w = getattr(self, name, None)
            if w is not None:
                w.setVisible(not compact and name != "side_storage")
        for i, (key, text) in enumerate(NAV, start=1):
            item = self.nav.item(i - 1)
            if item is None:
                continue
            ico = getattr(self, "_nav_icons", {}).get(key)
            if ico is not None and not ico.isNull():
                item.setIcon(ico)
                item.setText("" if compact else text)
            else:
                item.setText(T.nav_text(i, key, text, compact))
            item.setToolTip(text if compact else "")
        self.side_bar.setFixedWidth(width)

    def _bottom_dock(self) -> QWidget:
        """底部抽屉面板：不常驻、不占高度；由状态栏按钮按需展开（状态持久化）。"""
        dock = QFrame()
        dock.setObjectName("BottomDock")
        v = QVBoxLayout(dock)
        v.setContentsMargins(T.SPACE_S, T.SPACE_XS, T.SPACE_S, T.SPACE_XS)
        v.setSpacing(T.SPACE_XS)

        self.bottom_tabs = QTabWidget()
        self.bottom_tabs.setDocumentMode(True)

        tl_host = QWidget()
        tv = QVBoxLayout(tl_host)
        tv.setContentsMargins(T.SPACE_XS, T.SPACE_XS, T.SPACE_XS, T.SPACE_XS)
        tv.setSpacing(T.SPACE_S - 2)
        self.chips_row = QHBoxLayout()
        self.chips_row.setSpacing(T.SPACE_S - 2)
        self.chips_row.setContentsMargins(2, 0, 2, 0)
        tv.addLayout(self.chips_row)
        self.timeline = TimelineWidget()
        tv.addWidget(self.timeline, 1)
        self.bottom_tabs.addTab(tl_host, "场景时间线")

        job_host = QWidget()
        jv = QVBoxLayout(job_host)
        jv.setContentsMargins(T.SPACE_XS, T.SPACE_XS, T.SPACE_XS, T.SPACE_XS)
        jv.setSpacing(T.SPACE_S - 2)
        self.mini_jobs = QTableWidget(0, 4)
        self.mini_jobs.setHorizontalHeaderLabels(["任务", "状态", "进度", "信息"])
        self.mini_jobs.verticalHeader().setVisible(False)
        self.mini_jobs.horizontalHeader().setStretchLastSection(True)
        self.mini_jobs.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        jv.addWidget(self.mini_jobs)
        self.bottom_tabs.addTab(job_host, "任务队列")
        v.addWidget(self.bottom_tabs, 1)
        self.bottom_dock = dock
        self._apply_dock_state()
        return dock

    def _toggle_dock(self) -> None:
        self._dock_expanded = not self._dock_expanded
        self.settings.set("ui_dock_expanded", self._dock_expanded)
        self.settings.set("ui_dock_manual", True)
        self._apply_dock_state()

    def _toggle_dock_tab(self, index: int) -> None:
        """状态栏按钮：打开指定 tab；已展开且是同一 tab 时收起。"""
        if self._dock_expanded and self.bottom_tabs.currentIndex() == index:
            self._dock_expanded = False
        else:
            self._dock_expanded = True
            self.bottom_tabs.setCurrentIndex(index)
        self.settings.set("ui_dock_expanded", self._dock_expanded)
        self.settings.set("ui_dock_manual", True)
        self._apply_dock_state()

    def _toggle_inspector(self) -> None:
        self._inspector_hidden = not self._inspector_hidden
        self._inspector_manual = True
        self.settings.set("ui_inspector_hidden", self._inspector_hidden)
        self.settings.set("ui_inspector_manual", True)
        self._apply_inspector_state()
        self.status_message("已收起右侧参数面板" if self._inspector_hidden
                            else "已显示右侧参数面板")

    def _apply_inspector_state(self) -> None:
        """参数面板只在 AI 工作台且用户手动打开时显示（不再随宽度自动展开）。"""
        try:
            key = NAV[self.stack.currentIndex()][0]
        except Exception:
            key = ""
        on_ai = (key == "ai")
        show = on_ai and not self._inspector_hidden
        if hasattr(self, "inspector"):
            self.inspector.setVisible(show)
        if hasattr(self, "btn_inspector_toggle"):
            self.btn_inspector_toggle.setChecked(not self._inspector_hidden)
            self.btn_inspector_toggle.setEnabled(on_ai)

    def _apply_dock_state(self) -> None:
        """底部抽屉：未展开时完全隐藏（不占高度）；展开时固定 200~260px。"""
        expanded = bool(self._dock_expanded)
        if hasattr(self, "bottom_tabs"):
            self.bottom_tabs.setVisible(expanded)
        if hasattr(self, "bottom_dock"):
            if expanded:
                self.bottom_dock.setMinimumHeight(T.DOCK_MIN_H)
                self.bottom_dock.setMaximumHeight(T.DOCK_MAX_H)
                self.bottom_dock.show()
            else:
                self.bottom_dock.setMinimumHeight(0)
                self.bottom_dock.setMaximumHeight(0)
                self.bottom_dock.hide()

    def _status_bar(self) -> None:
        """状态栏承载运行态信息：健康 / 引擎 / 显卡 / 版本（顶栏只留项目状态与主操作）。"""
        sb = self.statusBar()
        sb.setSizeGripEnabled(True)
        self.status_left = QLabel("就绪")
        self.status_left.setObjectName("StatusText")
        self.status_left.setStyleSheet("padding-left:10px;")
        sb.addWidget(self.status_left, 1)

        # v6.2.1：实时质量预览关键指标固定显示在状态栏右侧（超长自动省略）
        self.live_preview_label = ElidedLabel("", "StatusText")
        self.live_preview_label.setMaximumWidth(420)
        self.live_preview_label.setToolTip(
            "实时质量预览：检测/跟踪/质量/身份/遮挡/姿态/模型/FPS/延迟")
        sb.addPermanentWidget(self.live_preview_label)

        self.health_pill = Pill("健康检查中", "muted")
        self.health_pill.setToolTip("持续检查 CPU、内存、显存、模型、队列、缓存与输出")
        sb.addPermanentWidget(self.health_pill)

        self.engine_pill = Pill("引擎检测中", "warn")
        sb.addPermanentWidget(self.engine_pill)

        self.gpu_pill = Pill("设备检测中", "muted")
        self.gpu_pill.setToolTip(gpu.summary(gpu.snapshot()))
        sb.addPermanentWidget(self.gpu_pill)

        self.status_engine = QLabel("")
        self.status_engine.setObjectName("StatusText")
        self.status_engine.setStyleSheet("padding-left:8px;padding-right:8px;")
        sb.addPermanentWidget(self.status_engine)

        self.status_version = QLabel(f"v{APP_VERSION}")
        self.status_version.setObjectName("StatusText")
        self.status_version.setStyleSheet("padding-right:8px;color:#5E6A7C;")
        sb.addPermanentWidget(self.status_version)

        # 底部时间线 / 任务队列：按需展开，不常驻占高
        self.btn_timeline = QToolButton()
        self.btn_timeline.setObjectName("StatusBtn")
        self.btn_timeline.setText("时间线")
        self.btn_timeline.setToolTip("展开/收起场景时间线面板")
        self.btn_timeline.setFixedHeight(20)
        self.btn_timeline.clicked.connect(lambda: self._toggle_dock_tab(0))
        sb.addPermanentWidget(self.btn_timeline)

        self.btn_tasks = QToolButton()
        self.btn_tasks.setObjectName("StatusBtn")
        self.btn_tasks.setText("任务")
        self.btn_tasks.setToolTip("展开/收起任务队列面板")
        self.btn_tasks.setFixedHeight(20)
        self.btn_tasks.clicked.connect(lambda: self._toggle_dock_tab(1))
        sb.addPermanentWidget(self.btn_tasks)

    def _menus(self) -> None:
        m = self.menuBar()
        m.setVisible(False)
        act_new = QAction("新建项目", self)
        act_new.setShortcut(QKeySequence("Ctrl+N"))
        act_new.triggered.connect(self.new_project)
        act_open = QAction("打开项目", self)
        act_open.setShortcut(QKeySequence("Ctrl+O"))
        act_open.triggered.connect(self.open_project)
        act_save = QAction("保存", self)
        act_save.setShortcut(QKeySequence("Ctrl+S"))
        act_save.triggered.connect(self.save_project)
        act_undo = QAction("撤销", self)
        act_undo.setShortcut(QKeySequence("Ctrl+Z"))
        act_undo.triggered.connect(self.undo)
        act_redo = QAction("重做", self)
        act_redo.setShortcut(QKeySequence("Ctrl+Y"))
        act_redo.triggered.connect(self.redo)
        act_import_s = QAction("导入来源", self)
        act_import_s.setShortcut(QKeySequence("Ctrl+I"))
        act_import_s.triggered.connect(self.import_source)
        for a in (act_new, act_open, act_save, act_undo, act_redo, act_import_s):
            self.addAction(a)

    def _wire(self) -> None:
        self.btn_save.clicked.connect(lambda: self.save_project())
        self.act_new.triggered.connect(lambda: self.new_project())
        self.act_open.triggered.connect(lambda: self.open_project())
        self.act_help.triggered.connect(lambda: self.show_help())
        self.act_settings.triggered.connect(lambda: self.navigate("settings"))
        self.act_inspector.triggered.connect(lambda: self._toggle_inspector())
        self.inspector.paramsChanged.connect(self._on_params_changed)
        self.inspector.mappingChanged.connect(self.refresh_all)
        self.inspector.generatePreview.connect(self.generate_preview)
        self.inspector.exportFinal.connect(self.export_final)
        self.inspector.sceneSelected.connect(self.activate_scene)
        self.preview.positionChanged.connect(self._on_position)
        self.preview.snapshotRequested.connect(self.snapshot_preview)
        self.timeline.seekRequested.connect(self._seek_seconds)
        self._update_engine_pills()

    # ------------------------------------------------------------------
    def _update_engine_pills(self) -> None:
        swap_info = self._container.image_service.swap_ready()
        swap_ready = swap_info.get("ready", False)
        self.engine_pill.setToolTip(swap_info.get("reason", ""))
        # 设备信息用非阻塞快照：probe() 会跑 nvidia-smi / powershell，
        # 首次调用在 1~8 秒，放在这里会直接把首屏和切页拖成“假死”。
        info = gpu.snapshot()
        name = str(info.get("gpu_name") or "未知显卡")
        if len(name) > 20:
            name = name[:19] + "…"
        text = name
        if info.get("vram_gb"):
            text += f" · {info['vram_gb']}GB"
        text += f" · {info.get('device', 'CPU')}"
        self.gpu_pill.set_kind("ok" if info.get("ort_ok") else "muted", text)
        self.gpu_pill.setToolTip(gpu.summary(info))
        self.status_engine.setText(
            f"运算 {info.get('device', 'CPU')} · 换脸{'可用' if swap_ready else '未就绪'}")
        # 后台预热完成后补刷一次（最多 3 次），避免状态永远停在“检测中…”
        if not gpu.ready() and getattr(self, "_gpu_recheck", 0) < 3:
            self._gpu_recheck = getattr(self, "_gpu_recheck", 0) + 1
            QTimer.singleShot(1500, self._update_engine_pills)

    def refresh_media_windows(self) -> None:
        """画面规格 / 呈现方式变化后重绘所有画面窗口（含隐藏页面）。"""
        try:
            from .media_view import FrameCanvas
            for w in self.findChildren(FrameCanvas):
                w.updateGeometry()
                w.update()
            # 画面规格变化后，舞台的 minimumSizeHint 也可能变化
            self.stack.updateGeometry()
        except Exception as exc:
            note_swallowed('app/ui/main_window.py:961 MainWindow.refresh_media_windows', exc)

    def status_message(self, text: str) -> None:
        self.status_left.setText(text)
        self.statusBar().showMessage(text, 6000)
        self.settings.set("last_status", text)

    def _prewarm_models(self) -> None:
        """后台线程预热模型 Session；不阻塞 UI，完成后在状态栏给出结果。"""
        if self._prewarm_worker is not None and self._prewarm_worker.isRunning():
            return
        self.status_engine.setText("运算 就绪中···")
        worker = _PrewarmWorker(self.engine, self)
        worker.done.connect(self._on_prewarm_done)
        worker.finished.connect(worker.deleteLater)
        self._prewarm_worker = worker
        worker.start()

    def _on_prewarm_done(self, ok: bool, detail: str) -> None:
        self._prewarm_worker = None
        device = gpu.snapshot().get("device", "CPU")
        if ok:
            self.status_engine.setText(f"运算 就绪 · {device}")
            self.status_message("模型会话预热完成，可开始换脸")
            return
        self.status_engine.setText("运算 就绪失败")
        self.status_message(f"模型预热未完成：{detail or '请检查「设置 → 模型管理」'}")

    def _health_tick(self) -> None:
        """启动后台巡检；上一次未完成时跳过本轮，避免线程堆积。"""
        if self._health_worker is not None and self._health_worker.isRunning():
            return
        self._health_worker = _HealthWorker(self.jobs, self.project, self)
        self._health_worker.done.connect(self._on_health_done)
        self._health_worker.start()

    def _on_health_done(self, snap: dict) -> None:
        """后台巡检完成，回到 UI 线程只更新显示。"""
        self._last_health = snap
        try:
            level = snap.get("level")
            self.health_pill.set_kind(
                "danger" if level == "critical" else "warn" if level == "warn" else "ok",
                health.short_text(snap))
            mem = snap.get("memory") or {}
            g = snap.get("gpu") or {}
            lines = [
                f"CPU {snap.get('cpu_percent')}% · {snap.get('cpu_count')} 核",
                f"内存 {mem.get('percent')}% · 可用 {mem.get('available_mb')} MB",
                f"{g.get('name') or 'CPU 模式'} · {'显卡加速' if g.get('available') else 'CPU 运算'}",
                f"磁盘余 {snap.get('disk_free_gb')} GB · 缓存 {snap.get('cache', {}).get('mb', 0)} MB",
                f"队列 运行 {snap.get('queue', {}).get('active', 0)}/1 · "
                f"排队 {snap.get('queue', {}).get('queued', 0)}",
            ]
            for issue in snap.get("issues") or []:
                lines.append(("严重：" if issue["level"] == "critical" else "提示：") + issue["text"])
            self.health_pill.setToolTip("\n".join(lines))
        except Exception as exc:
            self.health_pill.set_kind("warn", "健康检查异常")
            self.health_pill.setToolTip(str(exc))
        # 概览页正在显示时，用新快照刷新自检区
        if self.stack.currentWidget() is self.page_overview:
            QTimer.singleShot(0, self.page_overview.refresh)

    # ------------------------------------------------------------------
    def navigate(self, key: str) -> None:
        """定位到六个主入口之一；旧 key 由 PAGE_ROUTE 兼容。"""
        route = PAGE_ROUTE.get(key, (key, ""))[0]
        keys = [k for k, _ in NAV]
        if route not in keys:
            return
        self.nav.setCurrentRow(keys.index(route))

    def _on_nav(self, row: int) -> None:
        if row < 0:
            return
        index = min(row, self.stack.count() - 1)
        self.stack.setCurrentIndex(index)
        key = NAV[index][0] if index < len(NAV) else ""
        self._apply_inspector_state()
        self._apply_dock_state()
        page = self.stack.widget(index)
        reset = getattr(page, "reset_scroll", None)
        if callable(reset):
            try:
                reset()
            except Exception as exc:
                note_swallowed('app/ui/main_window.py:1048 MainWindow._on_nav', exc)
        if hasattr(page, "refresh"):
            # 清除该页脏标记；延迟到下一个事件循环：先让页面立即显示，刷新不阻塞导航切换
            self._dirty_pages.discard(page)
            QTimer.singleShot(0, page.refresh)

    # ------------------------------------------------------------------
    def mark_dirty(self) -> None:
        if self.project:
            self.project.dirty = True
        self._update_title()
        if self.scene and self.scene.param("output", "autosave", True):
            if not hasattr(self, "_autosave_timer"):
                self._autosave_timer = QTimer(self)
                self._autosave_timer.setSingleShot(True)
                self._autosave_timer.timeout.connect(lambda: self.save_project(silent=True))
            self._autosave_timer.start(2500)

    def _update_title(self) -> None:
        name = self.project.name if self.project else "未打开项目"
        state = "● 未保存" if (self.project and self.project.dirty) else "已保存"
        self.setWindowTitle(f"{APP_NAME} — {name}")
        if self.project:
            self.project_pill.set_kind("info", name)
            self.save_pill.set_kind("warn" if self.project.dirty else "ok", state)
            self.side_project.setText(name)
        else:
            self.project_pill.set_kind("muted", "未打开项目")
            self.save_pill.set_kind("muted", "—")
            self.side_project.setText("未打开项目")
        storage_line = ""
        try:
            usage = shutil.disk_usage(str(PROJECTS_DIR.parent))
            storage_line = (f"磁盘剩余 {usage.free / 1024 ** 3:.1f} GB · "
                            f"模型目录 Models/ · 缓存 Cache/")
            self.side_storage.setText(storage_line)
        except Exception:
            self.side_storage.setText("")
        tip = (f"{self.project.root}\n{storage_line}" if self.project else storage_line)
        self.side_project.setToolTip(tip)

    # ------------------------------------------------------------------
    def new_project(self) -> None:
        name, ok = QInputDialog.getText(self, "新建项目", "项目名称", text="我的项目 001")
        if not ok or not name.strip():
            return
        try:
            prj = create_project(name.strip(), PROJECTS_DIR)
        except OSError as exc:
            self.status_message(f"项目创建失败：{exc}")
            theme.toast(self, f"项目创建失败：{exc}", "err")
            return
        self.project = prj
        self.scene_id = prj.active_scene
        self.settings.push_recent(str(prj.root / "project.json"))
        self._loaded_target = ""
        self._undo.clear()
        self._redo.clear()
        self.refresh_all()
        self.navigate("workspace")
        self.status_message(f"已创建项目：{prj.root}")
        theme.toast(self, f"已创建项目：{prj.name}", "ok")

    def open_project(self, path: str | Path | None = None, silent: bool = False) -> None:
        if path is None:
            start = str(PROJECTS_DIR)
            p, _ = QFileDialog.getOpenFileName(
                self, "打开项目", start, "项目文件 (project.json);;所有文件 (*.*)")
            if not p:
                return
            path = p
        try:
            prj = load_project(path)
        except Exception as exc:
            if not silent:
                QMessageBox.critical(self, "打开失败", f"项目文件无法解析：\n{exc}")
            return
        self.project = prj
        self.scene_id = prj.active_scene
        self.settings.push_recent(str(prj.root / "project.json"))
        self._loaded_target = ""
        self._undo.clear()
        self._redo.clear()
        self.refresh_all()
        if not silent:
            self.status_message(f"已打开项目：{prj.name}")
            theme.toast(self, f"已打开项目：{prj.name}", "ok")
        self.navigate("overview")

    def save_project(self, silent: bool = False) -> None:
        if not self.project:
            if not silent:
                self.status_message("没有可保存的项目")
                theme.toast(self, "没有可保存的项目", "warn")
            return
        backup_project(self.project, BACKUPS_DIR)
        ok = self.project.save()
        self._update_title()
        if not silent:
            if ok:
                self.status_message("项目已保存")
                theme.toast(self, "项目已保存", "ok")
            else:
                self.status_message("保存失败，请检查磁盘权限")
                theme.toast(self, "保存失败，请检查磁盘权限", "err")
        self.refresh_all()

    # ------------------------------------------------------------------
    def _snapshot(self) -> dict:
        if not self.project:
            return {}
        return {"project": self.project.to_dict(),
                "scenes": [json.loads(json.dumps(s.to_dict())) for s in self.project.scenes],
                "active": self.scene_id}

    def _push_snapshot(self) -> None:
        snap = self._snapshot()
        if not snap:
            return
        self._undo.append(snap)
        self._undo = self._undo[-20:]
        self._redo.clear()

    def _restore(self, snap: dict) -> None:
        if not snap or not self.project:
            return
        from ..core.project import Scene
        data = snap["project"]
        self.project.sources = copy.deepcopy(data.get("sources") or [])
        self.project.targets = copy.deepcopy(data.get("targets") or [])
        self.project.scenes = [Scene.from_dict(copy.deepcopy(s)) for s in snap["scenes"]]
        self.project.active_scene = snap.get("active") or self.project.scenes[0].id
        self.scene_id = self.project.active_scene
        self.project.dirty = True
        self._loaded_target = ""
        self.refresh_all()

    def undo(self) -> None:
        if not self._undo:
            self.status_message("没有可撤销的操作")
            return
        self._redo.append(self._snapshot())
        self._restore(self._undo.pop())
        self.status_message("已撤销")

    def redo(self) -> None:
        if not self._redo:
            self.status_message("没有可重做的操作")
            return
        self._undo.append(self._snapshot())
        self._restore(self._redo.pop())
        self.status_message("已重做")

    def _on_params_changed(self) -> None:
        if not self.project:
            return
        if self._snapshot_ready:
            self._snapshot_ready = False
            self.undo_timer.start(1200)
        self.project.dirty = True
        self._update_title()
        if self.scene and self.scene.param("output", "autosave", True):
            self.mark_dirty()
        self.timeline.set_context(self.scene, self.project.target(self.scene.target_id) if self.scene else None,
                                  self.project.source(self.scene.source_id) if self.scene else None,
                                  "")

    # ------------------------------------------------------------------
    def activate_scene(self, scene_id: str) -> None:
        if not self.project:
            return
        if scene_id == self.scene_id:
            return
        self.scene_id = scene_id
        sc = self.scene
        if sc:
            self.project.active_scene = sc.id
        self._loaded_target = ""
        self._snapshot_ready = True
        self.refresh_all()

    def new_scene(self, template_name: str = "空白场景") -> None:
        if not self.project:
            self.status_message("请先新建或打开项目")
            return
        self._push_snapshot()
        sc = self.project.add_scene(f"场景 {len(self.project.scenes) + 1:02d}")
        if template_name == "图片处理模板":
            sc.mode = "image"
            sc.params["video"]["resolution"] = "source"
        elif template_name == "视频处理模板":
            sc.mode = "video"
            sc.params["video"]["resolution"] = "720p"
        elif template_name == "摄像头预览模板":
            sc.mode = "camera"
        self.scene_id = sc.id
        self.mark_dirty()
        self.refresh_all()
        self.status_message(f"已新建 {sc.name}")

    def duplicate_scene(self, scene_id: str) -> None:
        self._push_snapshot()
        dup = self.project.duplicate_scene(scene_id) if self.project else None
        if dup:
            self.scene_id = dup.id
            self.mark_dirty()
            self.refresh_all()
            self.status_message(f"已复制为 {dup.name}")

    def delete_scene(self, scene_id: str) -> None:
        if not self.project or len(self.project.scenes) <= 1:
            self.status_message("至少保留一个场景")
            return
        sc = self.project.scene(scene_id)
        if not sc:
            return
        ans = QMessageBox.question(self, "删除场景",
                                   f"确定删除“{sc.name}”？该场景的配置与输出记录将一并移除（素材文件保留）。",
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._push_snapshot()
        self.project.delete_scene(scene_id)
        self.scene_id = self.project.active_scene
        self._loaded_target = ""
        self.mark_dirty()
        self.refresh_all()

    # ------------------------------------------------------------------
    def import_source(self) -> None:
        if not self.project:
            self.new_project()
            if not self.project:
                return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入来源照片", "", "图片 (*.jpg *.jpeg *.png *.bmp *.webp *.tif);;所有文件 (*.*)")
        if not paths:
            return
        for p in paths:
            info = probe(p)
            if info is None or info.kind != "image":
                self.status_message(f"跳过无法识别的图片：{Path(p).name}")
                continue
            sid = new_id("src")
            dst_dir = self.project.sources_dir / sid
            dst_dir.mkdir(parents=True, exist_ok=True)
            dst = dst_dir / Path(p).name
            try:
                shutil.copy2(p, dst)
            except Exception:
                dst = Path(p)
            thumb = make_thumbnail(dst, self.project.thumbs_dir / f"{sid}.jpg")
            faces = analyze_source(dst, dst_dir, self.detector,
                                   float(self.scene.param("face", "detect_threshold", 0.5)) if self.scene else 0.5)
            # 自动识别后只保留一张「最大且清晰」的脸：界面呈现它的大头照，
            # 换脸身份也锁定同一张脸，避免同照片多人时换错人。
            pick = best_face(faces)
            item = {"id": sid, "name": Path(p).name, "path": str(dst),
                    "thumb": thumb or "", "faces": faces,
                    "headshot": (pick or {}).get("portrait", ""),
                    "face_box": (pick or {}).get("bbox"),
                    "width": info.width,
                    "height": info.height, "created": time.strftime("%Y-%m-%d %H:%M:%S")}
            self.project.sources.append(item)
        if self.project.sources and self.scene and not self.scene.source_id:
            self.scene.source_id = self.project.sources[-1]["id"]
        self.mark_dirty()
        self.refresh_all()
        self.status_message(f"已导入 {len(paths)} 张来源照片")

    def import_target(self) -> None:
        if not self.project:
            self.new_project()
            if not self.project:
                return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入目标素材", "",
            "支持的照片与视频 (*.jpg *.jpeg *.png *.bmp *.webp *.mp4 *.mov *.mkv *.avi *.wmv *.webm *.m4v);;所有文件 (*.*)")
        if not paths:
            return
        added = []
        for p in paths:
            info = probe(p)
            if info is None:
                self.status_message(f"跳过无法识别的素材：{Path(p).name}")
                continue
            tid = new_id("tgt")
            dst_dir = self.project.targets_dir / tid
            dst_dir.mkdir(parents=True, exist_ok=True)
            dst = dst_dir / Path(p).name
            try:
                shutil.copy2(p, dst)
            except Exception:
                dst = Path(p)
            thumb = make_thumbnail(dst, self.project.thumbs_dir / f"{tid}.jpg")
            item = {"id": tid, "name": Path(p).name, "path": str(dst),
                    "thumb": thumb or "", "kind": info.kind, "width": info.width,
                    "height": info.height, "fps": round(info.fps, 3),
                    "frames": info.frames, "duration": round(info.duration, 2),
                    "persons": [], "created": time.strftime("%Y-%m-%d %H:%M:%S")}
            self.project.targets.append(item)
            added.append(tid)
            if self.scene and not self.scene.target_id:
                self.scene.target_id = tid
                self.scene.mode = info.kind
        self.mark_dirty()
        self.refresh_all()
        for tid in added:
            self.analyze_target(tid)
        self.status_message(f"已导入 {len(added)} 个目标素材")

    def reanalyze_source(self, source_id: str) -> None:
        if not self.project or not source_id:
            self.status_message("请先选择来源素材")
            return
        src = self.project.source(source_id)
        if not src:
            return
        d = Path(src["path"]).parent
        src["faces"] = analyze_source(src["path"], d, self.detector,
                                      float(self.scene.param("face", "detect_threshold", 0.5)) if self.scene else 0.5)
        pick = best_face(src["faces"])
        src["headshot"] = (pick or {}).get("portrait", "")
        src["face_box"] = (pick or {}).get("bbox")
        self.mark_dirty()
        self.refresh_all()
        self.status_message(
            f"来源人脸重新识别完成：{len(src['faces'])} 张人脸"
            + ("，已生成大头照" if src.get("headshot") else "，未生成大头照（没有清晰正脸）"))

    def use_source(self, source_id: str) -> None:
        if not self.project or not self.scene:
            return
        self.scene.source_id = source_id
        for pid in self.scene.selected:
            self.scene.mapping[str(pid)] = source_id
        self.scene.touch()
        self.mark_dirty()
        self.refresh_all()

    def use_target(self, target_id: str) -> None:
        if not self.project or not self.scene:
            return
        self.scene.target_id = target_id
        t = self.project.target(target_id)
        if t:
            self.scene.mode = t.get("kind", "video")
        persons = t.get("persons") if t else []
        self.scene.selected = [p["pid"] for p in (persons or [])][:1]
        self.scene.mapping = {str(p): (self.scene.source_id or "") for p in self.scene.selected}
        self.scene.touch()
        self._loaded_target = ""
        self.mark_dirty()
        self.refresh_all()
        if not (t or {}).get("persons"):
            self.analyze_target(target_id)

    def toggle_person(self, pid: int, on: bool) -> None:
        if not self.project or not self.scene:
            return
        sc = self.scene
        if on and pid not in sc.selected:
            sc.selected.append(pid)
            sc.mapping[str(pid)] = sc.source_id
        elif not on and pid in sc.selected:
            sc.selected.remove(pid)
        sc.touch()
        self.mark_dirty()
        self.refresh_all()

    # ------------------------------------------------------------------
    def analyze_target(self, target_id: str) -> None:
        if not self.project:
            return
        if not target_id:
            self.status_message("请先选择目标素材")
            return
        t = self.project.target(target_id)
        if not t:
            return
        dlg = QProgressDialog(f"正在扫描 {t.get('name')} 中的人脸…", "", 0, 100, self)
        dlg.setWindowTitle("人物检测")
        dlg.setCancelButton(None)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(300)
        dlg.show()

        def progress(cur: int, total: int) -> None:
            dlg.setValue(int(cur / max(1, total) * 100))
            QApplication.processEvents()

        try:
            result = analyze_target(
                t["path"], Path(t["path"]).parent,
                self.detector,
                float(self.scene.param("face", "detect_threshold", 0.5)) if self.scene else 0.5,
                12, progress)
            t["persons"] = result["persons"]
            t["analysis"] = {"backend": result["backend"], "samples": result["samples"],
                             "at": time.strftime("%Y-%m-%d %H:%M:%S")}
            if self.scene and self.scene.target_id == target_id and not self.scene.selected and t["persons"]:
                self.scene.selected = [t["persons"][0]["pid"]]
                self.scene.mapping[str(t["persons"][0]["pid"])] = self.scene.source_id
            self.mark_dirty()
            self.status_message(
                f"检测完成：{len(t['persons'])} 个人物 · 抽样 {result['samples']} 帧")
        except Exception as exc:
            QMessageBox.warning(self, "检测失败", str(exc))
        finally:
            dlg.close()
        self._loaded_target = ""
        self.refresh_all()

    # ------------------------------------------------------------------
    def _check_qt_critical(self) -> None:
        """轮询 Qt Critical 消息；有则在事件循环空闲时统一弹窗（不在消息处理器内弹）。"""
        pending, message = qt_critical_pending()
        if pending and message:
            show_error(None, RuntimeError(message), "Qt 运行错误")

    def refresh_all(self) -> None:
        prj = self.project
        self._update_title()
        if prj:
            self.inspector.set_scenes(prj.scenes, self.scene_id)
            self.inspector.set_sources(prj.sources, self.scene.source_id if self.scene else "")
            self.inspector.set_scene(self.scene, prj.persons(self.scene.target_id) if self.scene else [], prj.sources)
            self.inspector.set_target_info(prj.target(self.scene.target_id) if self.scene else None)
            self.inspector.set_engine(self.engine.status, gpu.summary(gpu.snapshot()))
        # 性能优化：仅刷新当前可见的栈内页面；其余页面标记为待刷新，
        # 切换到该页面时再懒加载，避免每次操作把 12 个页面全部刷新造成卡顿。
        current = self.stack.currentWidget()
        stack_pages = [self.stack.widget(i) for i in range(self.stack.count())]
        for p in stack_pages:
            if p is current:
                try:
                    p.refresh()
                except Exception as exc:
                    note_swallowed('app/ui/main_window.py:1481 MainWindow.refresh_all', exc)
            else:
                self._dirty_pages.add(p)
        self._dirty_pages.discard(current)
        self._sync_preview()
        self._refresh_chips()
        self._refresh_jobs_ui()
        self._update_title()
        self.status_engine.setText(
            f"运算 {gpu.snapshot().get('device', 'CPU')} · "
            f"换脸{'可用' if self.engine.status.swap_ready else '未就绪'} · "
            f"检测 {'DNN' if self.detector.backend != 'haar' else '基础模式'}")

    def _sync_preview(self) -> None:
        prj = self.project
        sc = self.scene
        if not (prj and sc):
            self.preview.load_target(None)
            self.timeline.set_context(None, None, None)
            return
        t = prj.target(sc.target_id)
        tid = (t or {}).get("id", "")
        if tid != self._loaded_target:
            self.preview.load_target(t)
            self._loaded_target = tid
        persons = (t or {}).get("persons") or []
        self.preview.set_persons(persons, sc.selected)
        swap_info = self._container.image_service.swap_ready()
        if swap_info.get("ready", False):
            self.preview.set_banner("")
            self.preview.set_tag("")
        else:
            self.preview.set_banner("换脸还没准备好 · 当前显示原始画面")
            self.preview.set_tag("未换脸")
        self.preview.bind_scene_label(f"{sc.name} · {t.get('name', '未选择目标') if t else '未选择目标'}")
        src = prj.source(sc.source_id)
        self.timeline.set_context(sc, t, src, (t or {}).get("thumb", ""))
        latest = next((o for o in reversed(sc.outputs) if o.get("path")), None)
        if latest:
            # 刷新页面预览时不自动切换页签，避免用户正在看其它对比页时被拉走
            self.preview.show_output(latest["path"],
                                     "未换脸" if not swap_info.get("ready", False) else "",
                                     switch_tab=False)

    def _refresh_chips(self) -> None:
        while self.chips_row.count():
            item = self.chips_row.takeAt(0)
            w = item.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        if not self.project:
            return
        for i, sc in enumerate(self.project.scenes):
            b = QPushButton(f"{sc.name}")
            b.setObjectName("Chip")
            b.setFixedHeight(24)
            b.setCheckable(True)
            b.setChecked(sc.id == self.scene_id)
            b.clicked.connect(lambda _c=False, sid=sc.id: self.activate_scene(sid))
            self.chips_row.addWidget(b)
        add = QPushButton("+ 场景")
        add.setObjectName("Chip")
        add.setFixedHeight(24)
        add.clicked.connect(lambda: self.new_scene("空白场景"))
        self.chips_row.addWidget(add)
        self.chips_row.addStretch(1)

    def _on_position(self, frame: int, total: int, seconds: float) -> None:
        self.timeline.set_position(seconds)

    def _seek_seconds(self, seconds: float) -> None:
        self.preview.seek_seconds(seconds)

    # ------------------------------------------------------------------
    def _current_frame(self):
        return self.preview.capture_frame()

    def snapshot_preview(self) -> None:
        if not self.project or not self.scene:
            self.status_message("请先导入素材")
            return
        frame = self._current_frame()
        if frame is None:
            self.status_message("当前没有可截图的画面")
            return
        path = self.project.previews_dir / f"shot_{time.strftime('%Y%m%d_%H%M%S')}.jpg"
        if imwrite_unicode(path, frame, 95):
            self.register_output("preview", str(path), "预览截图", "preview")
            self.status_message(f"已截图：{path.name}")

    def generate_preview(self) -> None:
        prj, sc = self.project, self.scene
        if not (prj and sc):
            self.status_message("请先打开项目与场景")
            return
        if not sc.target_id:
            self.status_message("请先导入目标素材")
            return
        if not sc.source_id:
            self.status_message("请先导入来源照片")
            return
        frame = self._current_frame()
        if frame is None:
            self.status_message("目标素材无法读取画面")
            return
        quality = {"低": 70, "中": 85, "高": 95}.get(str(sc.param("blend", "preview_quality", "中")), 85)
        path = prj.previews_dir / f"preview_{time.strftime('%Y%m%d_%H%M%S')}.jpg"

        note = "预览：换脸还没准备好，画面为原素材"
        if self.engine.status.swap_ready:
            src = prj.source(sc.source_id)
            if not src or not src.get("path"):
                self.status_message("来源照片文件丢失，请重新导入")
                return
            # 预览也是实际换脸任务：不再在 UI 线程直跑，统一入队，保证只有一个任务占模型
            temp_dir = TEMP_DIR / "preview"
            temp_dir.mkdir(parents=True, exist_ok=True)
            input_path = temp_dir / (
                f"preview_input_{time.strftime('%Y%m%d_%H%M%S')}_"
                f"{int(time.time() * 1000) % 1000:03d}.jpg")
            if not imwrite_unicode(input_path, frame, 95):
                self.status_message("预览输入写入失败")
                return
            opts = JobOptions(
                engine_mode=self.engine.status.backend,
                restore=bool(sc.param("blend", "restore", False)),
                swap_all=True,
                color=bool(sc.param("blend", "color_match", True)),
                feather=0.22 if bool(sc.param("blend", "edge_feather", True)) else 0.10,
                quality=quality)
            payload = {"engine": self.engine, "source": src["path"],
                       "source_box": self._source_box(src), "target": str(input_path),
                       "out": str(path), "targets": self._swap_targets(),
                       "_purpose": "preview", "out_dir": str(prj.previews_dir),
                       "base": path.stem}
            try:
                job = self.jobs.submit(f"预览 · {sc.name}", "image", payload, opts, sc.id)
            except RuntimeError as exc:
                self.status_message(str(exc))
                return
            self.statusBar().showMessage("换脸预览已加入统一队列…", 0)
            self.status_message("预览任务已提交，轮到后自动生成并显示")
            return

        if not imwrite_unicode(path, frame, quality):
            self.status_message("预览写入失败")
            return
        self.register_output("image" if sc.mode == "image" else "video", str(path), note, "preview")
        self.preview.show_output(str(path), "")
        self.preview.tabs.setCurrentIndex(2)
        self.status_message(f"已生成预览：{path.name}")

    def _source_box(self, src: dict | None):
        """来源照片锁定的那张脸：优先用导入时记录的大头照范围。"""
        if not src:
            return None
        box = src.get("face_box")
        if box:
            return box
        return (best_face(src.get("faces")) or {}).get("bbox")

    def _swap_targets(self):
        """当前场景勾选的人脸位置；未勾选返回 None（表示画面里全部人脸）。"""
        prj, sc = self.project, self.scene
        if not (prj and sc):
            return None
        persons = prj.persons(sc.target_id) or []
        boxes = [p["bbox"] for p in persons if int(p.get("pid", 0)) in set(sc.selected or [])]
        return boxes or None

    def export_final(self) -> None:
        prj, sc = self.project, self.scene
        if not (prj and sc):
            self.status_message("请先打开项目与场景")
            return
        if not sc.target_id:
            self.status_message("请先导入目标素材")
            return
        target = prj.target(sc.target_id)
        if not target:
            return
        out_dir = prj.outputs_dir / f"version_{len(sc.outputs) + 1:03d}"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        tmpl = str(sc.param("output", "name", "{scene}_{time}") or "{scene}_{time}")
        base = tmpl.replace("{scene}", sc.name).replace("{time}", stamp)
        base = "".join(c for c in base if c not in '\\/:*?"<>|').strip() or f"output_{stamp}"

        opts = JobOptions(
            start=float(sc.param("video", "start", 0) or 0),
            end=float(sc.param("video", "end", 0) or 0),
            resolution={"原始分辨率": "source", "1080p": "1080p", "720p": "720p",
                        "480p": "480p"}.get(str(sc.param("video", "resolution", "source")), "source"),
            fps_mode="custom" if sc.param("video", "fps_mode") == "custom" else "source",
            fps=float(sc.param("video", "fps") or 25),
            keep_audio=bool(sc.param("video", "keep_audio", True)),
            image_format=str(sc.param("image", "format", "jpg")),
            quality=int(sc.param("image", "quality", 95)),
            max_size=int(sc.param("image", "max_size", 0)),
            engine_mode=self.engine.status.backend,
            restore=bool(sc.param("blend", "restore", False)),
            swap_all=bool(sc.param("blend", "swap_all", True)),
            color=bool(sc.param("blend", "color_match", True)),
            feather=0.22 if bool(sc.param("blend", "edge_feather", True)) else 0.10,
            label_note="",
        )
        kind = target.get("kind", "image")
        src = prj.source(sc.source_id)
        payload = {"engine": self.engine,
                   "source": (src or {}).get("path", ""),
                   "source_box": self._source_box(src)}
        if self.engine.status.swap_ready and src:
            payload["targets"] = self._swap_targets()
        elif self.engine.status.swap_ready:
            self.status_message("请先选择来源照片，否则无法换脸")
            return
        else:
            QMessageBox.warning(self, "无法换脸导出", self.engine.status.detail or "换脸引擎未就绪")
            return
        if kind == "image":
            fmt = opts.image_format if opts.image_format in ("jpg", "png", "webp") else "jpg"
            out_path = out_dir / f"{base}.{fmt}"
            payload.update({"target": target["path"], "out": str(out_path)})
            job = self.jobs.submit(f"{sc.name} · 图片导出", "image", payload, opts, sc.id)
        else:
            out_path = out_dir / f"{base}.mp4"
            payload.update({"target": target["path"], "out": str(out_path)})
            job = self.jobs.submit(f"{sc.name} · 视频导出", "video", payload, opts, sc.id)
        job.payload["out_dir"] = str(out_dir)
        job.payload["base"] = base
        self.bottom_tabs.setCurrentIndex(1)
        self.navigate("tasks")
        self.status_message(f"已提交任务：{job.title}")

    def _on_jobs_changed(self) -> None:
        self._refresh_jobs_ui()
        for j in self.jobs.jobs:
            if j.status == "已完成" and not j.payload.get("_registered"):
                out = str(j.output or "").strip()
                result_log.log_stage(j.id, "output_path_received",
                                     output_path=out, status="received")
                if not out or not Path(out).is_file() or Path(out).stat().st_size <= 0:
                    # 任务显示完成但没有真实可读输出文件：不登记、不显示虚假成功
                    reason = "任务已结束，但没有生成可读取的输出文件"
                    result_log.log_stage(j.id, "output_file_verified",
                                         output_path=out, status="failed", error=reason)
                    self.status_message(reason)
                    j.payload["_registered"] = True
                    continue
                if j.payload.get("_purpose") == "preview":
                    try:
                        self.register_output("image", out, j.note or "换脸预览", "preview",
                                             task_id=j.id)
                        self.status_message("换脸预览已生成")
                    except Exception as exc:
                        self.status_message(f"预览登记失败：{exc}")
                        result_log.log_stage(j.id, "preview_updated",
                                             output_path=out, status="failed", error=str(exc))
                else:
                    self._register_job_output(j)
                j.payload["_registered"] = True
        self.page_tasks.refresh()

    def _on_job_log(self, text: str) -> None:
        self.job_logs.append(text)
        self.status_left.setText(text)

    def _register_job_output(self, job) -> None:
        prj, sc = self.project, self.scene
        if not (prj and sc) or job.payload.get("_purpose") == "preview":
            return
        out_dir = Path(job.payload.get("out_dir", Path(job.output).parent))
        note = job.note or ""
        self.register_output(job.kind if job.kind != "image" else "image", job.output, note, "final",
                             folder=out_dir.name, task_id=str(job.id or ""))
        meta = {"scene": sc.name, "job_id": job.id, "output": job.output,
                "params": sc.params, "engine": self.engine.status.backend,
                "engine_reason": self.engine.status.detail, "finished": job.finished}
        write_sidecar(out_dir, job.payload.get("base", "output") + "_params", meta)

    def _refresh_jobs_ui(self) -> None:
        jobs = self.jobs.jobs[-8:]
        self.mini_jobs.setRowCount(0)
        for j in jobs:
            r = self.mini_jobs.rowCount()
            self.mini_jobs.insertRow(r)
            for c, v in enumerate([j.title, j.status, f"{j.progress}%", j.message]):
                self.mini_jobs.setItem(r, c, QTableWidgetItem(str(v)))
        self.mini_jobs.setColumnWidth(0, 260)
        self.mini_jobs.setColumnWidth(1, 90)
        self.mini_jobs.setColumnWidth(2, 70)
        running = self.jobs.running()
        if running:
            j = running[-1]
            self.status_left.setText(f"{j.title} · {j.progress}% · {j.message}")

    # ------------------------------------------------------------------
    def register_output(self, kind: str, path: str, note: str = "",
                        type_: str = "final", folder: str = "",
                        task_id: str = "", report_path: str = "") -> None:
        info = None
        if path:
            output_file = Path(path)
            try:
                if not output_file.is_file() or output_file.stat().st_size <= 0:
                    raise ValueError("输出路径不存在、不是文件或文件为空")
                info = probe(output_file)
            except Exception as exc:
                reason = f"成果未登记：输出文件不可读取（{exc}）"
                if task_id:
                    result_log.log_stage(task_id, "output_file_verified",
                                         output_path=str(output_file), status="failed",
                                         error=reason)
                self.status_message(reason)
                return
            if info is None:
                reason = "成果未登记：输出文件格式无效或无法解码"
                if task_id:
                    result_log.log_stage(task_id, "output_file_verified",
                                         output_path=str(output_file), status="failed",
                                         error=reason)
                self.status_message(reason)
                return
        # 1. 先显示输出（无论是否有项目/场景，只要输出路径有效就显示）
        if path:
            shown = self.preview.show_output(
                str(path), "未换脸" if not self.engine.status.swap_ready and kind != "camera" else "",
                task_id=task_id)
            if not shown:
                self.status_message(
                    "结果显示失败：" + str(self.preview._output_error or "画布无法显示"))
        else:
            # 无输出路径时清空画布
            self.preview.show_output("", "", task_id=task_id)

        # 2. 再登记项目输出历史（仅当项目和场景都存在时才进行）
        # 此步骤失败不应阻止最终照片显示
        prj, sc = self.project, self.scene
        if prj and sc and path:
            try:
                p = Path(path)
                norm_path = str(p.resolve())
                duplicate = any(
                    str(Path(o.get("path") or "").resolve()) == norm_path
                    for o in sc.outputs if o.get("path"))
                if not duplicate:
                    try:
                        rel = str(p.parent.relative_to(prj.outputs_dir))
                    except ValueError:
                        rel = folder or ""
                    sc.outputs.append({
                        "version": f"v{len(sc.outputs) + 1:03d}",
                        "type": type_,
                        "kind": kind,
                        "name": p.name,
                        "path": str(p),
                        "resolution": f"{info.width}×{info.height}",
                        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "note": note,
                        "folder": rel,
                        "task_id": str(task_id or ""),
                        "report": str(report_path or ""),
                    })
                    self.mark_dirty()
            except Exception as exc:
                # 登记失败不影响图片显示，仅记录错误
                note_swallowed("app/ui/main_window.py:register_output register", exc)
        # 3. 登记全局输出记录（始终进行，无论是否有项目/场景）
        #    - 使用规范化绝对路径去重
        #    - 跳过不存在的文件
        #    - 跳过任务队列里尚未完成的输出（由任务完成时再统一登记）
        norm_path = str(Path(path).resolve()) if path else ""
        if norm_path and Path(path).exists():
            already = any(
                str(Path(o.get("path", "") or "").resolve()) == norm_path
                for o in self.all_outputs)
            if not already:
                self.all_outputs.append({
                    "kind": kind,
                    "name": Path(path).name,
                    "path": norm_path,
                    "note": note,
                    "type": type_,
                    "task_id": task_id,
                    "report": str(report_path or ""),
                })
                # 保持列表大小在合理范围（保留最近 500 条，老的自动 pop）
                if len(self.all_outputs) > 500:
                    self.all_outputs = self.all_outputs[-500:]


        # 如果有项目，刷新 UI
        if prj:
            self.refresh_all()

    def preview_output(self, path: str) -> None:
        self.preview.show_output(path, "未换脸" if not self.engine.status.swap_ready else "")
        self.preview.tabs.setCurrentIndex(2)
        self.navigate("workspace")

    def open_task_target(self, job) -> bool:
        """从任务中心定位 AI 工作台项目 / 镜头（v6.3.2）。

        任务关联字段来自 Job（project_path / shot_ids / payload），打开后由
        WorkbenchPanel 读取项目文件并选中镜头；项目不存在时给出明确提示。
        """
        payload = dict(getattr(job, "payload", None) or {})
        path = str(getattr(job, "project_path", "") or payload.get("project") or "")
        shot_ids = list(getattr(job, "shot_ids", None) or payload.get("shot_ids") or [])
        shot_id = str(shot_ids[0]) if shot_ids else ""
        if path and Path(path).is_file():
            self.navigate("ai")
            ok = bool(self.page_ai.open_workbench_project(path, shot_id=shot_id))
            if ok:
                self.status_message(
                    f"已打开任务所属项目：{Path(path).name}"
                    + (f" · 镜头 {shot_id}" if shot_id else ""))
            return ok
        if path:
            self.status_message(f"项目文件不存在：{path}")
        return False

    def open_path(self, path: str) -> None:
        p = Path(path)
        if p.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
        elif p.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))
        else:
            self.status_message(f"路径不存在：{path}")

    def show_help(self) -> None:
        from ..core import help_doc
        if help_doc.open_manual():
            return
        QMessageBox.information(
            self, "功能说明书",
            "功能说明书资源未找到。请确认安装包中的 app/resources/功能说明书.html 完整，"
            "或重新运行安装程序修复。")

    # ------------------------------------------------------------------
    def _stop_bg_workers(self) -> None:
        """关窗前停止定时器并等待窗口/页面级后台 QThread 退出。

        `_HealthWorker`（每 8s 巡检）、`_PrewarmWorker`（启动 6s 后预热）以及 AI / 摄像头页
        的 worker 都是窗口或页面的子对象；关闭时若仍在运行，Qt 随窗口销毁 QThread 会
        qFatal（0xC0000409，stderr：QThread: Destroyed while thread is still running）。
        """
        for name in ("_health_timer", "_prewarm_timer", "_qt_critical_timer"):
            timer = getattr(self, name, None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception as exc:
                    note_swallowed('app/ui/main_window.py:1851 MainWindow._stop_bg_workers', exc)
        workers = []
        for name in ("_health_worker", "_prewarm_worker"):
            w = getattr(self, name, None)
            if w is not None:
                workers.append(w)
                setattr(self, name, None)
        for page_attr, names in (
            ("page_ai", ("_worker", "_preview_worker", "_resume_worker", "_opt")),
            ("page_ar", ("_runner", "_opt_worker", "_analyzer")),
            ("page_camera", ("_loader", "_scan_worker", "_ai_worker")),
            ("page_outputs", ("_cache_worker",)),
            ("page_settings", ("_worker", "_version_worker", "_import_worker")),
        ):
            page = getattr(self, page_attr, None)
            if page is None:
                continue
            for name in names:
                w = getattr(page, name, None)
                if w is not None:
                    workers.append(getattr(w, "inner", w))
        for w in workers:
            try:
                if hasattr(w, "cancel"):
                    w.cancel()
            except Exception as exc:
                note_swallowed('app/ui/main_window.py:1877 MainWindow._stop_bg_workers', exc)
        for w in workers:
            try:
                w.quit()
            except Exception as exc:
                note_swallowed('app/ui/main_window.py:1882 MainWindow._stop_bg_workers', exc)
        for w in workers:
            try:
                if not w.wait(15000):
                    w.setParent(None)
                    _KEEP_ALIVE_THREADS.append(w)
            except Exception as exc:
                note_swallowed('app/ui/main_window.py:1889 MainWindow._stop_bg_workers', exc)

    # ------------------------------------------------------------------
    def _stop_ar_workers(self) -> None:
        """关窗前停止并等待 AR 页的全部后台 worker，避免 QThread 被销毁
        而仍在运行导致 0xC0000409。"""
        try:
            page = getattr(self, "page_ar", None)
        except Exception:
            page = None
        if page is None:
            return
        workers = []
        for attr in ("_runner", "_opt_worker", "_analyzer"):
            w = getattr(page, attr, None)
            if w is not None:
                workers.append((attr, w))
                setattr(page, attr, None)
        if not workers:
            return
        for attr, w in workers:
            try:
                if hasattr(w, "cancel"):
                    w.cancel()
                w.quit()
            except Exception as exc:
                note_swallowed('app/ui/main_window.py:1913 MainWindow._stop_ar_workers', exc)
        for attr, w in workers:
            try:
                if not w.wait(15000):
                    # Keep an uncancellable native inference/thread alive rather
                    # than destroying its QThread while run() is still active.
                    w.setParent(None)
                    _KEEP_ALIVE_THREADS.append(w)
            except Exception as exc:
                note_swallowed('app/ui/main_window.py:1918 MainWindow._stop_ar_workers', exc)

    # ------------------------------------------------------------------
    def closeEvent(self, event) -> None:  # noqa: N802
        # 门禁未通过（取消/关闭）：未进入业务界面，直接退出，不走项目保存与业务清理。
        if not self._authorized:
            event.accept()
            return
        if self.project and self.project.dirty:
            ans = QMessageBox.question(
                self, "退出", "项目有未保存的改动，是否保存后退出？",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel)
            if ans == QMessageBox.StandardButton.Save:
                self.save_project(silent=True)
            elif ans == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
        self._stop_ar_workers()
        self._stop_bg_workers()
        self._save_geometry()
        self.preview.stop()
        self.page_camera.stop()
        try:
            self.jobs.shutdown()
        except Exception as exc:
            note_swallowed('app/ui/main_window.py:1940 MainWindow.closeEvent', exc)
        event.accept()
