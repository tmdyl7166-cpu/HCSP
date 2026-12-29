"""AI 一键处理页：用户只做两件事——上传素材、写一句话。

后台由 AI 调度中心规划、专业引擎执行、质评系统把关，界面只负责展示过程和结果。
"""
from __future__ import annotations

import os
import copy
import json
from pathlib import Path

import cv2
from PySide6.QtCore import QObject, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QDesktopServices, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDoubleSpinBox, QFileDialog,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy,
                               QStackedWidget, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from ..ai import assistant, llama_cpp_client as ollama_client
from ..application.service_container import service_container
from ..core import image_ai, model_download, models, result_log
from ..core.faces import FaceDetector, headshot_from_image
from ..core.jobs import JobOptions
from ..core.media import imread_unicode, make_thumbnail, verify_image_file
from ..core.paths import OUTPUTS_DIR, TEMP_DIR, display_text
from ..core.settings import settings
from ..core.support import button_guard, require_model_ready
from ..engines import registry
from . import layout_tokens as T
from . import theme
from .common import Card, DropCard, ElidedLabel, PathRow, Pill, label
from .media_view import CanvasBox, FrameCanvas, PreviewArea
from .pages import BasePage, page_header
from .studio import StudioActionBar, StudioShell, rail_host
from .workbench_panel import WorkbenchPanel
from ..core.error_log import note_swallowed


VIDEO_EXT = (".mp4", ".mov", ".mkv", ".avi", ".webm")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def apply_restore_constraint(plan: dict, enabled: bool) -> bool:
    """把「换脸后修复画质」并入计划，返回最终 restore 值。

    参数中心勾选后必须真正执行 GFPGAN，而不是只依赖 planner/LLM 返回的
    ``restore`` 字段（历史缺陷：勾选后 pipeline 仍写 restore=false）。
    """
    if not enabled:
        return bool(plan.get("restore"))
    plan["restore"] = True
    steps = plan.setdefault("steps", [])
    if not any(str(s.get("engine")) == "restore_faces" for s in steps):
        insert_at = next(
            (i for i, s in enumerate(steps)
             if str(s.get("engine")) == "evaluate_quality"), len(steps))
        steps.insert(insert_at, {
            "engine": "restore_faces",
            "why": "用户已在参数中心开启「换脸后修复画质」",
            "params": {}})
    return True


class _DiagWorker(QThread):
    """诊断跑在后台线程，避免本地模型推理时界面卡住。"""
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, ledger: str, quality: dict, parent=None):
        super().__init__(parent)
        self.ledger, self.quality = ledger, quality

    def run(self) -> None:
        try:
            from ..ai import diagnose
            self.done.emit(diagnose.explain(self.ledger, self.quality))
        except Exception as exc:
            self.failed.emit(str(exc))


class _Worker(QThread):
    progress = Signal(int, str)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, source: str, target: str, request: str, out_dir: str,
                 use_ai: bool, person_thumbs: dict[int, str] | None = None, parent=None,
                 force_restore: bool = False, quality_mode: str = "sample",
                 plan_override: dict | None = None, max_replans: int = 2,
                 task_id: str = ""):
        super().__init__(parent)
        self.source, self.target, self.request = source, target, request
        self.out_dir, self.use_ai = out_dir, use_ai
        self.person_thumbs = person_thumbs or {}
        self.force_restore = force_restore
        self.quality_mode = quality_mode
        self.plan_override = plan_override
        self.max_replans = max_replans
        self.task_id = str(task_id or "") or result_log.new_task_id("ai_synth")
        self._cancel = False

    def cancel(self) -> None:
        """安全取消：当前推理步骤结束后不再继续；不强行杀线程。"""
        self._cancel = True

    def run(self) -> None:  # noqa: D401
        task_id = self.task_id
        result_log.log_stage(task_id, "task_started", status="started")
        result_log.log_stage(task_id, "synthesis_started", status="running")
        try:
            def cb(p, m):
                if self._cancel:
                    raise assistant.Cancelled("任务已取消（用户请求）")
                self.progress.emit(int(p), str(m))
            if Path(self.target).suffix.lower() in VIDEO_EXT:
                res = assistant.run_video(self.source, self.target, self.request,
                                          self.out_dir, progress=cb, use_ai=self.use_ai,
                                          person_thumbs=self.person_thumbs,
                                          force_restore=True if self.force_restore else None,
                                          quality_mode=self.quality_mode,
                                          plan_override=self.plan_override,
                                          max_replans=self.max_replans)
            else:
                res = assistant.run_image(self.source, self.target, self.request,
                                          self.out_dir, progress=cb, use_ai=self.use_ai,
                                          person_thumbs=self.person_thumbs,
                                          plan_override=self.plan_override,
                                          max_replans=self.max_replans)
            res = dict(res or {})
            res["task_id"] = task_id
            out = str(res.get("output") or "")
            result_log.log_stage(task_id, "synthesis_finished",
                                 output_path=out, status="ok" if out else "no_output",
                                 error="" if out else "合成函数未返回输出路径")
            if self._cancel:
                self.failed.emit("任务已取消（当前推理步骤已结束）")
            else:
                self.done.emit(res)
        except assistant.Cancelled:
            result_log.log_stage(task_id, "synthesis_finished", status="cancelled",
                                 error="任务已取消（用户请求）")
            self.failed.emit("任务已取消（用户请求）")
        except Exception as exc:  # 插件抛错统一回传中文
            result_log.log_stage(task_id, "synthesis_finished", status="failed",
                                 error=str(exc))
            self.failed.emit(str(exc))


class _PreviewWorker(QThread):
    """只做分析+规划，不执行换脸；让用户在 GUI 里先看方案再改参数。"""

    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, source: str, target: str, request: str, use_ai: bool,
                 person_thumbs: dict[int, str] | None = None,
                 quality_mode: str = "sample", parent=None):
        super().__init__(parent)
        self.source, self.target, self.request = source, target, request
        self.use_ai = use_ai
        self.person_thumbs = person_thumbs or {}
        self.quality_mode = quality_mode

    def run(self) -> None:
        try:
            self.done.emit(assistant.preview_plan(
                self.source, self.target, self.request, use_ai=self.use_ai,
                person_thumbs=self.person_thumbs, quality_mode=self.quality_mode))
        except Exception as exc:
            self.failed.emit(str(exc))


class _OptWorker(QThread):
    """结果深度优化：本地规则 + 可选大模型工具调用，跑在后台线程。"""

    progress = Signal(int, str)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, path: str, *, source_path: str = "", goal: str = "",
                 out_dir: str = "", use_ai: bool = True, parent=None,
                 task_id: str = "") -> None:
        super().__init__(parent)
        self.path = path
        self.source_path = source_path
        self.goal = goal
        self.out_dir = out_dir
        self.use_ai = use_ai
        self.task_id = str(task_id or "") or result_log.new_task_id("enhance")

    def run(self) -> None:
        task_id = self.task_id
        result_log.log_stage(task_id, "task_started", output_path=self.path, status="started")
        result_log.log_stage(task_id, "synthesis_started", output_path=self.path, status="running")
        try:
            res = dict(assistant.optimize_output(
                self.path, source_path=self.source_path, goal=self.goal,
                out_dir=self.out_dir, use_ai=self.use_ai,
                progress=lambda p, m: self.progress.emit(int(p), str(m))) or {})
            res["task_id"] = task_id
            out = str(res.get("output") or "")
            result_log.log_stage(task_id, "synthesis_finished", output_path=out,
                                 status="ok" if out else "no_output")
            self.done.emit(res)
        except Exception as exc:
            result_log.log_stage(task_id, "synthesis_finished", status="failed",
                                 error=str(exc))
            self.failed.emit(str(exc))


class _ResumeWorker(QThread):
    """续跑在后台线程执行，避免界面卡住。"""
    progress = Signal(int, str)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, out_dir: str, stamp: str, parent=None):
        super().__init__(parent)
        self.out_dir, self.stamp = out_dir, stamp
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            cb = lambda p, m: self.progress.emit(int(p), str(m))  # noqa: E731
            res = assistant.resume_video(self.out_dir, self.stamp, progress=cb)
            if self._cancel:
                self.failed.emit("续跑已取消（当前步骤已结束）")
            else:
                self.done.emit(res)
        except Exception as exc:
            self.failed.emit(str(exc))


class _AiJobAdapter(QObject):
    """把现有 AI QThread 包成统一任务队列可消费的执行器。

    队列只负责“何时开始/何时结束”，真正的规划、换脸、质评仍由 AI 页原链路执行；
    这样 AI、预览、导出共享同一个串行槽位，不会出现两条任务同时占模型。
    """
    tick = Signal(str, int, str)
    done = Signal(str, dict)
    fail = Signal(str, str)

    def __init__(self, job, inner, on_progress, on_done, on_failed, parent=None):
        super().__init__(parent)
        self.job_id = job.id
        self.inner = inner
        self._on_progress = on_progress
        self._on_done = on_done
        self._on_failed = on_failed
        inner.progress.connect(self._progress)
        inner.done.connect(self._done)
        inner.failed.connect(self._failed)

    def _progress(self, pct: int, msg: str) -> None:
        self.tick.emit(self.job_id, int(pct), str(msg))
        self._on_progress(int(pct), str(msg))

    def _done(self, res: dict) -> None:
        self._on_done(res)
        self.done.emit(self.job_id, {"output": res.get("output", ""),
                                     "note": res.get("note", ""),
                                     "quality": res.get("quality", {}),
                                     "seconds": res.get("seconds")})

    def _failed(self, msg: str) -> None:
        self._on_failed(msg)
        self.fail.emit(self.job_id, msg)

    def start(self) -> None:
        self.inner.start()

    def cancel(self) -> None:
        self.inner.cancel()

    def isRunning(self) -> bool:
        return bool(self.inner.isRunning())


class _ApiGenWorker(QThread):
    """调用 API 类型作图 AI 生成图片（网络请求在后台线程，避免卡界面）。"""

    done = Signal(bool, str)
    failed = Signal(str)

    def __init__(self, key: str, prompt: str, out_dir: str, parent=None,
                 task_id: str = ""):
        super().__init__(parent)
        self.key = key
        self.prompt = prompt
        self.out_dir = out_dir
        self.task_id = str(task_id or "") or result_log.new_task_id("api_gen")

    def run(self) -> None:
        task_id = self.task_id
        result_log.log_stage(task_id, "task_started", status="started")
        result_log.log_stage(task_id, "synthesis_started", status="running")
        try:
            ok, msg = image_ai.generate_api(self.key, self.prompt, self.out_dir)
            result_log.log_stage(task_id, "synthesis_finished",
                                 output_path=str(msg) if ok else "",
                                 status="ok" if ok else "failed",
                                 error="" if ok else str(msg))
            if ok:
                self.done.emit(True, str(msg))
            else:
                self.done.emit(False, str(msg))
        except Exception as exc:
            result_log.log_stage(task_id, "synthesis_finished", status="failed",
                                 error=str(exc))
            self.failed.emit(str(exc))


