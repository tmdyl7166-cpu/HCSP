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
    QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from ..ai import llama_cpp_client
from ..core import ai_presets, hardware, image_ai, model_download, model_install, models
from ..core.settings import settings
from ..core.tools import tool_installer, tool_model_bridge, tool_paths
from ..core.tools.tool_manifest import get as get_tool
from ..core.tools.tool_registry import registry as tool_registry
from .common import Pill, label
from .model_download_dialog import start_local_model_download
from ..core.error_log import note_swallowed


class _ToolWorker(QThread):
    """可选增强工具的下载/校验/探活（真实调用 tool_installer，不阻塞界面）。"""

    done = Signal(bool, str)

    def __init__(self, tool_id: str, parent=None):
        super().__init__(parent)
        self.tool_id = tool_id

    def run(self) -> None:
        try:
            spec = get_tool(self.tool_id)
            if spec is None:
                self.done.emit(False, f"未注册的工具：{self.tool_id}")
                return
            state, msg = tool_installer.ensure(spec)
            self.done.emit(tool_registry().usable(self.tool_id), f"{state}：{msg}")
        except Exception as exc:  # noqa: BLE001 - 线程内异常转成界面提示
            self.done.emit(False, f"工具处理失败：{type(exc).__name__}: {exc}")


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
            # v6.3.2.1：完整安装（运行时 → 主模型 → mmproj → 本地服务 → 文字/视觉探针）
            ok, msg = llama_cpp_client.ensure_installed(
                progress=lambda text, pct, done, total:
                    self.progress.emit(text, pct, done, total),
                cancel=self._cancel.is_set)
            self.done.emit(bool(ok), str(msg))
        except Exception as exc:
            self.done.emit(False, f"安装失败：{exc}")


