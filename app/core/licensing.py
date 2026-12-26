"""授权兼容层（旧模块名）。

正式授权已统一到 :mod:`app.core.login_auth`（本地 TOTP + 固定激活码白名单 +
本地激活记录）。本模块仅保留安装器 / 历史脚本曾经调用的旧符号外壳，全部
委托给 `login_auth`，不再涉及 Ed25519 许可证。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple

from . import login_auth


# 兼容常量（旧安装器读取；口径与 login_auth 一致）。
TOTP_PERIOD = login_auth.TOTP_PERIOD
TOTP_DIGITS = login_auth.TOTP_DIGITS
MAX_FAILED_ATTEMPTS = 0
MAX_FAILURES = MAX_FAILED_ATTEMPTS
LOCKOUT_SECONDS = 0


# ---------------------------------------------------------------------------
# 对外兼容接口（全部委托 login_auth，不再涉及 Ed25519）
# ---------------------------------------------------------------------------
def license_status() -> Tuple[bool, str]:
    """当前本机授权状态：是否已持久化激活。"""
    ok = login_auth.has_persisted_activation()
    return ok, "已激活" if ok else "未激活"


def license_status_at(path: Optional[Path] = None) -> Tuple[bool, str]:
    """只读预检：与 license_status 口径一致（path 参数仅保留兼容，不单独校验文件）。"""
    return license_status()


def machine_code() -> str:
    """本机设备指纹（口径与 login_auth 激活记录一致）。"""
    from .paths import SETTINGS_DIR
    return str(SETTINGS_DIR / "activation.json")


def session_verified() -> bool:
    return login_auth.has_persisted_activation()


def mark_session_verified(*_args, **_kwargs) -> None:
    return None


def consume_first_run_pass(*_args, **_kwargs) -> bool:
    return False


def record_failure(*_args, **_kwargs) -> Tuple[bool, str]:
    return False, "验证失败，请重新输入"


def locked_seconds(*_args, **_kwargs) -> int:
    return 0


def clear_failures(*_args, **_kwargs) -> None:
    return None


def totp_seconds_left(*_args, **_kwargs) -> int:
    return login_auth.totp_seconds_left()


def current_totp(*_args, **_kwargs) -> str:
    return login_auth.current_totp()


def verify_totp(*_args, **_kwargs) -> bool:
    code = _args[0] if _args else ""
    return login_auth.verify_totp(code)


def normalize_activation_code(text: str) -> str:
    return login_auth.normalize_activation_code(text)


def verify_activation_code(*_args, **_kwargs) -> bool:
    code = _args[0] if _args else ""
    return login_auth.verify_activation_code(code)


def activate_at(*_args, **_kwargs) -> Tuple[bool, str]:
    """固定激活码或有效 TOTP 激活：校验通过后写入本地激活记录。"""
    code = _args[1] if len(_args) > 1 else ""
    ok = login_auth.persist_activation(code)
    return ok, "激活成功" if ok else "激活码无效"


def create_first_run_pass(*_args, **_kwargs) -> Tuple[bool, str]:
    return False, "一次性通行证已停用，请使用 TOTP 动态码或固定激活码"


def delete_license_at(*_args, **_kwargs) -> None:
    """清除本地激活记录。"""
    login_auth.clear_persisted_activation()


# 别名，供旧代码直接调用。
verify_login = login_auth.verify_login
has_persisted_activation = login_auth.has_persisted_activation
persist_activation = login_auth.persist_activation
clear_persisted_activation = login_auth.clear_persisted_activation
