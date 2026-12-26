"""AI 工作台面板（v6.3.2）：把 ``ai.workbench.Workbench`` 真正接到界面上。

作为 AI 页面内的第二种视图（``QStackedWidget`` 第二层），不另建割裂的独立页面；
原单任务流程的控件与自测断言保持不变。界面状态全部来自 ``Workbench.status()/report()``
与 Job 的真实字段，禁止虚假成功显示。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..ai.workbench import (CAP_GEN_IMAGE, CAP_GEN_VIDEO, CAP_LABELS, CAP_SWAP,
                            STAGE_LABELS, Workbench, WorkbenchError)
from ..ai.workbench_runner import submit_workbench
from ..core import task_status as TS
from ..core.paths import OUTPUTS_DIR
from . import layout_tokens as T
from .common import Card, label
from ..core.error_log import note_swallowed

IMAGE_FILTER = "图片 (*.jpg *.jpeg *.png *.webp *.bmp)"
VIDEO_FILTER = "视频 (*.mp4 *.mov *.mkv *.avi *.webm)"
MEDIA_FILTER = "媒体 (*.jpg *.jpeg *.png *.webp *.bmp *.mp4 *.mov *.mkv *.avi *.webm)"
SHOT_COLUMNS = ["镜头", "起止", "目标", "能力", "需求", "参数", "状态", "评分",
                "返工", "错误"]
CAP_CHOICES = [("auto", "自动识别"), (CAP_SWAP, CAP_LABELS[CAP_SWAP]),
               (CAP_GEN_IMAGE, CAP_LABELS[CAP_GEN_IMAGE]),
               (CAP_GEN_VIDEO, CAP_LABELS[CAP_GEN_VIDEO])]


class WorkbenchPanel(QWidget):
    """AI 工作台界面（依赖主窗口提供 ``jobs`` / ``status_message`` / ``open_path``）。"""

    def __init__(self, mw, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mw = mw
        self.bench: Workbench | None = None
        self.current_job_id: str = ""
        # 测试可注入假执行器/假分析器/假生成式服务（默认使用真实实现）
        self._executor_override = None
        self._analyzer_ref_override = None
        self._analyzer_target_override = None
        self._generative_override = None
        self._quality_override = None
        self.build()
        self._wire_jobs()
        self._restore_interrupted_workbench()

    def build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(T.PAGE_MARGIN_L, T.PAGE_MARGIN_T,
                                T.PAGE_MARGIN_R, T.PAGE_MARGIN_B)
        root.setSpacing(T.SPACE_S)
        head = QHBoxLayout()
        head.setSpacing(T.SPACE_S)
        head.addWidget(label("AI 工作台（多素材 / 多镜头 / 可续跑）", "CardTitle"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("项目名称")
        self.name_edit.setFixedWidth(180)
        head.addWidget(self.name_edit)
        self.btn_new = QPushButton("新建项目")
        self.btn_new.clicked.connect(lambda: self.new_project())
        self.btn_open = QPushButton("打开项目")
        self.btn_open.clicked.connect(self._pick_open_project)
        self.btn_save = QPushButton("保存项目")
        self.btn_save.clicked.connect(self.save_project)
        for b in (self.btn_new, self.btn_open, self.btn_save):
            b.setObjectName("Ghost")
            b.setFixedHeight(T.BTN_SECONDARY_H)
            head.addWidget(b)
        self.stage_label = QLabel("尚未创建项目")
        self.stage_label.setObjectName("PageSub")
        head.addWidget(self.stage_label, 1)
        self.project_label = QLabel("")
        self.project_label.setObjectName("Muted2")
        head.addWidget(self.project_label)
        root.addLayout(head)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(T.CARD_GAP)
        ref_card = Card("参考素材（照片 / 视频）")
        ref_btns = QHBoxLayout()
        ref_btns.setSpacing(6)
        self.btn_add_ref_img = QPushButton("导入参考照片")
        self.btn_add_ref_img.clicked.connect(lambda: self._pick_reference("image"))
        self.btn_add_ref_vid = QPushButton("导入参考视频")
        self.btn_add_ref_vid.clicked.connect(lambda: self._pick_reference("video"))
        for b in (self.btn_add_ref_img, self.btn_add_ref_vid):
            b.setFixedHeight(T.BTN_SECONDARY_H)
            ref_btns.addWidget(b)
        ref_card.box.addLayout(ref_btns)
        self.ref_list = QListWidget()
        self.ref_list.setMaximumHeight(96)
        self.ref_list.itemClicked.connect(self._on_material_selected)
        ref_card.box.addWidget(self.ref_list)
        ll.addWidget(ref_card)
        target_card = Card("目标素材（图片 / 视频）")
        target_btns = QHBoxLayout()
        target_btns.setSpacing(6)
        self.btn_add_tgt_img = QPushButton("导入目标图片")
        self.btn_add_tgt_img.clicked.connect(lambda: self._pick_target("image"))
        self.btn_add_tgt_vid = QPushButton("导入目标视频")
        self.btn_add_tgt_vid.clicked.connect(lambda: self._pick_target("video"))
        for b in (self.btn_add_tgt_img, self.btn_add_tgt_vid):
            b.setFixedHeight(T.BTN_SECONDARY_H)
            target_btns.addWidget(b)
        target_card.box.addLayout(target_btns)
        self.target_list = QListWidget()
        self.target_list.setMaximumHeight(96)
        self.target_list.itemClicked.connect(self._on_material_selected)
        target_card.box.addWidget(self.target_list)
        ll.addWidget(target_card)
        preview_card = Card("素材预览 / 分析")
        self.preview_label = QLabel("选择素材后在这里预览")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(96)
        self.preview_label.setObjectName("Muted2")
        preview_card.box.addWidget(self.preview_label)
        self.material_info = QLabel("")
        self.material_info.setObjectName("Muted2")
        self.material_info.setWordWrap(True)
        preview_card.box.addWidget(self.material_info)
        ll.addWidget(preview_card)
        ll.addStretch(1)
        splitter.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(T.CARD_GAP)
        need_card = Card("创作需求 / 方案生成")
        self.req_edit = QLineEdit()
        self.req_edit.setPlaceholderText("例如：自然换脸；或 用生成式图片把人物放到海边")
        need_card.box.addWidget(self.req_edit)
        need_row = QHBoxLayout()
        need_row.setSpacing(6)
        need_row.addWidget(label("执行能力", "Muted2"))
        self.cap_combo = QComboBox()
        for key, text in CAP_CHOICES:
            self.cap_combo.addItem(text, key)
        need_row.addWidget(self.cap_combo)
        need_row.addWidget(label("每镜头时长(s)", "Muted2"))
        self.shot_seconds = QDoubleSpinBox()
        self.shot_seconds.setRange(0.0, 600.0)
        self.shot_seconds.setSingleStep(1.0)
        self.shot_seconds.setDecimals(1)
        self.shot_seconds.setValue(0.0)
        self.shot_seconds.setToolTip("0 = 每个目标一段；>0 时按该秒数把视频拆成多个镜头")
        need_row.addWidget(self.shot_seconds)
        self.btn_plan = QPushButton("生成方案")
        self.btn_plan.setObjectName("Primary")
        self.btn_plan.setFixedHeight(T.BTN_SECONDARY_H)
        self.btn_plan.clicked.connect(self.plan)
        self.btn_confirm = QPushButton("确认方案")
        self.btn_confirm.setFixedHeight(T.BTN_SECONDARY_H)
        self.btn_confirm.clicked.connect(self.confirm)
        need_row.addWidget(self.btn_plan)
        need_row.addWidget(self.btn_confirm)
        need_row.addStretch(1)
        need_card.box.addLayout(need_row)
        self.plan_info = QLabel("导入素材并填写需求后点击「生成方案」")
        self.plan_info.setObjectName("Muted2")
        self.plan_info.setWordWrap(True)
        need_card.box.addWidget(self.plan_info)
        rl.addWidget(need_card)

        shots_card = Card("多镜头计划（选中一行可单独编辑 / 执行）")
        self.shots_table = QTableWidget(0, len(SHOT_COLUMNS))
        self.shots_table.setHorizontalHeaderLabels(SHOT_COLUMNS)
        self.shots_table.verticalHeader().setVisible(False)
        self.shots_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.shots_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.shots_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.shots_table.setMinimumHeight(120)
        self.shots_table.itemSelectionChanged.connect(self._load_shot_editor)
        shots_card.box.addWidget(self.shots_table)
        edit_row = QHBoxLayout()
        edit_row.setSpacing(6)
        self.shot_name_edit = QLineEdit()
        self.shot_name_edit.setPlaceholderText("镜头名称")
        self.shot_name_edit.setFixedWidth(110)
        edit_row.addWidget(self.shot_name_edit)
        self.shot_req_edit = QLineEdit()
        self.shot_req_edit.setPlaceholderText("该镜头独立需求")
        edit_row.addWidget(self.shot_req_edit, 1)
        self.shot_cap_combo = QComboBox()
        for key, text in CAP_CHOICES[1:]:
            self.shot_cap_combo.addItem(text, key)
        edit_row.addWidget(self.shot_cap_combo)
        edit_row.addWidget(label("阈值", "Muted2"))
        self.shot_threshold = QDoubleSpinBox()
        self.shot_threshold.setRange(0.20, 0.90)
        self.shot_threshold.setSingleStep(0.05)
        self.shot_threshold.setValue(0.45)
        edit_row.addWidget(self.shot_threshold)
        self.shot_restore = QCheckBox("修复")
        edit_row.addWidget(self.shot_restore)
        self.btn_apply_shot = QPushButton("应用修改")
        self.btn_apply_shot.setFixedHeight(T.BTN_SECONDARY_H)
        self.btn_apply_shot.clicked.connect(self.apply_shot_edit)
        edit_row.addWidget(self.btn_apply_shot)
        shots_card.box.addLayout(edit_row)
        ops_row = QHBoxLayout()
        ops_row.setSpacing(6)
        self.split_frame = QDoubleSpinBox()
        self.split_frame.setRange(0.0, 1e7)
        self.split_frame.setDecimals(0)
        self.split_frame.setPrefix("拆分帧 ")
        self.split_frame.setFixedWidth(110)
        ops_row.addWidget(self.split_frame)
        self.btn_split = QPushButton("拆分")
        self.btn_split.clicked.connect(self.split_selected)
        self.btn_merge = QPushButton("合并下一镜头")
        self.btn_merge.clicked.connect(self.merge_selected)
        self.btn_up = QPushButton("上移")
        self.btn_up.clicked.connect(lambda: self.move_selected(-1))
        self.btn_down = QPushButton("下移")
        self.btn_down.clicked.connect(lambda: self.move_selected(+1))
        self.btn_exec_shot = QPushButton("单镜头执行")
        self.btn_exec_shot.clicked.connect(self.reexecute_selected)
        self.btn_reeval = QPushButton("质量复评")
        self.btn_reeval.clicked.connect(self.reevaluate_selected)
        self.btn_rework = QPushButton("单镜头返工")
        self.btn_rework.clicked.connect(self.rework_selected)
        for b in (self.btn_split, self.btn_merge, self.btn_up, self.btn_down,
                  self.btn_exec_shot, self.btn_reeval, self.btn_rework):
            b.setFixedHeight(T.BTN_SECONDARY_H)
            ops_row.addWidget(b)
        ops_row.addStretch(1)
        shots_card.box.addLayout(ops_row)
        rl.addWidget(shots_card, 1)
        run_card = Card("任务执行 / 交付")
        run_row = QHBoxLayout()
        run_row.setSpacing(6)
        self.btn_run = QPushButton("开始执行（进入任务队列）")
        self.btn_run.setObjectName("Primary")
        self.btn_run.setFixedHeight(T.BTN_PRIMARY_H)
        self.btn_run.clicked.connect(self.run_task)
        self.btn_cancel = QPushButton("取消任务")
        self.btn_cancel.setFixedHeight(T.BTN_SECONDARY_H)
        self.btn_cancel.clicked.connect(self.cancel_task)
        self.btn_resume = QPushButton("继续未完成")
        self.btn_resume.setFixedHeight(T.BTN_SECONDARY_H)
        self.btn_resume.clicked.connect(self.resume_task)
        self.btn_replan = QPushButton("重新规划失败镜头")
        self.btn_replan.setFixedHeight(T.BTN_SECONDARY_H)
        self.btn_replan.clicked.connect(self.replan_failed)
        self.btn_deliver = QPushButton("导出最终结果")
        self.btn_deliver.setFixedHeight(T.BTN_SECONDARY_H)
        self.btn_deliver.clicked.connect(self.deliver)
        self.btn_open_out = QPushButton("打开输出")
        self.btn_open_out.setObjectName("Ghost")
        self.btn_open_out.setFixedHeight(T.BTN_SECONDARY_H)
        self.btn_open_out.clicked.connect(self._open_output)
        for b in (self.btn_run, self.btn_cancel, self.btn_resume, self.btn_replan,
                  self.btn_deliver, self.btn_open_out):
            run_row.addWidget(b)
        run_row.addStretch(1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setFixedWidth(140)
        run_row.addWidget(self.bar)
        run_card.box.addLayout(run_row)
        self.status_detail = QLabel("尚未执行")
        self.status_detail.setObjectName("PageSub")
        self.status_detail.setWordWrap(True)
        run_card.box.addWidget(self.status_detail)
        self.report_view = QPlainTextEdit()
        self.report_view.setReadOnly(True)
        self.report_view.setMaximumHeight(110)
        self.report_view.setPlaceholderText("任务报告（质量 / 返工 / 失败原因 / 交付结果）")
        run_card.box.addWidget(self.report_view)
        rl.addWidget(run_card)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([300, 760])
        root.addWidget(splitter, 1)

    # ------------------------------------------------------------------
    # 与统一任务中心同步
    # ------------------------------------------------------------------
    def _wire_jobs(self) -> None:
        jobs = getattr(self.mw, "jobs", None)
        if jobs is None:
            return
        try:
            jobs.changed.connect(self._on_jobs_changed)
        except Exception as exc:
            note_swallowed('app/ui/workbench_panel.py:296 WorkbenchPanel._wire_jobs', exc)

    def _restore_interrupted_workbench(self) -> None:
        """Reopen the latest interrupted Workbench project without auto-running it."""
        jobs = getattr(getattr(self.mw, "jobs", None), "jobs", [])
        interrupted = next((job for job in reversed(jobs)
                            if job.kind == "ai_workbench"
                            and TS.normalize(job.status) == TS.INTERRUPTED), None)
        if interrupted is None:
            return
        path = str(interrupted.payload.get("project") or "")
        expected_id = str(interrupted.payload.get("project_id") or "")
        if not path or not Path(path).is_file():
            self.current_job_id = interrupted.id
            self._notify(f"工作台任务 {interrupted.id} 已中断，但项目文件不存在：{path or '未记录'}",
                         level="error")
            return
        if not self.open_project(path):
            self.current_job_id = interrupted.id
            return
        if expected_id and self.bench.project_id != expected_id:
            self.current_job_id = ""
            self._notify(
                f"中断任务项目 ID 不一致（任务 {expected_id} / 文件 {self.bench.project_id}）；"
                "为避免恢复错误项目，未绑定该任务。", level="error")
            return
        self.current_job_id = interrupted.id
        self.refresh()
        self._notify(f"已恢复中断的工作台项目：{self.bench.name}；"
                     "已完成镜头已保留，可核对后点「继续未完成」")

    def _current_job(self):
        jobs = getattr(self.mw, "jobs", None)
        if jobs is None or not self.current_job_id:
            return None
        return next((j for j in jobs.jobs if j.id == self.current_job_id), None)

    def _on_jobs_changed(self) -> None:
        self._sync_job_controls()
        job = self._current_job()
        if job is None:
            return
        if not self.isVisible():
            return
        self._sync_job_ui(job)

    def _sync_job_ui(self, job) -> None:
        """只显示 Job 的真实进度/状态；任务结束时再按 Workbench 真实状态刷新。"""
        self.bar.setValue(int(job.progress or 0))
        self.status_detail.setText(f"[{job.status}] {job.message or ''}".strip())
        if job.status in TS.TERMINAL:
            self.refresh()

    def _sync_job_controls(self) -> None:
        """Prevent UI edits from racing a worker's per-shot project checkpoints."""
        if not hasattr(self, "btn_run"):
            return
        busy = self._job_busy()
        for name in ("btn_new", "btn_open", "btn_plan", "btn_confirm", "btn_apply_shot",
                     "btn_split", "btn_merge", "btn_exec_shot", "btn_reeval",
                     "btn_rework", "btn_resume", "btn_replan", "btn_deliver"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(not busy)
        self.name_edit.setEnabled(not busy)
        if busy:
            self.btn_run.setEnabled(False)
        # Saving is safe: Workbench serializes a lock-protected snapshot. Cancel is
        # available for queue/running jobs and is delegated to JobScheduler.
        self.btn_save.setEnabled(self.bench is not None)
        self.btn_cancel.setEnabled(busy)

    @staticmethod
    def _fmt_range(shot) -> str:
        if shot.kind != "video":
            return "图片"
        return f"{int(shot.start_frame)}–{int(shot.end_frame)}"

    @staticmethod
    def _fmt_params(shot) -> str:
        p = shot.params or {}
        bits = []
        if "threshold" in p:
            bits.append(f"阈值 {p.get('threshold')}")
        if p.get("restore"):
            bits.append("修复")
        return " / ".join(bits) or "—"

    def _notify(self, text: str, level: str = "info") -> None:
        self.status_detail.setText(str(text))
        fn = getattr(self.mw, "status_message", None)
        if callable(fn):
            try:
                fn(str(text))
            except Exception as exc:
                note_swallowed('app/ui/workbench_panel.py:342 WorkbenchPanel._notify', exc)
        if level == "error":
            self.report_view.setPlainText(str(text))

    # ------------------------------------------------------------------
    # 项目：新建 / 打开 / 保存 / 绑定
    # ------------------------------------------------------------------
    def _bench_kwargs(self) -> dict:
        kw: dict = {}
        if self._executor_override is not None:
            kw["executor"] = self._executor_override
        if self._analyzer_ref_override is not None:
            kw["analyzer_ref"] = self._analyzer_ref_override
        if self._analyzer_target_override is not None:
            kw["analyzer_target"] = self._analyzer_target_override
        if self._generative_override is not None:
            kw["generative_service"] = self._generative_override
        if self._quality_override is not None:
            kw["quality_fn"] = self._quality_override
        return kw

    def new_project(self, name: str = "", out_dir: str | Path | None = None) -> Workbench:
        """新建项目并绑定到界面（默认输出目录 OUTPUTS_DIR/Workbench/<id>）。"""
        bench = Workbench.create(out_dir or OUTPUTS_DIR, name=name or "未命名项目",
                                 **self._bench_kwargs())
        if not out_dir:
            bench.out_dir = OUTPUTS_DIR / "Workbench" / bench.project_id
        bench.out_dir.mkdir(parents=True, exist_ok=True)
        self.bind(bench)
        self._notify(f"已新建项目：{bench.name}（{bench.project_id}）")
        return bench

    def bind(self, bench: Workbench) -> None:
        self.bench = bench
        self.current_job_id = ""
        self.bar.setValue(0)
        self.refresh()

    def open_project(self, path: str | Path, shot_id: str = "") -> bool:
        """打开项目文件；损坏时给出明确错误（不崩溃、不覆盖原文件）。"""
        obj, err = Workbench.load_checked(path, **self._bench_kwargs())
        if obj is None:
            self._notify(err, level="error")
            try:
                QMessageBox.warning(self, "无法打开项目", err)
            except Exception as exc:
                note_swallowed('app/ui/workbench_panel.py:388 WorkbenchPanel.open_project', exc)
            return False
        recovery_error = ""
        if obj.recovery_notes:
            try:
                obj.save()
            except WorkbenchError as exc:
                recovery_error = str(exc)
        self.bind(obj)
        self._notify(f"已打开项目：{obj.name}（{obj.project_id}）")
        if recovery_error:
            self._notify(f"项目已读取但恢复状态无法保存，继续执行已锁定：{recovery_error}",
                         level="error")
        else:
            jobs = getattr(getattr(self.mw, "jobs", None), "jobs", [])
            related = next((job for job in reversed(jobs)
                            if job.kind == "ai_workbench"
                            and str(job.payload.get("project_id") or "") == obj.project_id
                            and TS.normalize(job.status) == TS.INTERRUPTED), None)
            if related is not None:
                self.current_job_id = related.id
        if shot_id:
            self.select_shot(shot_id)
        self._sync_job_controls()
        return True

    def save_project(self, path: str | Path | None = None) -> str:
        if self.bench is None:
            self._notify("还没有项目可保存", level="error")
            return ""
        self.bench.name = self.name_edit.text().strip() or self.bench.name
        try:
            out = self.bench.save(path)
        except WorkbenchError as exc:
            self._notify(str(exc), level="error")
            try:
                QMessageBox.warning(self, "保存项目失败", str(exc))
            except Exception as exc:
                note_swallowed('app/ui/workbench_panel.py:408 WorkbenchPanel.save_project', exc)
            return ""
        self._notify(f"项目已保存：{out}")
        self.refresh()
        return out

    def _pick_open_project(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "打开 AI 工作台项目", str(OUTPUTS_DIR),
                                             "工作台项目 (*.json)")
        if path:
            self.open_project(path)

    # ------------------------------------------------------------------
    # 素材：导入 / 列表 / 预览 / 分析
    # ------------------------------------------------------------------
    def _pick_reference(self, kind: str) -> None:
        flt = IMAGE_FILTER if kind == "image" else VIDEO_FILTER
        path, _ = QFileDialog.getOpenFileName(self, "导入参考素材", "", flt)
        if path:
            self.add_reference_file(path)

    def _pick_target(self, kind: str) -> None:
        flt = IMAGE_FILTER if kind == "image" else VIDEO_FILTER
        path, _ = QFileDialog.getOpenFileName(self, "导入目标素材", "", flt)
        if path:
            self.add_target_file(path)

    def _ensure_bench(self) -> Workbench:
        if self.bench is None:
            self.new_project(self.name_edit.text().strip() or "未命名项目")
        assert self.bench is not None
        return self.bench

    def add_reference_file(self, path: str | Path):
        bench = self._ensure_bench()
        mat = bench.add_reference(path)
        self.refresh()
        self._show_material(mat)
        if not mat.ok:
            self._notify(f"参考素材不可用：{mat.error}", level="error")
        return mat

    def add_target_file(self, path: str | Path):
        bench = self._ensure_bench()
        mat = bench.add_target(path)
        self.refresh()
        self._show_material(mat)
        if mat.error:
            self._notify(f"目标素材不可用：{mat.error}", level="error")
        return mat

    def _show_material(self, mat) -> None:
        path = Path(mat.path)
        info = [f"{path.name}", f"类型：{getattr(mat, 'kind', '') or '未知'}"]
        for key in ("width", "height", "frames", "fps", "duration", "faces", "persons"):
            val = getattr(mat, key, None)
            if val:
                info.append(f"{key}={val}")
        if getattr(mat, "summary", ""):
            info.append(str(mat.summary))
        if getattr(mat, "tips", None):
            info.append("建议：" + "；".join(str(x) for x in mat.tips[:3]))
        if getattr(mat, "error", ""):
            info.append(f"问题：{mat.error}")
        self.material_info.setText("\n".join(info))
        pix = None
        if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
            try:
                from PySide6.QtGui import QImage

                from ..core.media import imread_unicode
                arr = imread_unicode(str(path))
                if arr is not None:
                    h, w = arr.shape[:2]
                    img = QImage(arr.data, w, h, 3 * w, QImage.Format.Format_BGR888)
                    pix = QPixmap.fromImage(img.copy()).scaled(
                        240, 140, Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)
            except Exception as exc:
                self.material_info.setText(self.material_info.text() + f"\n预览失败：{exc}")
        if pix is not None and not pix.isNull():
            self.preview_label.setPixmap(pix)
        else:
            self.preview_label.setText(f"已选择：{path.name}")

    def _on_material_selected(self, item) -> None:
        if self.bench is None or item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole) or ""
        mat = next((m for m in list(self.bench.references) + list(self.bench.targets)
                    if m.path == path), None)
        if mat is not None:
            self._show_material(mat)

    # ------------------------------------------------------------------
    # 方案：生成 / 确认 / 重新规划
    # ------------------------------------------------------------------
    def plan(self):
        bench = self._ensure_bench()
        bench.name = self.name_edit.text().strip() or bench.name
        bench.set_request(self.req_edit.text().strip())
        cap = self.cap_combo.currentData()
        cap = None if cap in (None, "auto") else str(cap)
        shots = bench.plan(shot_seconds=float(self.shot_seconds.value()), capability=cap)
        self.refresh()
        if not shots:
            self._notify("没有可规划的镜头：请先导入可用的目标素材", level="error")
        else:
            self._notify(f"已生成方案：{len(shots)} 个镜头，请检查后点击「确认方案」")
        return shots

    def confirm(self) -> bool:
        if self.bench is None:
            self._notify("请先创建项目并生成方案", level="error")
            return False
        ok = self.bench.confirm()
        self.refresh()
        self._notify("方案已确认，可点击「开始执行」进入统一任务队列" if ok
                     else "确认失败：方案里没有可执行的镜头",
                     level="info" if ok else "error")
        return ok

    def replan_failed(self) -> dict:
        if self.bench is None:
            return {}
        record = self.bench.replan(note="界面：重新规划失败镜头")
        self.refresh()
        self._notify(f"已重新规划 {len(record.get('shots') or [])} 个失败/阻塞镜头")
        return record

    # ------------------------------------------------------------------
    # 镜头：选中 / 编辑 / 拆分 / 合并 / 排序 / 单镜头执行 / 复评 / 返工
    # ------------------------------------------------------------------
    def selected_shot_id(self) -> str:
        if self.bench is None:
            return ""
        rows = self.shots_table.selectionModel().selectedRows() \
            if self.shots_table.selectionModel() else []
        if not rows:
            return ""
        row = rows[0].row()
        if 0 <= row < len(self.bench.shots):
            return self.bench.shots[row].id
        return ""

    def select_shot(self, shot_id: str) -> bool:
        if self.bench is None:
            return False
        for row, shot in enumerate(self.bench.shots):
            if shot.id == shot_id:
                self.shots_table.selectRow(row)
                self._load_shot_editor()
                return True
        return False

    def _load_shot_editor(self) -> None:
        if self.bench is None:
            return
        sid = self.selected_shot_id()
        shot = self.bench.get_shot(sid) if sid else None
        if shot is None:
            return
        self.shot_name_edit.setText(shot.display_name)
        self.shot_req_edit.setText(shot.requirement)
        idx = self.shot_cap_combo.findData(shot.capability)
        if idx >= 0:
            self.shot_cap_combo.setCurrentIndex(idx)
        try:
            self.shot_threshold.setValue(float((shot.params or {}).get("threshold", 0.45)))
        except (TypeError, ValueError):
            self.shot_threshold.setValue(0.45)
        self.shot_restore.setChecked(bool((shot.params or {}).get("restore")))
        self.split_frame.setValue(float(int(shot.start_frame)
                                        + max(1, shot.frames // 2)))

    def apply_shot_edit(self) -> bool:
        if self.bench is None:
            return False
        sid = self.selected_shot_id()
        shot = self.bench.get_shot(sid) if sid else None
        if shot is None:
            self._notify("请先在镜头表里选择一个镜头", level="error")
            return False
        shot.name = self.shot_name_edit.text().strip() or shot.display_name
        shot.requirement = self.shot_req_edit.text().strip()
        cap = self.shot_cap_combo.currentData()
        if cap:
            shot.capability = str(cap)
        params = dict(shot.params or {})
        params["threshold"] = round(float(self.shot_threshold.value()), 3)
        params["restore"] = bool(self.shot_restore.isChecked())
        shot.params = params
        if shot.status == "done":
            shot.status = "pending"
            shot.note("用户修改了镜头参数，需要重新执行")
            shot.stale = True
        shot.note(f"界面修改参数：cap={shot.capability} threshold={params['threshold']}")
        self.refresh()
        self.select_shot(shot.id)
        return True

    def split_selected(self) -> bool:
        if self.bench is None:
            return False
        sid = self.selected_shot_id()
        if not sid:
            self._notify("请先选择要拆分的镜头", level="error")
            return False
        pair = self.bench.split_shot(sid, int(self.split_frame.value()))
        if not pair:
            self._notify("拆分失败：镜头必须是视频且拆分帧位于起止帧之间", level="error")
            return False
        self.refresh()
        self.select_shot(pair[1].id)
        self._notify(f"已拆分为 {pair[0].id} 与 {pair[1].id}")
        return True

    def merge_selected(self) -> bool:
        if self.bench is None:
            return False
        sid = self.selected_shot_id()
        merged = self.bench.merge_shot(sid) if sid else None
        if merged is None:
            self._notify("合并失败：需要与后一个同目标、相邻帧区间的视频镜头", level="error")
            return False
        self.refresh()
        self.select_shot(merged.id)
        self._notify(f"已合并为 {merged.id}")
        return True

    def move_selected(self, delta: int) -> bool:
        if self.bench is None:
            return False
        sid = self.selected_shot_id()
        if not sid or not self.bench.move_shot(sid, int(delta)):
            return False
        self.refresh()
        self.select_shot(sid)
        return True

    def reexecute_selected(self):
        if self.bench is None:
            return None
        sid = self.selected_shot_id()
        if not sid:
            self._notify("请先选择要执行的镜头", level="error")
            return None
        if not self.bench.confirmed:
            self.bench.confirm()
        shot = self.bench.reexecute_shot(sid)
        self.refresh()
        self.select_shot(sid)
        if shot is not None:
            self._notify(f"镜头 {shot.id}：{shot.status_label}"
                         + (f"（{shot.error}）" if shot.error else ""),
                         level="info" if shot.status == "done" else "error")
        return shot

    def reevaluate_selected(self) -> dict:
        if self.bench is None:
            return {}
        sid = self.selected_shot_id()
        if not sid:
            self._notify("请先选择要复评的镜头", level="error")
            return {}
        report = self.bench.reevaluate_shot(sid)
        self.refresh()
        self.select_shot(sid)
        self._notify(f"镜头 {sid} 复评：{'通过' if report.get('ok') else '未通过'}"
                     f"（{report.get('reason') or report.get('message') or ''}）")
        return report

    def rework_selected(self):
        if self.bench is None:
            return None
        sid = self.selected_shot_id()
        if not sid:
            self._notify("请先选择要返工的镜头", level="error")
            return None
        shot = self.bench.rework_shot(sid, reason="界面手动返工")
        self.refresh()
        self.select_shot(sid)
        if shot is not None:
            self._notify(f"镜头 {shot.id} 返工第 {shot.rework_count} 次：{shot.status_label}",
                         level="info" if shot.status == "done" else "error")
        return shot

    # ------------------------------------------------------------------
    # 任务：进入统一任务中心 / 取消 / 继续 / 交付
    # ------------------------------------------------------------------
    def _job_busy(self) -> bool:
        job = self._current_job()
        return bool(job is not None and job.status in TS.CANCELLABLE)

    def run_task(self):
        """把未完成镜头提交到统一任务中心；界面只显示真实状态。"""
        if self.bench is None:
            self._notify("请先创建项目并生成方案", level="error")
            return None
        if self._job_busy():
            self._notify("当前项目已有任务在执行，请等待或先取消", level="error")
            return None
        if not self.bench.shots:
            self._notify("方案里没有镜头，请先生成方案", level="error")
            return None
        if not self.bench.confirmed:
            self._notify("请先点击「确认方案」，再开始执行", level="error")
            return None
        todo = [s.id for s in self.bench.shots if s.status != "done"]
        if not todo:
            self._notify("所有镜头均已完成，无需重复执行；可直接「导出最终结果」")
            return None
        jobs = getattr(self.mw, "jobs", None)
        if jobs is None:
            self._notify("任务调度器不可用", level="error")
            return None
        try:
            job = submit_workbench(jobs, self.bench, shot_ids=todo,
                                   save_project=True)
        except Exception as exc:
            self._notify(f"提交任务失败：{exc}", level="error")
            return None
        self.current_job_id = job.id
        self.bar.setValue(0)
        self.status_detail.setText(f"[{job.status}] 已加入统一任务队列（{job.id}）")
        self._notify(f"已提交任务 {job.id}：{len(todo)} 个镜头")
        self._sync_job_controls()
        return job

    def cancel_task(self) -> bool:
        job = self._current_job()
        if job is not None and job.status in TS.CANCELLABLE:
            jobs = getattr(self.mw, "jobs", None)
            if jobs is not None:
                jobs.cancel(job.id)
            # 调度器 cancel() 无返回值：以任务真实状态/提示判断取消请求是否生效
            if self.bench is not None:
                self.bench.request_cancel()
            after = self._current_job() or job
            ok = bool(after.status in (TS.CANCELLED, TS.INTERRUPTED)
                      or "取消" in str(after.message or ""))
            self._notify("已请求取消任务：已完成镜头保留" if ok else "取消请求未能生效",
                         level="info" if ok else "error")
            return ok
        if self.bench is not None:
            self.bench.request_cancel()
            self._notify("已标记取消：下次执行前停止")
            return True
        self._notify("当前没有可取消的任务", level="error")
        return False

    def resume_task(self):
        """继续未完成任务：先重新检查素材，再把未完成镜头提交任务队列。"""
        if self.bench is None:
            self._notify("没有可继续的项目", level="error")
            return None
        change = self.bench.refresh_materials()
        self.refresh()
        if change.get("changed"):
            self._notify(f"素材已变化，已标记 {len(change.get('affected') or [])} 个镜头重新执行")
        if not self.bench.confirmed and self.bench.shots:
            self.bench.confirmed = True
        return self.run_task()

    def deliver(self) -> dict:
        """导出最终结果（拼接 + 音轨 + 校验）；失败明确报错，不显示虚假成功。"""
        if self.bench is None:
            self._notify("还没有可交付的项目", level="error")
            return {}
        try:
            result = self.bench.deliver()
        except WorkbenchError as exc:
            self._notify(str(exc), level="error")
            try:
                QMessageBox.warning(self, "导出失败", str(exc))
            except Exception as exc:
                note_swallowed('app/ui/workbench_panel.py:779 WorkbenchPanel.deliver', exc)
            return {}
        self.refresh()
        if result.get("verified"):
            self._notify(f"交付完成：{result.get('message')}")
        else:
            self._notify(f"交付校验未通过：{result.get('verify_message')}", level="error")
        return result

    def _open_output(self) -> None:
        target = ""
        if self.bench is not None:
            target = str(self.bench.delivery.get("video") or self.bench.primary_output()
                         or self.bench.out_dir)
        if not target:
            self._notify("还没有输出可打开", level="error")
            return
        fn = getattr(self.mw, "open_path", None)
        if callable(fn):
            fn(target)

    # ------------------------------------------------------------------
    # 界面刷新：所有显示都从 Workbench 真实状态读取
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        bench = self.bench
        if bench is None:
            self.stage_label.setText("尚未创建项目")
            self.project_label.setText("")
            self.plan_info.setText("导入素材并填写需求后点击「生成方案」")
            self.shots_table.setRowCount(0)
            self.ref_list.clear()
            self.target_list.clear()
            return
        self.name_edit.setText(bench.name)
        st = bench.status()
        counts = st.get("counts") or {}
        self.project_label.setText(f"{bench.project_id}"
                                   + (f" · {Path(bench.project_path).name}"
                                      if bench.project_path else ""))
        parts = [st.get("stage_label") or st.get("stage") or "",
                 f"镜头 {counts.get('done', 0)}/{st.get('shots', 0)} 完成"]
        for key, text in (("failed", "失败"), ("blocked", "阻塞"), ("pending", "待执行"),
                          ("running", "处理中")):
            if counts.get(key):
                parts.append(f"{text} {counts[key]}")
        if st.get("delivery_ready"):
            parts.append("已交付")
        self.stage_label.setText(" · ".join(x for x in parts if x))
        self._fill_materials(bench)
        self._fill_shots_table(bench)
        self._fill_plan_info(bench, st)
        self._fill_job_status(bench)
        self._fill_report(bench)
        self._sync_job_controls()

    def _fill_materials(self, bench: Workbench) -> None:
        self.ref_list.clear()
        for ref in bench.references:
            text = f"[参考·{ref.kind or '?'}] {Path(ref.path).name}"
            text += " ✔" if ref.ok else f" ✘ {ref.error or '不可用'}"
            if ref.summary:
                text += f" · {ref.summary}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, ref.path)
            self.ref_list.addItem(item)
        self.target_list.clear()
        for target in bench.targets:
            text = f"[目标·{target.kind or '?'}] {Path(target.path).name}"
            if target.width and target.height:
                text += f" · {target.width}×{target.height}"
            if target.frames:
                text += f" · {target.frames}帧/{target.fps:.1f}fps"
            if target.error:
                text += f" ✘ {target.error}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, target.path)
            self.target_list.addItem(item)

    def _fill_shots_table(self, bench: Workbench) -> None:
        selected = self.selected_shot_id()
        self.shots_table.blockSignals(True)
        self.shots_table.setRowCount(len(bench.shots))
        for row, shot in enumerate(bench.shots):
            values = [
                shot.display_name,
                self._fmt_range(shot),
                Path(shot.target).name,
                shot.capability_label,
                shot.requirement,
                self._fmt_params(shot),
                shot.status_label + (" ⚠" if shot.stale else ""),
                f"{shot.score:.2f}" if shot.score else "—",
                str(shot.rework_count),
                shot.error,
            ]
            for col, val in enumerate(values):
                self.shots_table.setItem(row, col, QTableWidgetItem(str(val)))
        self.shots_table.blockSignals(False)
        if selected:
            self.select_shot(selected)

    def _fill_plan_info(self, bench: Workbench, st: dict) -> None:
        if not bench.shots:
            self.plan_info.setText("还没有镜头方案：导入目标素材并点击「生成方案」")
            return
        conf = "已确认" if st.get("confirmed") else "未确认（请检查后点击「确认方案」）"
        gen_bits = []
        for cap in (CAP_GEN_IMAGE, CAP_GEN_VIDEO):
            info = bench.generative_status(cap)
            gen_bits.append(f"{CAP_LABELS.get(cap, cap)}："
                            f"{'可用' if info.get('available') else '不可用'}")
        text = (f"共 {len(bench.shots)} 个镜头 · 方案{conf}\n"
                + "；".join(gen_bits)
                + f"\n需求：{bench.request or '（未填写）'}")
        if bench.errors:
            text += "\n提示：" + "；".join(bench.errors[-3:])
        self.plan_info.setText(text)

    def _fill_job_status(self, bench: Workbench) -> None:
        job = self._current_job()
        if job is not None and job.status not in TS.TERMINAL:
            self.bar.setValue(int(job.progress or 0))
            self.status_detail.setText(
                f"[{job.status}] {job.message or ''}"
                + (f" · 失败原因：{job.error}" if job.error else ""))
            return
        st = bench.status()
        if st.get("stage") == "deliver" and bench.delivery.get("verified"):
            tail = f"（任务 {job.id} {job.status}）" if job is not None else ""
            self.status_detail.setText(
                f"交付完成：{bench.delivery.get('message') or ''}{tail}")
            self.bar.setValue(100)
        elif job is not None and job.status == TS.FAILED:
            self.bar.setValue(int(job.progress or 0))
            self.status_detail.setText(f"[{job.status}] {job.error or job.message or ''}")
        elif job is not None and job.status == TS.CANCELLED:
            self.bar.setValue(int(job.progress or 0))
            self.status_detail.setText(
                f"[{job.status}] {job.error or '任务已取消：已完成镜头保留，可点击「继续未完成」'}")
        elif job is not None and job.status == TS.INTERRUPTED:
            self.bar.setValue(int(job.progress or 0))
            self.status_detail.setText(
                f"[{job.status}] {job.message or '程序重启后恢复了项目状态；核对后可继续未完成镜头'}")
        elif st.get("stage") == "cancelled":
            self.status_detail.setText("任务已取消：已完成镜头保留，可点击「继续未完成」")
        elif bench.errors:
            self.status_detail.setText("提示：" + "；".join(bench.errors[-3:]))
        else:
            self.status_detail.setText(
                f"阶段：{st.get('stage_label') or st.get('stage')} · 镜头 "
                f"{(st.get('counts') or {}).get('done', 0)}/{st.get('shots', 0)} 完成")

    def _fill_report(self, bench: Workbench) -> None:
        lines: list[str] = []
        for shot in bench.shots:
            q = shot.quality or {}
            verdict = q.get("verdict") or q.get("reason") or ""
            lines.append(f"{shot.id} [{shot.status_label}] 评分 {shot.score:.2f}"
                         f" 返工 {shot.rework_count} 次"
                         + (f" · 质量 {verdict}" if verdict else "")
                         + (f" · 错误：{shot.error}" if shot.error else "")
                         + (f" · 输出：{Path(shot.output).name}" if shot.output else ""))
        if bench.consistency:
            ident = bench.consistency.get("identity") or {}
            style = bench.consistency.get("style") or {}
            lines.append(f"一致性：人物 {ident.get('mean', 0)}（最小 {ident.get('min', 0)}，"
                         f"{'一致' if ident.get('consistent') else '未达标/无数据'}）；"
                         f"风格{'一致' if style.get('consistent') else '存在差异'}")
        if bench.delivery:
            lines.append(f"交付：{'校验通过' if bench.delivery.get('verified') else '校验未通过'}"
                         f" · {bench.delivery.get('message') or ''}")
        if bench.errors:
            lines.append("错误：" + "；".join(bench.errors[-5:]))
        self.report_view.setPlainText("\n".join(lines))