class _StatusWorker(QThread):
    """后台线程检测基础分析 AI 真实状态（不阻塞模型中心界面）。"""

    done = Signal(dict)

    def __init__(self, probe: bool = True, parent=None):
        super().__init__(parent)
        self.probe = bool(probe)

    def run(self) -> None:
        try:
            status = llama_cpp_client.get_status(probe_inference=self.probe)
            self.done.emit(dict(status))
        except Exception as exc:
            self.done.emit({
                "runtime_installed": False,
                "runtime_version": "",
                "model_file_exists": False,
                "model_integrity": False,
                "mmproj_exists": False,
                "mmproj_integrity": False,
                "server_running": False,
                "text_inference_ready": False,
                "vision_inference_ready": False,
                "last_error": f"状态检测失败：{exc}",
                "probed": False,
            })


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
        self._tool_worker: _ToolWorker | None = None
        self._status_worker: _StatusWorker | None = None
        self._status: dict = {}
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
        self.btn_refresh_analysis = QPushButton("刷新 AI 状态")
        self.btn_refresh_analysis.setObjectName("Ghost")
        self.btn_refresh_analysis.clicked.connect(self._refresh_status)
        actions.addWidget(self.btn_install_preset)
        actions.addWidget(self.btn_use_preset)
        actions.addWidget(self.btn_refresh_analysis)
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
        btn_check = QPushButton("检查随包模型")
        btn_check.setObjectName("Primary")
        btn_check.clicked.connect(self._check_bundled_models)
        row.addWidget(btn_check)
        btn_refresh = QPushButton("刷新状态")
        btn_refresh.setObjectName("Ghost")
        btn_refresh.clicked.connect(self._load)
        row.addWidget(btn_refresh)
        row.addStretch(1)
        lay.addLayout(row)
        self.image_hint = label(
            "人脸模型随安装包内置。点击「检查随包模型」可探测缺失项，"
            "缺失时可一键补齐下载；仅限非商业研究的模型会显示许可限制。",
            "Muted2", wrap=True)
        lay.addWidget(self.image_hint)
        tools_box = QGroupBox("可选增强工具（按需下载，不随安装包内置）")
        tv = QVBoxLayout(tools_box)
        tv.setSpacing(6)
        self.tool_rows: dict[str, dict] = {}
        for tool_id in ("bisenet", "mediapipe", "modnet", "codeformer", "realesrgan", "nafnet"):
            spec = get_tool(tool_id)
            if spec is None:
                continue
            row = QHBoxLayout()
            row.setSpacing(8)
            name = label(spec.name_zh, "Muted")
            name.setToolTip(f"{spec.purpose}\n授权：{spec.license_id or '未登记'}")
            row.addWidget(name)
            detail = label("", "Muted2", wrap=True)
            row.addWidget(detail, 1)
            chk = None
            if spec.unlock_setting:
                chk = QCheckBox("允许下载")
                chk.setToolTip(f"{spec.license_id}：{spec.license_note}")
                chk.stateChanged.connect(
                    lambda _st, t=tool_id: self._toggle_unlock(t))
                row.addWidget(chk)
            pill = Pill("检测中", "muted")
            row.addWidget(pill)
            btn = QPushButton("下载并校验")
            btn.setObjectName("Ghost")
            btn.clicked.connect(lambda _=False, t=tool_id: self._run_tool(t))
            row.addWidget(btn)
            self.tool_rows[tool_id] = {"detail": detail, "pill": pill,
                                       "btn": btn, "chk": chk}
            tv.addLayout(row)
        lay.addWidget(tools_box)
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------
    # 可选增强工具：状态来自工具注册表，下载/校验走 tool_installer（真实下载+探活）
    # ------------------------------------------------------------------
    def _toggle_unlock(self, tool_id: str) -> None:
        spec = get_tool(tool_id)
        if spec is None or not spec.unlock_setting:
            return
        chk = self.tool_rows.get(tool_id, {}).get("chk")
        enabled = bool(chk.isChecked()) if chk is not None else False
        settings.set(spec.unlock_setting, enabled)
        self._refresh_tools()

    def _refresh_tools(self) -> None:
        for tool_id, row in getattr(self, "tool_rows", {}).items():
            spec = get_tool(tool_id)
            if spec is None:
                continue
            reg = tool_registry()
            state = reg.state(tool_id)
            usable = reg.usable(tool_id)
            row["pill"].set_kind("ok" if usable else "warn", state)
            row["detail"].setText(self._tool_detail(spec, state, usable))
            if row["chk"] is not None:
                row["chk"].setChecked(bool(settings.get(spec.unlock_setting, False)))
                row["chk"].setEnabled(state != "READY")
            row["btn"].setEnabled(not usable)
            row["btn"].setText("重新校验" if usable else "下载并校验")

    @staticmethod
    def _tool_detail(spec, state: str, usable: bool) -> str:
        if spec.bundled:
            return f"随包内置：{spec.files[0].rel if spec.files else ''}"
        if state == "BLOCKED_LICENSE":
            return f"授权受限（{spec.license_id}）：勾选“允许下载”后才补齐"
        if usable:
            bridge = tool_model_bridge.active_for(spec.tool_id) if spec.model_key else {}
            extra = "，已接入修复模型族" if bridge.get("registered") else ""
            if spec.tool_id == "modnet":
                extra = "，已接入背景替换的人像分割链（MODNet → SAM 2 → GrabCut）"
            if spec.tool_id == "mediapipe":
                extra = "，478 点关键点已接入主检测链"
            if spec.tool_id == "realesrgan":
                extra = "，已接入输出超分链（Real-ESRGAN → Lanczos 回退）"
            if spec.tool_id == "nafnet":
                extra = ("，已接入修复前整图降噪（默认 0.5 混合，避免抹平纹理与身份特征）")
            return f"已就绪{extra}：{spec.purpose}"
        if state in ("DOWNLOADING", "VERIFYING", "INSTALLING", "PROBING", "QUEUED"):
            return f"{state}：{spec.purpose}"
        size = sum(f.size for f in spec.files if f.size) / 1048576.0
        return f"未安装（约 {size:.0f} MB）：{spec.purpose}"

    def _run_tool(self, tool_id: str) -> None:
        if getattr(self, "_tool_worker", None) is not None:
            return
        row = self.tool_rows.get(tool_id)
        if row is not None:
            row["btn"].setEnabled(False)
            row["pill"].set_kind("info", "处理中…")
        w = _ToolWorker(tool_id, self)

        def on_done(ok: bool, msg: str) -> None:
            self._tool_worker = None
            self._refresh_tools()
            self._load_images()
            if ok:
                QMessageBox.information(self, "工具已就绪", msg)
            else:
                QMessageBox.warning(self, "工具未就绪", msg)

        w.done.connect(on_done)
        self._tool_worker = w
        w.start()

    # ------------------------------------------------------------------
    # 随包模型检查与一键补齐
    # ------------------------------------------------------------------
    def _check_bundled_models(self) -> None:
        """探测随包人脸模型缺失情况；缺失时弹出对话框提供一键补齐。"""
        missing = models.missing_required()
        if not missing:
            self.image_hint.setText(
                "随包人脸模型齐全（人脸定位、人脸特征、换脸推理），换脸功能可用。")
            QMessageBox.information(self, "随包模型检查",
                                    "随包人脸模型齐全：人脸定位、人脸特征、换脸推理均已安装。")
            self._load_images()
            return
        dlg = _MissingModelDialog(missing, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._load_images()
            self.image_hint.setText(
                "已尝试补齐随包模型，若下载成功则换脸功能可用；"
                "如仍显示缺失，请检查网络后重试。")

    # ------------------------------------------------------------------
    # 基础分析 AI 状态：全部来自 llama_cpp_client 公开状态接口（后台线程检测）
    # ------------------------------------------------------------------
    @staticmethod
    def _ai_installed(status: dict | None) -> bool:
        s = status or {}
        return bool(s.get("runtime_installed") and s.get("model_integrity")
                    and s.get("mmproj_integrity"))

    def _refresh_status(self, *_args) -> None:
        """后台线程刷新真实状态，避免打开模型中心时界面卡死。"""
        if self._status_worker is not None and self._status_worker.isRunning():
            return
        self.status_pill.set_kind("info", "检测中…")
        self.status_hint.setText("正在检测 llama.cpp 运行时、主模型、视觉投影与本地推理服务…")
        worker = _StatusWorker(probe=True, parent=self)
        worker.done.connect(self._on_status)
        self._status_worker = worker
        worker.start()

    def _on_status(self, status: dict) -> None:
        self._status = dict(status or {})
        self._status_worker = None
        self._apply_status(self._status)
        self._refresh_local_preset()

    def _apply_status(self, status: dict) -> None:
        s = status or {}
        rt_ok = bool(s.get("runtime_installed"))
        model_exists = bool(s.get("model_file_exists"))
        model_ok = bool(s.get("model_integrity"))
        mm_exists = bool(s.get("mmproj_exists"))
        mm_ok = bool(s.get("mmproj_integrity"))
        srv = bool(s.get("server_running"))
        text_ok = bool(s.get("text_inference_ready"))
        vision_ok = bool(s.get("vision_inference_ready"))
        probed = bool(s.get("probed"))
        if not rt_ok:
            kind, title = "err", "缺少运行时"
            hint = str(s.get("runtime_error") or "未安装 llama.cpp CPU 运行时")
            hint += "；点击「安装并使用」自动下载并校验"
        elif not model_exists:
            kind, title = "err", "未下载"
            hint = "主模型文件不存在，点击「安装并使用」自动下载并校验"
        elif not model_ok:
            kind, title = "err", "主模型校验失败"
            hint = str(s.get("model_error") or "主模型文件损坏或不完整")
        elif not mm_exists:
            kind, title = "err", "缺少视觉投影"
            hint = ("缺少 mmproj 视觉投影模型，无法做图片分析；"
                    "点击「安装并使用」补齐")
        elif not mm_ok:
            kind, title = "err", "视觉投影校验失败"
            hint = str(s.get("mmproj_error") or "mmproj 文件损坏或不完整")
        elif not srv:
            kind, title = "warn", "服务未启动"
            hint = "组件已安装，但本地推理服务未运行；点击「测试连接」启动并验证"
        elif not text_ok:
            kind = "warn"
            title = "文字推理不可用" if probed else "文字推理未验证"
            hint = "点击「测试连接」用真实推理验证；若仍失败请查看下方原因"
        elif not vision_ok:
            kind = "warn"
            title = "视觉推理不可用" if probed else "视觉推理未验证"
            hint = "视觉推理尚未成功，暂不显示为就绪；点击「测试连接」验证"
        else:
            kind, title = "ok", "已就绪"
            hint = "llama.cpp 运行时、主模型、视觉投影与本地推理（文字+图片）均已验证"
        last_error = str(s.get("last_error") or "").strip()
        if last_error:
            hint = f"{hint}\n原因：{last_error}"
        self.status_pill.set_kind(kind, title)
        self.status_pill.setToolTip(hint)
        self.status_hint.setText(hint)

    def _load(self) -> None:
        # 硬件画像
        p = hardware.detect()
        self.hw_title.setText(p.summary)
        self.hw_pill.set_kind("ok" if p.tier == "high" else "warn", p.tier_label)
        rec = hardware.recommendation(bool(image_ai.is_api_activated("YL3API")))
        self.hw_detail.setText(rec.detail)
        stored_model = str(settings.get("ai_analysis_model", "qwen3-vl-2b") or "qwen3-vl-2b")
        self.local_model.clear()
        self.local_model.addItem(stored_model)
        self.local_model.setCurrentText(stored_model)
        self._refresh_local_preset()
        self._refresh_image_ai_rows()
        self._load_images()
        self._refresh_tools()
        # 真实状态放到后台线程检测（不阻塞界面）
        self._refresh_status()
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
            row["pill"].set_kind("warn" if info["installed"] else "muted",
                                 "权重已下载 / 不可推理" if info["installed"] else "未下载")
            row["btn"].setText("权重已下载" if info["installed"] else "一键下载")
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
        # 安装判定以真实状态为准：运行时 + 主模型 + mmproj 全部完整才算安装
        is_installed = self._ai_installed(self._status)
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
        is_installed = self._ai_installed(self._status)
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
        # 安装结束后重新检测真实状态并刷新 AI 页，避免状态停留在旧值
        self._load()
        try:
            self.mw.page_ai.refresh()
        except Exception as exc:
            note_swallowed('app/ui/model_center.py:_on_pull_done', exc)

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
                                    "\n".join(lines + [
                                        "当前状态：权重文件存在；发布方可信哈希与本地推理后端尚未提供，不能用于生成。"]))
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
        self._refresh_status()

    def _open_model_settings(self) -> None:
        self.mw.navigate("settings")
        self.accept()

    def reject(self) -> None:
        if self._pull_worker and self._pull_worker.isRunning():
            try:
                self._pull_worker.done.disconnect(self._on_pull_done)
            except Exception as exc:
                note_swallowed('app/ui/model_center.py:reject', exc)
            self._pull_worker.cancel()
        worker = self._status_worker
        if worker is not None and worker.isRunning():
            try:
                worker.done.disconnect(self._on_status)
            except Exception:
                pass
            worker.wait(2000)
        super().reject()


