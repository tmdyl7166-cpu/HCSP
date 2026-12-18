"""Windows 子进程包装器：统一静默创建（不闪控制台窗口）。

所有向外启动外部程序（ffmpeg、nvidia-smi、powershell、Ollama 等）的代码
都应优先使用本模块的 run / Popen，避免在用户桌面上短暂弹出黑窗口。
"""
from __future__ import annotations

import os
import subprocess
import sys
from typing import Any, Sequence

# CREATE_NO_WINDOW：只在 Windows 下有效，非 Windows 平台置 0。
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def run(
    cmd: Sequence[str],
    *,
    capture_output: bool = False,
    text: bool = False,
    timeout: float | None = None,
    check: bool = False,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    creationflags: int | None = None,
    **kwargs: Any,
) -> subprocess.CompletedProcess:
    """与 subprocess.run 签名一致，Windows 下默认 CREATE_NO_WINDOW。"""
    flags = creationflags if creationflags is not None else _CREATE_NO_WINDOW
    return subprocess.run(
        list(cmd),
        capture_output=capture_output,
        text=text,
        timeout=timeout,
        check=check,
        cwd=cwd,
        env=env,
        creationflags=flags,
        **kwargs,
    )


def Popen(
    cmd: Sequence[str],
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    close_fds: bool = True,
    creationflags: int | None = None,
    **kwargs: Any,
) -> subprocess.Popen:
    """与 subprocess.Popen 签名一致，Windows 下默认 CREATE_NO_WINDOW。"""
    flags = creationflags if creationflags is not None else _CREATE_NO_WINDOW
    return subprocess.Popen(
        list(cmd),
        cwd=cwd,
        env=env,
        close_fds=close_fds,
        creationflags=flags,
        **kwargs,
    )