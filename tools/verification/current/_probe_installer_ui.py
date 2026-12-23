"""临时探针：安装器/卸载器 Tk 窗口能否正常构建、按钮是否完整可见。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from installer import app_installer, uninstaller  # noqa: E402


def check_installer() -> None:
    ui = app_installer.InstallerUI()
    # 100% / 125% / 150% 三档 Tk 缩放：重建授权页，确认底部按钮始终完整可见。
    for scaling in (1.333, 1.667, 2.0):
        ui.root.tk.call("tk", "scaling", scaling)
        ui._clear()
        ui._gate_page()
        ui.root.update_idletasks()
        ui.root.update()
        win_h = ui.root.winfo_height()
        btn = ui.verify_btn
        top = btn.winfo_rooty() - ui.root.winfo_rooty()
        bottom = top + btn.winfo_height()
        print(f"installer scaling={scaling:.3f} window={ui.root.winfo_width()}x{win_h} "
              f"verify_btn top={top} h={btn.winfo_height()} bottom={bottom} "
              f"visible={btn.winfo_ismapped()}")
        assert btn.winfo_ismapped(), f"验证并安装按钮未显示（scaling={scaling}）"
        assert bottom <= win_h, f"按钮被裁切：bottom={bottom} > window={win_h}（scaling={scaling}）"
        assert ui.install_entry.winfo_ismapped(), "验证码输入框未显示"
        assert ui.gate_hint.winfo_ismapped(), "动态码提示未显示"
    # 调试预览开关：只有显式设 HCSP_SHOW_TOTP_PREVIEW=1 才显示当前码。
    import os
    os.environ["HCSP_SHOW_TOTP_PREVIEW"] = "1"
    ui._clear()
    ui._gate_page()
    ui._refresh_gate_hint()
    ui.root.update_idletasks()
    ui.root.update()
    hint = str(ui.gate_hint.cget("text"))
    from app.core import licensing
    expected = licensing.current_totp()
    print(f"totp preview hint={hint}")
    assert expected in hint, f"动态码预览未显示当前码：{hint}"
    os.environ.pop("HCSP_SHOW_TOTP_PREVIEW", None)
    ui._clear()
    ui.root.destroy()
    print("PASS 安装器授权页按钮/输入框在 100%/125%/150% 缩放下完整可见")


def check_uninstaller() -> None:
    ui = uninstaller.UninstallUI(ROOT)
    ui.root.update_idletasks()
    ui.root.update()
    print(f"uninstaller window={ui.root.winfo_width()}x{ui.root.winfo_height()} "
          f"purge={ui.purge.get()}")
    ui.root.destroy()
    print("PASS 卸载器窗口可构建")


if __name__ == "__main__":
    check_installer()
    check_uninstaller()