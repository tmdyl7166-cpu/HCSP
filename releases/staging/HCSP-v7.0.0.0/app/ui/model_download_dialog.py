"""本地 YL 模型（FLUX / Wan）一键下载进度对话框（v6.0.0）。

对话框只负责展示与取消；真正的下载与校验在 ``app.core.model_download`` 中完成。
下载完成后自动校验 SHA256，校验通过才把状态变为“已安装”。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar,
                               QPushButton, QVBoxLayout)

from ..core import model_download
from ..core.error_log import note_swallowed


class _DownloadWorker(QThread):
    progress = Signal(str, float, float, float)
    done = Signal(bool, str)

    def __init__(self, key: str, parent=None):
        super().__init__(parent)
        self.key = key
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            ok, msg = model_download.download(
                self.key,
                progress=lambda text, pct, done, total:
                    self.progress.emit(text, pct, done, total),
                cancel=self._cancel.is_set)
            self.done.emit(bool(ok), str(msg))
        except Exception as exc:
            self.done.emit(False, f"下载失败：{exc}")


class LocalModelDownloadDialog(QDialog):
    """显示下载进度、允许取消的模态对话框。"""

    def __init__(self, key: str, parent=None) -> None:
        super().__init__(parent)
        self.key = key
        self.model = model_download.get(key)
        self.ok = False
        self.message = ""
        self._worker: _DownloadWorker | None = None
        self.setWindowTitle("一键下载本地模型")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        title = self.model.label if self.model else key
        self.title_label = QLabel(f"正在下载：{title}")
        lay.addWidget(self.title_label)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        lay.addWidget(self.bar)
        self.detail = QLabel("准备开始下载……")
        self.detail.setWordWrap(True)
        lay.addWidget(self.detail)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_cancel = QPushButton("取消下载")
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
        self._worker = _DownloadWorker(self.key, self)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_progress(self, text: str, pct: float, done: float, total: float) -> None:
        if pct >= 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(int(max(0, min(100, pct))))
        else:
            self.bar.setRange(0, 0)
        if total > 0:
            self.detail.setText(f"{text} · {done:.0f} / {total:.0f} MB（约 {pct:.0f}%）")
        else:
            self.detail.setText(text)

    def _on_done(self, ok: bool, msg: str) -> None:
        self.ok = ok
        self.message = msg
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if ok else 0)
        self.detail.setText(msg)
        self.btn_cancel.setEnabled(False)
        self.btn_close.setEnabled(True)
        self.btn_cancel.hide()
        if ok:
            self.btn_close.setText("完成")

    def _cancel(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.btn_cancel.setEnabled(False)
            self.detail.setText("正在取消；已下载的部分会保留，下次可续传。")
        else:
            self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(3000)
        super().closeEvent(event)


def start_local_model_download(parent, mw, key: str) -> None:
    """从 AI 页 / 模型中心 / 设置页统一进入“一键下载”。"""
    model = model_download.get(key)
    if not model:
        return
    dlg = LocalModelDownloadDialog(key, parent)
    dlg.start()
    dlg.exec()
    try:
        mw.status_message(dlg.message or "本地模型下载已结束")
    except Exception as exc:
        note_swallowed('app/ui/model_download_dialog.py:133 start_local_model_download', exc)
    if not dlg.ok and dlg.message:
        QMessageBox.warning(parent, "下载未完成",
                            dlg.message + "\n\n可重试；已下载的部分会保留，支持续传。")


class AnalysisInstallWorker(QThread):
    """首次启动/设置页：安装基础分析 AI（llama.cpp + Qwen3-VL-2B）。"""

    progress = Signal(str, float, float, float)
    done = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        from ..ai import llama_cpp_client
        try:
            ok, msg = llama_cpp_client.ensure_installed(
                progress=lambda text, pct, done, total:
                    self.progress.emit(text, pct, done, total),
                cancel=self._cancel.is_set)
            self.done.emit(bool(ok), str(msg))
        except Exception as exc:
            self.done.emit(False, f"安装失败：{exc}")


class AnalysisInstallDialog(QDialog):
    """基础分析 AI 安装进度对话框。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.ok = False
        self.message = ""
        self._worker: AnalysisInstallWorker | None = None
        self.setWindowTitle("安装基础分析 AI（llama.cpp 运行时 + Qwen3-VL-2B）")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        lay.addWidget(QLabel(
            "正在安装 llama.cpp CPU 运行时（约 26 MB）、Qwen3-VL-2B 主模型（约 1.03 GB）"
            "与视觉投影 mmproj（约 424 MB），并验证文字与图片推理"))
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        lay.addWidget(self.bar)
        self.detail = QLabel("准备开始下载……")
        self.detail.setWordWrap(True)
        lay.addWidget(self.detail)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_cancel = QPushButton("取消下载")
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
        self._worker = AnalysisInstallWorker(self)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_progress(self, text: str, pct: float, done: float, total: float) -> None:
        if pct >= 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(int(max(0, min(100, pct))))
        else:
            self.bar.setRange(0, 0)
        if total > 0:
            self.detail.setText(f"{text} · {done:.0f} / {total:.0f} MB（约 {pct:.0f}%）")
        else:
            self.detail.setText(text)

    def _on_done(self, ok: bool, msg: str) -> None:
        self.ok = ok
        self.message = msg
        self.bar.setRange(0, 100)
        self.bar.setValue(100 if ok else 0)
        self.detail.setText(msg)
        self.btn_cancel.hide()
        self.btn_close.setEnabled(True)

    def _cancel(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.btn_cancel.setEnabled(False)
            self.detail.setText("正在取消；已下载的部分会保留，可续传。")
        else:
            self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(3000)
        super().closeEvent(event)


def start_analysis_install(parent, mw) -> None:
    """安装基础分析 AI；下载失败不影响程序启动，只给出中文提示。"""
    dlg = AnalysisInstallDialog(parent)
    dlg.start()
    dlg.exec()
    try:
        mw.status_message(dlg.message or "基础分析 AI 安装已结束")
    except Exception as exc:
        note_swallowed('app/ui/model_download_dialog.py:247 start_analysis_install', exc)
    if not dlg.ok and dlg.message:
        QMessageBox.warning(parent, "基础分析 AI 未安装成功",
                            dlg.message + "\n\n程序仍可正常启动，稍后可在设置页重试。")
