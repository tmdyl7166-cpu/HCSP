"""作图 AI 选择列表：API 接口类型 + 本地部署类型（v6.0.1，v6.2.3 新增 YL4API）。

7 个可选项，分两类：

* API 接口类型（云端，必须验证真实 API 密钥后才会激活）
  - YL1API → vidu 接口：
      文档 https://platform.vidu.com/docs/api-reference/task-management/subjects
      Base   https://api.vidu.com/ent/v2（国内可用 https://api.vidu.cn/ent/v2）
      鉴权   Authorization: Token <API_KEY>
      验证   GET {base}/subjects （只读、不扣费；401/403 表示密钥无效）
  - YL2API → gemini 接口：
      文档 https://ai.google.dev/api/models
      Base   https://generativelanguage.googleapis.com/v1beta
      鉴权   x-goog-api-key: <API_KEY>（也支持 ?key=）
      验证   GET {base}/models
  - YL3API → GPT 接口：
      文档 https://platform.openai.com/docs/api-reference/models/list
      Base   https://api.openai.com/v1
      鉴权   Authorization: Bearer <API_KEY>
      验证   GET {base}/models（404/405 时回退 POST /chat/completions 最小请求）
  - YL4API → alibaba 接口（v6.2.3）：Alibaba MaaS（蚂蚁数科 antdigital），OpenAI 兼容
      Base   https://maas-api.antdigital.com/v1
      鉴权   Authorization: Bearer <API_KEY>
      验证   GET {base}/models（401/403 表示密钥无效；404/405 时回退 POST /chat/completions）
      生成   POST {base}/images/generations（OpenAI 兼容，默认模型 qwen-image，可在「接口…」里改）
* 本地部署类型（本地运行，需下载大模型，见 ``model_download``）
  - 本地 YL 模型 1 / 2 / 3

v6.2.3 变更：
- 新增 ``YL4API``（provider=alibaba，Base ``https://maas-api.antdigital.com/v1``，Bearer 鉴权，
  只读探针 ``GET /models``）——此前只有 vidu/gemini/gpt 三类，Alibaba MaaS 密钥填进任一旧类型
  都会 401/403「密钥无效或没有权限」，表现为“密钥填进去以后无法激活”；
- 失败提示里补全 4 个接口类型，明确“密钥必须与所点「激活」的接口类型匹配”；
- 修复“密钥里带中文 / 全角 / 零宽字符时被误报成网络不可达”：``clean_api_key()`` 去掉首尾空白、
  全角空格与零宽字符，``api_key_problem()`` 在发请求前拦下非 ASCII 字符并给出明确提示，
  ``_open_json()`` 显式捕获 ``UnicodeEncodeError``，不再落到“无法连接接口：请检查网络/代理”。

v6.0.1 变更：
- 端点按真实 API 文档修正（旧默认 ``https://api.vidu.cn/v1`` 是错的，且 vidu 使用 Token 头而非 Bearer）；
- 支持自定义 Base URL / 模型（设置项 ``image_ai_api_base_url`` / ``image_ai_api_model``）；
- 默认跟随系统代理，可配置 ``image_ai_proxy`` / ``image_ai_use_system_proxy``；
- 只有真实密钥验证通过才会写入密钥并标记 ``image_ai_api_verified[key] = True``；
  激活状态 ``is_api_activated`` 同时要求“有密钥 + 已验证”；
- 失败结果给出结构化信息（HTTP 码 / 端点 / 服务端错误信息 / 中文建议），永不包含明文密钥。

安全约定：
- API 密钥只以 DPAPI 加密串写入设置，界面永不回显完整密钥；
- 验证失败不落盘；日志与错误信息不记录明文密钥。
"""
from __future__ import annotations

import base64
import json
import re
import ssl
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import model_download, net_ssl, secret_store
from .paths import APP_VERSION
from .settings import settings

DEFAULT_TIMEOUT = 12.0
MAX_RESPONSE_BYTES = 262144

# 走 OpenAI 兼容协议的接口类型（Bearer 鉴权 + GET /models + POST /images/generations）
OPENAI_COMPATIBLE_PROVIDERS: tuple[str, ...] = ("gpt", "alibaba", "openai_custom")

# 密钥与接口类型不匹配时的统一提示（5 个 API 类型，v6.3.2.2 起含 YL5API）
KEY_MATCH_HINT = ("请确认密钥与接口类型匹配："
                  "YL1API=vidu / YL2API=gemini / YL3API=GPT / YL4API=Alibaba MaaS / "
                  "YL5API=阿里云百炼 Model Studio / 自定义 API=OpenAI 兼容接口")

# 从网页/文档复制密钥时常被带上的不可见字符：零宽空格、零宽连接符、BOM、不换行空格
_KEY_INVISIBLE_CHARS = "\u200b\u200c\u200d\u2060\ufeff\u00a0"
# 非 ASCII 密钥（中文说明、全角字符）的统一建议（v6.2.3）
KEY_ASCII_HINT = ("请只粘贴服务商「API Key」里的密钥本体（英文、数字、半角符号，通常形如 sk-…），"
                  "不要把中文说明、全角字符或“密钥：”这类前缀一起粘贴进来，粘贴后再点「激活」")
ENCODING_HINT = ("请求里有无法放进 HTTP 请求头的字符（常见原因：粘贴的 API 密钥带了中文说明、"
                 "全角字符或零宽空格，或接口地址里含中文）；请重新粘贴纯英文/数字/半角符号的密钥后重试")


# 厂商品牌名（界面展示用）：内部编号 YL1API… 对外应显示真实服务商品牌
VENDOR_NAMES = {
    "vidu": "Vidu",
    "gemini": "Google Gemini",
    "gpt": "OpenAI GPT",
    "alibaba": "阿里云 MaaS (AntDigital)",
    "alibaba_cloud": "阿里云百炼 (Model Studio)",
    "openai_custom": "自定义 API",
}

