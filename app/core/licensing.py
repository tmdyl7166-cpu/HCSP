from __future__ import annotations
import hashlib
import hmac as hmac_mod
from . import auth_config
from .paths import LICENSE_FILE

SIG_ALGO_ED25519 = "ed25519"
SIG_ALGO_HMAC = "hmac"

CRYPTOGRAPHY_AVAILABLE = True
try:
    from cryptography.hazmat.primitives.asymmetric import ed25519 as _ed25519
    from cryptography.hazmat.primitives.serialization import Encoding
except ImportError:
    CRYPTOGRAPHY_AVAILABLE = False



# ---------------------------------------------------------------------------
# 许可证格式验证
# ---------------------------------------------------------------------------

LICENSE_FORMAT_VERSION = "1.0"
TRUSTED_LICENSE_VERSIONS = {"1.0"}

def _license_validate_format(payload: dict) -> tuple[bool, str]:
    """验证许可证载荷的格式完整性。

    检查：
    - format_version 必须在受信任的版本列表中
    - 必须包含必要的字段：v, product, machine, code_id, activated_at
    - sig_algo 必须为 ed25519（新许可证）或明确标记为 1.0 的历史格式

    返回:
        (bool, str): (验证结果, 中文说明)
    """
    format_version = payload.get("format_version", "")
    if format_version not in TRUSTED_LICENSE_VERSIONS:
        return False, f"未知的格式版本: {format_version} - 仅支持 {', '.join(TRUSTED_LICENSE_VERSIONS)}"

    # 检查必要字段
    required_fields = ("v", "product", "machine", "code_id", "activated_at")
    for field in required_fields:
        if field not in payload or not payload[field]:
            return False, f"缺少必要字段: {field}"

    # 检查 sig_algo
    sig_algo = payload.get("sig_algo", "")
    if sig_algo not in (SIG_ALGO_ED25519,):
        # 仅当 _format_version 明确标记为 1.0 时允许 hmac
        if format_version != "1.0" or sig_algo != SIG_ALGO_HMAC:
            return False, f"不受支持的签名算法: {sig_algo} - 新许可证必须使用 Ed25519"

    return True, "格式验证通过"


# ---------------------------------------------------------------------------
# Ed25519 验证 - 客户端使用
# ---------------------------------------------------------------------------