class _MissingModelDialog(QDialog):
    """随包模型缺失提示对话框：列出缺失模型并提供一键补齐下载。"""

    def __init__(self, missing: list[models.ModelItem], parent=None):
        super().__init__(parent)
        self.setWindowTitle("随包模型缺失")
        self.setMinimumSize(560, 400)
        self.missing = missing
        self._worker = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)

        lay.addWidget(label(
            f"检测到 {len(self.missing)} 个随包模型缺失或不完整，"
            "人脸换脸功能将不可用。", "PageSub", wrap=True))

        list_box = QGroupBox("缺失的随包模型")
        lv = QVBoxLayout(list_box)
        lv.setSpacing(6)
        for item in self.missing:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(label(item.name, "Muted"))
            row.addWidget(label(item.desc, "Muted2"), 1)
            row.addWidget(Pill(f"{item.expect / 1048576:.0f} MB", "muted"))
            lv.addLayout(row)
        lay.addWidget(list_box)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)

        self.hint = label("", "Muted2", wrap=True)
        lay.addWidget(self.hint)

        btns = QHBoxLayout()
        self.btn_repair = QPushButton("一键补齐")
        self.btn_repair.setObjectName("Primary")
        self.btn_repair.clicked.connect(self._start_repair)
        self.btn_close = QPushButton("稍后再说")
        self.btn_close.setObjectName("Ghost")
        self.btn_close.clicked.connect(self.reject)
        btns.addWidget(self.btn_repair)
        btns.addStretch(1)
        btns.addWidget(self.btn_close)
        lay.addLayout(btns)

    def _start_repair(self) -> None:
        self.btn_repair.setEnabled(False)
        self.btn_close.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.hint.setText("正在准备下载缺失模型…")

        self._worker = _ModelDownloadWorker(self.missing, parent=self)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_progress(self, label_text: str, pct: float, done: float, total: float) -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(int(max(0, min(100, pct))))
        self.hint.setText(f"{label_text} · {done:.0f} / {total:.0f} MB")

    def _on_done(self, ok: bool, msg: str) -> None:
        self.progress.setVisible(False)
        self.btn_repair.setEnabled(True)
        self.btn_close.setEnabled(True)
        if ok:
            self.hint.setText("补齐完成")
            QMessageBox.information(self, "补齐完成", msg)
            self.accept()
        else:
            self.hint.setText(msg)
            QMessageBox.warning(self, "补齐未完成", msg)


class _ModelDownloadWorker(QThread):
    """后台下载缺失的随包人脸模型，完成后生成 emap 映射矩阵。"""

    progress = Signal(str, float, float, float)
    done = Signal(bool, str)

    def __init__(self, items: list[models.ModelItem], parent=None):
        super().__init__(parent)
        self.items = items
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            for item in self.items:
                if models.is_installed(item):
                    continue
                ok = model_install.download(
                    item.url, item.path, item.expect, item.name,
                    progress=lambda text, pct, d, t, name=item.name:
                        self.progress.emit(name, pct, d, t),
                    cancel=self._cancel.is_set)
                if self._cancel.is_set():
                    self.done.emit(False, "已取消下载")
                    return
                if not ok:
                    self.done.emit(False, f"{item.name} 下载失败，请检查网络后重试")
                    return
            model_install.extract_emap(verbose=True)
            self.done.emit(True, f"已补齐 {len(self.items)} 个随包模型，换脸功能现已就绪。")
        except Exception as exc:
            self.done.emit(False, f"补齐失败：{exc}")
