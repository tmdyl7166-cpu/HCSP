"""HCSP 跨端共享契约包。

仅放置数据契约、跨端协议与非敏感 Schema。
不放管理员账户、私钥或授权签发业务。
"""
from __future__ import annotations

__all__ = ["contracts"]

try:  # pragma: no cover - 依赖注入入口
    from . import contracts  # noqa: F401
except Exception:  # pragma: no cover
    contracts = None
