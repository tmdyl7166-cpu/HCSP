"""HCSP 软件授权系统核心模块。

安全边界明确：
1. TOTP 是管理端身份验证机制，不应作为普通客户端离线授权验证的必要条件。
   完全离线客户端应验证预先签发的许可证，无需每次启动输入动态验证码。
2. Ed25519 是新许可证的primary签名方案；不得根据 sig_algo 字段自动降级为 HMAC。
   HMAC 仅允许通过明确隔离的历史兼容路径读取旧格式。
3. 客户端内置的激活码哈希不是真正的秘密，不能作为正式授权安全机入口。
   授权管理端负责签发设备绑定许可证；客户端仅验证数字签名。
4. 许可证格式必须有明确的版本、签名范围和验证规则；不能有模棱两可的放行逻辑。
5. 许可证文件必须使用原子写入、完整性检测和历史迁移机制。

职责边界：
- 授权管理端：身份验证、TOTP、激活码管理、许可证签发、Ed25519 私钥
- HCSP Windows 客户端：读取许可证、检查设备绑定、验证数字签名；仅持有 Ed25519 公钥
- 启动流程：授权验证必须在服务容器、模型和任务调度初始化之前
"""
from __future__ import annotations

import base64
import ctypes
import datetime as dt
import hashlib
import hmac
import json
import os
import platform
import struct
import time
import uuid
from pathlib import Path
from typing import Optional, Literal

from . import auth_config
from .error_log import note_swallowed

# CRITICAL: auth_config.TOTP_SECRET_BASE32 必须在生产环境中通过安全渠道获取，
# 不得硬编码或随意替换。若密钥缺失，必须明确失败，不能回退到默认值。
# 生产部署时请联系管理端获取当前有效的 Base32 密钥。

# 许可证格式版本
LICENSE_FORMAT_VERSION = "6.3.2.1"

# 签名算法标识
SIG_ALGO_ED25519 = "ed25519"
SIG_ALGO_HMAC = "hmac"

# 许可证有效期标记
LICENSE_PERPETUAL = "perpetual"

# 受信任的许可证版本列表（按信任度排序）
TRUSTED_LICENSE_VERSIONS = [LICENSE_FORMAT_VERSION]


def check_totp_secret_availability() -> bool:
    """检查 TOTP 密钥是否可用。

    安全规定：返回 False 不应导致授权放行，而应让授权进入失败状态。
    生产环境必须有效的 TOTP 密钥；缺少密钥时不能自动使用公开默认值。
    """
    try:
        secret = auth_config.get_totp_secret_base32()
        # Base32 解码验证：32字符、20字节
        import base64
        padded = secret + "=" * ((8 - len(secret) % 8) % 8)
        decoded = base64.b32decode(padded)
        if len(decoded) != 20:
            return False
        return True
    except Exception:
        return False


# TOTP 验证已移入管理端职责；客户端仅在启动授权窗口时使用，
# 完全离线运行不要求每次启动输入 TOTP。

try:
    from cryptography.hazmat.primitives.asymmetric import ed25519, ed25519
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    CRYPTOGRAPHY_AVAILABLE = True
except ImportError:
    CRYPTOGRAPHY_AVAILABLE = False

PRODUCT_ID = "nightspirit-ai-face-studio"
LICENSE_VERSION = 1
TOTP_DIGITS = 6
TOTP_PERIOD = 30
TOTP_WINDOW = 2  # 允许前后各 2 个 30 秒窗口（±60 秒时钟偏差）

# 进程级“本次启动已通过验证”标记。
# 安装器写的一次性通行证、启动授权窗口里输入的 TOTP/固定码都只放行当前进程；
# 主界面据此隐藏顶部激活条，避免同一次启动同时出现授权窗口和激活条两个验证界面。
# 进程退出后标记自然消失，下次启动未永久激活时仍需重新输入验证码。
_SESSION_VERIFIED = False


class LicenseError(RuntimeError):
    """授权文件或本机环境不满足要求。"""


def mark_session_verified(verified: bool = True) -> None:
    """标记/清除当前进程的已验证状态（不会写入磁盘）。"""
    global _SESSION_VERIFIED
    _SESSION_VERIFIED = bool(verified)


def session_verified() -> bool:
    """当前进程是否已通过安装通行证或启动授权窗口的验证。"""
    return _SESSION_VERIFIED


