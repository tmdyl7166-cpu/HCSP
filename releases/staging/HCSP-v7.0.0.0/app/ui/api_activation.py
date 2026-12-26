"""API 密钥验证 / 激活 / 端点设置（v6.0.1）。

设计目标：
- **UI 不阻塞**：真实密钥验证在后台线程执行（可能涉及网络/代理超时）；
- **真实验证**：只有 `image_ai.probe_api()` 返回 ok（HTTP 2xx，且不是 401/403/400-API_KEY_INVALID）
  才会调用 `image_ai.save_verified_key()` 写入 DPAPI 密文并标记 `image_ai_api_verified[key]=True`；
- **失败可诊断**：弹窗展示 HTTP 码、服务端错误信息、中文建议与官方文档地址；全程不含明文密钥；
- **端点可改**：`ApiEndpointDialog` 用于修改 Base URL / 模型 / 代理，默认恢复官方文档值。
"""
from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from ..core import image_ai
from ..core.settings import settings
from ..core.error_log import note_swallowed


class ApiActivateWorker(QThread):
    """后台验证真实 API 密钥，通过后保存。"""

    done = Signal(dict)

    def __init__(self, key: str, secret: str, *, base_url: str | None = None,
                 model: str | None = None, parent=None):
        super().__init__(parent)
        self.key = key
        self.secret = secret
        self.base_url = base_url
        self.model = model

    def run(self) -> None:
        res: dict
        try:
            res = image_ai.probe_api(self.key, self.secret,
                                     base_url=self.base_url, model=self.model)
        except Exception as exc:
            res = {"ok": False, "kind": "unknown", "status": 0, "endpoint": "",
                   "message": f"验证失败：{exc}", "hint": "", "provider": "",
                   "key": self.key}
        res["saved"] = False
        res["save_message"] = ""
        if res.get("ok"):
            try:
                ok, msg = image_ai.save_verified_key(
                    self.key, self.secret, base_url=self.base_url, model=self.model)
            except Exception as exc:
                ok, msg = False, f"保存失败：{exc}"
            res["saved"] = bool(ok)
            res["save_message"] = str(msg)
        self.done.emit(res)


class ApiActivateDialog(QDialog):
    """验证并激活 API 密钥的进度对话框（模态但可取消）。"""

    def __init__(self, key: str, secret: str, *, base_url: str | None = None,
                 model: str | None = None, parent=None):
        super().__init__(parent)
        self.key = key
        self.secret = secret
        self.base_url = base_url
        self.model = model
        self.ok = False
        self.message = ""
        self.hint = ""
        self.result: dict = {}
        self._cancelled = False
        self._worker: ApiActivateWorker | None = None
        api = image_ai.get_api(key)
        label = api.label if api else key
        endpoint = image_ai.api_base_url(key) + (api.probe_path if api else "")
        self.setWindowTitle(f"验证并激活 {label}")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        lay.addWidget(QLabel(f"正在用真实密钥验证 {label} 接口…"))
        self.endpoint_label = QLabel(f"验证地址：{endpoint}")
        self.endpoint_label.setWordWrap(True)
        self.endpoint_label.setObjectName("Muted2")
        lay.addWidget(self.endpoint_label)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)          # 不确定进度：网络等待
        lay.addWidget(self.bar)
        self.status = QLabel("正在连接服务商并验证密钥（不会上传任何素材）……")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setObjectName("Ghost")
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_close = QPushButton("关闭")
        self.btn_close.setEnabled(False)
        self.btn_close.clicked.connect(self.accept)
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn_close)
        lay.addLayout(row)

    def start(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        self._worker = ApiActivateWorker(self.key, self.secret, base_url=self.base_url,
                                         model=self.model, parent=self)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _cancel(self) -> None:
        self._cancelled = True
        self.status.setText("已取消验证；未写入任何配置。")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.btn_cancel.setEnabled(False)
        self.btn_close.setEnabled(True)
        self.btn_close.setText("关闭")

    def _on_done(self, res: dict) -> None:
        self.result = dict(res or {})
        if self._cancelled:
            return
        self.ok = bool(self.result.get("ok") and self.result.get("saved"))
        self.message = str(self.result.get("save_message") or self.result.get("message") or "")
        self.hint = str(self.result.get("hint") or "")
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if self.ok else 0)
        if self.ok:
            self.status.setText("✓ " + (self.message or "密钥验证通过，已激活"))
        elif self.result.get("ok") and self.result.get("save_message"):
            # v6.2.3：密钥验证通过但保存失败时，显示保存失败原因（此前只显示“密钥验证通过”，容易误解）
            self.status.setText("✗ 密钥验证通过但保存失败：" + str(self.result.get("save_message")))
        else:
            msg = str(self.result.get("message") or "验证失败")
            text = "✗ " + msg
            if self.hint:
                text += "\n建议：" + self.hint
            self.status.setText(text)
        self.btn_cancel.hide()
        self.btn_close.setEnabled(True)
        self.btn_close.setText("完成" if self.ok else "关闭")

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._worker and self._worker.isRunning():
            self._cancelled = True
            try:
                self._worker.done.disconnect(self._on_done)
            except Exception as exc:
                note_swallowed('app/ui/api_activation.py:148 ApiActivateDialog.closeEvent', exc)
        super().closeEvent(event)

