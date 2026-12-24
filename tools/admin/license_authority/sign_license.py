"""管理端签发工具：为指定机器签发 Ed25519 离线许可证（新 9 字段协议）。

协议（与客户端 ``app/core/license`` 严格一致，禁止自行增减安全字段）：
- 安全字段 9 项：``format_version / product_id / license_id / key_id / machine_id /
  issued_at / license_type / features / sig_algo``；
- 规范化序列化：``json.dumps(..., ensure_ascii=False, separators=(",", ":"),
  sort_keys=True)``，UTF-8 编码（见 :mod:`app.core.license.models`）；
- 签名：Ed25519 私钥对规范化字节签名，十六进制 64 字节；
- 私钥只保存在本机 ``authority.priv``（gitignore 忽略），绝不写入许可证、日志或仓库。

安全边界：
- 本工具只在管理端环境运行，位于 ``tools/admin/``，不进入客户端打包清单；
- 客户端只持有信任锚公钥，验签公钥不从许可证载荷读取；
- 当前 9 字段协议**不含有效期字段**，过期控制不在本格式内，不在签发端增设旁路字段。

示例：
    python tools/admin/license_authority/sign_license.py \\
        --machine <machine_code> --license-id HCSP-0001 --out ./license.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path
from typing import Sequence

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa: E402

from app.core.license.models import (  # noqa: E402
    FORMAT_VERSION,
    PRODUCT_ID,
    LICENSE_TYPE_PERPETUAL,
    SIG_ALGO_ED25519,
    LicensePayload,
)
from keygen import load_private  # noqa: E402


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def make_payload(
    *,
    machine_id: str,
    license_id: str,
    features: Sequence[str],
    license_type: str = LICENSE_TYPE_PERPETUAL,
    issued_at: str | None = None,
    key_id: str = "HCSP-ED25519-001",
    product_id: str = PRODUCT_ID,
) -> LicensePayload:
    """构造未签名载荷（先做字段完整性/类型校验，再签名）。

    不允许留空安全字符串；features 必须为非空字符串列表。
    """
    machine_id = (machine_id or "").strip()
    license_id = (license_id or "").strip()
    key_id = (key_id or "").strip()
    product_id = (product_id or "").strip()
    license_type = (license_type or "").strip()
    issued_at = (issued_at or _now_iso()).strip()

    if not machine_id:
        raise ValueError("machine_id 不能为空")
    if not license_id:
        raise ValueError("license_id 不能为空")
    if not key_id:
        raise ValueError("key_id 不能为空")
    if not product_id:
        raise ValueError("product_id 不能为空")
    if not license_type:
        raise ValueError("license_type 不能为空")
    if not issued_at:
        raise ValueError("issued_at 不能为空")

    feature_list = [str(f).strip() for f in features]
    feature_list = [f for f in feature_list if f]
    if not feature_list:
        raise ValueError("features 不能为空（至少一个字符串能力项）")

    return LicensePayload(
        format_version=FORMAT_VERSION,
        product_id=product_id,
        license_id=license_id,
        key_id=key_id,
        machine_id=machine_id,
        issued_at=issued_at,
        license_type=license_type,
        features=sorted(feature_list),
        sig_algo=SIG_ALGO_ED25519,
    )


def sign_payload(payload: LicensePayload, priv: ed25519.Ed25519PrivateKey) -> None:
    """用私钥对规范化字节签名，写入 ``payload.signature``（hex 64 字节）。"""
    signature = priv.sign(payload.canonical_bytes())
    if len(signature) != 64:
        raise RuntimeError("Ed25519 签名长度异常（期望 64 字节）")
    payload.signature = signature.hex()


def verify_self(payload: LicensePayload, priv: ed25519.Ed25519PrivateKey) -> None:
    """签发前回验：用对应公钥重新验签，签名不一致即中止。"""
    public_key = priv.public_key()
    public_key.verify(bytes.fromhex(payload.signature), payload.canonical_bytes())


def issue_license(
    *,
    machine_id: str,
    license_id: str,
    features: Sequence[str],
    license_type: str = LICENSE_TYPE_PERPETUAL,
    issued_at: str | None = None,
    key_id: str = "HCSP-ED25519-001",
    product_id: str = PRODUCT_ID,
    priv: ed25519.Ed25519PrivateKey,
) -> dict:
    """生成完整可签发许可证字典（含签名）。"""
    payload = make_payload(
        machine_id=machine_id,
        license_id=license_id,
        features=features,
        license_type=license_type,
        issued_at=issued_at,
        key_id=key_id,
        product_id=product_id,
    )
    sign_payload(payload, priv)
    verify_self(payload, priv)
    return payload.to_dict()


def main() -> int:
    ap = argparse.ArgumentParser(description="签发 Ed25519 机器绑定离线许可证（新 9 字段协议）")
    ap.add_argument("--machine", required=True, help="目标机器指纹（device_identity.machine_id()）")
    ap.add_argument("--license-id", required=True, help="许可证编号（非空，唯一）")
    ap.add_argument("--features", default="swap", help="逗号分隔能力项，默认 swap")
    ap.add_argument("--license-type", default=LICENSE_TYPE_PERPETUAL)
    ap.add_argument("--issued-at", default=None, help="签发时间 ISO，默认当前时间")
    ap.add_argument("--key-id", default="HCSP-ED25519-001")
    ap.add_argument("--product-id", default=PRODUCT_ID)
    ap.add_argument("--out", required=True, help="许可证输出路径 license.json")
    args = ap.parse_args()

    features = [f for f in args.features.split(",") if f.strip()]
    priv = load_private()
    payload_dict = issue_license(
        machine_id=args.machine,
        license_id=args.license_id,
        features=features,
        license_type=args.license_type,
        issued_at=args.issued_at,
        key_id=args.key_id,
        product_id=args.product_id,
        priv=priv,
    )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(payload_dict, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    print("已签发：", out)
    print(json.dumps(payload_dict, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
