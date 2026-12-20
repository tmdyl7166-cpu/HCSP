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
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from ..ai import assistant, llama_cpp_client as ollama_client
from ..core import models
from ..core.faces import FaceDetector, headshot_from_image
from ..core.jobs import JobOptions
from ..core.media import imread_unicode, make_thumbnail
from ..core.paths import OUTPUTS_DIR, TEMP_DIR, display_text
from ..core.settings import settings
from ..core.support import button_guard, require_model_ready
from ..engines import registry
from . import layout_tokens as T
from .common import Card, PathRow, Pill, label
from .media_view import FrameCanvas, PreviewArea
from .pages import BasePage, page_header
from .studio import StudioActionBar, StudioShell, rail_host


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
                 plan_override: dict | None = None, max_replans: int = 2):
        super().__init__(parent)
        self.source, self.target, self.request = source, target, request
        self.out_dir, self.use_ai = out_dir, use_ai
        self.person_thumbs = person_thumbs or {}
        self.force_restore = force_restore
        self.quality_mode = quality_mode
        self.plan_override = plan_override
        self.max_replans = max_replans
        self._cancel = False

    def cancel(self) -> None:
        """安全取消：当前推理步骤结束后不再继续；不强行杀线程。"""
        self._cancel = True

    def run(self) -> None:  # noqa: D401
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
            if self._cancel:
                self.failed.emit("任务已取消（当前推理步骤已结束）")
            else:
                self.done.emit(res)
        except assistant.Cancelled:
            self.failed.emit("任务已取消（用户请求）")
        except Exception as exc:  # 插件抛错统一回传中文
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
                 out_dir: str = "", use_ai: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.path = path
        self.source_path = source_path
        self.goal = goal
        self.out_dir = out_dir
        self.use_ai = use_ai

    def run(self) -> None:
        try:
            self.done.emit(assistant.optimize_output(
                self.path, source_path=self.source_path, goal=self.goal,
                out_dir=self.out_dir, use_ai=self.use_ai,
                progress=lambda p, m: self.progress.emit(int(p), str(m))))
        except Exception as exc:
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


