"""本地登录口令校验单元测试（TOTP + 固定激活码）。

完全离线，不依赖 Qt；通过 monkeypatch ``time.time`` 使 TOTP 结果确定性。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import login_auth  # noqa: E402

FIXED_CODE = "80AC-69c1-22AA-3990-C4B2"


def _expected_totp(at: float) -> str:
    key = base64.b32decode(login_auth.TOTP_SECRET_BASE32)
    step = int(at) // login_auth.TOTP_PERIOD
    msg = struct.pack(">Q", step)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    truncated = int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    return f"{truncated % 10 ** login_auth.TOTP_DIGITS:0{login_auth.TOTP_DIGITS}d}"


class LoginAuthTest(unittest.TestCase):
    def test_totp_current_passes_under_fixed_time(self) -> None:
        at = 1735084800.0  # 2024-12-24T00:00:00Z
        with patch.object(time, "time", return_value=at):
            expected = _expected_totp(at)
            self.assertEqual(login_auth.current_totp(), expected)
            self.assertEqual(len(login_auth.current_totp()), login_auth.TOTP_DIGITS)
            self.assertTrue(login_auth.verify_totp(expected))
            self.assertTrue(login_auth.verify_login(expected))
            self.assertFalse(login_auth.verify_totp("000000"))
            self.assertFalse(login_auth.verify_login("000000"))

    def test_totp_adjacent_period_tolerated(self) -> None:
        at = 1735084800.0
        expected = _expected_totp(at)
        with patch.object(time, "time", return_value=at + login_auth.TOTP_PERIOD - 1):
            self.assertTrue(login_auth.verify_totp(expected))
        with patch.object(time, "time", return_value=at - login_auth.TOTP_PERIOD + 1):
            self.assertTrue(login_auth.verify_totp(expected))

    def test_totp_wrong_code_rejected(self) -> None:
        with patch.object(time, "time", return_value=1735084800.0):
            self.assertFalse(login_auth.verify_totp("123456"))
            self.assertFalse(login_auth.verify_login("999999"))
            self.assertFalse(login_auth.verify_login(""))

    def test_normalize_activation_code(self) -> None:
        self.assertEqual(
            login_auth.normalize_activation_code("80AC-69c1-22AA-3990-C4B2"),
            "80AC69C122AA3990C4B2",
        )
        self.assertEqual(login_auth.normalize_activation_code(""), "")
        self.assertEqual(login_auth.normalize_activation_code("  a b-c "), "ABC")

    def test_fixed_codes_all_pass(self) -> None:
        for raw in login_auth._FIXED_CODES_RAW:
            self.assertTrue(login_auth.verify_activation_code(raw), raw)
            self.assertTrue(login_auth.verify_login(raw), raw)
        self.assertTrue(login_auth.verify_activation_code(FIXED_CODE))
        self.assertTrue(login_auth.verify_login(FIXED_CODE))
        self.assertFalse(login_auth.verify_activation_code("INVALID-CODE"))
        self.assertFalse(login_auth.verify_login("INVALID-CODE"))

    def test_fixed_code_count(self) -> None:
        self.assertEqual(len(login_auth.FIXED_ACTIVATION_CODES), 10)
        self.assertEqual(len(login_auth.FIXED_ACTIVATION_CODES),
                         len(login_auth._FIXED_CODES_RAW))


class PersistedActivationTest(unittest.TestCase):
    """固定激活码与 TOTP 本机激活记录持久化。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._prev = os.environ.get("HCSP_ACTIVATION_FILE")
        os.environ["HCSP_ACTIVATION_FILE"] = str(Path(self._tmp.name) / "activation.json")

    def tearDown(self) -> None:
        if self._prev is None:
            os.environ.pop("HCSP_ACTIVATION_FILE", None)
        else:
            os.environ["HCSP_ACTIVATION_FILE"] = self._prev
        self._tmp.cleanup()

    def test_fixed_code_persists_and_recognized(self) -> None:
        self.assertFalse(login_auth.has_persisted_activation())
        self.assertFalse(login_auth.persist_activation("INVALID-CODE"))
        self.assertTrue(login_auth.persist_activation(FIXED_CODE))
        self.assertTrue(login_auth.has_persisted_activation())
        data = json.loads(Path(os.environ["HCSP_ACTIVATION_FILE"]).read_text("utf-8"))
        self.assertEqual(data["code"], login_auth.normalize_activation_code(FIXED_CODE))
        self.assertEqual(data["method"], "fixed")

    def test_totp_does_not_persist(self) -> None:
        """动态码仅本次会话有效：校验通过也不写激活记录，重启不认。"""
        at = 1735084800.0
        with patch.object(time, "time", return_value=at):
            code = login_auth.current_totp()
            self.assertTrue(login_auth.verify_totp(code))
            self.assertFalse(login_auth.persist_activation(code))
        self.assertFalse(login_auth.has_persisted_activation())
        self.assertFalse(Path(os.environ["HCSP_ACTIVATION_FILE"]).exists())

    def test_device_mismatch_rejected(self) -> None:
        """固定码记录绑定了其他设备指纹时，本机视为未激活。"""
        login_auth.persist_activation(FIXED_CODE)
        self.assertTrue(login_auth.has_persisted_activation())
        path = Path(os.environ["HCSP_ACTIVATION_FILE"])
        data = json.loads(path.read_text("utf-8"))
        data["device"] = "0" * 64  # 伪造其他设备指纹
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertFalse(login_auth.has_persisted_activation())

    def test_totp_tolerance_two_periods(self) -> None:
        """容差 ±60 秒：前后各两个时段可过，第三个时段拒绝。"""
        at = 1735084800.0
        code = _expected_totp(at)
        for delta in (-2 * 30, -30, 0, 30, 2 * 30):
            with patch.object(time, "time", return_value=at + delta):
                self.assertTrue(login_auth.verify_totp(code), f"delta={delta}")
        with patch.object(time, "time", return_value=at + 3 * 30):
            self.assertFalse(login_auth.verify_totp(code))

    def test_clear_activation_resets(self) -> None:
        login_auth.persist_activation(FIXED_CODE)
        self.assertTrue(login_auth.has_persisted_activation())
        login_auth.clear_persisted_activation()
        self.assertFalse(login_auth.has_persisted_activation())

    def test_corrupted_or_unknown_stored_code_rejected(self) -> None:
        path = Path(os.environ["HCSP_ACTIVATION_FILE"])
        path.write_text("{not-json", encoding="utf-8")
        self.assertFalse(login_auth.has_persisted_activation())
        path.write_text(json.dumps({"code": "UNKNOWN-CODE"}), encoding="utf-8")
        self.assertFalse(login_auth.has_persisted_activation())


if __name__ == "__main__":
    unittest.main(verbosity=2)
