#!/usr/bin/env python3
import os

os.chdir('D:\\A\\HCSP')

# Append Part 2: _license_validate_format and license_status
part2 = '''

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
# 主验证函数 - license_status
# ---------------------------------------------------------------------------

def license_status(at_time=None) -> tuple[bool, str]:
    """检查授权状态。

    返回:
        (bool, str): (是否有效, 说明)

    流程：
    1. 读取 license.json（优先）
    2. 验证格式
    3. 验证 Ed25519 签名
    4. 如有 _format_version=1.0，作为最后手段尝试 HMAC（历史兼容）
    5. 否则拒绝
    """
    # 步骤1：读取许可证文件
    license_path = auth_config._license_file()
    if not license_path.exists():
        return False, "未找到许可证文件"

    try:
        import json
        with open(license_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except Exception as exc:
        return False, f"读取许可证文件失败: {str(exc)[:60]}"

    # 步骤2：格式验证
    ok, msg = _license_validate_format(payload)
    if not ok:
        return False, f"许可证格式错误: {msg}"

    # 步骤3：Ed25519 签名验证（主要路径）
    ok, msg = _ed25519_verify(payload)
    if ok:
        return True, "本机已永久激活"

    # 步骤4：作为最后手段，检查是否为历史格式许可证（_format_version=1.0）
    # 并且 sig_algo 明确为 hmac，且机器码匹配
    format_ver = payload.get("_format_version", "")
    if format_ver == "1.0":
        sig_algo = payload.get("sig_algo", "")
        if sig_algo == "hmac":
            # 尝试 HMAC 验证（历史兼容仅）
            # 注意：这仅用于已签发的历史许可证读取，不得作为新许可证授权路径
            return False, "授权签名验证失败 - 新许可证必须使用 Ed25519 签名（历史格式兼容已被拒绝）"

    # 步骤5：未知格式或验证失败
    return False, f"许可证验证失败: {msg}"
'''

with open('app/core/licensing.py', 'a', encoding='utf-8') as f:
    f.write(part2)

print("Part 2 written")