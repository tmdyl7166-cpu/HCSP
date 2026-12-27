"""安装生命周期：固定激活记录与卸载重装状态管理。

状态口径（标记文件内不存放任何验证码、TOTP 种子或固定激活码）：

- **正常运行 / 已固定激活**：由 :mod:`app.core.login_auth` 的 ``activation.json``
  持久化记录体现；
- **卸载待重装激活**：本机 LocalAppData 下的生命周期标记
  ``reinstall_required=true``。

卸载时（由安装器 ``UninstallRun`` 调用主程序 ``--uninstall-cleanup``）：

1. 清除固定激活记录；
2. 写入“重装必须使用固定激活码”的标记；
3. 保留 Projects / Outputs / 用户模型 / 普通设置 / 日志 / 备份等用户数据。

重装后：标记存在时门禁只接受固定激活码（TOTP 动态码不得代替）；固定激活成功后
清除该标记。正常关闭软件不会触发卸载状态。
"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

from . import login_auth
from .error_log import note_swallowed


def _marker_path() -> Path:
    """生命周期标记文件路径；测试可用 ``HCSP_LIFECYCLE_FILE`` 覆盖到临时目录。"""
    override = os.environ.get("HCSP_LIFECYCLE_FILE", "").strip()
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
    if base:
        return Path(base) / "HCSP" / "lifecycle.json"
    return Path.home() / ".hcsp" / "lifecycle.json"


def requires_fixed_after_reinstall() -> bool:
    """重装后是否必须使用固定激活码（标记存在且 reinstall_required 为真）。"""
    try:
        raw = json.loads(_marker_path().read_text("utf-8"))
        return bool(raw.get("reinstall_required"))
    except Exception:
        return False


def mark_uninstalled() -> None:
    """写入“已卸载、重装需重新固定激活”的生命周期标记。"""
    try:
        path = _marker_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "reinstall_required": True,
            "marked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(path)
    except Exception as exc:
        note_swallowed("app/core/install_lifecycle.mark_uninstalled", exc)


def clear_reinstall_requirement() -> None:
    """固定激活成功后清除“重装需固定激活”的限制标记。"""
    try:
        _marker_path().unlink(missing_ok=True)
    except Exception as exc:
        note_swallowed("app/core/install_lifecycle.clear_reinstall_requirement", exc)


def uninstall_cleanup() -> None:
    """卸载清理：仅清除固定激活记录并写入重装标记，不删除用户项目与成果数据。"""
    login_auth.clear_persisted_activation()
    mark_uninstalled()
    # 清理当前用户写入的虚拟摄像头 DirectShow 登记（不触碰 HKLM 机器级登记）；
    # 失败不阻断卸载，仅记录。
    try:
        from . import vcam
        vcam.unregister()
    except Exception as exc:
        note_swallowed("app/core/install_lifecycle.uninstall_cleanup:vcam", exc)
