"""内嵌启动门禁面板：校验谷歌动态验证码（TOTP）或固定激活码。

本面板是主程序启动窗口内的一个页面，不再作为独立 QDialog 弹窗。
- 固定激活码通过后由主流程写入本机激活记录，下次启动免输入；
- TOTP 动态码仅本次会话有效，不落盘。
面板不展示当前动态码、不提供一键粘贴，用户须自行从验证器获取后手动输入。
"""
from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.login_auth import (
    TOTP_DIGITS,
    totp_seconds_left,
    verify_activation_code,
    verify_totp,
)
from ..core.paths import APP_NAME, APP_VERSION


class GatePanel(QWidget):
    """启动门禁面板；嵌入主窗口中央，校验通过后由宿主解锁业务界面。"""

    # 校验通过：(原始输入, 方式 "fixed" | "totp")
    accepted = Signal(str, str)
    # 用户取消 / 关闭未授权门禁
    rejected = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._timer: QTimer | None = None
        self._build()
        self._start_tick()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 24, 30, 24)
        layout.setSpacing(14)

        heading = QLabel("登录验证")
        heading.setObjectName("AuthHeading")
        layout.addWidget(heading)

        sub = QLabel(
            "请从谷歌 Authenticator（或兼容验证器）获取 6 位动态验证码，"
            "或输入内置固定激活码，验证通过后即可进入主界面。"
        )
        sub.setObjectName("AuthSub")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        card = QFrame()
        card.setObjectName("AuthCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 16, 20, 16)
        card_layout.setSpacing(10)

        self.code_edit = QLineEdit()
        self.code_edit.setObjectName("AuthCode")
        self.code_edit.setPlaceholderText(f"输入 {TOTP_DIGITS} 位动态码或固定激活码")
        self.code_edit.setMaxLength(64)
        self.code_edit.setMinimumHeight(44)
        self.code_edit.setClearButtonEnabled(True)
        card_layout.addWidget(self.code_edit)

        row = QHBoxLayout()
        row.addStretch(1)
        self.countdown_label = QLabel("剩余 30s")
        self.countdown_label.setObjectName("AuthMuted")
        row.addWidget(self.countdown_label)
        card_layout.addLayout(row)

        self.hint = QLabel(
            "固定激活码不区分大小写，空格与连字符可省略；动态码与固定码二选一。"
        )
        self.hint.setObjectName("AuthMuted")
        self.hint.setWordWrap(True)
        card_layout.addWidget(self.hint)
        layout.addWidget(card)

        self.status = QLabel("")
        self.status.setObjectName("AuthStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.ok_btn = QPushButton("确认登录")
        self.ok_btn.setObjectName("Primary")
        self.cancel_btn = QPushButton("退出")
        self.cancel_btn.setObjectName("Ghost")
        self.ok_btn.clicked.connect(self._on_confirm)
        self.cancel_btn.clicked.connect(self.rejected)
        buttons.addWidget(self.ok_btn)
        buttons.addWidget(self.cancel_btn)
        layout.addLayout(buttons)

        self.code_edit.returnPressed.connect(self._on_confirm)
        self.code_edit.textChanged.connect(lambda _text: self._set_status(""))

        version = QLabel(f"{APP_NAME} · v{APP_VERSION}")
        version.setObjectName("AuthMuted")
        layout.addWidget(version)

    def _start_tick(self) -> None:
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)
        self._tick()

    def _stop_tick(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def _tick(self) -> None:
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
        if verify_activation_code(code):
            self._set_status("✓ 固定激活码验证通过，进入主界面。", "ok")
            self.accepted.emit(code, "fixed")
        elif verify_totp(code):
            self._set_status("✓ 动态码验证通过，进入主界面。", "ok")
            self.accepted.emit(code, "totp")
        else:
            self._set_status("✗ 验证码无效或已过期，请重新输入。", "err")

    def focus_input(self) -> None:
        self.code_edit.setFocus()
