"""程序入口：夜灵 AI Face Studio。

启动门禁顺序（内嵌主窗口的本地登录面板，未解锁不进入业务界面）：
1. 初始化目录与 QApplication、单实例、主题与异常钩子；
2. 读取本机固定码激活记录：已有有效记录则免登录，否则在主窗口内嵌门禁面板等待输入；
3. 固定激活码通过后写入本机激活记录（下次免输入）；TOTP 动态码仅本次会话有效；
4. 解锁后才启动后台巡检、模型预热、vcam 注册与 AI 自动安装等重操作。
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time

os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QDialog

from app.core.paths import APP_NAME, APP_VERSION, ensure_dirs, ensure_vendor_assets, resource_path
from app.core.settings import settings
from app.core.support import install_excepthook, log
from app.core.error_log import note_swallowed
from app.ui.theme import apply_theme

try:
    import cv2
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
except Exception as exc:
    note_swallowed('app/main.py:26', exc)

_SINGLE_INSTANCE_KEY = "NightSpiritAIFaceStudio.App.1"
_single_instance_server: QLocalServer | None = None


def _activate_main_window() -> bool:
    """把已经运行的主窗口恢复到前台。"""
    from app.ui.main_window import MainWindow
    for widget in QApplication.topLevelWidgets():
        if not isinstance(widget, MainWindow) or not widget.isVisible():
            continue
        if widget.isMinimized():
            widget.showNormal()
        widget.show()
        widget.raise_()
        widget.activateWindow()
        if sys.platform == "win32":
            try:
                hwnd = int(widget.winId())
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd, 1)
            except Exception as exc:
                note_swallowed('app/main.py:61 _activate_main_window', exc)
        return True
    return False


def _handle_instance_socket(sock: QLocalSocket) -> None:
    try:
        if sock.bytesAvailable():
            sock.readAll()
    except Exception as exc:
        note_swallowed('app/main.py:71 _handle_instance_socket', exc)
    _activate_main_window()
    sock.disconnectFromServer()


def _serve_single_instance() -> bool:
    """第一个实例创建本地服务端；后续实例用客户端消息唤醒它。"""
    global _single_instance_server
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not server.listen(_SINGLE_INSTANCE_KEY):
        return False

    def new_connection() -> None:
        while server.hasPendingConnections():
            sock = server.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: _handle_instance_socket(s))
            sock.disconnected.connect(sock.deleteLater)

    server.newConnection.connect(new_connection)
    _single_instance_server = server
    return True


def _notify_existing_instance(timeout_ms: int = 400) -> bool:
    sock = QLocalSocket()
    sock.connectToServer(_SINGLE_INSTANCE_KEY)
    if not sock.waitForConnected(timeout_ms):
        sock.abort()
        return False
    sock.write(b"activate")
    sock.flush()
    sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    sock.waitForDisconnected(200)
    sock.abort()
    return True


def _acquire_single_instance() -> bool:
    """同一用户会话只允许一个主程序；重复启动只聚焦旧窗口。"""
    if _notify_existing_instance():
        return False
    # 程序崩溃退出可能留下未释放的命名管道：最多重试 3 次，清理僵尸服务后重建
    for attempt in range(3):
        if _serve_single_instance():
            return True
        if _notify_existing_instance(400):
            return False
        try:
            QLocalServer.removeServer(_SINGLE_INSTANCE_KEY)
        except Exception as exc:
            note_swallowed('app/main.py:123 _acquire_single_instance', exc)
        if attempt < 2:
            time.sleep(0.1)
    return False


def _release_single_instance() -> None:
    """释放单实例服务端并移除命名管道，避免崩溃残留阻塞下次启动。"""
    global _single_instance_server
    if _single_instance_server is None:
        return
    try:
        _single_instance_server.close()
    except Exception as exc:
        note_swallowed('app/main.py:137 _release_single_instance', exc)
    try:
        QLocalServer.removeServer(_SINGLE_INSTANCE_KEY)
    except Exception as exc:
        note_swallowed('app/main.py:141 _release_single_instance', exc)
    _single_instance_server = None


def main() -> int:
    ensure_dirs()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("NightSpirit Studio")
    # 主程序单实例：重复启动只唤醒已运行窗口，避免安装器/快捷方式重复点开多个程序。
    if not _acquire_single_instance():
        log("检测到主程序已运行，已聚焦现有窗口并退出本次启动。")
        return 0
    icon_path = resource_path("icon.png")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    apply_theme(app)
    install_excepthook(app)
    log(f"启动 {APP_NAME} v{APP_VERSION} · Python {sys.version.split()[0]} · {sys.platform}")

    # --- 启动门禁（唯一）：独立本地授权对话框，未授权不创建业务窗口 ---
    from app.core import login_auth
    persisted = login_auth.has_persisted_activation()
    if persisted:
        log("本机已有有效固定激活记录，跳过启动门禁。")
    else:
        log("启动门禁：等待固定激活码或动态码验证。")

    def _schedule_deferred_stages(win, container) -> None:
        # 解锁后分阶段执行重操作（窗口已可见，首屏不再假死）
        def _stage_vendor_assets() -> None:
            try:
                ensure_vendor_assets()
            except Exception as exc:
                log(f"虚拟摄像头资源复制失败：{exc}")

        def _stage_vcam() -> None:
            try:
                from app.core import vcam
                ok_v, msg = vcam.ensure_registered()
                log(f"内置虚拟摄像头：{msg}")
            except Exception as exc:
                log(f"内置虚拟摄像头初始化失败：{exc}")

        def _stage_cache_clean() -> None:
            def work() -> None:
                try:
                    from app.core import cache
                    res = cache.auto_clean()
                    if res.get("removed_files"):
                        log(f"缓存清理：{res['removed_files']} 个文件，释放 {res['removed_mb']} MB")
                except Exception as exc:
                    note_swallowed('app/main.py:main._stage_cache_clean.work', exc)

            threading.Thread(target=work, name="cache-clean", daemon=True).start()

        def _stage_artifacts_clean() -> None:
            def work() -> None:
                try:
                    from app.core import cache
                    res = cache.clean_artifacts(
                        days=int(settings.get("artifacts_clean_days", 7) or 7),
                        min_free_gb=float(settings.get("artifacts_min_free_gb", 2.0) or 0.0))
                    if res.get("removed_files"):
                        suffix = "（磁盘空间不足，已强制清理）" if res.get("forced_clean") else ""
                        log(f"中间产物清理：{res['removed_files']} 个文件，"
                            f"释放 {res['removed_mb']} MB{suffix}")
                except Exception as exc:
                    log(f"中间产物清理失败：{exc}")

            threading.Thread(target=work, name="artifacts-clean", daemon=True).start()

        QTimer.singleShot(0, _stage_vendor_assets)
        QTimer.singleShot(400, _stage_vcam)
        QTimer.singleShot(5000, _stage_cache_clean)
        QTimer.singleShot(8000, _stage_artifacts_clean)

        # 基础分析 AI 自动安装：解锁后在后台线程执行。
        class _AiInstallBridge(QObject):
            done = Signal(bool, str)

        ai_bridge = _AiInstallBridge()

        def _on_ai_install_done(ok: bool, msg: str) -> None:
            log(f"基础分析 AI 自动安装：{msg}")
            try:
                win.page_ai.refresh()
            except Exception as exc:
                note_swallowed("app/main.py:_on_ai_install_done", exc)
            try:
                page_settings = getattr(win, "page_settings", None)
                if page_settings is not None:
                    page_settings.refresh()
            except Exception as exc:
                note_swallowed("app/main.py:_on_ai_install_done", exc)

        ai_bridge.done.connect(_on_ai_install_done)

        def _stage_ai_auto_install() -> None:
            try:
                if not settings.get("ai_analysis_auto_install", True):
                    return
            except Exception:
                return

            def work() -> None:
                try:
                    from app.ai import llama_cpp_client
                    status = llama_cpp_client.get_status(
                        verify_hash=True, check_server=True, probe_inference=True)
                    complete = bool(
                        status.get("runtime_installed")
                        and status.get("model_file_exists") and status.get("model_integrity")
                        and status.get("mmproj_exists") and status.get("mmproj_integrity")
                        and status.get("server_running")
                        and status.get("text_inference_ready")
                        and status.get("vision_inference_ready")
                    )
                    if complete:
                        ai_bridge.done.emit(
                            True, "基础分析 AI 已完整安装并通过文字与图片推理验证")
                        return
                    ok_ai, msg = llama_cpp_client.ensure_installed(
                        progress=lambda text, pct, done, total:
                            log(f"基础分析 AI 安装 {pct:.0f}%：{text}"))
                    ai_bridge.done.emit(bool(ok_ai), str(msg))
                except Exception as exc:
                    log(f"基础分析 AI 自动安装失败：{exc}")
                    ai_bridge.done.emit(False, f"基础分析 AI 自动安装失败：{exc}")

            threading.Thread(target=work, name="ai-auto-install", daemon=True).start()

        QTimer.singleShot(12000, _stage_ai_auto_install)

    def _run_business_init() -> "object | None":
        """授权通过后执行业务初始化：GPU 预热、引导、服务容器、分阶段重操作。

        仅在启动门禁通过（持久化激活或本次 TOTP/固定码验证通过）后调用，
        确保未授权时不会创建 ServiceContainer、MainWindow 业务组件、
        GPU warmup 或 AI 模型安装。
        """
        # 显卡探测放后台线程预热，界面用 gpu.snapshot() 非阻塞读取。
        try:
            from app.core import gpu
            gpu.warm_async()
        except Exception as exc:
            log(f"显卡信息预热失败：{exc}")

        # 引导与服务容器：仅在授权通过后初始化业务服务。
        from app.application.bootstrap import bootstrap
        from app.application.service_container import ServiceContainer
        bootstrap_result = bootstrap()
        log(f"启动引导结果：目录={bootstrap_result['dirs_ok']}, 设置={bootstrap_result['settings_ok']}, 服务={bootstrap_result['services_ok']}")
        for err in bootstrap_result["errors"]:
            log(f"  - {err}")
        container = ServiceContainer()
        log("服务容器就绪。")

        from app.ui.main_window import MainWindow
        win = MainWindow(container=container, authorized=True)
        win.show()

        # 解锁后分阶段执行重操作
        _schedule_deferred_stages(win, container)
        return container

    # 授权通过后进入业务初始化；未授权时不创建 MainWindow、ServiceContainer、
    # bootstrap、GPU warmup 或任何后台业务服务。
    try:
        if persisted:
            container = _run_business_init()
        else:
            from app.ui.activation_dialog import ActivationDialog
            dlg = ActivationDialog()
            if dlg.exec() != QDialog.DialogCode.Accepted:
                log("用户取消启动门禁，退出程序。")
                return 0
            # 固定激活码：校验通过后已写入本机激活记录（下次启动免输入）；
            # TOTP 动态码：仅本次会话有效，不落盘，本次解锁仍放行。
            if getattr(dlg, "method", "") == "totp":
                log("TOTP 动态码会话验证通过，进入业务初始化（不落盘）。")
            elif login_auth.has_persisted_activation():
                log("固定激活码验证通过，进入业务初始化。")
            else:
                log("授权验证通过但激活记录未生效，拒绝启动。")
                return 0
            log("启动门禁通过，进入业务初始化。")
            container = _run_business_init()
    except Exception as exc:
        log(f"业务初始化失败：{exc}")
        note_swallowed("app/main.py:main.business_init", exc)
        return 1

    try:
        return app.exec()
    finally:
        # 退出清理：先释放单实例命名管道
        _release_single_instance()
        # 回收本地推理服务进程（单次）
        try:
            from app.ai import llama_cpp_client
            llama_cpp_client.shutdown()
        except Exception as exc:
            note_swallowed("app/main.py:main.shutdown_ai_service", exc)
        # 关闭服务容器并释放资源（若已创建）
        if 'container' in locals() and container is not None:
            try:
                container.shutdown()
            except Exception as exc:
                note_swallowed("app/main.py:main.container_shutdown", exc)
        # 兜底：确保单例服务容器关闭（幂等）
        try:
            from app.application.service_container import service_container as _sc
            _sc.shutdown()
        except Exception as exc:
            note_swallowed("app/main.py:main.container_shutdown_global", exc)
        # 清理中间产物（单次）
        try:
            if settings.get("artifacts_clean_on_exit", True):
                from app.core import cache
                cache.clean_artifacts(days=0)
        except Exception as exc:
            note_swallowed('app/main.py:main.artifacts_clean', exc)
        try:
            settings.shutdown()
        except Exception as exc:
            note_swallowed('app/main.py:main.settings_shutdown', exc)


if __name__ == "__main__":
    sys.exit(main())
