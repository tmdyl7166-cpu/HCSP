"""统一 AI 调用层：本机 Ollama 与 OpenAI 兼容云端，同一接口。

界面/规划器只调用 ``available / generate_json / chat``，不关心底层是本地还是云端；
切换模型不会改变规划、执行、质评的链路，只在调用层替换 transport。

安全：
- API Key 只在发送请求时从 DPAPI 解密，不写入日志、不返回给界面；
- 云端地址/模型来自设置页，密钥缺失或解密失败时明确报错；
- 本机 127.0.0.1 仍显式禁用系统代理，避免代理把本地请求转发走。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from ..core import hardware, ollama_service, secret_store
from ..core.settings import settings

DEFAULT_URL = ollama_service.DEFAULT_URL
DEFAULT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:2b")
LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

CLOUD_PRESETS = [
    ("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini"),
    ("DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat"),
    ("通义千问兼容", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
    ("自定义", "", ""),
]

# 已随程序声明的官方服务商主机；其余地址必须用户首次确认后才发送 API Key（P2-7）。
TRUSTED_CLOUD_HOSTS = {urllib.parse.urlsplit(url).hostname or ""
                       for _name, url, _model in CLOUD_PRESETS if url}


def cloud_host(base: str) -> str:
    """取云端地址的主机名（小写）；无法解析时返回空串。"""
    try:
        return (urllib.parse.urlsplit(str(base or "").strip()).hostname or "").lower()
    except Exception:
        return ""


def is_loopback_host(host: str) -> bool:
    host = (host or "").lower()
    return host in ("localhost", "::1", "[::1]") or host.startswith("127.")


def endpoint_problem(base: str) -> str:
    """校验云端地址格式；返回中文问题，空串表示格式可用。

    规则：只允许 http/https；不允许把用户名/密码写进地址；非本机地址必须 HTTPS
    （否则 API Key 会明文走网络），主机名必须存在。
    """
    raw = str(base or "").strip()
    if not raw:
        return "云端 API 地址不能为空"
    try:
        parts = urllib.parse.urlsplit(raw)
    except Exception:
        return "云端 API 地址格式不正确"
    if parts.scheme not in ("http", "https"):
        return "云端 API 地址必须以 http:// 或 https:// 开头"
    if parts.username or parts.password:
        return "云端 API 地址不能包含用户名或密码"
    host = (parts.hostname or "").lower()
    if not host:
        return "云端 API 地址缺少主机名"
    if not is_loopback_host(host) and parts.scheme != "https":
        return "非本机地址必须使用 HTTPS，否则 API Key 会明文传输"
    return ""


def host_trusted(host: str) -> bool:
    """是否属于随程序声明的可信服务商（或用户已确认过的自定义主机）。"""
    host = (host or "").lower()
    if not host or host in TRUSTED_CLOUD_HOSTS or is_loopback_host(host):
        return True
    approved = ""
    s = _settings()
    if s:
        approved = str(s.get("ai_cloud_host_approved", "") or "").strip().lower()
    return host == approved


def trust_error(base: str) -> str:
    """发送 API Key 前的完整检查：格式 + 主机信任；返回中文原因，空串表示通过。"""
    problem = endpoint_problem(base)
    if problem:
        return problem
    host = cloud_host(base)
    if not host_trusted(host):
        return (f"还没有确认过云端地址 {host}；请先在「模型中心」确认该地址，"
                "确认后会记住这个主机，避免 API Key 发送到未知服务器")
    return ""


def _settings():
    try:
        return settings
    except Exception:
        return None


def provider() -> str:
    s = _settings()
    value = str(s.get("ai_provider", "auto") if s else "auto").lower()
    if value == "auto":
        try:
            has_cloud_key = bool(api_key())
        except Exception:
            has_cloud_key = False
        return hardware.recommendation(has_cloud_key).provider
    return "cloud" if value == "cloud" else "local"


def current_model(default: str | None = None) -> str:
    s = _settings()
    if not s:
        return default or DEFAULT_MODEL
    key = "ai_cloud_model" if provider() == "cloud" else "ai_model"
    return str(s.get(key, default or DEFAULT_MODEL) or default or DEFAULT_MODEL)


def current_base_url() -> str:
    s = _settings()
    if not s:
        return DEFAULT_URL
    key = "ai_cloud_base_url" if provider() == "cloud" else "ai_base_url"
    fallback = "https://api.openai.com/v1" if provider() == "cloud" else DEFAULT_URL
    return str(s.get(key, fallback) or fallback).rstrip("/")


def api_key() -> str:
    s = _settings()
    if not s:
        return ""
    stored = str(s.get("ai_api_key", "") or "")
    if not stored:
        return ""
    return secret_store.unprotect(stored)


def is_local_service_ready(base: str | None = None, timeout: float = 3.0) -> bool:
    """保留原调用入口；实际探测由核心基础设施层执行。"""
    target = (base or current_base_url()).rstrip("/")
    return ollama_service.is_local_service_ready(target, timeout=timeout)


def ensure_local_service(base: str | None = None, wait_seconds: float = 10.0) -> tuple[bool, str]:
    """保留原签名；进程拉起与轮询由 ``app.core.ollama_service`` 负责。"""
    target = (base or current_base_url()).rstrip("/")
    return ollama_service.ensure_local_service(target, wait_seconds=wait_seconds)


def pull_model(model: str, base: str | None = None,
               progress=None, cancel=None, expected_gb: float = 0.0) -> tuple[bool, str]:
    """通过官方接口下载模型并解析进度。

    expected_gb：官方给出的体积上限，用于让进度条保持稳定、不因新分片加入而回退；
    不传时按当前已发现的分片总量估算。
    progress(status_text, percent, done_mb, total_mb)：
    - percent 为 -1 表示当前阶段总量未知；done_mb/total_mb 为 0 时不显示数字。
    - cancel 是可调用对象，返回 True 时停止下载（已下载分片由 Ollama 保留，可续传）。
    """
    name = str(model or "").strip()
    if not name:
        return False, "没有选择要安装的模型"
    target = (base or current_base_url()).rstrip("/")
    ok, msg = ensure_local_service(target)
    if not ok:
        return False, msg

    payload = json.dumps({"model": name, "stream": True}).encode("utf-8")
    request = urllib.request.Request(
        target + "/api/pull", payload,
        {"Content-Type": "application/json", "Accept": "application/x-ndjson"})
    layers: dict[str, tuple[int, int]] = {}
    last_emit = 0.0
    saw_success = False
    try:
        response = LOCAL_OPENER.open(request, timeout=60)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            parsed = json.loads(exc.read().decode("utf-8", errors="replace"))
            detail = str(parsed.get("error") or "")
        except Exception:
            detail = ""
        return False, f"下载请求被模型服务拒绝（HTTP {exc.code}）" + (
            f"：{detail[:120]}" if detail else "")
    except Exception as exc:
        return False, f"没有连上模型服务：{exc}"

    try:
        with response:
            for raw in response:
                if cancel and cancel():
                    return False, "已取消下载"
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                error = str(data.get("error") or "").strip()
                if error:
                    return False, f"模型下载失败：{error[:160]}"
                status = str(data.get("status") or "").strip()
                total = int(data.get("total") or 0)
                completed = int(data.get("completed") or 0)
                digest = str(data.get("digest") or status or "")
                if total:
                    layers[digest] = (max(0, completed), total)
                total_all = sum(t for _, t in layers.values())
                if expected_gb and expected_gb > 0:
                    total_all = max(total_all, int(expected_gb * 1073741824))
                done_all = sum(min(c, t) for c, t in layers.values())
                if status == "success":
                    percent = 100.0
                else:
                    percent = (done_all * 100.0 / total_all) if total_all else -1.0
                now = time.time()
                if progress and (now - last_emit > 0.25 or status == "success"):
                    progress(_pull_text(status), percent,
                             done_all / 1048576.0, total_all / 1048576.0)
                    last_emit = now
                if status == "success":
                    saw_success = True
                    break
    except Exception as exc:
        return False, f"下载中断：{exc}"

    if not saw_success:
        return False, "下载没有完成，请重试（已下载的部分会保留）"
    return True, f"{name} 已安装，可以在本机模型里启用"


def _pull_text(status: str) -> str:
    if status in ("pulling manifest", "pulling manifest "):
        return "正在准备模型清单"
    if status.startswith("pulling ") and len(status) > 8:
        return "正在下载模型文件"
    if status.startswith("verifying"):
        return "正在校验文件完整性"
    if status.startswith("writing"):
        return "正在写入模型清单"
    if status.startswith("using existing"):
        return "复用已下载的文件"
    if status == "success":
        return "下载完成"
    return status or "正在准备"


def _local_open(url: str, data: bytes | None = None, timeout: float = 5.0,
                headers: dict | None = None):
    req = urllib.request.Request(url, data, headers or {})
    return LOCAL_OPENER.open(req, timeout=timeout)


def _cloud_open(path: str, data: bytes | None = None, timeout: float = 30.0,
                key: str | None = None, base: str | None = None):
    target = (base or current_base_url()).rstrip("/")
    # 发送 API Key 前统一把关：HTTPS/格式/首次使用主机确认（P2-7）。
    problem = trust_error(target)
    if problem:
        raise RuntimeError(problem)
    url = target + path
    headers = {"Content-Type": "application/json", "Accept": "application/json",
               "User-Agent": "HCSP/0.1"}
    token = api_key() if key is None else key
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data, headers)
    return urllib.request.urlopen(req, timeout=timeout)


def _post_local(path: str, payload: dict, timeout: float) -> dict:
    body = json.dumps(payload).encode("utf-8")
    with _local_open(current_base_url() + path, body, timeout,
                     {"Content-Type": "application/json"}) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_cloud(messages: list[dict], model: str, timeout: float,
                temperature: float = 0.2, json_mode: bool = False,
                key: str | None = None, base: str | None = None) -> str:
    payload = {"model": model, "messages": messages, "temperature": temperature,
               "stream": False}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        with _cloud_open("/chat/completions", body, timeout,
                         key=key, base=base) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            detail = str((parsed.get("error") or {}).get("message") or raw)[:200]
        except Exception:
            detail = str(exc)
        raise RuntimeError(f"云端模型请求失败（HTTP {exc.code}）：{detail}") from exc
    if isinstance(data.get("error"), dict):
        raise RuntimeError(f"云端模型返回错误：{data['error'].get('message', '')}")
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("云端模型没有返回内容")
    message = choices[0].get("message") or {}
    text = message.get("content") or ""
    if isinstance(text, list):
        text = "".join(str((p or {}).get("text") or "") for p in text)
    return str(text).strip()


def _parse_json(text: str) -> dict:
    if not text:
        raise RuntimeError("模型没有返回内容")
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


# --------------------------------------------------------------------------
# 对外统一接口
# --------------------------------------------------------------------------
def list_models(timeout: float = 5.0, base: str | None = None,
                key: str | None = None) -> list[str]:
    """列出模型名。base 为空时按当前配置；云端可显式传 key（界面测试用）。

    - 云端：``GET {base}/models``，读 ``data[].id``；
    - 本机：``GET {base}/api/tags``，读 ``models[].name``。
    任何异常都返回空列表，由调用方给出中文提示，不抛堆栈。
    """
    if provider() == "cloud" and base is None:
        try:
            with _cloud_open("/models", None, timeout, key=key) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return [str(m.get("id") or "") for m in (data.get("data") or [])]
        except Exception:
            return []
    try:
        with _local_open((base or current_base_url()).rstrip("/") + "/api/tags",
                         timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [m.get("name", "") for m in data.get("models", [])]
    except Exception:
        return []


# 明确不是"对话/规划"用途的模型名，默认不出现在推荐里
_AUX_HINTS = ("embed", "embedding", "rerank", "tts", "whisper", "audio", "speech",
              "moderation", "dall-e", "image", "vision-ocr", "ocr", "transcribe",
              "stable-diffusion", "sdxl", "flux")
_CHAT_HINTS = ("chat", "instruct", "mini", "turbo", "flash", "plus", "max", "reasoner")


def recommend_models(names: list[str], preferred: str = "", limit: int = 6) -> list[str]:
    """从接口返回的模型里挑"推荐选项"，顺序稳定、可解释。

    规则（按优先级）：
    1. 与当前服务商默认模型同名（例如 OpenAI 的 gpt-4o-mini）；
    2. 名字带 chat/instruct/mini/turbo/flash/plus 等对话向特征；
    3. 其余模型按名字长度升序（基础型号通常更短）。
    过滤掉 embedding / tts / 图像生成等非对话模型；不足 limit 时返回全部可用项。
    """
    clean = [str(n).strip() for n in (names or []) if str(n).strip()]
    if not clean:
        return []
    chatty = [n for n in clean if not any(h in n.lower() for h in _AUX_HINTS)]
    if not chatty:
        chatty = clean
    picked: list[str] = []

    def add(name: str) -> None:
        if name and name in chatty and name not in picked and len(picked) < limit:
            picked.append(name)

    if preferred:
        add(preferred)
        for n in chatty:
            if n.split(":")[0] == preferred.split(":")[0]:
                add(n)
    for n in chatty:
        if any(h in n.lower() for h in _CHAT_HINTS):
            add(n)
    for n in sorted(chatty, key=lambda x: (len(x), x)):
        add(n)
    return picked


def fetch_models(base_url: str, api_key: str, timeout: float = 10.0,
                 preferred: str = "") -> tuple[bool, list[str], str]:
    """用"界面上填写的地址+密钥"拉取云端可选模型（不改全局配置、不落盘）。

    返回 (ok, 推荐优先排序后的模型名, 中文说明)。地址或密钥为空时直接失败并说明原因；
    有些代理不实现 /models，此时返回 ok=False 但提示手动填写，而不是报"密钥错误"。
    """
    base = str(base_url or "").strip().rstrip("/")
    key = str(api_key or "").strip()
    if not base:
        return False, [], "API 地址不能为空"
    if not key:
        return False, [], "API Key 不能为空"
    names: list[str] = []
    try:
        with _cloud_open("/models", None, timeout, key=key, base=base) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        names = [str(m.get("id") or "") for m in (data.get("data") or [])]
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return False, [], f"密钥被拒绝（HTTP {exc.code}），请检查 API Key 是否正确"
        if exc.code == 404:
            return False, [], ("这个接口没有 /models 列表（HTTP 404）；"
                               "请手动填写模型名，例如 gpt-4o-mini")
        return False, [], f"获取模型列表失败（HTTP {exc.code}）"
    except Exception as exc:
        return False, [], f"获取模型列表失败：{exc}"
    names = [n for n in names if n]
    if not names:
        return False, [], "接口没有返回模型列表，请手动填写模型名"
    ranked = recommend_models(names, preferred=preferred)
    rest = [n for n in sorted(names) if n not in ranked]
    return True, ranked + rest, f"已获取 {len(names)} 个模型"


def test_local(base_url: str, model: str, timeout: float = 6.0) -> tuple[bool, str]:
    """模型中心本地连接测试：不改全局配置。"""
    base = str(base_url or "").rstrip("/")
    if not base:
        return False, "本机地址不能为空"
    names = list_models(timeout=timeout, base=base)
    if not names:
        return False, f"{base} 没有响应；请确认 Ollama 已启动"
    if model in names or any(n.split(":")[0] == model for n in names):
        return True, f"连接成功，{model} 已安装"
    return False, f"连接成功，但没有 {model}；可在模型中心一键安装"


def available(model: str | None = None) -> tuple[bool, str]:
    """（服务是否可用，中文说明）。切换云端后不要求本机 Ollama。"""
    if provider() == "cloud":
        try:
            key = api_key()
        except secret_store.SecretError as exc:
            return False, f"云端密钥不可用：{exc}"
        if not key:
            return False, "还没有保存云端 API Key，请到“模型中心”填写并保存"
        if not current_base_url():
            return False, "还没有填写云端 API 地址"
        problem = trust_error(current_base_url())
        if problem:
            return False, problem
        names = list_models(timeout=6.0)
        target = current_model(model)
        if names and target not in names and not any(
                n.split(":")[0] == target or target in n for n in names):
            return False, f"云端接口可用，但模型列表里没有 {target}；请检查模型名"
        return True, f"云端模型就绪（{target}）"
    target = current_model(model)
    note = ""
    s = _settings()
    is_auto = str(s.get("ai_provider", "auto") if s else "auto").lower() == "auto"
    if is_auto:
        try:
            rec = hardware.recommendation(bool(api_key()))
            if rec.needs_cloud_key:
                note = "这台电脑更适合云端，但还没有保存 API Key，已临时使用本机；"
        except Exception:
            note = ""
    names = list_models()
    if not names:
        return False, note + f"本机没有检测到模型服务（{current_base_url()} 无响应）"
    if target not in names and not any(n.startswith(target) for n in names):
        return False, note + f"本机服务在运行，但还没有 {target} 模型；可在模型中心安装"
    return True, note + f"Ollama 就绪，使用 {target}"


def generate_json(prompt: str, system: str = "", model: str | None = None,
                  timeout: float = 180.0, temperature: float = 0.15,
                  num_predict: int | None = None,
                  keep_alive: str | None = None) -> dict:
    """让模型只输出 JSON，并容错解析（去掉 ``` 包裹、截取首尾大括号）。"""
    target = current_model(model)
    if provider() == "cloud":
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        text = _post_cloud(messages, target, timeout, temperature, json_mode=True)
        return _parse_json(text)
    if num_predict is None:
        num_predict = int(settings.get("ai_num_predict", 600))
    if keep_alive is None:
        keep_alive = str(settings.get("ai_keep_alive", "30m"))
    payload = {
        "model": target,
        "prompt": prompt,
        "system": system,
        "stream": False,
        "format": "json",
        "keep_alive": keep_alive,
        "options": {"temperature": temperature, "num_predict": num_predict},
    }
    res = _post_local("/api/generate", payload, timeout)
    return _parse_json((res.get("response") or "").strip())


def chat(prompt: str, system: str = "", model: str | None = None,
         timeout: float = 120.0) -> str:
    target = current_model(model)
    if provider() == "cloud":
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return _post_cloud(messages, target, timeout, 0.4)
    keep_alive = str(settings.get("ai_keep_alive", "30m"))
    payload = {"model": target, "prompt": prompt, "system": system,
               "stream": False,
               "keep_alive": keep_alive, "options": {"temperature": 0.4}}
    return (_post_local("/api/generate", payload, timeout).get("response") or "").strip()


def _normalize_tool_calls(raw) -> list[dict]:
    """把本机/云端两种 tool_calls 结构统一成 {id, name, arguments(dict)}。"""
    out: list[dict] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") or {}
        name = str(fn.get("name") or item.get("name") or "").strip()
        if not name:
            continue
        args = fn.get("arguments", item.get("arguments"))
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                args = {}
        if not isinstance(args, dict):
            args = {}
        out.append({"id": str(item.get("id") or f"call_{len(out)}"),
                    "name": name, "arguments": args})
    return out


def chat_with_tools(messages: list[dict], tools: list[dict], model: str | None = None,
                    timeout: float = 180.0, temperature: float = 0.2) -> dict:
    """支持函数调用的对话：返回 {content, tool_calls}。

    本机走 Ollama ``/api/chat``（支持 tools 的模型才有效），云端走 OpenAI 兼容的
    ``tools`` 字段；调用方负责执行工具并把结果回填成 role=tool 的消息。
    """
    target = current_model(model)
    if provider() == "cloud":
        payload = {"model": target, "messages": messages, "temperature": temperature,
                   "stream": False, "tools": tools, "tool_choice": "auto"}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            with _cloud_open("/chat/completions", body, timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                parsed = json.loads(exc.read().decode("utf-8", errors="replace"))
                detail = str((parsed.get("error") or {}).get("message") or "")[:200]
            except Exception:
                detail = ""
            raise RuntimeError(f"云端模型不支持工具调用或请求失败（HTTP {exc.code}）"
                               + (f"：{detail}" if detail else "")) from exc
        if isinstance(data.get("error"), dict):
            raise RuntimeError(str(data["error"].get("message") or "云端返回错误"))
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("云端模型没有返回内容")
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(str((p or {}).get("text") or "") for p in content)
        return {"content": str(content).strip(),
                "tool_calls": _normalize_tool_calls(message.get("tool_calls"))}

    payload = {"model": target, "messages": messages, "stream": False,
               "tools": tools, "keep_alive": "30m",
               "options": {"temperature": temperature}}
    res = _post_local("/api/chat", payload, timeout)
    if isinstance(res.get("error"), str) and res["error"]:
        raise RuntimeError(str(res["error"])[:200])
    message = res.get("message") or {}
    return {"content": str(message.get("content") or "").strip(),
            "tool_calls": _normalize_tool_calls(message.get("tool_calls"))}


def tools_available(model: str | None = None) -> tuple[bool, str]:
    """快速判断当前后端能否做函数调用（不发真实业务请求）。"""
    ok, msg = available(model)
    if not ok:
        return False, msg
    if provider() == "cloud":
        return True, "云端接口支持工具调用（OpenAI 兼容 tools 字段）"
    return True, "本机 Ollama 已就绪；是否支持工具调用取决于所选模型，失败会自动退回 JSON 规划"


def warmup(model: str | None = None) -> float:
    """提前把模型加载进内存，返回耗时秒数（首次会很慢）。"""
    target = current_model(model)
    t0 = time.time()
    if provider() == "cloud":
        try:
            chat("ok", "只回复 ok", target, timeout=30)
        except Exception:
            pass
        return round(time.time() - t0, 1)
    try:
        _post_local("/api/generate", {"model": target, "prompt": "ok", "stream": False,
                                      "keep_alive": "30m",
                                      "options": {"num_predict": 4}}, 300)
    except Exception:
        pass
    return round(time.time() - t0, 1)


def test_connection(base_url: str, api_key_text: str, model: str,
                    timeout: float = 8.0) -> tuple[bool, str]:
    """模型中心“连接测试”：用显式参数，不改全局、不落盘、不回显密钥。"""
    base = str(base_url or "").rstrip("/")
    key = str(api_key_text or "").strip()
    if not base:
        return False, "API 地址不能为空"
    if not key:
        return False, "API Key 不能为空"
    names: list[str] = []
    try:
        with _cloud_open("/models", None, timeout, key=key, base=base) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        names = [str(m.get("id") or "") for m in (data.get("data") or [])]
    except Exception:
        names = []
    if names:
        # /models 能读到就说明地址与密钥都对：即使模型名还没填/填错，也算"验证通过"，
        # 具体用哪个模型交给界面从列表里选（界面会自动把推荐项排在最前面）。
        hit = bool(model) and (model in names or
                               any(model in n or n.split(":")[0] == model for n in names))
        if hit:
            return True, f"连接成功，接口返回 {len(names)} 个模型，已找到 {model}"
        preview = "、".join(recommend_models(names)[:3])
        if model:
            return True, (f"连接成功，接口返回 {len(names)} 个模型；"
                          f"当前填写的 {model} 不在列表里，可选：{preview}")
        return True, f"连接成功，接口返回 {len(names)} 个模型，推荐：{preview}"
    # 有些兼容服务不暴露 /models，再发一次最小对话请求
    if not str(model or "").strip():
        return False, "接口没有返回模型列表，请手动填写模型名"
    try:
        text = _post_cloud([{"role": "user", "content": "只回复 OK"}], model,
                           timeout, 0.0, False, key=key, base=base)
    except Exception as exc:
        return False, f"连接失败：{exc}"
    return (True, f"连接成功，模型回复：{text[:20]}") if text else (False, "连接成功但没有返回内容")
