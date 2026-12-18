"""本机 Ollama 服务探测与拉起。

服务进程属于核心基础设施，不属于 AI 规划层；本模块是唯一允许启动
Ollama 进程的位置。模型下载、对话与云端分派仍由 ``app.ai.ollama_client``
负责。程序不捆绑 Ollama，也不会在这里下载或安装运行时。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import urllib.parse
import urllib.request

from .settings import settings

DEFAULT_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _default_base_url() -> str:
    try:
        return str(settings.get("ai_base_url", DEFAULT_URL) or DEFAULT_URL).rstrip("/")
    except Exception:
        return DEFAULT_URL


def is_local_service_ready(base: str | None = None, timeout: float = 3.0) -> bool:
    """只探测本机服务是否在线；与“有没有模型”分开判断。"""
    target = str(base or _default_base_url()).rstrip("/")
    try:
        request = urllib.request.Request(target + "/api/tags")
        with _LOCAL_OPENER.open(request, timeout=timeout) as response:
            return bool(response.status and response.status < 400)
    except Exception:
        return False


def _is_loopback(base: str | None) -> bool:
    try:
        host = (urllib.parse.urlparse(str(base or "")).hostname or "").lower()
    except Exception:
        return False
    return host in _LOCAL_HOSTS


def _ollama_executable() -> str:
    found = shutil.which("ollama")
    if found:
        return found
    candidates = []
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(os.path.join(local, "Programs", "Ollama", "ollama.exe"))
        candidates.append(r"C:\Program Files\Ollama\ollama.exe")
    else:
        candidates.append("/Applications/Ollama.app/Contents/Resources/ollama")
        candidates.append("/usr/local/bin/ollama")
        candidates.append("/usr/bin/ollama")
    for path in candidates:
        if os.path.isfile(path):
            return path
    return ""


def ensure_local_service(base: str | None = None, wait_seconds: float = 10.0) -> tuple[bool, str]:
    """本机服务没启动时尝试拉起 Ollama；不下载、不安装运行时本身。

    只对 127.0.0.1/localhost/::1 生效，避免把远程地址误当成本机服务。
    找不到官方运行时时返回可读提示，不伪造可用状态。
    """
    target = str(base or _default_base_url()).rstrip("/")
    if is_local_service_ready(target):
        return True, "本机模型服务已就绪"
    if not _is_loopback(target):
        return False, f"{target} 没有响应；请确认模型服务已启动"
    exe = _ollama_executable()
    if not exe:
        return False, "没有检测到本机模型运行时；请先安装 Ollama 后再安装模型"
    try:
        subprocess.Popen(
            [exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW)
    except Exception as exc:
        return False, f"本机模型服务启动失败：{exc}"
    deadline = time.monotonic() + max(2.0, float(wait_seconds))
    while time.monotonic() < deadline:
        if is_local_service_ready(target, timeout=1.5):
            return True, "本机模型服务已启动"
        time.sleep(0.5)
    return False, "本机模型服务没有在预期时间内启动；请重启程序后重试"
