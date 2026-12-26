"""HTTPS 信任配置：保留系统证书存储，并追加随包的 Amazon Root CA 1。

干净的 Windows 机器可能尚未通过 Windows Update 拉取 Amazon Root CA 1，
直接调用 ``ssl.create_default_context()`` 访问 HuggingFace / AWS CloudFront
等下载源时会报 ``CERTIFICATE_VERIFY_FAILED``。

本模块使用 ``ssl.create_default_context()``（保留系统受信任根证书），
再通过 ``load_verify_locations(cadata=...)`` 追加随包的公开
``app/resources/certs/AmazonRootCA1.pem``。
"""
from __future__ import annotations

import ssl
import urllib.request
from functools import lru_cache
from pathlib import Path

from .paths import resource_path

AMAZON_ROOT_CA1_REL = ("certs", "AmazonRootCA1.pem")


def amazon_root_ca_path() -> Path:
    """随包的 Amazon Root CA 1 PEM 路径（兼容源码与 PyInstaller 打包运行）。"""
    return resource_path(*AMAZON_ROOT_CA1_REL)


def load_extra_ca_pem() -> str:
    """读取随包 PEM 文本；缺失或无法读取时返回空串。"""
    path = amazon_root_ca_path()
    try:
        text = path.read_text(encoding="ascii")
    except OSError:
        return ""
    except UnicodeDecodeError:
        return ""
    return text if "BEGIN CERTIFICATE" in text and "END CERTIFICATE" in text else ""


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    """创建并缓存 SSLContext：保留系统信任存储，并追加 Amazon Root CA 1。"""
    ctx = ssl.create_default_context()
    pem = load_extra_ca_pem()
    if pem:
        ctx.load_verify_locations(cadata=pem)
    return ctx


def https_handler() -> urllib.request.HTTPSHandler:
    """返回挂载了 ``ssl_context()`` 的 HTTPSHandler。"""
    return urllib.request.HTTPSHandler(context=ssl_context())


def build_opener(*handlers) -> urllib.request.OpenerDirector:
    """构造带随包 CA 信任的 ``urllib.request.OpenerDirector``。"""
    return urllib.request.build_opener(https_handler(), *handlers)


def urlopen(url, data=None, timeout=60, *, opener=None):
    """使用追加了 Amazon Root CA 1 的 SSLContext 发起请求。"""
    director = opener if opener is not None else build_opener()
    return director.open(url, data=data, timeout=timeout)
