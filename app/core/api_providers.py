"""统一 API 供应商配置中心（Phase D）。

在既有 ``image_ai`` 供应商注册表（YL1–YL5：vidu / gemini / gpt / alibaba / alibaba_cloud）
之上叠加说明书要求的配置字段：类型、超时、最大重试、并发上限、默认服务映射。

设计原则：
- **不破坏旧配置**：Base URL / 模型 / 加密密钥仍复用 ``image_ai`` 现有的设置键与 DPAPI 存储；
  本模块只把新增字段存入 ``api_provider_configs``，并可按需从旧配置迁移默认值。
- **环境变量密钥**：``HCSP_API_KEY_<KEY>``（如 ``HCSP_API_KEY_YL3API``）优先于加密存储，
  便于部署时注入而不把密钥写进 Settings。
- **只读探测不扣费**：五级测试见 ``app/ai/cloud_llm.py::probe_levels``。
"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass

from . import image_ai
from .settings import settings

SETTINGS_KEY = "api_provider_configs"
ENV_PREFIX = "HCSP_API_KEY_"

ROLE_KEYS = ("default_image", "default_video", "default_llm")
ROLE_LABELS = {"image": "作图", "video": "视频", "llm": "文字规划"}

# 每个供应商的出厂默认值（只描述新增字段；Base URL / 模型走 image_ai）
_DEFAULTS: dict[str, dict] = {
    "YL1API": {"timeout_s": 60.0, "max_retries": 1, "concurrency": 1,
               "default_image": False, "default_video": True, "default_llm": False,
               "llm_model": ""},
    "YL2API": {"timeout_s": 45.0, "max_retries": 1, "concurrency": 1,
               "default_image": False, "default_video": False, "default_llm": True,
               "llm_model": "gemini-2.5-flash"},
    "YL3API": {"timeout_s": 45.0, "max_retries": 1, "concurrency": 1,
               "default_image": True, "default_video": False, "default_llm": False,
               "llm_model": "gpt-4o-mini"},
    "YL4API": {"timeout_s": 45.0, "max_retries": 1, "concurrency": 1,
               "default_image": False, "default_video": False, "default_llm": False,
               "llm_model": "qwen-plus"},
    "YL5API": {"timeout_s": 60.0, "max_retries": 1, "concurrency": 1,
               "default_image": False, "default_video": False, "default_llm": False,
               "llm_model": ""},
}

_KIND_BY_PROVIDER = {"vidu": "video", "gemini": "image+llm", "gpt": "image+llm",
                     "alibaba": "image+llm", "alibaba_cloud": "image",
                     "openai_custom": "image"}
AUTH_LABELS = {"bearer": "Bearer", "token": "Token", "x-goog-api-key": "x-goog-api-key"}

LIMITS = {"timeout_s": (3.0, 600.0), "max_retries": (0, 5), "concurrency": (1, 8)}


@dataclass
class ProviderConfig:
    key: str
    label: str
    provider: str
    vendor: str
    kind: str
    base_url: str
    model: str
    llm_model: str
    key_setting: str
    auth: str
    probe_path: str
    timeout_s: float
    max_retries: int
    concurrency: int
    default_image: bool
    default_video: bool
    default_llm: bool
    docs_url: str = ""
    note: str = ""
    key_source: str = "none"     # env / encrypted / none

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def summary(self) -> str:
        return (f"{self.label} · {self.vendor} · {self.kind} · 超时 {self.timeout_s:.0f}s · "
                f"重试 {self.max_retries} · 并发 {self.concurrency} · 密钥来源 "
                + {"env": "环境变量", "encrypted": "加密存储", "none": "未设置"}.get(self.key_source, self.key_source))


def provider_keys() -> list[str]:
    return [item.key for item in image_ai.api_types()]


def _overrides() -> dict:
    value = settings.get(SETTINGS_KEY, {})
    return dict(value) if isinstance(value, dict) else {}


_DEFAULT_OWNERS = {"image": "YL3API", "video": "YL1API", "llm": "YL2API"}
_OWNERS_FIELD = "_owners"


def _owners(overrides: dict | None = None) -> dict:
    """各角色的默认供应商归属（显式存于 ``_owners``，未存时按出厂默认）。"""
    data = _overrides() if overrides is None else overrides
    owners = dict(_DEFAULT_OWNERS)
    saved = data.get(_OWNERS_FIELD)
    if isinstance(saved, dict):
        for role in ("image", "video", "llm"):
            if role in saved:
                owners[role] = str(saved.get(role) or "")
    return owners


def _merged(key: str) -> dict:
    base = dict(_DEFAULTS.get(key) or {"timeout_s": 30.0, "max_retries": 1, "concurrency": 1,
                                        "default_image": False, "default_video": False,
                                        "default_llm": False, "llm_model": ""})
    saved = _overrides().get(key)
    if isinstance(saved, dict):
        for k in base:
            if k in saved:
                base[k] = saved[k]
    return base


def _clamp(name: str, value, default):
    lo, hi = LIMITS[name]
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    num = max(lo, min(hi, num))
    return float(num) if isinstance(default, float) else int(round(num))


def _key_source(key: str, item) -> tuple[str, str]:
    """返回 (明文密钥, 来源)。环境变量优先，其次 DPAPI 加密存储。"""
    env_name = f"{ENV_PREFIX}{key}"
    env_value = image_ai.clean_api_key(os.environ.get(env_name, "") or "")
    if env_value:
        return env_value, "env"
    stored = ""
    try:
        stored = image_ai.stored_key(key)
    except Exception:
        stored = ""
    if stored:
        return stored, "encrypted"
    return "", "none"


def resolve_key(key: str) -> tuple[str, str]:
    """读取密钥：返回 (明文密钥, env/encrypted/none)。不会写日志、不返回值以外的信息。"""
    item = image_ai.get_api(key)
    if not item:
        return "", "none"
    return _key_source(item.key, item)


def get_config(key: str) -> ProviderConfig | None:
    item = image_ai.get_api(key)
    if not item:
        return None
    merged = _merged(item.key)
    secret, source = _key_source(item.key, item)
    owners = _owners()
    return ProviderConfig(
        key=item.key, label=item.label, provider=item.provider, vendor=item.vendor_name,
        kind=_KIND_BY_PROVIDER.get(item.provider, item.provider),
        base_url=image_ai.api_base_url(item.key), model=image_ai.api_model(item.key),
        llm_model=str(merged.get("llm_model") or ""),
        key_setting=item.key_setting, auth=item.auth, probe_path=item.probe_path,
        timeout_s=_clamp("timeout_s", merged.get("timeout_s"), 30.0),
        max_retries=_clamp("max_retries", merged.get("max_retries"), 1),
        concurrency=_clamp("concurrency", merged.get("concurrency"), 1),
        default_image=owners.get("image") == item.key,
        default_video=owners.get("video") == item.key,
        default_llm=owners.get("llm") == item.key,
        docs_url=item.docs_url, note=item.note, key_source=source,
    )


def all_configs() -> list[ProviderConfig]:
    out = []
    for key in provider_keys():
        cfg = get_config(key)
        if cfg is not None:
            out.append(cfg)
    return out


def update_config(key: str, **changes) -> tuple[bool, str]:
    """更新一个供应商的新增配置字段；返回 (是否成功, 中文说明)。"""
    item = image_ai.get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    allowed = {"timeout_s", "max_retries", "concurrency", "llm_model",
               "default_image", "default_video", "default_llm"}
    unknown = [k for k in changes if k not in allowed]
    if unknown:
        return False, f"不支持的配置字段：{', '.join(unknown)}"
    overrides = _overrides()
    merged = _merged(item.key)
    for name in ("timeout_s", "max_retries", "concurrency"):
        if name in changes and changes[name] is not None:
            merged[name] = _clamp(name, changes[name], merged.get(name))
    if "llm_model" in changes and changes["llm_model"] is not None:
        model = str(changes["llm_model"]).strip()
        if model and any(ch.isspace() for ch in model):
            return False, "云端文字模型名不能包含空白字符"
        merged["llm_model"] = model
    owners = _owners(overrides)
    for role in ROLE_KEYS:
        if role in changes and changes[role] is not None:
            flag = bool(changes[role])
            merged[role] = flag
            short = role.replace("default_", "")
            if flag:  # 同一角色只允许一个默认供应商
                owners[short] = item.key
            elif owners.get(short) == item.key:
                owners[short] = ""
    overrides[_OWNERS_FIELD] = owners
    overrides[item.key] = merged
    settings.set(SETTINGS_KEY, overrides)
    return True, f"{item.label} 配置已保存（{item.vendor_name}）"


def reset_config(key: str) -> tuple[bool, str]:
    item = image_ai.get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    overrides = _overrides()
    overrides.pop(item.key, None)
    owners = _owners(overrides)
    for short in ("image", "video", "llm"):
        if owners.get(short) == item.key:
            owners[short] = _DEFAULT_OWNERS[short]
    if _OWNERS_FIELD in overrides:
        overrides[_OWNERS_FIELD] = owners
    settings.set(SETTINGS_KEY, overrides)
    return True, f"{item.label} 已恢复默认配置"


def default_provider(role: str) -> str:
    """按角色（image / video / llm）返回默认供应商 key；关闭后返回空串。"""
    if f"default_{role}" not in ROLE_KEYS:
        return ""
    return _owners().get(role, "")


def migrate_from_image_ai() -> dict:
    """把既有 image_ai 配置迁移进统一结构（只补缺省字段，不改用户已存值）。"""
    overrides = _overrides()
    migrated, keys = 0, []
    for key in provider_keys():
        if key in overrides:
            continue
        overrides[key] = dict(_DEFAULTS[key])
        migrated += 1
        keys.append(key)
    if migrated:
        settings.set(SETTINGS_KEY, overrides)
    legacy = {}
    for item in image_ai.api_types():
        legacy[item.key] = {
            "base_url": image_ai.api_base_url(item.key),
            "model": image_ai.api_model(item.key),
            "verified": image_ai.is_api_verified(item.key),
            "key_setting": item.key_setting,
        }
    return {"migrated": migrated, "keys": keys, "providers": len(provider_keys()),
            "legacy": legacy}