"""许可证持久化：原子写入、备份、损坏拒绝与迁移边界。

- 正式路径：``%APPDATA%\\HCSP\\license\\license.json``；
- 测试可通过环境变量 ``HCSP_LICENSE_FILE`` 指向隔离文件，不触碰真实用户目录；
- 写入采用同目录临时文件 + ``os.replace`` 原子替换；
- 写入前把旧文件备份为 ``license.json.bak``；
- 读取到损坏/空文件一律拒绝，不自动重建、不就地升级旧格式。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from . import models
from .models import LicensePayload, LicenseFormatError
from ..error_log import note_swallowed


def license_path() -> Path:
    override = os.environ.get("HCSP_LICENSE_FILE", "").strip()
    if override:
        return Path(override)
    from app.core.paths import LICENSE_JSON_PATH

    if str(LICENSE_JSON_PATH):
        return Path(LICENSE_JSON_PATH)
    # 无 APPDATA（非 Windows 测试）时回退到用户目录下的隔离位置。
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "HCSP" / "license" / "license.json"


def backup_path() -> Path:
    return license_path().with_suffix(".json.bak")


def load() -> tuple[LicensePayload | None, str]:
    target = license_path()
    if not target.exists():
        return None, "未检测到许可证"
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"读取许可证失败: {str(exc)[:80]}"
    try:
        return models.parse(raw), "许可证读取成功"
    except LicenseFormatError as exc:
        return None, f"许可证被拒绝: {exc}"


def save(payload: LicensePayload) -> tuple[bool, str]:
    target = license_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    # 备份既有许可证（仅保留最近一份），写入失败可回滚。
    if target.exists():
        try:
            target.replace(backup_path())
        except OSError as exc:
            note_swallowed("app/core/license.storage.backup", exc, level="warning")

    payload_text = json.dumps(
        payload.to_dict(), ensure_ascii=False, indent=2, sort_keys=True
    )
    tmp_fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=".license-", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            fh.write(payload_text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except OSError as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError as cleanup_exc:
            note_swallowed("app/core/license.storage.tmp_cleanup", cleanup_exc, level="warning")
        return False, f"许可证写入失败: {str(exc)[:80]}"
    return True, "许可证已安全保存"


def remove() -> None:
    target = license_path()
    target.unlink(missing_ok=True)
    backup_path().unlink(missing_ok=True)
