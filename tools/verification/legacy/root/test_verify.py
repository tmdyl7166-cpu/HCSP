#!/usr/bin/env python3
"""HCSP 授权系统验证测试"""
import sys
import os

os.chdir('D:\\A\\HCSP')

print("=" * 60)
print("HCSP 授权系统验证测试")
print("=" * 60)

# Test 1: auth_config - TOTP key removed
print("\n[测试 1] TOTP密钥移除验证")
from app.core.auth_config import get_totp_secret_base32
key = get_totp_secret_base32()
if key == "":
    print("  ✓ 通过: TOTP密钥已移除，返回空字符串")
else:
    print(f"  ✗ 失败: 仍有密钥: {repr(key)}")
    sys.exit(1)

# Test 2: licensing constants
print("\n[测试 2] 授权常量验证")
from app.core.licensing import LICENSE_FORMAT_VERSION, TRUSTED_LICENSE_VERSIONS, SIG_ALGO_ED25519, SIG_ALGO_HMAC
if LICENSE_FORMAT_VERSION == "1.0" and TRUSTED_LICENSE_VERSIONS == {"1.0"}:
    print(f"  ✓ 通过: 格式版本 {LICENSE_FORMAT_VERSION}")
else:
    print(f"  ✗ 失败: 格式版本错误 {LICENSE_FORMAT_VERSION} {TRUSTED_LICENSE_VERSIONS}")
    sys.exit(1)

if SIG_ALGO_ED25519 == "ed25519" and SIG_ALGO_HMAC == "hmac":
    print(f"  ✓ 通过: 签名算法设置正确")
else:
    print(f"  ✗ 失败: 签名算法错误")
    sys.exit(1)

# Test 3: paths - license.json location
print("\n[测试 3] 许可证文件路径验证")
from app.core.paths import LICENSE_FILE
license_path = str(LICENSE_FILE)
if "\\AppData\\Roaming\\HCSP\\license\\license.json" in license_path:
    print(f"  ✓ 通过: 许可证路径正确: {license_path}")
else:
    print(f"  ✗ 失败: 许可证路径错误: {license_path}")
    sys.exit(1)

# Test 4: main.py has license check
print("\n[测试 4] 主程序启动流程验证")
with open('app/main.py', 'r', encoding='utf-8') as f:
    content = f.read()
if 'license_status()' in content:
    print("  ✓ 通过: main.py 包含 license_status() 检查")
else:
    print("  ✗ 失败: main.py 缺少 license_status() 检查")
    sys.exit(1)

if 'ensure_licensed' in content:
    print("  ✓ 通过: main.py 包含 ensure_licensed() 调用")
else:
    print("  ✗ 失败: main.py 缺少 ensure_licensed() 调用")
    sys.exit(1)

print("\n" + "=" * 60)
print("所有验证测试通过!")
print("=" * 60)