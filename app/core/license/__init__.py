"""HCSP 客户端授权信任包（新架构）。

职责拆分：
- ``models``：许可证载荷模型与确定性序列化；
- ``device_identity``：本机设备指纹；
- ``trust``：客户端内嵌公钥信任锚（仅公钥）；
- ``signature_verifier``：Ed25519 验签；
- ``storage``：许可证持久化（原子写、备份、损坏拒绝、迁移边界）；
- ``validator``：格式 / 产品 / 设备 / 字段 / 签名综合校验；
- ``manager``：对外门面，供界面与启动门禁调用。

安全边界：
- 客户端只持有公钥；私钥、TOTP 种子、激活码哈希均不属于本包；
- 新许可证只接受 ``ed25519``；HMAC / 固定码 / 裸签一律拒绝；
- 公钥只来自内嵌信任锚，不从许可证载荷读取并信任。
"""
from __future__ import annotations

from .manager import LicenseManager, get_manager

__all__ = ["LicenseManager", "get_manager"]