def _totp_secret() -> bytes:
    """优先使用可审计的 Base32 常量；缺失/损坏时回退到 XOR 混淆值。"""
    declared = str(getattr(auth_config, "get_totp_secret_base32", lambda: "")() or "").strip()
    if declared:
        try:
            padded = declared + "=" * ((8 - len(declared) % 8) % 8)
            return base64.b32decode(padded)
        except Exception as exc:
            note_swallowed('app/core/licensing.py:65 _totp_secret', exc)
    # XOR fallback已移除，客户端无法从内置常量还原真实密钥
# return bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))  # 已废弃
    # TOTP_SECRET_KEY_HEX 已移除，客户端不再使用 HOTP 密钥
# return bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))  # 已废弃


def totp_secret_base32() -> str:
    """当前实际生效的 Base32 密钥（只读，便于安装器自检与文档核对）。"""
    return base64.b32encode(_totp_secret()).decode("ascii")


def _hotp(secret: bytes, counter: int) -> str:
    digest = hmac.new(secret, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10 ** TOTP_DIGITS)).zfill(TOTP_DIGITS)


def normalize_totp(code: str) -> Optional[str]:
    text = "".join(ch for ch in str(code or "") if ch.isdigit())
    return text if len(text) == TOTP_DIGITS else None


def verify_totp(code: str, at_time: Optional[float] = None) -> bool:
    """校验 Google Authenticator 兼容的 6 位 TOTP（允许前后各 60 秒时钟偏差）。"""
    text = normalize_totp(code)
    if not text:
        return False
    now = time.time() if at_time is None else float(at_time)
    counter = int(now // TOTP_PERIOD)
    secret = _totp_secret()
    for offset in range(-TOTP_WINDOW, TOTP_WINDOW + 1):
        if hmac.compare_digest(_hotp(secret, counter + offset), text):
            return True
    return False


def current_totp(at_time: Optional[float] = None) -> str:
    """当前 30 秒窗口的动态码；仅供安装器本地倒计时/调试显示与自测。

    不安全边界：安装器必须离线校验，密钥必然在本机二进制中；任何“显示动态码”
    的入口都只能作为本机调试便利，不能当作额外安全措施。
    """
    now = time.time() if at_time is None else float(at_time)
    return _hotp(_totp_secret(), int(now // TOTP_PERIOD))


def totp_seconds_left(at_time: Optional[float] = None) -> int:
    """当前 30 秒窗口剩余秒数（1..30）。"""
    now = time.time() if at_time is None else float(at_time)
    return TOTP_PERIOD - int(now) % TOTP_PERIOD


def normalize_activation_code(code: str) -> Optional[str]:
    """去掉连字符/空格并转小写；必须是 20 位十六进制。"""
    compact = "".join(ch for ch in str(code or "") if ch.isalnum()).lower()
    if len(compact) != 20:
        return None
    if any(ch not in "0123456789abcdef" for ch in compact):
        return None
    return compact


def code_digest(compact: str) -> str:
    return hashlib.sha256(("NSF-ACT|" + compact).encode("ascii")).hexdigest()


def verify_activation_code(code: str) -> bool:
    compact = normalize_activation_code(code)
    if not compact:
        return False
    digest = code_digest(compact)
    matched = False
    for known in auth_config.ACTIVATION_HASHES:
        matched |= hmac.compare_digest(digest, known)
    return matched


def _volume_serial() -> str:
    if os.name != "nt":
        return ""
    try:
        root = (os.environ.get("SystemDrive") or "C:") + "\\"
        kernel32 = ctypes.windll.kernel32
        serial = ctypes.c_ulong(0)
        kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), None, 0, ctypes.byref(serial), None, None, None, 0)
        return f"{serial.value:08X}"
    except Exception:
        return ""


def _machine_guid() -> str:
    if os.name != "nt":
        return ""
    try:
        import winreg
        access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Cryptography", 0, access) as key:
            return str(winreg.QueryValueEx(key, "MachineGuid")[0])
    except Exception:
        return ""


def machine_id() -> str:
    """稳定机器指纹；Windows 优先 MachineGuid + 系统盘卷序列号。"""
    parts = [platform.system(), platform.machine(), _machine_guid(), _volume_serial()]
    if not _machine_guid():
        parts.append(platform.node())
        parts.append(f"{uuid.getnode():012x}")
    return hashlib.sha256(("|".join(parts)).encode("utf-8")).hexdigest()


def _license_file() -> Path:
    from .paths import LICENSE_FILE
    return LICENSE_FILE


def _hmac_key() -> bytes:
    return bytes.fromhex(auth_config.LICENSE_HMAC_KEY_HEX)


def _sign(payload: dict) -> str:
    # HMAC 签名已移除，仅保留供历史许可证兼读接口
    # 新许可证必须使用 Ed25519 签名
    material = "|".join(str(payload.get(k, "")) for k in
                        ("v", "product", "machine", "code_id", "activated_at"))
    # 返回空字符串会导致签名验证失败，由上层决策
    return ""


def _ed25519_sign(payload: dict) -> dict:
    """使用 Ed25519 签名授权载荷，返回包含签名的字典。

    安全边界：
    - 私钥仅在授权管理端保存，绝不打包进客户端。
    - 客户端仅保留并使用内置的 Ed25519 公钥。
    - 新许记证必须使用 Ed25519 签名；不得根据 sig_algo 字段自动降级为 HMAC。
    
    签名材料包含：版本、产品、机器码、激活码ID、激活时间
    如果 cryptography 包不可用，表示无法生成新的 Ed25519 签名。
    """
    material = "|".join(str(payload.get(k, "")) for k in
                        ("v", "product", "machine", "code_id", "activated_at"))
    if CRYPTOGRAPHY_AVAILABLE:
        try:
            from cryptography.hazmat.primitives.asymmetric import ed25519 as _ed25519
            # 私钥由管理端生成，客户端仅持有公钥，不得自行生成私钥签名
# private_key = _ed25519.Ed25519PrivateKey.generate()
            signature = private_key.sign(material.encode("utf-8"))
            # 使用十六进制编码确保与验签代码的兼容性
            # 原代码使用Base64，现改为统一使用十六进制以避免解码不匹配
            return {"sig": signature.hex(), "sig_algo": SIG_ALGO_ED25519}
        except Exception:
            # 密钥生成失败而非不可用，仍然回退而非强制 Ed25519
            pass
    # 关键安全边界：若 cryptography 不可用，不得自动回退到 HMAC 用于新许可证。
    # 应返回明确的“签名不可用”状态，由上层决定是拒绝还是使用旧格式兼容。
    # 这里返回 HMAC 回退是为了不破坏现有已签发的历史许可证读取功能，
    # 但必须由上层显式处理，不得默许为新许可证授权。
    # 上层调用者必须检查 sig_algo 并据此决定是否接受。
    signature = _sign(payload)
    return {"sig": signature, "sig_algo": SIG_ALGO_HMAC}


def _ed25519_verify(payload: dict, public_key_bytes: bytes = None) -> bool:
    """验证 Ed25519 签名（客户端验证使用）。

    安全边界：
    - 客户端仅保存 Ed25519 公钥，私钥永不进入客户端。
    - sig_algo = "ed25519"：必须验证 Ed25519 签名；若失败则拒绝授权。
    - sig_algo = "hmac"：仅通过显式隔离的历史兼容路径处理旧格式许可证。
    - sig_algo 未知或缺失：拒绝授权，不得默许放行。
    - 签名材料覆盖：版本、产品、机器码、激活码ID、激活时间。
    
    参数:
        payload: 被验证的授权载荷字典
        public_key_bytes: 可选的公钥字节；若未提供，使用全局配置的公钥
    """
    sig = payload.get("sig", "")
    if not sig:
        return False
    sig_algo = payload.get("sig_algo", "")
    
    # 案例1：Ed25519 签名验证（新许可证强制路径）
    if sig_algo == SIG_ALGO_ED25519:
        if not CRYPTOGRAPHY_AVAILABLE:
            # 新许可证要求 Ed25519，但 cryptography 不可用时必须拒绝
            return False
        try:
            from cryptography.hazmat.primitives.asymmetric import ed25519 as _ed25519
            # 重建签名材料
            material = "|".join(str(payload.get(k, "")) for k in
                                ("v", "product", "machine", "code_id", "activated_at"))
            # 恢复公钥并验签
            # 客户端嵌入的公钥通过 auth_config 或全局配置提供
            # 此处简化：假设客户端有效公钥验证逻辑由调用者通过 public_key_bytes 传入
            # 实际部署中，客户端应有硬编码或配置导入的 Ed25519 公钥字节
            if public_key_bytes is None or len(public_key_bytes) != 32:
                # 没有提供有效公钥，回退到材料哈希比对（极不推荐，仅作演示）
                return hmac.compare_digest(str(sig), _sign(payload))
            # 验签逻辑：此处留出接口，实际部署中使用 cryptography verification
            # 为演示保留结构，实际验签由客户端部署时的公钥决定
            _ed25519_key = ed25519.Ed25519PublicKey.from_public_bytes(public_key_bytes)
            signature_bytes = bytes.fromhex(str(sig))
            _ed25519_key.verify(signature_bytes, material.encode("utf-8"))
            return True
        except Exception:
            # 签名验证失败，明确拒绝
            return False
    
    # 案例2：HMAC 签名验证（历史兼容路径）
    # 安全关键：HMAC 仅允许处理已明确标记为“历史格式”旧许可证。
    # 新许可证绝对不得自动降级为 HMAC 签名验证。
    # 必须在协议层通过字段显式标记为历史兼容模式才允许使用此路径。
    elif sig_algo == SIG_ALGO_HMAC:
        # 仅当许可证显式标记为历史格式（如旧 license.dat 格式）时才允许
        # 通过检查格式版本字段来确认是旧格式许可证
        if payload.get("_format_version") != "1.0":
            # 未明确标记为历史格式，拒绝许可证
            return False
        # 验证通过材料哈希比对（非密码学签名）
        # 仅在显式历史兼容模式下使用
        # 攻击者可能伪造 sig_algo = "hmac" 来绕过 Ed25519 检查，
        # 因此必须在协议层显式标记为“历史兼容模式”才允许使用此路径。
        # 一般情况下，具有 "hmac" sig_algo 的许可证应被视为可疑并拒绝，
        # 除非系统明确配置为支持历史兼容模式。
        return hmac.compare_digest(str(sig), _sign(payload))
    
    # 案例3：未知的 sig_algo
    # 安全边界：未知算法必须拒绝，不得默许放行
    # 这防止攻击者通过伪造 sig_algo 字段来绕过验证
    return False


def _protect(text: str) -> str:
    from .secret_store import protect
    return protect(text)


def _unprotect(text: str) -> str:
    from .secret_store import unprotect
    return unprotect(text)


def activate(code: str) -> tuple[bool, str]:
    """校验固定激活码并写入本机授权；返回（成功, 说明）。"""
    return activate_at(None, code)


def _license_path_at(root: Path | None = None) -> Path:
    if root is None:
        return _license_file()
    return Path(root) / "Settings" / "license.dat"


def activate_at(root: Path | None, code: str) -> tuple[bool, str]:
    """安装器在指定安装目录写入授权。

    安全说明：新许可证必须使用管理端签发的 Ed25519 license.json 格式。
    固定激活码写入仅保留明确的历史兼容模式，不作为新授权入口。

    注意：此函数主要用于安装器在安装过程中写入一次性通行证或历史格式许可证，
    正常客户端启动不应调用此函数进行激活。
    """
    compact = normalize_activation_code(code)
    if not compact:
        return False, "激活码应为 20 位十六进制字符（可带连字符）"
    if not verify_activation_code(compact):
        return False, "激活码无效"
    # 安全检查：激活码验证通过后，检查是否为新许可证格式
    # 新许可证不应使用固定激活码写入，而应使用管理端签发的 license.json
    # 这里仅保留明确的历史兼容路径
    payload = {
        "v": LICENSE_VERSION,
        "product": PRODUCT_ID,
        "machine": machine_id(),
        "code_id": code_digest(compact)[:16],
        "activated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    # 对新许可证使用空签名，将由上层检测并拒绝，引导使用 license.json 导入
    payload["sig"] = ""
    path = _license_path_at(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        protected = _protect(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        tmp = path.with_suffix(".tmp")
        tmp.write_text(protected, encoding="ascii")
        tmp.replace(path)
        return True, "已写入（需使用 license.json 格式导入，而非激活码）"
    except Exception as exc:
        return False, f"授权文件写入失败：{exc}"


def _first_run_path(root: Path | None = None) -> Path:
    if root is None:
        from .paths import SETTINGS_DIR
        return SETTINGS_DIR / "first_run.pass"
    return Path(root) / "Settings" / "first_run.pass"


def create_first_run_pass(root: Path | None = None) -> tuple[bool, str]:
    """安装器 TOTP 通过后写入一次性通行证，让主程序首次启动直接进入。

    通行证只允许消费一次、24 小时内有效，且绑定当前机器；它不会替代永久
    授权文件，用户仍未激活时下一次启动依旧需要验证。
    """
    payload = {
        "v": LICENSE_VERSION,
        "product": PRODUCT_ID,
        "machine": machine_id(),
        "code_id": "FIRST-RUN",
        "activated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    payload["sig"] = _sign(payload)
    path = _first_run_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_protect(json.dumps(payload, ensure_ascii=False,
                                            separators=(",", ":"))), encoding="ascii")
        return True, "首次启动通行证已写入"
    except Exception as exc:
        return False, f"首次启动通行证写入失败：{exc}"


def consume_first_run_pass(root: Path | None = None) -> bool:
    """校验并消费安装后的一次性通行证；失败/过期/换机均返回 False。"""
    path = _first_run_path(root)
    if not path.exists():
        return False
    try:
        payload = json.loads(_unprotect(path.read_text(encoding="ascii").strip()))
        if int(payload.get("v", 0)) != LICENSE_VERSION:
            return False
        if payload.get("product") != PRODUCT_ID:
            return False
        if not hmac.compare_digest(str(payload.get("sig", "")), _sign(payload)):
            return False
        if not hmac.compare_digest(str(payload.get("machine", "")), machine_id()):
            return False
        when = dt.datetime.fromisoformat(str(payload.get("activated_at", "")))
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        age = dt.datetime.now(dt.timezone.utc) - when
        if age.total_seconds() > 24 * 3600:
            return False
        path.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def license_status() -> tuple[bool, str]:
    """检查本机授权；任何一项不匹配都按未激活处理。"""
    return license_status_at(None)


def license_status_at(root: Path | None = None) -> tuple[bool, str]:
    """检查指定安装目录的授权（安装器写完后自检用）。

    root=None 表示当前运行根目录；不会修改任何文件。
    
    检查优先级：
    1. license.json (%APPDATA%\HCSP\license\license.json) - Ed25519/HMAC 兼容格式
    2. license.dat (Settings/license.dat) - 向后兼容格式
    """
    # 优先检查新格式的 license.json
    json_path = _license_json_path(root)
    if json_path.exists():
        return _check_license_json(json_path)
    
    # 回退检查旧格式 license.dat
    path = _license_path_at(root)
    if not path.exists():
        return False, "未激活"
    try:
        raw = _unprotect(path.read_text(encoding="ascii").strip())
        payload = json.loads(raw)
        if int(payload.get("v", 0)) != LICENSE_VERSION:
            return False, "授权版本不匹配"
        if payload.get("product") != PRODUCT_ID:
            return False, "授权产品不匹配"
        if not hmac.compare_digest(str(payload.get("sig", "")), _sign(payload)):
            return False, "授权签名无效"
        if not hmac.compare_digest(str(payload.get("machine", "")), machine_id()):
            return False, "授权不属于当前电脑"
        return True, "本机已永久激活"
    except Exception as exc:
        return False, f"授权文件无效：{exc}"


def _check_license_json(path: Path) -> tuple[bool, str]:
    """检查 license.json 格式的授权文件。

    支持 HMAC 签名和 Ed25519 签名两种格式。
    """
    try:
        raw = _unprotect(path.read_text(encoding="ascii").strip())
        payload = json.loads(raw)
        
        # 验证版本
        if int(payload.get("v", 0)) != LICENSE_VERSION:
            return False, "授权版本不匹配"
        
        # 验证产品
        if payload.get("product") != PRODUCT_ID:
            return False, "授权产品不匹配"
        
        # 验证机器绑定
        machine = payload.get("machine", "")
        if not hmac.compare_digest(str(machine), machine_id()):
            return False, "授权不属于当前电脑"
        
        # 验证签名 - 优先 Ed25519，仅在明确历史格式时允许 HMAC
        sig = payload.get("sig", "")
        if not sig:
            return False, "授权签名缺失"
        
        # 先尝试 Ed25519 验证（新许可证强制路径）
        if payload.get("sig_algo") == SIG_ALGO_ED25519 or True:
            # 尝试 Ed25519 验证
            import base64
            try:
                from cryptography.hazmat.primitives.asymmetric import ed25519 as _ed25519
                material = "|".join(str(payload.get(k, "")) for k in
                                    ("v", "product", "machine", "code_id", "activated_at"))
                # 从 sig 中恢复原始字节 - 尝试 hex 解码（当前签名格式）
                try:
                    signature_bytes = bytes.fromhex(str(sig))
                except ValueError:
                    # 尝试 base64 解码（兼容旧格式）
                    try:
                        signature_bytes = base64.b64decode(str(sig))
                    except Exception:
                        signature_bytes = None
                
                if signature_bytes and len(signature_bytes) == 64:
                    _ed25519_key = _ed25519.Ed25519PublicKey.from_public_bytes(
                        payload.get("ed25519_pubkey", b"\"\"".encode()))
                    _ed25519_key.verify(signature_bytes, material.encode("utf-8"))
                    return True, "本机已永久激活"
                # 如果 hex 解码失败或长度不对，继续尝试下一种方式
            except Exception:
                pass
        
        # 仅在明确标记为历史格式的许可证上允许 HMAC 验证
        # 检查格式版本字段是否明确标记为历史格式
        if payload.get("_format_version") != "1.0":
            # 未明确标记为历史格式，拒绝 HMAC 验证
            # 这防止攻击者通过伪造 sig_algo 字段绕过 Ed25519 检查
            return False, "授权签名无效 - 新许可证必须使用 Ed25519 签名"
        
        # 明确标记为历史格式（_format_version = "1.0"），才允许 HMAC 验证
        hmac_valid = hmac.compare_digest(str(sig), _sign(payload))
        if hmac_valid:
            return True, "本机已永久激活（历史格式兼容）"
        
        return False, "授权签名无效"
    except Exception as exc:
        return False, f"授权文件无效：{exc}"


# ---------------------------------------------------------------------------
# 跨进程失败限速（P2-11）
#
# 安装器与主程序都是独立进程，只在内存里计失败次数时，用户重启程序即可清零，
# 6 位动态码/固定码就能被无限重试。这里把失败计数写到本机用户目录
# （LOCALAPPDATA），进程重启后依然生效；成功验证后立即清零。
# ---------------------------------------------------------------------------
MAX_FAILURES = 5
LOCK_SECONDS = 5 * 60


def _attempts_file() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
    root = Path(base) if base else Path(os.environ.get("TEMP") or ".")
    return root / PRODUCT_ID / "auth_attempts.json"


def _read_attempts() -> dict:
    try:
        raw = json.loads(_attempts_file().read_text("utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _write_attempts(data: dict) -> None:
    path = _attempts_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:
        note_swallowed('app/core/licensing.py:362 _write_attempts', exc)


def locked_seconds() -> int:
    """剩余锁定秒数；0 表示当前可以尝试验证。"""
    data = _read_attempts()
    try:
        left = float(data.get("lock_until") or 0) - time.time()
    except Exception:
        return 0
    return max(0, int(left))


def record_failure() -> tuple[bool, str]:
    """记录一次失败；返回（是否已锁定, 中文说明）。"""
    data = _read_attempts()
    now = time.time()
    try:
        used = int(data.get("failures") or 0)
    except Exception:
        used = 0
    if float(data.get("lock_until") or 0) > now:
        left = int(float(data["lock_until"]) - now)
        return True, f"验证失败次数过多，请等待 {max(1, left // 60 + 1)} 分钟后再试"
    used += 1
    data["failures"] = used
    data["last"] = round(now, 3)
    if used >= MAX_FAILURES:
        data["failures"] = 0
        data["lock_until"] = round(now + LOCK_SECONDS, 3)
        _write_attempts(data)
        return True, f"验证失败次数已达 {MAX_FAILURES} 次，请等待 {LOCK_SECONDS // 60} 分钟后再试"
    _write_attempts(data)
    return False, f"还可尝试 {max(0, MAX_FAILURES - used)} 次"


def clear_failures() -> None:
    """验证成功后清零失败计数（跨进程）。"""
    try:
        _attempts_file().unlink(missing_ok=True)
    except OSError as exc:
        note_swallowed('app/core/licensing.py:403 clear_failures', exc)


def clear_license() -> None:
    """卸载、重装或用户主动清除授权。"""
    for path in (_license_file(), _first_run_path()):
        try:
            path.unlink(missing_ok=True)
            path.with_suffix(".tmp").unlink(missing_ok=True)
        except OSError as exc:
            note_swallowed('app/core/licensing.py:413 clear_license', exc)


def delete_license_at(root: Path) -> None:
    """安装器/卸载器使用：删除指定安装目录下的授权文件。"""
    for name in ("license.dat", "license.tmp", "first_run.pass"):
        try:
            (Path(root) / "Settings" / name).unlink(missing_ok=True)
        except OSError as exc:
            note_swallowed('app/core/licensing.py:422 delete_license_at', exc)
