"""授权门面：供启动门禁与授权界面调用的统一入口。

- ``status()``：校验本机已保存的许可证；
- ``import_file(path)``：导入外部许可证文件，先验签与设备绑定，通过后才原子落盘；
- 非法 / 旧格式许可证不会被保存，也不会在客户端被重新签发。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from . import device_identity, storage, validator
from .models import LicenseFormatError, LicensePayload

_manager: Optional["LicenseManager"] = None


class LicenseManager:
    def __init__(self) -> None:
        self._cached: Optional[LicensePayload] = None

    # -- 内部辅助 ---------------------------------------------------------
    @staticmethod
    def _machine_id() -> str:
        return device_identity.machine_id()

    @staticmethod
    def _read_file(path: str | Path) -> str:
        return Path(path).read_text(encoding="utf-8")

    # -- 对外接口 ---------------------------------------------------------
    def status(self) -> tuple[bool, str, Optional[dict]]:
        payload, reason = storage.load()
        if payload is None:
            return False, reason, None
        ok, reason, info = validator.validate(payload, self._machine_id())
        if ok:
            self._cached = payload
        return ok, reason, info

    def inspect_file(self, path: str | Path) -> tuple[bool, str, Optional[dict]]:
        """只读校验外部许可证文件（不写入正式存储、不回退旧格式）。"""
        try:
            raw = self._read_file(path)
            from .models import parse

            payload = parse(raw)
        except OSError as exc:
            return False, f"许可证文件读取失败: {str(exc)[:80]}", None
        except LicenseFormatError as exc:
            return False, f"许可证被拒绝: {exc}", None
        return validator.validate(payload, self._machine_id())

    def import_file(self, path: str | Path) -> tuple[bool, str, Optional[dict]]:
        try:
            raw = self._read_file(path)
            from .models import parse

            payload = parse(raw)
        except OSError as exc:
            return False, f"许可证文件读取失败: {str(exc)[:80]}", None
        except LicenseFormatError as exc:
            return False, f"许可证被拒绝: {exc}", None

        ok, reason, info = validator.validate(payload, self._machine_id())
        if not ok:
            # 校验失败：不写入、不回退旧格式、不重签。
            return False, reason, info

        saved, save_msg = storage.save(payload)
        if not saved:
            return False, save_msg, info
        self._cached = payload
        return True, reason, info

    def current_info(self) -> Optional[dict]:
        if self._cached is None:
            ok, _, info = self.status()
            if not ok:
                return None
            return info
        return {
            "product_id": self._cached.product_id,
            "license_id": self._cached.license_id,
            "key_id": self._cached.key_id,
            "machine_id": self._cached.machine_id,
            "issued_at": self._cached.issued_at,
            "license_type": self._cached.license_type,
            "features": list(self._cached.features),
            "machine_match": True,
        }


def get_manager() -> LicenseManager:
    global _manager
    if _manager is None:
        _manager = LicenseManager()
    return _manager
