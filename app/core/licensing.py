from __future__ import annotations
import base64
import hashlib
import hmac as hmac_mod
import json
import os
import platform
import re
import time
from pathlib import Path

from . import auth_config
from .error_log import note_swallowed
from .paths import LICENSE_FILE, APP_VERSION, SETTINGS_DIR

SIG_ALGO_ED25519 = "ed25519"
SIG_ALGO_HMAC = "hmac"
SIG_ALGO_FIXED_CODE = "fixed_code"

CRYPTOGRAPHY_AVAILABLE = True
try:
    from cryptography.hazmat.primitives.asymmetric import ed25519 as _ed25519
except ImportError:
    CRYPTOGRAPHY_AVAILABLE = False


# ---------------------------------------------------------------------------
# 许可证格式与签名材料
# ---------------------------------------------------------------------------

LICENSE_FORMAT_VERSION = "1.0"
TRUSTED_LICENSE_VERSIONS = {"1.0"}
SIG_FIELDS = ("v", "product", "machine", "code_id", "activated_at")
REQUIRED_FIELDS = ("v", "product", "machine", "code_id", "activated_at")


def _license_material(payload: dict) -> bytes:
    return "|".join(str(payload.get(k, "")) for k in SIG_FIELDS).encode("utf-8")


def _license_validate_format(payload: dict) -> tuple[bool, str]:
    """验证许可证载荷的格式完整性（不校验签名）。"""
    format_version = payload.get("format_version", "")
    if format_version not in TRUSTED_LICENSE_VERSIONS:
        return False, f"未知的格式版本: {format_version} - 仅支持 {', '.join(TRUSTED_LICENSE_VERSIONS)}"

    for field in REQUIRED_FIELDS:
        if field not in payload or not payload[field]:
            return False, f"缺少必要字段: {field}"

    sig_algo = payload.get("sig_algo", "")
    if sig_algo != SIG_ALGO_ED25519 and sig_algo != SIG_ALGO_FIXED_CODE:
        # HMAC 为历史格式，新授权链路一律拒绝，不得作为绕过 Ed25519 的旁路。
        return False, f"不受支持的签名算法: {sig_algo} - 新许可证必须使用 Ed25519"
    return True, "格式验证通过"


# ---------------------------------------------------------------------------
# 机器码（离线稳定指纹）
# ---------------------------------------------------------------------------

