"""程序入口：夜灵 AI Face Studio。

启动门禁顺序（未授权不得创建业务服务 / 模型 / 摄像头 / 调度）：
1. 初始化目录与 QApplication、单实例、主题与异常钩子；
2. 最小授权组件（新信任包）校验本机许可证；
3. 未授权且非开发旁路：弹出许可证导入窗口，拒绝则退出；
4. 授权通过后才初始化 GPU 预热、引导、服务容器与主窗口；
5. 后台 vcam 注册 / AI 自动安装等阶段同样以授权通过为前提。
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
from PySide6.QtWidgets import QApplication

from app.core.paths import APP_NAME, APP_VERSION, ensure_dirs, ensure_vendor_assets, resource_path
from app.core.settings import settings
from app.core.support import install_excepthook, log
from app.core.license import get_manager
from app.core.error_log import note_swallowed
from app.ui.theme import apply_theme

try:
    import cv2
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)
except Exception as exc:
    note_swallowed('app/main.py:26', exc)

_SINGLE_INSTANCE_KEY = "NightSpiritAIFaceStudio.App.1"
_single_instance_server: QLocalServer | None = None
# `--shot` 是自动化截图旁路。源码运行始终允许；打包发布版必须显式设置
# 该环境变量才生效，避免普通用户仅凭一个参数就绕过授权窗口。
SHOT_ENV = "HCSP_ALLOW_UNLICENSED_SHOT"


def shot_mode_enabled(argv: list[str] | None = None) -> bool:
    args = sys.argv if argv is None else argv
    if "--shot" not in args:
        return False
    if not getattr(sys, "frozen", False):
        return True
    return os.environ.get(SHOT_ENV, "").strip() == "1"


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
    if "--shot" not in sys.argv and not _acquire_single_instance():
        log("检测到主程序已运行，已聚焦现有窗口并退出本次启动。")
        return 0
    icon_path = resource_path("icon.png")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    apply_theme(app)
    install_excepthook(app)
    log(f"启动 {APP_NAME} v{APP_VERSION} · Python {sys.version.split()[0]} · {sys.platform}")

    # --- 授权门禁：在任何业务服务初始化之前完成授权验证 ---
    shot_mode = shot_mode_enabled()
    ok, reason, _info = get_manager().status()
    log(f"授权状态：{reason}")

    if not ok and not shot_mode:
        from app.ui.activation_dialog import ensure_licensed
        if not ensure_licensed():
            log("授权验证未通过，退出本次启动。")
            _release_single_instance()
            return 0
        ok, reason, _info = get_manager().status()
        log(f"授权状态：{reason}")

    # 开发截图旁路在正式发行版已隔离（见 shot_mode_enabled）；
    # 业务初始化是否放行以授权为准。
    authorized = ok or shot_mode

    container = None
    win = None

    if authorized:
        # 显卡探测放后台线程预热，界面用 gpu.snapshot() 非阻塞读取。
        try:
            from app.core import gpu
            gpu.warm_async()
        except Exception as exc:
            log(f"显卡信息预热失败：{exc}")

        # 引导与服务容器：仅在授权通过后初始化。
        from app.application.bootstrap import bootstrap
        from app.application.service_container import ServiceContainer
        bootstrap_result = bootstrap()
        log(f"启动引导结果：目录={bootstrap_result['dirs_ok']}, 设置={bootstrap_result['settings_ok']}, 服务={bootstrap_result['services_ok']}")
        for err in bootstrap_result["errors"]:
            log(f"  - {err}")
        container = ServiceContainer()
        log("服务容器就绪。")
    else:
        log("未授权：跳过服务容器与业务服务初始化。")

    if "--shot" in sys.argv and not shot_mode:
        log(f"忽略 --shot：打包版需设置 {SHOT_ENV}=1 才允许未授权截图旁路。")

    if authorized:
        from app.ui.main_window import MainWindow
        win = MainWindow(container=container)

        shot = None
        for i, a in enumerate(sys.argv):
            if a == "--shot" and i + 1 < len(sys.argv):
                shot = sys.argv[i + 1]
            if a == "--nav" and i + 1 < len(sys.argv):
                QTimer.singleShot(600, lambda key=sys.argv[i + 1]: win.navigate(key))
        if "--size" in sys.argv:
            try:
                idx = sys.argv.index("--size")
                w, h = sys.argv[idx + 1].lower().split("x")
                QTimer.singleShot(0, lambda w=int(w), h=int(h): win.resize(w, h))
            except Exception as exc:
                note_swallowed('app/main.py:206 main', exc)

        win.show()

        # ---- 启动后分阶段执行重操作（窗口已可见，首屏不再假死） ----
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

        # 基础分析 AI 自动安装：仅授权通过后在后台线程执行。
        class _AiInstallBridge(QObject):
            done = Signal(bool, str)

        _ai_bridge = _AiInstallBridge()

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

        _ai_bridge.done.connect(_on_ai_install_done)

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
                        _ai_bridge.done.emit(
                            True, "基础分析 AI 已完整安装并通过文字与图片推理验证")
                        return
                    ok_ai, msg = llama_cpp_client.ensure_installed(
                        progress=lambda text, pct, done, total:
                            log(f"基础分析 AI 安装 {pct:.0f}%：{text}"))
                    _ai_bridge.done.emit(bool(ok_ai), str(msg))
                except Exception as exc:
                    log(f"基础分析 AI 自动安装失败：{exc}")
                    _ai_bridge.done.emit(False, f"基础分析 AI 自动安装失败：{exc}")

            threading.Thread(target=work, name="ai-auto-install", daemon=True).start()

        QTimer.singleShot(12000, _stage_ai_auto_install)

        if shot:
            def grab() -> None:
                win.grab().save(shot)
                print(f"screenshot saved: {shot}")
                app.quit()
            QTimer.singleShot(2200, grab)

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
        # 关闭服务容器并释放资源
        if container is not None:
            try:
                container.shutdown()
            except Exception as exc:
                note_swallowed("app/main.py:main.container_shutdown", exc)
        # 清理中间产物（单次）
        try:
            if settings.get("artifacts_clean_on_exit", True) and not shot_mode:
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