# 按钮等窄位置使用的短名
VENDOR_SHORT = {
    "vidu": "Vidu",
    "gemini": "Gemini",
    "gpt": "GPT",
    "alibaba": "阿里 MaaS",
    "alibaba_cloud": "阿里百炼",
    "openai_custom": "自定义",
}


@dataclass(frozen=True)
class ApiImageAI:
    key: str            # 设置键：YL1API / YL2API / YL3API / YL4API
    label: str          # 界面显示名
    provider: str       # vidu / gemini / gpt / alibaba
    base_url: str       # 官方默认 Base URL（真实部署文档）
    model: str          # 官方默认模型名
    key_setting: str    # 设置里保存加密密钥的字段
    auth: str           # bearer / token / x-goog-api-key
    probe_path: str     # 验证用只读接口路径
    note: str = ""
    docs_url: str = ""

    @property
    def vendor_name(self) -> str:
        """服务商品牌名（界面直接展示厂商，而不是只显示内部编号）。"""
        return VENDOR_NAMES.get(self.provider, self.provider)

    @property
    def vendor_short(self) -> str:
        """窄按钮用的短名。"""
        return VENDOR_SHORT.get(self.provider, self.provider)

    @property
    def display(self) -> str:
        return f"{self.label} · {self.vendor_name}"


API_TYPES: tuple[ApiImageAI, ...] = (
    ApiImageAI(
        key="YL1API", label="YL1API", provider="vidu",
        base_url="https://api.vidu.com/ent/v2",
        model="viduq1",
        key_setting="image_ai_y1_api_key",
        auth="token",
        probe_path="/subjects",
        note="适用于高质量视频生成；验证接口 GET /subjects（只读不扣费）",
        docs_url="https://platform.vidu.com/docs/api-reference/task-management/subjects",
    ),
    ApiImageAI(
        key="YL2API", label="YL2API", provider="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model="gemini-2.5-flash-image",
        key_setting="image_ai_y2_api_key",
        auth="x-goog-api-key",
        probe_path="/models",
        note="适用于多模态理解与图片生成；验证接口 GET /models",
        docs_url="https://ai.google.dev/api/models",
    ),
    ApiImageAI(
        key="YL3API", label="YL3API", provider="gpt",
        base_url="https://api.openai.com/v1",
        model="gpt-image-1",
        key_setting="image_ai_y3_api_key",
        auth="bearer",
        probe_path="/models",
        note="适用于文字驱动的图片/视频生成；验证接口 GET /models",
        docs_url="https://platform.openai.com/docs/api-reference/models/list",
    ),
    ApiImageAI(
        key="YL4API", label="YL4API", provider="alibaba",
        base_url="https://maas-api.antdigital.com/v1",
        model="qwen-image",
        key_setting="image_ai_y4_api_key",
        auth="bearer",
        probe_path="/models",
        note="Alibaba MaaS（蚂蚁数科 antdigital）OpenAI 兼容接口；验证 GET /models（只读不扣费）",
        docs_url="https://maas-api.antdigital.com/v1",
    ),
    ApiImageAI(
        key="YL5API", label="YL5API", provider="alibaba_cloud",
        base_url="https://dashscope.aliyuncs.com/api/v1",
        model="qwen-image",
        key_setting="image_ai_y5_api_key",
        auth="bearer",
        probe_path="/models",
        note="阿里云百炼 Model Studio（dashscope），Qwen-Image 图片生成；验证 GET /models（只读不扣费）",
        docs_url="https://help.aliyun.com/zh/model-studio/qwen-image-api",
    ),
    ApiImageAI(
        key="YLCUSTOM", label="自定义 API", provider="openai_custom",
        base_url="", model="",
        key_setting="image_ai_custom_api_key",
        auth="bearer",
        probe_path="/models",
        note="OpenAI 兼容图片生成接口：在「接口…」填写 Base URL、模型名与密钥；非 OpenAI 兼容协议需另接 Provider Adapter",
        docs_url="",
    ),
)


def api_types() -> tuple[ApiImageAI, ...]:
    return API_TYPES


def local_types() -> tuple[model_download.GenerationModel, ...]:
    return model_download.catalog()


def get_api(key: str) -> ApiImageAI | None:
    norm = str(key or "").strip()
    for item in API_TYPES:
        if item.key == norm or item.label == norm:
            return item
    return None


def get_local(key: str) -> model_download.GenerationModel | None:
    return model_download.get(key)


def api_key_setting(key: str) -> str:
    item = get_api(key)
    return item.key_setting if item else ""


def clean_api_key(secret: str) -> str:
    """规范化粘贴进来的 API 密钥：去掉首尾空白、全角空格与零宽/不可见字符。"""
    text = str(secret or "")
    for ch in _KEY_INVISIBLE_CHARS:
        text = text.replace(ch, "")
    return text.replace("\u3000", "").strip()


def api_key_problem(secret: str) -> str:
    """检查密钥能否放进 HTTP 请求头；返回中文问题，空串表示可用。

    HTTP 请求头只能用 latin-1 字符：密钥里若有中文、全角或不可见字符，
    urllib 在发送前会抛 UnicodeEncodeError，旧版本把它当成网络故障，
    用户看到的是“无法连接接口：请检查网络、系统代理或 Base URL”，
    实际是密钥内容问题（v6.2.3 修复）。
    """
    code = clean_api_key(secret)
    for index, ch in enumerate(code, start=1):
        if not (0x21 <= ord(ch) <= 0x7E):
            return (f"API 密钥第 {index} 个字符是中文/全角或不可见字符（{ch!r}），"
                    "无法放进 HTTP 请求头")
    return ""


