"""许可证综合校验：格式版本、产品标识、设备绑定、字段完整性与签名。"""
from __future__ import annotations

from . import signature_verifier
from .models import (
    FORMAT_VERSION,
    PRODUCT_ID,
    SIG_ALGO_ED25519,
    LicensePayload,
)


def validate(
    payload: LicensePayload, expected_machine_id: str
) -> tuple[bool, str, dict]:
    """校验载荷；返回 (通过, 原因, 信息字典)。信息字典供界面展示。"""
    info = {
        "product_id": payload.product_id,
        "license_id": payload.license_id,
        "key_id": payload.key_id,
        "machine_id": payload.machine_id,
        "issued_at": payload.issued_at,
        "license_type": payload.license_type,
        "features": list(payload.features),
        "machine_match": payload.machine_id == expected_machine_id,
    }

    if payload.format_version != FORMAT_VERSION:
        return False, f"未知的许可证格式版本: {payload.format_version}", info
    if payload.product_id != PRODUCT_ID:
        return False, f"产品标识不匹配: {payload.product_id}", info
    if payload.sig_algo != SIG_ALGO_ED25519:
        return False, f"不支持的签名算法: {payload.sig_algo}（拒绝 HMAC/固定码/裸签）", info
    if not payload.signature:
        return False, "许可证缺少签名", info
    if payload.machine_id != expected_machine_id:
        return False, "设备标识不匹配：许可证不属于本机", info

    ok, reason = signature_verifier.verify(payload)
    if not ok:
        return False, reason, info
    return True, reason, info
