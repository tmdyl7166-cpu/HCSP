"""工作区 / 摄像头 / 任务 / 输出 / 设置 页面。"""
from __future__ import annotations

import time
import zlib
from pathlib import Path

import cv2
from PySide6.QtCore import QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFontMetrics, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox,
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QListWidget,
    QListWidgetItem, QMessageBox, QLineEdit, QPlainTextEdit, QProgressBar,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QTabWidget,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..ai import llama_cpp_client
from ..core import (ai_presets, cache, gpu, hardware, health, image_ai,
                    model_download, models)
from ..core.faces import FaceDetector
from ..core.media import imread_unicode, imwrite_unicode, probe
from ..core.paths import LOGS_DIR, MODELS_DIR, OUTPUTS_DIR, TEMP_DIR, display_text
from ..core.realtime import FrameStats, LiveSwapper, VirtualCamera
from ..core.settings import settings
from ..core.support import friendly_error
from . import layout_tokens as T
from . import theme
from .common import Card, ElidedLabel, EmptyState, Pill, field_grid, label
from .media_view import FrameCanvas, PreviewArea
from .pages import BasePage, FitPage, clear_layout, page_header, scroll_host


class WorkspacePage(BasePage):
    def build(self) -> None:
        self.v.setContentsMargins(0, 0, 0, 0)
        head = QWidget()
        hh = QHBoxLayout(head)
        hh.setContentsMargins(20, 14, 20, 6)
        hh.setSpacing(8)
        title = QWidget()
        tv = QVBoxLayout(title)
        tv.setSpacing(2)
        tv.addWidget(label("合成工作区", "PageTitle"))
        tv.addWidget(label("导入素材 → 选择人物 → 预览 → 导出，全部本地完成", "PageSub"))
        hh.addWidget(title)
        hh.addStretch(1)

        self.mode_img = QPushButton("照片")
        self.mode_vid = QPushButton("视频")
        for b in (self.mode_img, self.mode_vid):
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setFixedWidth(70)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.group.addButton(self.mode_img, 0)
        self.group.addButton(self.mode_vid, 1)
        self.mode_vid.setChecked(True)
        self.group.idClicked.connect(self._on_mode)
        hh.addWidget(self.mode_img)
        hh.addWidget(self.mode_vid)

        b_imp_s = QPushButton("导入来源")
        b_imp_s.clicked.connect(self.mw.import_source)
        b_imp_t = QPushButton("导入目标")
        b_imp_t.clicked.connect(self.mw.import_target)
        b_prev = QPushButton("生成预览")
        b_prev.setObjectName("Primary")
        b_prev.clicked.connect(self.mw.generate_preview)
        b_exp = QPushButton("正式导出")
        b_exp.clicked.connect(self.mw.export_final)
        for b in (b_imp_s, b_imp_t, b_prev, b_exp):
            hh.addWidget(b)
        self.v.addWidget(head)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 4, 20, 12)
        bl.setSpacing(8)
        self.preview = PreviewArea()
        bl.addWidget(self.preview, 1)
        self.v.addWidget(body, 1)

    def set_preview(self, preview: PreviewArea) -> None:
        pass

    def _on_mode(self, idx: int) -> None:
        sc = self.mw.scene
        prj = self.mw.project
        if not (sc and prj):
            self.mw.status_message("请先打开项目与场景")
            return
        kind = "image" if idx == 0 else "video"
        cur = prj.target(sc.target_id)
        if cur and cur.get("kind") == kind:
            sc.mode = kind
            sc.touch()
            self.mw.mark_dirty()
            self.mw.refresh_all()
            return
        alt = next((t for t in prj.targets if t.get("kind") == kind), None)
        if alt:
            self.mw.use_target(alt["id"])
            self.mw.status_message(f"已切换到{('照片' if kind == 'image' else '视频')}目标：{alt['name']}")
        else:
            self.mw.status_message(f"项目里还没有{('照片' if kind == 'image' else '视频')}目标素材，请先导入")
            self.refresh()

    def refresh(self) -> None:
        sc = self.mw.scene
        if sc:
            self.mode_img.setChecked(sc.mode == "image")
            self.mode_vid.setChecked(sc.mode != "image")


from .camera_page import CameraPage  # noqa: E402,F401
from ..core.error_log import note_swallowed


class TasksPage(BasePage):
    # v6.3.2：统一任务中心补充「项目 / 镜头」「阶段 / 引擎」「重试次数」关联列
    COLUMNS = ["任务", "类型", "优先级", "状态", "进度", "耗时", "排队 / 信息",
               "错误详情", "输出位置", "开始时间", "项目 / 镜头", "阶段 / 引擎", "重试"]
    HISTORY_COLUMNS = ["任务", "类型", "状态", "耗时", "完成时间", "输出位置", "错误 / 说明",
                       "项目 / 镜头"]

    def build(self) -> None:
        self.v.setContentsMargins(0, 0, 0, 0)
        head = QWidget()
        hv = QVBoxLayout(head)
        hv.setContentsMargins(20, 14, 20, 8)
        hv.setSpacing(10)
        row = QHBoxLayout()
        t = QWidget()
        tv = QVBoxLayout(t)
        tv.setSpacing(2)
        tv.addWidget(label("处理任务", "PageTitle"))
        tv.addWidget(label("统一任务队列：优先级 · 暂停/恢复（仅排队中） · 取消 · 重试 · 历史记录", "PageSub"))
        row.addWidget(t)
        row.addStretch(1)
        self.pause_btn = QPushButton("暂停排队")
        self.pause_btn.setToolTip("只暂停排队中的任务；运行中的任务不支持抢占式暂停")
        self.pause_btn.clicked.connect(self._pause)
        self.resume_btn = QPushButton("恢复排队")
        self.resume_btn.clicked.connect(self._resume)
        self.up_btn = QPushButton("提高优先级")
        self.up_btn.clicked.connect(lambda: self._prioritize(+1))
        self.down_btn = QPushButton("降低优先级")
        self.down_btn.clicked.connect(lambda: self._prioritize(-1))
        self.cancel_btn = QPushButton("取消选中")
        self.cancel_btn.clicked.connect(self._cancel)
        self.retry_btn = QPushButton("重试选中")
        self.retry_btn.setToolTip("失败、已取消或上次中断的任务可重新排队；不会重复执行正在运行的任务")
        self.retry_btn.clicked.connect(self._retry)
        self.open_btn = QPushButton("打开输出")
        self.open_btn.clicked.connect(self._open)
        self.locate_btn = QPushButton("定位项目/镜头")
        self.locate_btn.setToolTip("AI 工作台任务：打开所属 AI 项目并选中对应镜头")
        self.locate_btn.clicked.connect(self._locate)
        self.clear_btn = QPushButton("清空已完成")
        self.clear_btn.clicked.connect(self._clear)
        for b in (self.pause_btn, self.resume_btn, self.up_btn, self.down_btn,
                  self.cancel_btn, self.retry_btn, self.open_btn, self.locate_btn,
                  self.clear_btn):
            row.addWidget(b)
        hv.addLayout(row)
        self.v.addWidget(head)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 0, 20, 12)
        bl.setSpacing(10)
        self.tabs = QTabWidget()
        # ---- 当前任务 ----
        current = QWidget()
        cl = QVBoxLayout(current)
        cl.setContentsMargins(0, 8, 0, 0)
        cl.setSpacing(8)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.empty_hint = label("暂无任务：在“合成工作区”点击“生成预览”或“正式导出”后，任务会出现在这里。",
                                "Muted2")
        cl.addWidget(self.empty_hint)
        cl.addWidget(self.table, 1)
        self.table.cellDoubleClicked.connect(lambda *_: self._locate())
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(160)
        self.log.setStyleSheet("background:#0B1017;border:1px solid #1A222B;"
                               "border-radius:8px;color:#8B99AC;font-family:Consolas;")
        cl.addWidget(self.log)
        self.tabs.addTab(current, "当前任务")
        # ---- 历史记录 ----
        history = QWidget()
        hl = QVBoxLayout(history)
        hl.setContentsMargins(0, 8, 0, 0)
        self.history_table = QTableWidget(0, len(self.HISTORY_COLUMNS))
        self.history_table.setHorizontalHeaderLabels(self.HISTORY_COLUMNS)
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.history_table.horizontalHeader().setStretchLastSection(True)
        self.history_empty = label("暂无历史记录：完成、失败或取消的任务会保留在这里。", "Muted2")
        hl.addWidget(self.history_empty)
        hl.addWidget(self.history_table, 1)
        self.history_table.cellDoubleClicked.connect(lambda *_: self._locate())
        self.tabs.addTab(history, "历史记录")
        bl.addWidget(self.tabs, 1)
        self.v.addWidget(body, 1)
        # 运行中的任务每秒刷新一次耗时显示
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start()

    # ------------------------------------------------------------------
    # 选中项辅助
    # ------------------------------------------------------------------
    def _selected_job_id(self, table: QTableWidget | None = None) -> str:
        table = table or self.table
        rows = table.selectionModel().selectedRows()
        if not rows:
            return ""
        item = table.item(rows[0].row(), 0)
        return str(item.data(Qt.ItemDataRole.UserRole) or "") if item else ""

    @staticmethod
    def _fmt_seconds(value: float) -> str:
        try:
            sec = max(0.0, float(value or 0.0))
        except (TypeError, ValueError):
            return "—"
        if sec <= 0:
            return "—"
        if sec < 60:
            return f"{sec:.1f}s"
        return f"{int(sec // 60)}m{int(sec % 60):02d}s"

    # ------------------------------------------------------------------
    # 操作
    # ------------------------------------------------------------------
    def _pause(self) -> None:
        job_id = self._selected_job_id()
        if not job_id:
            return
        jobs = self.mw.jobs
        job = next((j for j in jobs.jobs if j.id == job_id), None)
        if jobs.pause(job_id):
            self.mw.status_message("任务已暂停（仅排队中的任务可暂停），可在任务页点击“恢复排队”")
            self.refresh()
            return
        # 暂停失败：必须明确告知原因，绝不显示虚假的“暂停成功”
        if job is not None and job.status in ("处理中", "重试中"):
            QMessageBox.information(
                self, "无法暂停运行中的任务",
                "当前任务正在运行，运行中的任务不支持抢占式暂停。\n"
                "可以点击“取消选中”中断任务（已完成的视频分段会保留，可续跑），"
                "或等待任务执行结束后再重试。")
        else:
            QMessageBox.information(self, "无需暂停",
                                    "只有排队中的任务可以暂停；已完成、已暂停或已取消的任务无需再次暂停。")

    def _resume(self) -> None:
        job_id = self._selected_job_id()
        if not job_id:
            return
        if not self.mw.jobs.resume(job_id):
            QMessageBox.information(self, "无法恢复",
                                    "只有“已暂停”的任务可以恢复排队。")
            return
        self.mw.status_message("任务已恢复排队，轮到后按优先级执行")
        self.refresh()

    def _prioritize(self, delta: int) -> None:
        job_id = self._selected_job_id()
        if not job_id:
            return
        job = next((j for j in self.mw.jobs.jobs if j.id == job_id), None)
        if job is None:
            return
        new_priority = int(getattr(job, "priority", 0) or 0) + int(delta)
        if self.mw.jobs.prioritize(job_id, new_priority):
            self.mw.status_message(f"任务优先级已调整为 {new_priority}"
                                   + ("（运行中的任务只记录优先级，不改变执行顺序）"
                                      if job.status in ("处理中", "重试中") else ""))
            self.refresh()

    def _cancel(self) -> None:
        job_id = self._selected_job_id()
        if job_id:
            self.mw.jobs.cancel(job_id)
            self.refresh()

    def _open(self) -> None:
        job_id = self._selected_job_id()
        if not job_id:
            return
        job = next((j for j in self.mw.jobs.jobs if j.id == job_id), None)
        if job is not None and job.output:
            self.mw.open_path(job.output)
        elif job is not None:
            self._locate()

    def _job_from_any_table(self):
        job_id = self._selected_job_id()
        if not job_id:
            job_id = self._selected_job_id(self.history_table)
        if not job_id:
            return None
        return next((j for j in self.mw.jobs.jobs if j.id == job_id), None)

    def _locate(self) -> bool:
        """从任务中心定位所属 AI 工作台项目 / 镜头。"""
        job = self._job_from_any_table()
        if job is None:
            return False
        fn = getattr(self.mw, "open_task_target", None)
        if not callable(fn):
            return False
        ok = bool(fn(job))
        if not ok:
            self.mw.status_message(
                "该任务没有关联的 AI 项目文件"
                + (f"（项目 {job.project_id}）" if getattr(job, "project_id", "") else ""))
        return ok

    def _retry(self) -> None:
        job_id = self._selected_job_id() or self._selected_job_id(self.history_table)
        if not job_id:
            return
        if not self.mw.jobs.retry(job_id):
            QMessageBox.information(self, "无需重试",
                                    "只有失败、已取消或上次中断的任务可以重试；"
                                    "正在运行或已完成的任务不会重复执行。")
            return
        self.mw.status_message("任务已重新加入队列，轮到后按提交顺序执行")
        self.refresh()

    def _clear(self) -> None:
        terminal = ("已完成", "失败", "已取消", "已中断")
        self.mw.jobs.jobs = [j for j in self.mw.jobs.jobs if j.status not in terminal]
        self.refresh()

    # ------------------------------------------------------------------
    # 刷新
    # ------------------------------------------------------------------
    def _tick(self) -> None:
        jobs = getattr(self.mw, "jobs", None)
        if jobs is None or not self.isVisible():
            return
        if any(j.status in ("处理中", "重试中") for j in jobs.jobs):
            self.refresh()


    def refresh(self) -> None:
        jobs = list(self.mw.jobs.jobs)
        selected = self._selected_job_id()      # 刷新后保持选中行，便于连续操作
        self.empty_hint.setVisible(not jobs)
        self.table.setRowCount(0)
        for j in jobs:
            r = self.table.rowCount()
            self.table.insertRow(r)
            duration = (self.mw.jobs.job_duration(j.id)
                        if hasattr(self.mw.jobs, "job_duration")
                        else getattr(j, "duration", 0.0))
            shot_ids = list(getattr(j, "shot_ids", None) or [])
            link = (f"{getattr(j, 'project_id', '') or '—'}"
                    + (f" / {','.join(shot_ids[:3])}"
                       + ("…" if len(shot_ids) > 3 else "") if shot_ids else ""))
            stage_engine = (f"{getattr(j, 'stage', '') or '—'} / "
                            f"{getattr(j, 'engine', '') or '—'}")
            vals = [j.title, getattr(j, "kind_label", j.kind),
                    str(int(getattr(j, "priority", 0) or 0)), j.status, f"{j.progress}%",
                    self._fmt_seconds(duration), j.message, j.error or "—",
                    j.output or "—", j.started or "—", link, stage_engine,
                    str(int(getattr(j, "retries", 0) or 0))]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, j.id)
                if c == 8 and j.output:
                    it.setData(Qt.ItemDataRole.UserRole, j.output)
                    it.setToolTip(str(j.output))
                if c == 7 and j.error:
                    it.setToolTip(str(j.error))
                if c == 10 and getattr(j, "project_path", ""):
                    it.setToolTip(str(j.project_path))
                self.table.setItem(r, c, it)
            self.table.setRowHeight(r, 30)
        for i, w in enumerate([200, 70, 60, 80, 60, 70, 220, 220, 200, 90,
                               170, 150, 50]):
            self.table.setColumnWidth(i, w)

        # 历史记录：终态任务（最新在前）
        terminal = ("已完成", "失败", "已取消", "已中断")
        history = [j for j in jobs if j.status in terminal]
        history.sort(key=lambda x: float(getattr(x, "finished_ts", 0.0) or 0.0), reverse=True)
        self.history_empty.setVisible(not history)
        self.history_table.setRowCount(0)
        for j in history:
            r = self.history_table.rowCount()
            self.history_table.insertRow(r)
            note = j.error or j.note or j.message
            shot_ids = list(getattr(j, "shot_ids", None) or [])
            link = (f"{getattr(j, 'project_id', '') or '—'}"
                    + (f" / {','.join(shot_ids[:3])}" if shot_ids else ""))
            vals = [j.title, getattr(j, "kind_label", j.kind), j.status,
                    self._fmt_seconds(getattr(j, "duration", 0.0)),
                    j.finished or "—", j.output or "—", note or "—", link]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, j.id)
                if c == 5 and j.output:
                    it.setToolTip(str(j.output))
                self.history_table.setItem(r, c, it)
            self.history_table.setRowHeight(r, 28)
        for i, w in enumerate([200, 70, 80, 70, 100, 220, 300, 170]):
            self.history_table.setColumnWidth(i, w)
        self.tabs.setTabText(1, f"历史记录（{len(history)}）" if history else "历史记录")

        logs = self.mw.job_logs[-80:]
        self.log.setPlainText("\n".join(logs) if logs else "（暂无任务日志）")
        if selected:
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == selected:
                    self.table.selectRow(row)
                    break


