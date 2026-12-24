"""第三阶段：授权系统只读取证探针（不修改授权状态；锁计数测试后还原 app.json）。"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
EVID = ROOT / "validation" / "evidence" / "stage3_authorization_2026-12-24"
EVID.mkdir(parents=True, exist_ok=True)

report: dict = {"symbols": {}, "format_layer": {}, "ed25519": {}, "totp": {},
                "lockout": {}, "installer_import": {}, "notes": []}

# 1. licensing 公共符号清单（安装器/对话框引用）
from app.core import licensing, auth_config

EXPECTED = ["MAX_FAILURES", "TOTP_DIGITS", "current_totp", "verify_totp",
            "normalize_activation_code", "verify_activation_code", "activate_at",
            "create_first_run_pass", "delete_license_at", "license_status_at",
            "_unprotect", "record_failure", "locked_seconds", "clear_failures",
            "mark_session_verified", "consume_first_run_pass", "license_status"]
for sym in EXPECTED:
    report["symbols"][sym] = hasattr(licensing, sym)

# 2. 安装器导入是否能过（line 34: MAX_FAILURES = licensing.MAX_FAILURES）
try:
    from installer import app_installer  # noqa
    report["installer_import"]["ok"] = True
except Exception as exc:
    report["installer_import"]["ok"] = False
    report["installer_import"]["error"] = f"{type(exc).__name__}: {exc}"

# 3. 格式层绕过探针：在临时目录构造各类 license JSON，走 _read_license
tmp = Path(tempfile.mkdtemp(prefix="hcsp_lic_probe_"))
PAYLOAD_GOOD = {
    "format_version": "1.0", "v": "7.0.0", "product": "HCSP",
    "machine": "TEST-MACHINE", "code_id": "C001", "activated_at": "2026-12-24",
    "sig_algo": "ed25519", "sig": "00" * 64, "ed25519_pubkey": "00" * 32,
}

def write_case(name: str, payload, raw_text=None):
    p = tmp / f"{name}.json"
    p.write_text(raw_text if raw_text is not None else json.dumps(payload), encoding="utf-8")
    ok, msg = licensing._read_license(p)
    report["format_layer"][name] = {"ok": bool(ok), "msg": msg}

write_case("no_file", None, raw_text=None) if False else None
# 文件不存在
missing = tmp / "missing.json"
report["format_layer"]["no_file"] = {"ok": False, "msg": licensing._read_license(missing)[1]}
write_case("malformed_json", None, raw_text="{not json")
write_case("top_level_array", None, raw_text="[1,2,3]")
write_case("missing_field", {**PAYLOAD_GOOD, "code_id": ""})
write_case("unknown_format_version", {**PAYLOAD_GOOD, "format_version": "9.9"})
write_case("unknown_sig_algo", {**PAYLOAD_GOOD, "sig_algo": "plain"})
write_case("hmac_no_history_tag", {**PAYLOAD_GOOD, "sig_algo": "hmac"})
write_case("forged_self_signed", PAYLOAD_GOOD)  # 自嵌公钥+伪造签名，格式层是否放行

# 4. Ed25519 密码学探针（真实密钥对）
try:
    from cryptography.hazmat.primitives.asymmetric import ed25519
    priv = ed25519.Ed25519PrivateKey.generate()
    pub = priv.public_key().public_bytes_raw()
    material_fields = ("v", "product", "machine", "code_id", "activated_at")

    def sign(payload):
        material = "|".join(str(payload.get(k, "")) for k in material_fields)
        return priv.sign(material.encode("utf-8")).hex()

    base = dict(PAYLOAD_GOOD)
    base["ed25519_pubkey"] = pub.hex()
    base["sig"] = sign(base)

    def ed_case(name, payload):
        ok, msg = licensing._ed25519_verify(payload, public_key_bytes=pub)
        report["ed25519"][name] = {"ok": bool(ok), "msg": msg}

    ed_case("valid_signature", base)
    tampered = dict(base); tampered["product"] = "FORGED"
    ed_case("tampered_product", tampered)
    tampered = dict(base); tampered["machine"] = "OTHER-PC"
    ed_case("tampered_machine", tampered)
    tampered = dict(base); tampered["activated_at"] = "2030-01-01"
    ed_case("tampered_activated_at", tampered)
    tampered = dict(base); tampered["code_id"] = "C999"
    ed_case("tampered_code_id", tampered)
    tampered = dict(base); tampered["v"] = "9.9.9"
    ed_case("tampered_v", tampered)
    wrong = dict(base); wrong["sig"] = "11" * 64
    ed_case("wrong_signature", wrong)
    # 伪造者自带公钥（payload 内公钥），是否被接受
    forged_key = ed25519.Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    forged = dict(base); forged["ed25519_pubkey"] = forged_key.hex(); forged["sig"] = sign(base)
    ed_case("forged_pubkey_in_payload", forged)
    report["ed25519"]["cryptography_available"] = True
except Exception as exc:
    report["ed25519"]["error"] = f"{type(exc).__name__}: {exc}"

# 5. TOTP 种子与实现
report["totp"]["seed_from_auth_config"] = auth_config.get_totp_secret_base32()
report["totp"]["seed_empty"] = report["totp"]["seed_from_auth_config"] == ""

# 6. 锁定计数（临时备份 app.json，结束还原）
from app.core import settings
settings_file = settings.SETTINGS_FILE
backup = None
try:
    if settings_file.exists():
        backup = settings_file.read_bytes()
    settings.set("license_fail_count", 0)
    settings.set("license_locked_until", 0)
    settings.save()
    seq = []
    locked = False
    for i in range(6):
        locked, note = licensing.record_failure()
        seq.append({"n": i + 1, "locked": locked, "note": note,
                    "left": licensing.locked_seconds(),
                    "count": settings.get("license_fail_count", 0)})
    report["lockout"]["sequence"] = seq
    report["lockout"]["locked_after_5"] = seq[4]["locked"]
    report["lockout"]["locked_seconds_positive"] = seq[4]["left"] > 0
    report["lockout"]["threshold"] = licensing.MAX_FAILED_ATTEMPTS if hasattr(licensing, "MAX_FAILED_ATTEMPTS") else None
    report["lockout"]["lockout_seconds"] = licensing.LOCKOUT_SECONDS
    licensing.clear_failures()
except Exception as exc:
    report["lockout"]["error"] = f"{type(exc).__name__}: {exc}"
finally:
    if backup is not None:
        settings_file.write_bytes(backup)
    elif settings_file.exists():
        settings_file.unlink()

shutil.rmtree(tmp, ignore_errors=True)

(EVID / "license_probe.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2))
