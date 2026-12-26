"""注册内置虚拟摄像头模块。

默认只注册当前用户（HKCU，无需管理员）。加 --all-users 时写机器级（HKLM），
适合需要让 Windows 上所有用户/所有桌面应用都能看到该设备的场景。

用法：
  .venv\\Scripts\\python.exe -m tools.install_virtualcam
  .venv\\Scripts\\python.exe -m tools.install_virtualcam --all-users
  .venv\\Scripts\\python.exe -m tools.install_virtualcam --uninstall
  .venv\\Scripts\\python.exe -m tools.install_virtualcam --uninstall --all-users
"""
from __future__ import annotations

import ctypes
import sys
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core.error_log import note_swallowed

from app.core.vcam import (CATEGORY_GUID, DEVICE_NAME, FILTER_GUID,  # noqa: E402
                           directshow_names, publish_default_format, registered)

DLL = ROOT / "vendor" / "obs-virtualcam" / "obs-virtualcam-module64.dll"
NAME = DEVICE_NAME
MERIT_USABLE = 0x800001  # MERIT_DO_NOT_USE + 1：低优先级但可被应用枚举/选择


def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _set(key, name: str, value, kind=winreg.REG_SZ) -> None:
    winreg.SetValueEx(key, name, 0, kind, value)


def _write(root: int, prefix: str) -> None:
    base = rf"{prefix}\CLSID\{FILTER_GUID}"
    with winreg.CreateKey(root, base) as k:
        _set(k, "", NAME)
    with winreg.CreateKey(root, base + r"\InprocServer32") as k:
        _set(k, "", str(DLL))
        _set(k, "ThreadingModel", "Both")

    inst = rf"{prefix}\CLSID\{CATEGORY_GUID}\Instance\{FILTER_GUID}"
    with winreg.CreateKey(root, inst) as k:
        _set(k, "", NAME)
        _set(k, "FriendlyName", NAME)
        _set(k, "CLSID", FILTER_GUID)
        _set(k, "Merit", MERIT_USABLE, winreg.REG_DWORD)


def install(all_users: bool = False) -> int:
    if not DLL.exists():
        print(f"[失败] 缺少虚拟摄像头模块：{DLL}")
        return 1
    if all_users and not _is_admin():
        print("[失败] 系统级注册需要管理员权限。请右键以管理员身份运行 PowerShell/终端后重试。")
        return 3

    if all_users:
        _write(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Classes")
        _delete_hkcu()
        print(r"[已注册] HKLM\SOFTWARE\Classes（本机所有用户）")
    else:
        _write(winreg.HKEY_CURRENT_USER, r"Software\Classes")
        print(r"[已注册] HKCU\Software\Classes（当前用户，无需管理员）")

    publish_default_format(1280, 720, 30)
    _print_format()

    ok = verify()
    if not ok and not all_users:
        print("[建议] 仍有应用看不到时，可用管理员权限执行：")
        print("       .venv\\Scripts\\python.exe -m tools.install_virtualcam --all-users")
    return 0 if ok else 2


def _print_format() -> None:
    from app.core.vcam import appdata_res_file
    try:
        print(f"[默认格式] {Path(appdata_res_file()).read_text(encoding='ascii').strip()}  (宽x高x100ns间隔)")
    except Exception as exc:
        note_swallowed('tools/install_virtualcam.py:87 _print_format', exc)


def _delete_hkcu() -> None:
    _delete_tree(winreg.HKEY_CURRENT_USER,
                 rf"Software\Classes\CLSID\{CATEGORY_GUID}\Instance\{FILTER_GUID}")
    _delete_tree(winreg.HKEY_CURRENT_USER, rf"Software\Classes\CLSID\{FILTER_GUID}")


def uninstall(all_users: bool = False) -> int:
    roots = [(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Classes")] if all_users else []
    roots.append((winreg.HKEY_CURRENT_USER, r"Software\Classes"))
    for root, prefix in roots:
        _delete_tree(root, rf"{prefix}\CLSID\{CATEGORY_GUID}\Instance\{FILTER_GUID}")
        _delete_tree(root, rf"{prefix}\CLSID\{FILTER_GUID}")
    print("[已卸载] " + ("HKLM + HKCU 注册项已删除" if all_users else "当前用户注册项已删除"))
    return 0


def _delete_tree(root: int, path: str) -> None:
    try:
        with winreg.OpenKey(root, path) as k:
            while True:
                try:
                    sub = winreg.EnumKey(k, 0)
                except OSError:
                    break
                _delete_tree(root, path + "\\" + sub)
    except OSError:
        return
    try:
        winreg.DeleteKey(root, path)
    except OSError as exc:
        note_swallowed('tools/install_virtualcam.py:120 _delete_tree', exc)


def verify() -> bool:
    ok, msg = registered()
    print(f"[自检] {msg}")
    if not ok:
        return False
    names = directshow_names()
    print(f"[枚举] DirectShow 摄像头列表：{names}")
    hit = any(NAME in n for n in names)
    print("[结果] " + (f"找到 {NAME}，桌面应用可枚举" if hit
                      else "未在列表中看到；请重启登录会话或改用 --all-users 再试"))
    return hit


if __name__ == "__main__":
    all_users = "--all-users" in sys.argv
    if "--uninstall" in sys.argv:
        raise SystemExit(uninstall(all_users))
    raise SystemExit(install(all_users))
