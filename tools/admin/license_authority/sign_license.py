"""用管理端私钥签发机器绑定的离线许可证（license.json）。

签名材料：``v|product|machine|code_id|activated_at``（与客户端
``app/core/licensing._license_material`` 完全一致）。

示例：
    python tools/admin/license_authority/sign_license.py \
        --machine <machine_code> --code-id HCSP-001 --out ./license.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from keygen import load_private  # noqa: E402

SIG_FIELDS = ("v", "product", "machine", "code_id", "activated_at")


def material(payload: dict) -> bytes:
    return "|".join(str(payload.get(k, "")) for k in SIG_FIELDS).encode("utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--machine", required=True, help="目标机器码（licensing.machine_code()）")
    ap.add_argument("--code-id", default="HCSP-PERMANENT")
    ap.add_argument("--product", default="HCSP")
    ap.add_argument("--v", default="7.0.0")
    ap.add_argument("--activated-at", default=datetime.datetime.now().isoformat(timespec="seconds"))
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    payload = {
        "format_version": "1.0",
        "v": args.v,
        "product": args.product,
        "machine": args.machine,
        "code_id": args.code_id,
        "activated_at": args.activated_at,
        "sig_algo": "ed25519",
    }
    priv = load_private()
    payload["sig"] = priv.sign(material(payload)).hex()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("已签发：", out)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
