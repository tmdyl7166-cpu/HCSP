"""许可证载荷模型与确定性规范化序列化。

签名覆盖全部安全字段（``signature`` 本身除外）；序列化必须在签发端与
客户端之间逐字节一致，因此使用字段固定顺序、键排序、紧凑分隔符、UTF-8。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

FORMAT_VERSION = "1.0"
PRODUCT_ID = "HCSP-FACE-STUDIO"
LICENSE_TYPE_PERPETUAL = "perpetual"
SIG_ALGO_ED25519 = "ed25519"

#: 参与签名的安全字段（顺序固定，签发端与客户端共用）。
SAFE_FIELDS: tuple[str, ...] = (
    "format_version",
    "product_id",
    "license_id",
    "key_id",
    "machine_id",
    "issued_at",
    "license_type",
    "features",
    "sig_algo",
)


class LicenseFormatError(ValueError):
    """许可证载荷格式非法（缺字段、类型错误、版本未知等）。"""


@dataclass
class LicensePayload:
    format_version: str
    product_id: str
    license_id: str
    key_id: str
    machine_id: str
    issued_at: str
    license_type: str
    features: list[str]
    sig_algo: str
    signature: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "format_version": self.format_version,
            "product_id": self.product_id,
            "license_id": self.license_id,
            "key_id": self.key_id,
            "machine_id": self.machine_id,
            "issued_at": self.issued_at,
            "license_type": self.license_type,
            "features": sorted(self.features),
            "sig_algo": self.sig_algo,
            "signature": self.signature,
        }

    def signed_dict(self) -> dict[str, Any]:
        """参与签名的字段集合（不含 signature）。"""
        data = self.to_dict()
        data.pop("signature", None)
        return data

    def canonical_bytes(self) -> bytes:
        """确定性规范化序列化字节（签发与验签共用）。"""
        ordered = {k: self.signed_dict()[k] for k in SAFE_FIELDS}
        return json.dumps(
            ordered, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")


def _require_str(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise LicenseFormatError(f"缺少或非法字段: {key}")
    return value.strip()


def parse(raw: str | bytes) -> LicensePayload:
    """解析 JSON 文本为载荷；格式非法抛 :class:`LicenseFormatError`。"""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    raw = (raw or "").strip()
    if not raw:
        raise LicenseFormatError("许可证文件为空")
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise LicenseFormatError(f"许可证文件损坏（JSON 解析失败）: {exc}") from exc
    if not isinstance(data, dict):
        raise LicenseFormatError("许可证文件损坏（顶层不是对象）")

    features = data.get("features")
    if not isinstance(features, list) or not all(isinstance(f, str) for f in features):
        raise LicenseFormatError("缺少或非法字段: features（应为字符串数组）")

    return LicensePayload(
        format_version=_require_str(data, "format_version"),
        product_id=_require_str(data, "product_id"),
        license_id=_require_str(data, "license_id"),
        key_id=_require_str(data, "key_id"),
        machine_id=_require_str(data, "machine_id"),
        issued_at=_require_str(data, "issued_at"),
        license_type=_require_str(data, "license_type"),
        features=sorted(features),
        sig_algo=_require_str(data, "sig_algo"),
        signature=str(data.get("signature", "") or ""),
    )