class AiPage(BasePage):
    def build(self) -> None:
        self.ai_pill = Pill("检测中", "warn")
        head = page_header("AI智能合成工作台",
                           "左侧输入素材与需求，中央预览目标与结果，底部确认执行",
                           [self.ai_pill])

        # 左栏只放输入/方案/日志；内部滚动，不挤压主舞台
        rail, rail_lay = rail_host()
        self.rail = rail
        self.rail_layout = rail_lay

        # 引擎状态（左栏折叠卡）：3 列 Pill，窄栏不挤成单字
        eng_card = Card("引擎状态")
        grid = QGridLayout()
        grid.setHorizontalSpacing(T.SPACE_S)
        grid.setVerticalSpacing(T.SPACE_S)
        self.engine_pills: dict[str, Pill] = {}
        for i, d in enumerate(registry.describe_all()):
            label_text = (f"{d['name']}·禁用" if d.get("blocked") else
                          f"{d['name']}·就绪" if d["available"] else f"{d['name']}·缺失")
            pill = Pill(label_text, "warn" if (d.get("blocked") or not d["available"]) else "ok")
            model = d.get("model_version") or ""
            sha = (d.get("sha256") or "")[:12]
            tip = (f"{d['desc']}｜版本 {d.get('version') or '-'}"
                   + (f"｜模型 {model}" if model else "")
                   + (f"｜SHA {sha}…" if sha else "")
                   + f"｜可热更换 {'是' if d.get('hot_swap') else '否'}"
                   + f"｜许可 {d.get('license') or '-'}｜{d.get('block_reason') or d['reason']}")
            pill.setToolTip(tip)
            self.engine_pills[d["id"]] = pill
            grid.addWidget(pill, i // 3, i % 3)
        for c in range(3):
            grid.setColumnStretch(c, 0)
        grid.setColumnStretch(3, 1)
        eng_card.box.addLayout(grid)
        rail_lay.addWidget(eng_card)
        self.ai_license_hint = label("", "Muted2", wrap=True)
        rail_lay.addWidget(self.ai_license_hint)

        # 素材缩略卡（左栏）：来源大头照 / 目标首帧
        mat = Card("上传素材")
        thumbs = QHBoxLayout()
        thumbs.setSpacing(T.SPACE_S)
        self.prev_source = FrameCanvas("来源大头照", min_height=120, role="thumb")
        self.target_thumb = FrameCanvas("目标首帧", min_height=120, role="thumb")
        for title, canvas in (("来源照片", self.prev_source), ("目标素材", self.target_thumb)):
            box = QVBoxLayout()
            box.setSpacing(4)
            box.addWidget(label(title, "Muted2"))
            box.addWidget(canvas, 1)
            thumbs.addLayout(box, 1)
        mat.box.addLayout(thumbs)
        self.row_source = PathRow("来源照片", "", "file", "照片 (*.jpg *.jpeg *.png *.webp *.bmp)")
        self.row_target = PathRow("目标素材", "", "file",
                                  "图片或视频 (*.jpg *.jpeg *.png *.webp *.bmp *.mp4 *.mov *.mkv *.avi)")
        self.row_source.edit.setPlaceholderText("来源照片：选一张清晰、正脸、不模糊的照片")
        self.row_target.edit.setPlaceholderText("目标素材：要处理的图片或视频（视频会逐帧处理）")
        mat.box.addWidget(self.row_source)
        mat.box.addWidget(self.row_target)
        # 项目级导入入口：把素材真正写进当前项目并绑定 scene.source_id / target_id
        mat_actions = QHBoxLayout()
        mat_actions.setSpacing(T.SPACE_S)
        b_imp_src = QPushButton("导入来源到项目")
        b_imp_src.setObjectName("Ghost")
        b_imp_src.setToolTip("选择照片并写入当前项目；同时绑定到当前场景的来源")
        b_imp_src.clicked.connect(self.mw.import_source)
        b_imp_tgt = QPushButton("导入目标到项目")
        b_imp_tgt.setObjectName("Ghost")
        b_imp_tgt.setToolTip("选择照片或视频并写入当前项目；同时绑定到当前场景的目标")
        b_imp_tgt.clicked.connect(self.mw.import_target)
        mat_actions.addWidget(b_imp_src)
        mat_actions.addWidget(b_imp_tgt)
        mat_actions.addStretch(1)
        mat.box.addLayout(mat_actions)
        rail_lay.addWidget(mat)

        # 需求
        need = Card("一句话说明你的需求")
        self.req = QLineEdit()
        self.req.setPlaceholderText("例如：把这张照片里的人换到视频里的每个人脸上，自然一点，别太假")
        need.box.addWidget(self.req)
        row = QHBoxLayout()
        row.setSpacing(T.SPACE_S)
        self.chk_ai = QPushButton("使用 AI 规划（本地或云端）")
        self.chk_ai.setCheckable(True)
        self.chk_ai.setChecked(True)
        self.chk_ai.setObjectName("Ghost")
        self.chk_ai.toggled.connect(self._sync_ai_btn)
        row.addWidget(self.chk_ai)
        row.addStretch(1)
        need.box.addLayout(row)
        rail_lay.addWidget(need)


        # --- v6.0.0: 做图 AI 选择列表 ---
        ai_select_card = Card("做图 AI 选择", "选择用于生成图片或视频的 AI 模型")
        ai_layout = QVBoxLayout()
        ai_layout.setSpacing(T.SPACE_S)

        # API 接口类型组
        api_group = QGroupBox("API 接口类型")
        api_layout = QVBoxLayout()
        api_layout.setSpacing(T.SPACE_S)
        self.ai_type_buttons = []
        self.ai_type_labels = ["YL1API (vidu)", "YL2API (gemini)", "YL3API (GPT)"]
        for i, label in enumerate(self.ai_type_labels):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setChecked i == 0
            btn.setFixedHeight(30)
            btn.idx = i
            btn.clicked.connect(lambda checked, idx=i: self._on_ai_type_selected(idx))
            api_layout.addWidget(btn)
            self.ai_type_buttons.append(btn)
        api_group.setLayout(api_layout)
        ai_layout.addWidget(api_group)

        # 本地部署类型组
        local_group = QGroupBox("本地部署模型")
        local_layout = QVBoxLayout()
        local_layout.setSpacing(T.SPACE_S)
        self.ai_local_buttons = []
        self.ai_local_labels = ["本地 YL 模型 1", "本地 YL 模型 2", "本地 YL 模型 3"]
        for i, label in enumerate(self.ai_local_labels):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setFixedHeight(30)
            btn.idx = i
            # 下载按钮
            download_btn = QPushButton("下载")
            download_btn.setFixedWidth(50)
            download_btn.clicked.connect(lambda checked, idx=i: self._on_local_model_download(idx))
            local_layout.addWidget(btn)
            local_layout.addWidget(download_btn)
            self.ai_local_buttons.append((btn, download_btn))
        local_group.setLayout(local_layout)
        ai_layout.addWidget(local_group)

        # 状态提示
        self.ai_select_status = label("请选择AI模型开始", "Muted2", wrap=True)
        ai_layout.addWidget(self.ai_select_status)
        ai_select_card.setLayout(ai_layout)
        rail_lay.addWidget(ai_select_card)

        # 指定人物（可选）
        person = Card("指定人物（可选）")
        self.person_hint = label("当前素材不在项目里：按画面里全部人脸处理", "PageSub", wrap=True)
        person.box.addWidget(self.person_hint)
        self.person_flow = QHBoxLayout()
        self.person_flow.setSpacing(T.SPACE_S)
        self.person_flow.addStretch(1)
        person.box.addLayout(self.person_flow)
        self.person_checks: dict[int, QCheckBox] = {}
        self._person_owner = ""
        self._busy = False
        self._loading_spins = False
        rail_lay.addWidget(person)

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

        # 参数卡：只放安全参数和画质选项，执行动作在底部操作条
        opts = Card("参数")
        opts_l = opts.box
        opts_l.setSpacing(T.SPACE_S)
        rail_lay.addWidget(opts)

        self.chk_full_quality = QCheckBox("全帧质评（短视频逐帧，最多 600 帧）")
        self.chk_full_quality.setToolTip(
            "默认只抽 6–9 帧；勾选后逐帧质评并输出每帧质量明细，适合 100 帧以内短片")
        opts_l.addWidget(self.chk_full_quality)
        self.row_target.edit.editingFinished.connect(self._sync_persons)

        # 方案预览时可改的安全参数；执行前仍会过策略层
        prow = QHBoxLayout()
        prow.setSpacing(6)
        prow.addWidget(label("相似度阈值", "PageSub"))
        self.spin_threshold = QDoubleSpinBox()
        self.spin_threshold.setRange(0.20, 0.90)
        self.spin_threshold.setSingleStep(0.01)
        self.spin_threshold.setDecimals(2)
        self.spin_threshold.setValue(0.45)
        self.spin_threshold.setToolTip("生成方案后可改；越低越容易通过，但可能放过不够像的结果")
        prow.addWidget(self.spin_threshold)
        prow.addSpacing(8)
        prow.addWidget(label("羽化", "PageSub"))
        self.spin_feather = QDoubleSpinBox()
        self.spin_feather.setRange(0.00, 0.60)
        self.spin_feather.setSingleStep(0.01)
        self.spin_feather.setDecimals(2)
        self.spin_feather.setValue(0.22)
        self.spin_feather.setToolTip("生成方案后可改；越大边缘越柔和，过大可能糊")
        prow.addWidget(self.spin_feather)
        prow.addStretch(1)
        opts_l.addLayout(prow)
        # 与场景参数双向同步：AI 页改完后参数中心/下次预览看到同一组值
        self.spin_threshold.valueChanged.connect(self._sync_spins_to_scene)
        self.spin_feather.valueChanged.connect(self._sync_spins_to_scene)

        self.cost_hint = label("", "Muted2", wrap=True)
        self.cost_hint.setToolTip(
            "按当前换脸模型、像素增强、是否修复估算；CPU 实测基线，实际会随素材与机器波动")
        opts_l.addWidget(self.cost_hint)

        # ---- 中央舞台：目标素材可直接播放；输出结果在同一画框里查看 ----
        self.stage_preview = PreviewArea()
        self.stage_preview.setMinimumHeight(T.STUDIO_STAGE_MIN_H)
        # AI 工作台的素材和结果可能是横图/任意比例；统一画框仍用于确定
        # 舞台尺寸，但画面必须完整显示，不能让 fill 模式把两侧人物裁掉。
        self.stage_preview.set_display_fit("fit")
        self.prev_target = self.stage_preview.canvas_input
        self.res_img = self.stage_preview.canvas_output
        stage = QWidget()
        sv = QVBoxLayout(stage)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(T.SPACE_S)
        stage_head = QHBoxLayout()
        stage_head.setSpacing(T.SPACE_S)
        stage_head.addWidget(label("预览", "CardTitle"))
        self.stage_hint = label("目标素材支持视频播放；结果按统一画框呈现", "Muted2")
        stage_head.addWidget(self.stage_hint, 1)
        sv.addLayout(stage_head)
        sv.addWidget(self.stage_preview, 1)

        # ---- 底部操作条：主操作、取消、输出目录、进度与状态 ----
        action = StudioActionBar()
        self.btn_run = QPushButton("生成方案")
        self.btn_run.setObjectName("Primary")
        self.btn_run.setMinimumHeight(38)
        self.btn_run.clicked.connect(self._start)
        action.add(self.btn_run, 2)
        self.btn_execute = QPushButton("确认并执行")
        self.btn_execute.setObjectName("Primary")
        self.btn_execute.setMinimumHeight(38)
        self.btn_execute.setToolTip("方案确认无误后点这里，开始实际换脸处理")
        self.btn_execute.clicked.connect(self._start)
        self.btn_execute.hide()
        action.add(self.btn_execute, 2)
        self.btn_cancel = QPushButton("取消当前任务")
        self.btn_cancel.setObjectName("Ghost")
        self.btn_cancel.setToolTip("安全取消：排队中的任务立即移出队列；运行中的任务在当前步骤结束后停止")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_current)
        action.add(self.btn_cancel)
        self.btn_open = QPushButton("打开输出目录")
        self.btn_open.setObjectName("Ghost")
        self.btn_open.clicked.connect(self._open_out)
        action.add(self.btn_open)
        self.btn_resume = QPushButton("继续上次未完成任务")
        self.btn_resume.setObjectName("Ghost")
        self.btn_resume.setToolTip("视频中断后可从最后一个分片继续，已完成的分片不会重算")
        self.btn_resume.clicked.connect(self._start_resume)
        self.btn_resume.setEnabled(False)
        action.add(self.btn_resume)
        action.add_stretch(1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(True)
        self.bar.setFixedWidth(180)
        action.add(self.bar)
        self.status = label("待开始", "PageSub", wrap=True)
        action.box.insertWidget(0, self.status)

        shell = StudioShell(head, rail, stage, action,
                            rail_width=T.STUDIO_RAIL_W,
                            rail_min_width=T.STUDIO_RAIL_MIN_W,
                            stage_min_width=T.STUDIO_STAGE_MIN_W,
                            stage_min_height=T.STUDIO_STAGE_MIN_H)
        self.shell = shell
        self.area = shell.scroll
        self.v.addWidget(shell)

        # 方案（左栏）：只做解释与确认，不重复放执行按钮
        plan_card = Card("方案生成", "方案生成后点底部「确认并执行」才开始处理")
        self.plan_human = label("还没有方案", "PageSub", wrap=True)
        plan_card.box.addWidget(self.plan_human)
        self.question_box = QWidget()
        qlay = QVBoxLayout(self.question_box)
        qlay.setContentsMargins(0, 4, 0, 0)
        qlay.setSpacing(6)
        self.question_label = label("", "PageSub", wrap=True)
        qlay.addWidget(self.question_label)
        qrow2 = QHBoxLayout()
        self.answer = QLineEdit()
        self.answer.setPlaceholderText("补充你的选择或要求，例如：仍然继续 / 换成另一张素材")
        self.btn_answer = QPushButton("补充后重新分析")
        self.btn_answer.setObjectName("Ghost")
        self.btn_answer.clicked.connect(self._answer_questions)
        qrow2.addWidget(self.answer, 1)
        qrow2.addWidget(self.btn_answer)
        qlay.addLayout(qrow2)
        self.question_box.hide()
        plan_card.box.addWidget(self.question_box)
        self.plan_view = QPlainTextEdit()
        self.plan_view.setReadOnly(True)
        self.plan_view.setMinimumHeight(120)
        self.plan_view.setPlaceholderText("方案参数会显示在这里")
        self.plan_view.hide()
        plan_card.box.addWidget(self.plan_view)
        self.btn_plan_detail = QPushButton("查看技术参数")
        self.btn_plan_detail.setObjectName("Ghost")
        self.btn_plan_detail.setCheckable(True)
        self.btn_plan_detail.toggled.connect(self.plan_view.setVisible)
        plan_card.box.addWidget(self.btn_plan_detail)
        rail_lay.addWidget(plan_card)

        # 日志（左栏，限高；完整过程仍写日志文件）
        log_card = Card("执行过程")
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(96)
        self.log_view.setMaximumHeight(160)
        log_card.box.addWidget(self.log_view)
        rail_lay.addWidget(log_card)

        # 结果摘要（左栏）；画面在中央舞台的「最终输出」页
        self.res_card = Card("处理结果")
        self.res_text = label("还没有结果", "PageSub", wrap=True)
        self.res_card.box.addWidget(self.res_text)
        btns = QHBoxLayout()
        btns.setSpacing(T.SPACE_S)
        self.btn_result = QPushButton("打开结果")
        self.btn_result.setObjectName("Ghost")
        self.btn_result.clicked.connect(self._open_result)
        self.btn_report = QPushButton("打开报告")
        self.btn_report.setObjectName("Ghost")
        self.btn_report.clicked.connect(self._open_report)
        self.btn_diag = QPushButton("诊断这次任务")
        self.btn_diag.setObjectName("Ghost")
        self.btn_diag.setEnabled(False)
        self.btn_diag.setToolTip("让本地 AI 读任务台账，解释哪里出了问题、下一步怎么办")
        self.btn_diag.clicked.connect(self._diagnose)
        for b in (self.btn_result, self.btn_report, self.btn_diag):
            b.setEnabled(False)
            btns.addWidget(b)
        btns.addStretch(1)
        self.res_card.box.addLayout(btns)

        # 深度优化与开关单独一行：窄栏里不跟上面三个按钮挤在一起
        deep_row = QHBoxLayout()
        deep_row.setSpacing(T.SPACE_S)
        self.btn_deep = QPushButton("AI 深度优化")
        self.btn_deep.setObjectName("Primary")
        self.btn_deep.setToolTip(
            "让大模型自己调用工具（重新融合、补修复、换背景等）继续优化当前结果")
        self.btn_deep.setEnabled(False)
        self.btn_deep.clicked.connect(self._deep_optimize)
        deep_row.addWidget(self.btn_deep)
        deep_row.addStretch(1)
        self.chk_model_opt = QCheckBox("允许大模型调用工具优化")
        self.chk_model_opt.setChecked(bool(settings.get("ai_optimize_use_model", False)))
        self.chk_model_opt.setToolTip(
            "开启后，图片任务在导出前会追加一轮大模型工具调用；工具与参数仍受策略层审计")
        self.chk_model_opt.toggled.connect(
            lambda on: settings.set("ai_optimize_use_model", bool(on)))
        deep_row.addWidget(self.chk_model_opt)
        self.res_card.box.addLayout(deep_row)
        rail_lay.addWidget(self.res_card)
        rail_lay.addStretch(1)

        # ---- 运行态初始化（只能执行一次；以前误放在 resizeEvent 里会重置任务状态）----
        self._sync_ai_btn(True)
        self._result: dict = {}
        self._face_detector = None
        self._media_cache: dict = {}
        self._worker: _Worker | None = None
        self._preview_worker: _PreviewWorker | None = None
        self._preview: dict | None = None
        self._preview_key = ""
        self._force_restore = False
        self._resume_worker: _ResumeWorker | None = None
        self._opt: _OptWorker | None = None
        self._resume_items: list[dict] = []
        self._ai_job = None
        self._resume_job = None
        self._refresh_ai_pill()
        self._refresh_resume()
        self._sync_persons()
        try:
            self.mw.jobs.changed.connect(self._on_job_changed)
        except Exception:
            pass

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        shell = getattr(self, "shell", None)
        if shell is not None:
            shell.set_compact(shell.available_width() < T.STUDIO_BREAKPOINT_W)

    # ------------------------------------------------------------------
    def _sync_ai_btn(self, on: bool) -> None:
        self.chk_ai.setText("使用 AI 规划（开）" if on else "使用 AI 规划（关，走规则}")
        # 切换 AI 规划模式
        if on:
            # 开启 AI 规划：使用 llama.cpp 本地推理或 API 模式
            from ..ai import llama_cpp_client as ollama_client
            available, msg = ollama_client.available()
            if available:
                self.status.setText("AI 规划就绪，使用 llama.cpp 本地推理")
            else:
                self.status.setText(f"AI 规划不可用: {msg}；将使用规则引擎")
        else:
            # 关闭 AI 规划：使用传统规则引擎
            self.status.setText("已切换至规则引擎模式")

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
        except Exception:
            pass

    def _load_spins_from_scene(self) -> None:
        sc = getattr(self.mw, "scene", None)
        if sc is None:
            return
        try:
            self._loading_spins = True
            self.spin_threshold.setValue(float(sc.param("face", "similarity_threshold", 0.45)))
            self.spin_feather.setValue(float(sc.param("blend", "feather", 0.22)))
        except (TypeError, ValueError):
            pass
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

    def _refresh_cost_hint(self, plan: dict | None = None) -> None:
        """按当前画质配置与目标素材，给出"预计耗时"量级提示。"""
        from ..core import estimate
        if not hasattr(self, "cost_hint"):
            return
        path = self.row_target.value().strip()
        if not path or not Path(path).exists():
            self.cost_hint.setText("")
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
                self.cost_hint.setText(estimate.video_hint(
                    frames, faces, fps=fps, with_restore=with_restore,
                    assume_all_faces=not picked))
            else:
                self.cost_hint.setText(estimate.image_hint(with_restore=with_restore))
        except Exception as exc:
            self.cost_hint.setText(f"耗时估算不可用：{exc}")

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
        except Exception:
            pass

    def refresh(self) -> None:
        self._fill_rows_from_scene()
        self._load_spins_from_scene()
        self._refresh_ai_pill()
        self._refresh_resume()
        self._sync_persons()
        self._update_media_preview()
        for d in registry.describe_all():
            p = self.engine_pills.get(d["id"])
            if p:
                p.setText(f"{d['name']}·禁用" if d.get("blocked") else
                          f"{d['name']}·就绪" if d["available"] else f"{d['name']}·缺失")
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
                if self.btn_run.text() in ("许可限制下已禁用", "生成方案"):
                    self.btn_run.setText("生成方案")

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
        path = self.row_target.value().strip()
        owner = os.path.normcase(os.path.abspath(path)) if path else ""
        # 同一目标素材刷新时保留已有勾选；换了素材才清空，避免把别人的人 id 套过来
        keep = ({pid for pid, cb in self.person_checks.items() if cb.isChecked()}
                if owner == self._person_owner else set())
        for cb in self.person_checks.values():
            self.person_flow.removeWidget(cb)
            cb.deleteLater()
        self.person_checks.clear()
        self._person_owner = owner
        rec = self._target_record()
        persons = sorted((rec or {}).get("persons") or [],
                         key=lambda p: int(p.get("pid") or 0))
        if not persons:
            self.person_hint.setText("当前素材不在项目里（或还没分析人物）：按画面里全部人脸处理")
            return
        self.person_hint.setText("勾选后只换这些人；不勾 = 全部人脸。人物来自项目分析结果")
        for p in persons:
            pid = int(p.get("pid") or 0)
            cb = QCheckBox(f"人物 {pid:02d}")
            cb.setToolTip(os.path.basename(p.get("thumb", "")) or "项目人物缩略图")
            cb.setChecked(pid in keep)
            cb.setEnabled(not getattr(self, "_busy", False))
            cb.toggled.connect(lambda _=False: self._refresh_cost_hint())
            self.person_flow.insertWidget(self.person_flow.count() - 1, cb)
            self.person_checks[pid] = cb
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
            self._preview_worker and self._preview_worker.isRunning()) or any(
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
        return (os.path.abspath(src), os.path.abspath(tgt), self.req.text().strip(),
                bool(self.chk_ai.isChecked()), bool(self.chk_full_quality.isChecked()),
                bool(self._force_restore), self._restore_requested(),
                tuple(sorted(self._person_thumbs().items())))

    @button_guard("ai_start", cooldown_ms=1000)
    def _start(self) -> None:
        block = models.model_block_reason("inswapper") or models.model_block_reason("arcface")
        if block:
            QMessageBox.warning(self, "许可限制", block)
            return
        # 模型就绪检查：未就绪时弹引导对话框，跳转设置页检查随包模型
        if not require_model_ready(self, self.mw.engine,
                                   lambda: self.mw.navigate("settings")):
            return
        src = self.row_source.value()
        tgt = self.row_target.value()
        if not src or not os.path.exists(src):
            QMessageBox.warning(self, "缺少来源照片", "请先选择一张作为身份来源的照片。")
            return
        if not tgt or not os.path.exists(tgt):
            QMessageBox.warning(self, "缺少目标素材", "请选择要处理的图片或视频。")
            return
        problem = self._check_inputs(src, tgt)
        if problem:
            QMessageBox.warning(self, "素材检查未通过", problem)
            return
        if self._ai_busy():
            QMessageBox.information(self, "任务队列正忙",
                                    "当前有任务在运行或排队；单任务模式会按提交顺序执行，"
                                    "请等它结束后再提交。")
            return

        key = self._preview_signature(src, tgt)
        # 第一次只生成方案，不执行；用户可改阈值/羽化，再点“确认并执行”
        if not self._preview or self._preview_key != key:
            self._preview = None
            self._preview_key = key
            self._do_preview(src, tgt, key)
            return
        self._execute_preview(src, tgt)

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
                # 只保留底部操作条这一个主按钮，避免同屏两个「确认并执行」
                self.btn_run.setText("确认并执行")
                self.btn_execute.hide()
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
        except (TypeError, ValueError):
            pass
        for s in plan.get("steps") or []:
            if s.get("engine") in ("swap_faces", "blend_fusion"):
                try:
                    self.spin_feather.setValue(float((s.get("params") or {}).get("feather") or 0.22))
                except (TypeError, ValueError):
                    pass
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
            inner = _Worker(src, tgt, self.req.text().strip(), str(OUTPUTS_DIR),
                            self.chk_ai.isChecked(), person_thumbs, self,
                            force_restore=force_restore, quality_mode=quality_mode,
                            plan_override=plan_snapshot, max_replans=2)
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

    def _on_progress(self, pct: int, msg: str) -> None:
        self.bar.setValue(pct)
        self.status.setText(msg)
        self.log_view.appendPlainText(f"[{pct:3d}%] {msg}")

    def _verify_output(self, path: str, kind: str | None) -> tuple[bool, str]:
        if not path:
            return False, "没有生成输出文件"
        p = Path(path)
        if not p.exists() or p.stat().st_size <= 0:
            return False, "输出文件不存在或为空"
        try:
            if kind == "video":
                cap = cv2.VideoCapture(str(p))
                if not cap.isOpened():
                    return False, "视频无法打开"
                frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                cap.release()
                if frames <= 0:
                    return False, "视频没有可读取的画面"
                return True, f"{frames} 帧"
            img = imread_unicode(p, cv2.IMREAD_UNCHANGED)
            if img is None or not getattr(img, "size", 0):
                return False, "图片无法解码"
            return True, f"{img.shape[1]}×{img.shape[0]}"
        except Exception as exc:
            return False, f"读取失败：{exc}"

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
        if out_ok and self.mw.project:
            try:
                self.mw.register_output(
                    "video" if res.get("kind") == "video" else "image", out,
                    note=f"AI智能合成工作台｜{verdict}｜输出检查通过", type_="final")
            except Exception as exc:
                self.log_view.appendPlainText(f"登记输出历史失败：{exc}")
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
        if out and os.path.exists(out):
            self.stage_preview.show_output(out, "最终输出")
            self.stage_preview.tabs.setCurrentIndex(2)
            self.res_img.show()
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
        if res.get("saved") and out and os.path.exists(out):
            self.stage_preview.show_output(out, "AI 深度优化")
            self.stage_preview.tabs.setCurrentIndex(2)
            self.res_img.show()
            try:
                self.mw.register_output("image", out, "AI智能合成工作台｜AI 深度优化", "final")
            except Exception as exc:
                self.log_view.appendPlainText(f"登记优化结果失败：{exc}")
            self._result["output"] = out
            self.res_text.setText(self.res_text.text()
                                  + f"\nAI 深度优化已应用（{res.get('source', '本地规则')}）：{note}")
            self.status.setText(f"AI 深度优化完成：{note}")
        else:
            self.res_text.setText(self.res_text.text()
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


