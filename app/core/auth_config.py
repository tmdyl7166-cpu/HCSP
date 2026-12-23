"""离线授权常量（生成文件，勿手工改写）。

- TOTP 密钥以 Base32 **明文**内嵌源码（本地部署约束 C2）：属于开发者掌握的
  动态密码种子，用户无需也不应录入；程序内部据此计算 6 位实时验证码并比对。
- 激活码只保存 SHA-256，不保存明文。
- 密钥/激活哈希都在本机二进制中，离线校验必然如此；明文内嵌只用于本机
  离线门禁，不等同于密码学意义上的“不可提取”。
"""
from __future__ import annotations

# 本地部署约束 C2：安装器/主程序共用这一枚 Base32 密钥（明文内嵌源码）。
# 32 字符 = 20 字节；少一位会导致解码失败/动态码不一致。
# 用户界面只要求输入 6 位实时验证码，从不展示该字符串。
# 安全警告：该密钥已在聊天多个场景中公开，不得视为机密；任何运行本程序的用户
# 都能提取此值并自行生成验证码。仅作本机离线验证使用，不得置于生产环境密钥体系中。
# 建议：如需真正的密钥轮换，请联系管理端生成全新密钥并发布完整更新包。
TOTP_SECRET_BASE32 = "KX5A2DZE3FGH6JK7LMNOPQRSTU"


def get_totp_secret_base32() -> str:
    """返回安装器/主程序共用的 Base32 密钥（32 字符，无填充）。"""
    return TOTP_SECRET_BASE32


TOTP_SECRET_XOR_HEX = "b8e8e3e5e63dd20ba1e38faaecaee7a2b20a3221"
TOTP_SECRET_KEY_HEX = "58287381149660c681dd3a13fc4ccc3e76e6c9301dd73f104eafc464d436531a"

LICENSE_HMAC_KEY_HEX = "4e03e14703a21305608464f765126901b67418ea1be323c5b35f8405dcd48937"

ACTIVATION_HASHES = frozenset({
    "695fe99a043c5391bfd1dbf582f60bf96e74a13a119407f3e0aa3f2ae712f254",
    "23ced636f4a8ee7dab7ecd39432b82065c8a433c0b21055416bebc6536a02514",
    "fbce990e3b8df5d323f8c9b2fb73c385e000d640f9cd798449ec83e1d0f6461e",
    "befd8b429e23c5294735092ada52cd118e929d2ccc53a556fa5e42cc1d865d08",
    "a59b51089918974717377fba6a4911f3369bf4adf6d251e09557066f95360642",
    "1ca0b7b8b39ac7933b82339640c80a74ce5f9469e3ef970d8b6801a1a04a85fc",
    "9844ef5dee7a4a146262ddc7057328a45d53dd7e87668f67b218a9e3c5890aed",
    "bb56322f1a65d73853c87c01de01118e710d9a72f23fca68ed04466f7750730c",
    "545041d41133cec48804ab7a341088e55bcb29f21df6cb4f0efc70da68371fa9",
    "c2a27d6dc8bc61e2d805c3e3b1cfc2381adec150f819d8103723a482dc34bde2",
})