def run_api_activation(parent, mw, key: str, secret: str, *,
                       base_url: str | None = None,
                       model: str | None = None) -> dict:
    """统一入口：验证真实密钥 → 通过才激活；返回结构化结果。"""
    api = image_ai.get_api(key)
    label = api.label if api else key
    code = image_ai.clean_api_key(secret)
    if not code:
        res = {"ok": False, "saved": False, "message": "请先填写 API 密钥",
               "hint": "", "kind": "invalid_key", "status": 0}
        QMessageBox.information(parent, f"激活 {label}", res["message"])
        return res
    dlg = ApiActivateDialog(key, code, base_url=base_url, model=model, parent=parent)
    dlg.start()
    dlg.exec()
    res = dlg.result or {"ok": False, "saved": False,
                         "message": dlg.message or "未完成验证", "hint": dlg.hint}
    try:
        if mw is not None:
            mw.status_message(
                (res.get("save_message") or res.get("message") or "")[:160])
    except Exception as exc:
        note_swallowed('app/ui/api_activation.py:173 run_api_activation', exc)
    if dlg.ok:
        QMessageBox.information(
            parent, f"{label} 已激活",
            (res.get("save_message") or "密钥验证通过，已激活") +
            f"\n验证地址：{res.get('endpoint') or ''}\n密钥已加密保存，界面只显示掩码。")
        try:
            from . import theme
            theme.toast(parent, f"{label} 已激活", "ok")
        except Exception as exc:
            note_swallowed('app/ui/api_activation.py:183 run_api_activation', exc)
    else:
        if res.get("ok") and res.get("save_message"):
            msg = "密钥验证通过，但保存失败：" + str(res.get("save_message"))
            hint = ""
        else:
            msg = str(res.get("message") or "验证失败")
            hint = str(res.get("hint") or "")
        detail = f"{msg}\n\n建议：{hint}" if hint else msg
        QMessageBox.warning(parent, f"{label} 激活失败", detail)
    return res


class ApiEndpointDialog(QDialog):
    """修改某个 API 类型的 Base URL / 模型 / 网络代理（官方默认值可一键恢复）。"""

    def __init__(self, key: str, parent=None) -> None:
        super().__init__(parent)
        self.key = key
        self.saved = False
        api = image_ai.get_api(key)
        label = api.label if api else key
        self.setWindowTitle(f"{label} 接口设置")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(8)
        self.base_edit = QLineEdit(image_ai.api_base_url(key))
        self.base_edit.setPlaceholderText(api.base_url if api else "")
        self.model_edit = QLineEdit(image_ai.api_model(key))
        self.model_edit.setPlaceholderText(api.model if api else "")
        form.addRow("Base URL", self.base_edit)
        form.addRow("模型", self.model_edit)
        lay.addLayout(form)
        if api is not None:
            info = QLabel(f"鉴权方式：{api.auth}；验证接口：GET {{Base URL}}{api.probe_path}\n"
                          f"官方默认：{api.base_url}（模型 {api.model}）\n文档：{api.docs_url}")
            info.setWordWrap(True)
            info.setObjectName("Muted2")
            lay.addWidget(info)
        lay.addWidget(QLabel("网络代理（可选，留空=使用系统代理）"))
        self.proxy_edit = QLineEdit(str(settings.get("image_ai_proxy", "") or ""))
        self.proxy_edit.setPlaceholderText("例如 http://127.0.0.1:7890")
        lay.addWidget(self.proxy_edit)
        self.chk_system_proxy = QCheckBox("使用系统代理（推荐）")
        self.chk_system_proxy.setChecked(bool(settings.get("image_ai_use_system_proxy", True)))
        lay.addWidget(self.chk_system_proxy)
        row = QHBoxLayout()
        self.btn_reset = QPushButton("恢复官方默认")
        self.btn_reset.setObjectName("Ghost")
        self.btn_reset.clicked.connect(self._reset)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setObjectName("Ghost")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save = QPushButton("保存")
        self.btn_save.setObjectName("Primary")
        self.btn_save.clicked.connect(self._save)
        row.addWidget(self.btn_reset)
        row.addStretch(1)
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn_save)
        lay.addLayout(row)

    def _reset(self) -> None:
        ok, msg = image_ai.reset_api_endpoint(self.key)
        api = image_ai.get_api(self.key)
        if api is not None:
            self.base_edit.setText(api.base_url)
            self.model_edit.setText(api.model)
        if not ok:
            QMessageBox.warning(self, "恢复失败", msg)

    def _save(self) -> None:
        ok, msg = image_ai.set_api_endpoint(self.key, self.base_edit.text(), self.model_edit.text())
        if not ok:
            QMessageBox.warning(self, "接口设置不可用", msg)
            return
        settings.set("image_ai_use_system_proxy", bool(self.chk_system_proxy.isChecked()))
        proxy = self.proxy_edit.text().strip()
        if proxy and not proxy.lower().startswith(("http://", "https://", "socks")):
            QMessageBox.warning(self, "代理地址格式不对",
                                "代理请填写完整地址，例如 http://127.0.0.1:7890；留空表示使用系统代理。")
            return
        settings.set("image_ai_proxy", proxy)
        self.saved = True
        self.accept()


def open_endpoint_dialog(parent, key: str) -> bool:
    dlg = ApiEndpointDialog(key, parent)
    dlg.exec()
    return bool(dlg.saved)
