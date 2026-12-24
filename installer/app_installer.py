"""夜灵 AI Face Studio Windows 安装器（Tkinter，完全离线 TOTP 门禁）。

构建为单文件 EXE 后，载荷位于 ``_MEIPASS/payload``：
- 夜灵 AI Face Studio.exe
- 卸载.exe
- Models/（人脸合成模型，安装时写入目标目录）
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import shutil
import subprocess

from app.core.subprocess_win import run as _run_win
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.error_log import note_swallowed
from app.core import branding, help_doc, licensing  # noqa: E402
from app.core.paths import APP_NAME, APP_VERSION  # noqa: E402

MAX_FAILURES = licensing.MAX_FAILURES
APP_EXE = "夜灵 AI Face Studio.exe"
UNINSTALL_EXE = "卸载.exe"
MODELS_DIR_NAME = "Models"
# 这些是用户/运行时生成的状态文件，不随包覆盖；模型权重与 opencv_faces 会复制。
MODEL_SKIP_NAMES = {"checksums.json", "manifest.json", ".gitkeep"}
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\NightSpiritAIFaceStudio"
ACCENT = "#6C8BFF"
BG = "#0A0E14"
PANEL = "#11161E"
TEXT = "#E8EEF8"
MUTED = "#8B99AC"
ERR = "#F87171"

_INSTANCE_MUTEX = None
_ERROR_ALREADY_EXISTS = 183


def _focus_existing_installer() -> None:
    """把已经运行的安装器窗口拉到前台，避免用户看到“双击没反应”。"""
    if os.name != "nt":
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
        title = f"{APP_NAME} 安装程序 v{APP_VERSION}"
        for _ in range(50):
            hwnd = user32.FindWindowW(None, title)
            if hwnd:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                return
            time.sleep(0.1)
    except Exception:
        return


def _acquire_single_instance() -> bool:
    """同一桌面会话只允许一个安装器实例；失败时聚焦已有窗口。"""
    global _INSTANCE_MUTEX
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p
        ]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.CreateMutexW(
            None, False, "Local\\NightSpiritAIFaceStudioInstaller")
        if not handle:
            return True
        if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            _focus_existing_installer()
            return False
        _INSTANCE_MUTEX = handle
        return True
    except Exception:
        return True



def payload_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS")) / "payload"
    for candidate in (ROOT / "dist", ROOT / "build_payload"):
        if (candidate / APP_EXE).exists():
            return candidate
    return ROOT / "build_payload"


def default_target() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(local) / "NightSpiritAIFaceStudio"


def _known_folder(csidl: int) -> Path:
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
    return Path(buf.value)


def desktop_dir() -> Path:
    try:
        return _known_folder(0x0010)
    except Exception:
        return Path.home() / "Desktop"


def start_menu_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return Path.home() / "Start Menu" / "Programs"


def _shortcut(link: Path, target: Path, workdir: Path) -> None:
    """用 Windows 自带 WScript.Shell 创建 .lnk，不引入 pywin32。

    临时脚本使用 ``mkstemp`` 独占创建（随机名 + O_EXCL），避免历史实现中
    ``ns_shortcut_<pid>.ps1`` 被本机其它进程预创建造成的 TOCTOU（P1-6）。
    """
    def q(value: Path) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    script = (
        "$w = New-Object -ComObject WScript.Shell\n"
        f"$s = $w.CreateShortcut({q(link)})\n"
        f"$s.TargetPath = {q(target)}\n"
        f"$s.WorkingDirectory = {q(workdir)}\n"
        f"$s.IconLocation = {q(target)} + ',0'\n"
        "$s.Save()\n"
    )
    link.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="ns_shortcut_", suffix=".ps1")
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
            f.write(script)
            f.flush()
            os.fsync(f.fileno())
        _run_win(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-File", str(temp)],
            check=True, capture_output=True, text=True, timeout=30)
    finally:
        temp.unlink(missing_ok=True)


def _write_registry(target: Path) -> None:
    import winreg
    exe = target / APP_EXE
    uninstall = target / UNINSTALL_EXE
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as key:
        for name, value in (
            ("DisplayName", APP_NAME),
            ("DisplayVersion", APP_VERSION),
            ("Publisher", branding.DEVELOPER),
            ("DisplayIcon", f"{exe},0"),
            ("InstallLocation", str(target)),
            ("UninstallString", f'"{uninstall}"'),
            ("NoModify", 1),
            ("NoRepair", 1),
        ):
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ if isinstance(value, str) else winreg.REG_DWORD, value)
        try:
            winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD,
                              max(1, int(exe.stat().st_size / 1024)))
        except OSError as exc:
            note_swallowed('installer/app_installer.py:188 _write_registry', exc)


def _copy_with_progress(src: Path, dst: Path, start: int, end: int,
                        report) -> None:
    """分块复制，让安装进度条反映真实字节进度。"""
    total = max(1, src.stat().st_size)
    copied = 0
    last_value = -1
    with src.open("rb") as source, dst.open("wb") as target:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            target.write(chunk)
            copied += len(chunk)
            value = start + int((end - start) * copied / total)
            if value != last_value:
                last_value = value
                report(value, f"正在复制 {src.name}… {value}%")
    shutil.copystat(src, dst)


def _copy_models_with_progress(src: Path, dst: Path, start: int, end: int,
                               report) -> int:
    """把随包人脸模型复制到安装目录；同体积文件直接复用，支持升级/重装。

    返回实际复制的文件数（不含被跳过的同体积文件）。
    """
    files: list[Path] = []
    total = 0
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        if path.name in MODEL_SKIP_NAMES or path.suffix.lower() in (".part", ".tmp", ".new"):
            continue
        try:
            total += path.stat().st_size
        except OSError:
            continue
        files.append(path)
    total = max(1, total)
    done = 0
    copied_count = 0
    if dst.is_symlink():
        raise RuntimeError(f"拒绝通过符号链接写入模型目录：{dst}")
    dst.mkdir(parents=True, exist_ok=True)
    dst_root = dst.resolve()
    for path in files:
        rel = path.relative_to(src)
        out = dst / rel
        cursor = dst
        for part in rel.parts[:-1]:
            cursor = cursor / part
            if cursor.is_symlink():
                raise RuntimeError(f"拒绝通过符号链接写入模型：{cursor}")
        if out.is_symlink() or not out.parent.resolve().is_relative_to(dst_root):
            raise RuntimeError(f"拒绝模型目标越界：{out}")
        try:
            size = path.stat().st_size
        except OSError:
            continue
        try:
            if out.is_file() and out.stat().st_size == size and _files_equal(path, out):
                done += size
                report(start + int((end - start) * done / total),
                       f"人脸模型已存在，跳过：{path.name}")
                continue
        except OSError as exc:
            note_swallowed('installer/app_installer.py:247 _copy_models_with_progress', exc)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(out.suffix + ".new")
        last_value = -1
        try:
            with path.open("rb") as source, tmp.open("wb") as target:
                while True:
                    chunk = source.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    target.write(chunk)
                    done += len(chunk)
                    value = start + int((end - start) * done / total)
                    if value != last_value:
                        last_value = value
                        report(value, f"正在安装人脸模型：{path.name}（{value}%）")
            tmp.replace(out)
            shutil.copystat(path, out)
            copied_count += 1
        finally:
            tmp.unlink(missing_ok=True)
    report(end, f"人脸合成模型已就绪（{len(files)} 个文件）")
    return copied_count


def _files_equal(left: Path, right: Path) -> bool:
    """Compare bytes, not just size: same-size stale/corrupt models must repair."""
    try:
        if left.stat().st_size != right.stat().st_size:
            return False
        with left.open("rb") as a, right.open("rb") as b:
            while True:
                ca, cb = a.read(4 * 1024 * 1024), b.read(4 * 1024 * 1024)
                if ca != cb:
                    return False
                if not ca:
                    return True
    except OSError:
        return False


def _copy_tree_with_progress(src: Path, dst: Path, start: int, end: int,
                             report) -> int:
    """复制 onedir 形态的 `_internal/` 依赖目录树，按真实字节推进进度。"""
    files = [p for p in sorted(src.rglob("*")) if p.is_file()]
    total = max(1, sum(p.stat().st_size for p in files))
    done = 0
    last_value = -1
    dst.mkdir(parents=True, exist_ok=True)
    for path in files:
        out = dst / path.relative_to(src)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(out.suffix + ".new")
        try:
            with path.open("rb") as source, tmp.open("wb") as target:
                while True:
                    chunk = source.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    target.write(chunk)
                    done += len(chunk)
                    value = start + int((end - start) * done / total)
                    if value != last_value:
                        last_value = value
                        report(value, f"正在安装运行时依赖：{path.name}（{value}%）")
            tmp.replace(out)
            shutil.copystat(path, out)
        finally:
            tmp.unlink(missing_ok=True)
    report(end, f"运行时依赖已就绪（{len(files)} 个文件）")
    return len(files)


def install(target: Path, shortcuts: bool = True, registry: bool = True,
            progress=None, gate: tuple[str, str] | None = None) -> dict:
    """写入程序与模型；``gate=(mode, code)`` 时在同一调用内完成授权落盘并自检。

    授权必须在安装目录最终确定之后写入。把它放在 `install()` 内部而不是
    安装线程的下一步，可避免“先写 license 又被后续步骤清掉”或路径不一致，
    也让 CLI 安装与 GUI 安装走完全相同的顺序。
    """
    def report(value: int, message: str) -> None:
        if progress is not None:
            try:
                progress(max(0, min(100, value)), message)
            except Exception as exc:
                note_swallowed('installer/app_installer.py:317 install.report', exc)

    target = target.expanduser().resolve()
    payload = payload_dir()
    app_src = payload / APP_EXE
    uninstall_src = payload / UNINSTALL_EXE
    if not app_src.exists():
        raise FileNotFoundError(f"安装载荷缺失：{app_src.name}")
    if not uninstall_src.exists():
        raise FileNotFoundError(f"安装载荷缺失：{uninstall_src.name}")
    auth_names = ("license.json", "license.dat", "license.tmp", "first_run.pass")
    auth_dir = target / "Settings"
    auth_snapshot: dict[str, bytes] = {}
    for name in auth_names:
        auth_path = auth_dir / name
        try:
            if auth_path.is_file():
                auth_snapshot[name] = auth_path.read_bytes()
        except OSError as exc:
            raise RuntimeError(f"无法安全读取现有授权状态 {auth_path}：{exc}") from exc
    report(2, "正在准备安装目录…")
    target.mkdir(parents=True, exist_ok=True)

    # Keep existing authorization intact until every payload copy has succeeded.
    report(5, "正在准备授权更新…")
    for name, src, start, end in (
        (APP_EXE, app_src, 8, 52),
        (UNINSTALL_EXE, uninstall_src, 52, 56),
    ):
        dst = target / name
        tmp = target / (name + ".new")
        _copy_with_progress(src, tmp, start, end, report)
        tmp.replace(dst)

    # onedir 形态：主程序依赖 _internal/ 目录树（onefile 包没有该目录）。
    internal_src = payload / "_internal"
    layout = "onedir" if internal_src.is_dir() else "onefile"
    if layout == "onedir":
        report(56, "正在安装运行时依赖（_internal）…")
        _copy_tree_with_progress(internal_src, target / "_internal", 56, 60, report)
    else:
        # 从 onedir 形态切换到 onefile 时，旧安装目录会残留约 400 MB 的 _internal/，
        # 这里顺手清掉；同名文件升级/重装不受影响（onefile 载荷没有该目录）。
        stale_internal = target / "_internal"
        if stale_internal.is_dir():
            shutil.rmtree(stale_internal, ignore_errors=True)
        report(56, "单文件形态，无运行时依赖目录。")

    # 人脸合成模型随安装包内置；基础分析 AI（Qwen3-VL-2B）与本地生成型大模型按需下载，不随包。
    models_src = payload / MODELS_DIR_NAME
    models_bundled = models_src.is_dir()
    if models_bundled:
        report(60, "正在安装人脸合成模型（换脸 / 特征 / 修复 / 检测）…")
        _copy_models_with_progress(models_src, target / MODELS_DIR_NAME, 60, 92, report)
    else:
        report(92, "安装包未包含人脸模型，首次使用需在「设置 → 模型管理」下载。")

    report(94, "正在写入安装信息…")
    (target / "Settings").mkdir(parents=True, exist_ok=True)
    (target / "install.json").write_text(json.dumps({
        "version": APP_VERSION,
        "installed_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "source": "offline-installer",
        "models_bundled": models_bundled,
        "layout": layout,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    if shortcuts:
        report(96, "正在创建桌面与开始菜单快捷方式…")
        _shortcut(start_menu_dir() / f"{APP_NAME}.lnk", target / APP_EXE, target)
        _shortcut(desktop_dir() / f"{APP_NAME}.lnk", target / APP_EXE, target)
    if registry:
        report(98, "正在写入卸载信息…")
        _write_registry(target)

    # 授权文件只在本次安装携带新门禁（gate）时才重置；纯升级/重装不带门禁时
    # 保留既有机器绑定授权，避免升级后授权丢失。门禁失败由下方快照回滚恢复。
    try:
        if gate is not None:
            mode, code = gate
            if mode == "permanent":
                licensing.delete_license_at(target)
                ok, msg = licensing.activate_at(target, code)
                if not ok:
                    raise RuntimeError(msg)
                ok, msg = licensing.license_status_at(target)
                if not ok:
                    raise RuntimeError(f"永久授权写入后校验失败：{msg}")
                report(99, "永久授权已写入并校验通过。")
            elif mode == "totp":
                licensing.delete_license_at(target)
                ok, msg = licensing.create_first_run_pass(target)
                if not ok:
                    raise RuntimeError(msg)
                report(99, "首次启动通行证已写入。")
            else:
                raise RuntimeError(f"未知授权方式：{mode}")
        else:
            report(99, "安装文件写入完成。")
    except Exception:
        for name in auth_names:
            auth_path = auth_dir / name
            previous = auth_snapshot.get(name)
            try:
                if previous is None:
                    auth_path.unlink(missing_ok=True)
                else:
                    temp = auth_path.with_name(auth_path.name + ".restore.tmp")
                    try:
                        temp.write_bytes(previous)
                        temp.replace(auth_path)
                    finally:
                        temp.unlink(missing_ok=True)
            except OSError as exc:
                note_swallowed('installer/app_installer.py:install.restore_auth', exc)
        raise
    return {"ok": True, "target": str(target), "version": APP_VERSION,
            "models_bundled": models_bundled, "layout": layout}


def launch(target: Path) -> bool:
    exe = target / APP_EXE
    if not exe.exists():
        return False
    # 安装器与主程序都是 PyInstaller onefile：清掉安装器运行时的 _PYI_* /
    # PYINSTALLER_RESET_ENVIRONMENT，避免子进程误用安装器的解包目录。
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("_PYI_")
           and k.upper() != "PYINSTALLER_RESET_ENVIRONMENT"}
    subprocess.Popen([str(exe)], cwd=str(target), env=env, close_fds=True)
    return True


class InstallerUI:
    def __init__(self, auto_target: Path | None = None) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.ttk = ttk
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} 安装程序 v{APP_VERSION}")
        self.root.configure(bg=BG)
        self.root.geometry("860x580")
        self.root.resizable(True, True)
        self.root.minsize(820, 540)
        ico_path = ROOT / "packaging" / "yl.ico"
        if not ico_path.exists() and getattr(sys, "frozen", False):
            ico_path = Path(getattr(sys, "_MEIPASS")) / "packaging" / "yl.ico"
        if ico_path.exists():
            try:
                self.root.iconbitmap(default=str(ico_path))
            except Exception as exc:
                note_swallowed('installer/app_installer.py:441 InstallerUI.__init__', exc)
        # PyInstaller onefile 的解包发生在 Python 启动之前，代码层无法消除；
        # 但窗口一旦建立就先绘制出来，用户双击后能立刻看到安装器在启动，
        # 而不是面对十几秒“没反应”的白屏/黑屏。
        self.root.update_idletasks()
        self.root.deiconify()
        self.root.update()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.gate_code = ""
        self.gate_mode = ""
        self.target_var = tk.StringVar(value=str(auto_target or default_target()))
        self.auto_target = auto_target
        self._installing = False
        self._auto_value = ""
        self._events: queue.Queue = queue.Queue()
        self._launched = False
        self._finished = False
        self._install_error = ""
        self.progress = None
        self._style()
        self._gate_page()
        # 授权页绘制完再进入 mainloop 前强制刷一帧：确认界面已可见
        self.root.update_idletasks()

    def _style(self) -> None:
        style = self.ttk.Style()
        try:
            style.theme_use("clam")
        except Exception as exc:
            note_swallowed('installer/app_installer.py:470 InstallerUI._style', exc)
        style.configure("Dark.TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("Dark.TLabel", background=BG, foreground=TEXT,
                        font=("Microsoft YaHei UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED,
                        font=("Microsoft YaHei UI", 9))
        style.configure("Title.TLabel", background=BG, foreground=TEXT,
                        font=("Microsoft YaHei UI", 22, "bold"))
        style.configure("Section.TLabel", background=BG, foreground=ACCENT,
                        font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("Code.TEntry", fieldbackground="#080C12", foreground=TEXT,
                        insertcolor=TEXT, bordercolor=ACCENT, lightcolor=ACCENT,
                        darkcolor=ACCENT, padding=8)
        style.configure("Accent.TButton", background=ACCENT, foreground="#0B1020",
                        font=("Microsoft YaHei UI", 11, "bold"), padding=(12, 9))
        style.configure(
            "Accent.Horizontal.TProgressbar", troughcolor="#11161E",
            background=ACCENT, bordercolor="#11161E", lightcolor=ACCENT,
            darkcolor=ACCENT, thickness=18)

    def _clear(self) -> None:
        for attr in ("_focus_after", "_gate_tick"):
            after_id = getattr(self, attr, None)
            if after_id is not None:
                try:
                    self.root.after_cancel(after_id)
                except Exception as exc:
                    note_swallowed('installer/app_installer.py:498 InstallerUI._clear', exc)
                setattr(self, attr, None)
        for child in self.root.winfo_children():
            child.destroy()

    def _brand_panel(self, parent, step: int = 1) -> None:
        """左侧品牌栏（与主程序 ActivationDialog 保持一致的双栏风格）。"""
        side = self.tk.Frame(parent, bg=PANEL, width=270)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        inner = self.tk.Frame(side, bg=PANEL)
        inner.pack(fill="both", expand=True, padx=24, pady=24)

        self._logo(inner, bg=PANEL)
        self.tk.Label(inner, text=APP_NAME, bg=PANEL, fg=TEXT, wraplength=220, justify="left",
                      font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w")
        self.tk.Label(inner, text=f"v{APP_VERSION} · 安装向导", bg=PANEL, fg=MUTED,
                      font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(2, 16))

        # 步骤指示条
        steps = ("1  验证授权", "2  写入文件", "3  完成启动")
        for idx, text in enumerate(steps, start=1):
            if idx == step:
                fg, bg_item, font_w = ACCENT, "#182235", "bold"
            elif idx < step:
                fg, bg_item, font_w = "#34D399", PANEL, "normal"
            else:
                fg, bg_item, font_w = "#64748B", PANEL, "normal"
            lbl = self.tk.Label(inner, text=text, bg=bg_item, fg=fg, anchor="w",
                                padx=10, pady=6, font=("Microsoft YaHei UI", 9, font_w))
            lbl.pack(fill="x", pady=2)

        spacer = self.tk.Frame(inner, bg=PANEL)
        spacer.pack(fill="both", expand=True)

        self.tk.Label(inner, text=f"开发人员：{branding.DEVELOPER}", bg=PANEL, fg=TEXT,
                      font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", pady=(8, 2))
        self.tk.Label(inner, text="业务包含：", bg=PANEL, fg="#9FB3FF",
                      font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(2, 1))
        for item in branding.SERVICES:
            self.tk.Label(inner, text=f"· {item}", bg=PANEL, fg=MUTED, wraplength=220,
                          justify="left", font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        link = self.tk.Label(inner, text=f"TG：{branding.TELEGRAM_LABEL}",
                             bg=PANEL, fg="#4FB8FF", cursor="hand2",
                             font=("Microsoft YaHei UI", 9, "underline"))
        link.pack(anchor="w", pady=(8, 0))
        link.bind("<Button-1>", lambda _e: webbrowser.open(branding.TELEGRAM_URL))

    def _logo(self, parent, bg: str | None = None) -> None:
        bg_c = bg or BG
        path = ROOT / "app" / "resources" / "icon_64.png"
        if not path.exists():
            path = ROOT / "app" / "resources" / "icon.png"
        if not path.exists() and getattr(sys, "frozen", False):
            base = Path(getattr(sys, "_MEIPASS")) / "app" / "resources"
            path = base / "icon_64.png" if (base / "icon_64.png").exists() else base / "icon.png"
        try:
            image = self.tk.PhotoImage(file=str(path))
            if image.width() > 64:
                factor = max(1, image.width() // 56)
                image = image.subsample(factor, factor)
            self._logo_image = image
            self.tk.Label(parent, image=image, bg=bg_c, bd=0).pack(anchor="w", pady=(0, 10))
        except Exception as exc:
            note_swallowed('installer/app_installer.py:562 InstallerUI._logo', exc)

    def _paste_to_var(self, var, *, digits_only: bool = False, format_code: bool = False) -> None:
        try:
            text = (self.root.clipboard_get() or "").strip()
        except Exception:
            return
        if not text:
            return
        if digits_only:
            text = "".join(ch for ch in text if ch.isdigit())[:6]
        elif format_code:
            raw = "".join(ch for ch in text.upper() if ch.isalnum())[:20]
            text = "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))
        var.set(text)

    def _gate_page(self) -> None:
        self._clear()
        shell = self.tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)
        self._brand_panel(shell, step=1)
        sep = self.tk.Frame(shell, bg="#232C38", width=1)
        sep.pack(side="left", fill="y")

        right = self.tk.Frame(shell, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=32, pady=24)

        # 底部按钮先占位，防止小屏/高 DPI 裁切
        footer = self.tk.Frame(right, bg=BG)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        self.verify_btn = self.tk.Button(
            footer, text="验证并安装", command=self._verify, bg=ACCENT, fg="#0B1020",
            activebackground="#7C99FF", relief="flat", bd=0, padx=24, pady=9,
            cursor="hand2", font=("Microsoft YaHei UI", 11, "bold"))
        self.verify_btn.pack(side="left")
        self.install_btn = self.verify_btn
        self.tk.Button(
            footer, text="退出", command=self._on_close, bg="#1A222D", fg=MUTED,
            activebackground="#253143", activeforeground=TEXT, relief="flat", bd=0,
            padx=16, pady=9, font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(10, 0))
        self.gate_hint = self.tk.Label(
            footer, text="", bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 9))
        self.gate_hint.pack(side="right", pady=(8, 0))
        self._gate_tick = self.root.after(200, self._refresh_gate_hint)

        head_row = self.tk.Frame(right, bg=BG)
        head_row.pack(fill="x")
        self.tk.Label(head_row, text="安装验证", bg=BG, fg=TEXT,
                      font=("Microsoft YaHei UI", 18, "bold")).pack(side="left")
        self.help_btn = self.tk.Button(
            head_row, text="功能说明书", command=self._open_help, bg="#1A222D", fg=TEXT,
            activebackground="#283749", activeforeground=TEXT, relief="flat", bd=0,
            padx=14, pady=6, cursor="hand2", font=("Microsoft YaHei UI", 9))
        self.help_btn.pack(side="right")

        self.tk.Label(
            right,
            text="离线授权，无需管理员权限。人脸合成模型已随安装包内置；\n"
                 "基础分析 AI（Qwen3-VL-2B）与本地生成型大模型按需下载，不随包。",
            bg=BG, fg=MUTED, justify="left",
            font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(6, 16))

        # 方式一：永久激活码卡片
        card = self.tk.Frame(right, bg=PANEL, highlightbackground="#3D5399", highlightthickness=1)
        card.pack(fill="x", pady=(0, 12))
        c_in = self.tk.Frame(card, bg=PANEL)
        c_in.pack(fill="x", padx=16, pady=12)
        self.tk.Label(c_in, text="方式一：永久激活码（推荐）", bg=PANEL, fg="#9FB3FF",
                      font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w")
        perm_row = self.tk.Frame(c_in, bg=PANEL)
        perm_row.pack(fill="x", pady=(6, 4))
        self.permanent_var = self.tk.StringVar()
        permanent_entry = self.tk.Entry(
            perm_row, textvariable=self.permanent_var, bg="#080C12", fg=TEXT,
            insertbackground=TEXT, relief="flat", highlightthickness=1,
            highlightbackground="#3A4658", highlightcolor=ACCENT,
            font=("Consolas", 14))
        permanent_entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.permanent_entry = permanent_entry
        self.tk.Button(
            perm_row, text="粘贴",
            command=lambda: self._paste_to_var(self.permanent_var, format_code=True),
            bg="#1A222D", fg=TEXT, relief="flat", bd=0, padx=12, pady=6,
            cursor="hand2", font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(8, 0))
        self.tk.Label(c_in, text="20 位十六进制激活码；填写后安装完成即永久激活本机",
                      bg=PANEL, fg=MUTED, font=("Microsoft YaHei UI", 8)).pack(anchor="w")

        # 方式二：6 位动态码
        self.tk.Label(right, text="方式二：6 位动态码（Google Authenticator）", bg=BG, fg=TEXT,
                      font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(4, 4))
        totp_row = self.tk.Frame(right, bg=BG)
        totp_row.pack(fill="x")
        self.install_code_var = self.tk.StringVar()
        install_entry = self.tk.Entry(
            totp_row, textvariable=self.install_code_var, bg="#080C12", fg=TEXT,
            insertbackground=TEXT, relief="flat", highlightthickness=2,
            highlightbackground=ACCENT, highlightcolor=ACCENT,
            font=("Consolas", 16), width=18)
        install_entry.pack(side="left", ipady=5)
        self.install_entry = install_entry
        self.tk.Button(
            totp_row, text="粘贴",
            command=lambda: self._paste_to_var(self.install_code_var, digits_only=True),
            bg="#1A222D", fg=TEXT, relief="flat", bd=0, padx=12, pady=6,
            cursor="hand2", font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(8, 0))
        self.totp_countdown = self.tk.Label(
            totp_row, text="剩余 30s", bg=BG, fg=ACCENT, font=("Microsoft YaHei UI", 9))
        self.totp_countdown.pack(side="left", padx=(12, 0))
        self.tk.Label(right, text="填满 6 位后自动开始安装，连续失败 5 次退出安装。",
                      bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(3, 12))

        # 安装路径预览与更改
        self.tk.Label(right, text="安装目录（建议预留 4 GB 空间）", bg=BG, fg=MUTED,
                      font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        dir_row = self.tk.Frame(right, bg=BG)
        dir_row.pack(fill="x", pady=(4, 8))
        self.tk.Entry(dir_row, textvariable=self.target_var, bg="#0D131A", fg=TEXT,
                      insertbackground=TEXT, relief="flat", highlightthickness=1,
                      highlightbackground="#232C38", font=("Microsoft YaHei UI", 9)).pack(
            side="left", fill="x", expand=True, ipady=5)
        self.tk.Button(dir_row, text="更改…", command=self._browse, bg="#1A222D", fg=TEXT,
                       relief="flat", bd=0, padx=12, pady=5, cursor="hand2",
                       font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(8, 0))

        self.status = self.tk.Label(right, text="", bg=BG, fg=ERR, wraplength=480,
                                    justify="left", font=("Microsoft YaHei UI", 9))
        self.status.pack(anchor="w", pady=(6, 0))
        self.install_status = self.status
        install_entry.focus_set()
        install_entry.bind("<Return>", lambda _e: self._verify())
        permanent_entry.bind("<Return>", lambda _e: self._verify())
        self.install_code_var.trace_add("write", self._auto_gate_changed)
        self.permanent_var.trace_add("write", self._auto_gate_changed)
        self._focus_after = self.root.after(100, self._focus_code_entry)
        self.root.bind("<Map>", self._focus_code_entry, add="+")
        self._fit_gate_window()

    def _on_close(self) -> None:
        """关窗时先取消 after 回调，避免 Tcl 在解释器销毁后继续调用 Python 命令。"""
        for attr in ("_focus_after", "_gate_tick"):
            after_id = getattr(self, attr, None)
            if after_id is not None:
                try:
                    self.root.after_cancel(after_id)
                except Exception as exc:
                    note_swallowed('installer/app_installer.py:707 InstallerUI._on_close', exc)
                setattr(self, attr, None)
        try:
            self.root.destroy()
        except Exception as exc:
            note_swallowed('installer/app_installer.py:712 InstallerUI._on_close', exc)

    def _fit_gate_window(self) -> None:
        """按当前 Tk 字体缩放把窗口撑到内容所需高度。

        历史缺陷：固定 780×690 在 150% 缩放下会把验证码输入框挤出可视区。
        这里用控件自然尺寸反推窗口大小，并限制在屏幕范围内；窗口仍可手动缩放。
        """
        try:
            self.root.update_idletasks()
            scaling = float(self.root.tk.call("tk", "scaling"))
            # 100%/125% 下 690 已能完整显示（底部按钮先占位）；只有 150% 字体
            # 明显变大时才按内容撑高，避免在 768p 屏幕上把窗口顶出屏幕。
            need_w = max(860, int(self.root.winfo_reqwidth()))
            need_h = 580 if scaling <= 1.75 else max(580, int(self.root.winfo_reqheight()))
            screen_w = int(self.root.winfo_screenwidth())
            screen_h = int(self.root.winfo_screenheight())
            width = min(need_w, max(820, screen_w - 60))
            height = min(need_h, max(540, screen_h - 100))
            self.root.geometry(f"{width}x{height}")
        except Exception:
            self.root.geometry("860x580")

    def _refresh_gate_hint(self) -> None:
        """底部动态码提示：默认只显示倒计时，避免把第二因素直接展示给安装者。

        本机调试可设 ``HCSP_SHOW_TOTP_PREVIEW=1`` 显示当前码；这只是便利开关，
        不是安全增强，发布流程不应默认打开。
        """
        old_tick = getattr(self, "_gate_tick", None)
        if old_tick is not None:
            try:
                self.root.after_cancel(old_tick)
            except Exception as exc:
                note_swallowed('installer/app_installer.py:746 InstallerUI._refresh_gate_hint', exc)
        self._gate_tick = None
        if self._installing or self._finished:
            return
        try:
            if not self.gate_hint.winfo_exists():
                return
            left = licensing.totp_seconds_left()
            countdown = getattr(self, "totp_countdown", None)
            if countdown is not None:
                try:
                    if countdown.winfo_exists():
                        countdown.configure(text=f"距离下次刷新：{left}s")
                except Exception as exc:
                    note_swallowed('installer/app_installer.py:760 InstallerUI._refresh_gate_hint', exc)
            if os.environ.get("HCSP_SHOW_TOTP_PREVIEW", "").strip() == "1":
                text = (f"当前动态码 {licensing.current_totp()}"
                        f"（剩余 {left}s，仅本机调试）")
            else:
                text = f"动态码每 30 秒更新（剩余 {left}s）"
            self.gate_hint.configure(text=text)
            self._gate_tick = self.root.after(1000, self._refresh_gate_hint)
        except Exception:
            self._gate_tick = None

    def _focus_code_entry(self, _event=None) -> None:
        if self._installing or self._finished:
            return
        try:
            if self.install_entry.winfo_exists():
                self.install_entry.focus_force()
        except Exception as exc:
            note_swallowed('installer/app_installer.py:778 InstallerUI._focus_code_entry', exc)

    def _auto_gate_changed(self, *_args) -> None:
        """验证码填满后自动提交，进入安装进度页，无需再点按钮。"""
        if self._installing or self._finished:
            return
        totp = "".join(ch for ch in self.install_code_var.get() if ch.isdigit())
        permanent = self.permanent_var.get().strip()
        candidate = ""
        if totp and len(totp) == licensing.TOTP_DIGITS:
            candidate = totp
        elif permanent and licensing.normalize_activation_code(permanent):
            candidate = permanent
        if not candidate:
            self._auto_value = ""
            return
        if candidate == self._auto_value:
            return
        self._auto_value = candidate
        self.root.after(250, self._verify)

    def _verify(self) -> None:
        if self._installing or self._finished:
            return
        install_code = self.install_code_var.get().strip()
        permanent = self.permanent_var.get().strip()
        if not install_code and not permanent:
            self._gate_failed("请先填写安装授权验证码，或填写永久激活码。")
            return
        if permanent:
            if not (licensing.normalize_activation_code(permanent)
                    and licensing.verify_activation_code(permanent)):
                self._gate_failed("永久激活码无效或格式不正确。")
                return
            if install_code and not licensing.verify_totp(install_code):
                self._gate_failed("安装授权验证码错误或已过期；请确认系统时间正确（动态码每 30 秒刷新）。")
                return
            self.gate_code = permanent
            self.gate_mode = "permanent"
        else:
            if not licensing.verify_totp(install_code):
                self._gate_failed("安装授权验证码错误或已过期；请确认系统时间正确（动态码每 30 秒刷新）。")
                return
            self.gate_code = install_code
            self.gate_mode = "totp"
        licensing.clear_failures()
        self._do_install()

    def _gate_failed(self, message: str) -> None:
        """失败计数写入本机用户目录（跨进程），重启安装器不能清零（P2-11）。"""
        self._auto_value = ""
        locked, note = licensing.record_failure()
        if locked:
            self.status.configure(text=f"{note}，安装程序退出。", fg=ERR)
            self.root.after(1500, self.root.destroy)
            return
        self.status.configure(text=f"{message} {note}。", fg=ERR)

    def _open_help(self) -> None:
        ok = help_doc.open_manual()
        message = ("已在浏览器打开《夜灵 AI Face Studio 功能说明书》。" if ok else
                   "功能说明书未找到，请检查安装包资源是否完整。")
        try:
            self.status.configure(text=message, fg=TEXT if ok else ERR)
        except Exception as exc:
            note_swallowed('installer/app_installer.py:843 InstallerUI._open_help', exc)

    def _install_page(self) -> None:
        self._clear()
        outer = self.tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=34, pady=24)
        self._header(outer)
        self.tk.Label(outer, text="安装到本机", bg=BG, fg=TEXT,
                      font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w", pady=(18, 4))
        self.tk.Label(outer, text="默认安装到当前用户目录，不需要管理员权限。",
                      bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(0, 8))
        row = self.tk.Frame(outer, bg=BG)
        row.pack(fill="x", pady=(2, 10))
        entry = self.tk.Entry(row, textvariable=self.target_var, bg="#0D131A", fg=TEXT,
                              insertbackground=TEXT, relief="flat", highlightthickness=1,
                              highlightbackground="#232C38", font=("Microsoft YaHei UI", 10))
        entry.pack(side="left", fill="x", expand=True, ipady=7)
        self.tk.Button(row, text="浏览…", command=self._browse, bg="#1A222D", fg=TEXT,
                       relief="flat", bd=0, padx=12, pady=7).pack(side="left", padx=(8, 0))

        self.install_btn = self.tk.Button(
            outer, text="开始安装", command=self._do_install, bg=ACCENT, fg="#0B1020",
            activebackground="#7C99FF", relief="flat", bd=0, padx=22, pady=10,
            font=("Microsoft YaHei UI", 11, "bold"))
        self.install_btn.pack(anchor="w", pady=(6, 8))
        self.install_status = self.tk.Label(outer, text="", bg=BG, fg=MUTED,
                                           justify="left", font=("Microsoft YaHei UI", 9))
        self.install_status.pack(anchor="w", pady=(4, 0))

    def _browse(self) -> None:
        from tkinter import filedialog
        selected = filedialog.askdirectory(initialdir=self.target_var.get())
        if selected:
            self.target_var.set(selected)

    def _do_install(self) -> None:
        if self._installing or self._finished:
            return
        self._installing = True
        self._install_error = ""
        target = Path(self.target_var.get().strip() or str(default_target()))
        self._progress_page()
        threading.Thread(
            target=self._install_worker, args=(target,), daemon=True
        ).start()
        self.root.after(50, self._poll_install_events)

    def _progress_page(self) -> None:
        self._clear()
        shell = self.tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)
        self._brand_panel(shell, step=2)
        self.tk.Frame(shell, bg="#232C38", width=1).pack(side="left", fill="y")
        outer = self.tk.Frame(shell, bg=BG)
        outer.pack(side="left", fill="both", expand=True, padx=34, pady=28)
        self.tk.Label(outer, text="正在安装", bg=BG, fg=TEXT,
                      font=("Microsoft YaHei UI", 18, "bold")).pack(anchor="w", pady=(10, 4))
        self.tk.Label(outer, text="验证通过，正在写入程序并完成授权，请稍候。",
                      bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(0, 12))
        self._progress_value = 0
        self._progress_message = self.tk.Label(
            outer, text="正在准备安装目录…", bg=BG, fg=TEXT,
            font=("Microsoft YaHei UI", 10))
        self._progress_message.pack(anchor="w", pady=(0, 8))
        self.status = self._progress_message
        self.progress = self.ttk.Progressbar(
            outer, mode="determinate", maximum=100, value=0, length=700,
            style="Accent.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(0, 8))
        self._progress_percent = self.tk.Label(
            outer, text="0%", bg=BG, fg=MUTED,
            font=("Microsoft YaHei UI", 9))
        self._progress_percent.pack(anchor="w")
        self._progress_error = self.tk.Label(
            outer, text="", bg=BG, fg=ERR, justify="left", wraplength=700,
            font=("Microsoft YaHei UI", 9))
        self._progress_error.pack(anchor="w", pady=(8, 0))

    def _install_worker(self, target: Path) -> None:
        try:
            gate = (self.gate_mode, self.gate_code) if self.gate_mode else None
            result = install(
                target, shortcuts=True, registry=True, gate=gate,
                progress=lambda value, message: self._events.put(
                    ("progress", (value, message))))
            self._events.put(("progress", (100, "安装完成，正在启动程序…")))
            self._events.put(("done", result))
        except Exception as exc:
            self._events.put(("error", str(exc)))

    def _poll_install_events(self) -> None:
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                value, message = payload
                self._progress_value = int(value)
                if self.progress is not None:
                    self.progress.configure(value=self._progress_value)
                if hasattr(self, "_progress_message"):
                    self._progress_message.configure(text=message)
                if hasattr(self, "_progress_percent"):
                    self._progress_percent.configure(text=f"{self._progress_value}%")
            elif kind == "done":
                self._install_completed(payload)
                return
            elif kind == "error":
                self._install_failed(str(payload))
                return
        if self._installing:
            self.root.after(50, self._poll_install_events)

    def _install_completed(self, result: dict) -> None:
        self._installing = False
        self._finished = True
        self._progress_value = 100
        self._success_page(result)

    def _install_failed(self, message: str) -> None:
        self._installing = False
        self._install_error = message
        if hasattr(self, "_progress_error"):
            self._progress_error.configure(text=f"安装失败：{message}")
        if hasattr(self, "_progress_message"):
            self._progress_message.configure(text="安装未完成", fg=ERR)
        if self.progress is not None:
            self.progress.configure(value=0)
        if hasattr(self, "_progress_percent"):
            self._progress_percent.configure(text="0%")
        row = self.tk.Frame(self.root, bg=BG)
        row.pack(anchor="w", padx=34)
        self.tk.Button(
            row, text="重试安装", command=self._do_install,
            bg=ACCENT, fg="#0B1020", activebackground="#7C99FF",
            relief="flat", bd=0, padx=22, pady=9,
            font=("Microsoft YaHei UI", 11, "bold")).pack(side="left")
        self.tk.Button(
            row, text="关闭", command=self.root.destroy,
            bg="#1A222D", fg=TEXT, activebackground="#253143",
            relief="flat", bd=0, padx=18, pady=9,
            font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(10, 0))

    def _launch_once(self, target: Path) -> bool:
        if self._launched:
            return True
        self._launched = True
        try:
            ok = launch(target)
        except Exception:
            ok = False
        if not ok:
            self._launched = False
        return ok

    def _auto_launch(self, result: dict) -> None:
        if not self._launch_once(Path(result["target"])):
            self.status.configure(text="程序启动失败，请点击“启动程序”或到安装目录手动打开。", fg=ERR)
            return
        if hasattr(self, "_start_button"):
            self._start_button.configure(state="disabled", text="程序已启动")
        # 启动成功后立即收起安装器，避免安装器与主程序两个窗口叠在一起。
        self.root.withdraw()
        self.root.after(400, self.root.destroy)

    def _manual_launch(self, target: Path) -> None:
        """手动点「启动程序」：成功启动后同样收起安装器，只留主程序窗口。"""
        if not self._launch_once(target):
            self.status.configure(text="程序启动失败，请到安装目录手动打开。", fg=ERR)
            return
        self.root.withdraw()
        self.root.after(400, self.root.destroy)

    def _success_page(self, result: dict) -> None:
        self._clear()
        activated = self.gate_mode == "permanent"
        shell = self.tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)
        self._brand_panel(shell, step=3)
        self.tk.Frame(shell, bg="#232C38", width=1).pack(side="left", fill="y")
        outer = self.tk.Frame(shell, bg=BG)
        outer.pack(side="left", fill="both", expand=True, padx=34, pady=28)
        self.tk.Label(outer, text="安装完成，正在启动程序…", bg=BG, fg=TEXT,
                      font=("Microsoft YaHei UI", 18, "bold")).pack(anchor="w", pady=(16, 4))
        self.status = self.tk.Label(outer, text=f"已安装到：{result['target']}", bg=BG, fg=MUTED,
                                    justify="left", wraplength=500,
                                    font=("Microsoft YaHei UI", 9))
        self.status.pack(anchor="w", pady=(0, 12))
        self.tk.Label(
            outer,
            text=("本机已永久激活，启动后直接进入软件。" if activated else
                  "安装验证已完成，首次启动会直接进入软件。\n"
                  "关闭软件后再次启动，需要重新输入验证码。\n"
                  "人脸合成模型已随安装包写入本机，无需联网下载；\n"
                  "基础分析 AI（Qwen3-VL-2B）与本地生成型大模型按需下载，不随包。"),
            bg=BG, fg=TEXT, justify="left", font=("Microsoft YaHei UI", 10)
        ).pack(anchor="w", pady=(0, 16))
        button_row = self.tk.Frame(outer, bg=BG)
        button_row.pack(anchor="w")
        self._start_button = self.tk.Button(
            button_row, text="启动程序",
            command=lambda: self._manual_launch(Path(result["target"])),
            bg=ACCENT, fg="#0B1020", activebackground="#7C99FF",
            relief="flat", bd=0, padx=22, pady=9,
            font=("Microsoft YaHei UI", 11, "bold"))
        self._start_button.pack(side="left")
        self.tk.Button(button_row, text="关闭", command=self.root.destroy,
                       bg="#1A222D", fg=TEXT, activebackground="#253143",
                       relief="flat", bd=0, padx=18, pady=9,
                       font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(10, 0))
        # 安装完成后自动启动程序；只允许启动一次，避免重复点开多个实例。
        self.root.after(250, lambda: self._auto_launch(result))

    def run(self) -> int:
        self.root.mainloop()
        return 0


def cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} 安装器")
    parser.add_argument("--code", help="TOTP 6 位验证码（自动化安装；仍需校验）")
    parser.add_argument("--target", help="安装目录")
    parser.add_argument("--no-shortcuts", action="store_true")
    parser.add_argument("--no-registry", action="store_true")
    parser.add_argument("--launch", action="store_true")
    parser.add_argument("--ui", action="store_true")
    args = parser.parse_args(argv)
    if not args.code:
        if not _acquire_single_instance():
            return 0
        return InstallerUI().run()
    mode = ""
    if licensing.normalize_activation_code(args.code) and licensing.verify_activation_code(args.code):
        mode = "permanent"
    elif licensing.verify_totp(args.code):
        mode = "totp"
    if not mode:
        locked, note = licensing.record_failure()
        print("GATE_LOCKED" if locked else "GATE_INVALID")
        print(note)
        return 2
    licensing.clear_failures()
    target = Path(args.target) if args.target else default_target()
    result = install(target, shortcuts=not args.no_shortcuts,
                     registry=not args.no_registry, gate=(mode, args.code))
    result["gate_mode"] = mode
    print(json.dumps(result, ensure_ascii=False))
    if args.launch:
        launch(Path(result["target"]))
    return 0


def main() -> int:
    return cli(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
