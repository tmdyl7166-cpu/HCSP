"""客户端内嵌公钥信任锚（仅公钥，无私钥）。

``key_id`` 用于识别使用哪一枚信任锚公钥；轮换密钥对时新增条目并发布完整更新包，
旧条目在确认下线后移除。公钥绝不由许可证载荷提供。
"""
from __future__ import annotations

#: key_id -> Ed25519 公钥（32 字节，十六进制）。对应私钥只保存在独立管理端环境。
TRUSTED_PUBLIC_KEYS: dict[str, str] = {
    "HCSP-ED25519-001": (
        "ca1408056df076c5620ae237b3d42115d06864a72a84fca92d3269917cb32375"
    ),
}


def known_key_ids() -> tuple[str, ...]:
    return tuple(TRUSTED_PUBLIC_KEYS.keys())


def public_key_for(key_id: str) -> bytes | None:
    """返回指定 key_id 的信任锚公钥；未知 key_id 返回 None。"""
    hex_key = TRUSTED_PUBLIC_KEYS.get(key_id)
    if not hex_key:
        return None
    try:
        raw = bytes.fromhex(hex_key)
    except ValueError:
        return None
    return raw if len(raw) == 32 else None
