"""主窗口：顶部工具栏 / 左侧导航 / 中央工作区 / 右侧参数 / 底部时间线与任务 / 状态栏。"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QProgressDialog, QPushButton, QSizePolicy,
    QSplitter, QStackedWidget, QTabWidget, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout,
    QWidget, QScrollArea, QMenu,
)

from ..core import gpu, health, licensing, branding
from ..core.faces import FaceDetector, analyze_source, analyze_target, best_face
from ..core.jobs import JobOptions, write_sidecar
from ..core.job_scheduler import JobScheduler
from ..core.media import imread_unicode, imwrite_unicode, make_thumbnail, probe
from ..core.paths import (APP_NAME, APP_SUBTITLE, APP_VERSION, BACKUPS_DIR, MODELS_DIR,
                          OUTPUTS_DIR, PROJECTS_DIR, TASK_STATE_FILE, TEMP_DIR, ensure_dirs)
from ..core.project import (Project, backup_project, create_project, load_project, new_id)
from ..core.settings import settings
from ..core.support import qt_critical_pending, show_error
from ..core.swap import EngineStatus, SwapEngine
from . import layout_tokens as T
from . import theme
from .common import Pill, label
from .inspector import Inspector
from .media_view import PreviewArea
from .ai_page import AiPage
from .ar_page import ArPage
from .pages import OverviewPage, PersonsPage, ScenesPage, SourcesPage, TargetsPage
from .pages_extra import (CameraPage, OutputsPage, SettingsPage, TasksPage, WorkspacePage)
from .timeline import TimelineWidget

NAV = [
    ("overview", "项目概览"),
    ("ai", "AI智能合成工作台"),
    ("ar", "AR手动合成"),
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


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        ensure_dirs()
        self.settings = settings
        self.project: Project | None = None
        self.scene_id: str = ""
        self.detector = FaceDetector()
        self.engine = SwapEngine()
        self.jobs = JobScheduler(state_path=TASK_STATE_FILE)
        self.job_logs: list[str] = []
        self._loaded_target: str = ""
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self._snapshot_ready = True
        self._last_health: dict = {}
        self._health_worker: _HealthWorker | None = None
        self._dirty_pages: set = set()  # 待刷新的非可见页面，切换到时再懒加载

        self.setWindowTitle(APP_NAME)
        # 布局状态：侧栏折叠 / 参数面板收起 / 底部 Dock 展开，均写入设置持久化
        self._nav_compact = bool(self.settings.get("ui_nav_compact", False))
        # v5.2.0：参数面板默认收起（只有宽屏且用户手动打开才常驻）；底部 Dock 默认折叠
        self._inspector_hidden = bool(self.settings.get("ui_inspector_hidden", True))
        self._inspector_manual = bool(self.settings.get("ui_inspector_manual", False))
        self._dock_expanded = bool(self.settings.get("ui_dock_expanded", False))
        self.setMinimumSize(T.WINDOW_MIN_W, T.WINDOW_MIN_H)
        self.resize(*self._default_window_size())
        self._build()
        self._wire()

        self.undo_timer = QTimer(self)
        self.undo_timer.setSingleShot(True)
        self.undo_timer.timeout.connect(self._push_snapshot)

        self._health_timer = QTimer(self)
        self._health_timer.setInterval(int(self.settings.get("health_interval_s", 8)) * 1000)
        self._health_timer.timeout.connect(self._health_tick)
        self._health_timer.start()
        QTimer.singleShot(1200, self._health_tick)

        # 启动 6s 后在后台预热模型 Session：把首次任务的冷加载挪到空闲期，
        # 同时用状态栏反馈进度；--shot 自动化截图跳过，避免拖慢出图。
        self._prewarm_worker: _PrewarmWorker | None = None
        headless = os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"
        if "--shot" not in sys.argv and not headless:
            self._prewarm_timer = QTimer(self)
            self._prewarm_timer.setSingleShot(True)
            self._prewarm_timer.timeout.connect(self._prewarm_models)
            self._prewarm_timer.start(6000)
            self.status_engine.setText("运算 就绪中···")

        # 低频轮询 Qt Critical 消息：不在 Qt 消息处理器内部弹窗（会重入事件循环），
        # 统一由主窗口在事件循环空闲时展示，避免嵌套模态框导致卡死。
        self._qt_critical_timer = QTimer(self)
        self._qt_critical_timer.setInterval(1000)
        self._qt_critical_timer.timeout.connect(self._check_qt_critical)
        self._qt_critical_timer.start()

        last = self.settings.get("last_project", "")
        if last and Path(last).exists():
            self.open_project(last, silent=True)
        self.refresh_all()

    # ------------------------------------------------------------------
    @property
    def scene(self):
        return self.project.scene(self.scene_id) if self.project else None

    def root_dir(self) -> Path:
        return PROJECTS_DIR.parent

    # ---------------- 窗口几何（默认尺寸 + 记忆恢复） ----------------
    def _default_window_size(self) -> tuple[int, int]:
        """默认窗口按当前屏幕可用区域计算，避免超出工作区被系统压扁。"""
        w, h = T.WINDOW_DEFAULT_W, T.WINDOW_DEFAULT_H
        scr = QApplication.primaryScreen()
        if scr is not None:
            avail = scr.availableGeometry()
            w = min(w, max(T.WINDOW_MIN_W, avail.width() - T.WINDOW_MARGIN_W))
            h = min(h, max(T.WINDOW_MIN_H, avail.height() - T.WINDOW_MARGIN_H))
        return w, h

    def _restore_geometry(self) -> None:
        """恢复上次窗口位置与大小；越界、过小或损坏的值直接忽略并保持默认。"""
        geo = str(self.settings.get("ui_window_geo", "") or "")
        if geo:
            try:
                x, y, w, h = (int(v) for v in geo.split(","))
            except Exception:
                x = y = w = h = 0
            if w >= T.WINDOW_MIN_W and h >= T.WINDOW_MIN_H:
                scr = QApplication.screenAt(QPoint(x, y)) or QApplication.primaryScreen()
                if scr is not None:
                    avail = scr.availableGeometry()
                    w = min(w, avail.width())
                    h = min(h, avail.height())
                    x = max(avail.left(), min(x, avail.right() - w + 1))
                    y = max(avail.top(), min(y, avail.bottom() - h + 1))
                    self.setGeometry(x, y, w, h)
        sizes = self.settings.get("ui_splitter_sizes") or []
        if isinstance(sizes, list) and len(sizes) == 3:
            try:
                vals = [int(v) for v in sizes]
            except Exception:
                vals = []
            # 隐藏面板会在关闭时记成 0；宽度不合理就纠正，避免侧栏被压扁
            if vals and sum(vals) > 600:
                if self._nav_compact:
                    vals[0] = max(T.SIDEBAR_COMPACT_W, min(vals[0], T.SIDEBAR_W))
                elif vals[0] < T.SIDEBAR_W - 40:
                    vals[0] = T.SIDEBAR_W
                else:
                    vals[0] = min(vals[0], T.SIDEBAR_W)
                if vals[2] and vals[2] < 260:
                    vals[2] = T.INSPECTOR_W
                self.body_splitter.setSizes(vals)
        self._apply_nav_compact()

    def _save_geometry(self) -> None:
        try:
            g = self.geometry()
            self.settings.set("ui_window_geo", f"{g.x()},{g.y()},{g.width()},{g.height()}")
            sizes = list(self.body_splitter.sizes())
            # 面板隐藏时 QSplitter 会给出 0；这种值不写盘，否则下次启动会压扁侧栏
            if len(sizes) == 3 and sum(sizes) > 600 and sizes[0] >= T.SIDEBAR_COMPACT_W:
                self.settings.set("ui_splitter_sizes", sizes)
        except Exception:
            pass

    # ------------------------------------------------------------------
    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self._top_bar())
        v.addWidget(self._activation_bar())

        body = QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        body.addWidget(self._side_bar())

        self.stack = QStackedWidget()
        # 工作区允许收窄：否则右侧参数面板展开时，QSplitter 会把左侧导航压到 70px
        self.stack.setMinimumWidth(420)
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
        body.addWidget(self.stack)

        self.inspector = Inspector()
        body.addWidget(self.inspector)
        self.body_splitter = body
        body.setSizes([T.SIDEBAR_W, 980, T.INSPECTOR_W])
        body.setStretchFactor(1, 1)
        v.addWidget(body, 1)

        self.bottom_dock = self._bottom_dock()
        v.addWidget(self.bottom_dock)
        # 首屏是项目概览：默认收起参数中心与底部时间线，让四块概览完整显示
        self.inspector.setVisible(False)
        self.bottom_dock.setVisible(False)
        self.setCentralWidget(root)
        self._apply_nav_compact()

        self.preview: PreviewArea = self.page_workspace.preview
        self._status_bar()
        self._menus()

    def _top_bar(self) -> QWidget:
        """顶栏只留品牌、项目状态与主操作；其余入口收进「⋯」菜单，窄窗口也不拥挤。"""
        bar = QFrame()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(T.TOPBAR_H)
        h = QHBoxLayout(bar)
        h.setContentsMargins(T.SPACE_L, 0, T.SPACE_M, 0)
        h.setSpacing(T.SPACE_S + 2)

        mark = QLabel("夜")
        mark.setFixedSize(30, 30)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setStyleSheet(
            f"background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {theme.ACCENT},"
            f"stop:1 {theme.ACCENT_2});border-radius:8px;color:#0B1020;"
            "font-size:16px;font-weight:700;")
        h.addWidget(mark)

        brand = QVBoxLayout()
        brand.setSpacing(0)
        b1 = QLabel("夜灵 AI Face Studio")
        b1.setObjectName("Brand")
        # 在品牌名下方显示可点击的 Telegram 联系方式（醒目颜色）
        b2 = QLabel(f'<a href="{branding.TELEGRAM_URL}">{branding.TELEGRAM_LABEL}</a>')
        b2.setObjectName("BrandLink")
        b2.setTextFormat(Qt.TextFormat.RichText)
        b2.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        b2.setOpenExternalLinks(True)
        b2.setToolTip("点击打开开发者 Telegram 联系方式")
        brand.addWidget(b1)
        brand.addWidget(b2)
        h.addLayout(brand)
        h.addSpacing(T.SPACE_M)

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
        self.btn_save.setMinimumWidth(88)
        h.addWidget(self.btn_save)

        # 其余入口进「⋯」菜单（快捷键仍由窗口级 QAction 提供）
        self.btn_more = QToolButton()
        self.btn_more.setObjectName("IconBtn")
        self.btn_more.setText("⋯")
        self.btn_more.setFixedHeight(34)
        self.btn_more.setMinimumWidth(44)
        self.btn_more.setToolTip("更多操作：新建项目 / 打开项目 / 功能说明书 / 设置")
        self.btn_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        self.act_new = QAction("新建项目    Ctrl+N", self)
        self.act_open = QAction("打开项目    Ctrl+O", self)
        self.act_help = QAction("功能说明书", self)
        self.act_settings = QAction("设置", self)
        for a in (self.act_new, self.act_open, None, self.act_help, self.act_settings):
            if a is None:
                menu.addSeparator()
            else:
                menu.addAction(a)
        self.btn_more.setMenu(menu)
        h.addWidget(self.btn_more)
        return bar

    def _activation_bar(self) -> QWidget:
        """未永久激活时，在顶部显示紧凑提醒条（44px，可收起），不挤占工作区。"""
        bar = QFrame()
        bar.setObjectName("LicenseBar")
        bar.setFixedHeight(T.LICENSEBAR_H)
        h = QHBoxLayout(bar)
        h.setContentsMargins(T.SPACE_L, 0, T.SPACE_M, 0)
        h.setSpacing(T.SPACE_S)

        self.license_label = QLabel("本机未永久激活：输入 20 位固定激活码，激活后此提示永久消失。")
        self.license_label.setObjectName("LicenseText")
        h.addWidget(self.license_label, 1)

        self.license_edit = QLineEdit()
        self.license_edit.setObjectName("LicenseEdit")
        self.license_edit.setPlaceholderText("XXXX-XXXX-XXXX-XXXX-XXXX")
        self.license_edit.setMaxLength(29)
        self.license_edit.setFixedWidth(300)
        self.license_edit.setFixedHeight(32)
        self.license_edit.returnPressed.connect(self._activate_from_bar)
        h.addWidget(self.license_edit)

        self.license_btn = QPushButton("永久激活当前电脑")
        self.license_btn.setObjectName("LicenseBtn")
        self.license_btn.setFixedHeight(32)
        self.license_btn.clicked.connect(self._activate_from_bar)
        h.addWidget(self.license_btn)

        # 激活结果就地提示，空时隐藏，不再长期占用宽度
        self.license_status = QLabel("")
        self.license_status.setObjectName("LicenseText")
        self.license_status.setMaximumWidth(220)
        self.license_status.setWordWrap(False)
        self.license_status.hide()
        h.addWidget(self.license_status)

        self.btn_license_hide = QToolButton()
        self.btn_license_hide.setObjectName("LicenseHide")
        self.btn_license_hide.setText("收起")
        self.btn_license_hide.setToolTip("收起激活提示条（可从「设置」或下次启动再次显示）")
        self.btn_license_hide.clicked.connect(self._collapse_license_bar)
        h.addWidget(self.btn_license_hide)

        self.license_bar = bar
        self._license_collapsed = bool(self.settings.get("ui_license_hidden", False))
        self._refresh_license_bar()
        return bar

    def _collapse_license_bar(self) -> None:
        self._license_collapsed = True
        self.settings.set("ui_license_hidden", True)
        self.license_bar.hide()
        self.status_message("已收起激活提示条；需要时可在「设置」页重新显示")

    def _refresh_license_bar(self) -> None:
        ok, _msg = licensing.license_status()
        # 已永久激活，或本次启动已通过安装通行证/启动授权窗口验证：
        # 都不再显示顶部激活条，避免“授权窗口 + 激活条”两个验证界面同时出现。
        if ok or licensing.session_verified():
            self.license_bar.hide()
            return
        # 兜底：开发截图（--shot）等绕过启动门禁的入口若留下一次性通行证，
        # 在首次构造主界面时消费并隐藏激活条。
        if licensing.consume_first_run_pass():
            licensing.mark_session_verified()
            self.license_bar.hide()
            return
        if getattr(self, "_license_collapsed", False):
            self.license_bar.hide()
            return
        self.license_bar.show()
        self.license_status.hide()
        self.license_status.setText("")

    def _activate_from_bar(self) -> None:
        code = self.license_edit.text().strip()
        if not code:
            self.license_status.setText("请先输入固定激活码")
            self.license_status.show()
            self.license_edit.setFocus()
            self.status_message("请先输入固定激活码")
            return
        left = licensing.locked_seconds()
        if left:
            note = f"验证失败次数过多，请等待 {max(1, (left + 59) // 60)} 分钟后再试"
            self.license_status.setText(note)
            self.license_status.show()
            self.status_message(note)
            return
        ok, msg = licensing.activate(code)
        if not ok:
            _locked, note = licensing.record_failure()
            self.license_status.setText(f"{msg}；{note}")
            self.license_status.show()
            self.status_message(f"激活失败：{msg}")
            return
        licensing.clear_failures()
        self.license_status.setText(msg)
        self.status_message("本机已永久激活，授权提示已关闭")
        self.license_edit.clear()
        self._refresh_license_bar()


    def _side_bar(self) -> QWidget:
        side = QFrame()
        side.setObjectName("SideBar")
        side.setMinimumWidth(T.SIDEBAR_COMPACT_W)
        side.setMaximumWidth(T.SIDEBAR_W)
        self.side_bar = side
        v = QVBoxLayout(side)
        v.setContentsMargins(0, T.SPACE_M, 0, T.SPACE_S)
        v.setSpacing(T.SPACE_XS)

        nav = QListWidget()
        nav.setObjectName("NavList")
        nav.setFrameShape(QFrame.Shape.NoFrame)
        nav.setSpacing(2)
        for i, (key, text) in enumerate(NAV, start=1):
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
        fl.setContentsMargins(T.SPACE_M, T.SPACE_S, T.SPACE_M, 0)
        fl.setSpacing(T.SPACE_XS)
        self.side_project = label("未打开项目", "Muted2", wrap=True)
        fl.addWidget(self.side_project)
        self.side_storage = label("", "Hint", wrap=True)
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
        """首次显示后再恢复几何，保证显式设置的尺寸（如 --size）不会被旧值覆盖。"""
        super().showEvent(event)
        if getattr(self, "_geo_restored", False):
            return
        self._geo_restored = True
        self._restore_geometry()
        self._apply_responsive_layout()

    def _apply_responsive_layout(self) -> None:
        """按实际窗口尺寸做自适应（窗口尺寸变化时调用，带 80ms 防抖）。

        规则：
        - 宽 < 1280：侧栏自动收起为 68px 图标栏（用户手动改过后不再覆盖）；
        - 参数面板：手动打开后只在 >= 1100 宽时显示；未手动时仅 >= 1500 自动显示；
        - 底部 Dock 默认折叠，不再按高度自动展开，避免抢走舞台高度。
        """
        if not bool(self.settings.get("ui_nav_manual", False)):
            want_compact = self.width() < T.RESPONSIVE_COMPACT_W
            if want_compact != bool(self._nav_compact):
                self._nav_compact = want_compact
                self.settings.set("ui_nav_compact", want_compact)
                self._apply_nav_compact()
        if not self._inspector_manual:
            want_show = self.width() >= T.INSPECTOR_AUTO_W
            if bool(self._inspector_hidden) == want_show:
                self._inspector_hidden = not want_show
                self.settings.set("ui_inspector_hidden", self._inspector_hidden)
        self._apply_inspector_state()
        self._apply_dock_state()

    def resizeEvent(self, event) -> None:  # noqa: N802
        """窗口尺寸变化后防抖重排；只改布局方向/宽度，不重建页面控件。"""
        super().resizeEvent(event)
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
                w.setVisible(not compact)
        for i, (key, text) in enumerate(NAV, start=1):
            item = self.nav.item(i - 1)
            if item is None:
                continue
            item.setText(T.nav_text(i, key, text, compact))
            item.setToolTip(text if compact else "")
        sizes = self.body_splitter.sizes() if hasattr(self, "body_splitter") else []
        if sizes and len(sizes) == 3:
            sizes[0] = width
            self.body_splitter.setSizes(sizes)
        self.side_bar.setMaximumWidth(width if compact else T.SIDEBAR_W)

    def _bottom_dock(self) -> QWidget:
        """底部面板：默认只留 36px 折叠头，点开才占用高度（状态持久化）。"""
        dock = QFrame()
        dock.setObjectName("BottomDock")
        v = QVBoxLayout(dock)
        v.setContentsMargins(T.SPACE_S, T.SPACE_XS, T.SPACE_S, T.SPACE_XS)
        v.setSpacing(T.SPACE_XS)

        head = QFrame()
        head.setObjectName("DockHead")
        head.setFixedHeight(T.DOCK_HEAD_H - 8)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(T.SPACE_M, 0, T.SPACE_S, 0)
        hl.setSpacing(T.SPACE_S)
        self.btn_dock_toggle = QToolButton()
        self.btn_dock_toggle.setObjectName("NavToggle")
        self.btn_dock_toggle.clicked.connect(self._toggle_dock)
        hl.addWidget(self.btn_dock_toggle)
        self.dock_title = QLabel("场景时间线 / 任务队列")
        self.dock_title.setObjectName("DockTitle")
        hl.addWidget(self.dock_title)
        self.dock_hint = QLabel("")
        self.dock_hint.setObjectName("Hint")
        hl.addWidget(self.dock_hint)
        # 标题栏文字区域也可点：此前只有左侧小箭头绑定了事件，
        # 用户点文字没有任何反应。箭头/按钮自己的点击不会传播到这里。
        for widget in (head, self.dock_title, self.dock_hint):
            widget.setCursor(Qt.CursorShape.PointingHandCursor)
            widget.mousePressEvent = self._on_dock_head_click
        hl.addStretch(1)
        self.btn_inspector_toggle = QToolButton()
        self.btn_inspector_toggle.setObjectName("NavToggle")
        self.btn_inspector_toggle.setCheckable(True)
        self.btn_inspector_toggle.setChecked(not self._inspector_hidden)
        self.btn_inspector_toggle.setText("参数面板")
        self.btn_inspector_toggle.setToolTip("显示 / 收起右侧参数中心（收起后工作区多出约 300px）")
        self.btn_inspector_toggle.clicked.connect(self._toggle_inspector)
        hl.addWidget(self.btn_inspector_toggle)
        v.addWidget(head)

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

    def _on_dock_head_click(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggle_dock()
            event.accept()
            return
        event.ignore()

    def _toggle_dock(self) -> None:
        self._dock_expanded = not self._dock_expanded
        self.settings.set("ui_dock_expanded", self._dock_expanded)
        # 手动选择后不再跟随窗口高度自动展开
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
        """参数面板只在 AI 工作台出现，并且只有宽屏才占宽度。"""
        try:
            key = NAV[self.stack.currentIndex()][0]
        except Exception:
            key = ""
        on_ai = (key == "ai")
        # 窄屏强制收起：1024 宽时 224+320 会把舞台压到无法使用。
        wide_enough = self.width() >= max(1100, T.INSPECTOR_AUTO_W - 400)
        show = on_ai and wide_enough and not self._inspector_hidden
        before = self.body_splitter.sizes() if hasattr(self, "body_splitter") else []
        if hasattr(self, "inspector"):
            self.inspector.setVisible(show)
        # 面板从 0 宽展开时，QSplitter 会按最小宽度重排，可能把侧栏压到 70px；
        # 这里记住展开前的三段宽度，再显式给出「侧栏 + 工作区 + 参数面板」。
        if show and len(before) == 3 and before[2] < 240:
            side = before[0] if before[0] >= T.SIDEBAR_COMPACT_W else T.SIDEBAR_W
            total = sum(before) if sum(before) > 400 else self.body_splitter.width()
            rest = total - side - T.INSPECTOR_W
            if rest >= 360:
                self.body_splitter.setSizes([side, rest, T.INSPECTOR_W])
        if hasattr(self, "btn_inspector_toggle"):
            self.btn_inspector_toggle.setChecked(not self._inspector_hidden)
            self.btn_inspector_toggle.setEnabled(on_ai)

    def _apply_dock_state(self) -> None:
        """折叠时只保留标题条，展开时恢复 220~300px 内容高度。"""
        expanded = bool(self._dock_expanded)
        if hasattr(self, "bottom_tabs"):
            self.bottom_tabs.setVisible(expanded)
        if hasattr(self, "btn_dock_toggle"):
            self.btn_dock_toggle.setText("▾" if expanded else "▸")
            self.btn_dock_toggle.setToolTip(
                "收起底部面板" if expanded else "展开底部面板（场景时间线 / 任务队列）")
        if hasattr(self, "bottom_dock"):
            if expanded:
                self.bottom_dock.setMinimumHeight(T.DOCK_MIN_H)
                self.bottom_dock.setMaximumHeight(T.DOCK_MAX_H)
            else:
                self.bottom_dock.setMinimumHeight(T.DOCK_HEAD_H)
                self.bottom_dock.setMaximumHeight(T.DOCK_HEAD_H)

    def _status_bar(self) -> None:
        """状态栏承载运行态信息：健康 / 引擎 / 显卡 / 版本 / 实时 FPS（顶栏只留项目状态与主操作）。"""
        sb = self.statusBar()
        sb.setSizeGripEnabled(True)
        self.status_left = QLabel("就绪")
        self.status_left.setObjectName("StatusText")
        self.status_left.setStyleSheet("padding-left:10px;")
        sb.addWidget(self.status_left, 1)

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
        self.status_version.setStyleSheet("padding-right:10px;color:#5E6A7C;")
        sb.addPermanentWidget(self.status_version)

        # --- 实时帧率显示（每秒更新一次） ---
        self.fps_label = QLabel("FPS — --")
        self.fps_label.setObjectName("StatusText")
        self.fps_label.setStyleSheet("padding-left:4px;padding-right:4px;color:#88C0D0;")
        sb.addPermanentWidget(self.fps_label)

        # 每秒定时器：从 PerformanceMonitor 读取最近均值并显示 FPS
        self._fps_timer = QTimer(self)
        self._fps_timer.setInterval(1000)  # 1 s
        self._fps_timer.timeout.connect(self._update_fps_display)
        self._fps_timer.start()

    def _update_fps_display(self) -> None:
        """从全局 PerformanceMonitor 读取最近帧均值，按 fps = 1000 / avg_total_ms 计算显示。"""
        try:
            from ..core.performance_monitor import monitor as perf_monitor
            # 最近 100 条样本的 average total_ms；如果没有样本则显示 --
            samples = perf_monitor.snapshot().get("realtime", {}) or {}
            avg_total = samples.get("avg", 0.0)  # 单位 ms
            if avg_total > 0:
                fps = 1000.0 / avg_total
                self.fps_label.setText(f"FPS — {fps:.1f}")
            else:
                self.fps_label.setText("FPS — --")
        except Exception:
            self.fps_label.setText("FPS — --")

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
        self.inspector.paramsChanged.connect(self._on_params_changed)
        self.inspector.mappingChanged.connect(self.refresh_all)
        self.inspector.generatePreview.connect(self.generate_preview)
        self.inspector.exportFinal.connect(self.export_final)
        self.inspector.sceneSelected.connect(self.activate_scene)
        self.jobs.changed.connect(self._on_jobs_changed)
        self.jobs.log.connect(self._on_job_log)
        self.preview.positionChanged.connect(self._on_position)
        self.preview.snapshotRequested.connect(self.snapshot_preview)
        self.timeline.seekRequested.connect(self._seek_seconds)
        self._update_engine_pills()

    # ------------------------------------------------------------------
    def _update_engine_pills(self) -> None:
        st = self.engine.status
        if st.swap_ready:
            self.engine_pill.set_kind("ok", "引擎就绪")
        else:
            self.engine_pill.set_kind("warn", "换脸不可用")
        self.engine_pill.setToolTip(st.detail or st.reason)
        # 设备信息用非阻塞快照：probe() 会跑 nvidia-smi / powershell，
        # 首次调用在 1~8 秒，放在这里会直接把首屏和切页拖成“假死”。
        info = gpu.snapshot()
        text = info.get("gpu_name", "未知显卡")
        if info.get("vram_gb"):
            text += f" · {info['vram_gb']}GB"
        text += f" · {info.get('device', 'CPU')}"
        self.gpu_pill.set_kind("ok" if info.get("ort_ok") else "muted", text)
        self.status_engine.setText(
            f"运算 {info.get('device', 'CPU')} · 换脸{'可用' if st.swap_ready else '未就绪'}")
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
        except Exception:
            pass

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
        # 参数中心与场景时间线只在 AI 工作台常驻；其余页面优先保证完整布局
        self._apply_inspector_state()
        if hasattr(self, "bottom_dock"):
            self.bottom_dock.setVisible(key == "ai")
            self._apply_dock_state()
        page = self.stack.widget(index)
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
            self.side_project.setText(f"{name}\n{self.project.root}")
        else:
            self.project_pill.set_kind("muted", "未打开项目")
            self.save_pill.set_kind("muted", "—")
            self.side_project.setText("未打开项目")
        try:
            usage = shutil.disk_usage(str(PROJECTS_DIR.parent))
            self.side_storage.setText(
                f"磁盘剩余 {usage.free / 1024 ** 3:.1f} GB\n"
                f"模型目录 Models/ · 缓存 Cache/")
        except Exception:
            self.side_storage.setText("")

    # ------------------------------------------------------------------
    def new_project(self) -> None:
        name, ok = QInputDialog.getText(self, "新建项目", "项目名称", text="我的项目 001")
        if not ok or not name.strip():
            return
        prj = create_project(name.strip(), PROJECTS_DIR)
        self.project = prj
        self.scene_id = prj.active_scene
        self.settings.push_recent(str(prj.root / "project.json"))
        self._loaded_target = ""
        self._undo.clear()
        self._redo.clear()
        self.refresh_all()
        self.navigate("workspace")
        self.status_message(f"已创建项目：{prj.root}")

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
        self.navigate("overview")

    def save_project(self, silent: bool = False) -> None:
        if not self.project:
            if not silent:
                self.status_message("没有可保存的项目")
            return
        backup_project(self.project, BACKUPS_DIR)
        ok = self.project.save()
        self._update_title()
        if not silent:
            self.status_message("项目已保存" if ok else "保存失败，请检查磁盘权限")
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
                except Exception:
                    pass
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
        st = self.engine.status
        if st.swap_ready:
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
            self.preview.show_output(latest["path"], "未换脸" if not st.swap_ready else "")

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
            if j.status == "已完成" and j.output and not j.payload.get("_registered"):
                if j.payload.get("_purpose") == "preview":
                    try:
                        self.register_output("image", j.output, j.note or "换脸预览", "preview")
                        self.preview.show_output(str(j.output), "")
                        self.preview.tabs.setCurrentIndex(2)
                        self.status_message("换脸预览已生成")
                    except Exception as exc:
                        self.status_message(f"预览登记失败：{exc}")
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
                             folder=out_dir.name)
        meta = {"scene": sc.name, "job_id": job.id, "output": job.output,
                "params": sc.params, "engine": self.engine.status.backend,
                "engine_reason": self.engine.status.reason, "finished": job.finished}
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
                        type_: str = "final", folder: str = "") -> None:
        prj, sc = self.project, self.scene
        if not (prj and sc) or not path:
            return
        info = probe(path)
        p = Path(path)
        rel = ""
        try:
            rel = str(p.parent.relative_to(prj.outputs_dir))
        except Exception:
            rel = folder or ""
        sc.outputs.append({
            "version": f"v{len(sc.outputs) + 1:03d}",
            "type": type_,
            "kind": kind,
            "name": p.name,
            "path": str(p),
            "resolution": f"{info.width}×{info.height}" if info else "—",
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "note": note,
            "folder": rel,
        })
        self.mark_dirty()
        self.refresh_all()
        self.preview.show_output(str(p), "未换脸" if not self.engine.status.swap_ready and kind != "camera" else "")

    def preview_output(self, path: str) -> None:
        self.preview.show_output(path, "未换脸" if not self.engine.status.swap_ready else "")
        self.preview.tabs.setCurrentIndex(2)
        self.navigate("workspace")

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
                except Exception:
                    pass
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
            except Exception:
                pass
        for w in workers:
            try:
                w.quit()
            except Exception:
                pass
        for w in workers:
            try:
                if not w.wait(15000):
                    w.setParent(None)
                    _KEEP_ALIVE_THREADS.append(w)
            except Exception:
                pass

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
                w.quit()
            except Exception:
                pass
        for attr, w in workers:
            try:
                w.wait(5000)
            except Exception:
                pass

    # ------------------------------------------------------------------
    def closeEvent(self, event) -> None:  # noqa: N802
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
        except Exception:
            pass
        event.accept()
