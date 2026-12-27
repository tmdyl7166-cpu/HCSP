"""启动授权窗口：本地 TOTP 动态验证码 或 固定激活码白名单验证。

本窗口不再涉及 Ed25519 许可证。所有放行判断都来自
:mod:`app.core.login_auth`（本地 TOTP + 固定激活码白名单 + 本地激活记录）。

可作为独立 QDialog 使用，也可被工具脚本导入。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QWidget,
)

from ..core import help_doc
from ..core import login_auth
from ..core.paths import APP_NAME, APP_SUBTITLE, APP_VERSION, resource_path

_PROMPTED = False


def _format_status(text: str) -> str:
    return text


class ActivationDialog(QDialog):
    """本地授权对话框：TOTP 动态码 或 固定激活码，二选一验证。"""

    def __init__(self, parent: QWidget | None = None, fixed_only: bool = False) -> None:
        super().__init__(parent)
        self._info: Optional[dict] = None
        self._fixed_only = bool(fixed_only)
        self.setWindowTitle(f"本地授权 · {APP_NAME}")
        self.setMinimumSize(620, 420)
        self.resize(700, 500)
        self._build()
        icon = resource_path("icon.png")
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        if self._fixed_only:
            self.hint.setText("本次为重装激活：仅支持固定激活码，动态验证码不可用。")

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(30, 24, 30, 24)
        root.setSpacing(16)

        # 品牌区：图标 + 产品名 + 副标题 + 版本号（离线本地信息，不含外部联系方式）。
        brand_row = QHBoxLayout()
        logo = QLabel()
        logo.setFixedSize(44, 44)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_pm = resource_path("icon_256.png")
        if logo_pm.exists():
            logo.setPixmap(QPixmap(str(logo_pm)).scaled(
                40, 40, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        brand_col = QVBoxLayout()
        brand_col.setSpacing(2)
        name = QLabel(APP_NAME)
        name.setObjectName("AuthHeading")
        sub_name = QLabel(APP_SUBTITLE)
        sub_name.setObjectName("AuthMuted")
        brand_col.addWidget(name)
        brand_col.addWidget(sub_name)
        brand_row.addWidget(logo)
        brand_row.addLayout(brand_col)
        brand_row.addStretch(1)
        root.addLayout(brand_row)

        heading = QLabel("本地授权验证")
        heading.setObjectName("AuthHeading")
        root.addWidget(heading)

        sub = QLabel(
            "请输入谷歌动态验证码（TOTP，6 位数字）或固定激活码，"
            "验证通过后即可进入主界面。"
        )
        sub.setObjectName("AuthSub")
        sub.setWordWrap(True)
        root.addWidget(sub)

        card = QFrame()
        card.setObjectName("AuthCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(22, 18, 22, 18)
        card_layout.setSpacing(10)

        card_layout.addWidget(QLabel("验证码"))
        self.code_edit = QLineEdit()
        self.code_edit.setObjectName("AuthCode")
        self.code_edit.setPlaceholderText("输入 6 位动态码或固定激活码")
        self.code_edit.setMaxLength(64)
        self.code_edit.setMinimumHeight(44)
        self.code_edit.setClearButtonEnabled(True)
        card_layout.addWidget(self.code_edit)

        self.countdown_label = QLabel("剩余 30s")
        self.countdown_label.setObjectName("AuthMuted")
        card_layout.addWidget(self.countdown_label)

        self.hint = QLabel(
            "固定激活码不区分大小写，空格与连字符可省略；"
            "动态码与固定码二选一。"
        )
        self.hint.setObjectName("AuthMuted")
        self.hint.setWordWrap(True)
        card_layout.addWidget(self.hint)
        root.addWidget(card)

        self.status = QLabel("")
        self.status.setObjectName("AuthStatus")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(40)
        root.addWidget(self.status)

        # 功能入口（离线本地功能概览，不联网拉取推广内容）。
        feature = QLabel("图片 AI 合成 · 视频处理 · AR 实时合成 · 虚拟摄像头")
        feature.setObjectName("AuthMuted")
        feature.setWordWrap(True)
        root.addWidget(feature)

        buttons = QHBoxLayout()
        self.manual_btn = QPushButton("查看完整功能介绍")
        self.manual_btn.setObjectName("GhostButton")
        self.manual_btn.setMinimumHeight(42)
        self.manual_btn.clicked.connect(self._open_manual)
        buttons.addWidget(self.manual_btn)
        buttons.addStretch(1)
        self.ok_btn = QPushButton("确认验证")
        self.ok_btn.setObjectName("PrimaryButton")
        self.ok_btn.setMinimumHeight(42)
        self.ok_btn.clicked.connect(self._on_confirm)
        buttons.addWidget(self.ok_btn)

        quit_btn = QPushButton("退出")
        quit_btn.setObjectName("GhostButton")
        quit_btn.clicked.connect(self.reject)
        buttons.addWidget(quit_btn)
        root.addLayout(buttons)

        self.code_edit.returnPressed.connect(self._on_confirm)
        self.code_edit.textChanged.connect(lambda _text: self._set_status(""))

        version = QLabel(f"{APP_NAME} · v{APP_VERSION}")
        version.setObjectName("AuthMuted")
        root.addWidget(version)

        # TOTP 倒计时
        from PySide6.QtCore import QTimer
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)
        self._tick()

    def _tick(self) -> None:
        from ..core.login_auth import totp_seconds_left
        self.countdown_label.setText(f"剩余 {max(0, totp_seconds_left())}s")

    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _on_confirm(self) -> None:
        code = self.code_edit.text().strip()
        if not code:
            self._set_status("请输入验证码。", "err")
            return
        from ..core import install_lifecycle
        from ..core.login_auth import (
            verify_activation_code, verify_totp, normalize_activation_code,
            persist_activation, has_persisted_activation,
        )
        if verify_activation_code(code):
            normalized = normalize_activation_code(code)
            ok = persist_activation(normalized)
            if ok and has_persisted_activation():
                # 固定激活成功：清除“重装需固定激活”的生命周期限制。
                install_lifecycle.clear_reinstall_requirement()
                self._info = {"code": normalized, "method": "fixed"}
                self._set_status("✓ 固定激活码验证通过，进入主界面。", "ok")
                self.accept()
            else:
                self._set_status("✗ 激活记录保存失败，请重试。", "err")
        elif verify_totp(code):
            if self._fixed_only:
                self._set_status("重装后必须使用固定激活码，动态码不能用于本次激活。", "err")
                return
            # 动态码仅本次会话有效，不落盘激活记录。
            self._info = {"method": "totp"}
            self._set_status("✓ 动态码验证通过，进入主界面。", "ok")
            self.accept()
        else:
            self._set_status("✗ 验证码无效或已过期，请重新输入。", "err")

    def result_info(self) -> Optional[dict]:
        """返回本次放行方式（fixed / totp）；未放行时为 None。"""
        return self._info

    def _open_manual(self) -> None:
        if help_doc.open_manual():
            self._set_status("已在浏览器打开《夜灵 AI Face Studio 功能说明书》。", "ok")
        else:
            self._set_status("功能说明书未找到，请检查安装包资源是否完整。", "err")


def ensure_licensed(parent: QWidget | None = None) -> bool:
    """启动门禁：已持有有效本地激活记录直接进入；否则弹出本地授权窗口。"""
    global _PROMPTED
    from ..core.login_auth import has_persisted_activation
    if has_persisted_activation():
        return True
    if _PROMPTED:
        return False
    _PROMPTED = True
    dlg = ActivationDialog(parent)
    return dlg.exec() == QDialog.DialogCode.Accepted
