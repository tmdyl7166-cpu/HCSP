"""第三阶段后端授权链路实测探针（临时目录 + 备份 app.json，结束还原）。"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
EVID = ROOT / "validation" / "evidence" / "stage3_authorization_2026-12-24"
EVID.mkdir(parents=True, exist_ok=True)

from app.core import licensing, auth_config  # noqa
from app.core.settings import settings  # noqa
from app.core.paths import SETTINGS_FILE  # noqa

report: dict = {"symbols": {}, "cases": {}, "totp": {}, "lockout": {}, "notes": []}

EXPECTED = ["MAX_FAILURES", "TOTP_DIGITS", "current_totp", "verify_totp",
            "normalize_activation_code", "verify_activation_code", "activate_at",
            "create_first_run_pass", "delete_license_at", "license_status_at",
            "record_failure", "locked_seconds", "clear_failures", "machine_code",
            "mark_session_verified", "consume_first_run_pass", "license_status"]
for s in EXPECTED:
    report["symbols"][s] = hasattr(licensing, s)

mc = licensing.machine_code()
report["machine_code"] = mc

# 管理端私钥签发一张本机许可证
sys.path.insert(0, str(ROOT / "tools" / "admin" / "license_authority"))
from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa
priv = ed25519.Ed25519PrivateKey.from_private_bytes(
    bytes.fromhex((ROOT / "tools/admin/license_authority/authority.priv").read_text().strip()))

def sign(payload):
    payload["sig"] = priv.sign(licensing._license_material(payload)).hex()
    return payload

BASE = {
    "format_version": "1.0", "v": "7.0.0", "product": "HCSP",
    "machine": mc, "code_id": "C001", "activated_at": "2026-12-24T00:00:00",
    "sig_algo": "ed25519",
}

tmp = Path(tempfile.mkdtemp(prefix="hcsp_lic2_"))

def case(name, payload, raw=None):
    p = tmp / f"{name}.json"
    p.write_text(raw if raw is not None else json.dumps(payload), encoding="utf-8")
    ok, msg = licensing.license_status_at(p)
    report["cases"][name] = {"ok": bool(ok), "msg": msg}

# 合法签名许可证
case("valid_signed", sign(dict(BASE)))
# 篡改字段
for field in ("product", "machine", "code_id", "activated_at", "v"):
    t = sign(dict(BASE))
    t[field] = "OTHER" if field != "machine" else "OTHER-PC"
    case(f"tampered_{field}", t)
# 错误签名
bad = sign(dict(BASE)); bad["sig"] = "11" * 64
case("wrong_signature", bad)
# 伪造者自带公钥
forged_pub = ed25519.Ed25519PrivateKey.generate().public_key().public_bytes_raw()
forged = sign(dict(BASE)); forged["ed25519_pubkey"] = forged_pub.hex()
case("forged_pubkey_ignored", forged)
# 伪造者自带密钥对（自己公钥 + 自己签名），必须被信任锚拒绝
attacker = ed25519.Ed25519PrivateKey.generate()
atk = dict(BASE); atk["ed25519_pubkey"] = attacker.public_key().public_bytes_raw().hex()
atk["sig"] = attacker.sign(licensing._license_material(atk)).hex()
case("attacker_own_keypair", atk)
# HMAC 旁路
case("hmac_rejected", {**BASE, "sig_algo": "hmac", "sig": "00"})
# 未知算法
case("unknown_algo", {**BASE, "sig_algo": "plain", "sig": "00"})
# 缺字段
case("missing_field", {**BASE, "code_id": ""})
# 机器码不符
other = sign(dict(BASE, machine="OTHER-PC"))
case("machine_mismatch", other)
# 固定激活码记录
import hashlib, re
CODE = "ba5a-980C-2d3b-0d3a-A3CB"
norm = licensing.normalize_activation_code(CODE)
fixed = {"format_version": "1.0", "v": "7.0.0", "product": "HCSP", "machine": mc,
         "code_id": norm[:8], "activated_at": "2026-12-24T00:00:00",
         "sig_algo": "fixed_code",
         "code_hash": hashlib.sha256(norm.encode()).hexdigest()}
case("fixed_code_record", fixed)
case("fixed_code_bad_hash", {**fixed, "code_hash": "00" * 32})

# TOTP
report["totp"]["seed_len"] = len(auth_config.get_totp_secret_base32())
good = licensing.current_totp()
report["totp"]["current_valid"] = licensing.verify_totp(good)
report["totp"]["wrong_code"] = not licensing.verify_totp("000000")
report["totp"]["bad_format"] = not licensing.verify_totp("ABCDEF")
report["totp"]["current_code_sample"] = good  # 仅本机探针，不写入交付文档
# 过期窗口（2 个周期前）
old = licensing._hotp(licensing._totp_secret_key(), int(time.time()) // 30 - 5)
report["totp"]["old_window_rejected"] = not licensing.verify_totp(old, window=1)

# 固定码归一化与校验
report["activation_codes"] = {
    "normalize_ok": licensing.normalize_activation_code(CODE) == "BA5A980C2D3B0D3AA3CB",
    "verify_valid": licensing.verify_activation_code(CODE),
    "verify_lowercase": licensing.verify_activation_code(CODE.lower()),
    "verify_wrong": not licensing.verify_activation_code("ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZZZ"),
    "verify_bad_format": not licensing.verify_activation_code("12345"),
}

# 锁定流程（备份 app.json）
settings_file = SETTINGS_FILE
backup = settings_file.read_bytes() if settings_file.exists() else None
try:
    settings.set("license_fail_count", 0); settings.set("license_locked_until", 0); settings.save()
    seq = []
    locked = False
    for i in range(6):
        locked, note = licensing.record_failure()
        seq.append({"n": i + 1, "locked": locked, "note": note,
                    "left": licensing.locked_seconds(),
                    "count": settings.get("license_fail_count", 0)})
    report["lockout"]["sequence"] = seq
    report["lockout"]["locked_at_5"] = seq[4]["locked"]
    report["lockout"]["left_positive"] = seq[4]["left"] > 0
    report["lockout"]["threshold"] = licensing.MAX_FAILED_ATTEMPTS
    report["lockout"]["lockout_seconds"] = licensing.LOCKOUT_SECONDS
    licensing.clear_failures()
    report["lockout"]["after_clear"] = licensing.locked_seconds() == 0
finally:
    if backup is not None:
        settings_file.write_bytes(backup)
    elif settings_file.exists():
        settings_file.unlink()

# 安装器导入是否可加载
try:
    from installer import app_installer  # noqa
    report["installer_import"] = {"ok": True}
except Exception as exc:
    report["installer_import"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

shutil.rmtree(tmp, ignore_errors=True)
# 不落盘当前动态码到证据
report["totp"].pop("current_code_sample", None)
(EVID / "license_backend_probe.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({k: v for k, v in report.items() if k != "totp"}, ensure_ascii=False, indent=2))
print("TOTP:", {k: v for k, v in report["totp"].items() if k != "current_code_sample"})
