"""管理端签发工具（新 9 字段协议）与客户端验签闭环离线测试。

复用客户端 :mod:`app.core.license` 真实校验路径；测试密钥在 setUp 临时生成，
不读取、不记录本机 ``authority.priv``，生产信任锚通过 monkeypatch 注入。
运行环境：CPU-only、完全离线。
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
ADMIN_DIR = ROOT / "tools" / "admin" / "license_authority"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ADMIN_DIR) not in sys.path:
    sys.path.insert(0, str(ADMIN_DIR))

from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa: E402

from app.core.license import manager as manager_mod  # noqa: E402
from app.core.license import device_identity, trust  # noqa: E402
from app.core.license.models import SAFE_FIELDS  # noqa: E402
import sign_license  # noqa: E402

TEST_MACHINE = "test-machine-id-0123456789abcdef"
TEST_KEY_ID = "HCSP-ED25519-001"


class AdminSigningTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.license_file = Path(self._tmp.name) / "license.json"
        os.environ["HCSP_LICENSE_FILE"] = str(self.license_file)

        self.priv = ed25519.Ed25519PrivateKey.generate()
        self.pub_hex = self.priv.public_key().public_bytes_raw().hex()

        self._patches = [
            patch.object(device_identity, "machine_id", lambda: TEST_MACHINE),
            patch.object(trust, "TRUSTED_PUBLIC_KEYS", {TEST_KEY_ID: self.pub_hex}),
        ]
        for p in self._patches:
            p.start()
        self.mgr = manager_mod.LicenseManager()

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        os.environ.pop("HCSP_LICENSE_FILE", None)
        self._tmp.cleanup()

    def _issue(self, **over) -> dict:
        kwargs = dict(
            machine_id=TEST_MACHINE,
            license_id="L-2026-0001",
            features=["swap"],
            priv=self.priv,
        )
        kwargs.update(over)
        return sign_license.issue_license(**kwargs)

    def _write(self, payload: dict, name: str = "incoming.json") -> Path:
        path = Path(self._tmp.name) / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    # -- 闭环通过路径 -------------------------------------------------------
    def test_issued_license_imports_into_client(self) -> None:
        payload = self._issue()
        src = self._write(payload)
        ok, reason, info = self.mgr.import_file(src)
        self.assertTrue(ok, reason)
        self.assertEqual(info["license_id"], "L-2026-0001")
        self.assertTrue(self.license_file.exists())

    def test_payload_matches_protocol_fields(self) -> None:
        payload = self._issue(features=["swap", "video"])
        self.assertEqual(set(payload.keys()), {*SAFE_FIELDS, "signature"})
        # 旧 5 字段不得残留
        for legacy in ("v", "product", "machine", "code_id", "activated_at", "sig"):
            self.assertNotIn(legacy, payload)
        self.assertEqual(payload["product_id"], "HCSP-FACE-STUDIO")
        self.assertEqual(payload["sig_algo"], "ed25519")
        self.assertEqual(payload["features"], ["swap", "video"])  # 已排序
        self.assertEqual(len(payload["signature"]), 128)  # hex 64 字节
        bytes.fromhex(payload["signature"])

    def test_repeat_import_keeps_single_record(self) -> None:
        payload = self._issue()
        first = self._write(payload, "a.json")
        ok1, _, _ = self.mgr.import_file(first)
        self.assertTrue(ok1)
        second = self._write(payload, "b.json")
        ok2, _, _ = self.mgr.import_file(second)
        self.assertTrue(ok2)
        # 持久化只有一份正式许可证 + 一份备份，不产生重复记录
        self.assertTrue(self.license_file.exists())
        ok, reason, info = self.mgr.status()
        self.assertTrue(ok, reason)
        self.assertEqual(info["license_id"], "L-2026-0001")

    # -- 拒绝路径 -----------------------------------------------------------
    def test_tampered_machine_rejected(self) -> None:
        payload = self._issue()
        payload["machine_id"] = "other-machine"  # 改后不重新签名
        ok, reason, _ = self.mgr.import_file(self._write(payload, "t.json"))
        self.assertFalse(ok)
        self.assertIn("设备标识", reason)

    def test_tampered_features_rejected(self) -> None:
        payload = self._issue()
        payload["features"] = ["swap", "extra"]
        ok, reason, _ = self.mgr.import_file(self._write(payload, "t.json"))
        self.assertFalse(ok)
        self.assertIn("签名", reason)

    def test_signature_tampered_rejected(self) -> None:
        payload = self._issue()
        sig = payload["signature"]
        payload["signature"] = ("0" if sig[0] != "0" else "1") + sig[1:]
        ok, reason, _ = self.mgr.import_file(self._write(payload, "t.json"))
        self.assertFalse(ok)
        self.assertIn("签名", reason)

    def test_wrong_trust_key_rejected(self) -> None:
        other_pub = ed25519.Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
        with patch.object(trust, "TRUSTED_PUBLIC_KEYS", {TEST_KEY_ID: other_pub}):
            payload = self._issue()
            ok, reason, _ = self.mgr.import_file(self._write(payload, "t.json"))
        self.assertFalse(ok)
        self.assertIn("签名", reason)

    def test_missing_field_rejected(self) -> None:
        payload = self._issue()
        del payload["license_id"]
        ok, reason, _ = self.mgr.import_file(self._write(payload, "t.json"))
        self.assertFalse(ok)
        self.assertIn("license_id", reason)

    def test_type_error_rejected(self) -> None:
        payload = self._issue()
        payload["features"] = "not-a-list"
        ok, reason, _ = self.mgr.import_file(self._write(payload, "t.json"))
        self.assertFalse(ok)
        self.assertIn("features", reason)

    def test_old_five_field_format_rejected(self) -> None:
        legacy = {
            "format_version": "1.0",
            "v": "7.0.0",
            "product": "HCSP",
            "machine": TEST_MACHINE,
            "code_id": "test001",
            "activated_at": "2026-12-24T00:00:00",
            "sig_algo": "ed25519",
            "sig": "00" * 64,
        }
        ok, reason, _ = self.mgr.import_file(self._write(legacy, "old.json"))
        self.assertFalse(ok)
        self.assertFalse(self.license_file.exists())

    def test_unknown_key_id_rejected(self) -> None:
        payload = self._issue(key_id="no-such-key")
        ok, reason, _ = self.mgr.import_file(self._write(payload, "t.json"))
        self.assertFalse(ok)
        self.assertIn("key_id", reason)

    def test_empty_features_rejected_at_signing(self) -> None:
        with self.assertRaises(ValueError):
            sign_license.issue_license(
                machine_id=TEST_MACHINE,
                license_id="L-X",
                features=[],
                priv=self.priv,
            )

    def test_empty_machine_rejected_at_signing(self) -> None:
        with self.assertRaises(ValueError):
            sign_license.issue_license(
                machine_id="  ",
                license_id="L-X",
                features=["swap"],
                priv=self.priv,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
