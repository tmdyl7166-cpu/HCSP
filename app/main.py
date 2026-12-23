"""程序入口：夜灵 AI Face Studio。"""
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

from app.core.paths import APP_NAME, APP_ROOT, APP_VERSION, ensure_dirs, ensure_vendor_assets, resource_path
from app.core.settings import settings
from app.core.support import install_excepthook, log
from app.ui.main_window import MainWindow
from app.ui.theme import apply_theme
from app.application.bootstrap import bootstrap
from app.application.service_container import service_container
from .core.licensing import ensure_licensed, license_status
from .core.error_log import note_swallowed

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
                user32.SetForegroundWindow(hwnd)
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

    # --- 授权门禁：在任何服务初始化之前完成授权验证 ---
    from app.core import licensing
    ok, reason = licensing.license_status()
    log(f"授权状态：{reason}")
    shot_mode = shot_mode_enabled()

    # 未授权时：直接显示许可证导入界面并退出，不初始化任何业务服务
    if not ok:
        if not shot_mode:
            from app.ui.activation_dialog import ensure_licensed
            if not ensure_licensed():
                log("授权验证未通过，退出本次启动。")
                return 0
        # 即使未永久激活，也允许通过授权窗口 once 进入，但不初始化业务服务
        # 只有永久激活或通过激活码/通行证验证后，才继续初始化

    # 显卡探测要跑 nvidia-smi / powershell / 导入 onnxruntime，首次 1~8 秒；
    # 放到后台线程预热，界面用 gpu.snapshot() 非阻塞读取，避免启动假止。
    # 只有在授权检通过后才启动显卡预热，避免未授权时浪费资源
    try:
        from app.core import gpu
        # 仅在已授权时才预热；未授权模式下跳过以节省启动时间
        if ok or shot_mode:
            gpu.warm_async()
        else:
            log("显卡预热已跳过（未授权模式）")
    except Exception as exc:
        log(f"显卡信息预热失败：{exc}")

    # 启动引导与服务容器集成 - 仅在授权通过后进行
    if ok or shot_mode:
        bootstrap_result = bootstrap()
        log(f"启动引导结果：目录={bootstrap_result['dirs_ok']}, 设置={bootstrap_result['settings_ok']}, 服务={bootstrap_result['services_ok']}")
        if bootstrap_result["errors"]:
            for err in bootstrap_result["errors"]:
                log(f"  - {err}")

        # 获取服务容器以供主窗口和页面使用
        container = service_container
        log(f"服务容器就绪：{container is not None}")
    else:
        container = None
        log("服务容器已跳过（未授权模式）")

    if "--shot" in sys.argv and not shot_mode:
        log(f"忽略 --shot：打包版需设置 {SHOT_ENV}=1 才允许未授权截图旁路。")

    # 启动门禁已在上方授权检查中完成
    # - 已永久激活：直接进入；
    # - 已通过授权窗口验证：直接进入；
    # - 未授权：已在上方处理，返回或显示导入界面

    # 在授权通过后才创建服务容器，避免在授权前初始化业务服务
    if container is None:
        from app.application.service_container import ServiceContainer
        container = ServiceContainer()

    win = MainWindow(container=container)

    shot = None
    if shot_mode:
        for i, a in enumerate(sys.argv):
            if a == "--shot" and i + 1 < len(sys.argv):
                shot = sys.argv[i + 1]
            if a == "--nav" and i + 1 < len(sys.argv):
                QTimer.singleShot(600, lambda key=sys.argv[i + 1]: win.navigate(key))
    if "--size" in sys.argv:
        try:
            idx = sys.argv.index("--size")
            w, h = sys.argv[idx + 1].lower().split("x")
            # 放到 show() 之后执行：窗口几何恢复在 showEvent 里完成，这里再覆盖为指定尺寸
            QTimer.singleShot(0, lambda w=int(w), h=int(h): win.resize(w, h))
        except Exception as exc:
            note_swallowed('app/main.py:206 main', exc)

    win.show()

    # ---- 启动后分阶段执行重操作（窗口已可见，首屏不再假死） ----
    # 0ms：复制虚拟摄像头 DLL（vcam 注册依赖它，必须排在前面）
    # 400ms：注册虚拟摄像头（写 HKCU，属必然阻塞的注册表操作）
    # 5s：清理 30 天前临时文件（纯磁盘扫描，最怕和首屏抢 IO）
    def _stage_vendor_assets() -> None:
        try:
            ensure_vendor_assets()
        except Exception as exc:
            log(f"虚拟摄像头资源复制失败：{exc}")

    def _stage_vcam() -> None:
        if "--shot" in sys.argv:
            return
        try:
            from app.core import vcam
            ok, msg = vcam.ensure_registered()
            log(f"内置虚拟摄像头：{msg}")
        except Exception as exc:
            log(f"内置虚拟摄像头初始化失败：{exc}")

    def _stage_cache_clean() -> None:
        if shot_mode:
            return

        # 全盘扫描 Cache 同样是磁盘密集操作，放后台线程，避免切页前卡一下。
        def work() -> None:
            try:
                from app.core import cache
                res = cache.auto_clean()
                if res.get("removed_files"):
                    log(f"缓存清理：{res['removed_files']} 个文件，释放 {res['removed_mb']} MB")
            except Exception as exc:
                note_swallowed('app/main.py:242 main._stage_cache_clean.work', exc)

        threading.Thread(target=work, name="cache-clean", daemon=True).start()

    QTimer.singleShot(0, _stage_vendor_assets)
    QTimer.singleShot(400, _stage_vcam)
    QTimer.singleShot(5000, _stage_cache_clean)

    # 8s：清理已完成任务的中间产物（artifacts_* / 已完成的 resume_*.json），
    # 与首屏 IO 错开，避免启动瞬间抢占磁盘。
    # 清理可能遍历数千个分片文件（实测 2000 文件约 1.3–3.4 s），放到后台线程，
    # 避免窗口在启动 8 秒时被同步磁盘操作卡住。
    def _stage_artifacts_clean() -> None:
        if shot_mode:
            return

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

    QTimer.singleShot(8000, _stage_artifacts_clean)

    # v6.3.2.1：首次启动自动检查/安装基础分析 AI。
    # 检查运行时 → 主模型 → mmproj → 本地推理服务 → 文字探针 → 图片视觉探针；
    # 下载与推理全部在后台线程执行，失败不影响主界面启动与使用。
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
        if shot_mode:
            return
        try:
            if not settings.get("ai_analysis_auto_install", True):
                return
        except Exception:
            return

        def work() -> None:
            try:
                from app.ai import llama_cpp_client
                # 只有全部组件齐全、服务运行且文字+图片推理都验证通过才算完整就绪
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
                ok, msg = llama_cpp_client.ensure_installed(
                    progress=lambda text, pct, done, total:
                        log(f"基础分析 AI 安装 {pct:.0f}%：{text}"))
                _ai_bridge.done.emit(bool(ok), str(msg))
            except Exception as exc:
                log(f"基础分析 AI 自动安装失败：{exc}")
                _ai_bridge.done.emit(False, f"基础分析 AI 自动安装失败：{exc}")

        threading.Thread(target=work, name="ai-auto-install", daemon=True).start()

    QTimer.singleShot(12000, _stage_ai_auto_install)

    # 模型预热由主窗口负责（QTimer 6s 后后台执行并在状态栏反馈），
    # 这里不再重复启动第二个预热线程，避免同一批 Session 被并发加载两遍。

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
        # 回收本地推理服务进程
        try:
            from app.ai import llama_cpp_client
            llama_cpp_client.shutdown()
        except Exception as exc:
            note_swallowed("app/main.py:main.shutdown_ai_service", exc)
        # 关闭服务容器并释放资源
        try:
            container.shutdown()
        except Exception as exc:
            note_swallowed("app/main.py:main.container_shutdown", exc)
        # 清理中间产物
        try:
            if settings.get("artifacts_clean_on_exit", True) and not shot_mode:
                from app.core import cache
                # 退出清理用 days=0：立即释放已完成任务的 artifacts，
                # 仍可续跑的任务与最终 result_*/report_* 不受影响。
                cache.clean_artifacts(days=0)
        except Exception as exc:
            note_swallowed('app/main.py:main.artifacts_clean', exc)
        try:
            # 关闭程序后不留下孤立的 llama-server 后台进程
            from app.ai import llama_cpp_client
            llama_cpp_client.shutdown()
        except Exception as exc:
            note_swallowed("app/main.py:main.shutdown_ai_service", exc)
        try:
            if settings.get("artifacts_clean_on_exit", True) and not shot_mode:
                from app.core import cache
                # 退出清理用 days=0：立即释放已完成任务的 artifacts，
                # 仍可续跑的任务与最终 result_*/report_* 不受影响。
                cache.clean_artifacts(days=0)
        except Exception as exc:
            note_swallowed('app/main.py:323 main', exc)
        try:
            settings.shutdown()
        except Exception as exc:
            note_swallowed('app/main.py:327 main', exc)


if __name__ == "__main__":
    sys.exit(main())
