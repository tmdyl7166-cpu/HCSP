#!/usr/bin/env python3
"""HCSP Phase F Windows测试 - 授权系统完整验证"""
import os
import sys
import json
import time
from pathlib import Path

os.chdir('D:\\A\\HCSP')

print("=" * 70)
print("HCSP Phase F: Windows授权系统测试")
print("=" * 70)

tests_passed = 0
tests_total = 0

def test(name, condition, detail=""):
    global tests_passed, tests_total
    tests_total += 1
    if condition:
        print(f"  ✓ 测试 {tests_total}: {name} - 通过 {detail}")
        tests_passed += 1
    else:
        print(f"  ✗ 测试 {tests_total}: {name} - 失败 {detail}")
        # Don't exit, continue to report all results

# Test 1: 环境准备
print("\n[测试 1] 环境准备")
print("  - 检查 Python 版本...")
import platform
print(f"    Python {platform.python_version()} on {platform.system()}")
test("Python 3.12+ 环境", platform.python_version().startswith("3.12"))

# Test 2: TOTP密钥已移除
print("\n[测试 2] TOTP密钥移除")
from app.core.auth_config import get_totp_secret_base32
key = get_totp_secret_base32()
test("TOTP密钥返回空字符串", key == "", f"实际: {repr(key)}")

# Test 3: 许可证文件路径
print("\n[测试 3] 许可证文件路径")
from app.core.paths import LICENSE_FILE
license_path = str(LICENSE_FILE)
expected_path = str(Path(os.environ.get("APPDATA", "")) / "HCSP" / "license" / "license.json")
test("许可证路径为 %APPDATA%\\HCSP\\license\\license.json", 
     license_path == expected_path, f"实际: {license_path}")

# Test 4: 授权常量
print("\n[测试 4] 授权常量")
from app.core.licensing import LICENSE_FORMAT_VERSION, TRUSTED_LICENSE_VERSIONS, SIG_ALGO_ED25519, SIG_ALGO_HMAC
test("LICENSE_FORMAT_VERSION = 1.0", LICENSE_FORMAT_VERSION == "1.0")
test("TRUSTED_LICENSE_VERSIONS = {1.0}", TRUSTED_LICENSE_VERSIONS == {"1.0"})
test("SIG_ALGO_ED25519 = ed25519", SIG_ALGO_ED25519 == "ed25519")
test("SIG_ALGO_HMAC = hmac", SIG_ALGO_HMAC == "hmac")

# Test 5: 许可证格式验证 - 有效许可证
print("\n[测试 5] 许可证格式验证 - 有效许可证")
from app.core.licensing import _license_validate_format
valid_payload = {
    "v": 1,
    "product": "HCSP",
    "machine": "test_machine_id",
    "code_id": "test_code_id",
    "activated_at": 1700000000,
    "sig_algo": "ed25519",
    "format_version": "1.0"
}
ok, msg = _license_validate_format(valid_payload)
test("有效许可证格式通过", ok == True, msg)

# Test 6: 许可证格式验证 - 无效（缺少字段）
print("\n[测试 6] 许可证格式验证 - 缺少字段")
invalid_payload = {"v": 1}
ok, msg = _license_validate_format(invalid_payload)
test("缺少字段被拒绝", ok == False, msg)

# Test 7: 许可证格式验证 - 错误版本
print("\n[测试 7] 许可证格式验证 - 错误版本")
wrong_ver_payload = dict(valid_payload, format_version="2.0")
ok, msg = _license_validate_format(wrong_ver_payload)
test("错误版本被拒绝", ok == False, msg)

# Test 8: main.py 有 license 检查
print("\n[测试 8] 主程序启动流程")
with open('app/main.py', 'r', encoding='utf-8') as f:
    main_content = f.read()
test("main.py 包含 license_status()", "license_status()" in main_content)
test("main.py 包含 ensure_licensed()", "ensure_licensed" in main_content)

# Test 9: licensing 模块导入
print("\n[测试 9] licensing 模块导入")
try:
    from app.core.licensing import license_status as ls
    test("license_status 可导入", True)
except ImportError:
    test("license_status 可导入", False)

# Test 10: _ed25519_verify 函数存在
print("\n[测试 10] Ed25519验证函数")
from app.core.licensing import _ed25519_verify
test("_ed25519_verify 可用", _ed25519_verify is not None)

print("\n" + "=" * 70)
print(f"测试结果: {tests_passed}/{tests_total} 通过")
if tests_passed == tests_total:
    print("全部测试通过! ✓")
else:
    print("部分测试失败, 请检查上述结果")
print("=" * 70)