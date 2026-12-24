"""授权管理端工具：Ed25519 密钥对生成与许可证签发（仅管理端使用，绝不打包进客户端）。

安全边界：
- 私钥只保存在本机 ``authority.priv``（已被 .gitignore 忽略），随安装包分发的客户端
  只携带对应的公钥（见 ``app/core/auth_config.py`` 的 ``LICENSE_ED25519_PUBKEY_HEX``）。
- 本目录位于 ``tools/admin/``，PyInstaller 打包清单（app.spec / app_onedir.spec）只收集
  ``app`` 包与指定 datas，不会把 ``tools/`` 打进客户端。
- 私钥一旦泄露必须重新生成密钥对并更换客户端内嵌公钥、发布完整更新包。

用法：
    python tools/admin/license_authority/keygen.py            # 首次生成密钥对
    python tools/admin/license_authority/sign_license.py \
        --machine <机器码> --license-id HCSP-0001 --out license.json [--features swap]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa: E402

PRIV_FILE = HERE / "authority.priv"
PUB_FILE = HERE / "authority.pub"


def load_private() -> ed25519.Ed25519PrivateKey:
    if not PRIV_FILE.exists():
        raise SystemExit("私钥不存在，请先运行 keygen.py 生成")
    raw = bytes.fromhex(PRIV_FILE.read_text(encoding="utf-8").strip())
    return ed25519.Ed25519PrivateKey.from_private_bytes(raw)


def keygen() -> None:
    if PRIV_FILE.exists():
        print("私钥已存在，不覆盖：", PRIV_FILE)
        return
    priv = ed25519.Ed25519PrivateKey.generate()
    PRIV_FILE.write_text(priv.private_bytes_raw().hex(), encoding="utf-8")
    PUB_FILE.write_text(priv.public_key().public_bytes_raw().hex(), encoding="utf-8")
    PRIV_FILE.chmod(0o600)
    print("已生成密钥对：")
    print("  私钥", PRIV_FILE, "（保密，勿入库/勿打包）")
    print("  公钥", PUB_FILE)
    print("  公钥 hex =", priv.public_key().public_bytes_raw().hex())


if __name__ == "__main__":
    keygen()
