"""作图 AI 选择列表：API 接口类型 + 本地部署类型（v6.0.0）。

6 个可选项，分两类：

* API 接口类型（云端，需 API 密钥）
  - YL1API → vidu 接口
  - YL2API → gemini 接口
  - YL3API → GPT 接口
* 本地部署类型（本地运行，需下载大模型，见 ``model_download``）
  - 本地 YL 模型 1 / 2 / 3

安全约定（与需求第 3 条一致）：
- API 密钥只以 DPAPI 加密串写入设置，界面永不回显完整密钥；
- 激活时先用独立请求做连接测试（``/models`` 或最小对话），测试通过才落盘；
- 任何错误信息与日志都不包含明文密钥。
"""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import model_download, secret_store
from .settings import settings

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@dataclass(frozen=True)
class ApiImageAI:
    key: str            # 设置键：YL1API / YL2API / YL3API
    label: str          # 界面显示名
    provider: str       # vidu / gemini / gpt
    base_url: str
    model: str
    key_setting: str    # 设置里保存加密密钥的字段
    note: str = ""

    @property
    def display(self) -> str:
        return f"{self.label}（{self.provider} 接口）"


API_TYPES: tuple[ApiImageAI, ...] = (
    ApiImageAI(
        key="YL1API", label="YL1API", provider="vidu",
        base_url="https://api.vidu.cn/v1", model="vidu-q1",
        key_setting="image_ai_y1_api_key",
        note="适用于高质量视频生成",
    ),
    ApiImageAI(
        key="YL2API", label="YL2API", provider="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model="gemini-2.5-flash-image",
        key_setting="image_ai_y2_api_key",
        note="适用于多模态理解与图片生成",
    ),
    ApiImageAI(
        key="YL3API", label="YL3API", provider="gpt",
        base_url="https://api.openai.com/v1", model="gpt-image-1",
        key_setting="image_ai_y3_api_key",
        note="适用于文字驱动的图片/视频生成",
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


def stored_key(key: str) -> str:
    """读取并解密 API 密钥；解密失败返回空串（不抛异常给界面）。"""
    item = get_api(key)
    if not item:
        return ""
    try:
        value = str(settings.get(item.key_setting, "") or "")
        if not value:
            return ""
        return secret_store.unprotect(value)
    except Exception:
        return ""


def masked_key(key: str) -> str:
    plain = stored_key(key)
    if not plain:
        return "未设置"
    return "已设置（已加密）：" + secret_store.masked(plain)


def is_api_activated(key: str) -> bool:
    item = get_api(key)
    if not item or not stored_key(key):
        return False
    try:
        flags = settings.get("image_ai_api_activated", {}) or {}
        return bool(flags.get(item.key))
    except Exception:
        return False


def _set_activated(key: str, value: bool) -> None:
    flags = dict(settings.get("image_ai_api_activated", {}) or {})
    flags[key] = bool(value)
    settings.set("image_ai_api_activated", flags)


def _request(url: str, *, method: str = "GET", headers: dict | None = None,
             payload: dict | None = None, timeout: float = 12.0):
    data = None
    hdrs = {"User-Agent": "NightSpirit-Studio/6.0", "Accept": "application/json"}
    hdrs.update(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    return _OPENER.open(req, timeout=timeout)


def test_api_connection(key: str, secret: str, timeout: float = 12.0) -> tuple[bool, str]:
    """连接测试：不修改全局配置、不落盘明文密钥。

    用该接口的 ``/models`` 做最小校验；gemini 使用 ``?key=`` 查询参数，
    其余走 ``Authorization: Bearer``。失败时返回中文原因（不含密钥）。
    """
    item = get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    code = str(secret or "").strip()
    if not code:
        return False, "请先填写 API 密钥"
    base = item.base_url.rstrip("/")
    if item.provider == "gemini":
        url = f"{base}/models?key={urllib.parse.quote(code)}"
        headers: dict = {}
    else:
        url = f"{base}/models"
        headers = {"Authorization": f"Bearer {code}"}
    try:
        with _request(url, headers=headers, timeout=timeout) as resp:
            raw = resp.read(65536)
            status = int(getattr(resp, "status", 200) or 200)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return False, "密钥无效或没有权限（HTTP 401/403）"
        if exc.code == 404:
            return False, "接口地址不存在（HTTP 404），该服务商可能不提供 /models，请确认接口类型"
        return False, f"接口返回错误：HTTP {exc.code}"
    except urllib.error.URLError as exc:
        return False, f"无法连接接口：{exc.reason}"
    except Exception as exc:
        return False, f"连接测试失败：{exc}"
    if status >= 400:
        return False, f"接口返回错误：HTTP {status}"
    try:
        json.loads(raw.decode("utf-8", "ignore") or "{}")
    except Exception:
        pass
    return True, f"{item.label}（{item.provider} 接口）连接测试通过"


def activate_api(key: str, secret: str) -> tuple[bool, str]:
    """填写密钥 → 连接测试 → 通过后 DPAPI 加密保存并标记已激活。"""
    item = get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    ok, msg = test_api_connection(key, secret)
    if not ok:
        return False, msg
    try:
        settings.set(item.key_setting, secret_store.protect(str(secret).strip()))
    except secret_store.SecretError as exc:
        return False, f"密钥保存失败：{exc}"
    _set_activated(item.key, True)
    return True, f"{item.label} 已激活，可用于生成"


def deactivate_api(key: str) -> tuple[bool, str]:
    item = get_api(key)
    if not item:
        return False, f"未知的 API 类型：{key}"
    settings.set(item.key_setting, "")
    _set_activated(item.key, False)
    return True, f"{item.label} 已清除密钥并取消激活"


def api_status() -> dict[str, dict]:
    """所有 API 类型的状态：{key: {label, provider, activated, masked, note}}。"""
    out: dict[str, dict] = {}
    for item in API_TYPES:
        out[item.key] = {
            "label": item.label,
            "provider": item.provider,
            "activated": is_api_activated(item.key),
            "masked": masked_key(item.key),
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
    """所选作图 AI 是否已就绪（API 已激活 / 本地模型已安装校验）。"""
    api = get_api(key)
    if api:
        if not stored_key(key):
            return False, f"{api.label} 还没有填写 API 密钥"
        if not is_api_activated(key):
            return False, f"{api.label} 还没有激活，请填写密钥并点击「激活」"
        return True, f"{api.label} 已激活"
    local = get_local(key)
    if local:
        ok, msg = model_download.verify(local.key)
        if not ok:
            return False, f"{local.label} 尚未安装：{msg}"
        return True, f"{local.label} 已安装并校验通过"
    return False, f"未知的作图 AI：{key}"


def _save_image_bytes(raw: bytes, out_dir: Path, prefix: str = "ai_gen") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = __import__("time").strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"{prefix}_{stamp}.png"
    path.write_bytes(raw)
    return path


def _download_image(url: str, timeout: float = 60.0) -> bytes:
    with _request(url, timeout=timeout) as resp:
        return resp.read()


def generate_api(key: str, prompt: str, out_dir: str | Path,
                 reference: str = "", timeout: float = 180.0) -> tuple[bool, str]:
    """调用所选 API 类型作图 AI 生成图片；返回 (ok, 输出路径或中文原因)。"""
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
    base = item.base_url.rstrip("/")
    out_path = Path(out_dir)
    if item.provider == "gemini":
        url = (f"{base}/models/{urllib.parse.quote(item.model)}:generateContent"
               f"?key={urllib.parse.quote(secret)}")
        payload = {
            "contents": [{"parts": [{"text": text}]}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
        }
        try:
            with _request(url, method="POST", payload=payload, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", "ignore") or "{}")
        except urllib.error.HTTPError as exc:
            return False, f"{item.label} 接口返回错误：HTTP {exc.code}"
        except Exception as exc:
            return False, f"{item.label} 生成失败：{exc}"
        for cand in data.get("candidates") or []:
            for part in ((cand.get("content") or {}).get("parts") or []):
                inline = part.get("inlineData") or part.get("inline_data") or {}
                if inline.get("data"):
                    raw = base64.b64decode(inline["data"])
                    path = _save_image_bytes(raw, out_path)
                    return True, str(path)
        return False, f"{item.label} 没有返回图片内容（可能被安全策略拦截或账号无图片权限）"

    url = f"{base}/images/generations"
    payload = {"model": item.model, "prompt": text, "n": 1,
               "size": "1024x1024", "response_format": "b64_json"}
    try:
        with _request(url, method="POST", payload=payload,
                      headers={"Authorization": f"Bearer {secret}"},
                      timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore") or "{}")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False, (f"{item.label} 接口没有提供 /images/generations（HTTP 404）；"
                           "该接口可能只支持视频生成，可改用本地 YL 模型或 YL2API/YL3API")
        if exc.code in (401, 403):
            return False, f"{item.label} 密钥无效或没有权限（HTTP {exc.code}），请重新激活"
        return False, f"{item.label} 接口返回错误：HTTP {exc.code}"
    except Exception as exc:
        return False, f"{item.label} 生成失败：{exc}"
    items = data.get("data") or data.get("images") or []
    if not items:
        return False, f"{item.label} 没有返回图片内容"
    first = items[0] if isinstance(items[0], dict) else {}
    b64 = first.get("b64_json") or first.get("b64") or first.get("image")
    if isinstance(b64, str) and b64:
        try:
            raw = base64.b64decode(re.sub(r"^data:image/[^;]+;base64,", "", b64))
            path = _save_image_bytes(raw, out_path)
            return True, str(path)
        except Exception as exc:
            return False, f"{item.label} 返回的图片数据无法解码：{exc}"
    remote = first.get("url")
    if isinstance(remote, str) and remote.startswith("http"):
        try:
            raw = _download_image(remote)
            path = _save_image_bytes(raw, out_path)
            return True, str(path)
        except Exception as exc:
            return False, f"{item.label} 图片下载失败：{exc}"
    return False, f"{item.label} 返回结构里没有图片地址或数据"