class AiPage(BasePage):
    def build(self) -> None:
        self.ai_pill = Pill("检测中", "warn")
        self.btn_advanced = QPushButton("高级参数")
        self.btn_advanced.setObjectName("Ghost")
        self.btn_advanced.setFixedHeight(28)
        self.btn_advanced.setToolTip("打开右侧参数中心（高级参数）")
        self.btn_advanced.clicked.connect(lambda: self.mw._toggle_inspector())
        # v6.3.2：AI 页面内置「AI 工作台」视图切换（多素材/多镜头/项目管理/任务中心联动）
        self.btn_mode = QPushButton("工作台模式")
        self.btn_mode.setObjectName("Ghost")
        self.btn_mode.setCheckable(True)
        self.btn_mode.setFixedHeight(28)
        self.btn_mode.setToolTip("切换到 AI 工作台：多素材、多镜头计划、单镜头编辑、"
                                 "项目保存恢复、任务中心联动")
        self.btn_mode.toggled.connect(self._toggle_workbench)
        head = page_header(
            "AI 自动合成工作台",
            "① 素材 ② 描述 ③ AI 选择 ④ 方案 ⑤ 生成",
            [self.btn_mode, self.ai_pill, self.btn_advanced])

        rail, rail_lay = rail_host()
        self.rail = rail
        self.rail_layout = rail_lay
        rail_lay.setSpacing(0)
        # v6.2：左栏 Tab（输入 / AI 与方案）；三栏宽屏时「AI 与方案」移到右栏
        self.rail_tabs = QTabWidget()
        self.rail_tabs.setDocumentMode(True)
        self.input_tab = QWidget()
        self.input_lay = QVBoxLayout(self.input_tab)
        self.input_lay.setContentsMargins(0, 0, 0, 0)
        self.input_lay.setSpacing(T.CARD_GAP)
        self.ai_tab = QWidget()
        self.ai_tab_lay = QVBoxLayout(self.ai_tab)
        self.ai_tab_lay.setContentsMargins(0, 0, 0, 0)
        self.ai_tab_lay.setSpacing(T.CARD_GAP)
        self.rail_tabs.addTab(self.input_tab, "输入")
        self.rail_tabs.addTab(self.ai_tab, "AI 与方案")
        rail_lay.addWidget(self.rail_tabs, 1)
        self.right_body = QWidget()
        self.right_body.setObjectName("StudioRailBody")
        self.right_lay = QVBoxLayout(self.right_body)
        self.right_lay.setContentsMargins(0, 0, 0, 0)
        self.right_lay.setSpacing(T.CARD_GAP)
        self._three_col: bool | None = None

        # ---- 卡片 1：参考照片识别 ----
        self.ref_card = DropCard("参考照片识别", accept="jpg,jpeg,png,webp,bmp")
        self.ref_card.fileDropped.connect(self._drop_source)
        self.prev_source = FrameCanvas("还没有参考照片（可把图片拖到这里）", min_height=72, role="thumb")
        self.prev_source.fileDropped.connect(self._drop_source)
        self.prev_source_box = CanvasBox(self.prev_source, max_w=56, max_h=84, thumb=True)
        ref_row = QHBoxLayout()
        ref_row.setSpacing(8)
        ref_row.addWidget(self.prev_source_box, 0, Qt.AlignmentFlag.AlignTop)
        self.row_source = PathRow("参考照片", "", "file",
                                  "图片 (*.jpg *.jpeg *.png *.webp *.bmp)")
        self.row_source.name.hide()
        self.row_source.edit.setPlaceholderText("参考照片（可选）")
        ref_row.addWidget(self.row_source, 1)
        self.ref_card.box.addLayout(ref_row)
        self.ref_hint = label("", "Muted2", wrap=False)
        self.ref_hint.hide()
        self.input_lay.addWidget(self.ref_card)

        # ---- 卡片 2：文字描述输入 ----
        self.need_card = Card("文字描述输入")
        self.req = QLineEdit()
        self.req.setPlaceholderText("例如：自然换脸，不要太假")
        self.need_card.box.addWidget(self.req)
        row = QHBoxLayout()
        row.setSpacing(T.SPACE_S)
        self.chk_ai = QPushButton("AI 规划")
        self.chk_ai.setToolTip("开启：用 llama.cpp 本地推理的 Qwen3-VL-2B 生成方案；关闭或未就绪时用内置规则计划")
        self.chk_ai.setCheckable(True)
        self.chk_ai.setChecked(True)
        self.chk_ai.setObjectName("Ghost")
        self.chk_ai.setFixedHeight(28)
        self.chk_ai.toggled.connect(self._sync_ai_btn)
        row.addWidget(self.chk_ai)
        row.addStretch(1)
        self.chk_full_quality = QCheckBox("全帧质评")
        self.chk_full_quality.setToolTip(
            "默认只抽 6–9 帧；勾选后逐帧质评并输出每帧质量明细，适合 100 帧以内短片")
        row.addWidget(self.chk_full_quality)
        self.need_card.box.addLayout(row)
        self.input_lay.addWidget(self.need_card)

        # ---- 卡片 3：做图 AI 选择（API 4 个 + 本地模型）----
        self.ai_select_card = Card("做图 AI 选择")
        self.ai_select_layout = self.ai_select_card.box
        self.ai_select_layout.setSpacing(2)

        # v6.2.4：API 接口类型仍为 2 列网格，但按钮改为「厂商名 + 内部编号」，
        # 字号提升到 12px、按钮加宽到 92px（此前 70px + 11px 字体几乎看不清）。
        # 最宽一行 2×92+4=188，左栏最小宽度 272 时仍不横向滚动。
        self.ai_type_buttons: dict[str, QPushButton] = {}
        api_row = QGridLayout()
        api_row.setContentsMargins(0, 0, 0, 0)
        api_row.setHorizontalSpacing(6)
        api_row.setVerticalSpacing(2)
        for index, item in enumerate(image_ai.api_types()):
            btn = QPushButton(item.vendor_short)
            btn.setToolTip(f"{item.label} · {item.vendor_name} 接口：{item.note}")
            btn.setCheckable(True)
            # v6.3.2.1：5 个 API 类型为 3 行，按钮压缩到 22px 并收紧间距，
            # 保证 1024×640 / 1280×680 不出现纵向或横向滚动
            btn.setFixedHeight(22)
            btn.setFixedWidth(92)
            btn.setStyleSheet("padding: 0px 4px; font-size: 12px;")
            btn.clicked.connect(lambda _=False, key=item.key: self._on_ai_type_selected(key))
            api_row.addWidget(btn, index // 2, index % 2)
            self.ai_type_buttons[item.key] = btn
        self.ai_select_status = ElidedLabel("请选择用于生成图片或视频的 AI 模型", "Muted2")
        api_row.addWidget(self.ai_select_status, 0, 2, 3, 1)
        api_row.setColumnStretch(2, 1)
        self.ai_select_layout.addLayout(api_row)

        # API 密钥输入区：只保留密钥行；接口地址/模型改为隐藏对象（兼容旧流程）
        self.api_key_box = QWidget()
        key_lay = QVBoxLayout(self.api_key_box)
        key_lay.setContentsMargins(0, 0, 0, 0)
        key_lay.setSpacing(4)
        self.api_key_status = ElidedLabel("未设置", "Muted2")
        self.api_key_status.hide()
        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self.api_key_edit = QLineEdit()
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("粘贴 API 密钥")
        self.api_key_edit.setMinimumWidth(30)
        self.api_key_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.btn_api_activate = QPushButton("激活")
        self.btn_api_activate.setObjectName("Primary")
        self.btn_api_activate.setFixedHeight(28)
        self.btn_api_activate.setToolTip("用真实密钥验证接口，验证通过才会加密保存并标记为已激活")
        self.btn_api_activate.clicked.connect(self._activate_api_key)
        self.btn_api_endpoint = QPushButton("接口…")
        self.btn_api_endpoint.setObjectName("Ghost")
        self.btn_api_endpoint.setFixedHeight(28)
        self.btn_api_endpoint.setToolTip("修改 Base URL / 模型 / 网络代理，或恢复官方默认")
        self.btn_api_endpoint.clicked.connect(self._open_api_endpoint)
        key_row.addWidget(self.api_key_edit, 1)
        key_row.addWidget(self.btn_api_activate)
        key_row.addWidget(self.btn_api_endpoint)
        key_lay.addLayout(key_row)
        # v6.2.4：激活失败原因直接在密钥行下方内联显示（红色小字），
        # 不用只靠弹窗——弹窗关闭后用户就找不到失败原因了。
        self.api_error = label("", "Muted2", wrap=True)
        self.api_error.setStyleSheet("color:#F87171;font-size:12px;")
        self.api_error.hide()
        key_lay.addWidget(self.api_error)
        self.ai_select_layout.addWidget(self.api_key_box)
        # 兼容对象：接口地址 / 模型输入（不在界面常驻，由「接口设置…」弹窗修改）
        self.api_base_edit = QLineEdit()
        self.api_base_edit.setPlaceholderText("官方默认 Base URL")
        self.api_model_edit = QLineEdit()
        self.api_model_edit.setPlaceholderText("默认模型")
        self.api_base_edit.hide()
        self.api_model_edit.hide()

        self.ai_local_buttons: dict[str, tuple[QPushButton, QPushButton]] = {}
        local_head = QHBoxLayout()
        local_head.setSpacing(6)
        local_head.addWidget(label("本地", "Muted2"))
        local_head.addStretch(1)
        self.ai_select_layout.addLayout(local_head)
        for item in image_ai.local_types():
            line = QHBoxLayout()
            line.setSpacing(6)
            btn = QPushButton(item.label)
            btn.setToolTip(f"{item.label}：{item.components_text}｜{item.note}")
            btn.setCheckable(True)
            btn.setFixedHeight(20)
            btn.setStyleSheet("padding: 0px 4px; font-size: 12px;")
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _=False, key=item.key: self._on_local_model_selected(key))
            dbtn = QPushButton("下载")
            dbtn.setObjectName("Ghost")
            dbtn.setFixedHeight(20)
            dbtn.setStyleSheet("padding: 2px 6px; font-size: 12px;")
            dbtn.setToolTip("一键下载本地模型（先显示配置提示）；下载完成后自动校验 SHA256")
            dbtn.clicked.connect(lambda _=False, key=item.key: self._on_local_model_download(key))
            line.addWidget(btn, 1)
            line.addWidget(dbtn)
            self.ai_select_layout.addLayout(line)
            self.ai_local_buttons[item.key] = (btn, dbtn)

        self.right_lay.addWidget(self.ai_select_card)

        # ---- 卡片 4：生成方案反馈 ----
        self.plan_card = Card("生成方案反馈")
        self.plan_human = ElidedLabel("还没有方案", "PageSub")
        self.plan_card.box.addWidget(self.plan_human)
        self.question_box = QWidget()
        qlay = QVBoxLayout(self.question_box)
        qlay.setContentsMargins(0, 0, 0, 0)
        qlay.setSpacing(4)
        self.question_label = label("", "PageSub", wrap=True)
        qlay.addWidget(self.question_label)
        qrow2 = QHBoxLayout()
        qrow2.setSpacing(6)
        self.answer = QLineEdit()
        self.answer.setMinimumWidth(60)
        self.answer.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.answer.setPlaceholderText("补充你的要求，例如：继续 / 换一张素材")
        self.btn_answer = QPushButton("重新分析")
        self.btn_answer.setToolTip("把补充要求并回需求后重新生成方案")
        self.btn_answer.setObjectName("Ghost")
        self.btn_answer.setFixedHeight(26)
        self.btn_answer.clicked.connect(self._answer_questions)
        qrow2.addWidget(self.answer, 1)
        qrow2.addWidget(self.btn_answer)
        qlay.addLayout(qrow2)
        self.question_box.hide()
        self.plan_card.box.addWidget(self.question_box)
        # 技术参数 / 执行日志：默认隐藏，通过按钮弹窗查看（对象保留，兼容旧流程）
        self._detail_holder = QWidget(self)
        self._detail_holder.hide()
        dh = QVBoxLayout(self._detail_holder)
        dh.setContentsMargins(0, 0, 0, 0)
        self.plan_view = QPlainTextEdit()
        self.plan_view.setReadOnly(True)
        self.plan_view.setMinimumHeight(80)
        dh.addWidget(self.plan_view)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(60)
        dh.addWidget(self.log_view)
        detail_row = QHBoxLayout()
        detail_row.setSpacing(6)
        self.btn_plan_detail = QPushButton("技术参数")
        self.btn_plan_detail.setObjectName("Ghost")
        self.btn_plan_detail.setFixedHeight(26)
        self.btn_plan_detail.setToolTip("查看方案技术参数")
        self.btn_plan_detail.clicked.connect(lambda: self._show_text_dialog(
            "方案技术参数", self.plan_view))
        detail_row.addWidget(self.btn_plan_detail)
        self.btn_log_detail = QPushButton("执行日志")
        self.btn_log_detail.setObjectName("Ghost")
        self.btn_log_detail.setFixedHeight(26)
        self.btn_log_detail.setToolTip("查看执行日志")
        self.btn_log_detail.clicked.connect(lambda: self._show_text_dialog(
            "执行日志", self.log_view))
        detail_row.addWidget(self.btn_log_detail)
        detail_row.addStretch(1)
        self.plan_card.box.addLayout(detail_row)
        # 方案里的安全参数可在确认前微调
        prow = QHBoxLayout()
        prow.setSpacing(6)
        prow.addWidget(label("阈值", "PageSub"))
        self.spin_threshold = QDoubleSpinBox()
        self.spin_threshold.setRange(0.20, 0.90)
        self.spin_threshold.setSingleStep(0.01)
        self.spin_threshold.setDecimals(2)
        self.spin_threshold.setFixedWidth(62)
        self.spin_threshold.setValue(0.45)
        self.spin_threshold.setToolTip("生成方案后可改；越低越容易通过，但可能放过不够像的结果")
        prow.addWidget(self.spin_threshold)
        prow.addSpacing(6)
        prow.addWidget(label("羽化", "PageSub"))
        self.spin_feather = QDoubleSpinBox()
        self.spin_feather.setRange(0.00, 0.60)
        self.spin_feather.setSingleStep(0.01)
        self.spin_feather.setDecimals(2)
        self.spin_feather.setFixedWidth(62)
        self.spin_feather.setValue(0.22)
        self.spin_feather.setToolTip("生成方案后可改；越大边缘越柔和，过大可能糊")
        prow.addWidget(self.spin_feather)
        prow.addStretch(1)
        self.plan_card.box.addLayout(prow)
        self.spin_threshold.valueChanged.connect(self._sync_spins_to_scene)
        self.spin_feather.valueChanged.connect(self._sync_spins_to_scene)
        self.cost_hint = ElidedLabel("", "Muted2")
        self.cost_hint.setToolTip(
            "按当前换脸模型、像素增强、是否修复估算；CPU 实测基线，实际会随素材与机器波动")
        self.cost_hint.hide()
        self.plan_card.box.addWidget(self.cost_hint)
        # 引擎状态：3 列紧凑网格（8 个胶囊 + 状态标题共 9 格 = 3 行）
        self.engine_pills: dict[str, Pill] = {}
        eng_grid = QGridLayout()
        eng_grid.setHorizontalSpacing(T.SPACE_XS)
        eng_grid.setVerticalSpacing(T.SPACE_XS)
        self._eng_grid = eng_grid
        eng_grid.addWidget(label("引擎状态", "Muted2"), 0, 0)
        for i, d in enumerate(registry.describe_all()):
            pill = Pill(d["name"], "warn" if (d.get("blocked") or not d["available"]) else "ok")
            pill.setToolTip(self._engine_tooltip(d))
            # 胶囊文字不能反过来决定栏宽：三栏时右栏最宽 320px、最小左栏 272px，
            # 3 列网格每列只有 77~96px，文字过长会把卡片撑出横向滚动。
            pill.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            pill.setMinimumWidth(0)
            self.engine_pills[d["id"]] = pill
            idx = i + 1
            eng_grid.addWidget(pill, idx // 3, idx % 3)
        for col in range(3):
            eng_grid.setColumnStretch(col, 1)
        self.plan_card.box.addLayout(eng_grid)
        self.ai_license_hint = label("", "Muted2", wrap=False)
        self.ai_license_hint.hide()
        self.right_lay.addWidget(self.plan_card)
        self.right_lay.addStretch(1)

        # ---- 目标素材（输入，挂在左栏 Tab「输入」第三张卡）----
        self.target_card = DropCard("目标素材（可选）", accept="jpg,jpeg,png,webp,bmp,mp4,mov,mkv,avi,webm")
        self.target_card.fileDropped.connect(self._drop_target)
        self.target_thumb = FrameCanvas("目标首帧（可拖入图片/视频）", min_height=72, role="thumb")
        self.target_thumb.fileDropped.connect(self._drop_target)
        self.target_thumb_box = CanvasBox(self.target_thumb, max_w=56, max_h=84, thumb=True)
        target_row = QHBoxLayout()
        target_row.setSpacing(8)
        target_row.addWidget(self.target_thumb_box, 0, Qt.AlignmentFlag.AlignTop)
        self.row_target = PathRow(
            "目标素材", "", "file",
            "图片或视频 (*.jpg *.jpeg *.png *.webp *.bmp *.mp4 *.mov *.mkv *.avi)")
        self.row_target.name.hide()
        self.row_target.edit.setPlaceholderText("图片或视频（API 生成可不填）")
        target_row.addWidget(self.row_target, 1)
        self.target_card.box.addLayout(target_row)
        self.input_lay.addWidget(self.target_card)
        self.input_lay.addStretch(1)

        # ---- 卡片 5：最终效果（中央舞台）----
        self.stage_preview = PreviewArea()
        self.stage_preview.setMinimumHeight(0)
        # AI 工作台的素材和结果可能是横图/任意比例；统一画框仍用于确定
        # 舞台尺寸，但画面必须完整显示，不能让 fill 模式把两侧人物裁掉。
        self.stage_preview.set_display_fit("fit")
        self.prev_target = self.stage_preview.canvas_input
        self.res_img = self.stage_preview.canvas_output
        # v6.2.5：舞台「输入素材」画框也接受拖入（等价于把文件拖到目标素材卡）
        self.prev_target.fileDropped.connect(self._drop_target)
        stage = QWidget()
        sv = QVBoxLayout(stage)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(T.SPACE_S)
        stage_head = QHBoxLayout()
        stage_head.setContentsMargins(0, 0, 0, 0)
        stage_head.setSpacing(T.SPACE_S)
        stage_head.addWidget(label("最终效果", "CardTitle"))
        self.stage_hint = label("", "Muted2", wrap=False)
        self.stage_hint.hide()
        stage_head.addWidget(self.stage_hint, 1)
        sv.addLayout(stage_head)
        sv.addWidget(self.stage_preview, 1)

        # 结果摘要条（有结果时才显示，避免空占高度）
        self.res_card = Card()
        self.res_text = ElidedLabel("还没有结果", "PageSub")
        self.res_card.box.addWidget(self.res_text)
        btns = QHBoxLayout()
        btns.setSpacing(6)
        self.btn_result = QPushButton("打开结果")
        self.btn_result.setObjectName("Ghost")
        self.btn_result.setFixedHeight(28)
        self.btn_result.clicked.connect(self._open_result)
        self.btn_report = QPushButton("打开报告")
        self.btn_report.setObjectName("Ghost")
        self.btn_report.setFixedHeight(28)
        self.btn_report.clicked.connect(self._open_report)
        self.btn_diag = QPushButton("诊断")
        self.btn_diag.setObjectName("Ghost")
        self.btn_diag.setFixedHeight(28)
        self.btn_diag.setToolTip("让本地 AI 读任务台账，解释哪里出了问题、下一步怎么办")
        self.btn_diag.clicked.connect(self._diagnose)
        for b in (self.btn_result, self.btn_report, self.btn_diag):
            b.setEnabled(False)
            btns.addWidget(b)
        btns.addStretch(1)
        self.btn_deep = QPushButton("AI 深度优化")
        self.btn_deep.setObjectName("Primary")
        self.btn_deep.setFixedHeight(28)
        self.btn_deep.setToolTip(
            "让大模型自己调用工具（重新融合、补修复、换背景等）继续优化当前结果")
        self.btn_deep.setEnabled(False)
        self.btn_deep.clicked.connect(self._deep_optimize)
        btns.addWidget(self.btn_deep)
        self.res_card.box.addLayout(btns)
        self.chk_model_opt = QCheckBox("允许大模型调用工具优化")
        self.chk_model_opt.setChecked(bool(settings.get("ai_optimize_use_model", False)))
        self.chk_model_opt.setToolTip(
            "开启后，图片任务在导出前会追加一轮大模型工具调用；工具与参数仍受策略层审计")
        self.chk_model_opt.toggled.connect(
            lambda on: settings.set("ai_optimize_use_model", bool(on)))
        self.chk_model_opt.hide()
        self.res_card.hide()
        sv.addWidget(self.res_card)

        # ---- 底部操作条：一行（状态 | 主按钮 | 取消 | 更多 | 进度）----
        action = StudioActionBar()
        self.status = ElidedLabel("待开始", "PageSub")
        action.row.addWidget(self.status, 1)
        self.btn_run = QPushButton("生成方案")
        self.btn_run.setObjectName("Primary")
        self.btn_run.setFixedHeight(34)
        self.btn_run.setMinimumWidth(132)
        self.btn_run.setToolTip("先用基础分析 AI 生成方案；确认无误后再点「确认并生成」")
        self.btn_run.clicked.connect(self._regenerate_preview)
        action.add(self.btn_run)
        self.btn_execute = QPushButton("确认并生成")
        self.btn_execute.setObjectName("Primary")
        self.btn_execute.setFixedHeight(34)
        self.btn_execute.setToolTip("方案确认无误后点这里，开始实际生成")
        self.btn_execute.clicked.connect(self._start)
        self.btn_execute.hide()
        action.add(self.btn_execute)
        self.btn_cancel = QPushButton("取消当前任务")
        self.btn_cancel.setObjectName("Ghost")
        self.btn_cancel.setFixedHeight(34)
        self.btn_cancel.setToolTip("安全取消：排队中的任务立即移出队列；运行中的任务在当前步骤结束后停止")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_current)
        action.add(self.btn_cancel)
        # 低频操作收进「更多」菜单；对象保留，原有 enable/disable 逻辑仍然有效
        self.btn_open = QPushButton("打开输出目录")
        self.btn_open.setObjectName("Ghost")
        self.btn_open.clicked.connect(self._open_out)
        self.btn_open.hide()
        self.btn_resume = QPushButton("继续上次未完成任务")
        self.btn_resume.setObjectName("Ghost")
        self.btn_resume.setToolTip("视频中断后可从最后一个分片继续，已完成的分片不会重算")
        self.btn_resume.clicked.connect(self._start_resume)
        self.btn_resume.setEnabled(False)
        self.btn_resume.hide()
        more_btn = QToolButton()
        more_btn.setObjectName("Ghost")
        more_btn.setText("更多 ▾")
        more_btn.setFixedHeight(34)
        more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more_menu = QMenu(more_btn)
        act_out = QAction("打开输出目录", more_menu)
        act_out.triggered.connect(lambda: self._open_out())
        more_menu.addAction(act_out)
        act_resume = QAction("继续上次未完成任务", more_menu)
        act_resume.triggered.connect(
            lambda: self._start_resume() if self.btn_resume.isEnabled() else None)
        more_menu.addAction(act_resume)
        act_log = QAction("查看执行日志", more_menu)
        act_log.triggered.connect(lambda: self._show_text_dialog("执行日志", self.log_view))
        more_menu.addAction(act_log)
        more_btn.setMenu(more_menu)
        action.add(more_btn)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(140)
        action.add(self.bar)

        shell = StudioShell(head, rail, stage, action,
                            rail_width=T.STUDIO_RAIL_W,
                            rail_min_width=T.STUDIO_RAIL_MIN_W,
                            stage_min_width=T.STUDIO_STAGE_MIN_W,
                            stage_min_height=T.STUDIO_STAGE_MIN_H,
                            right=self.right_body,
                            right_width=T.STUDIO_RIGHT_W,
                            right_min_width=T.STUDIO_RIGHT_MIN_W)
        self.shell = shell
        self.area = shell
        # v6.3.2：AI 页内置视图栈：0=原单任务工作台，1=AI 工作台（多镜头/项目管理）
        self.view_stack = QStackedWidget()
        self.view_stack.addWidget(shell)
        self.workbench_panel = WorkbenchPanel(self.mw, self)
        self.view_stack.addWidget(self.workbench_panel)
        self.view_stack.setCurrentIndex(0)
        self._wb_mode = False
        self.v.addWidget(self.view_stack)
        self._apply_three_col(False)

        # 预览/结果都在中央舞台；左栏缩略图只做快速确认
        self.row_source.edit.editingFinished.connect(self._update_media_preview)
        self.row_target.edit.editingFinished.connect(self._update_media_preview)
        # 「浏览」写入路径只触发 textChanged；如果只监听 editingFinished，
        # 选完文件要等回车/失焦才刷新预览。这里做 180ms 防抖，兼顾手输路径。
        self._media_preview_timer = QTimer(self)
        self._media_preview_timer.setSingleShot(True)
        self._media_preview_timer.timeout.connect(self._update_media_preview)
        self.row_source.changed.connect(lambda _v: self._media_preview_timer.start(180))
        self.row_target.changed.connect(lambda _v: self._media_preview_timer.start(180))

        # ---- 运行态初始化（只能执行一次；以前误放在 resizeEvent 里会重置任务状态）----
        self._sync_ai_btn(True)
        self._result: dict = {}
        self._task_id = ""
        self._face_detector = None
        self._media_cache: dict = {}
        self._worker: _Worker | None = None
        self._preview_worker: _PreviewWorker | None = None
        self._preview: dict | None = None
        self._preview_key = None
        self._force_restore = False
        self._resume_worker: _ResumeWorker | None = None
        self._opt: _OptWorker | None = None
        self._api_worker = None
        self._enhance_worker = None
        self._api_edit_owner = ""
        self._resume_items: list[dict] = []
        self._ai_job = None
        self._resume_job = None
        self._busy = False
        self._loading_spins = False
        self.person_checks: dict[int, QCheckBox] = {}
        self.person_flow = QHBoxLayout()
        self.person_hint = label("", "Muted2", wrap=True)
        self._person_owner = ""
        self._refresh_ai_pill()
        self._refresh_image_ai_list()
        self._refresh_resume()
        self._sync_persons()
        self._update_media_preview()
        try:
            self.mw.jobs.changed.connect(self._on_job_changed)
        except Exception as exc:
            note_swallowed('app/ui/ai_page.py:787 AiPage.build', exc)

    @staticmethod
    def _engine_tooltip(d: dict) -> str:
        model = d.get("model_version") or ""
        sha = (d.get("sha256") or "")[:12]
        return (f"{d['desc']}｜版本 {d.get('version') or '-'}"
                + (f"｜模型 {model}" if model else "")
                + (f"｜SHA {sha}…" if sha else "")
                + f"｜可热更换 {'是' if d.get('hot_swap') else '否'}"
                + f"｜许可 {d.get('license') or '-'}｜{d.get('block_reason') or d['reason']}")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        shell = getattr(self, "shell", None)
        if shell is not None:
            avail = shell.available_width()
            shell.set_compact(avail < T.STUDIO_BREAKPOINT_W)
            self._apply_three_col(self.width() >= T.STUDIO_THREE_COL_W)

    def _apply_three_col(self, wide: bool) -> None:
        """宽屏三栏（输入 | 画布 | AI与方案）；两栏时把 right_body 放进左栏第二个 Tab。"""
        shell = getattr(self, "shell", None)
        body = getattr(self, "right_body", None)
        if shell is None or body is None or getattr(shell, "right_lay", None) is None:
            return
        wide = bool(wide)
        if self._three_col == wide:
            return
        self._three_col = wide
        host_lay = self.shell.right_lay
        if wide:
            if self.ai_tab_lay.indexOf(body) >= 0:
                self.ai_tab_lay.removeWidget(body)
            if host_lay.indexOf(body) < 0:
                host_lay.insertWidget(0, body)
            self.shell.right_scroll.setVisible(True)
            try:
                self.rail_tabs.setTabVisible(1, False)
            except Exception as exc:
                note_swallowed('app/ui/ai_page.py:827 AiPage._apply_three_col', exc)
        else:
            if host_lay.indexOf(body) >= 0:
                host_lay.removeWidget(body)
            if self.ai_tab_lay.indexOf(body) < 0:
                self.ai_tab_lay.insertWidget(0, body)
            self.shell.right_scroll.setVisible(False)
            try:
                self.rail_tabs.setTabVisible(1, True)
            except Exception as exc:
                note_swallowed('app/ui/ai_page.py:837 AiPage._apply_three_col', exc)

    # ------------------------------------------------------------------
    # v6.3.2：单任务视图 <-> AI 工作台视图
    # ------------------------------------------------------------------
    def _toggle_workbench(self, on: bool) -> None:
        self._wb_mode = bool(on)
        stack = getattr(self, "view_stack", None)
        if stack is not None:
            stack.setCurrentIndex(1 if self._wb_mode else 0)
        if self._wb_mode and getattr(self, "workbench_panel", None) is not None:
            self.workbench_panel.refresh()
        if hasattr(self, "btn_mode"):
            self.btn_mode.setText("返回单任务模式" if self._wb_mode else "工作台模式")

    def show_workbench(self) -> None:
        """切换到 AI 工作台视图（供任务中心定位项目时调用）。"""
        if hasattr(self, "btn_mode"):
            self.btn_mode.setChecked(True)
        else:
            self._toggle_workbench(True)

    def show_single(self) -> None:
        if hasattr(self, "btn_mode"):
            self.btn_mode.setChecked(False)
        else:
            self._toggle_workbench(False)

    def open_workbench_project(self, path: str, shot_id: str = "") -> bool:
        """在 AI 工作台中打开指定项目（并可选选中某个镜头）。"""
        self.show_workbench()
        panel = getattr(self, "workbench_panel", None)
        if panel is None:
            return False
        return bool(panel.open_project(path, shot_id=shot_id))

    def apply_density(self, density: str) -> None:
        m = T.density_metrics(density)
        shell = getattr(self, "shell", None)
        if shell is not None:
            shell.apply_density(density)
        th = T.thumb_size(density)
        for attr in ("prev_source_box", "target_thumb_box"):
            box = getattr(self, attr, None)
            if box is not None:
                box.set_thumb_size(*th)
        pad_v, pad_h = m["card_pad"]
        # v6.3.2：致密档（窗口高 < 600）把卡片内间距从 4 收到 2。
        # 1024×640 下「AI 与方案」两张卡片合计可省约 24px，左栏不再出现 11px 纵向滚动；
        # 舒适/紧凑档保持原间距不变。
        card_gap = 2 if density == "dense" else (int(m["gap"]) // 2 or 6)
        for card in self.findChildren(Card):
            card.apply_density(pad_v, pad_h, card_gap)
        # v6.3.2.1：做图 AI 选择卡片内 5 个 API 类型占 3 行，行距固定收紧到 2，
        # 避免 1024×640 / 1280×680 因新增 YL5API 出现纵向滚动（其它卡片保持密度间距）
        select_layout = getattr(self, "ai_select_layout", None)
        if select_layout is not None:
            select_layout.setSpacing(2)
            select_layout.invalidate()
        select_card = getattr(self, "ai_select_card", None)
        if select_card is not None:
            lm = select_card.box.contentsMargins()
            select_card.box.setContentsMargins(lm.left(), max(2, lm.top() - 4),
                                               lm.right(), max(2, lm.bottom() - 4))
            select_card.box.invalidate()
            select_card.updateGeometry()
        for lay in (getattr(self, "input_lay", None), getattr(self, "ai_tab_lay", None),
                    getattr(self, "right_lay", None)):
            if lay is not None:
                lay.setSpacing(int(m["gap"]))
        # 致密档（页面高 < 600）左栏「AI 与方案」页签只差 2px 就会溢出滚动：
        # 把引擎胶囊网格的行距从 4 收到 2，换来 4px 余量。
        grid = getattr(self, "_eng_grid", None)
        if grid is not None:
            grid.setVerticalSpacing(2 if density == "dense" else T.SPACE_XS)
            grid.invalidate()
        # 上面改了间距，必须让页签与容器重新上报最小尺寸，否则滚动区仍用旧缓存
        for w in (getattr(self, "input_tab", None), getattr(self, "ai_tab", None),
                  getattr(self, "right_body", None), getattr(self, "rail_tabs", None)):
            if w is not None:
                w.updateGeometry()

    def reset_scroll(self) -> None:
        shell = getattr(self, "shell", None)
        if shell is None:
            return
        for sc in (getattr(shell, "rail_scroll", None),
                   getattr(shell, "right_scroll", None)):
            if sc is not None:
                try:
                    sc.verticalScrollBar().setValue(0)
                except Exception as exc:
                    note_swallowed('app/ui/ai_page.py:916 AiPage.reset_scroll', exc)

    def _show_text_dialog(self, title: str, widget: QPlainTextEdit) -> None:
        """弹窗查看技术参数/执行日志；关闭后把控件放回隐藏容器，避免被销毁。"""
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(620, 460)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        holder = getattr(self, "_detail_holder", None)
        if holder is not None and holder.layout() is not None:
            holder.layout().removeWidget(widget)
        lay.addWidget(widget, 1)
        widget.show()
        row = QHBoxLayout()
        row.addStretch(1)
        btn = QPushButton("关闭")
        btn.clicked.connect(dlg.accept)
        row.addWidget(btn)
        lay.addLayout(row)
        dlg.exec()
        lay.removeWidget(widget)
        if holder is not None and holder.layout() is not None:
            holder.layout().addWidget(widget)
        widget.hide()

    # ------------------------------------------------------------------
    def _sync_ai_btn(self, on: bool) -> None:
        self.chk_ai.setText("AI 规划（开）" if on else "AI 规划（关）")
        # 切换 AI 规划模式
        if on:
            available, msg = ollama_client.available()
            if available:
                self.status.setText("基础分析 AI 就绪：llama.cpp 本地推理")
            else:
                self.status.setText(f"基础分析 AI 未就绪：{msg}；先用规则引擎生成方案")
        else:
            self.status.setText("已切换至规则引擎模式")

    # ------------------------------------------------------------------
    # 做图 AI 选择列表：7 个选项，API（需密钥激活）/ 本地（需下载模型）
    # ------------------------------------------------------------------
    def _refresh_image_ai_list(self) -> None:
        """刷新 7 个做图 AI 的选中态与状态提示。"""
        kind, key = image_ai.selected()
        api_status = image_ai.api_status()
        local_status = image_ai.local_status()
        for name, btn in getattr(self, "ai_type_buttons", {}).items():
            info = api_status.get(name) or {}
            btn.blockSignals(True)
            btn.setChecked(kind == "api" and name == key)
            btn.blockSignals(False)
            # 按钮主体显示厂商品牌名，内部编号放到提示里，避免只看到 YL1API 这类代号
            short = str(info.get("vendor") or name)
            short = {"Google Gemini": "Gemini", "OpenAI GPT": "GPT",
                     "阿里云 MaaS": "阿里 MaaS"}.get(short, short)
            btn.setText(short + (" ✔" if info.get("activated") else ""))
            btn.setToolTip(
                f"{info.get('label') or name} · {info.get('vendor') or ''}："
                f"{info.get('note') or ''}")
        for name, pair in getattr(self, "ai_local_buttons", {}).items():
            btn, dbtn = pair
            info = local_status.get(name) or {}
            btn.blockSignals(True)
            btn.setChecked(kind == "local" and name == key)
            btn.blockSignals(False)
            btn.setText(f"{info.get('label') or name}"
                        + (" · 权重已下载" if info.get("installed") else ""))
            dbtn.setText("权重已下载" if info.get("installed") else "下载")
        if hasattr(self, "api_key_box"):
            self.api_key_box.setVisible(kind == "api")
        if hasattr(self, "api_key_status"):
            self.api_key_status.setText(image_ai.masked_key(key))
        if (hasattr(self, "api_base_edit") and kind == "api"
                and image_ai.get_api(key)):
            if self._api_edit_owner != key:
                self.api_base_edit.setText(image_ai.api_base_url(key))
                self.api_model_edit.setText(image_ai.api_model(key))
                self._api_edit_owner = key
        ok, msg = image_ai.readiness(key)
        if hasattr(self, "ai_select_status"):
            self.ai_select_status.setText(("已就绪：" if ok else "未就绪：") + msg)
        if hasattr(self, "api_key_status"):
            api = image_ai.get_api(key)
            if api:
                self.api_key_edit.setPlaceholderText(
                    f"粘贴 {api.label}（{api.provider} 接口）API 密钥；激活后加密保存，界面不回显")

    def _selected_image_ai(self) -> str:
        return image_ai.selected()[1]

    def _on_ai_type_selected(self, key: str) -> None:
        image_ai.set_selected("api", key)
        self._refresh_image_ai_list()

    def _on_local_model_selected(self, key: str) -> None:
        image_ai.set_selected("local", key)
        self._refresh_image_ai_list()

    def _activate_api_key(self) -> None:
        """v6.0.1：后台线程用真实密钥验证，通过才激活（界面不阻塞）。"""
        from .api_activation import run_api_activation
        key = self._selected_image_ai()
        api = image_ai.get_api(key)
        if not api:
            QMessageBox.information(self, "作图 AI", "请先在列表中选择一个 API 接口类型的作图 AI。")
            return
        secret = self.api_key_edit.text().strip()
        base = self.api_base_edit.text().strip() if hasattr(self, "api_base_edit") else ""
        model = self.api_model_edit.text().strip() if hasattr(self, "api_model_edit") else ""
        if not secret:
            self._set_api_error("请先粘贴 API 密钥，再点击「激活」。")
            self.api_key_edit.setFocus()
            return
        res = run_api_activation(self, self.mw, key, secret,
                                 base_url=base or None, model=model or None)
        if res.get("saved"):
            self.api_key_edit.clear()
            self._set_api_error("")
        else:
            msg = str(res.get("message") or "验证失败")
            hint = str(res.get("hint") or "")
            self._set_api_error(msg + (f"｜{hint}" if hint else ""))
        self._refresh_image_ai_list()
        if res.get("saved") and hasattr(self, "api_base_edit"):
            self.api_base_edit.setText(image_ai.api_base_url(key))
            self.api_model_edit.setText(image_ai.api_model(key))

    def _set_api_error(self, text: str) -> None:
        """在密钥行下方显示/隐藏激活失败原因。"""
        box = getattr(self, "api_error", None)
        if box is None:
            return
        text = (text or "").strip()
        box.setText(text)
        box.setVisible(bool(text))

    def _open_api_endpoint(self) -> None:
        from .api_activation import open_endpoint_dialog
        key = self._selected_image_ai()
        if not image_ai.get_api(key):
            QMessageBox.information(self, "作图 AI", "请先选择一个 API 接口类型的作图 AI。")
            return
        if open_endpoint_dialog(self, key):
            self._api_edit_owner = ""
            self._refresh_image_ai_list()

    def _on_local_model_download(self, key: str) -> None:
        model = model_download.get(key)
        if not model:
            return
        image_ai.set_selected("local", key)
        self._refresh_image_ai_list()
        installed = model_download.is_installed(key)
        check = model_download.hardware_check(key)
        lines = [
            f"{model.label}：{model.components_text}",
            f"最低运行模型配置：{model.min_config_text}",
            f"项目总运行配置提示：{model.total_config_text}",
            check.get("detail", ""),
        ]
        for w in check.get("warnings") or []:
            lines.append("⚠ " + w)
        if installed:
            lines.append("当前状态：权重文件存在，但本地推理后端未接入，不能用于生成。")
        else:
            lines.append("点击「下载」后在后台下载权重并检查长度及本地 SHA256 记录；"
                         "未核对可信发布哈希，且当前没有本地推理后端。")
        if not QMessageBox.question(
                self, "本地 YL 模型配置提示", "\n".join(x for x in lines if x),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes if check.get("ok") else QMessageBox.StandardButton.No
        ) == QMessageBox.StandardButton.Yes:
            return
        if installed:
            return
        from .model_download_dialog import start_local_model_download
        start_local_model_download(self, self.mw, key)

    def _sync_spins_to_scene(self, _value: float = 0.0) -> None:
        """把 AI 页的阈值/羽化写回当前场景，避免两套参数各说各话。"""
        if getattr(self, "_loading_spins", False):
            return
        sc = getattr(self.mw, "scene", None)
        if sc is None:
            return
        try:
            sc.set_param("face", "similarity_threshold", float(self.spin_threshold.value()))
            sc.set_param("blend", "feather", float(self.spin_feather.value()))
            self.mw.mark_dirty()
        except Exception as exc:
            note_swallowed('app/ui/ai_page.py:1107 AiPage._sync_spins_to_scene', exc)

    def _load_spins_from_scene(self) -> None:
        sc = getattr(self.mw, "scene", None)
        if sc is None:
            return
        try:
            self._loading_spins = True
            self.spin_threshold.setValue(float(sc.param("face", "similarity_threshold", 0.45)))
            self.spin_feather.setValue(float(sc.param("blend", "feather", 0.22)))
        except (TypeError, ValueError) as exc:
            note_swallowed('app/ui/ai_page.py:1118 AiPage._load_spins_from_scene', exc)
        finally:
            self._loading_spins = False

    def _preview_frame(self, path: str):
        """图片直接读取；视频取约 12% 处的一帧。返回（帧, 说明）。"""
        p = Path(path)
        if p.suffix.lower() in VIDEO_EXT:
            thumb = make_thumbnail(
                path, TEMP_DIR / "ui_previews" / f"{p.stem}_{abs(hash(path))}.jpg")
            frame = imread_unicode(thumb) if thumb else None
            return frame, f"{p.name} · 视频首帧"
        return imread_unicode(path), p.name

    def _source_headshot(self, path: str):
        """来源照片：识别人脸后只裁出一张竖版大头照用于呈现。"""
        try:
            stamp = os.path.getmtime(path)
        except OSError:
            stamp = 0
        key = f"head:{path}:{stamp}"
        cached = self._media_cache.get(key)
        if cached is not None:
            return cached
        img = imread_unicode(path)
        if img is None:
            return None, "来源照片无法读取"
        if self._face_detector is None:
            try:
                self._face_detector = FaceDetector()
            except Exception:
                self._face_detector = False
        crop, found = headshot_from_image(
            img, None, self._face_detector or None)
        if crop is not None and found:
            result = (crop, f"已自动识别人脸 · 大头照 {crop.shape[1]}×{crop.shape[0]}")
        else:
            result = (img, f"{Path(path).name} · 未识别到清晰人脸，暂显示整张照片")
        self._media_cache[key] = result
        return result

    def _drop_source(self, path: str) -> None:
        """把文件拖到参考照片卡 / 来源画框：只接受图片。"""
        path = str(path or "").strip()
        if not path or Path(path).suffix.lower() not in IMAGE_EXT or not Path(path).is_file():
            self.mw.status_message("参考照片只支持图片文件（jpg / png / webp / bmp）")
            return
        self.row_source.set_value(path)
        self._update_media_preview()
        self.mw.status_message(f"已拖入参考照片：{Path(path).name}")

    def _drop_target(self, path: str) -> None:
        """把文件拖到目标素材卡 / 目标缩略图 / 舞台输入画框：图片或视频。"""
        path = str(path or "").strip()
        if not path:
            return
        ext = Path(path).suffix.lower()
        if (ext not in IMAGE_EXT and ext not in VIDEO_EXT) or not Path(path).is_file():
            self.mw.status_message("目标素材只支持图片或视频文件")
            return
        self.row_target.set_value(path)
        self._update_media_preview()
        self.mw.status_message(f"已拖入目标素材：{Path(path).name}")

    def _update_media_preview(self) -> None:
        """来源只呈现大头照；目标素材与结果都按统一画框显示。"""
        src = self.row_source.value().strip()
        if src and Path(src).exists():
            frame, caption = self._source_headshot(src)
            if frame is not None:
                self.prev_source.set_frame(frame, caption)
            else:
                self.prev_source.clear("来源照片无法读取")
        else:
            self.prev_source.clear("来源照片未选择：选定后自动识别人脸并裁剪大头照")
        tgt = self.row_target.value().strip()
        if tgt and Path(tgt).exists():
            frame, caption = self._preview_frame(tgt)
            if frame is not None:
                self.target_thumb.set_frame(frame, caption)
            else:
                self.target_thumb.clear("目标素材无法读取")
            # 中央舞台用 PreviewArea：视频可直接播放，输出页复用同一画框
            kind = "video" if Path(tgt).suffix.lower() in VIDEO_EXT else "image"
            self.stage_preview.load_target(
                {"path": tgt, "kind": kind, "name": Path(tgt).name})
        else:
            self.target_thumb.clear("目标素材未选择")
            self.stage_preview.load_target(None)
        # AI 工作台无论图片还是视频都优先完整呈现，避免按竖屏画框裁掉两侧。
        self.stage_preview.set_display_fit("fit")
        self._refresh_cost_hint()

    def _set_cost_hint(self, text: str) -> None:
        self.cost_hint.setText(str(text or ""))
        self.cost_hint.setVisible(bool(str(text or "").strip()))

    def _refresh_cost_hint(self, plan: dict | None = None) -> None:
        """按当前画质配置与目标素材，给出"预计耗时"量级提示。"""
        from ..core import estimate
        if not hasattr(self, "cost_hint"):
            return
        path = self.row_target.value().strip()
        if not path or not Path(path).exists():
            self._set_cost_hint("")
            return
        current = plan if plan is not None else ((self._preview or {}).get("plan") or {})
        steps = current.get("steps") or []
        with_restore = bool(current.get("restore")) or any(
            s.get("engine") == "restore_faces" for s in steps)
        if not current:
            with_restore = bool(getattr(self, "_force_restore", False))
        try:
            if Path(path).suffix.lower() in VIDEO_EXT:
                frames, fps = 0, 0.0
                cap = cv2.VideoCapture(path)
                try:
                    frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
                finally:
                    cap.release()
                picked = [pid for pid, cb in self.person_checks.items() if cb.isChecked()]
                faces = len(picked) if picked else 1
                self._set_cost_hint(estimate.video_hint(
                    frames, faces, fps=fps, with_restore=with_restore,
                    assume_all_faces=not picked))
            else:
                self._set_cost_hint(estimate.image_hint(with_restore=with_restore))
        except Exception as exc:
            self._set_cost_hint(f"耗时估算不可用：{exc}")

    def _refresh_ai_pill(self) -> None:
        ok, msg = ollama_client.available()
        self.ai_pill.setText("AI 调度就绪" if ok else "AI 不可用·规则兜底")
        self.ai_pill.set_kind("ok" if ok else "warn")
        self.ai_pill.setToolTip(msg)

    def _restore_requested(self) -> bool:
        """读取参数中心「换脸后修复画质」；场景不存在时按关闭处理。"""
        sc = getattr(self.mw, "scene", None)
        if sc is None:
            return False
        try:
            return bool(sc.param("blend", "restore", False))
        except Exception:
            return False

    def _fill_rows_from_scene(self) -> None:
        """把当前场景已导入的素材回填到路径框，避免两套素材入口各说各话。"""
        prj, sc = getattr(self.mw, "project", None), getattr(self.mw, "scene", None)
        if not (prj and sc):
            return

        def pick(current: str, rec: dict | None) -> str:
            if not rec or not rec.get("path"):
                return current
            project_path = str(rec["path"])
            if not current:
                return project_path
            # 同一个文件的手输/外部路径 → 换成项目内副本，保证
            # scene.source_id / target_id 与界面显示的是同一份素材。
            if Path(current).name == Path(project_path).name:
                return project_path
            return current

        try:
            if sc.source_id:
                src = prj.source(sc.source_id)
                value = pick(self.row_source.value(), src)
                if value and value != self.row_source.value():
                    self.row_source.set_value(value)
            if sc.target_id:
                tgt = prj.target(sc.target_id)
                value = pick(self.row_target.value(), tgt)
                if value and value != self.row_target.value():
                    self.row_target.set_value(value)
        except Exception as exc:
            note_swallowed('app/ui/ai_page.py:1295 AiPage._fill_rows_from_scene', exc)

    def refresh(self) -> None:
        if getattr(self, "_wb_mode", False) and getattr(self, "workbench_panel", None):
            self.workbench_panel.refresh()
        self._fill_rows_from_scene()
        self._load_spins_from_scene()
        self._refresh_ai_pill()
        self._refresh_image_ai_list()
        self._refresh_resume()
        self._sync_persons()
        self._update_media_preview()
        for d in registry.describe_all():
            p = self.engine_pills.get(d["id"])
            if p:
                # 胶囊只显示引擎名：3 列网格最窄列约 77px，再拼「·就绪/·缺失/·禁用」
                # 会把卡片最小宽撑到 340px（超出右栏 320px / 最小左栏 272px）。
                # 状态用颜色（ok/warn）+ tooltip 全文表达。
                p.setText(str(d["name"]))
                p.set_kind("warn" if (d.get("blocked") or not d["available"]) else "ok")
                model = d.get("model_version") or ""
                sha = (d.get("sha256") or "")[:12]
                p.setToolTip(
                    f"{d['desc']}｜版本 {d.get('version') or '-'}"
                    + (f"｜模型 {model}" if model else "")
                    + (f"｜SHA {sha}…" if sha else "")
                    + f"｜可热更换 {'是' if d.get('hot_swap') else '否'}"
                    + f"｜许可 {d.get('license') or '-'}｜{d.get('block_reason') or d['reason']}")
        block = models.model_block_reason("inswapper") or models.model_block_reason("arcface")
        if block:
            self.ai_license_hint.setText("许可限制：" + block)
            self.ai_license_hint.setStyleSheet("color:#F0A33A;")
            if not (self._worker and self._worker.isRunning()):
                self.btn_run.setEnabled(False)
                self.btn_run.setText("许可限制下已禁用")
                self.btn_run.setToolTip(block)
                self.btn_resume.setEnabled(False)
        else:
            self.ai_license_hint.setText(models.license_notice())
            self.ai_license_hint.setStyleSheet("color:#8B99AC;")
            if not self._ai_busy() and not (self._preview or {}).get("questions"):
                self.btn_run.setEnabled(True)
                pending = bool(self._preview) and not (self._preview or {}).get("questions")
                if self.btn_run.text() in ("许可限制下已禁用", "生成方案", "确认并生成"):
                    self.btn_run.setText("重新生成方案" if pending else "生成方案")
                if pending:
                    self.btn_execute.setEnabled(True)
                    self.btn_execute.setText("开始合成")
                    self.btn_execute.show()
                else:
                    self.btn_execute.hide()

    def _refresh_resume(self) -> None:
        self._resume_items = assistant.find_resumable(str(OUTPUTS_DIR))
        busy = self._ai_busy()
        if not self._resume_items:
            self.btn_resume.setText("继续上次未完成任务")
            self.btn_resume.setEnabled(False)
            return
        it = self._resume_items[-1]
        more = f"（另有 {len(self._resume_items) - 1} 个）" if len(self._resume_items) > 1 else ""
        self.btn_resume.setText(
            f"继续上次任务（{it['done_frames']}/{it['total_frames']} 帧）{more}")
        lines = [f"目标：{x['target']}｜{x['done_frames']}/{x['total_frames']} 帧｜"
                 f"中断于 {x['updated']}" for x in self._resume_items[-3:]]
        lines.append("点击续跑最新一个；其余可在输出目录的 resume_*.json 里查到")
        self.btn_resume.setToolTip("\n".join(lines))
        self.btn_resume.setEnabled(not busy)

    # ------------------------------------------------------------------
    def _target_record(self) -> dict | None:
        path = self.row_target.value().strip()
        prj = getattr(self.mw, "project", None)
        if not prj or not path:
            return None
        real = os.path.normcase(os.path.abspath(path))
        for t in prj.targets:
            if os.path.normcase(os.path.abspath(t.get("path", ""))) == real:
                return t
        return None

    def _sync_persons(self) -> None:
        """v6.0.0：不再提供手动勾选人物，按画面里全部人脸自动处理。

        保留 ``person_checks`` / ``person_flow`` / ``person_hint`` 以兼容
        历史调用与自测脚本；界面不显示勾选框。
        """
        path = self.row_target.value().strip()
        owner = os.path.normcase(os.path.abspath(path)) if path else ""
        for cb in self.person_checks.values():
            self.person_flow.removeWidget(cb)
            cb.deleteLater()
        self.person_checks.clear()
        self._person_owner = owner
        rec = self._target_record()
        persons = sorted((rec or {}).get("persons") or [],
                         key=lambda p: int(p.get("pid") or 0))
        if not persons:
            self.person_hint.setText(
                "参考照片会自动识别人脸并裁出大头照；目标画面按全部人脸自动处理")
        else:
            self.person_hint.setText(
                f"自动识别到 {len(persons)} 个人物：生成时按画面里全部人脸自动处理")
        self._refresh_cost_hint()

    def _person_thumbs(self) -> dict[int, str]:
        rec = self._target_record()
        persons = (rec or {}).get("persons") or []
        thumbs = {int(p.get("pid") or 0): p.get("thumb", "") for p in persons}
        return {pid: thumbs[pid] for pid, cb in self.person_checks.items()
                if cb.isChecked() and thumbs.get(pid)}

    # ------------------------------------------------------------------
    def _check_inputs(self, src: str, tgt: str) -> str:
        """开始前把能提前发现的问题说清楚，别等跑一半才报错。返回空串表示通过。"""
        src_ext = Path(src).suffix.lower()
        tgt_ext = Path(tgt).suffix.lower()
        if src_ext not in IMAGE_EXT:
            return f"来源照片格式不支持：{src_ext or '（无扩展名）'}。请用 JPG / PNG / WEBP。"
        if tgt_ext not in IMAGE_EXT + VIDEO_EXT:
            return (f"目标素材格式不支持：{tgt_ext or '（无扩展名）'}。"
                    "请用 JPG / PNG / WEBP，或 MP4 / MOV / MKV / AVI。")
        if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(tgt)):
            return "来源照片和目标素材是同一个文件，换脸没有意义；请换一个目标素材。"
        try:
            os.makedirs(OUTPUTS_DIR, exist_ok=True)
            probe = Path(OUTPUTS_DIR) / ".write_test"
            probe.write_text("ok", "utf-8")
            probe.unlink()
        except Exception as exc:
            return f"输出目录不可写：{exc}。请检查磁盘空间或权限。"
        return ""

    def _lock_inputs(self, busy: bool) -> None:
        """处理中锁住素材与人物选择，避免界面显示和正在跑的参数不一致。"""
        self._busy = busy
        for w in (self.row_source, self.row_target, self.req, self.chk_ai,
                  self.chk_full_quality):
            w.setEnabled(not busy)
        for cb in self.person_checks.values():
            cb.setEnabled(not busy)

    def _cancel_current(self) -> None:
        job = self._ai_job or self._resume_job
        if not job:
            self.btn_cancel.setEnabled(False)
            return
        self.mw.jobs.cancel(job.id)
        self.btn_cancel.setEnabled(False)
        self.status.setText("取消请求已提交：排队任务会立即移出队列，运行中任务在当前步骤结束后停止")

    def _refresh_cancel(self) -> None:
        job = self._ai_job or self._resume_job
        self.btn_cancel.setEnabled(bool(job and getattr(job, "status", "")
                                       in ("排队中", "处理中")))

    def _on_job_changed(self) -> None:
        """队列状态变化时同步取消按钮；排队任务被取消后解锁界面。"""
        job = self._ai_job or self._resume_job
        if not job:
            self.btn_cancel.setEnabled(False)
            return
        self.btn_cancel.setEnabled(job.status in ("排队中", "处理中"))
        if job.status == "已取消" and not self._result:
            self._ai_job = None
            self._resume_job = None
            self.bar.setValue(0)
            self.btn_run.setText("生成方案")
            self.btn_run.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self._lock_inputs(False)
            self.status.setText("任务已取消；素材与结果均未改动")

    def _ai_busy(self) -> bool:
        return bool(self._worker and self._worker.isRunning()) or bool(
            self._resume_worker and self._resume_worker.isRunning()) or bool(
            self._preview_worker and self._preview_worker.isRunning()) or bool(
            self._api_worker and self._api_worker.isRunning()) or bool(
            self._enhance_worker and self._enhance_worker.isRunning()) or any(
            getattr(j, "status", "") in ("排队中", "处理中")
            for j in getattr(self.mw, "jobs").jobs)

    @button_guard("ai_start_resume", cooldown_ms=1000)
    def _start_resume(self) -> None:
        if not self._resume_items:
            return
        if self._ai_busy():
            return
        it = self._resume_items[-1]
        self.plan_view.clear()
        self.plan_human.setText("正在从断点续跑视频……")
        self.question_box.hide()
        self.log_view.clear()
        self.bar.setValue(0)
        self.btn_run.setEnabled(False)
        self.btn_resume.setEnabled(False)
        self.btn_diag.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.status.setText(f"续跑：已完成 {it['done_frames']}/{it['total_frames']} 帧，从断点继续")
        self._lock_inputs(True)
        stamp = it["stamp"]

        def launch(job):
            inner = _ResumeWorker(str(OUTPUTS_DIR), stamp, self)
            adapter = _AiJobAdapter(job, inner, self._on_progress, self._on_done,
                                    self._on_failed, self)
            self._resume_worker = adapter
            return adapter

        try:
            self._resume_job = self.mw.jobs.submit_task(
                f"AI 续跑 · {Path(it.get('target', '视频')).name}", "ai_video",
                {"target": it.get("target", ""), "purpose": "resume", "stamp": stamp},
                JobOptions(restore=True, resolution="1080p"), launcher=launch, scene_id="")
        except RuntimeError as exc:
            self._lock_inputs(False)
            self._on_failed(str(exc))
            return
        self.btn_cancel.setEnabled(True)

    # ------------------------------------------------------------------
    def _preview_signature(self, src: str, tgt: str) -> tuple:
        return (os.path.normcase(os.path.abspath(src)),
                os.path.normcase(os.path.abspath(tgt)),
                self.req.text().strip(),
                bool(self.chk_ai.isChecked()), bool(self.chk_full_quality.isChecked()),
                bool(self._force_restore), self._restore_requested(),
                tuple(sorted(self._person_thumbs().items())))

    def _effective_inputs(self) -> tuple[str, str, str]:
        """v6.0.0 输入合并：参考照片可选、目标素材可选，返回 (src, tgt, 模式)。

        模式：
        - ``swap``：参考照片 + 目标素材都有 → 本地换脸合成；
        - ``enhance``：只给了参考照片或只给了目标素材 → 对素材做增强/修复生成；
        - ``api``：只有文字描述 → 走 API 类型作图 AI 生成。
        """
        src = self.row_source.value().strip()
        tgt = self.row_target.value().strip()
        src_ok = bool(src) and os.path.exists(src)
        tgt_ok = bool(tgt) and os.path.exists(tgt)
        if src_ok and tgt_ok:
            return src, tgt, "swap"
        if src_ok:
            return src, src, "enhance"
        if tgt_ok:
            return tgt, tgt, "enhance"
        return "", "", "api"

    def _regenerate_preview(self) -> None:
        """主按钮「重新生成方案」：丢弃已缓存方案，强制重新规划，不直接提交执行。"""
        self._preview = None
        self._preview_key = None
        self._start()

    @button_guard("ai_start", cooldown_ms=1000)
    def _start(self) -> None:
        block = models.model_block_reason("inswapper") or models.model_block_reason("arcface")
        if block:
            QMessageBox.warning(self, "许可限制", block)
            return
        text = self.req.text().strip()
        src, tgt, mode = self._effective_inputs()
        if mode == "api":
            # 纯文字生成才强制要求描述；本地换脸/增强模式下描述、风格偏好、额外要求默认可选
            if not text:
                QMessageBox.warning(
                    self, "缺少文字描述",
                    "纯文字生成需要先写下要生成的内容；若做本地换脸，请先上传身份源和目标素材，描述可留空。")
                return
            # 只有文字描述：直接用 API 类型作图 AI 生成
            kind, key = image_ai.selected()
            if kind != "api":
                QMessageBox.warning(
                    self, "缺少素材",
                    "本地生成流程需要参考照片或目标素材；只写文字时请选择 API 类型作图 AI。")
                return
            self._generate_with_api(key, text)
            return
        # 模型就绪检查：未就绪时弹引导对话框，跳转设置页检查随包模型
        if not require_model_ready(self, self.mw.engine,
                                   lambda: self.mw.navigate("settings")):
            return
        if mode == "swap":
            problem = self._check_inputs(src, tgt)
        else:
            problem = self._check_single_material(src)
        if problem:
            QMessageBox.warning(self, "素材检查未通过", problem)
            return
        if self._ai_busy():
            QMessageBox.information(self, "任务队列正忙",
                                    "当前有任务在运行或排队；单任务模式会按提交顺序执行，"
                                    "请等它结束后再提交。")
            return

        key = self._preview_signature(src, tgt)
        # 第一次只生成方案，不执行；用户可改阈值/羽化，再点“确认并生成”
        if not self._preview or self._preview_key != key:
            self._preview = None
            self._preview_key = key
            self._do_preview(src, tgt, key)
            return
        self._execute_preview(src, tgt)

    def _check_single_material(self, path: str) -> str:
        """单素材（只有参考照片或只有目标素材）格式与可写性检查。"""
        ext = Path(path).suffix.lower()
        if ext not in IMAGE_EXT + VIDEO_EXT:
            return (f"素材格式不支持：{ext or '（无扩展名）'}。"
                    "请用 JPG / PNG / WEBP / BMP，或 MP4 / MOV / MKV / AVI。")
        try:
            os.makedirs(OUTPUTS_DIR, exist_ok=True)
            probe = Path(OUTPUTS_DIR) / ".write_test"
            probe.write_text("ok", "utf-8")
            probe.unlink()
        except Exception as exc:
            return f"输出目录不可写：{exc}。请检查磁盘空间或权限。"
        return ""

    def _generate_with_api(self, key: str, text: str) -> None:
        """只有文字描述时：用 API 类型作图 AI 直接生成图片。"""
        ok, msg = image_ai.readiness(key)
        if not ok:
            QMessageBox.warning(
                self, "作图 AI 未就绪",
                msg + "\n\n请在「做图 AI 选择列表」填写密钥并点击「激活」。")
            return
        if self._ai_busy():
            QMessageBox.information(self, "任务队列正忙", "当前有任务在运行或排队，请稍候。")
            return
        api = image_ai.get_api(key)
        os.makedirs(OUTPUTS_DIR, exist_ok=True)
        self._lock_inputs(True)
        self.log_view.clear()
        self.bar.setValue(0)
        self.btn_run.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self.status.setText(f"正在调用 {api.label if api else key} 生成……")
        self.log_view.appendPlainText(f"作图 AI：{api.label if api else key}（{api.provider if api else ''} 接口）")
        self._task_id = result_log.new_task_id("api_gen")
        self._api_worker = _ApiGenWorker(key, text, str(OUTPUTS_DIR), self,
                                         task_id=self._task_id)
        self._api_worker.done.connect(self._on_api_done)
        self._api_worker.failed.connect(self._on_api_failed)
        self._api_worker.start()

    def _on_api_done(self, ok: bool, msg: str) -> None:
        task_id = str(getattr(self, "_task_id", "") or "")
        self._api_worker = None
        self._lock_inputs(False)
        self.btn_run.setEnabled(True)
        if not ok:
            self._on_api_failed(msg)
            return
        out = str(msg or "").strip()
        out_ok, out_msg, err_kind = self._verify_output_ex(out, "image")
        if not out_ok:
            # 禁止只返回成功消息而不返回真实输出文件
            result_log.log_stage(task_id, "output_file_verified",
                                 output_path=out, status="failed", error=out_msg)
            self.stage_preview.show_output_error(
                f"API 生成结果检查未通过：[{err_kind}] {out_msg}", "生成失败")
            self._on_api_failed(f"生成结果未通过检查：[{err_kind}] {out_msg}")
            return
        self.bar.setValue(100)
        self._result = {"output": out, "kind": "image", "api": True}
        self.res_card.show()
        self.res_text.setText(f"最终效果：{Path(out).name}\n生成方式：API 类型作图 AI")
        shown = self.stage_preview.show_output(out, "最终效果", task_id=task_id)
        if not shown:
            self.log_view.appendPlainText(
                "结果显示失败：" + str(self.stage_preview._output_error or "画布无法显示"))
        self.res_img.show()
        self.btn_result.setEnabled(bool(out))
        self.log_view.appendPlainText(f"生成完成：{Path(out).name}")
        self.status.setText(f"生成完成：{Path(out).name}")
        self.mw.status_message(f"AI 自动合成完成：{Path(out).name}")
        theme.toast(self, f"AI 自动合成完成：{Path(out).name}", "ok")
        try:
            self.mw.register_output("image", out, "AI自动合成工作台｜API 生成", "final")
        except Exception as exc:
            self.log_view.appendPlainText(f"登记输出历史失败：{exc}")
        self._refresh_image_ai_list()

    def _on_api_failed(self, msg: str) -> None:
        self._api_worker = None
        self._lock_inputs(False)
        self.bar.setValue(0)
        self.btn_run.setEnabled(True)
        self.status.setText("API 生成失败，请查看提示")
        self.log_view.appendPlainText(f"API 生成失败：{msg}")
        QMessageBox.warning(self, "生成失败", msg)


    def _do_preview(self, src: str, tgt: str, key: tuple) -> None:
        self._lock_inputs(True)
        self.plan_view.clear()
        self.plan_human.setText("正在理解需求、分析素材并生成方案……")
        self.question_box.hide()
        self.btn_execute.hide()
        self.log_view.clear()
        self.stage_preview.canvas_output.clear("处理结果会在这里按统一画框显示")
        self.bar.setValue(0)
        self.btn_run.setEnabled(False)
        self.btn_resume.setEnabled(False)
        self.btn_result.setEnabled(False)
        self.btn_report.setEnabled(False)
        self.btn_diag.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        self._result = {}
        self.status.setText("分析素材并生成方案……")
        self._preview_worker = _PreviewWorker(
            src, tgt, self.req.text().strip(), self.chk_ai.isChecked(),
            person_thumbs=self._person_thumbs(), parent=self,
            quality_mode="full" if self.chk_full_quality.isChecked() else "sample")
        self._preview_worker.done.connect(lambda res: self._on_preview(res, key))
        self._preview_worker.failed.connect(self._on_preview_failed)
        self._preview_worker.start()

    @button_guard("ai_answer_questions", cooldown_ms=800)
    def _answer_questions(self) -> None:
        """把用户的补充回答并回需求，重新分析；仍不会直接执行。"""
        text = self.answer.text().strip()
        if not text:
            QMessageBox.information(self, "还缺一条补充", "请先写下你的选择或要求。")
            return
        src, tgt = self.row_source.value(), self.row_target.value()
        self.req.setText((self.req.text().strip() + "；补充：" + text).strip("；"))
        self.answer.clear()
        self._preview = None
        self._preview_key = None
        self._do_preview(src, tgt, self._preview_signature(src, tgt))

    def _handle_questions(self, res: dict) -> None:
        questions = [str(x).strip() for x in (res.get("questions") or []) if str(x).strip()]
        if not questions:
            self.question_box.hide()
            block = models.model_block_reason("inswapper") or models.model_block_reason("arcface")
            if block:
                self.btn_run.setEnabled(False)
                self.btn_run.setText("许可限制下已禁用")
                self.btn_run.setToolTip(block)
                self.btn_execute.hide()
            else:
                self.btn_run.setEnabled(True)
                self.btn_run.setText("重新生成方案")
                # 方案就绪后显式展示「开始合成」执行按钮，点击走真实任务提交，不是只切状态
                self.btn_execute.setEnabled(True)
                self.btn_execute.setText("开始合成")
                self.btn_execute.show()
            return
        self.question_label.setText("先确认这几件事：\n· " + "\n· ".join(questions))
        self.question_box.show()
        self.btn_run.setEnabled(False)
        self.btn_run.setText("请先补充信息")
        self.btn_execute.hide()
        self.status.setText("素材或需求还有不确定的地方，补充后再执行")

    def _on_preview(self, res: dict, key: tuple) -> None:
        self._preview = res
        self._preview_key = key
        plan = res.get("plan") or {}
        # 参数中心显式勾选「换脸后修复画质」时，把它作为硬约束并入方案：
        # 只读 plan.restore 会让用户勾选完全空转。
        if apply_restore_constraint(plan, self._restore_requested()):
            res["plan"] = plan
            if self._restore_requested():
                self.log_view.appendPlainText(
                    "已合并参数中心设置：restore=true（GFPGAN 修复将在执行时启用）")
        self.plan_view.setPlainText(json.dumps(plan, ensure_ascii=False, indent=2))
        lines = [
            ("我理解的需求", res.get("understanding") or plan.get("understanding") or "—"),
            ("素材分析", res.get("analysis") or plan.get("analysis") or "—"),
            ("处理方案", res.get("plan_text") or plan.get("summary") or "—"),
            ("预期结果", res.get("expected") or plan.get("expected") or "—"),
        ]
        risks = res.get("risks") or plan.get("risks") or []
        if risks:
            lines.append(("需要注意", "；".join(risks)))
        self.plan_human.setText("\n".join(f"{k}：{v}" for k, v in lines))
        try:
            self.spin_threshold.setValue(float(plan.get("threshold") or 0.45))
        except (TypeError, ValueError) as exc:
            note_swallowed('app/ui/ai_page.py:1747 AiPage._on_preview', exc)
        for s in plan.get("steps") or []:
            if s.get("engine") in ("swap_faces", "blend_fusion"):
                try:
                    self.spin_feather.setValue(float((s.get("params") or {}).get("feather") or 0.22))
                except (TypeError, ValueError) as exc:
                    note_swallowed('app/ui/ai_page.py:1753 AiPage._on_preview', exc)
                break
        self._lock_inputs(False)
        self._handle_questions(res)
        self._refresh_cost_hint(plan)
        zh = plan.get("source") or ""
        self.log_view.appendPlainText(
            f"方案来源：{zh}；阈值 {self.spin_threshold.value():.2f}，"
            f"羽化 {self.spin_feather.value():.2f}")
        if not (res.get("questions") or []):
            self.status.setText("方案已生成：可改下方阈值/羽化，确认后再执行")

    def _on_preview_failed(self, msg: str) -> None:
        self._lock_inputs(False)
        self.btn_run.setEnabled(True)
        self.btn_run.setText("生成方案")
        self.btn_execute.hide()
        self.status.setText("方案生成失败，请查看提示")
        shown = display_text(msg)
        self.log_view.appendPlainText(f"方案生成失败：{shown}")
        QMessageBox.warning(
            self, "方案生成失败",
            shown + "\n\n可到「系统设置 → 模型管理」点“修复模型”后再试。")

    def _execute_preview(self, src: str, tgt: str) -> None:
        plan = copy.deepcopy((self._preview or {}).get("plan") or {})
        if (self._preview or {}).get("questions"):
            QMessageBox.information(self, "还缺确认", "请先回答方案里的问题，再确认执行。")
            self.question_box.show()
            return
        # v6.0.0：确认并生成前必须确认所选作图 AI 已就绪（API 已激活 / 本地模型已安装）
        kind, ai_key = image_ai.selected()
        ready, ready_msg = image_ai.readiness(ai_key)
        if not ready:
            if kind == "api":
                QMessageBox.warning(
                    self, "作图 AI 未就绪",
                    ready_msg + "\n\n请在「做图 AI 选择列表」填写密钥并点击「激活」。")
            else:
                QMessageBox.warning(
                    self, "本地模型未安装",
                    ready_msg + "\n\n请在做图 AI 选择列表点击「一键下载」，下载并校验通过后再生成。")
            return
        self.log_view.appendPlainText(f"作图 AI：{ready_msg}")
        _mode = "swap" if os.path.abspath(src) != os.path.abspath(tgt) else "enhance"
        if _mode == "enhance":
            self._run_enhance(src)
            return
        plan["threshold"] = float(self.spin_threshold.value())
        for s in plan.get("steps") or []:
            if s.get("engine") in ("swap_faces", "blend_fusion"):
                s.setdefault("params", {})["feather"] = float(self.spin_feather.value())
        restore = apply_restore_constraint(plan, self._restore_requested())
        plan["restore"] = restore
        plan["note"] = (str(plan.get("note") or "")
                        + f"（用户在预览中确认：threshold={plan['threshold']:.2f}，"
                          f"feather={self.spin_feather.value():.2f}）").strip()
        self.plan_view.setPlainText(json.dumps(plan, ensure_ascii=False, indent=2))
        os.makedirs(OUTPUTS_DIR, exist_ok=True)
        self._lock_inputs(True)
        self.log_view.clear()
        self.stage_preview.canvas_output.clear("处理结果会在这里按统一画框显示")
        self.bar.setValue(0)
        self.btn_run.setText("执行中…")
        self.btn_run.setEnabled(False)
        self.btn_execute.hide()
        self.btn_resume.setEnabled(False)
        self.btn_result.setEnabled(False)
        self.btn_report.setEnabled(False)
        self.btn_diag.setEnabled(False)
        self._result = {}
        plan_snapshot = copy.deepcopy(plan)
        force_restore = bool(self._force_restore) or restore
        self._force_restore = False
        quality_mode = "full" if self.chk_full_quality.isChecked() else "sample"
        person_thumbs = dict(self._person_thumbs())

        def launch(job):
            task_id = result_log.new_task_id("ai_synth")
            self._task_id = task_id
            inner = _Worker(src, tgt, self.req.text().strip(), str(OUTPUTS_DIR),
                            self.chk_ai.isChecked(), person_thumbs, self,
                            force_restore=force_restore, quality_mode=quality_mode,
                            plan_override=plan_snapshot, max_replans=2,
                            task_id=task_id)
            adapter = _AiJobAdapter(job, inner, self._on_progress, self._on_done,
                                    self._on_failed, self)
            self._worker = adapter
            return adapter

        try:
            self._ai_job = self.mw.jobs.submit_task(
                f"AI 换脸 · {Path(tgt).name}", "ai_video" if Path(tgt).suffix.lower()
                in VIDEO_EXT else "ai_image",
                {"source": src, "target": tgt, "out_dir": str(OUTPUTS_DIR),
                 "request": self.req.text().strip(), "plan": plan_snapshot,
                 "quality_mode": quality_mode}, JobOptions(restore=restore,
                                                           resolution="1080p"),
                launcher=launch, scene_id="")
        except RuntimeError as exc:
            self._lock_inputs(False)
            self._on_failed(str(exc))
            return
        self.status.setText("已确认方案，任务已加入统一队列，轮到后开始执行……")
        self.btn_cancel.setEnabled(True)

    def _run_enhance(self, path: str) -> None:
        """单素材（只有参考照片或只有目标素材）：用本地 AI 做增强/修复生成。"""
        if self._enhance_worker is not None and self._enhance_worker.isRunning():
            return
        os.makedirs(OUTPUTS_DIR, exist_ok=True)
        self._lock_inputs(True)
        self.log_view.clear()
        self.log_view.appendPlainText("本地生成：仅提供一项素材，对素材执行增强 / 修复 / 质评")
        self.bar.setValue(0)
        self.btn_run.setText("生成中…")
        self.btn_run.setEnabled(False)
        self.btn_execute.hide()
        self._result = {}
        self.status.setText("本地生成中：增强 / 修复素材……")
        self.plan_view.setPlainText(json.dumps(
            {"mode": "enhance", "material": Path(path).name,
             "request": self.req.text().strip()}, ensure_ascii=False, indent=2))
        self._task_id = result_log.new_task_id("enhance")
        self._enhance_worker = _OptWorker(
            path, source_path=path, goal=self.req.text().strip() or "让结果更清晰自然",
            out_dir=str(OUTPUTS_DIR), use_ai=bool(self.chk_ai.isChecked()), parent=self,
            task_id=self._task_id)
        self._enhance_worker.progress.connect(self._on_progress)
        self._enhance_worker.done.connect(self._on_enhance_done)
        self._enhance_worker.failed.connect(self._on_enhance_failed)
        self._enhance_worker.start()

    def _on_enhance_done(self, res: dict) -> None:
        task_id = str(res.get("task_id") or getattr(self, "_task_id", "") or "")
        self._enhance_worker = None
        self._lock_inputs(False)
        self.bar.setValue(100)
        self.btn_run.setText("确认并生成")
        self.btn_run.setEnabled(True)
        out = str(res.get("output") or "").strip()
        note = str(res.get("note") or "")
        if out:
            result_log.log_stage(task_id, "output_path_received",
                                 output_path=out, status="received")
        out_ok, out_msg, err_kind = self._verify_output_ex(out, "image")
        if out_ok:
            self._result = {**res, "output": out, "kind": "image", "task_id": task_id}
            self.res_card.show()
            self.res_text.setText(
                f"最终效果：{Path(out).name}\n本地生成说明：{note or '完成'}")
            shown = self.stage_preview.show_output(out, "最终效果", task_id=task_id)
            if not shown:
                self.log_view.appendPlainText(
                    "结果显示失败：" + str(self.stage_preview._output_error or "画布无法显示"))
            self.res_img.show()
            try:
                self.mw.register_output("image", out, "AI自动合成工作台｜本地生成", "final")
            except Exception as exc:
                self.log_view.appendPlainText(f"登记输出历史失败：{exc}")
            self.btn_result.setEnabled(True)
            self.status.setText("生成完成")
            self.log_view.appendPlainText(f"本地生成完成：{note or Path(out).name}")
        else:
            # 没有真实可读输出路径时不显示“生成完成”
            self._result = {**res, "output": "", "kind": "image", "task_id": task_id}
            reason = f"本地生成结果检查未通过：[{err_kind}] {out_msg}"
            self.stage_preview.show_output_error(reason, "生成失败")
            self.res_card.show()
            self.res_text.setText(f"生成失败：{out_msg}")
            self.btn_result.setEnabled(False)
            self.status.setText(f"生成失败：{out_msg}")
            self.log_view.appendPlainText(reason)
            result_log.log_stage(task_id, "output_file_verified",
                                 output_path=out, status="failed", error=out_msg)
            QMessageBox.warning(self, "生成失败", reason)
        self._refresh_image_ai_list()

    def _on_enhance_failed(self, msg: str) -> None:
        self._enhance_worker = None
        self._lock_inputs(False)
        self.bar.setValue(0)
        self.btn_run.setText("确认并生成")
        self.btn_run.setEnabled(True)
        self.status.setText("本地生成失败")
        self.log_view.appendPlainText(f"本地生成失败：{msg}")
        QMessageBox.warning(self, "生成失败", msg)

    def _on_progress(self, pct: int, msg: str) -> None:
        self.bar.setValue(pct)
        self.status.setText(msg)
        self.log_view.appendPlainText(f"[{pct:3d}%] {msg}")

    def _verify_output_ex(self, path: str, kind: str | None) -> tuple[bool, str, str]:
        """校验输出文件；返回 (ok, 中文说明, 错误类型)。

        错误类型：ok / missing / empty / permission / format / video。
        路径不存在、文件为空、格式错误、权限错误分别返回不同错误类型。
        """
        if not path:
            return False, "没有生成输出文件", "missing"
        p = Path(path)
        try:
            if not p.exists():
                return False, f"路径不存在：{p}", "missing"
            if p.is_dir():
                return False, f"路径是目录而不是输出文件：{p}", "format"
            if not os.access(str(p), os.R_OK):
                return False, f"权限错误：无法读取 {p}", "permission"
            size = p.stat().st_size
        except PermissionError as exc:
            return False, f"权限错误：无法访问 {p}（{exc}）", "permission"
        except OSError as exc:
            return False, f"无法访问输出文件 {p}：{exc}", "permission"
        if size <= 0:
            return False, f"输出文件为空（0 字节）：{p}", "empty"
        is_video = (str(kind or "").lower() == "video"
                    or p.suffix.lower() in {".mp4", ".mov", ".mkv", ".avi",
                                            ".wmv", ".flv", ".m4v", ".mpg",
                                            ".mpeg", ".webm"})
        if is_video:
            cap = None
            try:
                cap = cv2.VideoCapture(str(p))
                if not cap.isOpened():
                    return False, f"视频无法打开（格式错误或文件损坏）：{p.name}", "video"
                frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                ok_first, frame = cap.read()
                if not ok_first or frame is None:
                    return False, f"视频没有可读取的画面：{p.name}", "video"
                return True, f"{frames} 帧", "ok"
            except Exception as exc:
                return False, f"视频读取失败：{exc}", "video"
            finally:
                if cap is not None:
                    cap.release()
        ok_img, msg_img, err_kind = verify_image_file(p)
        if not ok_img:
            return False, msg_img, err_kind
        return True, msg_img, "ok"

    def _verify_output(self, path: str, kind: str | None) -> tuple[bool, str]:
        ok, msg, err_kind = self._verify_output_ex(path, kind)
        return ok, (msg if ok else f"[{err_kind}] {msg}")

    def _on_done(self, res: dict) -> None:
        self._result = res
        self._preview = None
        self._worker = None
        self._resume_worker = None
        self._ai_job = None
        self._resume_job = None
        self.bar.setValue(100)
        self.btn_run.setText("生成方案")
        self.btn_run.setEnabled(True)
        self.btn_execute.hide()
        self._lock_inputs(False)
        q = res.get("quality", {})
        defect_cn = {
            "identity": "身份相似度", "sharpness": "画面清晰度",
            "seam": "人脸边缘/融合", "occlusion": "遮挡",
            "expression": "表情突变", "flicker": "帧间闪烁",
        }.get(str(q.get("defect") or ""), "")
        base_verdict = {"pass": "质量达标", "retry": "未达标（已尽力补救）",
                        "fail": "失败"}.get(q.get("verdict", ""), "未知")
        verdict = (f"{base_verdict}·{defect_cn}" if base_verdict.startswith("未达标") and defect_cn
                   else base_verdict)
        # 注意：相似度达标 ≠ 全部子项达标；结论要同时显示未达标项，
        # 否则用户会看到“相似度 0.887、输出检查通过，却结论未达标”的矛盾口径。
        self.plan_view.setPlainText(res.get("plan", ""))
        self.status.setText(f"完成：{verdict}｜相似度 {q.get('identity_best')}"
                            f"｜用时 {res.get('seconds')} 秒")
        retries = res.get("retries") or []
        retry_txt = ("；".join(f"{r.get('action')}（{r.get('verdict') or r.get('error')}）"
                              for r in retries) if retries else "无（一次通过）")
        replan = res.get("replan") or {}
        hist = replan.get("history") or []
        replan_txt = ("；".join(f"第{h.get('attempt')}轮 {h.get('action')}：{h.get('reason')}"
                               for h in hist) if hist else "无（首轮通过）")
        policy = res.get("policy") or {}
        blocked = policy.get("blocked") or []
        out = res.get("output", "")
        opt = res.get("optimize") or {}
        if opt.get("error"):
            opt_txt = "未执行（" + str(opt["error"])[:60] + "）"
        elif opt.get("actions"):
            opt_txt = "；".join(str(a) for a in opt["actions"])
        elif opt.get("notes"):
            opt_txt = "；".join(str(n) for n in opt["notes"])
        else:
            opt_txt = "无需额外优化"
        out_ok, out_msg = self._verify_output(out, res.get("kind"))
        check = ("通过" if out_ok else f"未通过：{out_msg}")
        # 输出检查通过才登记为正式成果（type_="final"）；未通过只记为 failed 记录并写失败原因
        task_id = str(res.get("task_id") or getattr(self, "_task_id", "") or "")
        try:
            if out_ok:
                self.mw.register_output(
                    "video" if res.get("kind") == "video" else "image", out,
                    note=f"AI智能合成工作台｜{verdict}｜输出检查通过", type_="final",
                    task_id=task_id, report_path=str(res.get("report") or ""))
            else:
                if out and os.path.exists(out):
                    self.mw.register_output(
                        "video" if res.get("kind") == "video" else "image", out,
                        note=f"AI智能合成工作台｜失败｜输出检查未通过：{out_msg}",
                        type_="failed", task_id=task_id,
                        report_path=str(res.get("report") or ""))
                result_log.log_stage(task_id, "output_check", output_path=str(out or ""),
                                     status="failed", error=str(out_msg))
        except Exception as exc:
            self.log_view.appendPlainText(f"登记输出历史失败：{exc}")
        self.res_card.show()
        self.res_text.setText(
            f"结论：{verdict}　相似度最高 {q.get('identity_best')}、平均 {q.get('identity_avg')}　"
            f"清晰度 {q.get('sharpness')}\n原因：{q.get('reason')}\n"
            f"自动补救：{replan_txt}；定向返工：{retry_txt}\n"
            f"AI 二次优化：{opt_txt}\n"
            f"输出检查：{check}\n"
            f"结果文件：{Path(out).name if out else '未生成'}"
            f"　处理报告：{Path(res.get('report')).name if res.get('report') else '未生成'}")
        self.status.setText(f"完成：{verdict}｜输出检查{check}｜相似度 {q.get('identity_best')}"
                            f"｜用时 {res.get('seconds')} 秒")
        self.log_view.appendPlainText(f"输出检查：{check}")
        if not out_ok:
            QMessageBox.warning(self, "输出检查未通过",
                                "任务已结束，但输出文件不完整或无法读取：\n" + out_msg)
        task_id = str(res.get("task_id") or getattr(self, "_task_id", "") or "")
        if out:
            result_log.log_stage(task_id, "output_path_received",
                                 output_path=str(out), status="received")
        if out_ok and out and os.path.exists(out):
            shown = self.stage_preview.show_output(out, "最终输出", task_id=task_id)
            if not shown:
                self.log_view.appendPlainText(
                    "结果显示失败：" + str(self.stage_preview._output_error or "画布无法显示"))
            self.res_img.show()
        elif out and not out_ok:
            # 校验失败：不显示“生成成功”，画布直接给出具体原因
            reason = f"输出检查未通过：{out_msg}"
            self.stage_preview.show_output_error(reason, "输出检查未通过")
            result_log.log_stage(task_id, "output_file_verified",
                                 output_path=str(out), status="failed", error=out_msg)
        self.btn_result.setEnabled(bool(out))
        self.btn_report.setEnabled(bool(res.get("report")))
        self.btn_deep.setEnabled(bool(out) and os.path.exists(str(out or "")))
        self.btn_diag.setEnabled(bool(res.get("pipeline")))
        self.btn_cancel.setEnabled(False)
        self.log_view.appendPlainText("—— 完成 ——")
        self._refresh_resume()

    # ---- AI 深度优化：让大模型自己调工具继续改图 ----
    @button_guard("ai_deep_optimize", cooldown_ms=1000)
    def _deep_optimize(self) -> None:
        out = str((self._result or {}).get("output") or "")
        if not out or not os.path.exists(out):
            QMessageBox.information(self, "AI 深度优化", "还没有可优化的结果，请先执行一次任务")
            return
        if self._opt is not None and self._opt.isRunning():
            return
        self.btn_deep.setEnabled(False)
        self.btn_deep.setText("优化中…")
        self.log_view.appendPlainText("AI 深度优化：允许大模型调用工具（重新融合/补修复/换背景）")
        self._opt = _OptWorker(out, source_path=self.row_source.value().strip(),
                               goal=self.req.text().strip() or "让结果更真实自然",
                               out_dir=str(Path(out).parent), use_ai=True, parent=self)
        self._opt.progress.connect(
            lambda p, m: self.status.setText(f"AI 深度优化 {p}%：{m}"))
        self._opt.done.connect(self._on_deep_done)
        self._opt.failed.connect(self._on_deep_failed)
        self._opt.start()

    def _on_deep_done(self, res: dict) -> None:
        self._opt = None
        self.btn_deep.setText("AI 深度优化")
        self.btn_deep.setEnabled(True)
        out = str(res.get("output") or "")
        note = str(res.get("note") or "")
        calls = res.get("tool_calls") or []
        task_id = str(res.get("task_id") or "")
        out_ok, out_msg, _err_kind = self._verify_output_ex(out, "image")
        if res.get("saved") and out_ok:
            shown = self.stage_preview.show_output(out, "AI 深度优化", task_id=task_id)
            if not shown:
                self.log_view.appendPlainText(
                    "结果显示失败：" + str(self.stage_preview._output_error or "画布无法显示"))
            self.res_img.show()
            try:
                self.mw.register_output("image", out, "AI智能合成工作台｜AI 深度优化", "final")
            except Exception as exc:
                self.log_view.appendPlainText(f"登记优化结果失败：{exc}")
            self._result["output"] = out
            self.res_text.setText(self.res_text.full_text()
                                  + f"\nAI 深度优化已应用（{res.get('source', '本地规则')}）：{note}")
            self.status.setText(f"AI 深度优化完成：{note}")
        else:
            if res.get("saved") and not out_ok:
                self.log_view.appendPlainText(f"AI 深度优化结果检查未通过：{out_msg}")
            self.res_text.setText(self.res_text.full_text()
                                  + f"\nAI 深度优化：没有更好的一版（{note}）")
            self.status.setText("AI 深度优化检查完成，原结果保持不变")
        for item in calls:
            self.log_view.appendPlainText(
                f"· 工具 {item.get('tool')}｜{item.get('summary')}")
        if res.get("ai_advice"):
            self.log_view.appendPlainText(f"大模型说明：{res['ai_advice']}")

    def _on_deep_failed(self, msg: str) -> None:
        self._opt = None
        self.btn_deep.setText("AI 深度优化")
        self.btn_deep.setEnabled(True)
        self.status.setText(f"AI 深度优化失败：{msg}")
        self.log_view.appendPlainText(f"AI 深度优化失败：{msg}")

    @button_guard("ai_diagnose", cooldown_ms=800)
    def _diagnose(self) -> None:
        ledger = (self._result or {}).get("pipeline")
        if not ledger:
            return
        self.btn_diag.setEnabled(False)
        self.btn_diag.setText("诊断中…")
        self._diag = _DiagWorker(ledger, (self._result or {}).get("quality") or {}, self)
        self._diag.done.connect(self._on_diag)
        self._diag.failed.connect(self._on_diag_fail)
        self._diag.start()

    def _on_diag(self, out: dict) -> None:
        self.btn_diag.setEnabled(True)
        self.btn_diag.setText("诊断这次任务")
        lines = [f"结论：{out.get('summary')}"]
        if out.get("causes"):
            lines.append("原因：\n" + "\n".join(f"· {x}" for x in out["causes"]))
        if out.get("suggestions"):
            lines.append("建议：\n" + "\n".join(f"· {x}" for x in out["suggestions"]))
        lines.append(f"（来源：{out.get('source')}）")
        QMessageBox.information(self, "任务诊断", "\n\n".join(lines))

    def _on_diag_fail(self, msg: str) -> None:
        self.btn_diag.setEnabled(True)
        self.btn_diag.setText("诊断这次任务")
        QMessageBox.warning(self, "诊断失败", msg)

    def _on_failed(self, msg: str) -> None:
        self._preview = None
        self._worker = None
        self._resume_worker = None
        self._ai_job = None
        self._resume_job = None
        self.btn_run.setText("生成方案")
        self.btn_run.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self._lock_inputs(False)
        cancelled = "取消" in str(msg)
        self.status.setText("任务已取消" if cancelled else "处理失败")
        self.log_view.appendPlainText(f"{'已取消' if cancelled else '失败'}：{msg}")
        self._refresh_resume()
        if cancelled:
            return
        box = QMessageBox(self)
        box.setWindowTitle("处理失败")
        box.setIcon(QMessageBox.Critical)
        box.setText(msg)
        box.setInformativeText("可以直接开启「换脸后修复画质」再跑一次；也可以先打开输出目录查看现场。")
        fix_btn = None
        if Path(self.row_target.value()).suffix.lower() in VIDEO_EXT:
            fix_btn = box.addButton("开启修复后重试", QMessageBox.AcceptRole)
        open_btn = box.addButton("打开输出目录", QMessageBox.ActionRole)
        box.addButton("关闭", QMessageBox.RejectRole)
        box.exec()
        if fix_btn is not None and box.clickedButton() is fix_btn:
            self._force_restore = True
            self._start()
        elif box.clickedButton() is open_btn:
            self._open_out()

    # ------------------------------------------------------------------
    def _open_out(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(OUTPUTS_DIR)))

    def _open_result(self) -> None:
        out = self._result.get("output", "")
        if out and os.path.exists(out):
            QDesktopServices.openUrl(QUrl.fromLocalFile(out))

    def _open_report(self) -> None:
        rep = self._result.get("report", "")
        if rep and os.path.exists(rep):
            QDesktopServices.openUrl(QUrl.fromLocalFile(rep))