class OutputsPage(FitPage):
    PAGE_TITLE_TEXT = "成果内容"
    PAGE_SUBTITLE_TEXT = "合成结果与历史记录"

    def header_actions(self) -> list:
        return [self._btn("打开输出目录", self._open_dir),
                self._btn("打开选中文件位置", self._open_selected),
                self._btn("从历史移除", self._delete_selected),
                self._btn("清理缓存", self._clean_cache)]

    def build_body(self) -> None:
        info = QWidget()
        h = QHBoxLayout(info)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(12)
        self.summary = ElidedLabel("", "Muted2")
        h.addWidget(self.summary, 1)
        self.path_label = ElidedLabel(
            f"文件所在位置：{Path(OUTPUTS_DIR).resolve()}", "Hint")
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        h.addWidget(self.path_label, 2)
        self.cache_hint = ElidedLabel("缓存占用统计中…", "Muted2")
        h.addWidget(self.cache_hint, 1)
        self.body_lay.addWidget(info)

        # v6.2.5：成果页改成“缩略图 + 明细”双视图。
        # 上半部分是缩略图网格（图片直接读，视频抽一帧做封面），
        # 下半部分保留原有明细表格，两者选中状态联动。
        self.detail_hint = ElidedLabel("未选中成果", "Muted2")
        self.body_lay.addWidget(self.detail_hint)

        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(6)

        self.grid = QListWidget()
        self.grid.setObjectName("OutputGrid")
        self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid.setMovement(QListWidget.Movement.Static)
        self.grid.setIconSize(QSize(96, 128))
        self.grid.setGridSize(QSize(150, 168))
        self.grid.setWordWrap(True)
        self.grid.setSpacing(4)
        self.grid.setUniformItemSizes(False)
        self.grid.setMinimumHeight(150)
        self.grid.currentItemChanged.connect(self._on_grid_selected)
        self.grid.itemDoubleClicked.connect(lambda _i: self._preview())
        split.addWidget(self.grid)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["版本", "类型", "文件", "分辨率", "时间", "备注"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        hdr = self.table.horizontalHeader()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        for col, width in ((0, 64), (1, 60), (3, 100), (4, 148)):
            self.table.setColumnWidth(col, width)
        self.table.setMinimumHeight(80)
        self.table.itemDoubleClicked.connect(lambda _i: self._preview())
        self.table.itemSelectionChanged.connect(self._on_table_selected)
        split.addWidget(self.table)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        self.body_lay.addWidget(split, 1)

    def _btn(self, text: str, cb) -> QPushButton:
        b = QPushButton(text)
        b.clicked.connect(cb)
        return b

    # ---- 缩略图网格与明细表联动 ----
    def _on_grid_selected(self, cur, _prev=None) -> None:
        """选中缩略图 → 同步明细表选中行并更新说明。"""
        if cur is None:
            return
        path = str(cur.data(Qt.ItemDataRole.UserRole) or "")
        rows = self.table.selectionModel().selectedRows()
        row = -1
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 2)
            if it is not None and str(it.data(Qt.ItemDataRole.UserRole) or "") == path:
                row = r
                break
        if row >= 0:
            self.table.blockSignals(True)
            self.table.selectRow(row)
            self.table.blockSignals(False)
        self.detail_hint.setText(str(cur.data(Qt.ItemDataRole.UserRole + 1) or path))

    def _on_table_selected(self) -> None:
        """选中明细行 → 同步缩略图高亮。"""
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        path = str(self.table.item(rows[0].row(), 2).data(Qt.ItemDataRole.UserRole) or "")
        if not path:
            return
        for i in range(self.grid.count()):
            it = self.grid.item(i)
            if str(it.data(Qt.ItemDataRole.UserRole) or "") == path:
                self.grid.blockSignals(True)
                self.grid.setCurrentItem(it)
                self.grid.blockSignals(False)
                break

    def _grid_thumb(self, path: str) -> QIcon:
        """生成缩略图图标：图片直接缩放，视频抽一帧做封面，其余用空白图标。

        视频抽帧耗时，所以按路径缓存到临时目录，避免每次刷新都重新解码。
        """
        p = Path(path)
        if not p.exists():
            return QIcon()
        try:
            suffix = p.suffix.lower()
            if suffix in (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"):
                key = f"{zlib.crc32(str(p).encode('utf-8')) & 0xFFFFFFFF:08x}"
                dst = Path(TEMP_DIR) / "ui_thumbs" / f"{key}.jpg"
                if not dst.exists():
                    from ..core.media import make_thumbnail
                    make_thumbnail(path, dst, at_ratio=0.1, max_w=320)
                if dst.exists():
                    pm = QPixmap(str(dst))
                    if not pm.isNull():
                        return QIcon(pm.scaled(96, 128, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))
                return QIcon()
            pm = QPixmap(str(p))
            if pm.isNull():
                return QIcon()
            return QIcon(pm.scaled(96, 128, Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation))
        except Exception:
            return QIcon()

    def _open_dir(self) -> None:
        prj = self.mw.project
        sc = self.mw.scene
        path = prj.outputs_dir if prj else OUTPUTS_DIR
        if prj and sc and sc.outputs:
            path = Path(prj.outputs_dir) / sc.outputs[-1].get("folder", "")
        self.mw.open_path(str(path))

    def _selected_path(self) -> str:
        rows = self.table.selectionModel().selectedRows()
        if rows:
            it = self.table.item(rows[0].row(), 2)
            if it is not None:
                p = str(it.data(Qt.ItemDataRole.UserRole) or "")
                if p:
                    return p
        cur = self.grid.currentItem()
        if cur is not None:
            return str(cur.data(Qt.ItemDataRole.UserRole) or "")
        return ""

    def _delete_selected(self) -> None:
        """从历史里移除选中记录（不删除硬盘文件）。"""
        path = self._selected_path()
        if not path:
            self.mw.status_message("请先在列表里选中一条成果")
            return
        sc = self.mw.scene
        removed = 0
        if sc and getattr(sc, "outputs", None):
            before = len(sc.outputs)
            sc.outputs = [o for o in sc.outputs if str(o.get("path") or "") != path]
            removed = before - len(sc.outputs)
        if removed:
            try:
                self.mw.mark_dirty()
            except Exception as exc:
                note_swallowed('app/ui/pages_extra.py:616 OutputsPage._delete_selected', exc)
            self.mw.status_message("已从历史中移除该记录（硬盘文件保留，可在输出目录中查看）")
        else:
            self.mw.status_message("该成果来自任务队列，无法从历史移除；请在任务页清理")
        self.refresh()

    def _open_selected(self) -> None:
        path = self._selected_path()
        if not path:
            self.mw.status_message("请先在列表里选中一条成果")
            return
        if not Path(path).is_file():
            self.mw.status_message(f"成果文件不存在，保留历史记录但无法打开：{path}")
            return
        folder = Path(path).parent
        if not folder.exists():
            self.mw.status_message(f"文件所在目录不存在：{folder}")
            return
        self.mw.open_path(str(folder))

    def _clean_cache(self) -> None:
        try:
            res = cache.clean(days=30)
            self.mw.status_message(
                f"缓存清理完成：删除 {res.get('removed_files', 0)} 个文件，"
                f"释放 {res.get('removed_mb', 0)} MB；保留 {res.get('kept_mb', 0)} MB")
        except Exception as exc:
            self.mw.status_message(f"缓存清理失败：{exc}")
        # 清理后强制重扫，避免 TTL 缓存显示旧数字
        self._cache_info = None
        self._cache_at = 0.0
        self.refresh()

    def _preview(self) -> None:
        path = self._selected_path()
        if path:
            if not Path(path).is_file():
                self.mw.status_message(f"成果文件不存在，无法预览：{path}")
                return
            self.mw.preview_output(path)

    def refresh(self) -> None:
        prj = self.mw.project
        sc = self.mw.scene
        self.table.setRowCount(0)
        self.grid.clear()
        self.detail_hint.setText("未选中成果 · 双击缩略图或明细行可预览")

        # --- 合并三个来源：全局成果、项目/场景成果、任务队列成果 ---
        # 1. 当前会话全局成果（跨启动记录由项目场景 outputs 持久化）
        global_rows = list(getattr(self.mw, "all_outputs", []))

        # 2. 项目/场景成果
        proj_rows = list(sc.outputs if sc else [])

        # 3. 任务队列已完成输出
        queue_rows = []
        for j in getattr(self.mw.jobs, "jobs", []):
            if j.status != "已完成" or not j.output:
                continue
            queue_rows.append(j)

        # --- 去重：按规范化绝对路径去重 ---
        seen_paths = set()
        all_rows = []

        def add_row_if_new(row_dict):
            path = str(row_dict.get("path") or "")
            norm = str(Path(path).resolve()) if path else ""
            if norm and norm not in seen_paths:
                seen_paths.add(norm)
                all_rows.append(row_dict)

        # 先添加全局成果
        for o in global_rows:
            add_row_if_new(o)

        # 再添加项目成果（跳过路径已在全局里的）
        for o in proj_rows:
            add_row_if_new(o)

        # 最后添加任务队列成果
        for j in queue_rows:
            info = probe(j.output)
            row = {
                "version": "-", "type": "ai" if j.kind.startswith("ai_") else "final",
                "kind": j.kind, "name": Path(j.output).name, "path": j.output,
                "resolution": f"{info.width}×{info.height}" if info else "—",
                "time": j.finished, "note": j.note or j.message, "folder": ""}
            add_row_if_new(row)

        rows = all_rows
        seen = {str(o.get("path") or "") for o in rows}
        # 原有的任务队列补充逻辑（防止漏网的）
        for j in getattr(self.mw.jobs, "jobs", []):
            if j.status != "已完成" or not j.output or j.output in seen:
                continue
            info = probe(j.output)
            rows.append({
                "version": "-", "type": "ai" if j.kind.startswith("ai_") else "final",
                "kind": j.kind, "name": Path(j.output).name, "path": j.output,
                "resolution": f"{info.width}×{info.height}" if info else "—",
                "time": j.finished, "note": j.note or j.message, "folder": ""})
            seen.add(j.output)
        for o in rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            path = str(o.get("path") or "")
            missing = bool(path and not Path(path).is_file())
            display_name = str(o.get("name") or Path(path).name or "—")
            if missing:
                display_name += "（文件丢失）"
            vals = [o.get("version", "v001"),
                    {"preview": "预览", "final": "正式", "ai": "AI 处理"}.get(
                        o.get("type"), "正式"),
                    display_name,
                    o.get("resolution", "—"), o.get("time", ""), o.get("note", "")]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if c == 2:
                    it.setData(Qt.ItemDataRole.UserRole, o.get("path", ""))
                    if missing:
                        it.setToolTip(f"成果记录仍在，但文件已丢失：{path}")
                self.table.setItem(r, c, it)
            self.table.setRowHeight(r, 28)
            # 缩略图条目：图标 + 名称，UserRole 存路径，UserRole+1 存一行说明
            gi = QListWidgetItem(display_name)
            gi.setData(Qt.ItemDataRole.UserRole, path)
            task_id = str(o.get("task_id") or "")
            report_path = str(o.get("report") or "")
            details = [f"{vals[0]} · {vals[1]} · {vals[3]} · {vals[4]}", vals[5]]
            if task_id:
                details.append(f"任务：{task_id}")
            if report_path:
                details.append(f"报告：{report_path}")
            gi.setData(Qt.ItemDataRole.UserRole + 1, "\n".join(x for x in details if x))
            tooltip = [path, vals[5]] if path else [vals[5]]
            if task_id:
                tooltip.append(f"任务：{task_id}")
            if report_path:
                tooltip.append(f"报告：{report_path}")
            if missing:
                tooltip.append("成果文件丢失，项目历史记录未删除")
            gi.setToolTip("\n".join(x for x in tooltip if x))
            # 只给前 24 条生成封面，避免历史很长时刷新变慢
            if path and self.grid.count() <= 24:
                gi.setIcon(self._grid_thumb(path))
            gi.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            self.grid.addItem(gi)
        for i, w in enumerate([64, 60, 120, 100, 148, 160]):
            self.table.setColumnWidth(i, w)
        total = sum(len(s.outputs) for s in prj.scenes) if prj else 0
        self.summary.setText(
            f"当前场景 {len(rows)} 个版本 · 项目共 {total} 条" if prj else
            f"本机输出 {len(rows)} 个版本 · 尚未打开项目")
        folder = Path(prj.outputs_dir if prj else OUTPUTS_DIR).resolve()
        self.path_label.setText(f"文件所在位置：{folder}")
        self._refresh_cache_hint()

    def _refresh_cache_hint(self) -> None:
        """缓存占用放后台线程扫描（cache.scan() 要遍历目录），结果缓存 15 秒。

        之前直接在 refresh() 里同步扫描：切换到「成果内容」时目录一大就明显停顿。
        """
        now = time.monotonic()
        cached = getattr(self, "_cache_info", None)
        if cached is not None and now - float(getattr(self, "_cache_at", 0.0)) < 15.0:
            self._render_cache_hint(cached)
            return
        if getattr(self, "_cache_worker", None) is not None and self._cache_worker.isRunning():
            return
        self.cache_hint.setText("缓存占用统计中…")
        worker = _CacheScanWorker(self)
        worker.done.connect(self._on_cache_scanned)
        self._cache_worker = worker
        worker.start()

    def _on_cache_scanned(self, info: dict) -> None:
        self._cache_worker = None
        self._cache_info = info or {}
        self._cache_at = time.monotonic()
        self._render_cache_hint(self._cache_info)

    def _render_cache_hint(self, info: dict) -> None:
        try:
            mb = info.get("mb", 0)
            files = info.get("files", 0)
            self.cache_hint.setText(f"缓存占用：{mb} MB · {files} 文件")
            self.cache_hint.setToolTip(
                f"缓存占用：{mb} MB（{files} 个临时文件，清理 30 天前且未被任务引用的文件）")
        except Exception as exc:
            self.cache_hint.setText(f"缓存状态读取失败：{exc}")



class SettingsPage(BasePage):
    """设置页：只讲人话，不暴露代码与参数细节。"""

    def build(self) -> None:
        acts = [self._btn("运行环境自检", self.run_check), self._btn("打开日志文件夹", self.open_logs)]
        # v6.2.5：设置页改成 5 个页签，避免一长条列表找不到入口。
        # 页头固定在上方不随内容滚动；卡片先放进暂存布局，最后再按页签归位。
        head_host = QWidget()
        head_lay = QVBoxLayout(head_host)
        head_lay.setContentsMargins(T.PAGE_MARGIN_L, T.PAGE_MARGIN_T, T.PAGE_MARGIN_R, 0)
        head_lay.setSpacing(0)
        head_lay.addWidget(page_header("设置", "运行环境与模型配置", acts))
        self.v.addWidget(head_host)

        area, host_lay = scroll_host()
        self.area = area
        self.v.addWidget(area, 1)
        stage = QWidget()
        stage_lay = QVBoxLayout(stage)
        stage_lay.setContentsMargins(0, 0, 0, 0)
        stage_lay.setSpacing(T.PAGE_GAP)
        host_lay.addWidget(stage)
        lay = stage_lay

        # 运行状态
        self.status_card = Card("运行状态")
        self.status_body = QVBoxLayout()
        self.status_body.setSpacing(8)
        self.status_card.box.addLayout(self.status_body)
        lay.addWidget(self.status_card)

        # 人脸合成工具 + 模型管理：原来两张卡装的是同一套引擎，这里合并成一张
        self.model_card = Card(
            "人脸合成工具与模型",
            "AI 换脸、AR 手动合成与虚拟摄像头共用同一套模型；模型随安装包内置，"
            "这里只做完整性检查与修复，不需要联网下载")
        ft_row = QHBoxLayout()
        ft_row.setSpacing(T.SPACE_S)
        ft_row.addWidget(label("当前状态", "Muted2"))
        self.face_tool_pill = Pill("检测中", "muted")
        ft_row.addWidget(self.face_tool_pill)
        self.face_tool_hint = label("", "Muted2", wrap=True)
        ft_row.addWidget(self.face_tool_hint, 1)
        self.btn_face_verify = QPushButton("重新检测")
        self.btn_face_verify.clicked.connect(self._reload_engine)
        ft_row.addWidget(self.btn_face_verify)
        self.btn_model_center = QPushButton("模型中心")
        self.btn_model_center.setObjectName("Ghost")
        self.btn_model_center.setToolTip("选择本地或云端 AI 模型，并测试连接")
        self.btn_model_center.clicked.connect(self._open_model_center)
        ft_row.addWidget(self.btn_model_center)
        self.model_card.box.addLayout(ft_row)

        # 模型清单（refresh 时按实际安装情况填充）
        self.model_body = QVBoxLayout()
        self.model_body.setSpacing(6)
        self.model_card.box.addLayout(self.model_body)
        # 清单下面紧跟一句人话提示：缺什么、装了能干什么
        self.model_hint = label("", "Muted2", wrap=True)
        self.model_card.box.addWidget(self.model_hint)

        # 主操作行
        row = QHBoxLayout()
        row.setSpacing(T.SPACE_S)
        self.btn_install = QPushButton("检查随包模型")
        self.btn_install.setObjectName("Primary")
        self.btn_install.setMinimumHeight(32)
        self.btn_install.setToolTip("校验随包换脸模型是否完整；缺失时请重新运行安装程序修复，不需要联网下载")
        self.btn_install.clicked.connect(lambda: self._install("swap"))
        row.addWidget(self.btn_install)
        self.btn_restore = QPushButton("检查人脸修复")
        self.btn_restore.setMinimumHeight(32)
        self.btn_restore.setToolTip("校验随包人脸修复模型是否完整；缺失时请重新运行安装程序修复")
        self.btn_restore.clicked.connect(lambda: self._install("restore"))
        row.addWidget(self.btn_restore)
        row.addStretch(1)
        self.model_card.box.addLayout(row)
        # 兼容旧引用：同一个按钮的两个名字
        self.btn_face_install = self.btn_install

        # 次操作单独一行，窄窗口下不会把 7 个按钮挤成一团
        row2 = QHBoxLayout()
        row2.setSpacing(T.SPACE_S)
        self.btn_repair = QPushButton("修复随包模型")
        self.btn_repair.setObjectName("Ghost")
        self.btn_repair.setToolTip("补齐身份映射矩阵并清理不完整文件；文件本身缺失时仍需重新运行安装程序")
        self.btn_repair.clicked.connect(lambda: self._install("repair"))
        self.btn_checksum = QPushButton("校验模型文件")
        self.btn_checksum.setObjectName("Ghost")
        self.btn_checksum.clicked.connect(self._verify_models)
        self.btn_import = QPushButton("导入模型…")
        self.btn_import.setObjectName("Ghost")
        self.btn_import.setToolTip(
            "导入本地 .onnx 换脸或修复模型：自动识别模型族、计算 SHA256、"
            "登记为版本并校验，校验通过后可直接热更换")
        self.btn_import.clicked.connect(self._import_model)
        self.btn_refresh = QPushButton("刷新状态")
        self.btn_refresh.setObjectName("Ghost")
        self.btn_refresh.clicked.connect(self._reload_engine)
        for b in (self.btn_repair, self.btn_checksum, self.btn_import, self.btn_refresh):
            row2.addWidget(b)
        row2.addStretch(1)
        self.model_card.box.addLayout(row2)
        lay.addWidget(self.model_card)

        # v6.0.0：基础分析 AI（llama.cpp + Qwen3-VL-2B）；Ollama 卡片已移除
        self.llama_card = Card(
            "基础分析 AI（llama.cpp）",
            "基础分析 AI 由 llama.cpp 在本机推理，首次启动自动安装 Qwen3-VL-2B；不需要安装 Ollama")
        analysis_row = QHBoxLayout()
        analysis_row.setSpacing(T.SPACE_S)
        analysis_row.addWidget(label("运行状态", "Muted2"))
        self.analysis_pill = Pill("检测中", "muted")
        analysis_row.addWidget(self.analysis_pill)
        analysis_row.addStretch(1)
        self.llama_card.box.addLayout(analysis_row)
        analysis_btns = QHBoxLayout()
        analysis_btns.setSpacing(T.SPACE_S)
        analysis_btns.addStretch(1)
        self.btn_analysis_install = QPushButton("一键安装基础分析 AI")
        self.btn_analysis_install.setObjectName("Primary")
        self.btn_analysis_install.setToolTip(
            "安装 llama.cpp CPU 运行时 + Qwen3-VL-2B 主模型 + 视觉投影 mmproj，"
            "分别校验 SHA256 并验证文字与图片推理，安装到 Models/llama/")
        self.btn_analysis_install.clicked.connect(self._install_analysis_ai)
        analysis_btns.addWidget(self.btn_analysis_install)
        self.btn_analysis_check = QPushButton("重新检测")
        self.btn_analysis_check.clicked.connect(self._check_analysis_ai)
        analysis_btns.addWidget(self.btn_analysis_check)
        self.llama_card.box.addLayout(analysis_btns)
        self.analysis_hint = label("", "Muted2", wrap=True)
        self.llama_card.box.addWidget(self.analysis_hint)
        lay.addWidget(self.llama_card)

        # v6.0.0：作图 AI 配置（YL1/YL2/YL3 API 密钥管理 + 本地 YL 模型 1/2/3 下载入口）
        self.image_ai_card = Card(
            "作图 AI 配置",
            "API 接口类型：填写密钥并激活；本地部署类型：查看配置提示并一键下载模型")
        self.image_ai_body = QVBoxLayout()
        self.image_ai_body.setSpacing(6)
        self.image_ai_card.box.addLayout(self.image_ai_body)
        lay.addWidget(self.image_ai_card)

        # 模型版本热更换
        self.version_card = Card(
            "模型版本", "不重启程序即可切换；新版加载失败会保持/回滚到上一可用版本，并写入事件日志")
        self.version_grid = QGridLayout()
        self.version_grid.setHorizontalSpacing(10)
        self.version_grid.setVerticalSpacing(6)
        self.version_card.box.addLayout(self.version_grid)
        self.version_status = label("", "Muted2", wrap=True)
        self.version_card.box.addWidget(self.version_status)
        rowv = QHBoxLayout()
        rowv.setSpacing(8)
        self.btn_version_log = QPushButton("查看版本事件")
        self.btn_version_log.clicked.connect(self._open_version_log)
        self.btn_version_refresh = QPushButton("刷新版本清单")
        self.btn_version_refresh.clicked.connect(self.refresh)
        rowv.addWidget(self.btn_version_log)
        rowv.addWidget(self.btn_version_refresh)
        rowv.addStretch(1)
        self.version_card.box.addLayout(rowv)
        lay.addWidget(self.version_card)
        self._version_worker = None
        self.version_combos: dict[str, QComboBox] = {}
        self.version_buttons: dict[str, QPushButton] = {}

        # 设备与能力
        self.device_card = Card("电脑能力")
        self.device_body = QVBoxLayout()
        self.device_body.setSpacing(8)
        self.device_card.box.addLayout(self.device_body)
        rowd = QHBoxLayout()
        rowd.setSpacing(8)
        rowd.addWidget(label("调度策略", "Muted2"))
        self.pill_serial = Pill("严格单任务串行", "ok")
        self.pill_serial.setToolTip("同一时间只允许一个实际处理任务；其余按提交顺序排队")
        rowd.addWidget(self.pill_serial)
        rowd.addSpacing(14)
        rowd.addWidget(label("显存预留", "Muted2"))
        self.spin_vram_reserve = QSpinBox()
        self.spin_vram_reserve.setRange(0, 4096)
        self.spin_vram_reserve.setSingleStep(128)
        self.spin_vram_reserve.setSuffix(" MB")
        self.spin_vram_reserve.setFixedWidth(110)
        self.spin_vram_reserve.setToolTip("为驱动/桌面保留的显存，低于该值不再启动新任务")
        rowd.addWidget(self.spin_vram_reserve)
        rowd.addStretch(1)
        self.device_card.box.addLayout(rowd)
        self.spin_vram_reserve.valueChanged.connect(self._save_scheduler)
        rowa = QHBoxLayout()
        rowa.addStretch(1)
        self.btn_ai_plan = QPushButton("调整 AI 方案")
        self.btn_ai_plan.setObjectName("Ghost")
        self.btn_ai_plan.setToolTip("按这台电脑的配置选择本机模型或云端接口")
        self.btn_ai_plan.clicked.connect(self._open_model_center)
        rowa.addWidget(self.btn_ai_plan)
        self.device_card.box.addLayout(rowa)
        lay.addWidget(self.device_card)

        # 性能与运行（M1）：所有优化都能在这里逐项关闭并回退
        self.perf_card = Card(
            "性能与运行",
            "默认开启自适应跟踪、时域融合、遮挡门禁和性能监控；取消勾选即回到旧实现。"
            "修改推理参数会在下一次任务或下一帧重建 ONNX 会话，实时画面会短暂停顿。")
        gridp = QGridLayout()
        gridp.setHorizontalSpacing(12)
        gridp.setVerticalSpacing(6)
        self.perf_card.box.addLayout(gridp)
        self.chk_perf_monitor = QCheckBox("记录帧级性能日志")
        self.chk_perf_monitor.setToolTip(
            "记录检测、跟踪、对齐、推理、融合、修复、队列与总耗时；关闭后不采样、不写日志")
        self.chk_adaptive = QCheckBox("自适应关键帧")
        self.chk_adaptive.setToolTip(
            "默认只在场景切换、跟踪失败或置信度低时全图检测；关闭后按固定间隔全图")
        self.chk_temporal = QCheckBox("实时时域融合")
        self.chk_temporal.setToolTip(
            "对稳定区域做运动补偿后的轻量融合，减少闪烁；关闭后每帧独立换脸")
        self.chk_fusion_quality = QCheckBox("融合质量门禁")
        self.chk_fusion_quality.setToolTip(
            "融合区域与原始帧差异过大时自动回退到未融合帧，宁可少平滑也不出鬼影")
        self.chk_gfpgan_gate = QCheckBox("修复遮挡门禁")
        self.chk_gfpgan_gate.setToolTip(
            "大面积遮挡时跳过 GFPGAN，避免把口罩/手修复成五官；关闭后回到“有修复就全修”")
        gridp.addWidget(self.chk_perf_monitor, 0, 0)
        gridp.addWidget(self.chk_adaptive, 0, 1)
        gridp.addWidget(self.chk_temporal, 0, 2)
        gridp.addWidget(self.chk_fusion_quality, 1, 0)
        gridp.addWidget(self.chk_gfpgan_gate, 1, 1)
        self.chk_parallel_tiles = QCheckBox("多块并行推理")
        self.chk_parallel_tiles.setToolTip(
            "像素增强切成多块时按 CPU 核数并行推理（最多 4 线程）；关闭后回退串行")
        gridp.addWidget(self.chk_parallel_tiles, 1, 2)
        gridp.setColumnStretch(0, 1)
        gridp.setColumnStretch(1, 1)
        gridp.setColumnStretch(2, 1)

        self.ort_mode = QComboBox()
        self.ort_mode.addItem("顺序执行（默认）", "sequential")
        self.ort_mode.addItem("并行执行（实验）", "parallel")
        self.ort_mode.setToolTip("未做基准前不要切并行；默认顺序执行")
        self.ort_threads = QComboBox()
        for text, value in (("自动（物理核数，最多 6）", 0), ("1", 1),
                            ("2", 2), ("4", 4), ("6", 6), ("8", 8)):
            self.ort_threads.addItem(text, value)
        self.ort_provider = QComboBox()
        for text, value in (("自动（CUDA 优先）", "auto"), ("CUDA", "cuda"),
                            ("TensorRT", "tensorrt"), ("DirectML", "dml"),
                            ("仅 CPU", "cpu")):
            self.ort_provider.addItem(text, value)
        self.chk_mem_pattern = QCheckBox("内存复用")
        self.chk_mem_pattern.setToolTip("enable_mem_pattern；不同模型和输入形状需分别验证")
        for combo in (self.ort_mode, self.ort_threads, self.ort_provider):
            combo.setMaximumWidth(T.FIELD_W_L)
        # 两列字段栅格：名称与控件成对，下拉框不会被挤压也不会和名称分家
        self.perf_card.box.addLayout(field_grid((
            ("推理执行", self.ort_mode),
            ("线程", self.ort_threads),
            ("后端", self.ort_provider),
            ("", self.chk_mem_pattern),
        ), columns=2))
        rowpf = QHBoxLayout()
        rowpf.setSpacing(8)
        self.perf_hint = label("", "Muted2", wrap=True)
        rowpf.addWidget(self.perf_hint, 1)
        self.btn_perf_apply = QPushButton("应用性能设置")
        self.btn_perf_apply.clicked.connect(self._apply_perf_settings)
        rowpf.addWidget(self.btn_perf_apply)
        self.perf_card.box.addLayout(rowpf)
        lay.addWidget(self.perf_card)

        # 画质与一致性（M2-M4）：遮挡门禁 / 修复强度 / 身份校验 / 场景切换 / 时域平滑
        self.quality_card = Card(
            "画质与一致性",
            "换脸真实度与时间一致性开关；修改后点击“应用画质设置”，下一帧/下一任务生效。")
        gridq = QGridLayout()
        gridq.setHorizontalSpacing(16)
        gridq.setVerticalSpacing(8)
        self.quality_card.box.addLayout(gridq)
        self.chk_occlusion_gate = QCheckBox("换脸遮挡门禁")
        self.chk_occlusion_gate.setToolTip(
            "换脸前评估遮挡；口罩/手/头发遮挡严重时跳过该人脸，保留原画面")
        self.spin_occ_threshold = QDoubleSpinBox()
        self.spin_occ_threshold.setRange(0.0, 1.0)
        self.spin_occ_threshold.setSingleStep(0.05)
        self.spin_occ_threshold.setDecimals(2)
        self.spin_occ_threshold.setToolTip("遮挡分达到该值即跳过换脸；越大越宽松")
        self.spin_occ_threshold.setMaximumWidth(T.FIELD_W)
        self.spin_restore_strength = QDoubleSpinBox()
        self.spin_restore_strength.setRange(0.0, 1.0)
        self.spin_restore_strength.setSingleStep(0.1)
        self.spin_restore_strength.setDecimals(2)
        self.spin_restore_strength.setToolTip(
            "GFPGAN 修复强度：0=不修复，1=全强度；仅离线任务开启修复时生效，实时默认关闭")
        self.spin_restore_strength.setMaximumWidth(T.FIELD_W)
        self.chk_identity_guard = QCheckBox("身份一致性校验")
        self.chk_identity_guard.setToolTip(
            "换脸后再次提取人脸特征与来源对比；多因子判定，不使用固定阈值一票否决")
        self.chk_identity_fallback = QCheckBox("身份丢失回退原帧")
        self.chk_identity_fallback.setToolTip(
            "疑似身份丢失时用原始人脸覆盖换脸结果，避免花脸；建议实时模式开启")
        self.spin_identity_threshold = QDoubleSpinBox()
        self.spin_identity_threshold.setRange(0.0, 1.0)
        self.spin_identity_threshold.setSingleStep(0.05)
        self.spin_identity_threshold.setDecimals(2)
        self.spin_identity_threshold.setToolTip(
            "身份相似度参考下限；遮挡严重时自动抑制误报，不会一票否决")
        self.spin_identity_threshold.setMaximumWidth(T.FIELD_W)
        self.spin_scene_threshold = QSpinBox()
        self.spin_scene_threshold.setRange(5, 120)
        self.spin_scene_threshold.setToolTip(
            "灰度帧差达到该值判定场景切换并清空跟踪/融合历史；越大越不易触发")
        self.spin_scene_threshold.setMaximumWidth(T.FIELD_W)
        self.combo_smoother_alpha = QComboBox()
        for text, value in (("关闭（0）", 0.0), ("轻度（0.5）", 0.5),
                            ("标准（0.75）", 0.75), ("强（0.9）", 0.9)):
            self.combo_smoother_alpha.addItem(text, value)
        self.combo_smoother_alpha.setToolTip(
            "人脸框/关键点 EMA 平滑强度；越大越稳但快速运动时延迟感越强")
        self.combo_smoother_alpha.setMaximumWidth(T.FIELD_W_L)
        self.combo_pixel_boost = QComboBox()
        for text, value in (("自动（按模型）", 0), ("低 · 128", 128), ("中 · 256", 256),
                            ("高 · 384", 384), ("最高 · 512", 512), ("极清 · 768", 768)):
            self.combo_pixel_boost.addItem(text, value)
        self.combo_pixel_boost.setToolTip(
            "把脸裁到该边长后按模型原生尺寸分块推理再拼回：越大越清晰、越慢。\n"
            "自动 = inswapper 128 用 256，256 换脸模型用 512；实时链路默认不增强。\n"
            "注意：像素增强只提高处理分辨率，不是 AI 超分（Real-ESRGAN），AI 超分见下方“AI 超分”。")
        self.combo_pixel_boost.setMaximumWidth(T.FIELD_W_L)
        self.combo_pixel_boost_realtime = QComboBox()
        for text, value in (("关闭（0，保帧率）", 0), ("低 · 128", 128),
                            ("中 · 256", 256), ("高 · 384", 384)):
            self.combo_pixel_boost_realtime.addItem(text, value)
        self.combo_pixel_boost_realtime.setToolTip(
            "实时模式的像素增强边长；默认 0 不增强以保帧率，实时建议不超过 256")
        self.combo_pixel_boost_realtime.setMaximumWidth(T.FIELD_W_L)
        self.combo_realtime_max_side = QComboBox()
        for text, value in (("自动（CPU 480 / CUDA 720）", 0), ("480", 480),
                            ("720", 720), ("1080", 1080)):
            self.combo_realtime_max_side.addItem(text, value)
        self.combo_realtime_max_side.setToolTip(
            "实时换脸最长边；越大越清晰越慢，0=按设备自动（纯 CPU 480 / CUDA 720）")
        self.combo_realtime_max_side.setMaximumWidth(T.FIELD_W_L)
        self.combo_upscale_scale = QComboBox()
        for text, value in (("2×", 2), ("4×", 4)):
            self.combo_upscale_scale.addItem(text, value)
        self.combo_upscale_scale.setToolTip(
            "Real-ESRGAN 超分倍率；4× 更慢、内存/显存占用更高")
        self.combo_upscale_scale.setMaximumWidth(T.FIELD_W_L)
        self.combo_tracking_key_every = QComboBox()
        for text, value in (("4 帧", 4), ("8 帧（默认）", 8),
                            ("12 帧", 12), ("16 帧", 16)):
            self.combo_tracking_key_every.addItem(text, value)
        self.combo_tracking_key_every.setToolTip(
            "关闭“自适应关键帧”后固定全图检测间隔；越小越稳越慢")
        self.combo_tracking_key_every.setMaximumWidth(T.FIELD_W_L)
        self.spin_restore_fidelity = QDoubleSpinBox()
        self.spin_restore_fidelity.setRange(0.0, 1.0)
        self.spin_restore_fidelity.setSingleStep(0.05)
        self.spin_restore_fidelity.setDecimals(2)
        self.spin_restore_fidelity.setToolTip(
            "只对 CodeFormer 生效：0=更激进的修复（细节多、可能不像本人），"
            "1=更贴近原脸（保守）；GPFGAN / GPEN 忽略此值")
        self.spin_restore_fidelity.setMaximumWidth(T.FIELD_W)
        # v6.1：人脸解析 / 光照匹配 / 智能调度 / 质量报告
        self.chk_face_parsing = QCheckBox("人脸解析遮罩")
        self.chk_face_parsing.setToolTip(
            "贴回时保护头发、眼镜等区域不被换脸覆盖；无 BiSeNet 模型时使用启发式分区")
        self.chk_illumination = QCheckBox("LAB 颜色与光照匹配")
        self.chk_illumination.setToolTip(
            "在 LAB 空间做肤色/亮度匹配，阴影区与亮部平滑过渡，减少脸与脖子色差")
        self.chk_smart_scheduler = QCheckBox("智能工具调度")
        self.chk_smart_scheduler.setToolTip(
            "按素材条件决定是否调用解析、光照匹配、修复、超分等模块，避免无条件全开")
        self.chk_quality_report = QCheckBox("多维度质量报告")
        self.chk_quality_report.setToolTip(
            "输出身份/结构/姿态/边缘/遮挡/清晰度/颜色等分项评分与改进建议")
        # v6.2.1：自动修复模型选择 / 实时解析 / AI 超分开关
        self.chk_restore_auto = QCheckBox("自动选择修复模型")
        self.chk_restore_auto.setToolTip(
            "开启后按人脸清晰度自动选择：清晰度 <35 用 CodeFormer（保真度 0.7），否则用 GFPGAN；"
            "关闭后固定使用 GFPGAN 1.4（或当前已安装版本）")
        self.chk_face_parsing_realtime = QCheckBox("实时人脸解析")
        self.chk_face_parsing_realtime.setToolTip(
            "显式开启后实时画面每帧都跑解析遮罩；关闭时由智能调度按眼镜/遮挡/发际线条件自动触发")
        self.chk_upscale_auto = QCheckBox("自动 AI 超分")
        self.chk_upscale_auto.setToolTip(
            "输出短边 <540px 时按倍率执行 Real-ESRGAN 超分；模型缺失时回退 Lanczos 并标注非 AI")
        self.chk_upscale_model = QCheckBox("优先 Real-ESRGAN")
        self.chk_upscale_model.setToolTip(
            "开启=优先 Real-ESRGAN；关闭=只用 Lanczos 高质量放大（非 AI 超分）")
        self.chk_boost_auto = QCheckBox("设备自适应像素增强")
        self.chk_boost_auto.setToolTip(
            "开启时像素增强按设备能力给建议上限（纯 CPU 256 / 独显 512）；关闭用模型默认档")
        # B 阶段：快速模式（显式开关，默认关闭；开启后离线按 128 执行）
        self.chk_fast_mode = QCheckBox("快速模式（更快，画质略降）")
        self.chk_fast_mode.setToolTip(
            "开启后离线换脸按 128 像素增强执行（1 tile/脸），速度明显提升；"
            "代价是皮肤纹理与发丝细节可能降低、边缘融合效果可能略有差异。\n"
            "关闭时完全回到原有自动策略（纯 CPU 256），实时链路不受影响。")
        self.fast_mode_note = label(
            "处理更快，但皮肤纹理和发丝细节可能降低，边缘融合效果可能略有差异。"
            "默认关闭；关闭时按原有自动策略（纯 CPU 256）执行。",
            "Muted2", wrap=True)
        self.spin_illum_strength = QDoubleSpinBox()
        self.spin_illum_strength.setRange(0.0, 1.0)
        self.spin_illum_strength.setSingleStep(0.05)
        self.spin_illum_strength.setDecimals(2)
        self.spin_illum_strength.setToolTip(
            "LAB 光照匹配强度上限：0=跳过匹配，1=按色差自适应全强度；建议 0.7–0.8 微调")
        # 勾选行：多个开关平铺，窄窗口也不会挤成一行
        gridq.addWidget(self.chk_occlusion_gate, 0, 0)
        gridq.addWidget(self.chk_identity_guard, 0, 1)
        gridq.addWidget(self.chk_identity_fallback, 0, 2)
        gridq.addWidget(self.chk_face_parsing, 1, 0)
        gridq.addWidget(self.chk_illumination, 1, 1)
        gridq.addWidget(self.chk_smart_scheduler, 1, 2)
        gridq.addWidget(self.chk_quality_report, 1, 3)
        gridq.addWidget(self.chk_restore_auto, 2, 0)
        gridq.addWidget(self.chk_face_parsing_realtime, 2, 1)
        gridq.addWidget(self.chk_upscale_auto, 2, 2)
        gridq.addWidget(self.chk_upscale_model, 2, 3)
        gridq.addWidget(self.chk_boost_auto, 3, 0)
        gridq.addWidget(self.chk_fast_mode, 3, 1)
        self.combo_segmentation = QComboBox()
        for text, value in (("自动（优先 SAM 2）", "auto"), ("强制 GrabCut", "grabcut")):
            self.combo_segmentation.addItem(text, value)
        self.combo_segmentation.setToolTip(
            "背景人像分割后端：自动=有 SAM 2 模型就用，否则回退 GrabCut；强制 GrabCut 始终用传统分割")
        self.combo_segmentation.setMaximumWidth(T.FIELD_W_L)
        # 参数行：名称与控件成对，名称列等宽对齐
        self.quality_card.box.addLayout(field_grid((
            ("遮挡阈值", self.spin_occ_threshold),
            ("修复强度", self.spin_restore_strength),
            ("相似度参考", self.spin_identity_threshold),
            ("场景切换阈值", self.spin_scene_threshold),
            ("关键点平滑", self.combo_smoother_alpha),
            ("像素增强", self.combo_pixel_boost),
            ("实时像素增强", self.combo_pixel_boost_realtime),
            ("修复保真度", self.spin_restore_fidelity),
            ("光照强度上限", self.spin_illum_strength),
            ("实时最长边", self.combo_realtime_max_side),
            ("AI 超分倍率", self.combo_upscale_scale),
            ("固定全图间隔", self.combo_tracking_key_every),
            ("人像分割", self.combo_segmentation),
        ), columns=2))
        self.upscale_note = label(
            "Pixel Boost（像素增强）只提高处理分辨率，不是 AI 超分；"
            "AI 超分由 Real-ESRGAN 执行（仅在短边不足时按倍率启用，模型缺失时回退 Lanczos 并标注非 AI）。",
            "Muted2", wrap=True)
        self.quality_card.box.addWidget(self.upscale_note)
        self.quality_card.box.addWidget(self.fast_mode_note)
        self.chk_fast_mode.toggled.connect(self._on_fast_mode_toggled)
        rowq = QHBoxLayout()
        rowq.setSpacing(T.SPACE_S)
        self.quality_hint = label("", "Muted2", wrap=True)
        rowq.addWidget(self.quality_hint, 1)
        self.btn_quality_apply = QPushButton("应用画质设置")
        self.btn_quality_apply.clicked.connect(self._apply_quality_settings)
        rowq.addWidget(self.btn_quality_apply)
        self.quality_card.box.addLayout(rowq)
        lay.addWidget(self.quality_card)
        self._load_perf_settings()

        self.health_card = Card("运行健康度", "持续巡检 CPU、内存、显存、队列、缓存、模型与输出文件")
        self.health_body = QVBoxLayout()
        self.health_body.setSpacing(6)
        self.health_card.box.addLayout(self.health_body)
        rowh = QHBoxLayout()
        self.btn_health_refresh = QPushButton("立即检查")
        self.btn_health_refresh.clicked.connect(self._refresh_health)
        rowh.addWidget(self.btn_health_refresh)
        self.btn_health_log = QPushButton("打开健康日志")
        self.btn_health_log.clicked.connect(
            lambda: self.mw.open_path(str(LOGS_DIR / "health.log")))
        rowh.addWidget(self.btn_health_log)
        rowh.addStretch(1)
        self.health_card.box.addLayout(rowh)
        lay.addWidget(self.health_card)

        # 画面显示：所有窗口统一画框
        self.frame_card = Card(
            "画面显示",
            "上传的图片 / 视频、预览、输出与虚拟摄像头统一按同一个画框呈现；"
            "来源照片导入后只显示自动识别裁剪出来的大头照")
        rowf = QHBoxLayout()
        rowf.setSpacing(8)
        rowf.addWidget(label("画框规格", "Muted2"))
        self.combo_frame_size = QComboBox()
        for text, value in (("720×1080（竖屏，默认）", "720x1080"),
                            ("1080×720（横屏）", "1080x720"),
                            ("1080×1920（竖屏高清）", "1080x1920")):
            self.combo_frame_size.addItem(text, value)
        rowf.addWidget(self.combo_frame_size)
        rowf.addWidget(label("呈现方式", "Muted2"))
        self.combo_frame_fit = QComboBox()
        self.combo_frame_fit.addItem("填满窗口（裁掉多余部分）", "fill")
        self.combo_frame_fit.addItem("完整显示（补黑边，不裁切）", "fit")
        rowf.addWidget(self.combo_frame_fit)
        rowf.addStretch(1)
        self.frame_card.box.addLayout(rowf)
        self.frame_hint = label("", "Muted2", wrap=True)
        self.frame_card.box.addWidget(self.frame_hint)
        self.combo_frame_size.currentIndexChanged.connect(self._save_frame_settings)
        self.combo_frame_fit.currentIndexChanged.connect(self._save_frame_settings)
        self._load_frame_settings()
        lay.addWidget(self.frame_card)

        # AI 优化：结果二次优化 + 实时调参 + 工具调用权限说明
        self.ai_card = Card(
            "AI 优化",
            "合成结果与实时画面都能交给 AI 检查并优化；大模型只能调用经过审计的图像工具")
        gridai = QGridLayout()
        gridai.setHorizontalSpacing(12)
        gridai.setVerticalSpacing(6)
        self.ai_card.box.addLayout(gridai)
        self.chk_auto_opt = QCheckBox("图片结果自动二次优化")
        self.chk_auto_opt.setToolTip(
            "图片任务导出前，本地规则会检查边缘、清晰度与颜色；只有更好才替换结果")
        self.chk_model_opt = QCheckBox("允许大模型调用工具优化")
        self.chk_model_opt.setToolTip(
            "开启后大模型可以自己决定调用重新融合、补修复、换背景等工具；"
            "工具白名单与参数范围仍由策略层校验")
        self.chk_live_opt = QCheckBox("摄像头实时自动调参")
        self.chk_live_opt.setToolTip(
            "按画面亮度、运动、清晰度自动调整羽化与颜色匹配；只调参数，不改换脸对象")
        gridai.addWidget(self.chk_auto_opt, 0, 0)
        gridai.addWidget(self.chk_model_opt, 0, 1)
        gridai.addWidget(self.chk_live_opt, 1, 0)
        gridai.setColumnStretch(0, 1)
        self.spin_live_interval = QSpinBox()
        self.spin_live_interval.setRange(2, 60)
        self.spin_live_interval.setSuffix(" 秒")
        self.spin_live_interval.setFixedWidth(90)
        self.spin_live_interval.setToolTip("每隔多少秒按画面重新评估一次参数")
        # 间隔和提示留在同一行、紧贴开关：不要被中间的 stretch 推到窗口最右边
        row_int = QHBoxLayout()
        row_int.setSpacing(T.SPACE_S)
        row_int.addWidget(label("实时分析间隔", "Muted2"))
        row_int.addWidget(self.spin_live_interval)
        row_int.addStretch(1)
        interval_host = QWidget()
        interval_host.setLayout(row_int)
        row_int.setContentsMargins(0, 0, 0, 0)
        gridai.addWidget(interval_host, 1, 1)
        self.ai_opt_hint = label("", "Muted2", wrap=True)
        self.ai_card.box.addWidget(self.ai_opt_hint)
        rowai = QHBoxLayout()
        rowai.addStretch(1)
        self.btn_ai_tools = QPushButton("查看 AI 可用工具")
        self.btn_ai_tools.setObjectName("Ghost")
        self.btn_ai_tools.setToolTip("查看大模型被允许调用的工具与参数范围")
        self.btn_ai_tools.clicked.connect(self._show_ai_tools)
        rowai.addWidget(self.btn_ai_tools)
        self.ai_card.box.addLayout(rowai)
        for chk, key in ((self.chk_auto_opt, "ai_auto_optimize"),
                         (self.chk_model_opt, "ai_optimize_use_model"),
                         (self.chk_live_opt, "ai_live_optimize")):
            chk.toggled.connect(lambda on, k=key: self._save_ai_opt(k, on))
        self.spin_live_interval.valueChanged.connect(
            lambda v: self._save_ai_opt("ai_live_analyze_s", float(v)))
        self._load_ai_opt()
        lay.addWidget(self.ai_card)

        # 目录
        self.path_card = Card("文件位置", "打不开或想备份时，可以直接从这里进文件夹")
        self.path_body = QVBoxLayout()
        self.path_body.setSpacing(6)
        self.path_card.box.addLayout(self.path_body)
        lay.addWidget(self.path_card)

        self.cache_card = Card("缓存与磁盘", "处理产生的临时文件超过 30 天会在启动时自动清理，也可以现在手动清")
        self.cache_hint = label("正在统计…", "Muted2", wrap=True)
        rowc = QHBoxLayout()
        rowc.setSpacing(8)
        btn_cache = QPushButton("立即清理缓存")
        btn_cache.clicked.connect(self._clean_cache)
        rowc.addWidget(btn_cache)
        rowc.addStretch(1)
        self.cache_card.box.addLayout(rowc)
        self.cache_card.box.addWidget(self.cache_hint)

        # 中间产物清理：只动 artifacts_* 与已完成的 resume_*.json，最终结果始终保留
        self.chk_artifacts_clean = QCheckBox("任务完成后自动清理中间产物（保留最终结果）")
        self.chk_artifacts_clean.setToolTip(
            "只清理 artifacts_*/segments 与 sample_*.jpg 等中间文件，"
            "不删除 result_*.mp4 / report_*.* 等最终输出，也不删除仍可续跑的任务。")
        self.chk_artifacts_clean_on_exit = QCheckBox("程序退出时清理中间产物")
        self.chk_artifacts_clean_on_exit.setToolTip(
            "退出前再清一次已完成任务的中间产物，避免长期占用磁盘。")
        rowc2 = QHBoxLayout()
        rowc2.setSpacing(8)
        rowc2.addWidget(self.chk_artifacts_clean)
        rowc2.addWidget(self.chk_artifacts_clean_on_exit)
        rowc2.addStretch(1)
        btn_clean_artifacts = QPushButton("立即清理中间产物")
        btn_clean_artifacts.clicked.connect(self._clean_artifacts)
        rowc2.addWidget(btn_clean_artifacts)
        self.cache_card.box.addLayout(rowc2)
        self.chk_artifacts_clean.toggled.connect(
            lambda _on: self._save_artifacts_settings())
        self.chk_artifacts_clean_on_exit.toggled.connect(
            lambda _on: self._save_artifacts_settings())
        lay.addWidget(self.cache_card)

        self.lic_card = Card("使用须知")
        self.lic_card.box.addWidget(label(
            "换脸属于对真实人脸的编辑。请只处理你本人或已获得明确授权的人脸素材；"
            "对外发布合成内容时，建议显著标注“AI 合成”。"
            "换脸模型（inswapper / InsightFace / GFPGAN）标注为非商业研究用途，商用前请自行核查授权。",
            "Muted2", wrap=True))
        lay.addWidget(self.lic_card)

        # 技术支持信息（折叠在最后，普通用户无需看）
        self.debug_card = Card("技术支持信息", "遇到问题反馈时，把这段文字发给我们即可")
        self.debug_body = QVBoxLayout()
        self.debug_body.setSpacing(4)
        self.debug_card.box.addLayout(self.debug_body)
        lay.addWidget(self.debug_card)
        lay.addStretch(1)
        self._worker = None
        self._import_worker = None

        # v6.2.5：把卡片按 5 个页签归位（只挪布局归属，控件与信号都不重建）。
        # 页签放在同一个滚动容器里：页面级仍是一条纵向滚动条，切换页签不重建控件。
        self.tabs = QTabWidget()
        self.tabs.setObjectName("SettingsTabs")
        self.tabs.setDocumentMode(True)
        self._tab_lays: list[QVBoxLayout] = []
        groups = (
            ("运行与健康", ("status_card", "health_card")),
            ("模型与 AI", ("model_card", "llama_card", "image_ai_card", "version_card")),
            ("画质与性能", ("perf_card", "quality_card")),
            ("电脑与显示", ("device_card", "frame_card", "ai_card")),
            ("文件与支持", ("path_card", "cache_card", "lic_card", "debug_card")),
        )
        for title, names in groups:
            page = QWidget()
            tl = QVBoxLayout(page)
            tl.setContentsMargins(0, 0, 0, 0)
            tl.setSpacing(T.PAGE_GAP)
            self.tabs.addTab(page, title)
            self._tab_lays.append(tl)
            for name in names:
                w = getattr(self, name, None)
                if w is None:
                    continue
                lay.removeWidget(w)
                tl.addWidget(w)
            tl.addStretch(1)
        # 页签直接挂到滚动容器布局：stage 只是卡片暂存容器，稍后会销毁；
        # 若把页签加进 stage 再销毁 stage，会把整个设置页内容一起从控件树上摘掉。
        host_lay.addWidget(self.tabs)
        # 暂存布局不再需要
        stage.setParent(None)
        stage.deleteLater()

    # ------------------------------------------------------------------
    def _btn(self, text: str, cb) -> QPushButton:
        b = QPushButton(text)
        b.clicked.connect(cb)
        return b

    def _row(self, body: QVBoxLayout, key: str, value: str, kind: str | None = None,
             width: int = 104) -> QHBoxLayout:
        h = QHBoxLayout()
        h.setSpacing(10)
        kl = label(key, "Muted2")
        # 名称列不能窄于文字本身：“CPU / 内存”在 92px 下会被裁成“CPU / 内”
        kl.setFixedWidth(max(width, QFontMetrics(kl.font()).horizontalAdvance(key) + 6))
        h.addWidget(kl)
        if kind:
            pill = Pill(value, kind)
            pill.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            h.addWidget(pill)
            h.addStretch(1)
        else:
            vl = label(str(value), "Muted", wrap=True)
            vl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            h.addWidget(vl, 1)
        body.addLayout(h)
        return h

    # ------------------------------------------------------------------
    def open_logs(self) -> None:
        from ..core.paths import LOGS_DIR
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        self.mw.open_path(str(LOGS_DIR))

    def _clean_cache(self) -> None:
        from ..core import cache
        res = cache.clean(days=30)
        self.refresh()
        self.mw.status_message(
            f"已清理 {res['removed_files']} 个临时文件，释放 {res['removed_mb']} MB"
            + (f"；保留 {res['protected_files']} 个仍被任务引用的文件"
               if res.get("protected_files") else ""))

    def _save_artifacts_settings(self) -> None:
        """保存中间产物清理开关。"""
        settings.set("artifacts_clean", self.chk_artifacts_clean.isChecked())
        settings.set("artifacts_clean_on_exit",
                     self.chk_artifacts_clean_on_exit.isChecked())
        self.mw.status_message("中间产物清理设置已保存")

    def _clean_artifacts(self) -> None:
        """立即清理已完成任务的中间产物（不受“保留 N 天”限制）。"""
        try:
            # days=0 表示立即清理：手动按钮的语义就是“现在释放磁盘”，
            # 历史缺陷是按 artifacts_clean_days=7 过滤，刚跑完的任务永远清 0。
            res = cache.clean_artifacts(days=0)
            self.refresh()
            self.mw.status_message(
                f"已清理 {res.get('removed_files', 0)} 个中间产物文件，"
                f"释放 {res.get('removed_mb', 0)} MB（最终结果与可续跑任务已保留）")
            # 失效缓存，下次刷新重新统计
            self._cache_info = None
            self._cache_at = 0.0
            self.refresh()
        except Exception as exc:
            self.mw.status_message(f"中间产物清理失败：{exc}")

    # ---- 画面显示（统一画框）----
    def _load_frame_settings(self) -> None:
        size_key = str(settings.get("frame_size", "720x1080") or "720x1080")
        idx = self.combo_frame_size.findData(size_key)
        self.combo_frame_size.blockSignals(True)
        self.combo_frame_size.setCurrentIndex(max(0, idx))
        self.combo_frame_size.blockSignals(False)
        fit = "fit" if str(settings.get("frame_fit", "fill")).lower() == "fit" else "fill"
        idx = self.combo_frame_fit.findData(fit)
        self.combo_frame_fit.blockSignals(True)
        self.combo_frame_fit.setCurrentIndex(max(0, idx))
        self.combo_frame_fit.blockSignals(False)
        self.frame_hint.setText(
            f"当前画框：{self.combo_frame_size.currentText()} · "
            f"{self.combo_frame_fit.currentText()}。"
            "虚拟摄像头推送与摄像头录制也按该规格输出，对方看到的与界面一致。")

    def _save_frame_settings(self, *_args) -> None:
        size_key = str(self.combo_frame_size.currentData() or "720x1080")
        fit = str(self.combo_frame_fit.currentData() or "fill")
        settings.set("frame_size", size_key)
        settings.set("frame_fit", fit)
        self._load_frame_settings()
        try:
            self.mw.refresh_media_windows()
        except Exception as exc:
            note_swallowed('app/ui/pages_extra.py:1475 SettingsPage._save_frame_settings', exc)
        self.mw.status_message(
            f"画面规格已切换：{self.combo_frame_size.currentText()} · "
            f"{self.combo_frame_fit.currentText()}")

    # ---- AI 优化设置 ----
    def _load_ai_opt(self) -> None:
        values = (("chk_auto_opt", "ai_auto_optimize", True),
                  ("chk_model_opt", "ai_optimize_use_model", False),
                  ("chk_live_opt", "ai_live_optimize", True))
        for attr, key, default in values:
            box = getattr(self, attr)
            box.blockSignals(True)
            box.setChecked(bool(settings.get(key, default)))
            box.blockSignals(False)
        try:
            interval = float(settings.get("ai_live_analyze_s", 6.0) or 6.0)
        except (TypeError, ValueError):
            interval = 6.0
        self.spin_live_interval.blockSignals(True)
        self.spin_live_interval.setValue(int(max(2, min(60, round(interval)))))
        self.spin_live_interval.blockSignals(False)
        mode = "本机规则" if not self.chk_model_opt.isChecked() else "本机规则 + 大模型调工具"
        self.ai_opt_hint.setText(
            f"当前策略：{mode}；实时调参{'开启' if self.chk_live_opt.isChecked() else '关闭'}，"
            f"每 {self.spin_live_interval.value()} 秒评估一次。"
            "AI 只能调用白名单里的图像工具，参数会夹紧到安全范围，"
            "不接受文件路径、命令或脚本。")

    def _save_ai_opt(self, key: str, value) -> None:
        settings.set(key, value)
        self._load_ai_opt()
        self.mw.status_message(f"AI 优化设置已更新：{key}")

    def _show_ai_tools(self) -> None:
        from ..ai import policy, toolcall
        lines = ["大模型可以调用的工具（参数范围由策略层夹紧）：", ""]
        lines.append(toolcall.describe_tools())
        lines.append("")
        lines.append("权限边界：" + policy.limits_note())
        QMessageBox.information(self, "AI 可用工具", "\n".join(lines))

    def _verify_models(self) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = models.verify_models()
        except Exception as exc:
            res = [{"name": "校验失败", "status": "error", "detail": str(exc)}]
        finally:
            QApplication.restoreOverrideCursor()
        bad = [r for r in res if r.get("status") not in ("ok", "recorded")]
        lines = [f"{r['name']}：{r['status']}（{r['detail']}）" for r in res]
        if bad:
            head = (f"发现 {len(bad)} 个模型文件异常，建议点“修复随包模型”整理；"
                    "文件本身缺失时请重新运行安装程序修复（无需联网下载）。")
        else:
            head = "所有随包模型哈希与 Models/versions.json 清单一致；发现替换/损坏会在这里报出。"
        QMessageBox.information(self, "模型文件校验", head + "\n\n" + "\n".join(lines))

    def _reload_engine(self) -> None:
        st = self.mw.engine.refresh()
        self.mw._update_engine_pills()
        self.refresh()
        self.mw.status_message("已重新检测换脸引擎：" + ("可用" if st.swap_ready else st.reason))

    def _refresh_health(self) -> None:
        clear_layout(self.health_body)
        try:
            snap = health.snapshot(self.mw.jobs, self.mw.project)
        except Exception as exc:
            self._row(self.health_body, "巡检", f"检查失败：{exc}", "warn")
            return
        lv = snap.get("level")
        self._row(self.health_body, "总体状态",
                  {"ok": "运行正常", "warn": "有需要注意的事项",
                   "critical": "需要立即处理"}.get(lv, "未知"),
                  "ok" if lv == "ok" else "warn" if lv == "warn" else "danger")
        mem = snap.get("memory") or {}
        self._row(self.health_body, "CPU / 内存",
                  f"CPU {snap.get('cpu_percent')}%（{snap.get('cpu_count')} 核）· "
                  f"内存 {mem.get('percent')}%（可用 {mem.get('available_mb')} MB）")
        g = snap.get("gpu") or {}
        self._row(self.health_body, "显存",
                  "CPU 模式，不监控显存" if not g.get("available") else
                  f"{g.get('name', 'GPU')} · 空闲 {g.get('free_mb', 0)} MB")
        q = snap.get("queue") or {}
        self._row(self.health_body, "队列",
                  f"严格单任务 · 运行 {q.get('active', 0)}/1 · 排队 {q.get('queued', 0)}"
                  + (f" · 上次中断 {q.get('interrupted')} 个" if q.get("interrupted") else ""),
                  "warn" if q.get("interrupted") else "ok")
        cache_mb = (snap.get("cache") or {}).get("mb", 0)
        self._row(self.health_body, "磁盘 / 缓存",
                  f"剩余 {snap.get('disk_free_gb')} GB · 缓存 {cache_mb} MB")
        self._row(self.health_body, "模型",
                  f"{'齐全' if (snap.get('models') or {}).get('ready') else '不齐'} · "
                  f"缺 {(snap.get('models') or {}).get('missing_required', 0)} 个必需项"
                  + (f" · 许可禁用 {(snap.get('models') or {}).get('blocked')} 个："
                     + "；".join((snap.get('models') or {}).get('blocked_reasons') or [])
                     if (snap.get('models') or {}).get('blocked') else ""))
        self._row(self.health_body, "输出完整性",
                  "最近输出可读取" if snap.get("output_ok") else
                  (snap.get("output_note") or "最近输出不可读取"),
                  "ok" if snap.get("output_ok") else "warn")
        for issue in snap.get("issues") or []:
            self._row(self.health_body, "建议",
                      issue.get("text", ""),
                      "danger" if issue.get("level") == "critical" else "warn")
        self._row(self.health_body, "巡检时间", snap.get("time", ""))

    def _load_perf_settings(self) -> None:
        """从配置回填控件；未知值保持默认，不让坏配置阻断界面。"""
        self.chk_perf_monitor.setChecked(bool(settings.get("perf_monitor", True)))
        self.chk_adaptive.setChecked(bool(settings.get("perf_adaptive_tracking", True)))
        self.chk_temporal.setChecked(bool(settings.get("perf_temporal_fusion", True)))
        self.chk_fusion_quality.setChecked(bool(settings.get("perf_fusion_quality_gate", True)))
        self.chk_gfpgan_gate.setChecked(bool(settings.get("perf_gfpgan_gate", True)))
        self.chk_parallel_tiles.setChecked(bool(settings.get("perf_parallel_tiles", True)))
        self.chk_mem_pattern.setChecked(bool(settings.get("ort_enable_mem_pattern", False)))
        for combo, key, fallback in (
                (self.ort_mode, "ort_execution_mode", "sequential"),
                (self.ort_threads, "ort_intra_op_threads", 0),
                (self.ort_provider, "ort_provider", "auto")):
            idx = combo.findData(settings.get(key, fallback))
            combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.perf_hint.setText(
            f"当前：{self.ort_mode.currentText()} · {self.ort_threads.currentText()} · "
            f"{self.ort_provider.currentText()}；默认参数与历史基线一致，未验证的并行/显存复用不自动启用。")
        # 画质与一致性（M2-M4）回填
        self.chk_occlusion_gate.setChecked(bool(settings.get("occlusion_gate_enabled", True)))
        self.spin_occ_threshold.setValue(float(settings.get("occlusion_threshold", 0.45)))
        self.spin_restore_strength.setValue(float(settings.get("swap_restore_strength", 0.0)))
        self.spin_restore_fidelity.setValue(float(settings.get("restore_fidelity", 0.7)))
        self.chk_identity_guard.setChecked(bool(settings.get("identity_guard_enabled", True)))
        self.chk_identity_fallback.setChecked(bool(settings.get("identity_fallback_enabled", True)))
        self.chk_face_parsing.setChecked(bool(settings.get("swap_face_parsing", True)))
        self.chk_face_parsing_realtime.setChecked(bool(settings.get("swap_face_parsing_realtime", False)))
        self.chk_illumination.setChecked(bool(settings.get("illumination_match_enabled", True)))
        self.chk_smart_scheduler.setChecked(bool(settings.get("smart_scheduler_enabled", True)))
        self.chk_quality_report.setChecked(bool(settings.get("quality_report_enabled", True)))
        self.chk_restore_auto.setChecked(bool(settings.get("restore_auto_select", True)))
        self.chk_upscale_auto.setChecked(bool(settings.get("upscale_auto", True)))
        self.chk_upscale_model.setChecked(bool(settings.get("upscale_use_model", True)))
        self.chk_boost_auto.setChecked(bool(settings.get("swap_boost_auto", True)))
        self.chk_fast_mode.setChecked(bool(settings.get("swap_fast_mode", False)))
        self.spin_illum_strength.setValue(float(settings.get("illumination_match_strength", 1.0)))
        seg_idx = self.combo_segmentation.findData(
            str(settings.get("segmentation_backend", "auto")))
        self.combo_segmentation.setCurrentIndex(seg_idx if seg_idx >= 0 else 0)
        self.spin_identity_threshold.setValue(float(settings.get("identity_sim_threshold", 0.35)))
        self.spin_scene_threshold.setValue(int(settings.get("scene_change_threshold", 28)))
        idx = self.combo_smoother_alpha.findData(float(settings.get("smoother_alpha", 0.75)))
        self.combo_smoother_alpha.setCurrentIndex(idx if idx >= 0 else 2)
        boost = int(settings.get("swap_pixel_boost", 0) or 0)
        idx = self.combo_pixel_boost.findData(boost)
        self.combo_pixel_boost.setCurrentIndex(idx if idx >= 0 else 0)
        for combo, key, fallback in (
                (self.combo_pixel_boost_realtime, "swap_pixel_boost_realtime", 0),
                (self.combo_realtime_max_side, "realtime_max_side", 0),
                (self.combo_upscale_scale, "upscale_scale", 2),
                (self.combo_tracking_key_every, "tracking_key_every", 8)):
            try:
                value = int(settings.get(key, fallback) or fallback)
            except (TypeError, ValueError):
                value = fallback
            idx = combo.findData(value)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.quality_hint.setText(
            "像素增强按模型自动（128 模型用 256、256 模型用 512），可手动提到 512/768；"
            "实时模式默认不增强，解析/光照按素材条件自动触发（智能调度），也可手动固定；"
            "遮挡门禁保护口罩/手部区域；身份校验为多因子判定；实时模式 GFPGAN 默认不加载。"
            + ("　当前已开启快速模式：离线按 128 执行（更快，画质略降）。"
               if self.chk_fast_mode.isChecked() else ""))

    def _on_fast_mode_toggled(self, checked: bool) -> None:
        """快速模式勾选时即时提示实际生效档位（真正保存仍走“应用画质设置”）。"""
        if checked:
            self.quality_hint.setText(
                "快速模式已勾选：应用后离线换脸按 128 执行（更快，皮肤纹理/发丝细节可能降低）。")
        else:
            self.quality_hint.setText(
                "快速模式未启用：按原有自动策略执行（纯 CPU 256）。")

    def _apply_quality_settings(self) -> None:
        """保存 M2-M4 画质开关并立即应用到引擎与实时线程。"""
        settings.set("occlusion_gate_enabled", self.chk_occlusion_gate.isChecked())
        settings.set("occlusion_threshold", float(self.spin_occ_threshold.value()))
        settings.set("swap_restore_strength", float(self.spin_restore_strength.value()))
        settings.set("restore_fidelity", float(self.spin_restore_fidelity.value()))
        settings.set("identity_guard_enabled", self.chk_identity_guard.isChecked())
        settings.set("identity_fallback_enabled", self.chk_identity_fallback.isChecked())
        settings.set("swap_face_parsing", self.chk_face_parsing.isChecked())
        settings.set("swap_face_parsing_realtime", self.chk_face_parsing_realtime.isChecked())
        settings.set("illumination_match_enabled", self.chk_illumination.isChecked())
        settings.set("smart_scheduler_enabled", self.chk_smart_scheduler.isChecked())
        settings.set("quality_report_enabled", self.chk_quality_report.isChecked())
        settings.set("restore_auto_select", self.chk_restore_auto.isChecked())
        settings.set("upscale_auto", self.chk_upscale_auto.isChecked())
        settings.set("upscale_use_model", self.chk_upscale_model.isChecked())
        settings.set("swap_boost_auto", self.chk_boost_auto.isChecked())
        settings.set("swap_fast_mode", self.chk_fast_mode.isChecked())
        settings.set("illumination_match_strength", float(self.spin_illum_strength.value()))
        settings.set("segmentation_backend", self.combo_segmentation.currentData())
        settings.set("upscale_scale", int(self.combo_upscale_scale.currentData() or 2))
        settings.set("swap_pixel_boost_realtime", int(self.combo_pixel_boost_realtime.currentData() or 0))
        settings.set("realtime_max_side", int(self.combo_realtime_max_side.currentData() or 0))
        settings.set("tracking_key_every", int(self.combo_tracking_key_every.currentData() or 8))
        settings.set("identity_sim_threshold", float(self.spin_identity_threshold.value()))
        settings.set("scene_change_threshold", int(self.spin_scene_threshold.value()))
        settings.set("smoother_alpha", float(self.combo_smoother_alpha.currentData() or 0.0))
        settings.set("swap_pixel_boost", int(self.combo_pixel_boost.currentData() or 0))
        eng = self.mw.engine
        eng.set_occlusion_gate(self.chk_occlusion_gate.isChecked(),
                               float(self.spin_occ_threshold.value()))
        eng.set_identity_guard(self.chk_identity_guard.isChecked(),
                               self.chk_identity_fallback.isChecked(),
                               float(self.spin_identity_threshold.value()))
        try:
            eng.set_quality_modules(face_parsing_enabled=self.chk_face_parsing.isChecked())
        except Exception as exc:
            note_swallowed('app/ui/pages_extra.py:1681 SettingsPage._apply_quality_settings', exc)
        # 实时线程正在运行时，下一帧生效
        live = getattr(self.mw.page_camera, "live", None)
        if live is not None:
            try:
                alpha = float(self.combo_smoother_alpha.currentData() or 0.0)
                live._smoother.alpha = alpha
                for sm in live._smoother._smoothers.values():
                    sm.alpha = alpha
                live._scene.threshold = float(self.spin_scene_threshold.value())
                live._fuser.scene_threshold = float(self.spin_scene_threshold.value())
                live._max_side = live._default_side()
                live._probe_frame = 0
            except Exception as exc:
                note_swallowed('app/ui/pages_extra.py:1695 SettingsPage._apply_quality_settings', exc)
        self.quality_hint.setText("已应用；下一帧/下一任务按新画质参数执行。")
        self.mw.status_message("画质与一致性设置已应用")

    def _apply_perf_settings(self) -> None:
        from ..core import model_manager
        from ..core.performance_monitor import monitor as perf_monitor

        settings.set("perf_monitor", self.chk_perf_monitor.isChecked())
        settings.set("perf_adaptive_tracking", self.chk_adaptive.isChecked())
        settings.set("perf_temporal_fusion", self.chk_temporal.isChecked())
        settings.set("perf_fusion_quality_gate", self.chk_fusion_quality.isChecked())
        settings.set("perf_gfpgan_gate", self.chk_gfpgan_gate.isChecked())
        settings.set("perf_parallel_tiles", self.chk_parallel_tiles.isChecked())
        settings.set("ort_execution_mode", self.ort_mode.currentData())
        settings.set("ort_intra_op_threads", int(self.ort_threads.currentData() or 0))
        settings.set("ort_inter_op_threads", 1)
        settings.set("ort_provider", self.ort_provider.currentData())
        settings.set("ort_enable_mem_pattern", self.chk_mem_pattern.isChecked())

        perf_monitor.enabled = bool(settings.get("perf_monitor", True))
        self.mw.engine.monitor.enabled = perf_monitor.enabled
        model_manager.set_runtime_config(model_manager.runtime_from_settings())
        # 实时页已打开时立刻应用跟踪/融合开关；ONNX 会话由引擎按需重建。
        try:
            self.mw.page_camera._on_opt_changed()
        except Exception as exc:
            note_swallowed('app/ui/pages_extra.py:1722 SettingsPage._apply_perf_settings', exc)
        self.perf_hint.setText(
            f"已应用：{self.ort_mode.currentText()} · {self.ort_threads.currentText()} · "
            f"{self.ort_provider.currentText()}；下一帧/下一任务按新参数重建会话。")
        self.mw.status_message("性能设置已应用；实时画面可能在重建模型时短暂停顿")

    def _save_scheduler(self, _value: int = 0) -> None:
        # 并发数固定为 1，不再向用户暴露；这里只保存显存预留
        settings.set("max_concurrent", 1)
        settings.set("vram_reserve_mb", int(self.spin_vram_reserve.value()))
        self.mw.jobs.reconfigure()
        self.refresh()

    def _open_model_center(self) -> None:
        from .model_center import ModelCenterDialog
        dlg = ModelCenterDialog(self.mw, self)
        dlg.exec()
        self.mw.page_ai.refresh()
        self.refresh()

    # ---- v6.0.0：基础分析 AI（llama.cpp）与作图 AI 配置 ----
    def _install_analysis_ai(self) -> None:
        status = llama_cpp_client.get_status(verify_hash=False, check_server=False)
        complete = bool(status.get("runtime_installed")
                        and status.get("model_file_exists") and status.get("model_integrity")
                        and status.get("mmproj_exists") and status.get("mmproj_integrity"))
        if complete and status.get("server_running") and status.get("vision_inference_ready"):
            QMessageBox.information(self, "基础分析 AI", "基础分析 AI 已安装并完成推理验证")
            return
        if not QMessageBox.question(
                self, "安装基础分析 AI",
                "将安装 llama.cpp CPU 运行时（约 26 MB）、Qwen3-VL-2B 主模型（约 1.03 GB）"
                "与视觉投影 mmproj（约 424 MB）并分别校验；已完整的组件不会重复下载。"
                "下载失败不影响程序启动。是否继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes) == QMessageBox.StandardButton.Yes:
            return
        from .model_download_dialog import start_analysis_install
        start_analysis_install(self, self.mw)
        self._check_analysis_ai(silent=True)

    def _check_analysis_ai(self, silent: bool = False) -> None:
        status = llama_cpp_client.get_status(verify_hash=True, check_server=True)
        installed = bool(status.get("runtime_installed")
                         and status.get("model_file_exists")
                         and status.get("model_integrity")
                         and status.get("mmproj_exists")
                         and status.get("mmproj_integrity"))
        verified = bool(status.get("text_inference_ready")
                        and status.get("vision_inference_ready"))
        detail = str(status.get("last_error") or "").strip()
        if installed and verified:
            self.analysis_pill.set_kind("ok", "已就绪")
            self.analysis_hint.setText(
                f"llama.cpp 运行时 {status.get('runtime_version')} + 主模型 + 视觉投影（mmproj）"
                "已安装，文字与图片推理验证通过。")
            self.btn_analysis_install.setText("已安装")
            self.btn_analysis_install.setEnabled(False)
        elif installed:
            self.analysis_pill.set_kind("warn", "待验证" if status.get("server_running")
                                        else "服务未启动")
            extra = f"原因：{detail}。" if detail else ""
            self.analysis_hint.setText(
                extra + "组件已安装，但文字/图片推理尚未验证成功；"
                "请在「模型中心」点击「测试连接」完成验证，未验证前不会显示为已就绪。")
            self.btn_analysis_install.setText("修复/重新验证基础分析 AI")
            self.btn_analysis_install.setEnabled(True)
        else:
            self.analysis_pill.set_kind("warn", "未就绪")
            extra = f"原因：{detail}。" if detail else ""
            self.analysis_hint.setText(
                extra + "首次启动会自动下载并校验；也可点「一键安装基础分析 AI」。")
            self.btn_analysis_install.setText("一键安装基础分析 AI")
            self.btn_analysis_install.setEnabled(True)
        if not silent:
            self.mw.status_message("基础分析 AI：" + ("已就绪" if verified else "未就绪"))

    def _edit_api_key(self, key: str) -> None:
        """v6.0.1：真实密钥验证（后台线程）→ 通过才激活；接口地址可在「接口设置」修改。"""
        from .api_activation import open_endpoint_dialog, run_api_activation
        api = image_ai.get_api(key)
        if not api:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"{api.label}（{api.provider} 接口）API 密钥")
        dlg.setMinimumWidth(480)
        box = QVBoxLayout(dlg)
        box.setContentsMargins(16, 14, 16, 12)
        box.setSpacing(8)
        box.addWidget(label(f"当前状态：{image_ai.masked_key(key)}", "Muted2", wrap=True))
        endpoint_lbl = label(
            f"验证接口：GET {{Base URL}}{api.probe_path}（鉴权 {api.auth}）\n"
            f"当前接口：{image_ai.api_base_url(key)} · 模型 {image_ai.api_model(key)}",
            "Muted2", wrap=True)
        box.addWidget(endpoint_lbl)
        edit = QLineEdit()
        edit.setEchoMode(QLineEdit.EchoMode.Password)
        edit.setPlaceholderText("粘贴 API 密钥；验证通过后加密保存，界面不回显")
        box.addWidget(edit)
        box.addWidget(label("只有真实密钥验证通过（HTTP 2xx）才会显示激活成功并保存密钥。",
                            "Muted2", wrap=True))
        row = QHBoxLayout()
        btn_endpoint = QPushButton("接口设置…")
        btn_endpoint.setObjectName("Ghost")
        btn_endpoint.setToolTip("修改 Base URL / 模型 / 网络代理，或恢复官方默认")
        btn_clear = QPushButton("清除密钥")
        btn_clear.setObjectName("Ghost")
        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("Ghost")
        btn_ok = QPushButton("激活")
        btn_ok.setObjectName("Primary")
        row.addWidget(btn_endpoint)
        row.addStretch(1)
        row.addWidget(btn_clear)
        row.addWidget(btn_cancel)
        row.addWidget(btn_ok)
        box.addLayout(row)

        def refresh_label() -> None:
            endpoint_lbl.setText(
                f"验证接口：GET {{Base URL}}{api.probe_path}（鉴权 {api.auth}）\n"
                f"当前接口：{image_ai.api_base_url(key)} · 模型 {image_ai.api_model(key)}")

        def do_endpoint() -> None:
            if open_endpoint_dialog(dlg, key):
                refresh_label()
                self._refresh_image_ai_card()

        def do_clear() -> None:
            ok_c, msg_c = image_ai.deactivate_api(key)
            self.mw.status_message(msg_c if ok_c else f"清除失败：{msg_c}")
            dlg.accept()

        def do_activate() -> None:
            secret = edit.text().strip()
            if not secret:
                QMessageBox.information(dlg, "缺少 API 密钥", "请先粘贴 API 密钥。")
                return
            res = run_api_activation(dlg, self.mw, key, secret,
                                     base_url=image_ai.api_base_url(key),
                                     model=image_ai.api_model(key))
            if res.get("saved"):
                edit.clear()
                dlg.accept()
            else:
                refresh_label()

        btn_endpoint.clicked.connect(do_endpoint)
        btn_clear.clicked.connect(do_clear)
        btn_cancel.clicked.connect(dlg.reject)
        btn_ok.clicked.connect(do_activate)
        dlg.exec()
        self._refresh_image_ai_card()
        self.mw.page_ai.refresh()

    def _download_local_model(self, key: str) -> None:
        model = model_download.get(key)
        if not model:
            return
        check = model_download.hardware_check(key)
        lines = [
            f"{model.label}：{model.components_text}",
            f"最低运行模型配置：{model.min_config_text}",
            f"项目总运行配置提示：{model.total_config_text}",
            check.get("detail", ""),
        ] + ["⚠ " + w for w in (check.get("warnings") or [])]
        if model_download.is_installed(key):
            QMessageBox.information(self, "本地 YL 模型",
                                    "\n".join(lines + ["当前状态：已安装并校验通过"]))
            return
        if not QMessageBox.question(
                self, "本地 YL 模型配置提示", "\n".join(x for x in lines if x),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes if check.get("ok") else QMessageBox.StandardButton.No
        ) == QMessageBox.StandardButton.Yes:
            return
        from .model_download_dialog import start_local_model_download
        start_local_model_download(self, self.mw, key)
        self._refresh_image_ai_card()

    def _refresh_image_ai_card(self) -> None:
        """刷新设置页「作图 AI 配置」卡片内容。"""
        body = getattr(self, "image_ai_body", None)
        if body is None:
            return
        clear_layout(body)
        for key, info in image_ai.api_status().items():
            row = QHBoxLayout()
            row.setSpacing(T.SPACE_S)
            row.addWidget(label(f"{info['label']}（{info['provider']} 接口）", "Muted"))
            row.addWidget(label(str(info["masked"]), "Muted2"), 1)
            pill = Pill("已激活" if info["activated"] else "未激活",
                        "ok" if info["activated"] else "warn")
            row.addWidget(pill)
            btn = QPushButton("设置密钥…")
            btn.setObjectName("Ghost")
            btn.clicked.connect(lambda _=False, k=key: self._edit_api_key(k))
            row.addWidget(btn)
            body.addLayout(row)
        for key, info in image_ai.local_status().items():
            row = QHBoxLayout()
            row.setSpacing(T.SPACE_S)
            local_text = f"{info['label']}（{info['components']}）"
            local_lb = label(local_text, "Muted", wrap=True)
            local_lb.setToolTip(local_text)
            row.addWidget(local_lb)
            row.addWidget(label(str(info.get("note") or ""), "Muted2"), 1)
            pill = Pill("已安装" if info["installed"] else "未安装",
                        "ok" if info["installed"] else "warn")
            row.addWidget(pill)
            btn = QPushButton("已安装" if info["installed"] else "一键下载")
            btn.setObjectName("Ghost")
            btn.setEnabled(not info["installed"])
            btn.clicked.connect(lambda _=False, k=key: self._download_local_model(k))
            row.addWidget(btn)
            body.addLayout(row)
        self._check_analysis_ai(silent=True)

    def _install(self, task: str) -> None:
        from ..core import model_install
        if task == "repair":
            ok = model_install.extract_emap(verbose=True)
            # 体积不足的文件直接重下
            from ..core import models as m
            for item in m.MODEL_ITEMS:
                if item.path.exists() and not m.is_installed(item):
                    item.path.unlink(missing_ok=True)
            self._reload_engine()
            QMessageBox.information(self, "修复完成",
                                    "模型已整理完毕。" if ok or self.mw.engine.status.swap_ready
                                    else "还有模型文件不完整，请重新运行安装程序修复（无需联网下载）。")
            return
        if task == "restore":
            from ..core import model_install, models as m
            item = m.item_by_key("gfpgan")
            if item is not None and not m.is_installed(item):
                self._start_worker("restore_download", item)
                return
            self._start_worker("restore")
        else:
            self._start_worker("swap")

    def _start_worker(self, task: str) -> None:
        from PySide6.QtWidgets import QProgressDialog
        if self._worker and self._worker.isRunning():
            return
        dlg = QProgressDialog("准备校验…", "取消", 0, 100, self)
        dlg.setWindowTitle("正在校验随包模型")
        dlg.setMinimumWidth(420)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        self._dlg = dlg

        w = _ModelWorker(task, self)
        self._worker = w

        def on_progress(label_text: str, pct: float, done: float, total: float) -> None:
            dlg.setLabelText(f"{label_text}　{pct:.0f}%　{done:.0f}/{total:.0f} MB")

        def on_done(ok: bool, msg: str) -> None:
            # 先关掉进度窗，再弹结果；避免用户看到两个窗口叠在一起，
            # 也避免旧进度窗只能点取消/X 才能消失。
            if getattr(self, "_dlg", None) is dlg:
                self._dlg = None
                dlg.reset()
                dlg.close()
                dlg.deleteLater()
            self._worker = None
            self._reload_engine()
            self.refresh()
            if ok:
                QMessageBox.information(self, "校验完成", msg)
            else:
                box = QMessageBox(self)
                box.setWindowTitle("校验未通过")
                box.setIcon(QMessageBox.Icon.Warning)
                box.setText(display_text(msg))
                btn_repair = box.addButton("一键补齐", QMessageBox.ButtonRole.AcceptRole)
                box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
                box.exec()
                if box.clickedButton() is btn_repair:
                    try:
                        from .model_center import ModelCenterDialog
                        center_dlg = ModelCenterDialog(self.mw, self)
                        center_dlg._check_bundled_models()
                        center_dlg.exec()
                    except Exception as exc:
                        note_swallowed('app/ui/pages_extra.py:on_done', exc)

        w.progress.connect(on_progress)
        w.done.connect(on_done)
        dlg.canceled.connect(w.cancel)
        w.start()
        dlg.show()

    # ------------------------------------------------------------------
    def reset_scroll(self) -> None:
        """进入设置页时回到顶部，避免停在页面中部。"""
        area = getattr(self, "area", None)
        if area is not None:
            try:
                area.verticalScrollBar().setValue(0)
            except Exception as exc:
                note_swallowed('app/ui/pages_extra.py:1980 SettingsPage.reset_scroll', exc)

    def run_check(self) -> None:
        from ..core import envcheck
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            checks = envcheck.collect()
        finally:
            QApplication.restoreOverrideCursor()
        path = envcheck.write_report(checks)
        for c in checks:
            if c.title == "摄像头":
                self._cam_cache = c.value
        dlg = _CheckDialog(checks, path, self)
        dlg.exec()
        self.refresh()

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        clear_layout(self.status_body)
        st = self.mw.engine.status
        # 人脸合成工具状态（独立入口卡片）
        try:
            if st.swap_ready:
                self.face_tool_pill.set_kind("ok", "已安装可用")
                self.btn_face_install.setEnabled(False)
                self.btn_face_install.setText("已安装")
                self.face_tool_hint.setText(
                    f"人脸合成引擎已就绪（{st.backend}）。AI 换脸 / AR 手动合成 / 虚拟摄像头可直接使用。")
            else:
                self.face_tool_pill.set_kind("warn", "未安装 / 不完整")
                self.btn_face_install.setEnabled(True)
                self.btn_face_install.setText("检查随包模型")
                self.face_tool_hint.setText(
                    (st.detail or st.reason or "缺少换脸模型") +
                    "　点「检查随包模型」重新校验；仍缺失请重新运行安装程序修复。")
            self.face_tool_hint.setStyleSheet(
                "color:#F0A33A;" if not st.swap_ready else "color:#8B99AC;")
        except Exception as exc:
            note_swallowed('app/ui/pages_extra.py:2019 SettingsPage.refresh', exc)
        self._row(self.status_body, "人脸合成引擎",
                  f"{st.label} · {st.backend}", "ok" if st.swap_ready else "danger")
        self._row(self.status_body, "换脸功能", "可用" if st.swap_ready else "暂不可用",
                  "ok" if st.swap_ready else "warn")
        # v6.0.0：刷新作图 AI 配置卡片（基础分析 AI / API 密钥 / 本地模型）
        try:
            self._refresh_image_ai_card()
        except Exception as exc:
            note_swallowed('app/ui/pages_extra.py:2028 SettingsPage.refresh', exc)
        if not st.swap_ready:
            hint = label(display_text(st.detail or st.reason or "请在下方检查随包模型"), "Muted2", wrap=True)
            self.status_body.addWidget(hint)
        self._row(self.status_body, "运算方式",
                  "显卡加速（速度更快）" if "CUDA" in st.provider else "CPU 软件运算（可用，速度较慢）")

        # 模型清单
        from ..core import models as m
        clear_layout(self.model_body)
        rows = m.inventory()
        for row in rows:
            h = QHBoxLayout()
            h.setSpacing(8)
            name = label(f"{row['name']}", "Muted")
            name.setFixedWidth(78)
            h.addWidget(name)
            desc = label(row["desc"], "Muted2")
            h.addWidget(desc, 1)
            if row["ready"]:
                size = "0.2 MB" if row["size_mb"] < 1 else f"{row['size_mb']:.0f} MB"
                h.addWidget(Pill(f"已安装 {size}", "ok"))
            else:
                need = "必需" if row["required"] else "可选"
                h.addWidget(Pill(f"未安装 · {need}", "warn" if row["required"] else "muted"))
            h.addWidget(Pill(str(row.get("version") or "v1"), "muted"))
            self.model_body.addLayout(h)
        self._refresh_version_table(rows)

        ready = m.swap_stack_ready()
        missing = m.missing_required()
        restore_ready = m.is_installed(m.item_by_key("gfpgan"))
        self.btn_install.setEnabled(not ready)
        self.btn_install.setText("换脸模型已就绪" if ready else
                                 f"检查随包模型（缺失 {len(missing)} 项）")
        self.btn_install.setToolTip(
            "随包模型已内置；这里只校验完整性。缺失时请重新运行安装程序修复，无需联网下载。")
        self.btn_restore.setEnabled(not restore_ready)
        self.btn_restore.setText("人脸修复已就绪" if restore_ready else "检查人脸修复")
        self.btn_restore.setToolTip(
            "人脸修复模型随安装包内置；缺失时请重新运行安装程序修复。")
        self.model_hint.setText(
            "换脸需要“人脸定位 / 人脸特征 / 换脸推理”三件套；人脸修复用于让合成后的五官更清晰，可选。"
            "模型随安装包内置，不需要首次下载。"
            if not ready else
            "换脸所需模型已齐全，可以直接在合成工作区生成预览。")

        # 电脑能力（全部走非阻塞快照：gpu.probe() 首次会跑子进程，切页会卡住）
        clear_layout(self.device_body)
        info = gpu.snapshot()
        if info.get("gpu_name") == "检测中…":
            self._row(self.device_body, "显卡", "正在检测…（完成后自动刷新，不影响使用）")
        else:
            self._row(self.device_body, "显卡",
                      info.get("gpu_name") or "未检测到独立显卡（不影响使用）")
        if info.get("vram_gb"):
            self._row(self.device_body, "显存", f"{info['vram_gb']} GB")
        # hardware.detect() 内部会调 gpu.probe()（跑子进程）：设备未探测完成时
        # 先不调，避免切到设置页时卡住，改为稍后自动补刷。
        rec = None
        if gpu.ready():
            try:
                rec = hardware.recommendation(bool(settings.get("ai_api_key", "")))
            except Exception:
                rec = None
        raw_provider = str(settings.get("ai_provider", "auto")).lower()
        if rec is not None:
            if raw_provider == "auto":
                used = f"自动 → {rec.provider_label}"
                if rec.needs_cloud_key:
                    used += "（未配置 API Key，暂用本机）"
            else:
                used = "手动 → " + ("云端 API" if raw_provider == "cloud" else "本机模型")
            self._row(self.device_body, "AI 方案", f"{rec.title} · {rec.profile.tier_label}配置")
            self._row(self.device_body, "当前使用", used)
            self._row(self.device_body, "硬件依据", rec.profile.summary)
        else:
            self._row(self.device_body, "AI 方案", "正在检测硬件…（完成后自动刷新）")
        self._row(self.device_body, "系统", f"Windows · Python {__import__('sys').version.split()[0]}")
        self._row(self.device_body, "音轨保留",
                  "支持（已检测到 ffmpeg）" if info.get("ffmpeg") else
                  "暂不支持：未安装 ffmpeg，导出视频为无声")
        self._row(self.device_body, "摄像头", self._camera_hint())

        jobs = self.mw.jobs.health()
        self._row(self.device_body, "任务执行",
                  f"严格单任务 · 运行 {jobs['active']}/1 · 排队 {jobs['queued']}"
                  + (" · 显存紧张，暂停启动" if jobs.get("pressure") else ""))
        mon = jobs.get("monitor") or {}
        if mon.get("available"):
            self._row(self.device_body, "显存监控",
                      f"空闲 {float(mon.get('free_mb') or 0):.0f} / "
                      f"总 {float(mon.get('total_mb') or 0):.0f} MB · 峰值已用 "
                      f"{float(mon.get('peak_used_mb') or 0):.0f} MB")
        else:
            self._row(self.device_body, "显存监控", "CPU 模式，不监控显存")
        self.spin_vram_reserve.blockSignals(True)
        self.spin_vram_reserve.setValue(int(settings.get("vram_reserve_mb", 512)))
        self.spin_vram_reserve.blockSignals(False)
        # 设备探测在后台进行：未就绪时补刷一次（最多 3 次），避免用户看到“检测中”
        if not gpu.ready() and getattr(self, "_gpu_refresh_tries", 0) < 3:
            self._gpu_refresh_tries = getattr(self, "_gpu_refresh_tries", 0) + 1
            QTimer.singleShot(1500, self.refresh)
        self._refresh_health()

        # 目录
        clear_layout(self.path_body)
        for key, path in (("项目文件", str(self.mw.project.root) if self.mw.project else "还没有打开项目"),
                          ("模型文件夹", str(MODELS_DIR)),
                          ("输出文件夹", str(settings.get("output_dir", OUTPUTS_DIR))),
                          ("日志文件夹", str(LOGS_DIR))):
            h = self._row(self.path_body, key, path)
            btn = QPushButton("打开")
            btn.setFixedWidth(64)
            btn.clicked.connect(lambda _=False, p=path: self.mw.open_path(p))
            h.addWidget(btn)

        # 缓存（页面级 TTL，避免切页时重复遍历目录）
        from ..core import cache
        now = time.monotonic()
        cached = getattr(self, "_cache_info", None)
        if cached is not None and now - float(getattr(self, "_cache_at", 0.0)) < 15.0:
            info_cache = cached
        else:
            info_cache = cache.scan()
            self._cache_info = info_cache
            self._cache_at = now
        self.cache_hint.setText(f"临时文件 {info_cache.get('files', 0)} 个，"
                                f"共 {float(info_cache.get('mb', 0)):.1f} MB；"
                                "超过 30 天的会在启动时自动清理（示例素材不会删）")
        # 中间产物开关回填（blockSignals 防止回填触发保存）
        self.chk_artifacts_clean.blockSignals(True)
        self.chk_artifacts_clean.setChecked(bool(settings.get("artifacts_clean", True)))
        self.chk_artifacts_clean.blockSignals(False)
        self.chk_artifacts_clean_on_exit.blockSignals(True)
        self.chk_artifacts_clean_on_exit.setChecked(
            bool(settings.get("artifacts_clean_on_exit", True)))
        self.chk_artifacts_clean_on_exit.blockSignals(False)

        # 技术支持
        clear_layout(self.debug_body)
        self._row(self.debug_body, "引擎代号", st.backend, width=80)
        self._row(self.debug_body, "运算组件", st.provider or "不可用", width=80)
        self._row(self.debug_body, "检测后端", self.mw.detector.backend, width=80)
        try:
            from ..core import model_manager as mm
            fb = mm.last_provider_fallback
            if fb:
                actual = "、".join(fb.get("actual") or []) or "未知"
                self._row(self.debug_body, "推理降级",
                          f"{actual} · {fb.get('reason', '')}", width=80, kind="warn")
        except Exception as exc:
            note_swallowed('app/ui/pages_extra.py:2180 SettingsPage.refresh', exc)
        if st.detail:
            self._row(self.debug_body, "附加说明", st.detail, width=80)

    def _camera_hint(self) -> str:
        cached = getattr(self, "_cam_cache", None)
        if cached:
            return cached
        return "点右上“运行环境自检”查看摄像头状态"

    # ------------------------------------------------------------------
    def _refresh_version_table(self, rows: list[dict]) -> None:
        from ..core import model_manager
        clear_layout(self.version_grid)
        self.version_combos = {}
        self.version_buttons = {}
        heads = ("模型", "当前", "SHA256", "热更换", "切换到", "")
        for col, text in enumerate(heads):
            self.version_grid.addWidget(label(text, "Muted2"), 0, col)
        for r, row in enumerate(rows, start=1):
            key = row["key"]
            self.version_grid.addWidget(label(row["name"], "Muted"), r, 0)
            self.version_grid.addWidget(Pill(str(row.get("version") or "v1"), "ok"), r, 1)
            sha = str(row.get("sha256_short") or "未记录")
            lab = label(sha, "Muted2")
            lab.setToolTip(str(row.get("sha256") or "清单未记录 SHA256"))
            self.version_grid.addWidget(lab, r, 2)
            self.version_grid.addWidget(
                Pill("可热更换" if row.get("hot_swap") else "固定",
                     "ok" if row.get("hot_swap") else "muted"), r, 3)
            combo = QComboBox()
            combo.setFixedWidth(110)
            for v in row.get("versions") or []:
                combo.addItem(str(v.get("version")), str(v.get("version")))
            idx = combo.findData(str(row.get("version") or "v1"))
            if idx >= 0:
                combo.setCurrentIndex(idx)
            combo.setEnabled(not row.get("blocked"))
            if row.get("blocked"):
                combo.setToolTip(str(row.get("block_reason") or "许可限制"))
            self.version_combos[key] = combo
            self.version_grid.addWidget(combo, r, 4)
            btn = QPushButton("热更换")
            btn.setFixedWidth(82)
            can_swap = bool(row.get("hot_swap") and combo.count() > 1
                            and not row.get("blocked"))
            btn.setEnabled(can_swap)
            btn.setToolTip(str(row.get("block_reason")) if row.get("blocked") else
                           ("只切换该模型，不重启程序；失败会自动回滚"
                            if can_swap else "当前只有一个版本，或该模型不支持热更换"))
            btn.clicked.connect(lambda _=False, k=key: self._swap_version(k))
            self.version_buttons[key] = btn
            self.version_grid.addWidget(btn, r, 5)
        self.version_grid.setColumnStretch(2, 1)
        hist = model_manager.manager.history(1)
        if self._version_worker and self._version_worker.isRunning():
            self.version_status.setText("正在热更换模型，请稍候…界面不会重启。")
        elif hist:
            last = hist[-1]
            self.version_status.setText(
                f"最近事件：{last.get('time', '')} {last.get('status', '')} "
                f"{last.get('model', '')} {last.get('from', '')}→{last.get('to', '')}；"
                f"{last.get('message', '')}")
        else:
            self.version_status.setText(
                "尚无热更换事件。选择版本后点“热更换”，当前可用版本与 SHA256 如上。")
        self._set_version_busy(bool(self._version_worker and self._version_worker.isRunning()))

    def _set_version_busy(self, busy: bool) -> None:
        for combo in self.version_combos.values():
            combo.setEnabled(not busy)
        for key, btn in self.version_buttons.items():
            if busy:
                btn.setEnabled(False)
            else:
                row = next((x for x in models.inventory() if x["key"] == key), None)
                btn.setEnabled(bool(row and row.get("hot_swap") and not row.get("blocked")
                                    and (self.version_combos.get(key).count() > 1
                                         if self.version_combos.get(key) else False)))
                combo = self.version_combos.get(key)
                if combo:
                    combo.setEnabled(bool(row and not row.get("blocked")))

    def _swap_version(self, key: str) -> None:
        if self._version_worker and self._version_worker.isRunning():
            return
        combo = self.version_combos.get(key)
        if combo is None:
            return
        version = str(combo.currentData() or combo.currentText())
        self._set_version_busy(True)
        self.version_status.setText(f"正在热更换 {key} → {version}…加载完成后自动刷新。")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        w = _VersionWorker(self.mw.engine, key, version, self)
        self._version_worker = w

        def on_done(res: dict) -> None:
            # done 是排队信号：旧线程的回调可能晚于新任务启动才送达。
            # 旧回调不得清掉新 worker、提前解除忙碌或覆盖新一轮状态。
            if self._version_worker is not w:
                return
            QApplication.restoreOverrideCursor()
            self._version_worker = None
            self._set_version_busy(False)
            self.refresh()
            self.mw._update_engine_pills()
            if res.get("ok"):
                self.mw.status_message(str(res.get("message") or "模型版本已切换"))
                QMessageBox.information(self, "模型版本", str(res.get("message") or "已切换"))
            else:
                self.mw.status_message("模型热更换失败，已回滚")
                QMessageBox.warning(
                    self, "模型版本",
                    "热更换失败，已回滚。\n\n" + str(res.get("message") or res.get("error") or ""))

        w.done.connect(on_done)
        w.start()

    def _open_version_log(self) -> None:
        from ..core.paths import LOGS_DIR
        path = LOGS_DIR / "model_versions.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)
        self.mw.open_path(str(path))

    # ------------------------------------------------------------------
    def _import_model(self) -> None:
        """导入本地 ONNX：识别模型族 → 后台登记+校验 → 成功后切换版本。"""
        from ..core import restore_models, swap_models
        path, _ = QFileDialog.getOpenFileName(
            self, "导入 ONNX 模型", str(MODELS_DIR), "ONNX 模型 (*.onnx)")
        if not path:
            return
        name = Path(path).name
        swap_spec = swap_models.spec_for(name)
        restore_spec = restore_models.spec_for(name)
        key = "inswapper"
        if restore_spec and not swap_spec:
            key = "gfpgan"
        elif swap_spec and not restore_spec:
            key = "inswapper"
        else:
            box = QMessageBox(self)
            box.setWindowTitle("导入模型")
            box.setText(f"要登记成哪类模型？\n\n{name}\n\n"
                        "换脸模型：把来源脸换到目标脸；修复模型：提升人脸清晰度。")
            b_swap = box.addButton("换脸模型", QMessageBox.ButtonRole.AcceptRole)
            b_restore = box.addButton("修复模型", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is b_restore:
                key = "gfpgan"
            elif box.clickedButton() is not b_swap:
                return
        if self._import_worker and self._import_worker.isRunning():
            QMessageBox.information(self, "导入模型", "上一个导入还在进行中，请稍候。")
            return
        self.btn_import.setEnabled(False)
        self.btn_import.setText("导入中…")
        self.model_hint.setText(f"正在导入 {name}：计算哈希、登记版本并校验会话…")
        w = _ImportWorker(self.mw.engine, path, key, self)
        self._import_worker = w

        def on_done(res: dict) -> None:
            self.btn_import.setEnabled(True)
            self.btn_import.setText("导入模型…")
            self._import_worker = None
            self.refresh()
            self.mw._update_engine_pills()
            if not res.get("ok"):
                QMessageBox.warning(self, "导入失败",
                                    str(res.get("message") or "未知错误"))
                return
            msg = str(res.get("message") or "已导入")
            if res.get("warning"):
                msg += "\n\n注意：" + str(res["warning"])
            if res.get("active"):
                msg += f"\n\n已切换为当前版本：{res['active']}（失败会自动回滚）"
            else:
                msg += "\n\n可在「模型版本」里手动热更换。"
            QMessageBox.information(self, "导入模型", msg)

        w.done.connect(on_done)
        w.start()


class _CacheScanWorker(QThread):
    """后台统计缓存占用：``cache.scan()`` 要遍历目录，不能跑在界面线程。"""

    done = Signal(dict)

    def run(self) -> None:
        try:
            info = cache.scan()
        except Exception:
            info = {}
        self.done.emit(dict(info or {}))


class _ModelWorker(QThread):
    """后台校验/下载随包模型，避免界面卡住。"""
    progress = Signal(str, float, float, float)
    done = Signal(bool, str)

    def __init__(self, task: str, parent=None) -> None:
        super().__init__(parent)
        self.task = task
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        from ..core import model_install, models
        try:
            if self.task == "restore_download":
                item = models.item_by_key("gfpgan")
                if item is None:
                    self.done.emit(False, "缺少人脸修复模型定义。")
                    return
                ok = model_install.download(
                    item.url, item.path, item.expect, item.name,
                    progress=self.progress.emit)
                if not ok:
                    self.done.emit(False, "人脸修复模型下载失败，请重新运行安装程序修复。")
                    return
                model_install.extract_emap()
                ok2 = model_install.verify_bundled_restore(self.progress.emit)
                self.done.emit(bool(ok2),
                                "人脸修复模型已就绪。" if ok2 else
                                "人脸修复模型仍不完整，请重新运行安装程序修复。")
                return
            if self.task == "restore":
                ok = model_install.verify_bundled_restore(self.progress.emit)
                msg = ("人脸修复模型已就绪。" if ok else
                       "随包人脸修复模型缺失或不完整，请重新运行安装程序修复（无需联网下载）。")
                self.done.emit(bool(ok), msg)
                return
            if self._cancel:
                self.done.emit(False, "已取消校验。")
                return
            failed = model_install.verify_bundled_swap(self.progress.emit)
            model_install.extract_emap()
            if failed:
                self.done.emit(False, "以下随包模型缺失或不完整：" + "、".join(failed) +
                               "。请重新运行安装程序修复（无需联网下载）。")
            elif models.swap_stack_ready():
                self.done.emit(True, "随包换脸模型校验通过，现在可以生成换脸预览了。")
            else:
                self.done.emit(False, "模型文件仍不完整，请重新运行安装程序修复。")
        except Exception as exc:
            self.done.emit(False, f"安装出现问题：{exc}")


class _VersionWorker(QThread):
    """后台热更换模型，避免加载 500MB 会话时冻结设置页。"""
    done = Signal(dict)

    def __init__(self, engine, key: str, version: str, parent=None) -> None:
        super().__init__(parent)
        self.engine = engine
        self.key = key
        self.version = version

    def run(self) -> None:
        try:
            res = self.engine.swap_model(self.key, self.version)
        except Exception as exc:
            res = {"ok": False, "rolled_back": True, "active": "",
                   "message": f"热更换失败，已回滚：{exc}", "error": str(exc)}
        self.done.emit(res)


class _ImportWorker(QThread):
    """后台导入本地 ONNX：算哈希 → 登记版本 → 会话校验 → 尝试切换。"""

    done = Signal(dict)

    def __init__(self, engine, path: str, key: str, parent=None) -> None:
        super().__init__(parent)
        self.engine = engine
        self.path = path
        self.key = key

    def run(self) -> None:
        from ..core import model_install
        try:
            res = model_install.register_local_model(self.path, self.key)
        except Exception as exc:
            res = {"ok": False, "message": f"导入失败：{exc}"}
        if res.get("ok"):
            try:
                swap = self.engine.swap_model(self.key, str(res.get("version")))
                if swap.get("ok"):
                    res["active"] = swap.get("active")
                else:
                    res["warning"] = (str(res.get("warning") or "")
                                      + f" 切换失败：{swap.get('message')}").strip()
            except Exception as exc:
                res["warning"] = (str(res.get("warning") or "")
                                  + f" 切换失败：{exc}").strip()
        self.done.emit(res)


class _CheckDialog(QDialog):
    """环境自检结果：逐条中文结论，可一键保存报告。"""

    def __init__(self, checks, report_path, parent=None) -> None:
        super().__init__(parent)
        from ..core import envcheck
        self.setWindowTitle("环境自检结果")
        self.resize(720, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(10)
        lay.addWidget(label(envcheck.summary_line(checks), "CardTitle", wrap=True))

        area = QScrollArea()
        area.setWidgetResizable(True)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setSpacing(8)
        for c in checks:
            row = QFrame()
            row.setObjectName("Card")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 8, 10, 8)
            tag = {"ok": ("正常", "ok"), "warn": ("注意", "warn"), "err": ("需处理", "err")}[c.level]
            rl.addWidget(Pill(tag[0], tag[1]))
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(label(f"{c.title}：{c.value}", "Muted", wrap=True))
            if c.advice:
                text.addWidget(label(c.advice, "Muted2", wrap=True))
            rl.addLayout(text, 1)
            bl.addWidget(row)
        bl.addStretch(1)
        area.setWidget(body)
        lay.addWidget(area, 1)

        btns = QHBoxLayout()
        btns.addWidget(label(f"报告已保存：{report_path}", "Muted2"))
        btns.addStretch(1)
        copy = QPushButton("复制结论")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(
            "\n".join(f"{c.title}：{c.value}" + (f"（{c.advice}）" if c.advice else "") for c in checks)))
        open_btn = QPushButton("打开报告")
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(report_path))))
        close = QPushButton("知道了")
        close.clicked.connect(self.accept)
        for b in (copy, open_btn, close):
            btns.addWidget(b)
        lay.addLayout(btns)
