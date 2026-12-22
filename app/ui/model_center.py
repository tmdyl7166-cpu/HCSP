"""模型中心（v6.0.0）。

三个页签：
1. 基础分析 AI：llama.cpp + Qwen3-VL-2B（首次启动自动安装，可手动重装/测试）；
2. 作图 AI：YL1/YL2/YL3/YL4 API（填写密钥并激活；v6.2.3 起新增 YL4API=Alibaba MaaS）+ 本地 YL 模型 1/2/3（配置提示 + 一键下载）；
3. 图像模型：随包人脸模型（换脸/修复）状态。

产品边界：
- 除基础分析 AI 模型（Qwen3-VL-2B）与本地生成型大模型外，运行工具和人脸模型全部随包内置；
- API 密钥只保存 DPAPI 加密串（界面永不回显完整密钥）；
- 连接测试在后台线程执行，失败信息中文化，不弹 traceback。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea, QTabWidget,
    QVBoxLayout, QWidget,
)

from ..ai import llama_cpp_client
from ..core import ai_presets, hardware, image_ai, model_download, models
from ..core.settings import settings
from .common import Pill, label
from .model_download_dialog import start_analysis_install, start_local_model_download
from ..core.error_log import note_swallowed


class _TestWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, base: str, model: str, parent=None):
        super().__init__(parent)
        self.base, self.model = base, model

    def run(self) -> None:
        try:
            ok, msg = llama_cpp_client.test_local(self.base, self.model)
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
            ok, msg = llama_cpp_client.pull_model(
                self.model, self.base,
                progress=lambda text, pct, done, total:
                    self.progress.emit(text, pct, done, total),
                cancel=self._cancel.is_set,
                expected_gb=self.expected_gb)
            self.done.emit(bool(ok), str(msg))
        except Exception as exc:
            self.done.emit(False, f"安装失败：{exc}")


class ModelCenterDialog(QDialog):
    def __init__(self, mw, parent=None):
        super().__init__(parent)
        self.mw = mw
        self.setWindowTitle("模型中心")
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
            "基础分析 AI 使用 llama.cpp 在本机推理（Qwen3-VL-2B）；"
            "作图 AI 可选择 API 接口类型（需密钥）或本地部署类型（需下载模型）。",
            "PageSub", wrap=True))
        self.status_hint = label("", "Muted2", wrap=True)
        lay.addWidget(self.status_hint)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._analysis_tab(), "基础分析 AI（llama.cpp）")
        self.tabs.addTab(self._image_ai_tab(), "作图 AI")
        self.tabs.addTab(self._image_tab(), "图像模型（换脸/修复）")
        lay.addWidget(self.tabs, 1)
        bottom = QHBoxLayout()
        self.btn_open_settings = QPushButton("打开设置页")
        self.btn_open_settings.setObjectName("Ghost")
        self.btn_open_settings.clicked.connect(self._open_model_settings)
        self.btn_close = QPushButton("关闭")
        self.btn_close.setObjectName("Ghost")
        self.btn_close.clicked.connect(self.reject)
        bottom.addWidget(self.btn_open_settings)
        bottom.addStretch(1)
        bottom.addWidget(self.btn_close)
        lay.addLayout(bottom)
        self._load()

    # ------------------------------------------------------------------
    def _analysis_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        hw_box = QGroupBox("这台电脑的硬件画像")
        hv = QVBoxLayout(hw_box)
        top = QHBoxLayout()
        self.hw_title = label("正在识别这台电脑…", "Muted")
        self.hw_pill = Pill("检测中", "muted")
        top.addWidget(self.hw_title, 1)
        top.addWidget(self.hw_pill)
        hv.addLayout(top)
        self.hw_detail = label("", "Muted2", wrap=True)
        hv.addWidget(self.hw_detail)
        lay.addWidget(hw_box)

        box = QGroupBox("基础分析 AI（llama.cpp + Qwen3-VL-2B）")
        lf = QFormLayout(box)
        self.cmb_local_preset = QComboBox()
        for item in ai_presets.PRESETS:
            self.cmb_local_preset.addItem(
                f"{item.name} · {item.tier} · 约 {item.size_text}", item.key)
        self.cmb_local_preset.currentIndexChanged.connect(self._refresh_local_preset)
        self.preset_pill = Pill("待检测", "muted")
        row = QHBoxLayout()
        row.addWidget(self.cmb_local_preset, 1)
        row.addWidget(self.preset_pill)
        lf.addRow("基础分析模型", row)
        self.preset_detail = label("", "Muted2", wrap=True)
        lf.addRow(self.preset_detail)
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
        lf.addRow(bar_row)
        actions = QHBoxLayout()
        self.btn_install_preset = QPushButton("安装并使用")
        self.btn_install_preset.setObjectName("Primary")
        self.btn_install_preset.clicked.connect(self._install_preset)
        self.btn_use_preset = QPushButton("测试连接")
        self.btn_use_preset.setObjectName("Ghost")
        self.btn_use_preset.clicked.connect(self._test_local)
        actions.addWidget(self.btn_install_preset)
        actions.addWidget(self.btn_use_preset)
        actions.addStretch(1)
        lf.addRow(actions)
        self.preset_note = label(
            "基础分析 AI 由 llama.cpp 本机推理；首次启动会自动下载安装，"
            "模型不上传素材到云端。", "Muted2", wrap=True)
        lf.addRow(self.preset_note)
        self.local_base = QLineEdit(str(settings.get("ai_base_url", llama_cpp_client.DEFAULT_URL)))
        self.local_model = QComboBox()
        self.local_model.setEditable(True)
        self.local_model.setMinimumWidth(240)
        self.local_base.setVisible(False)
        self.local_model.setVisible(False)
        lf.addRow(self.local_base)
        lf.addRow(self.local_model)
        lay.addWidget(box)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(w)
        return scroll

    def _image_ai_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)
        lay.addWidget(label(
            "作图 AI 选择列表：API 接口类型（YL1/YL2/YL3/YL4）与本地部署类型（本地 YL 模型 1/2/3）",
            "Muted", wrap=True))

        api_box = QGroupBox("API 接口类型（云端，需 API 密钥）")
        av = QVBoxLayout(api_box)
        av.setSpacing(6)
        self.api_rows: dict[str, dict] = {}
        self.api_key_edit = QLineEdit()
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText(
            "粘贴 API 密钥，再点该密钥所属接口类型的「激活」；激活后加密保存，界面不回显")
        self.cloud_key = self.api_key_edit  # 兼容旧引用
        for item in image_ai.api_types():
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(label(f"{item.label}（{item.provider} 接口）", "Muted"))
            status = label("未设置", "Muted2", wrap=True)
            row.addWidget(status, 1)
            pill = Pill("未激活", "warn")
            row.addWidget(pill)
            btn = QPushButton("激活")
            btn.setObjectName("Ghost")
            btn.clicked.connect(lambda _=False, k=item.key: self._activate_api(k))
            row.addWidget(btn)
            btn_cfg = QPushButton("接口设置")
            btn_cfg.setObjectName("Ghost")
            btn_cfg.setToolTip("修改 Base URL / 模型 / 网络代理，或恢复官方默认")
            btn_cfg.clicked.connect(lambda _=False, k=item.key: self._edit_endpoint(k))
            row.addWidget(btn_cfg)
            av.addLayout(row)
            self.api_rows[item.key] = {"status": status, "pill": pill, "btn": btn,
                                       "btn_cfg": btn_cfg}
        av.addWidget(self.api_key_edit)
        # v6.2.3：明确「密钥必须与所点『激活』的接口类型匹配」——Alibaba MaaS 密钥此前填进
        # vidu/gemini/GPT 任一类型都会 401/403（表现为“密钥填进去以后无法激活”）。
        av.addWidget(label(
            "密钥必须与所点「激活」的接口类型匹配："
            "YL1API=vidu · YL2API=gemini · YL3API=GPT · YL4API=Alibaba MaaS（maas-api.antdigital.com）；"
            "不确定时可先在「接口设置」里核对 Base URL / 模型。",
            "Muted2", wrap=True))
        lay.addWidget(api_box)

        local_box = QGroupBox("本地部署类型（本地运行，需下载大模型）")
        lv = QVBoxLayout(local_box)
        lv.setSpacing(6)
        self.local_rows: dict[str, dict] = {}
        for item in model_download.LOCAL_MODELS:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(label(f"{item.label}（{item.components_text}）", "Muted"))
            status = label(item.min_config_text, "Muted2", wrap=True)
            row.addWidget(status, 1)
            pill = Pill("未安装", "warn")
            row.addWidget(pill)
            btn = QPushButton("一键下载")
            btn.setObjectName("Ghost")
            btn.clicked.connect(lambda _=False, k=item.key: self._download_local(k))
            row.addWidget(btn)
            lv.addLayout(row)
            self.local_rows[item.key] = {"status": status, "pill": pill, "btn": btn}
        lay.addWidget(local_box)
        lay.addStretch(1)
        return w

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
        btn_refresh = QPushButton("刷新状态")
        btn_refresh.setObjectName("Ghost")
        btn_refresh.clicked.connect(self._load)
        row.addWidget(btn_refresh)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(label(
            "人脸模型随安装包内置，缺失时请重新运行安装程序修复；"
            "仅限非商业研究的模型会显示许可限制。", "Muted2", wrap=True))
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------
    
    def _get_model_status(self) -> dict:
        """获取基础分析 AI 的详细状态字典。
        
        返回的字典包含以下键:
        - "model_file": 文件是否存在
        - "integrity": SHA256 + GGUF 头完整性
        - "llama_cpp": llama-cpp-python 是否可用
        - "loading": 模型是否正在加载/缓存
        - "text_inference": 文本推理是否可用
        - "vision_inference": 视觉推理是否可用
        """
        from ..ai import llama_cpp_client
        from ..core import ai_presets
        
        result = {
            "model_file": QWEN3_VL_2B_PATH.exists(),
            "integrity": False,
            "llama_cpp": _LLAMA_CPP_AVAILABLE,
            "loading": False,
            "text_inference": False,
            "vision_inference": False,
        }
        
        # 检查文件完整性
        if result["model_file"]:
            ok, _ = llama_cpp_client._verify_downloaded_file(
                QWEN3_VL_2B_PATH, QWEN3_VL_2B_EXPECTED_SIZE, QWEN3_VL_2B_SHA256)
            result["integrity"] = ok
        
        # 检查 llama-cpp 可用性
        result["llama_cpp"] = _LLAMA_CPP_AVAILABLE
        
        # 检查文本推理能力
        if _LLAMA_CPP_AVAILABLE and QWEN3_VL_2B_PATH.exists() and result["integrity"]:
            try:
                # 快速测试 - 不缓存实例
                import llama_cpp
                llm = llama_cpp.Llama(
                    str(QWEN3_VL_2B_PATH), n_ctx=32, n_threads=_llm_threads(), verbose=False)
                res = llm("test", max_tokens=1, temperature=0.0, echo=False)
                result["text_inference"] = True
                # 释放实例
                del llm
            except Exception:
                pass
        
        # 视觉推理目前不可用（mmproj 未实现）
        # 直到官方 Python binding 支持真正的图片输入
        result["vision_inference"] = False
        
        return result

def _load(self) -> None:
        # 硬件画像
        p = hardware.detect()
        self.hw_title.setText(p.summary)
        self.hw_pill.set_kind("ok" if p.tier == "high" else "warn", p.tier_label)
        rec = hardware.recommendation(bool(image_ai.is_api_activated("YL3API")))
        self.hw_detail.setText(rec.detail)
        # 基础分析 AI 详细状态
        status = self._get_model_status()
        
        # 根据状态确示 Pill kind 和 text
        if not status["llama_cpp"]:
            pill_kind = "err"
            pill_text = "缺少运行时"
            hint = "请安装 llama-cpp-python" if not status["model_file"] else "模型文件完整但运行时缺失"
        elif not status["model_file"]:
            pill_kind = "err"
            pill_text = "未下载"
            hint = "模型文件不存在，将在首次启动时自动下载"
        elif not status["integrity"]:
            pill_kind = "err"
            pill_text = "校验失败"
            hint = "模型文件损坏或不完整"
        elif not status["text_inference"]:
            pill_kind = "warn"
            pill_text = "文字分析不可用"
            hint = "模型文件完整但推理测试失败（可能内存不足或格式不支持）"
        else:
            pill_kind = "ok"
            pill_text = "已就绪"
            hint = "llama.cpp 本地推理就绪"
        
        self.status_pill.set_kind(pill_kind, pill_text)
        self.status_pill.setToolTip(hint)
        self.status_hint.setText(hint)
        stored_model = str(settings.get("ai_analysis_model", "qwen3-vl-2b") or "qwen3-vl-2b")
        self.local_model.clear()
        self.local_model.addItem(stored_model)
        self.local_model.setCurrentText(stored_model)
        self._refresh_local_preset()
        self._refresh_image_ai_rows()
        self._load_images()

    def _refresh_image_ai_rows(self) -> None:
        for key, info in image_ai.api_status().items():
            row = self.api_rows.get(key)
            if not row:
                continue
            row["status"].setText(f"{info['masked']} · {info['base_url']}")
            row["pill"].set_kind("ok" if info["activated"] else "warn",
                                 "已激活" if info["activated"] else "未激活")
            row["btn"].setText("重新激活" if info["activated"] else "激活")
            row["status"].setToolTip(
                f"验证接口 GET {{Base URL}}{info.get('probe_path', '')}"
                f"（鉴权 {info.get('auth', '')}）")
        for key, info in image_ai.local_status().items():
            row = self.local_rows.get(key)
            if not row:
                continue
            row["status"].setText(str(info.get("detail") or info.get("components") or ""))
            row["pill"].set_kind("ok" if info["installed"] else "warn",
                                 "已安装" if info["installed"] else "未安装")
            row["btn"].setText("已安装" if info["installed"] else "一键下载")
            row["btn"].setEnabled(not info["installed"])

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

    def _selected_preset(self) -> ai_presets.LocalModelPreset | None:
        key = self.cmb_local_preset.currentData()
        return ai_presets.get(str(key or ""))

    def _refresh_local_preset(self, *_args) -> None:
        preset = self._selected_preset()
        if not preset:
            return
        names = llama_cpp_client.list_models(base=self.local_base.text().strip())
        is_installed = ai_presets.installed(preset.tag, names)
        assessment = ai_presets.assess(
            preset, profile=hardware.detect(), free_gb=ai_presets.free_disk_gb(),
            is_installed=is_installed)
        lines = [
            f"模型名：{preset.tag} · {preset.size_text} · {preset.context} 上下文 · "
            f"{preset.capabilities}",
            assessment.detail,
        ]
        if preset.note:
            lines.append(preset.note)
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
        self.btn_install_preset.setToolTip(assessment.detail)
        self.btn_use_preset.setEnabled(is_installed)
        self.btn_use_preset.setToolTip(
            "测试基础分析 AI 是否可用" if is_installed else "先安装基础分析 AI")

    def _install_preset(self) -> None:
        if self._pull_worker and self._pull_worker.isRunning():
            return
        preset = self._selected_preset()
        if not preset:
            return
        names = llama_cpp_client.list_models(base=self.local_base.text().strip())
        is_installed = ai_presets.installed(preset.tag, names)
        if is_installed:
            self._test_local()
            return
        assessment = ai_presets.assess(
            preset, profile=hardware.detect(), free_gb=ai_presets.free_disk_gb(),
            is_installed=is_installed)
        if not assessment.installable:
            QMessageBox.warning(self, "暂时不能安装", assessment.detail)
            return
        if QMessageBox.question(
                self, "安装基础分析 AI",
                f"将安装 {preset.name}（{preset.tag}），约 {preset.size_text}，"
                f"需要至少 {preset.required_free_gb:.1f} GB 可用空间。是否继续？",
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
        self.preset_pill.set_kind("info", "准备下载")
        self.preset_note.setText(f"正在准备安装 {preset.name}…")
        base = self.local_base.text().strip()
        self._pull_worker = _PullWorker(preset.tag, base,
                                        expected_gb=preset.size_max_gb, parent=self)
        self._pull_worker.progress.connect(self._on_pull_progress)
        self._pull_worker.done.connect(self._on_pull_done)
        self._pull_worker.start()

    def _cancel_preset(self) -> None:
        if self._pull_worker and self._pull_worker.isRunning():
            self._pull_worker.cancel()
            self.btn_cancel_preset.setEnabled(False)
            self.preset_pill.set_kind("warn", "正在取消")
            self.preset_note.setText("正在取消下载；已下载的部分会保留，可续传。")

    def _on_pull_progress(self, text: str, pct: float, done: float, total: float) -> None:
        if pct >= 0:
            self.preset_bar.setRange(0, 100)
            self.preset_bar.setValue(int(max(0, min(100, pct))))
            self.preset_pill.set_kind("info", f"{text} {pct:.0f}%")
        else:
            self.preset_bar.setRange(0, 0)
            self.preset_pill.set_kind("info", text)
        if total > 0:
            self.preset_note.setText(f"{text} · {done:.0f} / {total:.0f} MB（约 {pct:.0f}%）")
        else:
            self.preset_note.setText(text)

    def _on_pull_done(self, ok: bool, msg: str) -> None:
        self.preset_bar.setVisible(False)
        self.btn_cancel_preset.setVisible(False)
        self.preset_note.setText(
            "基础分析 AI 由 llama.cpp 本机推理；首次启动会自动下载安装。")
        if ok:
            self.mw.status_message(msg)
            QMessageBox.information(self, "安装完成", msg)
        else:
            self.preset_pill.set_kind("warn", "安装未完成")
            self.status_hint.setText(msg)
            QMessageBox.warning(self, "安装未完成", msg)
        self._refresh_local_preset()
        self._load()

    # ---- 作图 AI：API 密钥激活 / 本地模型下载 / 基础分析 AI 测试 ----
    def _activate_api(self, key: str) -> None:
        """v6.0.1：后台线程用真实密钥验证；通过才写入并激活。"""
        from .api_activation import run_api_activation
        secret = self.api_key_edit.text().strip()
        if not secret:
            QMessageBox.information(self, "缺少 API 密钥",
                                    "请先在下方输入框粘贴 API 密钥，再点「激活」。")
            return
        res = run_api_activation(self, self.mw, key, secret,
                                 base_url=image_ai.api_base_url(key),
                                 model=image_ai.api_model(key))
        if res.get("saved"):
            self.api_key_edit.clear()
        self._refresh_image_ai_rows()
        try:
            self.mw.page_ai.refresh()
        except Exception as exc:
            note_swallowed('app/ui/model_center.py:488 ModelCenterDialog._activate_api', exc)

    def _edit_endpoint(self, key: str) -> None:
        from .api_activation import open_endpoint_dialog
        if open_endpoint_dialog(self, key):
            self._refresh_image_ai_rows()
            try:
                self.mw.page_ai.refresh()
            except Exception as exc:
                note_swallowed('app/ui/model_center.py:497 ModelCenterDialog._edit_endpoint', exc)

    def _download_local(self, key: str) -> None:
        check = model_download.hardware_check(key)
        lines = [check.get("detail", "")] + ["⚠ " + w for w in (check.get("warnings") or [])]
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
        start_local_model_download(self, self.mw, key)
        self._refresh_image_ai_rows()
        try:
            self.mw.page_ai.refresh()
        except Exception as exc:
            note_swallowed('app/ui/model_center.py:517 ModelCenterDialog._download_local', exc)

    def _test_local(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self.btn_use_preset.setEnabled(False)
        self.status_pill.set_kind("warn", "正在测试…")
        self._worker = _TestWorker(self.local_base.text().strip(),
                                   self.local_model.currentText().strip(), self)
        self._worker.done.connect(self._on_test)
        self._worker.start()

    def _on_test(self, ok: bool, msg: str) -> None:
        self.btn_use_preset.setEnabled(True)
        self.status_pill.set_kind("ok" if ok else "warn", "连接成功" if ok else "连接失败")
        self.status_pill.setToolTip(msg)
        self.status_hint.setText(msg)
        QMessageBox.information(self, "基础分析 AI 测试", msg)

    def _open_model_settings(self) -> None:
        self.mw.navigate("settings")
        self.accept()

    def reject(self) -> None:
        if self._pull_worker and self._pull_worker.isRunning():
            try:
                self._pull_worker.done.disconnect(self._on_pull_done)
            except Exception as exc:
                note_swallowed('app/ui/model_center.py:545 ModelCenterDialog.reject', exc)
            self._pull_worker.cancel()
        super().reject()
