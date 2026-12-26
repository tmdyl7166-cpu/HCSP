"""本地登录口令校验：谷歌动态验证码（TOTP）或固定激活码。

本模块为离线本地登录门禁，独立于 :mod:`app.core.license` Ed25519 信任包与
:mod:`app.core.licensing` 兼容外壳。

持久化口径：
- 固定激活码校验通过后写入本机激活记录，下次启动免输入；
- TOTP 动态码仅本次会话有效，不落盘，重启仍需重新获取。

安全边界（务必阅读）：
- TOTP 密钥与固定激活码都内嵌在随包分发的客户端中，具备解包能力者可以提取；
  登录窗不展示当前动态码、也不提供一键粘贴，但内嵌密钥本身仍可被反编译分析。
- 本机激活记录只是可被删除/篡改的本地标记，不构成密码学防逆向或防改包保护。
- 本门禁只用于阻挡随手使用，不构成密码学意义上的防逆向、防改包或防提取保护，
  也不能替代代码签名、加壳或服务端授权。
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import json
import os
import struct
import sys
import time
from typing import Final, FrozenSet

from .error_log import note_swallowed
from .paths import SETTINGS_DIR

# 谷歌动态验证码基于时间的密钥（Base32，RFC 4648）。
TOTP_SECRET_BASE32: Final[str] = "4DAJAZHSVOZM2IB6WW4RBYRLTTCOZ6YR"
TOTP_PERIOD: Final[int] = 30
TOTP_DIGITS: Final[int] = 6

# 内置固定激活码（任意一项均可通过登录）。比对时去空格/连字符、转大写。
_FIXED_CODES_RAW = (
    "80AC-69c1-22AA-3990-C4B2",
    "4CF6-AD0B-4f7a-C8Ad-F6B4",
    "ba5a-980C-2d3b-0d3a-A3CB",
    "A748-A5C8-FBc3-C05a-aC94",
    "B34E-bB6A-8cFe-8Ec0-8d36",
    "A4C9-35A0-aCBB-EADF-daBb",
    "dB04-4bbc-77b8-B308-3ea2",
    "78a1-6c06-F669-aA75-B7bf",
    "1C60-c7Fe-4bba-aDB9-Bd5f",
    "aAB5-40b4-104b-c11c-0aC7",
)


def _normalize(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum()).upper()


FIXED_ACTIVATION_CODES: Final[FrozenSet[str]] = frozenset(
    _normalize(code) for code in _FIXED_CODES_RAW
)


def normalize_activation_code(text: str) -> str:
    """规范化激活码：去除空格与连字符并转大写。"""
    return _normalize(text or "")


def _totp_key() -> bytes:
    return base64.b32decode(TOTP_SECRET_BASE32)


def _time_step() -> int:
    return int(time.time()) // TOTP_PERIOD


def totp_seconds_left() -> int:
    """当前 TOTP 时段还剩余的秒数。"""
    return TOTP_PERIOD - (int(time.time()) % TOTP_PERIOD)


def current_totp() -> str:
    """当前时段的 6 位动态验证码。"""
    return _totp_at(_time_step())


def _totp_at(step: int) -> str:
    key = _totp_key()
    msg = struct.pack(">Q", step)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    truncated = int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    return f"{truncated % 10 ** TOTP_DIGITS:0{TOTP_DIGITS}d}"


def verify_totp(code: str) -> bool:
    """校验 6 位动态验证码，容错前后各两个时段（±60 秒，对抗时钟偏差）。"""
    digits = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(digits) != TOTP_DIGITS:
        return False
    step = _time_step()
    for prior in (step - 2, step - 1, step, step + 1, step + 2):
        if hmac.compare_digest(_totp_at(prior), digits):
            return True
    return False


def _machine_guid() -> str | None:
    """读取 Windows 本机 MachineGuid；非 Windows 或读取失败返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography"
        ) as key:
            value, _ = winreg.QueryValueEx(key, "MachineGuid")
            return (value or "").strip()
    except Exception:
        return None


def _device_fingerprint() -> str:
    """当前设备指纹（MachineGuid 的 SHA256）；读不到时返回空串。"""
    guid = _machine_guid()
    if not guid:
        return ""
    return hashlib.sha256(guid.encode("utf-8")).hexdigest()


def verify_activation_code(code: str) -> bool:
    """校验固定激活码是否在内置白名单中。"""
    return normalize_activation_code(code) in FIXED_ACTIVATION_CODES


def verify_login(code: str) -> bool:
    """登录放行：动态验证码或固定激活码任意一项通过即可。"""
    if not code:
        return False
    return verify_totp(code) or verify_activation_code(code)


def _activation_path():
    """本机固定码激活记录文件路径；测试可经环境变量覆盖到临时目录。"""
    override = os.environ.get("HCSP_ACTIVATION_FILE", "").strip()
    if override:
        from pathlib import Path
        return Path(override)
    return SETTINGS_DIR / "activation.json"


def has_persisted_activation() -> bool:
    """检查本机持久化激活记录；损坏、未知格式、非白名单或设备不匹配一律拒绝。

    TOTP 动态码不落盘，因此记录只可能是固定码；旧版 totp 记录同样判失效。
    """
    try:
        raw = json.loads(_activation_path().read_text("utf-8"))
        if not isinstance(raw, dict):
            return False
        method = str(raw.get("method", ""))
        if method != "fixed":
            return False
        code = normalize_activation_code(str(raw.get("code", "")))
        if not code or not verify_activation_code(code):
            return False
        stored_device = str(raw.get("device", ""))
        current_device = _device_fingerprint()
        # 指纹读不到时两侧都为空才放行；任一非空即必须严格相等。
        if stored_device != current_device:
            return False
        return True
    except Exception:
        return False


def persist_activation(code: str) -> bool:
    """固定激活码校验通过后写入本机激活记录（含设备指纹）。

    TOTP 动态码不落盘：传入动态码一律不写记录，返回 False。
    """
    normalized = normalize_activation_code(code)
    if not verify_activation_code(normalized):
        return False
    data = {"code": normalized, "method": "fixed", "device": _device_fingerprint()}
    try:
        path = _activation_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        data["activated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(path)
    except Exception as exc:
        note_swallowed("app/core/login_auth.py:persist_activation", exc)
        return False
    return True


def clear_persisted_activation() -> None:
    """删除本机固定码激活记录（重置为下次启动需重新登录）。"""
    try:
        _activation_path().unlink(missing_ok=True)
    except Exception as exc:
        note_swallowed("app/core/login_auth.py:clear_persisted_activation", exc)
