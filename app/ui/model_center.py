"""AI 模型中心：本地 Ollama / OpenAI 兼容云端 / 本地图像模型状态。

产品边界：
- 除 Ollama 程序与 Ollama 本地大模型外，运行工具和人脸模型全部随包内置；
  本页只负责语言模型的“按需安装/配置”，不会替代人脸模型；
- 云端只保存加密后的 API Key（DPAPI），界面永远不回显完整密钥；
- 连接测试用独立线程，失败信息中文化，不弹 traceback。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea, QTabWidget,
    QVBoxLayout, QWidget,
)

from ..ai import llama_cpp_client as ollama_client
from ..core import ai_presets, hardware, models, secret_store
from ..core.settings import settings
from .common import Pill, label


class _ConnectWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, provider: str, base: str, model: str, key: str, parent=None):
        super().__init__(parent)
        self.provider, self.base, self.model, self.key = provider, base, model, key

    def run(self) -> None:
        try:
            if self.provider == "cloud":
                ok, msg = ollama_client.test_connection(self.base, self.key, self.model)
            else:
                ok, msg = ollama_client.test_local(self.base, self.model)
            self.done.emit(bool(ok), str(msg))
        except Exception as exc:
            self.done.emit(False, f"连接测试失败：{exc}")


class _PullWorker(QThread):
    progress = Signal(str, float, float, float)
    done = Signal(bool, str)

    def __init__(self, model: str, base: str, expected_gb: float = 0.0, parent=None):
        super().__init__(parent)
        self.model, self.base = model, base
        self.expected_gb = expected_gb
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            ok, msg = ollama_client.pull_model(
                self.model, self.base,
                progress=lambda text, pct, done, total:
                self.progress.emit(text, pct, done, total),
                cancel=self._cancel.is_set,
                expected_gb=self.expected_gb)
            self.done.emit(bool(ok), str(msg))
        except Exception as exc:
            self.done.emit(False, f"安装失败：{exc}")


class _ModelsWorker(QThread):
    """用显式地址+密钥读取云端模型列表（不读写全局配置）。"""

    done = Signal(bool, list, str)

    def __init__(self, base: str, key: str, preferred: str = "", parent=None):
        super().__init__(parent)
        self.base, self.key, self.preferred = base, key, preferred

    def run(self) -> None:
        try:
            ok, names, msg = ollama_client.fetch_models(
                self.base, self.key, preferred=self.preferred)
            self.done.emit(bool(ok), list(names or []), str(msg))
        except Exception as exc:
            self.done.emit(False, [], f"获取模型列表失败：{exc}")


_LIVE_WORKERS: set = set()      # 保证后台线程没结束时不会被 Python 回收


class ModelCenterDialog(QDialog):
    def __init__(self, mw, parent=None):
        super().__init__(parent)
        self.mw = mw
        self.setWindowTitle("模型中心")
        # 按屏幕可用区域给默认大小：1100×700 机器上也不会超出屏幕，720 高以下仍可滚动
        self.setMinimumSize(760, 560)
        scr = QApplication.primaryScreen()
        w, h = 860, 700
        if scr is not None:
            avail = scr.availableGeometry()
            w = min(w, max(760, avail.width() - 120))
            h = min(h, max(560, avail.height() - 80))
        self.resize(w, h)
        self._worker = None
        self._pull_worker = None
        self._models_worker = None
        # 开窗后静默取一次模型列表用的定时器：随窗口一起销毁，不会打到已关闭的窗口
        self._auto_list_timer = QTimer(self)
        self._auto_list_timer.setSingleShot(True)
        self._auto_list_timer.timeout.connect(self._auto_list_cloud)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("模型中心", "PageTitle"))
        self.status_pill = Pill("未检测", "muted")
        head.addWidget(self.status_pill)
        head.addStretch(1)
        lay.addLayout(head)
        lay.addWidget(label(
            "人脸模型与运行工具已随安装包内置；仅 Ollama 本机大模型需要按需安装。"
            "本地大模型与云端服务可随时切换。", "PageSub", wrap=True))
        self.status_hint = label("", "Muted2", wrap=True)
        lay.addWidget(self.status_hint)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._language_tab(), "语言模型（需求理解/规划）")
        self.tabs.addTab(self._image_tab(), "图像模型（换脸/修复）")
        lay.addWidget(self.tabs, 1)
        bottom = QHBoxLayout()
        self.btn_save = QPushButton("保存配置")
        self.btn_save.setObjectName("Primary")
        self.btn_save.clicked.connect(self._save)
        self.btn_close = QPushButton("关闭")
        self.btn_close.setObjectName("Ghost")
        self.btn_close.clicked.connect(self.reject)
        bottom.addStretch(1)
        bottom.addWidget(self.btn_close)
        bottom.addWidget(self.btn_save)
        lay.addLayout(bottom)
        self._load()

    # ------------------------------------------------------------------
    def _language_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        prov = QGroupBox("这台电脑的推荐")
        hl = QVBoxLayout(prov)
        top = QHBoxLayout()
        self.hw_title = label("正在识别这台电脑…", "Muted")
        self.hw_pill = Pill("检测中", "muted")
        self.btn_use_auto = QPushButton("启用自动选择")
        self.btn_use_auto.setObjectName("Ghost")
        self.btn_use_auto.clicked.connect(self._use_auto)
        top.addWidget(self.hw_title, 1)
        top.addWidget(self.hw_pill)
        top.addWidget(self.btn_use_auto)
        hl.addLayout(top)
        self.hw_detail = label("", "Muted2", wrap=True)
        hl.addWidget(self.hw_detail)
        lay.addWidget(prov)

        prov = QGroupBox("使用方式")
        pl = QVBoxLayout(prov)
        row = QHBoxLayout()
        self.cmb_provider = QComboBox()
        self.cmb_provider.addItem("自动（按这台电脑的配置推荐）", "auto")
        self.cmb_provider.addItem("本机 Ollama（离线可用，需自行安装模型）", "local")
        self.cmb_provider.addItem("云端 OpenAI 兼容接口（需网络与 API Key）", "cloud")
        self.cmb_provider.currentIndexChanged.connect(self._provider_changed)
        row.addWidget(self.cmb_provider, 1)
        pl.addLayout(row)
        self.auto_hint = label(
            "自动模式只在“语言模型”上二选一：理解需求、生成方案、检查结果。"
            "换脸和修复仍在本机运行，不会上传素材。", "Muted2", wrap=True)
        self.auto_hint.setVisible(False)
        pl.addWidget(self.auto_hint)
        lay.addWidget(prov)

        self.local_box = QGroupBox("本机模型")
        lf = QFormLayout(self.local_box)
        self.local_base = QLineEdit()
        self.local_base.setPlaceholderText("http://127.0.0.1:11434")
        self.local_model = QComboBox()
        self.local_model.setEditable(True)
        self.local_model.setMinimumWidth(280)
        self.btn_list_local = QPushButton("刷新本机模型")
        self.btn_list_local.setObjectName("Ghost")
        self.btn_list_local.clicked.connect(self._list_local)
        self.btn_test_local = QPushButton("测试连接")
        self.btn_test_local.clicked.connect(self._test_local)
        brow = QHBoxLayout()
        brow.addWidget(self.local_base, 1)
        brow.addWidget(self.btn_list_local)
        brow.addWidget(self.btn_test_local)
        lf.addRow("服务地址", brow)
        lf.addRow("使用模型", self.local_model)

        install_box = QGroupBox("可选安装（仅 Ollama 官方模型库）")
        iv = QVBoxLayout(install_box)
        iv.setSpacing(8)
        top = QHBoxLayout()
        self.cmb_local_preset = QComboBox()
        for item in ai_presets.PRESETS:
            self.cmb_local_preset.addItem(
                f"{item.name} · {item.tier} · 约 {item.size_text}", item.key)
        self.cmb_local_preset.currentIndexChanged.connect(self._preset_changed_local)
        self.preset_pill = Pill("待检测", "muted")
        top.addWidget(self.cmb_local_preset, 1)
        top.addWidget(self.preset_pill)
        iv.addLayout(top)
        self.preset_detail = label("", "Muted2", wrap=True)
        iv.addWidget(self.preset_detail)
        bar_row = QHBoxLayout()
        self.preset_bar = QProgressBar()
        self.preset_bar.setRange(0, 100)
        self.preset_bar.setValue(0)
        self.preset_bar.setVisible(False)
        self.btn_cancel_preset = QPushButton("取消下载")
        self.btn_cancel_preset.setObjectName("Ghost")
        self.btn_cancel_preset.setVisible(False)
        self.btn_cancel_preset.clicked.connect(self._cancel_preset)
        bar_row.addWidget(self.preset_bar, 1)
        bar_row.addWidget(self.btn_cancel_preset)
        iv.addLayout(bar_row)
        actions = QHBoxLayout()
        self.btn_install_preset = QPushButton("安装并使用")
        self.btn_install_preset.setObjectName("Primary")
        self.btn_install_preset.clicked.connect(self._install_preset)
        self.btn_use_preset = QPushButton("使用已安装模型")
        self.btn_use_preset.setObjectName("Ghost")
        self.btn_use_preset.clicked.connect(self._use_preset)
        actions.addWidget(self.btn_install_preset)
        actions.addWidget(self.btn_use_preset)
        actions.addStretch(1)
        iv.addLayout(actions)
        self.preset_note = label(
            "仅 Ollama 本机大模型按需下载；人脸模型与运行工具已随包内置。"
            "本机模型安装完成后才会切换，低配电脑建议优先使用云端 API。",
            "Muted2", wrap=True)
        iv.addWidget(self.preset_note)
        lf.addRow(install_box)
        lay.addWidget(self.local_box)

        self.cloud_box = QGroupBox("云端模型")
        cf = QFormLayout(self.cloud_box)
        self.cmb_preset = QComboBox()
        for name, url, model in ollama_client.CLOUD_PRESETS:
            self.cmb_preset.addItem(name, (url, model))
        self.cmb_preset.currentIndexChanged.connect(self._preset_changed)
        self.cloud_base = QLineEdit()
        self.cloud_base.setPlaceholderText("https://api.openai.com/v1")
        self.cloud_model = QComboBox()
        self.cloud_model.setEditable(True)
        self.cloud_model.setMinimumWidth(240)
        self.cloud_model.setToolTip(
            "验证通过后会自动列出该接口可用的模型；也可以手动输入模型名")
        self.btn_list_cloud = QPushButton("获取模型列表")
        self.btn_list_cloud.setObjectName("Ghost")
        self.btn_list_cloud.setToolTip(
            "用上面的地址和 API Key 读取 {地址}/models，自动填充可选模型")
        self.btn_list_cloud.clicked.connect(self._list_cloud)
        self.cloud_model_row = QHBoxLayout()
        self.cloud_model_row.addWidget(self.cloud_model, 1)
        self.cloud_model_row.addWidget(self.btn_list_cloud)
        self.cloud_key = QLineEdit()
        self.cloud_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.cloud_key.setPlaceholderText("粘贴 API Key；保存后加密，界面不回显")
        self.cloud_key_status = label("未设置", "Muted2")
        self.btn_show_key = QPushButton("显示")
        self.btn_show_key.setObjectName("Ghost")
        self.btn_show_key.setCheckable(True)
        self.btn_show_key.toggled.connect(self._toggle_key_visible)
        self.btn_test_cloud = QPushButton("测试连接")
        self.btn_test_cloud.clicked.connect(self._test_cloud)
        krow = QHBoxLayout()
        krow.addWidget(self.cloud_key, 1)
        krow.addWidget(self.btn_show_key)
        krow.addWidget(self.btn_test_cloud)
        cf.addRow("服务商", self.cmb_preset)
        cf.addRow("API 地址", self.cloud_base)
        cf.addRow("模型", self.cloud_model_row)
        self.cloud_model_hint = label(
            "连接测试成功后会自动列出可用模型（推荐项排在最前），也可以手动输入", "Muted2", wrap=True)
        cf.addRow("", self.cloud_model_hint)
        cf.addRow("API Key", krow)
        cf.addRow("", self.cloud_key_status)
        lay.addWidget(self.cloud_box)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(w)
        return scroll

    def _image_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        lay.addWidget(label("当前换脸/修复模型", "Muted", wrap=True))
        self.image_list = QVBoxLayout()
        self.image_list.setSpacing(6)
        lay.addLayout(self.image_list)
        row = QHBoxLayout()
        btn_open = QPushButton("打开模型管理")
        btn_open.setObjectName("Ghost")
        btn_open.clicked.connect(self._open_model_settings)
        btn_refresh = QPushButton("刷新状态")
        btn_refresh.setObjectName("Ghost")
        btn_refresh.clicked.connect(self._load)
        row.addWidget(btn_open)
        row.addWidget(btn_refresh)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(label(
            "人脸模型随安装包内置，缺失时请重新运行安装程序修复；"
            "仅限非商业研究的模型会显示许可限制。", "Muted2", wrap=True))
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------
    def _load(self) -> None:
        provider = str(settings.get("ai_provider", "auto"))
        idx = self.cmb_provider.findData(provider)
        self.cmb_provider.setCurrentIndex(max(0, idx))
        self.local_base.setText(str(settings.get("ai_base_url", "http://127.0.0.1:11434")))
        self.cloud_base.setText(str(settings.get("ai_cloud_base_url", "https://api.openai.com/v1")))
        self.cloud_model.clear()
        stored_model = str(settings.get("ai_cloud_model", "gpt-4o-mini") or "")
        if stored_model:
            self.cloud_model.addItem(stored_model, stored_model)
            self.cloud_model.setCurrentIndex(0)
        local_model = str(settings.get("ai_model", "qwen3.5:2b"))
        self.local_model.clear()
        self.local_model.addItem(local_model)
        self.local_model.setCurrentText(local_model)
        preset = ai_presets.by_tag(local_model)
        if preset is None:
            preset = ai_presets.recommend()
        idx = self.cmb_local_preset.findData(preset.key)
        if idx >= 0:
            self.cmb_local_preset.setCurrentIndex(idx)
        self._refresh_local_preset()
        stored = str(settings.get("ai_api_key", "") or "")
        if stored:
            try:
                self.cloud_key_status.setText("已设置（已加密）：" +
                                              secret_store.masked(secret_store.unprotect(stored)))
            except secret_store.SecretError as exc:
                self.cloud_key_status.setText(f"密钥不可用：{exc}")
        else:
            self.cloud_key_status.setText("未设置")
        self._refresh_hw()
        self._provider_changed()
        self._load_images()
        ok, msg = ollama_client.available()
        self.status_pill.set_kind("ok" if ok else "warn",
                                  "就绪" if ok else "未就绪")
        self.status_pill.setToolTip(msg)
        self.status_hint.setText(msg)
        # 打开窗口时如果云端已配置过密钥，就在后台先把可选模型取回来
        self._auto_list_timer.start(350)

    def _refresh_hw(self) -> None:
        stored = bool(settings.get("ai_api_key", ""))
        rec = hardware.recommendation(stored)
        self.hw_title.setText(rec.title)
        self.hw_pill.set_kind("warn" if rec.needs_cloud_key else "ok",
                              f"{rec.profile.tier_label}配置")
        extra = f"\n自动模式当前会使用：{rec.provider_label}"
        if rec.needs_cloud_key:
            extra += "（配置云端 API Key 后会自动切到云端）"
        self.hw_detail.setText(rec.detail + extra)
        is_auto = str(settings.get("ai_provider", "auto")).lower() == "auto"
        self.btn_use_auto.setEnabled(not is_auto)
        self.btn_use_auto.setText("已启用自动选择" if is_auto else "启用自动选择")

    def _load_images(self) -> None:
        while self.image_list.count():
            item = self.image_list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for row in models.inventory():
            box = QWidget()
            h = QHBoxLayout(box)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(8)
            h.addWidget(label(row["name"], "Muted"))
            h.addWidget(label(row["desc"], "Muted2"), 1)
            h.addWidget(Pill(f"{row['size_mb']:.0f} MB" if row["size_mb"] >= 1 else "0.2 MB",
                             "muted"))
            h.addWidget(Pill("已安装" if row["ready"] else "未安装",
                             "ok" if row["ready"] else "warn"))
            h.addWidget(Pill(row.get("license") or "未登记", "muted"))
            if row.get("blocked"):
                pill = Pill("许可禁用", "warn")
                pill.setToolTip(str(row.get("block_reason") or "见许可清单"))
                h.addWidget(pill)
            self.image_list.addWidget(box)

    def _provider_changed(self, *_args) -> None:
        data = self.cmb_provider.currentData()
        is_auto = data == "auto"
        is_cloud = data == "cloud"
        self.local_box.setVisible(is_auto or not is_cloud)
        self.cloud_box.setVisible(is_auto or is_cloud)
        self.auto_hint.setVisible(is_auto)
        self.btn_save.setText("保存配置" if is_auto else
                              ("保存并切换" if is_cloud else "保存配置"))

    def _use_auto(self) -> None:
        idx = self.cmb_provider.findData("auto")
        if idx >= 0:
            self.cmb_provider.setCurrentIndex(idx)
        self.mw.status_message("已选择自动模式；点“保存配置”后生效")

    def _preset_changed(self, *_args) -> None:
        data = self.cmb_preset.currentData() or ("", "")
        if data[0]:
            self.cloud_base.setText(data[0])
        if data[1]:
            self.cloud_model.setCurrentText(data[1])
        # 已经存过密钥时，选完服务商就顺手把可用模型拉回来（不阻塞界面）
        if data[0] and self._key_for_test():
            self._list_cloud(silent=True)

    def _toggle_key_visible(self, on: bool) -> None:
        self.cloud_key.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
        self.btn_show_key.setText("隐藏" if on else "显示")

    def _selected_preset(self) -> ai_presets.LocalModelPreset | None:
        key = self.cmb_local_preset.currentData()
        return ai_presets.get(str(key or ""))

    def _refresh_local_preset(self) -> None:
        preset = self._selected_preset()
        if not preset:
            return
        base = self.local_base.text().strip()
        names = ollama_client.list_models(base=base)
        is_installed = ai_presets.installed(preset.tag, names)
        assessment = ai_presets.assess(
            preset, profile=hardware.detect(), free_gb=ai_presets.free_disk_gb(),
            is_installed=is_installed)
        lines = [
            f"官方模型名：{preset.tag} · {preset.size_text} · {preset.context} 上下文 · "
            f"{preset.capabilities}",
            assessment.detail,
        ]
        if preset.note and not (assessment.title == "当前系统不支持" and
                                "仅支持 Mac" in preset.note):
            lines.append(preset.note)
        if not names:
            lines.append("本机模型服务当前没有响应；点“安装并使用”时会先尝试启动服务。")
        self.preset_detail.setText("\n".join(x for x in lines if x))
        if self._pull_worker and self._pull_worker.isRunning():
            return
        if is_installed:
            self.preset_pill.set_kind("ok", "已安装")
        else:
            self.preset_pill.set_kind(
                "err" if assessment.level == "err" else
                ("warn" if assessment.level == "warn" else "muted"),
                assessment.title)
        self.btn_install_preset.setEnabled(assessment.installable and not is_installed)
        if is_installed:
            self.btn_install_preset.setText("已安装")
        elif not assessment.installable:
            self.btn_install_preset.setText("无法安装")
        else:
            self.btn_install_preset.setText("安装并使用")
        style_name = ("Primary" if assessment.installable and not is_installed
                      else "Ghost")
        if self.btn_install_preset.objectName() != style_name:
            self.btn_install_preset.setObjectName(style_name)
            self.btn_install_preset.style().unpolish(self.btn_install_preset)
            self.btn_install_preset.style().polish(self.btn_install_preset)
            self.btn_install_preset.update()
        self.btn_install_preset.setToolTip(assessment.detail)
        self.btn_use_preset.setEnabled(is_installed and assessment.usable)
        self.btn_use_preset.setToolTip(
            "切换到这个已安装的本机模型" if is_installed else "先安装这个模型")

    def _preset_changed_local(self, *_args) -> None:
        self._refresh_local_preset()

    def _install_preset(self) -> None:
        if self._pull_worker and self._pull_worker.isRunning():
            return
        preset = self._selected_preset()
        if not preset:
            return
        base = self.local_base.text().strip()
        names = ollama_client.list_models(base=base)
        is_installed = ai_presets.installed(preset.tag, names)
        assessment = ai_presets.assess(
            preset, profile=hardware.detect(), free_gb=ai_presets.free_disk_gb(),
            is_installed=is_installed)
        if is_installed:
            self._use_preset()
            return
        if not assessment.installable:
            QMessageBox.warning(self, "暂时不能安装", assessment.detail)
            return
        question = (
            f"将安装 {preset.name}（{preset.tag}），约 {preset.size_text}，"
            f"需要至少 {preset.required_free_gb:.1f} GB 可用空间。\n\n"
            "下载完成后会切换到这个本机模型；如果同时处理视频，"
            "本机模型会占用一部分内存。是否继续？")
        if QMessageBox.question(
                self, "安装本机模型", question,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes) != QMessageBox.StandardButton.Yes:
            return
        self.preset_bar.setVisible(True)
        self.preset_bar.setRange(0, 0)
        self.preset_bar.setValue(0)
        self.btn_cancel_preset.setVisible(True)
        self.btn_cancel_preset.setEnabled(True)
        self.btn_install_preset.setEnabled(False)
        self.btn_install_preset.setText("正在安装")
        self.btn_install_preset.setObjectName("Ghost")
        self.btn_install_preset.style().unpolish(self.btn_install_preset)
        self.btn_install_preset.style().polish(self.btn_install_preset)
        self.btn_use_preset.setEnabled(False)
        self.btn_save.setEnabled(False)
        self.preset_pill.set_kind("info", "准备下载")
        self.preset_note.setText(f"正在准备安装 {preset.name}…")
        self._pull_worker = _PullWorker(
            preset.tag, base, expected_gb=preset.size_max_gb, parent=self)
        self._pull_worker.progress.connect(self._on_pull_progress)
        self._pull_worker.done.connect(self._on_pull_done)
        self._pull_worker.start()

    def _cancel_preset(self) -> None:
        if self._pull_worker and self._pull_worker.isRunning():
            self._pull_worker.cancel()
            self.btn_cancel_preset.setEnabled(False)
            self.preset_pill.set_kind("warn", "正在取消")
            self.preset_note.setText("正在取消下载；已经下载的文件会保留，下次可续传。")

    def _on_pull_progress(self, text: str, pct: float, done: float, total: float) -> None:
        if pct >= 0:
            self.preset_bar.setRange(0, 100)
            self.preset_bar.setValue(int(max(0, min(100, pct))))
            self.preset_pill.set_kind("info", f"{text} {pct:.0f}%")
        else:
            self.preset_bar.setRange(0, 0)
            self.preset_pill.set_kind("info", text)
        if total > 0:
            self.preset_note.setText(
                f"{text} · {done:.0f} / {total:.0f} MB（约 {pct:.0f}%）" if pct >= 0
                else f"{text} · {done:.0f} MB")
        else:
            self.preset_note.setText(text)

    def _on_pull_done(self, ok: bool, msg: str) -> None:
        self.preset_bar.setVisible(False)
        self.btn_cancel_preset.setVisible(False)
        self.btn_save.setEnabled(True)
        self.preset_note.setText(
            "仅 Ollama 本机大模型按需下载；人脸模型与运行工具已随包内置。"
            "本机模型安装完成后才会切换，低配电脑建议优先使用云端 API。")
        if ok:
            preset = self._selected_preset()
            if preset:
                idx = self.cmb_provider.findData("local")
                if idx >= 0:
                    self.cmb_provider.setCurrentIndex(idx)
                self.local_model.clear()
                self.local_model.addItem(preset.tag)
                self.local_model.setCurrentText(preset.tag)
                self._save()
            self.mw.status_message(msg)
            QMessageBox.information(self, "安装完成", msg)
        else:
            self.preset_pill.set_kind("warn", "安装未完成")
            self.status_hint.setText(msg)
            QMessageBox.warning(self, "安装未完成", msg)
        self._refresh_local_preset()

    def _use_preset(self) -> None:
        preset = self._selected_preset()
        if not preset:
            return
        names = ollama_client.list_models(base=self.local_base.text().strip())
        if not ai_presets.installed(preset.tag, names):
            QMessageBox.warning(self, "还没有安装", f"请先安装 {preset.name}。")
            return
        assessment = ai_presets.assess(
            preset, profile=hardware.detect(), free_gb=ai_presets.free_disk_gb(),
            is_installed=True)
        if assessment.level == "warn" and not assessment.usable:
            QMessageBox.warning(self, "当前电脑不适合", assessment.detail)
            return
        if assessment.level == "warn":
            if QMessageBox.question(
                    self, "确认使用本机模型",
                    f"{assessment.detail}\n\n仍要切换到这个本机模型吗？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        idx = self.cmb_provider.findData("local")
        if idx >= 0:
            self.cmb_provider.setCurrentIndex(idx)
        self.local_model.clear()
        self.local_model.addItem(preset.tag)
        self.local_model.setCurrentText(preset.tag)
        self._save()
        self.mw.status_message(f"已切换本机模型：{preset.name}")

    def _list_local(self) -> None:
        names = ollama_client.list_models(base=self.local_base.text().strip())
        current = self.local_model.currentText().strip()
        self.local_model.clear()
        if names:
            self.local_model.addItems(names)
            idx = self.local_model.findText(current)
            if idx >= 0:
                self.local_model.setCurrentIndex(idx)
            self.status_pill.set_kind("ok", f"发现 {len(names)} 个本机模型")
        else:
            if current:
                self.local_model.addItem(current)
            self.status_pill.set_kind("warn", "没有连上本机服务")
        self._refresh_local_preset()

    def _key_for_test(self) -> str:
        typed = self.cloud_key.text().strip()
        if typed:
            return typed
        stored = str(settings.get("ai_api_key", "") or "")
        try:
            return secret_store.unprotect(stored) if stored else ""
        except secret_store.SecretError:
            return ""

    def _confirm_cloud_endpoint(self, base: str) -> bool:
        """发送 API Key 前的格式校验 + 首次使用主机确认（P2-7）。

        随程序声明的服务商地址直接通过；自定义地址只在第一次询问一次，
        确认后写入 ``ai_cloud_host_approved``，后台请求层据此放行。
        """
        problem = ollama_client.endpoint_problem(base)
        if problem:
            QMessageBox.warning(self, "云端地址不可用", problem)
            return False
        host = ollama_client.cloud_host(base)
        if ollama_client.host_trusted(host):
            return True
        text = (f"即将把 API Key 发送到：\n\n{host}\n\n"
                "只有在你确认这是自己的服务或可信服务商时才继续；"
                "确认后会记住这个主机，之后不再询问。")
        if QMessageBox.question(
                self, "确认云端地址", text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return False
        settings.set("ai_cloud_host_approved", host)
        return True

    def _run_test(self, provider: str, base: str, model: str, key: str) -> None:
        if self._worker and self._worker.isRunning():
            return
        self._tested_provider = provider
        self.btn_test_local.setEnabled(False)
        self.btn_test_cloud.setEnabled(False)
        self.status_pill.set_kind("warn", "正在测试连接…")
        self._worker = _ConnectWorker(provider, base, model, key, self)
        self._worker.done.connect(self._on_test)
        self._worker.start()

    def _on_test(self, ok: bool, msg: str) -> None:
        self.btn_test_local.setEnabled(True)
        self.btn_test_cloud.setEnabled(True)
        self.status_pill.set_kind("ok" if ok else "warn", "连接成功" if ok else "连接失败")
        self.status_pill.setToolTip(msg)
        self.status_hint.setText(msg)
        # 地址+密钥验证通过后，自动把可选模型列出来（不弹窗、不阻塞）
        if ok and getattr(self, "_tested_provider", "") == "cloud":
            self._list_cloud(silent=True)
        QMessageBox.information(self, "连接测试", msg)

    def _test_local(self) -> None:
        model = self.local_model.currentText().strip()
        self._run_test("local", self.local_base.text().strip(), model, "")

    def _test_cloud(self) -> None:
        base = self.cloud_base.text().strip()
        if not self._confirm_cloud_endpoint(base):
            return
        model = self._cloud_model_value()
        self._run_test("cloud", base, model, self._key_for_test())

    # ---- 云端可选模型（验证通过后自动列出） ----
    def _auto_list_cloud(self) -> None:
        """开窗后静默取一次模型列表（未配置云端时什么都不做）。"""
        if self.cmb_provider.currentData() == "cloud" and self._key_for_test():
            self._list_cloud(silent=True)

    def _list_cloud(self, silent: bool = False) -> None:
        """用当前填写的地址+密钥拉取模型列表；silent=True 时失败不弹窗。"""
        if self._models_worker and self._models_worker.isRunning():
            return
        base = self.cloud_base.text().strip()
        key = self._key_for_test()
        if not base or not key:
            if not silent:
                self.cloud_model_hint.setText(
                    "先填好 API 地址和 API Key，再点「获取模型列表」。")
            return
        if silent:
            # 静默刷新不弹窗：没确认过的主机（或地址格式不对）直接跳过，
            # 等用户主动点“测试连接/获取模型列表”时再询问（P2-7）。
            if ollama_client.trust_error(base):
                return
        elif not self._confirm_cloud_endpoint(base):
            self.cloud_model_hint.setText("云端地址未确认，已停止获取模型列表。")
            return
        preset = self.cmb_preset.currentData() or ("", "")
        preferred = self._preferred_model(preset[1] if isinstance(preset, tuple) else "")
        self.btn_list_cloud.setEnabled(False)
        self.btn_list_cloud.setText("获取中…")
        self.cloud_model_hint.setText("正在读取该接口的可用模型…")
        self._cloud_silent = silent
        w = _ModelsWorker(base, key, preferred)          # 不挂到对话框上：关窗时不能被杀线程
        _LIVE_WORKERS.add(w)
        w.finished.connect(lambda w=w: _LIVE_WORKERS.discard(w))
        self._models_worker = w
        w.done.connect(self._on_cloud_models_ready)      # 绑定方法：对话框销毁后自动断连
        w.start()

    def _on_cloud_models_ready(self, ok: bool, names: list, msg: str) -> None:
        self._apply_cloud_models(ok, names, msg, getattr(self, "_cloud_silent", False))

    @staticmethod
    def _preferred_model(preset_model: str) -> str:
        """服务商默认模型：优先用当前预设，其次用已保存值。"""
        return str(preset_model or settings.get("ai_cloud_model", "") or "").strip()

    def _cloud_model_value(self) -> str:
        """当前选择的真实模型名（下拉项的数据，或手动输入的文本）。"""
        idx = self.cloud_model.currentIndex()
        text = self.cloud_model.currentText().strip()
        data = self.cloud_model.currentData()
        if idx >= 0 and data and text == self.cloud_model.itemText(idx):
            # 从下拉里选中：取真实模型名，去掉「★推荐」这类装饰
            return str(data).strip()
        return text or str(data or "")

    def _apply_cloud_models(self, ok: bool, names: list[str], msg: str,
                            silent: bool = False) -> None:
        self.btn_list_cloud.setEnabled(True)
        self.btn_list_cloud.setText("获取模型列表")
        self._models_worker = None
        if not ok or not names:
            self.cloud_model_hint.setText(
                str(msg) + "；仍可手动输入模型名")
            if not silent and msg:
                QMessageBox.warning(self, "获取模型列表", msg)
            return
        current = self._cloud_model_value()
        recommended = names[:6]
        self.cloud_model.blockSignals(True)
        self.cloud_model.clear()
        for name in names:
            self.cloud_model.addItem(
                f"{name}　★推荐" if name in recommended else name, name)
        keep = current or (recommended[0] if recommended else "")
        idx = self.cloud_model.findData(keep)
        if idx >= 0:
            self.cloud_model.setCurrentIndex(idx)
        else:
            self.cloud_model.setCurrentIndex(-1)
            if keep:
                self.cloud_model.setEditText(keep)
        # 编辑框里只放"真模型名"，不显示 ★推荐 这类装饰，避免保存到配置里
        chosen = self.cloud_model.currentData() if idx >= 0 else keep
        self.cloud_model.setEditText(str(chosen or ""))
        self.cloud_model.blockSignals(False)
        hint = f"{msg}，推荐：{'、'.join(recommended[:3])}；可下拉选择或手动输入"
        self.cloud_model_hint.setText(hint)
        if not silent:
            self.status_pill.set_kind("ok", f"可选模型 {len(names)} 个")
            self.status_pill.setToolTip(hint)
            self.status_hint.setText(hint)

    def _save(self) -> None:
        provider = self.cmb_provider.currentData()
        local_model = self.local_model.currentText().strip()
        cloud_model = self._cloud_model_value()
        typed_key = self.cloud_key.text().strip()
        if provider == "cloud" and not self._key_for_test():
            QMessageBox.warning(self, "缺少密钥", "云端模式需要填写并保存 API Key。")
            return
        cloud_base = self.cloud_base.text().strip()
        if cloud_base and provider in ("cloud", "auto"):
            if not self._confirm_cloud_endpoint(cloud_base):
                return
        rec = hardware.recommendation(bool(self._key_for_test()))
        if provider == "auto" and rec.needs_cloud_key:
            QMessageBox.warning(
                self, "先保存，稍后配置云端",
                "这台电脑更适合云端，但还没有 API Key。配置会先保存；"
                "自动模式暂时使用本机模型，填好 Key 后会自动切到云端。")
        settings.set("ai_provider", provider)
        settings.set("ai_provider_explicit", True)
        settings.set("ai_base_url", self.local_base.text().strip())
        settings.set("ai_model", local_model)
        settings.set("ai_cloud_base_url", cloud_base)
        settings.set("ai_cloud_model", cloud_model)
        if typed_key:
            try:
                settings.set("ai_api_key", secret_store.protect(typed_key))
            except secret_store.SecretError as exc:
                QMessageBox.warning(self, "密钥未保存", str(exc))
                return
            self.cloud_key.clear()
        ok, msg = ollama_client.available()
        self.status_pill.set_kind("ok" if ok else "warn", "已保存" if ok else "已保存 · 待连接")
        self.status_pill.setToolTip(msg)
        self.status_hint.setText(msg)
        mode = {"auto": "自动选择", "cloud": "云端 API", "local": "本机模型"}.get(
            str(provider), str(provider))
        self.mw.status_message(f"模型配置已保存：{mode} · {msg}")
        self.mw.page_ai.refresh()
        self._load()

    def _open_model_settings(self) -> None:
        self.mw.navigate("settings")
        self.accept()

    def reject(self) -> None:
        if self._pull_worker and self._pull_worker.isRunning():
            try:
                self._pull_worker.done.disconnect(self._on_pull_done)
            except Exception:
                pass
            self._pull_worker.cancel()
        super().reject()
