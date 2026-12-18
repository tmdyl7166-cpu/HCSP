"""夜灵 AI Face Studio 卸载器：默认保留用户项目/模型，删除授权与程序文件。"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import licensing  # noqa: E402
from app.core.paths import APP_NAME, APP_VERSION  # noqa: E402

APP_EXE = "夜灵 AI Face Studio.exe"
UNINSTALL_EXE = "卸载.exe"
# 用户数据/大文件目录：仅在 --purge 时删除；默认卸载保留，重装后可继续使用
DATA_DIRS = ("Projects", "Models", "Outputs", "Cache", "Settings", "Backups", "Logs")
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\NightSpiritAIFaceStudio"
ACCENT = "#6C8BFF"
BG = "#0A0E14"
TEXT = "#E8EEF8"
MUTED = "#8B99AC"


def _known_folder(csidl: int) -> Path:
    import ctypes
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
    return Path(buf.value)


def shortcut_paths() -> list[Path]:
    result = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        result.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" /
                      "Programs" / f"{APP_NAME}.lnk")
    try:
        result.append(_known_folder(0x0010) / f"{APP_NAME}.lnk")
    except Exception:
        result.append(Path.home() / "Desktop" / f"{APP_NAME}.lnk")
    return result


def _delete_tree(key_path: str) -> None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS) as key:
            while True:
                try:
                    sub = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _delete_tree(key_path + "\\" + sub)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)
    except OSError:
        pass


def _remove(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _remove_vcam_registration() -> None:
    """清理内置虚拟摄像头的 HKCU 注册表项。

    与 `app/core/vcam.py` 的 `ensure_registered()` 对应：
    - Software\\Classes\\CLSID\\{FILTER_GUID}
    - Software\\Classes\\CLSID\\{CATEGORY_GUID}\\Instance\\{FILTER_GUID}
    """
    import winreg

    FILTER_GUID = "{A3FCE0F5-3493-419F-958A-ABA1250EC20B}"
    CATEGORY_GUID = "{860BB310-5D01-11D0-BD3B-00A0C911CE86}"

    keys = [
        rf"Software\\Classes\\CLSID\\{FILTER_GUID}",
        rf"Software\\Classes\\CLSID\\{CATEGORY_GUID}\\Instance\\{FILTER_GUID}",
    ]
    for key_path in keys:
        try:
            _delete_tree(key_path)
        except Exception:
            pass


def _schedule_cleanup(target: Path, purge: bool) -> None:
    """删除正在运行的卸载器自身；可选删除整个安装目录。

    用独立 PowerShell 进程延迟删除，而不是 cmd 批处理：安装目录可能含中文，
    批处理按 OEM/UTF-8 解析中文文件名容易失败；PowerShell 直接接收 Unicode 路径。
    """
    if not getattr(sys, "frozen", False):
        return
    exe = str(target / UNINSTALL_EXE).replace("'", "''")
    root = str(target).replace("'", "''")
    script = [
        "$ErrorActionPreference='SilentlyContinue'",
        "Start-Sleep -Seconds 5",
        f"$exe='{exe}'",
        "for($i=0;$i -lt 8;$i++){",
        "  if(-not (Test-Path -LiteralPath $exe)){break}",
        "  Remove-Item -LiteralPath $exe -Force -ErrorAction SilentlyContinue",
        "  Start-Sleep -Seconds 1",
        "}",
    ]
    if purge:
        script.append(f"Remove-Item -LiteralPath '{root}' -Recurse -Force -ErrorAction SilentlyContinue")
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    subprocess.Popen(
        [str(powershell), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
         "-Command", "; ".join(script)],
        close_fds=True,
        creationflags=0x08000000,
    )


def _registered_target() -> str:
    """读取卸载登记里的安装目录；不存在或读失败返回空串。"""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY) as key:
            value, _ = winreg.QueryValueEx(key, "InstallLocation")
            return str(value or "")
    except OSError:
        return ""


def _same_path(a: str | Path, b: str | Path) -> bool:
    try:
        return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(
            os.path.abspath(str(b)))
    except Exception:
        return False


def _is_inside(child: str | Path, parent: str | Path) -> bool:
    """child 是否位于 parent 之内（含相等）。用于路径归属与越界判断。"""
    try:
        child_n = os.path.normcase(os.path.abspath(str(child)))
        parent_n = os.path.normcase(os.path.abspath(str(parent)))
        return child_n == parent_n or child_n.startswith(parent_n + os.sep)
    except Exception:
        return False


def _protected_dirs() -> list[Path]:
    """不允许被卸载（也不允许其父目录被卸载）的系统/用户关键目录。"""
    out: list[Path] = []
    for env in ("USERPROFILE", "PUBLIC", "PROGRAMFILES", "PROGRAMFILES(X86)",
                "PROGRAMDATA", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
                "LOCALAPPDATA", "APPDATA"):
        value = os.environ.get(env) or ""
        if value.strip():
            out.append(Path(value))
    try:
        out.append(_known_folder(0x0010))  # 桌面
    except Exception:
        pass
    # 源码仓库与其父目录：禁止把开发目录当成安装目录卸载
    out.append(ROOT)
    out.append(ROOT.parent)
    unique: list[Path] = []
    for p in out:
        try:
            rp = p.expanduser().resolve()
        except Exception:
            continue
        if rp not in unique:
            unique.append(rp)
    return unique


def validate_target(target: Path, *, require_marker: bool = True) -> Path:
    """校验卸载目标，返回解析后的路径；不合法时抛 RuntimeError/FileNotFoundError。

    规则（P0-1）：
    1. 必须存在且是目录；
    2. 拒绝盘符根、用户主目录、系统目录、源码仓库，以及"包含"这些目录的父目录；
    3. 必须带本程序安装标记（`install.json` 或主程序 exe）；`install.json` 版本号非法也拒绝。
    """
    resolved = Path(target).expanduser().resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"安装目录不存在：{resolved}")
    if not resolved.is_dir():
        raise RuntimeError(f"卸载目标不是目录：{resolved}")
    if resolved.parent == resolved:
        raise RuntimeError(f"拒绝卸载盘符根目录：{resolved}")
    for protected in _protected_dirs():
        if _is_inside(protected, resolved):
            raise RuntimeError(f"拒绝卸载：目标目录包含受保护目录（{protected}）")
    if require_marker:
        marker = resolved / "install.json"
        if not (resolved / APP_EXE).exists() and not marker.exists():
            raise RuntimeError(
                "拒绝卸载：目标目录不是本程序安装目录（缺少 install.json 与主程序）")
        if marker.exists():
            try:
                info = json.loads(marker.read_text("utf-8"))
                version = str(info.get("version") or "")
                if not version:
                    raise ValueError("缺少 version")
            except Exception as exc:
                raise RuntimeError(f"拒绝卸载：install.json 无效（{exc}）") from exc
    return resolved


def _vcam_registration_paths() -> list[str]:
    """读取本机已注册的虚拟摄像头 DLL 路径（HKCU 优先，其次 HKLM）。"""
    import winreg

    FILTER_GUID = "{A3FCE0F5-3493-419F-958A-ABA1250EC20B}"
    out: list[str] = []
    for root, prefix in ((winreg.HKEY_CURRENT_USER, r"Software\Classes"),
                         (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Classes")):
        try:
            with winreg.OpenKey(
                    root, rf"{prefix}\CLSID\{FILTER_GUID}\InprocServer32") as key:
                value = str(winreg.QueryValueEx(key, "")[0] or "")
                if value:
                    out.append(value)
        except OSError:
            continue
    return out


def _remove_vcam_registration(target: Path | None = None) -> bool:
    """清理内置虚拟摄像头的 HKCU 注册表项，仅当注册指向本安装目录时执行。

    历史缺陷：无条件删除 CLSID，会连带删掉用户另外安装的 OBS 虚拟摄像头注册。
    现在先读取 InprocServer32 指向的 DLL；只有该路径位于待卸载目录内才删除。
    """
    if target is None:
        registered = _registered_target()
        if not registered:
            return False
        target = Path(registered)
    resolved = Path(target).expanduser().resolve()
    registered = _vcam_registration_paths()
    if not any(_is_inside(path, resolved) for path in registered):
        return False

    FILTER_GUID = "{A3FCE0F5-3493-419F-958A-ABA1250EC20B}"
    CATEGORY_GUID = "{860BB310-5D01-11D0-BD3B-00A0C911CE86}"
    keys = [
        rf"Software\Classes\CLSID\{FILTER_GUID}",
        rf"Software\Classes\CLSID\{CATEGORY_GUID}\Instance\{FILTER_GUID}",
    ]
    for key_path in keys:
        try:
            _delete_tree(key_path)
        except Exception:
            pass
    return True


def uninstall(target: Path, purge: bool = False, confirmed: bool = False) -> dict:
    """卸载指定安装目录。

    - ``purge=True`` 删除用户数据，必须同时 ``confirmed=True``（CLI 用 ``--yes``，
      界面在用户勾选并二次确认后传入），否则拒绝执行；
    - 目标目录必须是带安装标记的本程序安装目录，见 :func:`validate_target`。
    """
    target = validate_target(target)
    if purge and not confirmed:
        raise RuntimeError("删除用户数据需要二次确认：命令行请加 --yes，界面请勾选确认")

    # 只清理“属于本次目标目录”的全局登记与快捷方式。
    # 自测/自动化常用临时目录调用 uninstall()，若无条件删 HKCU 与桌面快捷方式，
    # 会误伤本机真实安装（历史测试已出现过该副作用）。
    owns_registration = _same_path(_registered_target(), target)

    # 授权文件必须最先删除，保证重装一定重新验证。
    licensing.delete_license_at(target)
    vcam_cleaned = _remove_vcam_registration(target)
    if owns_registration:
        _delete_tree(REG_KEY)
        for link in shortcut_paths():
            _remove(link)

    _remove(target / APP_EXE)
    _remove(target / UNINSTALL_EXE)
    _remove(target / "install.json")
    _remove(target / "vendor")
    _remove(target / "app")
    # onedir 打包形态的主程序依赖目录（onefile 包不存在该目录）
    _remove(target / "_internal")
    if purge:
        # 源码/非 frozen 模式不会走 PowerShell 延迟删除，这里同步清掉用户数据，
        # 保证 `uninstall --purge` 的语义与界面文案（删除全部用户数据）一致。
        for name in DATA_DIRS:
            _remove(target / name)
        _schedule_cleanup(target, True)
    else:
        _schedule_cleanup(target, False)
    return {"ok": True, "target": str(target), "purged": purge,
            "license_removed": True, "vcam_registration_removed": vcam_cleaned,
            "version": APP_VERSION}


class UninstallUI:
    def __init__(self, target: Path) -> None:
        import tkinter as tk
        self.tk = tk
        self.target = target
        # 必须先创建 Tk 根窗口，再创建 BooleanVar：PyInstaller onefile 下
        # 没有默认 root 时，tk.BooleanVar() 会抛 "Too early to create variable:
        # no default root window"，导致卸载器启动即崩。
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.update_idletasks()
        self.purge = tk.BooleanVar(master=self.root, value=False)
        self.root.deiconify()
        self.root.title(f"卸载 {APP_NAME}")
        self.root.configure(bg=BG)
        self.root.geometry("620x420")
        self.root.resizable(False, False)
        self._build()

    def _build(self) -> None:
        tk = self.tk
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=28, pady=24)
        tk.Label(outer, text=f"卸载 {APP_NAME}", bg=BG, fg=TEXT,
                 font=("Microsoft YaHei UI", 18, "bold")).pack(anchor="w")
        tk.Label(outer, text=f"安装目录：{self.target}", bg=BG, fg=MUTED,
                 wraplength=540, justify="left",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(6, 14))
        tk.Label(outer, text="将删除本机授权文件、程序文件、快捷方式和卸载登记。\n"
                            "默认保留 Projects、Models、Outputs 等用户数据。",
                 bg=BG, fg=TEXT, justify="left",
                 font=("Microsoft YaHei UI", 10)).pack(anchor="w")
        tk.Checkbutton(outer, text="同时删除全部用户项目、模型与输出（不可恢复）",
                       variable=self.purge, bg=BG, fg=MUTED, selectcolor=BG,
                       activebackground=BG, activeforeground=TEXT,
                       font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(16, 0))
        self.purge_hint = tk.Label(
            outer, text="", bg=BG, fg="#F87171", justify="left", wraplength=540,
            font=("Microsoft YaHei UI", 8))
        self.purge_hint.pack(anchor="w", pady=(4, 0))
        self.purge.trace_add("write", lambda *_: self._refresh_purge_hint())
        self._refresh_purge_hint()
        self.status = tk.Label(outer, text="", bg=BG, fg=MUTED, justify="left",
                               font=("Microsoft YaHei UI", 9))
        self.status.pack(anchor="w", pady=(12, 0))
        row = tk.Frame(outer, bg=BG)
        row.pack(side="bottom", fill="x", pady=(16, 0))
        tk.Button(row, text="取消", command=self.root.destroy, bg="#1A222D", fg=TEXT,
                  relief="flat", bd=0, padx=18, pady=9).pack(side="right")
        tk.Button(row, text="确认卸载", command=self._do, bg="#F87171", fg="#1A0B0B",
                  relief="flat", bd=0, padx=18, pady=9,
                  font=("Microsoft YaHei UI", 10, "bold")).pack(side="right", padx=(0, 8))

    def _refresh_purge_hint(self) -> None:
        """勾选“同时删除用户数据”时，列出将被删除的完整路径清单。"""
        if self.purge.get():
            paths = [str(self.target / name) for name in DATA_DIRS]
            self.purge_hint.configure(
                text="将同时删除以下目录：\n" + "\n".join(paths))
        else:
            self.purge_hint.configure(text="")

    def _do(self) -> None:
        purge = bool(self.purge.get())
        if purge:
            from tkinter import messagebox
            detail = "\n".join(str(self.target / name) for name in DATA_DIRS)
            if not messagebox.askyesno(
                    f"彻底卸载 {APP_NAME}",
                    "以下用户数据将被永久删除（不可恢复）：\n\n" + detail +
                    f"\n\n安装目录：{self.target}\n\n确认继续？",
                    parent=self.root):
                return
        try:
            uninstall(self.target, purge, confirmed=True)
        except Exception as exc:
            self.status.configure(text=f"卸载失败：{exc}", fg="#F87171")
            return
        self.status.configure(text="卸载完成。授权文件已删除，重新安装必须重新验证。", fg=TEXT)
        self.root.after(1200, self.root.destroy)

    def run(self) -> int:
        self.root.mainloop()
        return 0


def default_target() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    local = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(local) / "NightSpiritAIFaceStudio"


def cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=f"卸载 {APP_NAME}")
    parser.add_argument("--target", help="安装目录")
    parser.add_argument("--purge", action="store_true", help="同时删除全部用户数据")
    parser.add_argument("--yes", action="store_true",
                        help="与 --purge 搭配，确认删除用户数据（无交互）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只校验目标目录，不执行任何删除")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    target = Path(args.target) if args.target else default_target()
    if args.dry_run:
        try:
            resolved = validate_target(target)
        except Exception as exc:
            print(f"REJECTED: {exc}")
            return 3
        print(json.dumps({"ok": True, "target": str(resolved),
                          "purge_requested": bool(args.purge)}, ensure_ascii=False))
        return 0
    if args.quiet:
        try:
            result = uninstall(target, args.purge, confirmed=bool(args.yes))
        except Exception as exc:
            print(f"REJECTED: {exc}")
            return 3
        print(json.dumps(result, ensure_ascii=False))
        return 0
    return UninstallUI(target).run()


if __name__ == "__main__":
    raise SystemExit(cli(sys.argv[1:]))
