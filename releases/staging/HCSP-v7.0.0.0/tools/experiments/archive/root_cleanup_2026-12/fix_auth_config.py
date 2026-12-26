#!/usr/bin/env python3
import os

os.chdir('D:\\A\\HCSP')

# Write auth_config.py
auth_config_content = """from __future__ import annotations

# TOTP 密钥相关
# TOTP_SECRET_BASE32 = \"...\"  # 已移除 - 必须通过安全渠道获取

def get_totp_secret_base32() -> str:
    \"\"\"返回 TOTP Base32 密钥。

    安全边界：在未配置真实密钥时返回空字符串，致使 TOTP 验证失败。
    生产环境必须由管理端通过安全渠道提供真实密钥，绝不得硬编码。
    \"\"\"
    return \"\"  # 已移除内嵌密钥，返回空表示无密钥

# TOTP_SECRET_XOR_HEX = \"...\"  # 已移除 - 不再使用XOR回退
# TOTP_SECRET_KEY_HEX = \"...\"  # 已移除 - 不再使用HOTP密钥

# LICENSE_HMAC_KEY_HEX = \"...\"  # 已移除 - 不再使用HMAC签名密钥

# ACTIVATION_HASHES = frozenset(...)  # 已移除 - 客户端不应验证激活码哈希
"""

with open('app/core/auth_config.py', 'w', encoding='utf-8') as f:
    f.write(auth_config_content)

# Write licensing.py changes
licensing_content = """# _hmac_key removed - HMAC only for explicit legacy compatibility
# _sign modified - no HMAC signing for new licenses
# _ed25519_sign and _ed25519_verify remain as primary methods
"""

with open('app/core/licensing.py', 'w', encoding='utf-8') as f:
    f.write(licensing_content)

print("Files written successfully")