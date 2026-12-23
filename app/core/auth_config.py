from __future__ import annotations

# TOTP 密钥相关
# TOTP_SECRET_BASE32 = "..."  # 已移除 - 必须通过安全渠道获取

def get_totp_secret_base32() -> str:
    """返回 TOTP Base32 密钥。

    安全边界：在未配置真实密钥时返回空字符串，致使 TOTP 验证失败。
    生产环境必须由管理端通过安全渠道提供真实密钥，绝不得硬编码。
    """
    return ""  # 已移除内嵌密钥，返回空表示无密钥

# TOTP_SECRET_XOR_HEX = "..."  # 已移除 - 不再使用XOR回退
# TOTP_SECRET_KEY_HEX = "..."  # 已移除 - 不再使用HOTP密钥

# LICENSE_HMAC_KEY_HEX = "..."  # 已移除 - 不再使用HMAC签名密钥

# ACTIVATION_HASHES = frozenset(...)  # 已移除 - 客户端不应验证激活码哈希