def machine_code() -> str:
    """本机稳定机器码（SHA-256 截断 32 位十六进制）。

    优先取 Windows HKLM MachineGuid；取不到时回退主机名 + CPU 型号。
    仅用于离线许可证绑定，不采集序列号等隐私标识。
    """
    raw = ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Cryptography") as key:
            raw, _ = winreg.QueryValueEx(key, "MachineGuid")
    except Exception as exc:
        note_swallowed("app/core/licensing.machine_code.registry", exc, level="debug")
    raw = str(raw or "") + "|" + platform.node() + "|" + (platform.processor() or "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


# ---------------------------------------------------------------------------
# Ed25519 验证（客户端只使用内嵌公钥，忽略载荷自带公钥）
# ---------------------------------------------------------------------------

def _trusted_public_key() -> bytes | None:
    try:
        return bytes.fromhex(auth_config.LICENSE_ED25519_PUBKEY_HEX)
    except Exception:
        return None


def _ed25519_verify(payload: dict, public_key_bytes: bytes | None = None) -> tuple[bool, str]:
    """验证 Ed25519 签名。

    安全边界：
    - 客户端仅保存公钥，私钥永不进入客户端。
    - 只使用内嵌信任锚公钥；``payload.ed25519_pubkey`` 即使存在也被忽略，
      防止伪造者自带公钥 + 自签通过。
    - 签名材料覆盖：版本、产品、机器码、激活码 ID、激活时间。
    - 验签失败、公钥缺失、签名长度错误一律拒绝。
    """
    if not CRYPTOGRAPHY_AVAILABLE:
        return False, "Ed25519 签名验证需要 cryptography 包（当前未安装）"

    sig = payload.get("sig", "")
    if not sig:
        return False, "无签名数据"

    try:
        signature_bytes = bytes.fromhex(str(sig))
    except ValueError:
        try:
            import base64
            signature_bytes = base64.b64decode(str(sig))
        except Exception:
            signature_bytes = None
    if signature_bytes is None or len(signature_bytes) != 64:
        return False, "签名长度无效（期望 64 字节 Ed25519 签名）"

    target_key = public_key_bytes if public_key_bytes is not None else _trusted_public_key()
    if target_key is None or len(target_key) != 32:
        return False, "缺少有效的 Ed25519 公钥（信任锚未配置）"

    try:
        key = _ed25519.Ed25519PublicKey.from_public_bytes(target_key)
        key.verify(signature_bytes, _license_material(payload))
    except Exception as exc:
        return False, f"Ed25519 签名验证失败: {str(exc)[:80]}"
    return True, "Ed25519 签名验证通过"


def _verify_payload(payload: dict) -> tuple[bool, str]:
    """格式 + 签名 + 机器绑定的完整校验。"""
    ok, msg = _license_validate_format(payload)
    if not ok:
        return False, msg

    this_machine = machine_code()
    if str(payload.get("machine", "")) != this_machine:
        return False, "机器码不匹配：许可证不属于本机"

    sig_algo = payload.get("sig_algo", "")
    if sig_algo == SIG_ALGO_ED25519:
        return _ed25519_verify(payload)
    if sig_algo == SIG_ALGO_FIXED_CODE:
        code_hash = str(payload.get("code_hash", ""))
        if code_hash not in auth_config.ACTIVATION_CODE_SHA256:
            return False, "固定激活码摘要无效"
        return True, "固定激活码校验通过"
    return False, f"未知的签名算法: {sig_algo}"


# ---------------------------------------------------------------------------
# 许可证文件读取
# ---------------------------------------------------------------------------

def _resolve_license_file(path: Path | str | None) -> Path:
    """把入参解析为具体许可证文件；目录入参展开到授权目录下的 license.json/license.dat。"""
    target = Path(path) if path is not None else LICENSE_FILE
    if target.is_dir():
        auth_dir = _auth_dir(target)
        for name in _LICENSE_NAMES:
            candidate = auth_dir / name
            if candidate.exists():
                return candidate
        return auth_dir / _LICENSE_NAMES[0]
    return target


def _read_license(path: Path | str | None = None) -> tuple[bool, str]:
    """读取并校验指定许可证文件（签名 + 机器绑定）。

    文件不存在、损坏、字段缺失、签名无效、机器不符都返回可读中文原因，不抛异常。
    """
    target = _resolve_license_file(path)
    if not target.exists():
        return False, "未检测到许可证"
    try:
        raw = target.read_text(encoding="utf-8").strip()
    except Exception as exc:
        return False, f"读取许可证失败: {str(exc)[:80]}"
    if not raw:
        return False, "许可证文件为空"
    try:
        payload = json.loads(raw)
    except Exception as exc:
        return False, f"许可证文件损坏（JSON 解析失败）: {str(exc)[:80]}"
    if not isinstance(payload, dict):
        return False, "许可证文件损坏（顶层不是对象）"
    return _verify_payload(payload)


def _license_candidates() -> list[Path]:
    """运行时按顺序查找正式许可证：安装目录 Settings 优先，旧 APPDATA 路径兜底。

    安装器把许可证写入 ``<安装目录>/Settings/license.json``，与运行时
    ``SETTINGS_DIR`` 同目录；旧版把许可证放在 ``%APPDATA%\\HCSP\\license``，
    作为历史兼容兜底读取，避免升级后旧授权被判失效。
    """
    candidates: list[Path] = [SETTINGS_DIR / "license.json"]
    legacy = Path(str(LICENSE_FILE)) if str(LICENSE_FILE) else None
    if legacy is not None and str(legacy):
        candidates.append(legacy)
    seen: set[str] = set()
    ordered: list[Path] = []
    for path in candidates:
        key = str(path)
        if key not in seen:
            seen.add(key)
            ordered.append(path)
    return ordered


def license_status() -> tuple[bool, str]:
    """当前正式许可证授权状态。"""
    for path in _license_candidates():
        if path.exists():
            return _read_license(path)

    if _session_verified():
        return True, "会话已验证"

    if _consume_first_run_pass():
        return True, "一次性通行证有效"

    return False, "未检测到许可证"


# ---------------------------------------------------------------------------
# 设置读取（统一走 app.core.settings，禁止裸 import settings）
# ---------------------------------------------------------------------------

def _settings_data() -> dict:
    try:
        from .settings import settings as app_settings
        data = app_settings.data
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        note_swallowed("app/core/licensing._settings_data", exc, level="warning")
        return {}


def _legacy_settings_json() -> dict:
    settings_json = os.path.join(os.path.dirname(str(LICENSE_FILE)), "settings.json")
    if not os.path.exists(settings_json):
        return {}
    try:
        with open(settings_json, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        note_swallowed("app/core/licensing._legacy_settings_json", exc, level="warning")
        return {}


def _session_verified() -> bool:
    if _settings_data().get("session_verified"):
        return True
    return bool(_legacy_settings_json().get("session_verified"))


def _pass_files() -> list[Path]:
    out = [SETTINGS_DIR / _FIRST_RUN_PASS_NAME]
    if str(LICENSE_FILE):
        out.append(Path(str(LICENSE_FILE)).parent / _FIRST_RUN_PASS_NAME)
    return out


def _consume_first_run_pass() -> bool:
    """消费一次性通行证：安装目录 Settings 下的 first_run.pass 存在且绑定本机。

    通行证由安装器在 TOTP 通过后写入，单次有效；已消费过或机器不符则拒绝。
    """
    app_settings = _app_settings()
    already = bool(app_settings and app_settings.get("first_run_pass_consumed", False))
    legacy = _legacy_settings_json()
    if already or legacy.get("first_run_pass_consumed"):
        return False

    pass_file = next((p for p in _pass_files() if p.exists()), None)
    if pass_file is None:
        return False
    try:
        data = json.loads(pass_file.read_text(encoding="utf-8"))
    except Exception as exc:
        note_swallowed("app/core/licensing._consume_first_run_pass.read", exc, level="warning")
        return False
    if str(data.get("machine", "")) != machine_code():
        return False
    if app_settings is None:
        return False
    try:
        app_settings.set("first_run_pass_consumed", True)
        app_settings.save()
    except Exception as exc:
        note_swallowed("app/core/licensing._consume_first_run_pass.flag", exc, level="warning")
        return False
    return True


# ---------------------------------------------------------------------------
# 对外公共接口（界面、安装器、卸载器共用；此处是唯一实现）
# ---------------------------------------------------------------------------

TOTP_PERIOD = 30
TOTP_DIGITS = 6
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 300
# 兼容安装器历史命名
MAX_FAILURES = MAX_FAILED_ATTEMPTS

_FAIL_COUNT_KEY = "license_fail_count"
_LOCK_UNTIL_KEY = "license_locked_until"
_SESSION_KEY = "session_verified"

_LICENSE_NAMES = ("license.json", "license.dat")
_FIRST_RUN_PASS_NAME = "first_run.pass"


def _app_settings():
    try:
        from .settings import settings as app_settings
        return app_settings
    except Exception as exc:
        note_swallowed("app/core/licensing._app_settings", exc, level="warning")
        return None


def totp_seconds_left(period: int = TOTP_PERIOD) -> int:
    span = max(1, int(period or TOTP_PERIOD))
    return int(span - (int(time.time()) % span))


def session_verified() -> bool:
    return _session_verified()


def mark_session_verified() -> None:
    app_settings = _app_settings()
    if app_settings is None:
        return
    try:
        app_settings.set(_SESSION_KEY, True)
        app_settings.save()
    except Exception as exc:
        note_swallowed("app/core/licensing.mark_session_verified", exc, level="warning")


def consume_first_run_pass() -> bool:
    return _consume_first_run_pass()


def license_status_at(path=None) -> tuple[bool, str]:
    """校验指定路径的许可证（None = 当前正式许可证），用于导入前预检。"""
    return _read_license(path)


# ---------------------------------------------------------------------------
# TOTP（RFC 6238，HMAC-SHA1，标准库实现，无第三方依赖）
# ---------------------------------------------------------------------------

def _totp_secret_key() -> bytes:
    seed = auth_config.get_totp_secret_base32().strip()
    pad = "=" * ((8 - len(seed) % 8) % 8)
    return base64.b32decode(seed + pad)


def _hotp(secret: bytes, counter: int, digits: int = TOTP_DIGITS) -> str:
    counter_bytes = counter.to_bytes(8, "big")
    digest = hmac_mod.new(secret, counter_bytes, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    return str(code % (10 ** digits)).zfill(digits)


def current_totp(ts: float | None = None) -> str:
    """当前时间窗口的 6 位动态码。"""
    moment = int(time.time()) if ts is None else int(ts)
    return _hotp(_totp_secret_key(), moment // TOTP_PERIOD)


def verify_totp(code: str, ts: float | None = None, window: int = 1) -> bool:
    """校验 TOTP；默认允许前后各一个 30 秒窗口（容忍时钟偏移）。"""
    candidate = re.sub(r"\D", "", str(code or ""))
    if len(candidate) != TOTP_DIGITS or not candidate.isdigit():
        return False
    moment = int(time.time()) if ts is None else int(ts)
    counter = moment // TOTP_PERIOD
    secret = _totp_secret_key()
    for drift in range(-abs(window), abs(window) + 1):
        if _hotp(secret, counter + drift) == candidate:
            return True
    return False


# ---------------------------------------------------------------------------
# 固定永久激活码（只存摘要，比对时归一化后哈希）
# ---------------------------------------------------------------------------

_CODE_RE = re.compile(r"[^A-Za-z0-9]")


def normalize_activation_code(text: str) -> str:
    """归一化激活码：去分隔符、大写，保留 20 位十六进制；非法返回空串。"""
    raw = _CODE_RE.sub("", str(text or "")).upper()
    if len(raw) != 20 or not all(ch in "0123456789ABCDEF" for ch in raw):
        return ""
    return raw


def verify_activation_code(code: str) -> bool:
    normalized = normalize_activation_code(code)
    if not normalized:
        return False
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest() in \
        auth_config.ACTIVATION_CODE_SHA256


# ---------------------------------------------------------------------------
# 安装器写入 / 删除授权
# ---------------------------------------------------------------------------

def _auth_dir(target: Path | str | None) -> Path:
    base = Path(target) if target is not None else LICENSE_FILE.parent
    if base.name.lower() in _LICENSE_NAMES:
        return base.parent
    return base / "Settings"


def activate_at(target: Path | str, code: str) -> tuple[bool, str]:
    """校验固定激活码并在目标目录写入永久授权记录。"""
    if not verify_activation_code(code):
        return False, "永久激活码无效或格式不正确"
    normalized = normalize_activation_code(code)
    payload = {
        "format_version": LICENSE_FORMAT_VERSION,
        "v": APP_VERSION,
        "product": "HCSP",
        "machine": machine_code(),
        "code_id": normalized[:8],
        "activated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "sig_algo": SIG_ALGO_FIXED_CODE,
        "code_hash": hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
    }
    try:
        auth_dir = _auth_dir(target)
        auth_dir.mkdir(parents=True, exist_ok=True)
        (auth_dir / "license.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        return False, f"授权记录写入失败: {str(exc)[:80]}"
    return True, "永久激活码校验通过"


def create_first_run_pass(target: Path | str) -> tuple[bool, str]:
    """安装器 TOTP 通过后写入一次性通行证（绑定本机，单次消费）。"""
    payload = {
        "format_version": LICENSE_FORMAT_VERSION,
        "machine": machine_code(),
        "issued_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    try:
        auth_dir = _auth_dir(target)
        auth_dir.mkdir(parents=True, exist_ok=True)
        (auth_dir / _FIRST_RUN_PASS_NAME).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        return False, f"通行证写入失败: {str(exc)[:80]}"
    return True, "首次启动通行证已写入"


def delete_license_at(target: Path | str | None = None) -> None:
    """删除目标目录下的许可证与通行证（重装/卸载时调用）。"""
    auth_dir = _auth_dir(target)
    for name in (*_LICENSE_NAMES, _FIRST_RUN_PASS_NAME):
        try:
            (auth_dir / name).unlink(missing_ok=True)
        except OSError as exc:
            note_swallowed("app/core/licensing.delete_license_at", exc, level="warning")
    app_settings = _app_settings()
    if app_settings is not None:
        try:
            app_settings.set("first_run_pass_consumed", False)
        except Exception as exc:
            note_swallowed("app/core/licensing.delete_license_at.flag", exc, level="warning")


# ---------------------------------------------------------------------------
# 失败计数与锁定（跨进程持久化，重启不失效）
# ---------------------------------------------------------------------------

def locked_seconds() -> int:
    app_settings = _app_settings()
    if app_settings is None:
        return 0
    try:
        until = float(app_settings.get(_LOCK_UNTIL_KEY, 0) or 0)
    except (TypeError, ValueError):
        until = 0.0
    left = int(until - time.time())
    if left <= 0:
        if until:
            app_settings.set(_LOCK_UNTIL_KEY, 0)
            app_settings.save()
        return 0
    return left


def record_failure() -> tuple[bool, str]:
    """记录一次失败；连续达到上限后锁定 ``LOCKOUT_SECONDS`` 秒。"""
    app_settings = _app_settings()
    if app_settings is None:
        return False, "无法读取设置，未能记录失败次数"
    # 已处于锁定窗口内：保持锁定，不继续累计失败计数，也不提前解锁。
    if locked_seconds() > 0:
        return True, f"验证失败次数过多，已锁定 {LOCKOUT_SECONDS // 60} 分钟"
    try:
        count = int(app_settings.get(_FAIL_COUNT_KEY, 0) or 0) + 1
    except (TypeError, ValueError):
        count = 1
    if count >= MAX_FAILED_ATTEMPTS:
        until = time.time() + LOCKOUT_SECONDS
        app_settings.set(_FAIL_COUNT_KEY, 0)
        app_settings.set(_LOCK_UNTIL_KEY, until)
        app_settings.save()
        return True, f"验证失败次数过多，已锁定 {LOCKOUT_SECONDS // 60} 分钟"
    app_settings.set(_FAIL_COUNT_KEY, count)
    app_settings.save()
    left = MAX_FAILED_ATTEMPTS - count
    return False, f"还剩 {left} 次尝试机会"


def clear_failures() -> None:
    app_settings = _app_settings()
    if app_settings is None:
        return
    try:
        app_settings.set(_FAIL_COUNT_KEY, 0)
        app_settings.set(_LOCK_UNTIL_KEY, 0)
        app_settings.save()
    except Exception as exc:
        note_swallowed("app/core/licensing.clear_failures", exc, level="warning")