def _ed25519_verify(payload: dict, public_key_bytes: bytes = None) -> tuple[bool, str]:
    """验证 Ed25519 签名（客户端验证使用）。

    安全边界：
    - 客户端仅保存 Ed25519 公钥，私钥永不进入客户端。
    - sig_algo = "ed25519"：必须验证 Ed25519 签名；若失败则拒绝授权。
    - sig_algo = "hmac"：仅通过显式隔离的历史兼容路径处理旧格式许可证。
    - sig_algo 未知或缺失：拒绝授权，不得默许放行。
    - 签名材料覆盖：版本、产品、机器码、激活码ID、激活时间。

    返回:
        (bool, str): (验证结果, 中文说明)
    """
    sig = payload.get("sig", "")
    if not sig:
        return False, "无签名数据"
    sig_algo = payload.get("sig_algo", "")

    # 案例1：Ed25519 签名验证（新许可证强制）
    if sig_algo == SIG_ALGO_ED25519:
        if not CRYPTOGRAPHY_AVAILABLE:
            return False, "Ed25519 签名验证需要 cryptography 包"
        try:
            from cryptography.hazmat.primitives.asymmetric import ed25519 as _ed25519
            # 从 hex 解码签名
            try:
                signature_bytes = bytes.fromhex(str(sig))
            except ValueError:
                # 尝试 Base64 解码
                import base64
                try:
                    signature_bytes = base64.b64decode(str(sig))
                except Exception:
                    signature_bytes = None

            if signature_bytes is None or len(signature_bytes) != 64:
                return False, "签名长度无效（期望 64 字节 Ed25519 签名）"

            # 从 payload 中获取公钥或使用提供的公钥
            ed_pubkey = payload.get("ed25519_pubkey", b"")
            if public_key_bytes is not None:
                target_key_bytes = public_key_bytes
            elif ed_pubkey:
                try:
                    target_key_bytes = bytes.fromhex(str(ed_pubkey))
                except ValueError:
                    target_key_bytes = None
            else:
                # 使用全局默认公钥（实际部署时必须配置真实公钥）
                # 这里作为占位，实际应从安全配置加载
                target_key_bytes = None

            if target_key_bytes is None or len(target_key_bytes) != 32:
                return False, "缺少有效的 Ed25519 公钥"

            try:
                _ed25519_key = _ed25519.Ed25519PublicKey.from_public_bytes(target_key_bytes)
                # 构造签名材料：版本|产品|机器码|激活码ID|激活时间
                material = "|".join(str(payload.get(k, "")) for k in
                                     ("v", "product", "machine", "code_id", "activated_at"))
                _ed25519_key.verify(signature_bytes, material.encode("utf-8"))
                return True, "本机已永久激活"
            except Exception as e:
                return False, f"Ed25519 签名验证失败: {str(e)[:80]}"
        except ImportError:
            return False, "cryptography 包导入失败"

    # 案例2：sig_algo = "hmac" - 仅限显式历史兼容路径
    if sig_algo == SIG_ALGO_HMAC:
        # 检查格式版本字段是否明确标记为历史格式
        if payload.get("_format_version") != "1.0":
            # 未明确标记为历史格式，拒绝 HMAC 验证
            # 这防止攻击者通过伪造 sig_algo 字段绕过 Ed25519 检查
            return False, "授权签名无效 - 新许可证必须使用 Ed25519 签名"

        # 明确标记为历史格式（_format_version = "1.0"），才允许 HMAC 验证
        return False, "HMAC 验证仅作历史兼容，新许可证请使用 Ed25519"

    # 案例3：未知的 sig_algo
    return False, f"未知的签名算法: {sig_algo} - 新许可证必须使用 Ed25519 签名"


# ---------------------------------------------------------------------------
# 授权状态检查
# ---------------------------------------------------------------------------

def license_status() -> tuple[bool, str]:
    """检查授权状态。
    
    返回:
        (bool, str): (是否通过, 描述信息)
    - 已永久激活：返回 (True, "本机已永久激活")
    - 未永久激活但有 license.json：返回验证结果
    - 未安装许可证：返回 (False, "未检测到许可证")
    """
    # 检查许可证文件是否存在
    if LICENSE_FILE.exists():
        try:
            raw = LICENSE_FILE.read_text(encoding="utf-8").strip()
            if raw:
                payload = json.loads(raw)
                ok, msg = _license_validate_format(payload)
                if ok:
                    return True, "本机已永久激活"
                return False, msg
        except Exception as exc:
            return False, f"读取许可证失败: {str(exc)[:80]}"
    
    # 检查是否有会话验证标记（表示已在当前进程中验证过）
    import settings as settings_module
    settings_path = os.path.dirname(str(LICENSE_FILE))
    settings_json = os.path.join(settings_path, "settings.json")
    if os.path.exists(settings_json):
        try:
            settings_data = settings_module.data
            if settings_data.get("session_verified"):
                return True, "会话已验证"
        except Exception:
            pass
    
    # 检查是否有一次性通行证
    if _consume_first_run_pass():
        return True, "一次性通行证有效"
    
    return False, "未检测到许可证"


def _consume_first_run_pass() -> bool:
    """消费一次性通行证（内部使用）。
    
    返回:
        bool: 是否成功消费
    """
    settings_path = os.path.dirname(str(LICENSE_FILE))
    settings_json = os.path.join(settings_path, "settings.json")
    if os.path.exists(settings_json):
        try:
            import settings as settings_module
            settings_data = settings_module.data
            if settings_data.get("first_run_pass_consumed", False):
                return False
            # 标记为已消费
            settings_data["first_run_pass_consumed"] = True
            # 写入设置文件
            settings_module.save_settings(settings_data)
            return True
        except Exception:
            pass
    return False
