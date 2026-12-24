"""启动授权窗口：导入管理端签发的 Ed25519 许可证。

本窗口不做本地激活码 / TOTP 校验，也不在客户端签发或升级许可证；
所有放行判断都来自 :mod:`app.core.license` 信任包（固定公钥验签 + 设备绑定）。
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

from ..core import branding, help_doc
from ..core.license import get_manager
from ..core.paths import APP_NAME, APP_VERSION, resource_path

_PROMPTED = False


def _format_info(info: Optional[dict]) -> str:
    if not info:
        return ""
    match = "本机" if info.get("machine_match") else "非本机"
    return (
        f"产品：{info.get('product_id', '—')}　类型：{info.get('license_type', '—')}\n"
        f"许可证号：{info.get('license_id', '—')}　信任锚：{info.get('key_id', '—')}\n"
        f"设备绑定：{match}　签发时间：{info.get('issued_at', '—')}"
    )


class ActivationDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode = ""
        self._info: Optional[dict] = None
        self.setWindowTitle(f"授权激活 · {APP_NAME}")
        self.setMinimumSize(820, 520)
        self.resize(860, 560)
        self._build()
        icon = resource_path("icon.png")
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))

    def _build(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        brand = QFrame()
        brand.setObjectName("AuthBrand")
        brand.setFixedWidth(330)
        left = QVBoxLayout(brand)
        left.setContentsMargins(28, 28, 28, 24)
        left.setSpacing(10)

        logo_path = resource_path("icon.png")
        logo = QLabel()
        logo.setAlignment(Qt.AlignmentFlag.AlignLeft)
        if logo_path.exists():
            pix = QPixmap(str(logo_path)).scaled(
                112, 112, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
            logo.setPixmap(pix)
        left.addWidget(logo)

        title = QLabel(APP_NAME)
        title.setObjectName("AuthTitle")
        title.setWordWrap(True)
        left.addWidget(title)

        version = QLabel(f"v{APP_VERSION} · Windows 离线授权版")
        version.setObjectName("AuthMuted")
        left.addWidget(version)

        left.addSpacing(18)
        dev = QLabel("开发人员：<b>夜灵</b>")
        dev.setObjectName("AuthDev")
        left.addWidget(dev)

        biz = QLabel("业务包含")
        biz.setObjectName("AuthSection")
        left.addWidget(biz)
        for item in branding.SERVICES:
            line = QLabel(f"·  {item}")
            line.setObjectName("AuthService")
            line.setWordWrap(True)
            left.addWidget(line)

        left.addStretch(1)
        tg = QLabel(
            f'联系方式 TG：<a href="{branding.TELEGRAM_URL}">{branding.TELEGRAM_LABEL}</a>')
        tg.setObjectName("AuthLink")
        tg.setTextFormat(Qt.TextFormat.RichText)
        tg.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        tg.setOpenExternalLinks(True)
        tg.setWordWrap(True)
        left.addWidget(tg)
        root.addWidget(brand)

        body = QWidget()
        body.setObjectName("AuthBody")
        right = QVBoxLayout(body)
        right.setContentsMargins(36, 30, 36, 26)
        right.setSpacing(12)

        heading = QLabel("许可证验证")
        heading.setObjectName("AuthHeading")
        right.addWidget(heading)
        sub = QLabel("导入管理端签发的 license.json 许可证文件进行验签与设备绑定校验，通过后即可进入主界面。")
        sub.setObjectName("AuthSub")
        sub.setWordWrap(True)
        right.addWidget(sub)

        card = QFrame()
        card.setObjectName("AuthCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(22, 18, 22, 18)
        card_layout.setSpacing(8)
        card_layout.addWidget(QLabel("许可证导入"))
        self.license_path_edit = QLineEdit()
        self.license_path_edit.setObjectName("AuthCode")
        self.license_path_edit.setPlaceholderText("选择 license.json 文件")
        self.license_path_edit.setMaxLength(200)
        self.license_path_edit.setClearButtonEnabled(True)
        self.license_path_edit.setMinimumHeight(48)
        browse_btn = QPushButton("浏览")
        browse_btn.setObjectName("GhostButton")
        browse_btn.setMinimumHeight(40)
        browse_btn.setFixedWidth(80)
        browse_btn.clicked.connect(self._browse_license)
        license_row = QHBoxLayout()
        license_row.setSpacing(8)
        license_row.addWidget(self.license_path_edit, 1)
        license_row.addWidget(browse_btn)
        card_layout.addLayout(license_row)
        hint = QLabel("选择管理端签发的 license.json 文件；验签失败或设备不匹配将被拒绝。")
        hint.setObjectName("AuthMuted")
        card_layout.addWidget(hint)
        self.import_btn = QPushButton("验证并导入")
        self.import_btn.setObjectName("PrimaryButton")
        self.import_btn.setMinimumHeight(42)
        self.import_btn.clicked.connect(self._import_license)
        card_layout.addWidget(self.import_btn)
        right.addWidget(card)

        self.info_label = QLabel("")
        self.info_label.setObjectName("AuthMuted")
        self.info_label.setWordWrap(True)
        self.info_label.setMinimumHeight(48)
        right.addWidget(self.info_label)

        self.status = QLabel("")
        self.status.setObjectName("AuthStatus")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(40)
        right.addWidget(self.status)
        right.addStretch(1)

        bottom = QHBoxLayout()
        self.help_btn = QPushButton("功能说明书")
        self.help_btn.setObjectName("GhostButton")
        self.help_btn.setToolTip("打开本机离线 HTML 功能说明书")
        self.help_btn.clicked.connect(self._open_manual)
        bottom.addWidget(self.help_btn)
        bottom.addStretch(1)
        quit_btn = QPushButton("退出")
        quit_btn.setObjectName("GhostButton")
        quit_btn.clicked.connect(self.reject)
        bottom.addWidget(quit_btn)
        right.addLayout(bottom)

        root.addWidget(body, 1)

    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _browse_license(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择许可证文件", "", "License Files (*.json);;All Files (*)")
        if file_path:
            self.license_path_edit.setText(file_path)

    def _import_license(self) -> None:
        """校验并导入所选许可证；通过后由新包原子落盘到正式路径。"""
        license_file = self.license_path_edit.text().strip()
        if not license_file:
            self._set_status("请先选择 license.json 文件。", "err")
            return
        path = Path(license_file)
        if not path.exists():
            self._set_status("选择的文件不存在。", "err")
            return
        ok, msg, info = get_manager().import_file(path)
        if not ok:
            self._info = None
            self.info_label.setText("")
            self._set_status(f"✗ {msg}", "err")
            return
        self._info = info
        self.mode = "permanent"
        self.info_label.setText(_format_info(info))
        self._set_status("✓ 许可证验证成功，进入主界面。", "ok")
        self.accept()

    def _open_manual(self) -> None:
        if help_doc.open_manual():
            self._set_status("已在浏览器打开《夜灵 AI Face Studio 功能说明书》。", "ok")
        else:
            self._set_status("功能说明书未找到，请检查安装包资源是否完整。", "err")


def ensure_licensed(parent: QWidget | None = None) -> bool:
    """启动门禁：已持有有效许可证直接进入；否则只弹一次授权窗口。"""
    global _PROMPTED
    ok, _reason, _info = get_manager().status()
    if ok:
        return True
    if _PROMPTED:
        return False
    _PROMPTED = True
    dlg = ActivationDialog(parent)
    return dlg.exec() == QDialog.DialogCode.Accepted
