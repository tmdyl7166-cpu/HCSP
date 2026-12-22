"""统一日志与异常提示：技术细节写进日志，界面上只给普通用户看得懂的话。

此外接管：
- sys.excepthook：主线程未捕获异常
- threading.excepthook：后台线程未捕获异常
- Qt 消息处理器：Qt critical/fatal 消息，避免 Qt 内部错误导致程序静默退出或卡死
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path

from .paths import APP_VERSION, LOGS_DIR
from .secret_store import redact_secrets

LOG_FILE = LOGS_DIR / "app.log"
MAX_BYTES = 1_500_000


def _rotate() -> None:
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > MAX_BYTES:
            old = LOG_FILE.with_suffix(".1.log")
            if old.exists():
                old.unlink()
            LOG_FILE.replace(old)
    except OSError as exc:
        note_swallowed('app/core/support.py:31 _rotate', exc)


_DRIVE_RE = re.compile(r"\b[A-Za-z]:\\")
_HOME_RE = re.compile(r"/(?:home|root|Users)/[^/\s]+/")
_HASH_RE = re.compile(r"\b[0-9a-f]{64}\b")


def _sanitize(text: str) -> str:
    """日志脱敏：压缩本地绝对路径、授权文件名与机器指纹样哈希。

    用户反馈问题时往往会直接上传 Logs 目录；这里只做最小必要脱敏，
    保留错误类型、模块名等排查关键信息。
    """
    out = str(text)
    out = _DRIVE_RE.sub(r"<盘符>\\", out)
    out = _HOME_RE.sub("<用户>/", out)
    out = out.replace("license.dat", "<授权文件>")
    out = out.replace("first_run.pass", "<通行证>")
    out = _HASH_RE.sub("<哈希>", out)
    return redact_secrets(out)


def log(text: str) -> None:
    """写入运行日志（UTF-8，失败不影响程序）；写入前统一脱敏。"""
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        _rotate()
        safe = _sanitize(text)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {safe}\n")
    except Exception as exc:
        note_swallowed('app/core/support.py:63 log', exc)


def write_crash(exc: BaseException, where: str = "") -> Path:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    path = LOGS_DIR / f"错误记录_{time.strftime('%Y%m%d_%H%M%S')}.txt"
    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"版本 {APP_VERSION} · 位置 {_sanitize(where)}\n")
        f.write(_sanitize(detail))
    log(f"异常 {where}: {exc}")
    return path


def friendly_error(exc: BaseException | str) -> str:
    """异常 → 一句人话。保持简短，不出现 traceback 与类名。"""
    text = str(exc)
    name = type(exc).__name__ if not isinstance(exc, str) else ""

    if isinstance(exc, MemoryError) or "memory" in text.lower():
        return "内存不足：请把处理尺寸调低（720p）或关闭其他程序后重试。"
    if isinstance(exc, FileNotFoundError):
        return "找不到需要的文件，可能被移动或删除，请重新导入素材。"
    if isinstance(exc, PermissionError):
        return "没有权限访问这个文件夹，请换一个可写的输出位置。"
    if "onnxruntime" in text or "DLL load failed" in text:
        return "AI 运算组件没有装好，请运行 setup.bat 修复后重开程序。"
    if "inswapper" in text or "arcface" in text or "模型" in text:
        return ("换脸模型未就绪，请在「设置 → 模型管理」检查随包模型；"
                "仍缺失请重新运行安装程序修复（无需联网下载）。")
    if "视频" in text and ("帧" in text or "编码" in text):
        return "视频读取或写入失败，可能是格式不支持，请换一个常见 MP4 后重试。"
    if "camera" in text.lower() or "摄像头" in text:
        return "摄像头被其他程序占用或不可用，请关闭占用程序后点“刷新设备”。"
    if name == "KeyboardInterrupt":
        return "操作已取消。"
    if not text:
        return "操作没有完成，请重试；如果反复出现，请打开日志文件夹反馈。"
    return redact_secrets(f"操作没有完成：{text}")


_DIALOG_LOCK = threading.Lock()
_DIALOG_OPEN = False
_QT_CRITICAL_PENDING = False
_QT_CRITICAL_MESSAGE = ""


def show_error(parent, exc: BaseException, title: str = "操作没有完成",
               detail: str = "") -> None:
    """在最上层弹一个中文提示；线程安全，同一时刻只弹一个。

    即使 QMessageBox 本身出问题，也只写日志不崩溃。
    """
    path = write_crash(exc, title)
    global _DIALOG_OPEN
    with _DIALOG_LOCK:
        if _DIALOG_OPEN:
            return
        _DIALOG_OPEN = True
    try:
        from PySide6.QtWidgets import QMessageBox

        msg = QMessageBox(parent)
        msg.setIcon(QMessageBox.Icon.Warning)
        msg.setWindowTitle(title)
        msg.setText(friendly_error(exc))
        extra = f"\n\n位置：{detail}" if detail else ""
        msg.setInformativeText(f"详细信息已保存到：{path.name}{extra}")
        open_btn = msg.addButton("打开日志文件夹", QMessageBox.ButtonRole.ActionRole)
        msg.addButton("关闭", QMessageBox.ButtonRole.AcceptRole)
        msg.exec()
        if msg.clickedButton() is open_btn:
            _open_logs()
    except Exception:
        # 连弹窗都失败时，至少保证日志已写，程序不卡死
        log(f"错误提示弹窗失败：{path}")
    finally:
        with _DIALOG_LOCK:
            _DIALOG_OPEN = False


def qt_critical_pending() -> tuple[bool, str]:
    """供主窗口轮询：取出待显示的 Qt Critical 消息（取走后清空）。"""
    global _QT_CRITICAL_PENDING, _QT_CRITICAL_MESSAGE
    with _DIALOG_LOCK:
        if not _QT_CRITICAL_PENDING:
            return False, ""
        _QT_CRITICAL_PENDING = False
        message = _QT_CRITICAL_MESSAGE
        _QT_CRITICAL_MESSAGE = ""
    return True, message


def _open_logs() -> None:
    try:
        if os.name == "nt":
            os.startfile(str(LOGS_DIR))  # noqa: S606
    except Exception as exc:
        note_swallowed('app/core/support.py:161 _open_logs', exc)


_QT_LEVELS: dict | None = None


def _qt_level(msg_type) -> tuple[str, bool]:
    """把 QtMsgType 映射成（级别名, 是否需要提示）。

    必须按枚举取值映射，不能用 0/1/2/3/4 硬编码：Qt 的枚举顺序是
    Debug=0 / Warning=1 / Critical=2 / Fatal=3 / Info=4，硬编码会把
    Info（例如“Using Qt multimedia with FFmpeg…”）误判成 FATAL，
    启动时弹一个假的“Qt 运行错误”，反而把真正的 Critical 降级成警告。
    """
    global _QT_LEVELS
    if _QT_LEVELS is None:
        try:
            from PySide6.QtCore import QtMsgType

            _QT_LEVELS = {
                int(QtMsgType.QtDebugMsg): ("DEBUG", False),
                int(QtMsgType.QtInfoMsg): ("INFO", False),
                int(QtMsgType.QtWarningMsg): ("WARNING", False),
                int(QtMsgType.QtCriticalMsg): ("CRITICAL", True),
                int(QtMsgType.QtFatalMsg): ("FATAL", True),
            }
        except Exception:
            _QT_LEVELS = {}
    try:
        return _QT_LEVELS.get(int(msg_type), (str(msg_type), False))
    except Exception:
        return str(msg_type), False


def _qt_message_handler(msg_type, context, message: str) -> None:
    """Qt 消息处理器：只记录日志并标记待处理，绝不在内部弹窗。

    在 Qt 消息处理器内 exec 模态框会重入事件循环，可能造成崩溃或卡死；
    这里只置位，由主窗口的低频定时器在事件循环空闲时统一弹窗。
    """
    try:
        level_name, critical = _qt_level(msg_type)
        log(f"[Qt {level_name}] {context.file}:{context.line} {message}")
        if not critical:
            return
        global _QT_CRITICAL_PENDING, _QT_CRITICAL_MESSAGE
        with _DIALOG_LOCK:
            _QT_CRITICAL_PENDING = True
            _QT_CRITICAL_MESSAGE = f"{context.file}:{context.line}\n{message}"[:2000]
    except Exception as exc:
        note_swallowed('app/core/support.py:211 _qt_message_handler', exc)


def install_excepthook(app=None) -> None:
    """接管未捕获异常：落盘 + 中文弹窗，避免程序直接消失。"""

    def _hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        path = write_crash(exc, "界面主线程")
        try:
            if app is not None:
                show_error(None, exc, "程序遇到问题")
            else:
                sys.stderr.write(f"{friendly_error(exc)}\n详情：{path}\n")
        except Exception as exc:
            note_swallowed('app/core/support.py:228 install_excepthook._hook', exc)

    sys.excepthook = _hook

    def _thread_hook(args):
        if args.exc_type is SystemExit:
            return
        write_crash(args.exc_value or RuntimeError("线程异常"), "后台任务")
        try:
            if app is not None:
                show_error(None, args.exc_value or RuntimeError("线程异常"),
                           "后台任务出错")
        except Exception as exc:
            note_swallowed('app/core/support.py:241 install_excepthook._thread_hook', exc)

    threading.excepthook = _thread_hook

    # 安装 Qt 消息处理器：捕获 Qt 内部的 critical/fatal 错误
    try:
        from PySide6.QtCore import qInstallMessageHandler, QtMsgType
        qInstallMessageHandler(_qt_message_handler)
    except Exception as exc:
        note_swallowed('app/core/support.py:250 install_excepthook', exc)


def require_model_ready(parent, engine, navigate_to_settings=None) -> bool:
    """在执行换脸相关操作前检查模型是否就绪。

    未就绪时弹模态引导对话框，点击按钮跳转到系统设置的模型管理。
    返回 True 表示可以继续执行，False 表示被阻断，需用户先检查/修复随包模型。
    """
    from PySide6.QtWidgets import QMessageBox, QPushButton

    if engine.status.swap_ready:
        return True

    msg = QMessageBox(parent)
    msg.setIcon(QMessageBox.Icon.Warning)
    msg.setWindowTitle("换脸模型未就绪")
    msg.setText("当前随包换脸模型不完整，无法执行合成操作。")
    msg.setInformativeText(
        "请先到「系统设置 → 模型管理」点“检查随包模型”；\n"
        "若仍缺失，请重新运行安装程序修复安装（无需联网下载）。\n"
        "修复后即可使用 AI 换脸、AR 手动合成和虚拟摄像头功能。"
    )
    go_btn = QPushButton("前往系统设置检查模型")
    go_btn.setObjectName("PrimaryButton")
    msg.addButton(go_btn, QMessageBox.ButtonRole.ActionRole)
    msg.addButton("稍后再说", QMessageBox.ButtonRole.RejectRole)

    if msg.exec() and msg.clickedButton() is go_btn:
        if navigate_to_settings is not None:
            try:
                navigate_to_settings()
            except Exception as exc:
                note_swallowed('app/core/support.py:283 require_model_ready', exc)
    return False


# ---------------------------------------------------------------------------
# 按钮全局单次执行守卫：防止快速重复点击导致同一任务被提交多次
# ---------------------------------------------------------------------------

import functools
from .error_log import note_swallowed

_GUARD_BUSY: dict[str, bool] = {}


def button_guard(key: str, cooldown_ms: int = 800, task_aware: bool = False):
    """装饰器：同一按钮在 cooldown_ms 内只允许执行一次。

    用于容易被用户快速重复点击的主操作按钮（生成方案、确认执行、
    启动摄像头、启动虚拟摄像头等）。第二次点击在冷却期内会被静默忽略。

    ``task_aware=True`` 时，若被装饰函数返回带 ``isRunning()`` 的对象（如 QThread），
    则锁在任务真正结束后才释放，避免后台任务未完成时被重复提交；
    函数抛异常时立即释放锁，避免按钮被永久锁死。

    用法：
        @button_guard("ai_start", cooldown_ms=1000)
        def _start(self): ...

    可通过 ``reset(key)`` 清除指定 key 的冷却状态（用于测试隔离）。
    """

    def _decorator(func):
        @functools.wraps(func)
        def _wrapper(*args, **kwargs):
            if _GUARD_BUSY.get(key):
                return None
            _GUARD_BUSY[key] = True
            try:
                result = func(*args, **kwargs)
            except Exception:
                # 异常路径立即放行，不能把按钮锁死
                _GUARD_BUSY[key] = False
                raise
            from PySide6.QtCore import QTimer

            if task_aware and result is not None and hasattr(result, "isRunning"):
                def _check() -> None:
                    if not result.isRunning():
                        _GUARD_BUSY[key] = False
                    else:
                        QTimer.singleShot(200, _check)

                QTimer.singleShot(200, _check)
            else:
                def _release() -> None:
                    _GUARD_BUSY[key] = False

                QTimer.singleShot(cooldown_ms, _release)
            return result

        return _wrapper

    return _decorator


def button_guard_reset(key: str) -> None:
    """清除指定 key 的 button_guard 冷却状态，供测试隔离使用。"""
    _GUARD_BUSY.pop(key, None)
