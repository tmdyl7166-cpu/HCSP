"""授权信任包（新架构）离线单元测试。

覆盖：正确签名通过 / 错误公钥拒绝 / 篡改 machine_id·product_id·license_id·features
拒绝 / 未知版本拒绝 / 未知 key_id 拒绝 / HMAC 拒绝 / 缺签名拒绝 / 损坏文件拒绝 /
原子写入与重启读取 / 设备绑定。

测试密钥在 ``setUp`` 内临时生成，不写入仓库；信任锚通过 monkeypatch 注入，
生产内嵌公钥保持不变。运行环境：CPU-only、完全离线。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa: E402

from app.core.license import manager as manager_mod  # noqa: E402
from app.core.license import device_identity, trust  # noqa: E402
from app.core.license.models import LicensePayload, parse  # noqa: E402

TEST_MACHINE = "test-machine-id-0123456789abcdef"
TEST_KEY_ID = "test-ed25519-001"


def _sign(payload: LicensePayload, priv: ed25519.Ed25519PrivateKey) -> None:
    payload.signature = priv.sign(payload.canonical_bytes()).hex()


def _build_payload(priv, **over) -> LicensePayload:
    base = dict(
        format_version="1.0",
        product_id="HCSP-FACE-STUDIO",
        license_id="L-2026-0001",
        key_id=TEST_KEY_ID,
        machine_id=TEST_MACHINE,
        issued_at="2026-12-24T00:00:00",
        license_type="perpetual",
        features=["swap"],
        sig_algo="ed25519",
    )
    base.update(over)
    payload = LicensePayload(**base)
    _sign(payload, priv)
    return payload


class LicenseTrustTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.license_file = Path(self._tmp.name) / "license.json"
        os.environ["HCSP_LICENSE_FILE"] = str(self.license_file)

        self.priv = ed25519.Ed25519PrivateKey.generate()
        self.pub_hex = self.priv.public_key().public_bytes_raw().hex()

        self._patches = [
            patch.object(device_identity, "machine_id", lambda: TEST_MACHINE),
            patch.object(
                trust, "TRUSTED_PUBLIC_KEYS", {TEST_KEY_ID: self.pub_hex}
            ),
        ]
        for p in self._patches:
            p.start()
        self.mgr = manager_mod.LicenseManager()

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        os.environ.pop("HCSP_LICENSE_FILE", None)
        self._tmp.cleanup()

    # -- 通过路径 ----------------------------------------------------------
    def test_valid_license_imports_and_reloads(self) -> None:
        payload = _build_payload(self.priv)
        src = Path(self._tmp.name) / "incoming.json"
        src.write_text(json.dumps(payload.to_dict()), encoding="utf-8")

        ok, reason, info = self.mgr.import_file(src)
        self.assertTrue(ok, reason)
        self.assertEqual(info["license_id"], "L-2026-0001")

        # 重启后从落盘文件重新读取
        mgr2 = manager_mod.LicenseManager()
        ok, reason, info = mgr2.status()
        self.assertTrue(ok, reason)
        self.assertEqual(info["machine_match"], True)
        self.assertTrue(self.license_file.exists())

    # -- 拒绝路径 ----------------------------------------------------------
    def test_wrong_public_key_rejected(self) -> None:
        other_pub = ed25519.Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
        with patch.object(trust, "TRUSTED_PUBLIC_KEYS", {TEST_KEY_ID: other_pub}):
            payload = _build_payload(self.priv)
            from app.core.license import validator

            ok, reason, _ = validator.validate(payload, TEST_MACHINE)
        self.assertFalse(ok)
        self.assertIn("签名", reason)

    def _reject(self, payload: LicensePayload, fragment: str) -> None:
        from app.core.license import validator

        ok, reason, _ = validator.validate(payload, TEST_MACHINE)
        self.assertFalse(ok, reason)
        self.assertIn(fragment, reason)

    def test_tampered_machine_id_rejected(self) -> None:
        payload = _build_payload(self.priv, machine_id="other-machine")
        self._reject(payload, "设备标识")

    def test_tampered_product_id_rejected(self) -> None:
        payload = _build_payload(self.priv, product_id="OTHER-PRODUCT")
        self._reject(payload, "产品标识")

    def test_tampered_license_id_rejected(self) -> None:
        payload = _build_payload(self.priv)
        payload.license_id = "L-FORGED"  # 改字段后不重新签名
        self._reject(payload, "签名")

    def test_tampered_features_rejected(self) -> None:
        payload = _build_payload(self.priv)
        payload.features = ["swap", "extra"]  # 改字段后不重新签名
        self._reject(payload, "签名")

    def test_unknown_format_version_rejected(self) -> None:
        payload = _build_payload(self.priv, format_version="9.9")
        self._reject(payload, "格式版本")

    def test_unknown_key_id_rejected(self) -> None:
        payload = _build_payload(self.priv, key_id="no-such-key")
        self._reject(payload, "key_id")

    def test_hmac_algorithm_rejected(self) -> None:
        payload = _build_payload(self.priv, sig_algo="hmac")
        self._reject(payload, "签名算法")

    def test_missing_signature_rejected(self) -> None:
        payload = _build_payload(self.priv)
        payload.signature = ""
        self._reject(payload, "签名")

    def test_corrupt_file_rejected(self) -> None:
        bad = Path(self._tmp.name) / "bad.json"
        bad.write_text("{not-json", encoding="utf-8")
        ok, reason, _ = self.mgr.import_file(bad)
        self.assertFalse(ok)
        self.assertIn("损坏", reason)

    def test_import_failure_does_not_write(self) -> None:
        bad = Path(self._tmp.name) / "bad2.json"
        bad.write_text(json.dumps({"format_version": "1.0"}), encoding="utf-8")
        self.mgr.import_file(bad)
        self.assertFalse(self.license_file.exists())

    def test_device_binding_other_machine_rejected(self) -> None:
        payload = _build_payload(self.priv)
        from app.core.license import validator

        ok, reason, info = validator.validate(payload, "a-different-machine")
        self.assertFalse(ok)
        self.assertIn("设备标识", reason)
        self.assertFalse(info["machine_match"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

