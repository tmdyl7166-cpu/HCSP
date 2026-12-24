"""授权兼容层（旧模块名）。

主程序、界面与正式授权判断已迁移到 :mod:`app.core.license` 信任包（Ed25519）。
本模块仅保留安装器 / 历史脚本曾经调用的旧符号外壳，避免导入与打补丁报错；
**旧的 TOTP、固定激活码、fixed_code 本地签发、会话标记、一次性通行证信任路径
已全部下线**，这些函数一律返回“不通过 / 空操作”，不再内嵌或比对任何秘密。

新授权链路：
- 校验本机已保存许可证：``get_manager().status()``
- 导入外部许可证：``get_manager().import_file(path)``
- 只读预检：``get_manager().inspect_file(path)``
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple

from .license import device_identity, get_manager, storage

# 兼容常量（旧安装器读取；不再用于任何放行判断）。
TOTP_PERIOD = 30
TOTP_DIGITS = 6
MAX_FAILED_ATTEMPTS = 0
MAX_FAILURES = MAX_FAILED_ATTEMPTS
LOCKOUT_SECONDS = 0


# ---------------------------------------------------------------------------
# 对外兼容接口（委托新信任包）
# ---------------------------------------------------------------------------
def license_status() -> Tuple[bool, str]:
    """当前本机正式许可证授权状态（委托新信任包）。"""
    ok, reason, _info = get_manager().status()
    return ok, reason


def license_status_at(path: Optional[Path] = None) -> Tuple[bool, str]:
    """只读预检指定许可证文件（不落盘、不回退旧格式）。"""
    ok, reason, _info = get_manager().inspect_file(path)
    return ok, reason


def machine_code() -> str:
    """本机设备指纹（口径与新包一致）。"""
    return device_identity.machine_id()


# ---------------------------------------------------------------------------
# 已下线的旧信任路径：保留签名避免安装器导入/打补丁报错，一律拒绝或空操作。
# ---------------------------------------------------------------------------
def session_verified() -> bool:
    return False


def mark_session_verified(*_args, **_kwargs) -> None:
    return None


def consume_first_run_pass(*_args, **_kwargs) -> bool:
    return False


def record_failure(*_args, **_kwargs) -> Tuple[bool, str]:
    return False, "本地旧验证已停用，请导入管理端签发的许可证"


def locked_seconds(*_args, **_kwargs) -> int:
    return 0


def clear_failures(*_args, **_kwargs) -> None:
    return None


def totp_seconds_left(*_args, **_kwargs) -> int:
    return 0


def current_totp(*_args, **_kwargs) -> str:
    return ""


def verify_totp(*_args, **_kwargs) -> bool:
    # 旧客户端 TOTP 校验已下线；TOTP 身份验证归管理端。
    return False


def normalize_activation_code(text: str) -> str:
    return ""


def verify_activation_code(*_args, **_kwargs) -> bool:
    # 旧客户端固定激活码校验已下线；激活由管理端签发许可证完成。
    return False


def activate_at(*_args, **_kwargs) -> Tuple[bool, str]:
    # 客户端不得本地签发永久授权记录。
    return False, "本地固定码签发已停用，请导入管理端签发的 Ed25519 许可证"


def create_first_run_pass(*_args, **_kwargs) -> Tuple[bool, str]:
    # 一次性通行证已停用。
    return False, "一次性通行证已停用，请导入管理端签发的许可证"


def delete_license_at(*_args, **_kwargs) -> None:
    """卸载/重装时清除本机正式许可证（委托新包持久化层）。"""
    storage.remove()
