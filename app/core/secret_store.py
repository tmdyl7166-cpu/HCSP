"""敏感配置存储：Windows 用 DPAPI 加密，避免 API Key 明文落盘。

设计：
- 只对当前 Windows 用户可解密；复制 Settings/app.json 到别的账户也解不开；
- 存储格式 ``dpapi:<base64>``；
- 非 Windows 或无 DPAPI 时明确失败，不偷偷用 Base64 冒充加密；
- 界面只显示掩码（如 ``sk-…abcd``），完整值只在请求瞬间解密。
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import os
import re
from typing import Optional

PREFIX = "dpapi:"

#: 形似密钥的片段（用于日志/错误文本脱敏，不参与任何鉴权逻辑）
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"), "sk-***"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{10,}\b"), "AIza***"),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1***"),
    (re.compile(r"(?i)([?&](?:key|api_key|access_token)=)[^&\s]+"), r"\1***"),
    (re.compile(r"(?i)(x-api-key\s*:\s*)[^\r\n]+"), r"\1***"),
    (re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|client[_-]?secret|password|token)\s*[:=]\s*['\"]?[^\s,'\";&]+"),
     r"\1=***"),
)


class SecretError(RuntimeError):
    pass


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _dpapi(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":
        raise SecretError("当前系统不支持 Windows DPAPI")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    blob_in, _keep = _blob(data)
    blob_out = _DATA_BLOB()
    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(blob_in), "HCSP", None, None, None, 0,
            ctypes.byref(blob_out))
    else:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0,
            ctypes.byref(blob_out))
    if not ok:
        raise SecretError("DPAPI 调用失败")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def protect(secret: str) -> str:
    """加密并返回可写入 JSON 的字符串；空串原样返回。"""
    text = str(secret or "")
    if not text:
        return ""
    if text.startswith(PREFIX):
        return text
    return PREFIX + base64.b64encode(_dpapi(text.encode("utf-8"), True)).decode("ascii")


def unprotect(value: str) -> str:
    """解密；空串返回空。格式不对抛 SecretError，调用方应拒绝使用。"""
    text = str(value or "")
    if not text:
        return ""
    if not text.startswith(PREFIX):
        raise SecretError("密钥不是加密格式，已拒绝使用；请在模型中心重新保存")
    try:
        raw = base64.b64decode(text[len(PREFIX):])
        return _dpapi(raw, False).decode("utf-8")
    except SecretError:
        raise
    except Exception as exc:
        raise SecretError(f"密钥解密失败：{exc}") from exc


def masked(secret: str, head: int = 3, tail: int = 4) -> str:
    text = str(secret or "")
    if not text:
        return "未设置"
    if len(text) <= head + tail:
        return "已设置（已隐藏）"
    return f"{text[:head]}…{text[-tail:]}"


def is_encrypted(value: str) -> bool:
    return str(value or "").startswith(PREFIX)


def safe_unprotect(value: str) -> str:
    try:
        return unprotect(value)
    except SecretError:
        return ""


def clear() -> None:
    """仅用于测试/用户主动清除，不写任何东西。"""
    return None


def redact_secrets(text: str) -> str:
    """把日志/错误文本里的密钥片段替换成掩码（写日志、写任务历史前调用）。"""
    value = str(text or "")
    if not value:
        return ""
    for pattern, repl in _SECRET_PATTERNS:
        value = pattern.sub(repl, value)
    return value