def _dict_setting(name: str) -> dict:
    try:
        value = settings.get(name, {}) or {}
        return dict(value) if isinstance(value, dict) else {}
    except Exception:
        return {}


def api_base_url(key: str) -> str:
    """当前生效的 Base URL：用户自定义优先，否则用官方默认值。"""
    item = get_api(key)
    stored = str(_dict_setting("image_ai_api_base_url").get(str(key)) or "").strip()
    value = stored or (item.base_url if item else "")
    return normalize_base_url(value)


def api_model(key: str) -> str:
    item = get_api(key)
    stored = str(_dict_setting("image_ai_api_model").get(str(key)) or "").strip()
    return stored or (item.model if item else "")


def api_docs_url(key: str) -> str:
    item = get_api(key)
    return item.docs_url if item else ""


def is_loopback_host(host: str) -> bool:
    host = (host or "").lower()
    return host in ("localhost", "::1", "[::1]") or host.startswith("127.")


def normalize_base_url(raw: str) -> str:
    """规范化接口地址：去首尾空白与末尾斜杠，折叠连续重复路径段（如 /v1/v1）。

    不补全 ``/v1``、不改写主机名；用户粘贴的完整端点（如 .../images/generations）
    仅折叠相邻重复段，路径语义保持不变。
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    parts = urllib.parse.urlsplit(text)
    if not parts.scheme or not parts.hostname:
        return text.rstrip("/")
    scheme = parts.scheme.lower()
    segs = [seg for seg in parts.path.split("/") if seg]
    folded: list[str] = []
    for seg in segs:
        if folded and folded[-1] == seg:
            continue
        folded.append(seg)
    path = "/" + "/".join(folded) if folded else ""
    return f"{scheme}://{parts.netloc}{path}"


def validate_base_url(base_url: str) -> str:
    """校验接口地址；返回中文问题，空串表示可用。"""
    raw = normalize_base_url(base_url)
    if not raw:
        return "接口地址不能为空"
    try:
        parts = urllib.parse.urlsplit(raw)
    except Exception:
        return "接口地址格式不正确"
    if parts.scheme not in ("http", "https"):
        return "接口地址必须以 http:// 或 https:// 开头"
    if parts.username or parts.password:
        return "接口地址不能包含用户名或密码"
    host = (parts.hostname or "").lower()
    if not host:
        return "接口地址缺少主机名"
    if not is_loopback_host(host) and parts.scheme != "https":
        return "非本机接口地址必须使用 HTTPS，否则 API 密钥会明文传输"
    return ""


def set_api_endpoint(key: str, base_url: str, model: str = "") -> tuple[bool, str]:
    """保存用户自定义的接口地址与模型名（官方默认值不会被写死覆盖）。"""
    item = get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    base = normalize_base_url(base_url)
    problem = validate_base_url(base)
    if problem:
        return False, problem
    name = str(model or "").strip()
    if not name:
        return False, "模型名不能为空"
    bases = _dict_setting("image_ai_api_base_url")
    bases[item.key] = base
    settings.set("image_ai_api_base_url", bases)
    models = _dict_setting("image_ai_api_model")
    models[item.key] = name
    settings.set("image_ai_api_model", models)
    return True, f"{item.label} 接口已设为 {base}（模型 {name}）"


def reset_api_endpoint(key: str) -> tuple[bool, str]:
    item = get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    bases = _dict_setting("image_ai_api_base_url")
    bases.pop(item.key, None)
    settings.set("image_ai_api_base_url", bases)
    models = _dict_setting("image_ai_api_model")
    models.pop(item.key, None)
    settings.set("image_ai_api_model", models)
    return True, f"{item.label} 已恢复官方默认接口（{item.base_url}）"


def stored_key(key: str) -> str:
    """读取并解密 API 密钥；解密失败返回空串（不抛异常给界面）。"""
    item = get_api(key)
    if not item:
        return ""
    try:
        value = str(settings.get(item.key_setting, "") or "")
        if not value:
            return ""
        return clean_api_key(secret_store.unprotect(value))
    except Exception:
        return ""


def masked_key(key: str) -> str:
    plain = stored_key(key)
    if not plain:
        return "未设置"
    return "已设置（已加密）：" + secret_store.masked(plain)


def is_api_verified(key: str) -> bool:
    """是否已用真实密钥验证通过（v6.0.1 的新字段，兼容 v6.0.0 的 activated 标记）。"""
    item = get_api(key)
    if not item or not stored_key(key):
        return False
    verified = _dict_setting("image_ai_api_verified")
    if item.key in verified:
        return bool(verified.get(item.key))
    legacy = _dict_setting("image_ai_api_activated")
    return bool(legacy.get(item.key))


def is_api_activated(key: str) -> bool:
    """只有“已保存密钥 + 验证通过”才算激活成功。"""
    return is_api_verified(key)


def _set_flags(key: str, verified: bool) -> None:
    for name in ("image_ai_api_verified", "image_ai_api_activated"):
        flags = _dict_setting(name)
        flags[key] = bool(verified)
        settings.set(name, flags)


# ---------------------------------------------------------------- 传输层
def _build_opener(url: str):
    """按目标主机选择 opener：本机直连；其余默认跟随系统代理，可自定义代理。"""
    try:
        host = (urllib.parse.urlsplit(str(url or "")).hostname or "").lower()
    except Exception:
        host = ""
    if is_loopback_host(host):
        return net_ssl.build_opener(urllib.request.ProxyHandler({}))
    try:
        custom = str(settings.get("image_ai_proxy", "") or "").strip()
        use_system = bool(settings.get("image_ai_use_system_proxy", True))
    except Exception:
        custom, use_system = "", True
    if custom:
        return net_ssl.build_opener(
            urllib.request.ProxyHandler({"http": custom, "https": custom}))
    if not use_system:
        return net_ssl.build_opener(urllib.request.ProxyHandler({}))
    return net_ssl.build_opener()


def _sanitize(text: str, secret: str = "") -> str:
    value = str(text or "")
    if secret:
        value = value.replace(secret, "***")
    value = re.sub(r"(?i)(token|bearer|key)\s+[A-Za-z0-9\-_\.]{6,}", r"\1 ***", value)
    return value.strip()


def _error_message_from_body(raw: bytes) -> str:
    """从服务端错误响应里提取可读信息（不返回密钥）。"""
    if not raw:
        return ""
    try:
        text = raw.decode("utf-8", "ignore")
    except Exception:
        return ""
    try:
        data = json.loads(text)
    except Exception:
        return re.sub(r"\s+", " ", text).strip()[:160]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            for k in ("message", "msg", "detail"):
                if err.get(k):
                    return str(err[k])[:200]
        for k in ("message", "msg", "detail", "error_description", "description", "code"):
            if data.get(k):
                return str(data[k])[:200]
    return text[:160]


def _open_json(url: str, *, method: str = "GET", headers: dict | None = None,
               payload: dict | None = None, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """发一次请求并返回 {status, body, error, reason}；不抛异常。"""
    data = None
    hdrs = {"User-Agent": f"NightSpirit-Studio/{APP_VERSION}", "Accept": "application/json"}
    hdrs.update(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = _build_opener(url)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES)
            return {"status": int(getattr(resp, "status", 200) or 200), "body": raw,
                    "error": "", "reason": ""}
    except urllib.error.HTTPError as exc:
        raw = b""
        try:
            raw = exc.read(65536)
        except Exception:
            raw = b""
        return {"status": int(exc.code), "body": raw,
                "error": f"HTTP {exc.code}", "reason": ""}
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        reason_text = str(reason)
        rl = reason_text.lower()
        if ("getaddrinfo" in rl or "name or service" in rl or "nodename" in rl
                or "not known" in rl or "could not resolve" in rl):
            return {"status": 0, "body": b"", "error": f"DNS 解析失败：{reason}", "reason": "dns"}
        return {"status": 0, "body": b"", "error": f"网络不可达：{reason}", "reason": reason_text}
    except (socket.timeout, TimeoutError):
        return {"status": 0, "body": b"", "error": "请求超时", "reason": "timeout"}
    except ssl.SSLError as exc:
        return {"status": 0, "body": b"", "error": f"TLS 证书校验失败：{exc}", "reason": "ssl"}
    except UnicodeEncodeError:
        # 请求头/请求行里有中文或全角字符：不是网络问题，不能归到“无法连接接口”
        return {"status": 0, "body": b"", "error": "请求包含中文、全角或不可见字符，无法发送",
                "reason": "encoding"}
    except Exception as exc:
        return {"status": 0, "body": b"", "error": f"请求失败：{exc}", "reason": str(exc)}


def _auth_headers(item: ApiImageAI, secret: str) -> dict:
    if item.auth == "token":
        return {"Authorization": f"Token {secret}"}
    if item.auth == "x-goog-api-key":
        return {"x-goog-api-key": secret}
    return {"Authorization": f"Bearer {secret}"}


def _network_hint(result: dict) -> str:
    if result.get("status") == 0:
        reason = str(result.get("reason") or "").lower()
        if "timeout" in reason or "timed out" in reason:
            return "连接超时：请检查网络/系统代理，或在「高级 → 代理」里设置可用代理"
        if "dns" in reason:
            return "域名解析失败：请核对 Base URL 主机名拼写，或检查 DNS / 系统代理"
        if "ssl" in reason or "certificate" in reason:
            return "TLS 证书校验失败：请检查系统时间/证书或代理设置"
        if "encoding" in reason:
            return ENCODING_HINT
        if "proxy" in reason or "tunnel" in reason:
            return "代理连接失败：请检查系统代理或自定义代理地址是否可用"
        return "无法连接接口：请检查网络、系统代理或 Base URL 是否正确"
    return ""


def _classify(item: ApiImageAI, result: dict, secret: str) -> dict:
    """把一次探测响应归类为 {ok, kind, message, hint}。

    只有“明确无效密钥”才判失败；服务端参数/模型类错误说明“密钥已被接受”。
    kind: ok / invalid_key / endpoint / server / network / unknown
    """
    status = int(result.get("status") or 0)
    body_msg = _sanitize(_error_message_from_body(result.get("body") or b""), secret)
    low = body_msg.lower()
    base = item.base_url
    docs = item.docs_url

    if status == 0:
        return {"ok": False, "kind": "network",
                "message": _sanitize(result.get("error") or "无法连接接口", secret),
                "hint": _network_hint(result)}
    if 200 <= status < 300:
        return {"ok": True, "kind": "ok", "message": "密钥验证通过", "hint": ""}
    if status in (401, 403):
        return {"ok": False, "kind": "invalid_key",
                "message": f"密钥无效或没有权限（HTTP {status}）" + (f"：{body_msg}" if body_msg else ""),
                "hint": "请确认密钥来自该服务商的「API Key 管理」，且未过期、未被禁用；" + KEY_MATCH_HINT}
    if item.provider == "gemini" and status == 400 and (
            "api key" in low or "api_key" in low or "invalid" in low):
        return {"ok": False, "kind": "invalid_key",
                "message": "密钥无效（HTTP 400）" + (f"：{body_msg}" if body_msg else ""),
                "hint": "Gemini 用 400 + API_KEY_INVALID 表示密钥无效；请到 Google AI Studio 重新创建密钥"}
    if status in (400, 422) and ("api key" in low or "api_key" in low or "unauthorized" in low):
        return {"ok": False, "kind": "invalid_key",
                "message": f"密钥无效（HTTP {status}）" + (f"：{body_msg}" if body_msg else ""),
                "hint": KEY_MATCH_HINT}
    if status == 404:
        return {"ok": False, "kind": "endpoint",
                "message": "接口地址不存在（HTTP 404）" + (f"：{body_msg}" if body_msg else ""),
                "hint": f"请核对 Base URL（官方默认 {base}）或查看文档 {docs}"}
    if status in (405, 501):
        return {"ok": False, "kind": "endpoint",
                "message": f"该接口不支持此方法（HTTP {status}）",
                "hint": f"请在「高级」里改用服务商文档中的 Base URL；文档 {docs}"}
    if status == 407:
        return {"ok": False, "kind": "network", "message": "代理需要认证（HTTP 407）",
                "hint": "请检查系统代理或自定义代理地址是否可用"}
    if status == 429:
        return {"ok": False, "kind": "server", "message": "请求过于频繁（HTTP 429）",
                "hint": "稍后重试"}
    if status >= 500:
        return {"ok": False, "kind": "server",
                "message": f"服务端暂时不可用（HTTP {status}）",
                "hint": "稍后重试；若持续失败请查看服务商状态页"}
    return {"ok": False, "kind": "unknown",
            "message": f"接口返回异常（HTTP {status}）" + (f"：{body_msg}" if body_msg else ""),
            "hint": f"请核对 Base URL（官方默认 {base}）与密钥类型；文档 {docs}"}


def probe_api(key: str, secret: str, *, base_url: str | None = None,
              model: str | None = None, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """用真实密钥验证接口；返回结构化结果（ok 为 True 才允许激活）。"""
    item = get_api(key)
    if not item:
        return {"ok": False, "kind": "config", "status": 0, "endpoint": "",
                "message": f"未知的 API 类型：{key}", "hint": "", "provider": "", "key": ""}
    code = clean_api_key(secret)
    if not code:
        return {"ok": False, "kind": "invalid_key", "status": 0, "endpoint": "",
                "message": "请先填写 API 密钥", "hint": "", "provider": item.provider, "key": item.key}
    key_problem = api_key_problem(code)
    if key_problem:
        return {"ok": False, "kind": "invalid_key", "status": 0, "endpoint": "",
                "message": key_problem, "hint": KEY_ASCII_HINT,
                "provider": item.provider, "key": item.key}
    base = str(base_url if base_url is not None else api_base_url(item.key)).strip().rstrip("/")
    problem = validate_base_url(base)
    if problem:
        return {"ok": False, "kind": "endpoint", "status": 0, "endpoint": base,
                "message": problem, "hint": f"官方默认 {item.base_url}；文档 {item.docs_url}",
                "provider": item.provider, "key": item.key}
    endpoint = f"{base}{item.probe_path}"
    headers = _auth_headers(item, code)
    result = _open_json(endpoint, method="GET", headers=headers, timeout=timeout)
    verdict = _classify(item, result, code)
    # OpenAI 兼容（gpt / alibaba）：部分网关不提供 GET /models → 回退最小 chat 请求
    if (not verdict["ok"] and verdict["kind"] == "endpoint"
            and item.provider in OPENAI_COMPATIBLE_PROVIDERS):
        alt_model = str(model or api_model(item.key) or item.model).strip() or "gpt-4o-mini"
        alt_url = f"{base}/chat/completions"
        alt = _open_json(alt_url, method="POST", headers=headers, timeout=timeout,
                         payload={"model": alt_model, "max_tokens": 1,
                                  "messages": [{"role": "user", "content": "ping"}]})
        verdict2 = _classify(item, alt, code)
        if verdict2["ok"] or verdict2["kind"] in ("invalid_key", "network"):
            result, verdict, endpoint = alt, verdict2, alt_url
        elif int(alt.get("status") or 0) in (400, 404, 422) and (
                "model" in str(verdict2.get("message") or "").lower()
                or "model" in str(_error_message_from_body(alt.get("body") or b"")).lower()):
            # 模型名不存在说明密钥已被服务端接受，只是模型名需要调整
            verdict = {"ok": True, "kind": "ok",
                       "message": "密钥验证通过（模型名需按账号可用列表调整）", "hint": ""}
        else:
            result, verdict, endpoint = alt, verdict2, alt_url
    return {
        "ok": bool(verdict["ok"]),
        "kind": verdict["kind"],
        "status": int(result.get("status") or 0),
        "endpoint": endpoint,
        "message": verdict["message"],
        "hint": verdict.get("hint") or "",
        "provider": item.provider,
        "key": item.key,
        "verified_at": time.strftime("%Y-%m-%dT%H:%M:%S") if verdict["ok"] else "",
    }


def test_api_connection(key: str, secret: str, timeout: float = DEFAULT_TIMEOUT) -> tuple[bool, str]:
    """兼容旧接口：返回 (是否通过, 中文说明)。"""
    res = probe_api(key, secret, timeout=timeout)
    msg = res.get("message") or ""
    if res.get("hint"):
        msg = f"{msg}；{res['hint']}"
    return bool(res.get("ok")), str(msg)


def activate_api(key: str, secret: str, *, base_url: str | None = None,
                 model: str | None = None, timeout: float = DEFAULT_TIMEOUT) -> tuple[bool, str]:
    """验证真实密钥 → 通过后 DPAPI 加密保存并标记已激活；失败不落盘。"""
    item = get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    code = clean_api_key(secret)
    if not code:
        return False, "请先填写 API 密钥"
    res = probe_api(item.key, code, base_url=base_url, model=model, timeout=timeout)
    if not res.get("ok"):
        msg = str(res.get("message") or "验证失败")
        if res.get("hint"):
            msg = f"{msg}；{res['hint']}"
        return False, msg
    ok_saved, msg_saved = save_verified_key(item.key, code, base_url=base_url, model=model)
    if not ok_saved:
        return False, msg_saved
    detail = res.get("message") or "密钥验证通过"
    return True, f"{item.label} 已激活：{detail}（{res.get('endpoint') or ''}）"


def _persist_endpoint(item: ApiImageAI, base_url: str | None, model: str | None) -> None:
    """保存自定义端点（与官方默认值相同的项不写入，保持“默认”语义）。"""
    bases = _dict_setting("image_ai_api_base_url")
    models = _dict_setting("image_ai_api_model")
    if base_url is not None:
        base = str(base_url).strip().rstrip("/")
        if base and base != item.base_url:
            bases[item.key] = base
        else:
            bases.pop(item.key, None)
    if model is not None:
        name = str(model).strip()
        if name and name != item.model:
            models[item.key] = name
        else:
            models.pop(item.key, None)
    settings.set("image_ai_api_base_url", bases)
    settings.set("image_ai_api_model", models)


def save_verified_key(key: str, secret: str, *, base_url: str | None = None,
                      model: str | None = None) -> tuple[bool, str]:
    """在 probe_api 通过之后调用：加密保存密钥、端点，并标记“已验证激活”。"""
    item = get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    code = clean_api_key(secret)
    if not code:
        return False, "请先填写 API 密钥"
    key_problem = api_key_problem(code)
    if key_problem:
        return False, key_problem
    try:
        settings.set(item.key_setting, secret_store.protect(code))
    except secret_store.SecretError as exc:
        return False, f"密钥保存失败：{exc}"
    _persist_endpoint(item, base_url, model)
    _set_flags(item.key, True)
    return True, f"{item.label} 已激活（密钥已通过真实验证）"


def deactivate_api(key: str) -> tuple[bool, str]:
    item = get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    settings.set(item.key_setting, "")
    _set_flags(item.key, False)
    return True, f"{item.label} 已清除密钥并取消激活"


def api_status() -> dict[str, dict]:
    """所有 API 类型的状态。"""
    out: dict[str, dict] = {}
    for item in API_TYPES:
        out[item.key] = {
            "label": item.label,
            "provider": item.provider,
            "vendor": item.vendor_name,
            "activated": is_api_activated(item.key),
            "verified": is_api_verified(item.key),
            "masked": masked_key(item.key),
            "base_url": api_base_url(item.key),
            "model": api_model(item.key),
            "default_base_url": item.base_url,
            "default_model": item.model,
            "docs_url": item.docs_url,
            "probe_path": item.probe_path,
            "auth": item.auth,
            "note": item.note,
        }
    return out


def local_status() -> dict[str, dict]:
    """所有本地模型的状态：{key: {label, components, installed, detail}}。"""
    out: dict[str, dict] = {}
    for item in model_download.LOCAL_MODELS:
        ok, msg = model_download.verify(item.key)
        out[item.key] = {
            "label": item.label,
            "components": item.components_text,
            "installed": ok,
            "detail": msg,
            "note": item.note,
        }
    return out


def selected() -> tuple[str, str]:
    """当前选中的作图 AI：返回 (类型 "api"/"local", 名称)。"""
    key = str(settings.get("image_ai_selected", "YL1API") or "YL1API")
    kind = "local" if get_local(key) and not get_api(key) else "api"
    return kind, key


def set_selected(kind: str, key: str) -> None:
    kind = "local" if str(kind) == "local" else "api"
    settings.set("image_ai_type", kind)
    settings.set("image_ai_selected", str(key))


def readiness(key: str) -> tuple[bool, str]:
    """所选作图 AI 是否已就绪（API 必须已验证激活 / 本地模型已安装校验）。"""
    api = get_api(key)
    if api:
        if not stored_key(key):
            return False, f"{api.label} 还没有填写 API 密钥"
        if not is_api_activated(key):
            return False, f"{api.label} 还没有通过真实密钥验证，请填写密钥并点击「激活」"
        return True, f"{api.label} 已激活（密钥已验证）"
    local = get_local(key)
    if local:
        ok, msg = model_download.verify(local.key)
        if not ok:
            return False, f"{local.label} 尚未安装：{msg}"
        return False, (f"{local.label} 权重文件存在（{msg}），但本地生成推理后端未接入，"
                       "不能用于图片或视频生成")
    return False, f"未知的作图 AI：{key}"


# ---------------------------------------------------------------- 生成调用
def _save_bytes(raw: bytes, out_dir: str | Path, prefix: str = "ai_gen",
                suffix: str = ".png") -> Path:
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = out_path / f"{prefix}_{stamp}{suffix}"
    path.write_bytes(raw)
    return path


def _data_url(path: str) -> str:
    raw = Path(path).read_bytes()
    suffix = Path(path).suffix.lower()
    mime = {".png": "image/png", ".webp": "image/webp"}.get(suffix, "image/jpeg")
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _download_bytes(url: str, timeout: float = 60.0) -> bytes:
    opener = _build_opener(url)
    req = urllib.request.Request(url, headers={"User-Agent": f"NightSpirit-Studio/{APP_VERSION}"})
    with opener.open(req, timeout=timeout) as resp:
        return resp.read()


def _json_of(result: dict) -> dict:
    try:
        data = json.loads((result.get("body") or b"").decode("utf-8", "ignore") or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _generate_gpt(base: str, item: ApiImageAI, model: str, prompt: str,
                  out_dir: str, secret: str, timeout: float) -> tuple[bool, str]:
    payload = {"model": model or item.model, "prompt": prompt, "n": 1, "size": "1024x1024"}
    if str(model or item.model).lower().startswith("dall-e"):
        payload["response_format"] = "b64_json"
    res = _open_json(f"{base}/images/generations", method="POST",
                     headers=_auth_headers(item, secret), payload=payload, timeout=timeout)
    msg = _sanitize(_error_message_from_body(res.get("body") or b""), secret)
    if res.get("status") in (401, 403):
        return False, f"{item.label} 密钥无效或没有权限（HTTP {res['status']}）"
    if res.get("status") != 200:
        return False, f"{item.label} 生成失败（HTTP {res.get('status')}）" + (f"：{msg}" if msg else "")
    data = _json_of(res)
    items = data.get("data") or data.get("images") or []
    if not items or not isinstance(items[0], dict):
        return False, f"{item.label} 没有返回图片内容"
    first = items[0]
    b64 = first.get("b64_json") or first.get("b64") or first.get("image")
    if isinstance(b64, str) and b64:
        try:
            raw = base64.b64decode(re.sub(r"^data:image/[^;]+;base64,", "", b64))
            return True, str(_save_bytes(raw, out_dir))
        except Exception as exc:
            return False, f"{item.label} 返回的图片数据无法解码：{exc}"
    remote = first.get("url")
    if isinstance(remote, str) and remote.startswith("http"):
        try:
            return True, str(_save_bytes(_download_bytes(remote), out_dir))
        except Exception as exc:
            return False, f"{item.label} 图片下载失败：{exc}"
    return False, f"{item.label} 返回结构里没有图片地址或数据"


def _generate_alibaba_cloud(base: str, item: ApiImageAI, model: str,
                            prompt: str, out_dir: str, secret: str,
                            timeout: float) -> tuple[bool, str]:
    """阿里云百炼 Model Studio（DashScope）Qwen-Image 图片生成。

    使用原生 DashScope API：
    1. POST /services/aigc/image-generation/generation 创建异步任务
    2. 轮询 GET /services/aigc/image-generation/generation/{task_id} 获取结果
    3. 下载返回的图片 URL
    """
    headers = _auth_headers(item, secret)
    headers["X-DashScope-Async"] = "enable"
    headers["Content-Type"] = "application/json"

    create_url = f"{base}/services/aigc/image-generation/generation"
    payload = {
        "model": model or item.model,
        "prompt": prompt,
    }
    res = _open_json(create_url, method="POST",
                     headers=headers, payload=payload, timeout=timeout)
    if res.get("status") in (401, 403):
        return False, f"{item.label} 密钥无效或没有权限（HTTP {res['status']}）"
    if res.get("status") not in (200, 201, 202):
        msg = _sanitize(_error_message_from_body(res.get("body") or b""), secret)
        return False, (f"{item.label} 创建任务失败（HTTP {res.get('status')}）"
                       + (f"：{msg}" if msg else ""))
    data = _json_of(res)
    output = data.get("output") or {}
    task_id = str(output.get("task_id") or data.get("task_id") or "")
    if not task_id:
        return False, f"{item.label} 没有返回任务 ID"

    # 轮询任务状态
    deadline = time.time() + max(30.0, float(timeout))
    poll_url = f"{base}/services/aigc/image-generation/generation/{urllib.parse.quote(task_id)}"
    last_state = ""
    while time.time() < deadline:
        time.sleep(5.0)
        poll = _open_json(poll_url, method="GET", headers=headers,
                          timeout=min(30.0, timeout))
        if poll.get("status") not in (200, 201):
            msg = _sanitize(_error_message_from_body(poll.get("body") or b""), secret)
            return False, (f"{item.label} 查询任务失败（HTTP {poll.get('status')}）"
                           + (f"：{msg}" if msg else ""))
        info = _json_of(poll)
        output = info.get("output") or {}
        last_state = str(output.get("task_status") or output.get("status") or last_state)
        if last_state.lower() in ("failed", "error", "canceled", "cancelled"):
            return False, f"{item.label} 任务失败：{last_state}"
        if last_state.lower() in ("success", "succeed", "succeeded", "complete", "completed"):
            results = output.get("results") or []
            if isinstance(results, list) and results:
                first = results[0] if isinstance(results[0], dict) else {}
                remote = first.get("url") or ""
                if isinstance(remote, str) and remote.startswith("http"):
                    try:
                        raw = _download_bytes(remote, timeout=max(60.0, timeout))
                    except Exception as exc:
                        return False, f"{item.label} 结果下载失败：{exc}"
                    return True, str(_save_bytes(raw, out_dir))
            return False, f"{item.label} 任务完成但未返回图片 URL"
    return False, f"{item.label} 任务超时（最后状态：{last_state}）"


def _generate_gemini(base: str, item: ApiImageAI, model: str, prompt: str,
                     reference: str, out_dir: str, secret: str,
                     timeout: float) -> tuple[bool, str]:
    parts: list[dict] = [{"text": prompt}]
    if reference and Path(reference).is_file():
        raw = Path(reference).read_bytes()
        suffix = Path(reference).suffix.lower()
        mime = {".png": "image/png", ".webp": "image/webp"}.get(suffix, "image/jpeg")
        parts.append({"inline_data": {"mime_type": mime,
                                      "data": base64.b64encode(raw).decode("ascii")}})
    url = f"{base}/models/{urllib.parse.quote(model or item.model)}:generateContent"
    res = _open_json(url, method="POST", headers=_auth_headers(item, secret), timeout=timeout,
                     payload={"contents": [{"parts": parts}],
                              "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}})
    if res.get("status") in (401, 403):
        return False, f"{item.label} 密钥无效或没有权限（HTTP {res['status']}）"
    if res.get("status") != 200:
        msg = _sanitize(_error_message_from_body(res.get("body") or b""), secret)
        return False, f"{item.label} 生成失败（HTTP {res.get('status')}）" + (f"：{msg}" if msg else "")
    data = _json_of(res)
    for cand in data.get("candidates") or []:
        for part in ((cand.get("content") or {}).get("parts") or []):
            inline = part.get("inlineData") or part.get("inline_data") or {}
            if inline.get("data"):
                try:
                    raw = base64.b64decode(inline["data"])
                except Exception as exc:
                    return False, f"{item.label} 返回的图片数据无法解码：{exc}"
                return True, str(_save_bytes(raw, out_dir))
    return False, f"{item.label} 没有返回图片内容（可能被安全策略拦截或账号无图片权限）"


def _generate_vidu(base: str, item: ApiImageAI, model: str, prompt: str,
                   reference: str, out_dir: str, secret: str,
                   timeout: float) -> tuple[bool, str]:
    """Vidu 异步任务：POST /text2video 或 /img2video → 轮询 /tasks/{id}/creations。"""
    headers = _auth_headers(item, secret)
    name = model or item.model
    if reference and Path(reference).is_file():
        url = f"{base}/img2video"
        payload = {"model": name, "images": [_data_url(reference)], "prompt": prompt}
    else:
        url = f"{base}/text2video"
        payload = {"model": name, "prompt": prompt}
    res = _open_json(url, method="POST", headers=headers, payload=payload, timeout=timeout)
    if res.get("status") in (401, 403):
        return False, f"{item.label} 密钥无效或没有权限（HTTP {res['status']}）"
    if res.get("status") not in (200, 201):
        msg = _sanitize(_error_message_from_body(res.get("body") or b""), secret)
        return False, (f"{item.label} 创建任务失败（HTTP {res.get('status')}）"
                       + (f"：{msg}" if msg else ""))
    data = _json_of(res)
    task_id = str(data.get("task_id") or data.get("id") or "")
    if not task_id:
        return False, f"{item.label} 没有返回任务 ID"
    deadline = time.time() + max(30.0, float(timeout))
    last_state = "created"
    transient = 0  # 轮询遇临时故障（网络错误/429/5xx）时连续重试次数，超过 3 次才判定失败
    while time.time() < deadline:
        time.sleep(5.0)
        poll = _open_json(f"{base}/tasks/{urllib.parse.quote(task_id)}/creations",
                          method="GET", headers=headers, timeout=min(30.0, timeout))
        p_status = int(poll.get("status") or 0)
        if p_status == 0 or p_status == 429 or p_status >= 500:
            transient += 1
            if transient <= 3:
                continue
            msg = _sanitize(_error_message_from_body(poll.get("body") or b""), secret)
            return False, (f"{item.label} 查询任务失败（已重试 3 次，HTTP {p_status}）"
                           + (f"：{msg}" if msg else ""))
        transient = 0
        if p_status not in (200, 201):
            msg = _sanitize(_error_message_from_body(poll.get("body") or b""), secret)
            return False, (f"{item.label} 查询任务失败（HTTP {p_status}）"
                           + (f"：{msg}" if msg else ""))
        info = _json_of(poll)
        last_state = str(info.get("state") or info.get("status") or last_state)
        if last_state.lower() in ("failed", "error", "canceled", "cancelled"):
            return False, f"{item.label} 任务失败：{last_state}"
        creations = info.get("creations") or info.get("data") or []
        if isinstance(creations, list) and creations:
            first = creations[0] if isinstance(creations[0], dict) else {}
            remote = first.get("url") or ""
            ok_state = last_state.lower() in ("success", "succeed", "succeeded",
                                              "complete", "completed", "")
            if isinstance(remote, str) and remote.startswith("http") and ok_state:
                try:
                    raw = _download_bytes(remote, timeout=max(60.0, timeout))
                except Exception as exc:
                    return False, f"{item.label} 结果下载失败：{exc}"
                suffix = Path(urllib.parse.urlsplit(remote).path).suffix or ".mp4"
                return True, str(_save_bytes(raw, out_dir, prefix="ai_video", suffix=suffix))
    return False, f"{item.label} 任务超时（最后状态：{last_state}）"


def generate_api(key: str, prompt: str, out_dir: str | Path,
                 reference: str = "", timeout: float = 180.0) -> tuple[bool, str]:
    """调用所选 API 类型作图 AI 生成；返回 (ok, 输出路径或中文原因)。

    Phase D：每次真实生成（成功/失败）都记入统一用量统计（请求量 / 任务量），
    错误文本先脱敏、不含密钥。
    """
    from . import api_usage

    ok, payload = _generate_api_impl(key, prompt, out_dir, reference, timeout)
    try:
        item = get_api(key)
        record_key = item.key if item else str(key or "unknown")
        api_usage.record(record_key, kind="image_generate", ok=bool(ok), task=bool(ok),
                         error="" if ok else _sanitize(str(payload or ""), stored_key(record_key)))
    except Exception:
        pass
    return ok, payload


def _generate_api_impl(key: str, prompt: str, out_dir: str | Path,
                       reference: str = "", timeout: float = 180.0) -> tuple[bool, str]:
    item = get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    ok, msg = readiness(item.key)
    if not ok:
        return False, msg
    secret = stored_key(item.key)
    if not secret:
        return False, "未找到可用的 API 密钥，请重新填写并激活"
    text = str(prompt or "").strip()
    if not text:
        return False, "请先填写文字描述，再生成"
    base = api_base_url(item.key)
    model = api_model(item.key)
    if item.provider == "vidu":
        return _generate_vidu(base, item, model, text, reference, str(out_dir), secret, timeout)
    if item.provider == "gemini":
        return _generate_gemini(base, item, model, text, reference, str(out_dir), secret, timeout)
    if item.provider == "alibaba_cloud":
        return _generate_alibaba_cloud(base, item, model, text, str(out_dir), secret, timeout)
    if item.provider in OPENAI_COMPATIBLE_PROVIDERS:
        return _generate_gpt(base, item, model, text, str(out_dir), secret, timeout)
    return False, f"{item.label} 暂不支持该接口类型（{item.provider}）"
