"""本机设备指纹（离线稳定标识）。

仅用于离线许可证绑定，不采集磁盘序列号、MAC 等强隐私标识。
指纹口径与旧版 ``app.core.licensing.machine_code`` 保持兼容：
优先 HKLM MachineGuid，取不到时回退主机名 + CPU 型号，SHA-256 截断 32 位十六进制。
"""
from __future__ import annotations

import hashlib
import platform


def machine_id() -> str:
    """返回本机稳定设备标识（32 位十六进制）。"""
    raw = ""
    try:  # pragma: no cover - 仅 Windows 注册表可用
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography"
        ) as key:
            raw, _ = winreg.QueryValueEx(key, "MachineGuid")
    except Exception:
        raw = ""
    raw = f"{raw or ''}|{platform.node()}|{platform.processor() or ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
