"""本地功能说明书：离线 HTML 的定位与打开。"""
from __future__ import annotations

import webbrowser
from pathlib import Path

from .paths import APP_ROOT, resource_path

MANUAL_NAME = "功能说明书.html"


def manual_path() -> Path:
    """优先使用打包资源；源码运行时回退到项目 docs 目录。"""
    packaged = resource_path(MANUAL_NAME)
    if packaged.exists():
        return packaged
    return APP_ROOT / "docs" / MANUAL_NAME


def open_manual() -> bool:
    path = manual_path()
    if not path.exists():
        return False
    try:
        webbrowser.open(path.as_uri(), new=1)
        return True
    except Exception:
        return False
