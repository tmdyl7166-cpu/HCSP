"""右侧参数中心：六组可折叠参数，全部写回当前场景。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from ..core.project import Scene
from ..core.swap import EngineStatus
from . import theme
from .common import (Card, CheckRow, CollapsibleGroup, ComboRow, NumberRow, PathRow,
                     Pill, SliderRow, hline, label)
from ..core.error_log import note_swallowed


class TextRow(QWidget):
    changed = Signal(str)

    def __init__(self, name: str, value: str = "", placeholder: str = "", parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        lb = label(name, "Muted")
        lb.setFixedWidth(84)
        h.addWidget(lb)
        self.edit = QLineEdit(value)
        self.edit.setPlaceholderText(placeholder)
        h.addWidget(self.edit, 1)
        self.edit.textChanged.connect(self.changed)

    def value(self) -> str:
        return self.edit.text()

    def set_value(self, v: str) -> None:
        self.edit.blockSignals(True)
        self.edit.setText(v)
        self.edit.blockSignals(False)


class Inspector(QFrame):
    paramsChanged = Signal()
    mappingChanged = Signal()
    generatePreview = Signal()
    exportFinal = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Inspector")
        self.setMinimumWidth(280)
        self.setMaximumWidth(360)
        self._scene: Scene | None = None
        self._loading = False
        self._sources: list[dict] = []
        self._persons: list[dict] = []
        self._build()

    # ------------------------------------------------------------------
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        head = QWidget()
        hl = QVBoxLayout(head)
        hl.setContentsMargins(14, 12, 14, 8)
        hl.setSpacing(6)
        row = QHBoxLayout()
        row.addWidget(label("参数中心", "SectionTitle"))
        row.addStretch(1)
        self.scene_pill = Pill("无场景", "muted")
        row.addWidget(self.scene_pill)
        hl.addLayout(row)
        self.scene_combo = QComboBox()
        self.scene_combo.currentIndexChanged.connect(self._on_scene_combo)
        hl.addWidget(self.scene_combo)
        # 默认只显示核心参数；勾选后展开全部高级参数
        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        self.chk_advanced = QCheckBox("高级参数")
        self.chk_advanced.setToolTip("默认只显示来源/换脸效果等核心参数；勾选后展开视频、图像、输出等全部高级参数")
        self.chk_advanced.toggled.connect(self._apply_mode)
        mode_row.addWidget(self.chk_advanced)
        mode_row.addStretch(1)
        hl.addLayout(mode_row)
        outer.addWidget(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        self._host_layout = QVBoxLayout(host)
        self._host_layout.setContentsMargins(12, 2, 12, 10)
        self._host_layout.setSpacing(8)
        scroll.setWidget(host)
        outer.addWidget(scroll, 1)

        # ---- A 人脸映射 ----
        a = QWidget()
        al = QVBoxLayout(a)
        al.setContentsMargins(8, 0, 8, 0)
        al.setSpacing(7)
        self.source_combo = QComboBox()
        self.source_row = self._combo_with_label("来源照片", self.source_combo)
        self.source_combo.currentIndexChanged.connect(self._on_source_combo)
        al.addWidget(self.source_row)
        self.persons_hint = label("目标人物在“人物管理”中选择", "Hint")
        al.addWidget(self.persons_hint)
        self.match_row = ComboRow("匹配方式", ["自动匹配", "手动指定"])
        al.addWidget(self.match_row)
        self.threshold_row = SliderRow("检测阈值", 0.3, 0.95, 0.6, 0.01)
        al.addWidget(self.threshold_row)
        self.multi_row = CheckRow("多人物映射", True, "同一场景多个目标人物")
        al.addWidget(self.multi_row)
        self._host_layout.addWidget(CollapsibleGroup("A · 人脸映射", a, "核心"))

        # ---- B 换脸效果 ----
        b = QWidget()
        bl = QVBoxLayout(b)
        bl.setContentsMargins(8, 0, 8, 0)
        bl.setSpacing(7)
        self.feather_row = CheckRow("边缘自然过渡", True, "贴脸边界更柔和")
        self.color_row = CheckRow("色彩匹配", True, "跟随原画面光线与肤色")
        self.restore_row = CheckRow("换脸后修复画质", False, "更清晰，每张脸多约 2 秒")
        self.swap_all_row = CheckRow("画面里所有人脸都换", True, "关闭后只换最大的一张，更快")
        for w in (self.feather_row, self.color_row, self.restore_row, self.swap_all_row):
            bl.addWidget(w)
        self.engine_note = label("这几项会同时用在“生成预览”和“正式导出”上", "Hint", wrap=True)
        bl.addWidget(self.engine_note)
        self._host_layout.addWidget(CollapsibleGroup("B · 换脸效果", b))

        # ---- C 视频处理 ----
        c = QWidget()
        cl = QVBoxLayout(c)
        cl.setContentsMargins(8, 0, 8, 0)
        cl.setSpacing(7)
        grid = QGridLayout()
        grid.setSpacing(6)
        self.start_row = NumberRow("开始时间", 0, 36000, 0, 0.5, 1, " s")
        self.end_row = NumberRow("结束时间", 0, 36000, 0, 0.5, 1, " s")
        grid.addWidget(self.start_row, 0, 0)
        grid.addWidget(self.end_row, 1, 0)
        cl.addLayout(grid)
        self.fps_mode_row = ComboRow("帧率模式", ["源帧率", "自定义帧率"])
        self.fps_row = NumberRow("输出帧率", 1, 120, 25, 1, 0, " fps")
        self.res_row = ComboRow("输出分辨率", ["原始分辨率", "1080p", "720p", "480p"])
        self.codec_row = ComboRow("视频编码", ["mp4v (H.264 兼容)", "avc1"])
        self.audio_row = CheckRow("保留原音轨", True, "系统需安装 ffmpeg")
        for w in (self.fps_mode_row, self.fps_row, self.res_row, self.codec_row,
                  self.audio_row):
            cl.addWidget(w)
        self.group_video = CollapsibleGroup("C · 视频处理", c)
        self._host_layout.addWidget(self.group_video)

        # ---- D 图像处理 ----
        d = QWidget()
        dl = QVBoxLayout(d)
        dl.setContentsMargins(8, 0, 8, 0)
        dl.setSpacing(7)
        self.maxsize_row = NumberRow("最大边长", 0, 12000, 0, 100, 0, " px")
        self.imgfmt_row = ComboRow("图片格式", ["jpg", "png", "webp"])
        self.quality_img_row = NumberRow("图片质量", 50, 100, 95, 1, 0, " %")
        self.ratio_row = CheckRow("保持原始比例", True)
        self.exif_row = CheckRow("保留 EXIF", True)
        for w in (self.maxsize_row, self.imgfmt_row, self.quality_img_row,
                  self.ratio_row, self.exif_row):
            dl.addWidget(w)
        self._host_layout.addWidget(CollapsibleGroup("D · 图像处理", d))
        self.group_image = self._host_layout.itemAt(self._host_layout.count() - 1).widget()

        # ---- E 运行信息 ----
        e = QWidget()
        el = QVBoxLayout(e)
        el.setContentsMargins(8, 0, 8, 0)
        el.setSpacing(6)
        self.gpu_note = label("", "Muted2", wrap=True)
        self.speed_note = label("", "Hint", wrap=True)
        el.addWidget(self.gpu_note)
        el.addWidget(self.speed_note)
        self._host_layout.addWidget(CollapsibleGroup("E · 电脑与速度", e))

        # ---- F 输出 ----
        f = QWidget()
        fl = QVBoxLayout(f)
        fl.setContentsMargins(8, 0, 8, 0)
        fl.setSpacing(7)
        self.outdir_row = PathRow("输出目录", "", "dir")
        self.outname_row = TextRow("命名模板", "{scene}_{time}", "可用 {scene} {time}")
        self.outres_row = ComboRow("输出分辨率", ["跟随场景", "1080p", "720p", "480p"])
        self.outaudio_row = ComboRow("音频编码", ["aac", "复制原音轨", "无音频"])
        self.outfmt_row = ComboRow("图片格式", ["跟随场景", "jpg", "png"])
        self.autosave_row = CheckRow("自动保存项目", True)
        for w in (self.outdir_row, self.outname_row, self.outres_row,
                  self.outaudio_row, self.outfmt_row, self.autosave_row):
            fl.addWidget(w)
        self._host_layout.addWidget(CollapsibleGroup("F · 输出", f))
        self.group_output = self._host_layout.itemAt(self._host_layout.count() - 1).widget()
        self._host_layout.addStretch(1)
        # 默认简化模式：隐藏视频/图像/输出三组高级参数
        self._advanced_groups = [w for w in (
            getattr(self, "group_video", None),
            getattr(self, "group_image", None),
            getattr(self, "group_output", None),
        ) if w is not None]
        self._apply_mode(False)

        # ---- 底部动作 ----
        foot = QFrame()
        foot.setObjectName("InspectorFoot")
        fv = QVBoxLayout(foot)
        fv.setContentsMargins(14, 10, 14, 12)
        fv.setSpacing(8)
        self.status_line = label("", "Hint", wrap=True)
        fv.addWidget(self.status_line)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.preview_btn = QPushButton("生成预览")
        self.preview_btn.setObjectName("Primary")
        self.preview_btn.clicked.connect(self.generatePreview)
        self.export_btn = QPushButton("正式导出")
        self.export_btn.clicked.connect(self.exportFinal)
        btns.addWidget(self.preview_btn, 1)
        btns.addWidget(self.export_btn, 1)
        fv.addLayout(btns)
        outer.addWidget(foot)

        # ---- 全部变更连接 ----
        self.controls = {
            "face": {"detect_threshold": self.threshold_row,
                     "multi_map": self.multi_row},
            "blend": {"edge_feather": self.feather_row, "color_match": self.color_row,
                      "restore": self.restore_row, "swap_all": self.swap_all_row},
            "video": {"start": self.start_row, "end": self.end_row,
                      "fps_mode": self.fps_mode_row, "fps": self.fps_row,
                      "resolution": self.res_row, "codec": self.codec_row,
                      "keep_audio": self.audio_row},
            "image": {"max_size": self.maxsize_row, "format": self.imgfmt_row,
                      "quality": self.quality_img_row, "keep_ratio": self.ratio_row,
                      "keep_exif": self.exif_row},
            "gpu": {},
            "output": {"dir": self.outdir_row, "name": self.outname_row,
                       "resolution": self.outres_row, "audio_codec": self.outaudio_row,
                       "image_format": self.outfmt_row, "autosave": self.autosave_row},
        }
        for group, items in self.controls.items():
            for key, w in items.items():
                sig = getattr(w, "changed", None) or getattr(w, "toggled", None)
                if sig is not None:
                    sig.connect(lambda _v, g=group, k=key: self._write(g, k, _v))

    def _combo_with_label(self, name: str, combo: QComboBox) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        lb = label(name, "Muted")
        lb.setFixedWidth(84)
        h.addWidget(lb)
        h.addWidget(combo, 1)
        return w

    def _apply_mode(self, advanced: bool) -> None:
        """简化模式隐藏高级参数组；高级模式全部展开。

        视频处理组还要求当前场景不是图片模式才显示。
        """
        video_group = getattr(self, "group_video", None)
        scene_is_image = bool(self._scene and self._scene.mode == "image")
        for g in getattr(self, "_advanced_groups", []):
            try:
                if g is video_group:
                    g.setVisible(bool(advanced) and not scene_is_image)
                else:
                    g.setVisible(bool(advanced))
            except Exception as exc:
                note_swallowed('app/ui/inspector.py:276 Inspector._apply_mode', exc)

    # ------------------------------------------------------------------
    def set_scenes(self, scenes: list[Scene], active_id: str) -> None:
        self.scene_combo.blockSignals(True)
        self.scene_combo.clear()
        mode_cn = {"image": "照片", "video": "视频", "camera": "摄像头"}
        for s in scenes:
            self.scene_combo.addItem(f"{s.name} · {mode_cn.get(s.mode, s.mode)}", s.id)
        idx = self.scene_combo.findData(active_id)
        if idx >= 0:
            self.scene_combo.setCurrentIndex(idx)
        self.scene_combo.blockSignals(False)

    def set_sources(self, sources: list[dict], active_id: str) -> None:
        self._sources = sources or []
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        self.source_combo.addItem("未选择来源", "")
        for s in self._sources:
            self.source_combo.addItem(s.get("name", "来源"), s.get("id"))
        idx = self.source_combo.findData(active_id)
        self.source_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.source_combo.blockSignals(False)

    def set_engine(self, status: EngineStatus, gpu_text: str) -> None:
        self.gpu_note.setText(gpu_text)
        if status.swap_ready:
            self.status_line.setText("<span style='color:#34D399'>换脸功能可用</span> · 改了参数立刻生效")
            device = "显卡" if "CUDA" in (status.provider or "") else "处理器"
            self.speed_note.setText(
                f"当前用{device}运算：一张脸约 1 秒，视频按秒数累计，建议先用短片段试效果。")
        else:
            self.status_line.setText(
                f"<span style='color:#F5B544'>暂时只能预览原画面</span> · {status.reason}")
            self.speed_note.setText("装好换脸模型后，这里会显示预估速度。")
        self.preview_btn.setToolTip(status.detail or status.reason)
        self.export_btn.setToolTip(status.detail or "按当前设置导出")

    def set_scene(self, scene: Scene | None, persons: list[dict], sources: list[dict]) -> None:
        self._scene = scene
        self._persons = persons or []
        self.set_sources(sources, scene.source_id if scene else "")
        if not scene:
            self.scene_pill.setText("无场景")
            return
        self.scene_pill.setText(scene.name)
        self._apply_mode(self.chk_advanced.isChecked())
        self._load_values(scene)

    def _load_values(self, scene: Scene) -> None:
        self._loading = True
        p = scene.params
        self.threshold_row.set_value(float(p["face"].get("detect_threshold", 0.6)))
        self.multi_row.set_value(bool(p["face"].get("multi_map", True)))
        self.restore_row.set_value(bool(p["blend"].get("restore", False)))
        self.swap_all_row.set_value(bool(p["blend"].get("swap_all", True)))
        self.start_row.set_value(float(p["video"].get("start", 0)))
        self.end_row.set_value(float(p["video"].get("end", 0)))
        self.fps_mode_row.set_value("源帧率" if p["video"].get("fps_mode") == "source" else "自定义帧率")
        self.fps_row.set_value(float(p["video"].get("fps") or 25))
        self.res_row.set_value({"source": "原始分辨率", "1080p": "1080p",
                                "720p": "720p", "480p": "480p"}.get(
                                    str(p["video"].get("resolution", "source")), "原始分辨率"))
        self.codec_row.set_value("mp4v (H.264 兼容)" if p["video"].get("codec") == "mp4v" else "avc1")
        self.audio_row.set_value(bool(p["video"].get("keep_audio", True)))
        self.maxsize_row.set_value(float(p["image"].get("max_size", 0)))
        self.imgfmt_row.set_value(str(p["image"].get("format", "jpg")))
        self.quality_img_row.set_value(float(p["image"].get("quality", 95)))
        self.ratio_row.set_value(bool(p["image"].get("keep_ratio", True)))
        self.exif_row.set_value(bool(p["image"].get("keep_exif", True)))
        self.outdir_row.set_value(str(p["output"].get("dir", "")))
        self.outname_row.set_value(str(p["output"].get("name", "{scene}_{time}")))
        self.outres_row.set_value({"scene": "跟随场景", "1080p": "1080p", "720p": "720p",
                                   "480p": "480p"}.get(str(p["output"].get("resolution", "scene")),
                                                       "跟随场景"))
        self.outaudio_row.set_value({"aac": "aac", "copy": "复制原音轨",
                                     "none": "无音频"}.get(
                                         str(p["output"].get("audio_codec", "aac")), "aac"))
        self.outfmt_row.set_value({"scene": "跟随场景", "jpg": "jpg",
                                   "png": "png"}.get(str(p["output"].get("image_format", "scene")),
                                                     "跟随场景"))
        self.autosave_row.set_value(bool(p["output"].get("autosave", True)))
        self._loading = False

    # ------------------------------------------------------------------
    def _write(self, group: str, key: str, value) -> None:
        if self._loading or self._scene is None:
            return
        mapped: object = value
        if group == "video":
            if key == "fps_mode":
                mapped = "source" if value == "源帧率" else "custom"
            elif key == "resolution":
                mapped = {"原始分辨率": "source", "1080p": "1080p", "720p": "720p",
                          "480p": "480p"}.get(value, "source")
            elif key == "codec":
                mapped = "mp4v" if str(value).startswith("mp4v") else "avc1"
        elif group == "gpu":
            if key == "device":
                mapped = {"自动": "auto", "CUDA": "cuda", "CPU": "cpu"}.get(value, "auto")
            elif key == "priority":
                mapped = {"速度优先": "speed", "均衡": "balanced",
                          "画质优先": "quality"}.get(value, "balanced")
            elif key == "proc_res":
                mapped = int(value)
        elif group == "output":
            if key == "resolution":
                mapped = {"跟随场景": "scene", "1080p": "1080p", "720p": "720p",
                          "480p": "480p"}.get(value, "scene")
            elif key == "audio_codec":
                mapped = {"aac": "aac", "复制原音轨": "copy", "无音频": "none"}.get(value, "aac")
            elif key == "image_format":
                mapped = {"跟随场景": "scene", "jpg": "jpg", "png": "png"}.get(value, "scene")
        self._scene.set_param(group, key, mapped)
        if group == "blend" and key == "preview_quality":
            pass
        self.paramsChanged.emit()

    def _on_source_combo(self, _index: int) -> None:
        if self._loading or self._scene is None:
            return
        self._scene.source_id = self.source_combo.currentData() or ""
        self._scene.touch()
        self.mappingChanged.emit()

    def _on_scene_combo(self, _index: int) -> None:
        sc_id = self.scene_combo.currentData()
        if sc_id:
            self.sceneSelected.emit(sc_id)

    sceneSelected = Signal(str)

    def set_target_info(self, target: dict | None) -> None:
        if target:
            self.persons_hint.setText(
                f"目标素材检测到 {len(target.get('persons', []))} 个人物，"
                f"已在场景中选择 {len(self._scene.selected) if self._scene else 0} 个")
        else:
            self.persons_hint.setText("尚未导入目标素材")
