"""主程序启动授权窗口：永久激活码或 TOTP 临时进入。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QProgressBar,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ..core import branding, help_doc, licensing
from ..core.paths import APP_NAME, APP_VERSION, resource_path


# 失败次数与锁定时间由 licensing 统一维护（跨进程持久化），这里只做界面提示。
_ACTIVATION_PROMPTED = False


def format_lock(left: int) -> str:
    """把剩余锁定秒数写成人话（不足 1 分钟按 1 分钟显示）。"""
    return f"{max(1, (int(left) + 59) // 60)} 分钟"


class ActivationDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode = ""
        self.setWindowTitle(f"授权激活 · {APP_NAME}")
        self.setMinimumSize(820, 560)
        self.resize(860, 590)
        self._build()
        self._apply_lock()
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
        sub = QLabel("导入已签发的 license.json 许可证文件进行验证，验证通过后即可进入主界面。")
        sub.setObjectName("AuthSub")
        sub.setWordWrap(True)
        right.addWidget(sub)

        card = QFrame()
        card.setObjectName("AuthCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(22, 18, 22, 18)
        card_layout.setSpacing(8)
        code_title = QLabel("许可证导入")
        code_title.setObjectName("AuthSection")
        card_layout.addWidget(code_title)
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
        hint = QLabel("选择管理端签发的 license.json 文件进行验证")
        hint.setObjectName("AuthMuted")
        card_layout.addWidget(hint)
        self.import_btn = QPushButton("验证并导入")
        self.import_btn.setObjectName("PrimaryButton")
        self.import_btn.setMinimumHeight(42)
        self.import_btn.clicked.connect(self._import_license)
        card_layout.addWidget(self.import_btn)
        right.addWidget(card)

        temp_title = QLabel("没有激活码？用 Google 验证码临时进入")
        temp_title.setObjectName("AuthSection")
        right.addWidget(temp_title)
        temp_row = QHBoxLayout()
        temp_row.setSpacing(8)
        self.totp_edit = QLineEdit()
        self.totp_edit.setObjectName("AuthTotp")
        self.totp_edit.setPlaceholderText("6 位动态验证码")
        self.totp_edit.setMaxLength(6)
        self.totp_edit.setMinimumHeight(38)
        self.totp_edit.returnPressed.connect(self._temporary)
        temp_row.addWidget(self.totp_edit, 1)
        self.paste_totp_btn = QPushButton("粘贴")
        self.paste_totp_btn.setObjectName("GhostButton")
        self.paste_totp_btn.setMinimumHeight(38)
        self.paste_totp_btn.setFixedWidth(64)
        self.paste_totp_btn.clicked.connect(lambda: self._paste_into(self.totp_edit, False))
        temp_row.addWidget(self.paste_totp_btn)
        self.temp_btn = QPushButton("临时进入")
        self.temp_btn.setMinimumHeight(38)
        self.temp_btn.clicked.connect(self._temporary)
        temp_row.addWidget(self.temp_btn)
        right.addLayout(temp_row)
        temp_hint = QLabel("临时进入不会写入授权文件，下次启动仍需验证码；永久激活后启动不再弹出此页。")
        temp_hint.setObjectName("AuthMuted")
        temp_hint.setWordWrap(True)
        right.addWidget(temp_hint)

        cd_row = QHBoxLayout()
        cd_row.setSpacing(8)
        self.totp_bar = QProgressBar()
        self.totp_bar.setRange(0, 30)
        self.totp_bar.setValue(30)
        self.totp_bar.setTextVisible(False)
        self.totp_bar.setFixedHeight(4)
        cd_row.addWidget(self.totp_bar, 1)
        self.totp_countdown = QLabel("")
        self.totp_countdown.setObjectName("AuthMuted")
        cd_row.addWidget(self.totp_countdown)
        right.addLayout(cd_row)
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

    def _format_activation_code(self, text: str) -> None:
        """自动按 4 位十六进制分节插入连字符（XXXX-XXXX-XXXX-XXXX-XXXX）。"""
        raw = "".join(ch for ch in text.upper() if ch.isalnum())[:20]
        grouped = "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))
        if grouped != text:
            self.code_edit.blockSignals(True)
            self.code_edit.setText(grouped)
            self.code_edit.setCursorPosition(len(grouped))
            self.code_edit.blockSignals(False)

    def _paste_into(self, target: QLineEdit, format_code: bool) -> None:
        text = (QApplication.clipboard().text() or "").strip()
        if not text:
            return
        if format_code:
            self._format_activation_code(text)
        else:
            digits = "".join(ch for ch in text if ch.isdigit())[:6]
            target.setText(digits)
        target.setFocus()

    def _tick_totp(self) -> None:
        """实时显示当前 30 秒窗口剩余时间与进度条；不展示动态码本身。"""
        left = licensing.totp_seconds_left()
        self.totp_countdown.setText(f"剩余 {left} 秒")
        if hasattr(self, "totp_bar"):
            self.totp_bar.setValue(max(0, min(30, int(left))))
        self.totp_countdown.setStyleSheet("color:#F87171;" if left <= 5 else "")

    def _set_status(self, text: str, kind: str = "info") -> None:
        """更新底部状态行，并用颜色区分成功/失败/提示。"""
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        # 动态属性变化后必须重新抛光，否则新样式不生效
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _fail(self, message: str) -> None:
        """记录一次失败（跨进程累计）；达到上限后锁定 5 分钟并禁用输入。"""
        locked, note = licensing.record_failure()
        self._apply_lock()
        if locked:
            self._set_status(note, "err")
            return
        self._set_status(f"{message}；{note}。", "err")

    def _apply_lock(self) -> None:
        """按当前锁定状态启用/禁用按钮；锁定时显示剩余时间。"""
        left = licensing.locked_seconds()
        blocked = left > 0
        for widget in (self.activate_btn, self.temp_btn, self.code_edit, self.totp_edit):
            widget.setEnabled(not blocked)
        if blocked:
            self._set_status(f"验证失败次数过多，请等待 {format_lock(left)} 后再试。", "err")

    def _browse_license(self) -> None:
        """浏览选择 license.json 文件。"""
        from PySide6.QtWidgets import QFileDialog
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择许可证文件", "", "License Files (*.json);;All Files (*)")
        if file_path:
            self.license_path_edit.setText(file_path)

    def _import_license(self) -> None:
        """验证并导入许可证文件。"""
        license_file = self.license_path_edit.text().strip()
        if not license_file:
            self._set_status("请先选择 license.json 文件。", "err")
            return
        import os
        if not os.path.exists(license_file):
            self._set_status("选择的文件不存在。", "err")
            return
        try:
            import json
            from ..core.paths import SETTINGS_DIR
            # 读取许可证文件内容
            with open(license_file, 'r', encoding='utf-8') as f:
                raw = f.read().strip()
            try:
                payload = json.loads(raw.strip() if isinstance(raw, str) else raw)
            except Exception:
                self._set_status("许可证文件格式无效。", "err")
                return
            
            # 使用 license_status_at 进行验证（检查 license.json 优先）
            ok, msg = licensing.license_status_at(None)
            if ok:
                self.mode = "permanent"
                self._set_status("✓ 许可证验证成功，进入主界面。", "ok")
                self.accept()
            else:
                # 尝试直接验证 payload 中的 Ed25519 签名
                sig = payload.get("sig", "")
                sig_algo = payload.get("sig_algo", "")
                if sig_algo == SIG_ALGO_ED25519 and sig:
                    # 尝试 Ed25519 验证
                    import base64
                    try:
                        from cryptography.hazmat.primitives.asymmetric import ed25519 as _ed25519
                        material = "|".join(str(payload.get(k, "")) for k in
                                            ("v", "product", "machine", "code_id", "activated_at"))
                        # 尝试 hex 解码签名
                        try:
                            signature_bytes = bytes.fromhex(str(sig))
                        except ValueError:
                            try:
                                signature_bytes = base64.b64decode(str(sig))
                            except Exception:
                                signature_bytes = None
                        
                        if signature_bytes and len(signature_bytes) == 64:
                            # 从 payload 中获取公钥或使用默认公钥
                            pubkey = payload.get("ed25519_pubkey", b"")
                            if pubkey:
                                pubkey = bytes.fromhex(str(pubkey))
                            else:
                                # 使用全局配置的公钥（此处简化，实际应从配置加载）
                                from ..core import auth_config  # noqa: F401 保持配置来源统一
                                # 暂时使用占位公钥，实际部署时必须配置真实公钥
                                pubkey = b""
                            
                            if pubkey and len(pubkey) == 32:
                                try:
                                    _ed25519_key = _ed25519.Ed25519PublicKey.from_public_bytes(pubkey)
                                    _ed25519_key.verify(signature_bytes, material.encode("utf-8"))
                                    self.mode = "permanent"
                                    self._set_status("✓ Ed25519 签名验证成功，进入主界面。", "ok")
                                    self.accept()
                                    return
                                except Exception:
                                    pass
                    except ImportError:
                        pass  # cryptography not available
                
                self._set_status("许可证签名验证失败。", "err")
        except Exception as exc:
            self._set_status(f"许可证导入错误：{exc}", "err")

    def _activate(self) -> None:
        """已废弃：改为许可证导入验证流程。
        原有的固定激活码验证已移除，改为 license.json 导入验证。
        """
        # License import is now handled via _import_license
        # This method is kept for backward compatibility but does nothing
        self._set_status("请使用许可证导入功能进行验证。", "info")

    def _open_manual(self) -> None:
        if help_doc.open_manual():
            self._set_status("已在浏览器打开《夜灵 AI Face Studio 功能说明书》。", "ok")
        else:
            self._set_status("功能说明书未找到，请检查安装包资源是否完整。", "err")


def ensure_licensed(parent: QWidget | None = None) -> bool:
    """启动门禁：已永久激活直接进入；安装后首次启动消费一次性通行证进入。

    未激活且没有通行证时只弹一次授权窗口；关闭窗口返回 False。
    通过验证（通行证或窗口确认）后写入进程级会话标记，主界面不再重复显示
    顶部激活条，保证一次启动最多只有一个验证界面。
    """
    global _ACTIVATION_PROMPTED
    ok, _ = licensing.license_status()
    if ok:
        licensing.mark_session_verified()
        return True
    if licensing.consume_first_run_pass():
        # 安装器已经完成一次 Google 验证；首次启动直接进主界面，
        # 不再叠加第二个授权弹窗或顶部激活条。
        licensing.mark_session_verified()
        return True
    if _ACTIVATION_PROMPTED:
        # 同一进程内不重复创建授权窗口；正常启动只会调用一次。
        return False
    _ACTIVATION_PROMPTED = True
    dlg = ActivationDialog(parent)
    accepted = dlg.exec() == QDialog.DialogCode.Accepted
    if accepted:
        licensing.mark_session_verified()
    return accepted
