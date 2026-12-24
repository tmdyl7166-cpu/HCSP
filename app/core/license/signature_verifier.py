"""Ed25519 验签（客户端侧）。

- 只使用 :mod:`trust` 内嵌信任锚公钥；
- 签名固定为十六进制 64 字节（去掉 base64 兜底歧义）；
- 验签失败、公钥缺失、未知 key_id、签名长度错误一律拒绝。
"""
from __future__ import annotations

from . import trust
from .models import LicensePayload, SIG_ALGO_ED25519

try:
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from cryptography.exceptions import InvalidSignature

    _CRYPTO_OK = True
except ImportError:  # pragma: no cover - 依赖缺失环境
    _CRYPTO_OK = False
    InvalidSignature = Exception  # type: ignore[assignment,misc]


def verify(payload: LicensePayload) -> tuple[bool, str]:
    if not _CRYPTO_OK:
        return False, "Ed25519 验签需要 cryptography 包（当前未安装）"
    if payload.sig_algo != SIG_ALGO_ED25519:
        return False, f"不支持的签名算法: {payload.sig_algo}（新许可证必须使用 Ed25519）"

    public_key = trust.public_key_for(payload.key_id)
    if public_key is None:
        return False, f"未知或缺失的信任锚 key_id: {payload.key_id}"

    sig_hex = payload.signature.strip()
    try:
        signature = bytes.fromhex(sig_hex)
    except ValueError:
        return False, "签名不是合法十六进制"
    if len(signature) != 64:
        return False, "签名长度无效（期望 64 字节 Ed25519 签名）"

    try:
        key = ed25519.Ed25519PublicKey.from_public_bytes(public_key)
        key.verify(signature, payload.canonical_bytes())
    except InvalidSignature:
        return False, "Ed25519 签名验证失败：载荷被篡改或公钥不匹配"
    except Exception as exc:  # noqa: BLE001 - 验签异常统一转为拒绝
        return False, f"Ed25519 验签异常: {str(exc)[:80]}"
    return True, "Ed25519 签名验证通过"
