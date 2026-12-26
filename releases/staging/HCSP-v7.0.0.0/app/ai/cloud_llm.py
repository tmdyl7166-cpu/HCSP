"""云端 LLM 适配层（Phase D）：OpenAI 兼容协议 + Gemini 原生协议；本地 llama.cpp 为默认离线回退。

- OpenAI 兼容：YL3API（gpt）、YL4API（alibaba，MaaS）
- Gemini 原生：YL2API（generateContent，支持文字与内联图片）
- 其余供应商（YL1API vidu 视频、YL5API 阿里云百炼作图）在软件里未配置文字模型，会明确中文说明并拒绝，
  不会伪装成已接入。
- 五级测试 ``probe_levels``：① 地址连接 ② Key 有效 ③ 模型权限 ④ 真实文字推理 ⑤ 真实图片理解。
- 每次请求写入 ``core.api_usage``（请求量 / Token / 任务量），错误信息先脱敏，不含密钥。
"""
from __future__ import annotations

import base64
import json
import time

from ..core import api_providers, api_usage, image_ai

DEFAULT_LLM_MODEL = {"gemini": "gemini-2.5-flash", "gpt": "gpt-4o-mini", "alibaba": "qwen-plus"}

UNSUPPORTED_LLM = {
    "vidu": "YL1API（vidu）在软件中仅接入视频生成接口，未提供文字对话模型",
    "alibaba_cloud": "YL5API（阿里云百炼）在软件中按作图接口接入，未配置文字模型；文字规划请用 YL2API(Gemini) / YL3API(GPT) / YL4API(Alibaba MaaS) 或本地 llama.cpp",
}

LEVEL_NAMES = ["地址连接", "Key 有效", "模型权限", "真实文字推理", "真实图片理解"]


class CloudLLMError(RuntimeError):
    """云端 LLM 调用失败（中文原因已脱敏）。"""


# ---------------------------------------------------------------- 传输与解析
def _body_json(result: dict) -> dict:
    raw = result.get("body") or b""
    try:
        data = json.loads(raw.decode("utf-8", "ignore"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _err_text(result: dict, secret: str = "") -> str:
    status = int(result.get("status") or 0)
    msg = image_ai._sanitize(image_ai._error_message_from_body(result.get("body") or b""), secret)
    if status == 0:
        return image_ai._sanitize(result.get("error") or "网络不可达", secret)
    return f"HTTP {status}" + (f"：{msg}" if msg else "")


def _gemini_contents(messages: list[dict]) -> tuple[list[dict], list[dict]]:
    system_parts: list[dict] = []
    contents: list[dict] = []
    for msg in messages or []:
        role = str(msg.get("role") or "user").lower()
        content = msg.get("content")
        parts: list[dict] = []
        if isinstance(content, str):
            parts.append({"text": content})
        elif isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    parts.append({"text": str(block.get("text") or "")})
                elif block.get("type") == "image_url":
                    url = str((block.get("image_url") or {}).get("url") or "")
                    if url.startswith("data:") and ";base64," in url:
                        head, b64 = url.split(",", 1)
                        mime = head[5:].split(";")[0] or "image/png"
                        parts.append({"inline_data": {"mime_type": mime, "data": b64}})
        if not parts:
            continue
        if role == "system":
            system_parts.extend(parts)
        else:
            contents.append({"role": "model" if role == "assistant" else "user", "parts": parts})
    return system_parts, contents


def _request_openai(cfg, secret: str, model: str, messages: list[dict], timeout: float,
                    max_tokens: int, temperature: float) -> dict:
    url = f"{cfg.base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
    payload = {"model": model, "messages": messages, "max_tokens": int(max_tokens),
               "temperature": float(temperature)}
    result = image_ai._open_json(url, method="POST", headers=headers, payload=payload,
                                 timeout=float(timeout))
    status = int(result.get("status") or 0)
    if not (200 <= status < 300):
        return {"ok": False, "status": status, "error": _err_text(result, secret),
                "retryable": status == 0 or status == 429 or status >= 500,
                "text": "", "prompt_tokens": 0, "completion_tokens": 0}
    data = _body_json(result)
    choices = data.get("choices") or []
    text = ""
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, str):
            text = content.strip()
        elif isinstance(content, list):
            text = "".join(str(p.get("text") or "") for p in content
                           if isinstance(p, dict)).strip()
    usage = data.get("usage") or {}
    return {"ok": bool(text), "status": status, "text": text,
            "error": "" if text else "服务端返回 200，但响应里没有可读文字",
            "retryable": False,
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0)}


def _request_gemini(cfg, secret: str, model: str, messages: list[dict], timeout: float,
                    max_tokens: int, temperature: float) -> dict:
    url = f"{cfg.base_url.rstrip('/')}/models/{model}:generateContent"
    headers = {"x-goog-api-key": secret, "Content-Type": "application/json"}
    system_parts, contents = _gemini_contents(messages)
    payload: dict = {"contents": contents,
                     "generationConfig": {"maxOutputTokens": int(max_tokens),
                                          "temperature": float(temperature)}}
    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}
    result = image_ai._open_json(url, method="POST", headers=headers, payload=payload,
                                 timeout=float(timeout))
    status = int(result.get("status") or 0)
    if not (200 <= status < 300):
        return {"ok": False, "status": status, "error": _err_text(result, secret),
                "retryable": status == 0 or status == 429 or status >= 500,
                "text": "", "prompt_tokens": 0, "completion_tokens": 0}
    data = _body_json(result)
    candidates = data.get("candidates") or []
    text = ""
    if candidates and isinstance(candidates[0], dict):
        content = candidates[0].get("content") or {}
        for part in content.get("parts") or []:
            if isinstance(part, dict) and part.get("text"):
                text += str(part.get("text"))
    usage = data.get("usageMetadata") or {}
    text = text.strip()
    return {"ok": bool(text), "status": status, "text": text,
            "error": "" if text else "服务端返回 200，但响应里没有可读文字",
            "retryable": False,
            "prompt_tokens": int(usage.get("promptTokenCount") or 0),
            "completion_tokens": int(usage.get("candidatesTokenCount") or 0)}


def _dispatch(cfg, secret: str, model: str, messages: list[dict], timeout: float,
              max_tokens: int, temperature: float) -> dict:
    if cfg.provider == "gemini":
        return _request_gemini(cfg, secret, model, messages, timeout, max_tokens, temperature)
    return _request_openai(cfg, secret, model, messages, timeout, max_tokens, temperature)


# ---------------------------------------------------------------- 对外接口
def chat(provider_key: str, messages: list[dict], *, base_url: str | None = None,
         model: str | None = None, timeout: float | None = None, max_tokens: int = 512,
         temperature: float = 0.2, max_retries: int | None = None) -> dict:
    """调用指定云端供应商做文字/图片推理；失败抛 CloudLLMError（中文、已脱敏）。"""
    cfg = api_providers.get_config(provider_key)
    if cfg is None:
        raise CloudLLMError(f"未知的 API 类型：{provider_key}")
    if cfg.provider in UNSUPPORTED_LLM:
        api_usage.record(cfg.key, kind="chat", ok=False, error=UNSUPPORTED_LLM[cfg.provider])
        raise CloudLLMError(UNSUPPORTED_LLM[cfg.provider])
    if base_url:
        problem = image_ai.validate_base_url(base_url)
        if problem:
            raise CloudLLMError(problem)
        cfg.base_url = base_url.rstrip("/")
    secret, _source = api_providers.resolve_key(cfg.key)
    if not secret:
        msg = (f"{cfg.label} 未配置 API 密钥：请填写并激活，或设置环境变量 "
               f"HCSP_API_KEY_{cfg.key}")
        api_usage.record(cfg.key, kind="chat", ok=False, error=msg)
        raise CloudLLMError(msg)
    model_use = str(model or cfg.llm_model or DEFAULT_LLM_MODEL.get(cfg.provider, "")).strip()
    if not model_use:
        raise CloudLLMError(f"{cfg.label} 没有配置云端文字模型名")
    if model_use != cfg.llm_model:
        cfg.llm_model = model_use
    timeout_use = float(timeout or cfg.timeout_s)
    retries = cfg.max_retries if max_retries is None else max(0, int(max_retries))
    last_error = ""
    for attempt in range(1, retries + 2):
        res = _dispatch(cfg, secret, model_use, messages, timeout_use, max_tokens, temperature)
        if res.get("ok"):
            api_usage.record(cfg.key, kind="chat", ok=True,
                             prompt_tokens=res.get("prompt_tokens", 0),
                             completion_tokens=res.get("completion_tokens", 0))
            return {"text": res["text"], "provider": cfg.key, "provider_name": cfg.vendor,
                    "model": model_use, "prompt_tokens": res.get("prompt_tokens", 0),
                    "completion_tokens": res.get("completion_tokens", 0),
                    "attempts": attempt}
        last_error = str(res.get("error") or "未知错误")
        api_usage.record(cfg.key, kind="chat", ok=False, error=last_error)
        if not res.get("retryable") or attempt > retries:
            break
        time.sleep(min(1.5, 0.25 * attempt))
    raise CloudLLMError(f"{cfg.label}（{cfg.vendor}）云端调用失败：{last_error}")


def chat_with_fallback(messages: list[dict], provider_key: str = "", *, allow_cloud: bool = True,
                       base_url: str | None = None, model: str | None = None,
                       timeout: float | None = None, max_tokens: int = 512) -> dict:
    """优先云端（指定或默认 LLM 供应商），失败/未配置时回退本地 llama.cpp。

    返回 dict：text / provider / provider_name / model / fallback(bool) / cloud_error。
    """
    key = str(provider_key or api_providers.default_provider("llm") or "").strip()
    cloud_error = ""
    if allow_cloud and key:
        try:
            res = chat(key, messages, base_url=base_url, model=model, timeout=timeout,
                       max_tokens=max_tokens)
            res["fallback"] = False
            res["cloud_error"] = ""
            res["task"] = True
            api_usage.record(key, kind="task", ok=True, task=True)
            return res
        except Exception as exc:
            cloud_error = str(exc)
    from . import llama_cpp_client as local_llm

    system = "\n".join(str(m.get("content") or "") for m in messages
                       if str(m.get("role")) == "system" and isinstance(m.get("content"), str))
    prompt = "\n".join(str(m.get("content") or "") for m in messages
                       if str(m.get("role")) != "system" and isinstance(m.get("content"), str))
    text = local_llm.chat(prompt, system=system)
    api_usage.record("llama.cpp", kind="task", ok=True, task=True)
    return {"text": text, "provider": "llama.cpp", "provider_name": "本地 llama.cpp",
            "model": local_llm.current_model(), "prompt_tokens": 0, "completion_tokens": 0,
            "attempts": 1, "fallback": True, "cloud_error": cloud_error, "task": True}


def llm_available() -> bool:
    """是否配置了可用的云端文字规划供应商（默认 LLM 供应商 + 可解析到密钥）。"""
    key = api_providers.default_provider("llm")
    if not key:
        return False
    cfg = api_providers.get_config(key)
    if cfg is None or cfg.provider in UNSUPPORTED_LLM:
        return False
    secret, _src = api_providers.resolve_key(key)
    return bool(secret)


def _parse_json_text(text: str):
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw[:4].lower() == "json":
            raw = raw[4:]
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def generate_json_with_fallback(prompt: str, system: str = "", *, model: str | None = None,
                                timeout: float | None = None, temperature: float = 0.15,
                                num_predict: int | None = None) -> dict:
    """工作台规划类请求：配置了云端默认 LLM 时优先云端（返回可解析 JSON），
    未配置 / 失败 / 返回非 JSON 时回退本地 llama.cpp ``generate_json``（行为与旧版一致）。"""
    key = str(api_providers.default_provider("llm") or "").strip()
    if key:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": str(prompt or "")})
        try:
            res = chat(key, messages, model=model, timeout=timeout or 45.0,
                       max_tokens=int(num_predict or 600), temperature=temperature)
            data = _parse_json_text(res.get("text") or "")
            if data is not None:
                api_usage.record(key, kind="task", ok=True, task=True)
                return data
        except Exception:
            pass
    from . import llama_cpp_client as local_llm

    return local_llm.generate_json(prompt, system=system, model=model,
                                   timeout=float(timeout or 180.0), temperature=temperature,
                                   num_predict=num_predict)


# ---------------------------------------------------------------- 五级测试
def _tiny_png_data_url() -> str:
    from . import llama_cpp_client as local_llm

    raw = local_llm._tiny_png_bytes(32, 32, (208, 32, 32))
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _model_list(cfg, secret: str, timeout: float) -> tuple[bool, list[str], str]:
    url = f"{cfg.base_url.rstrip('/')}{cfg.probe_path}"
    headers = {}
    if cfg.auth == "token":
        headers["Authorization"] = f"Token {secret}"
    elif cfg.auth == "x-goog-api-key":
        headers["x-goog-api-key"] = secret
    else:
        headers["Authorization"] = f"Bearer {secret}"
    result = image_ai._open_json(url, method="GET", headers=headers, timeout=timeout)
    status = int(result.get("status") or 0)
    if not (200 <= status < 300):
        return False, [], _err_text(result, secret)
    data = _body_json(result)
    names: list[str] = []
    for row in (data.get("data") or data.get("models") or []):
        if isinstance(row, dict):
            names.append(str(row.get("id") or row.get("name") or ""))
        elif isinstance(row, str):
            names.append(row)
    return True, [n for n in names if n], ""


def probe_levels(provider_key: str, secret: str | None = None, *, base_url: str | None = None,
                 model: str | None = None, timeout: float | None = None) -> dict:
    """五级状态测试；每级返回 {level, id, name, ok, detail}，不抛异常。"""
    cfg = api_providers.get_config(provider_key)
    if cfg is None:
        return {"key": str(provider_key or ""), "ok": False, "levels": [],
                "message": f"未知的 API 类型：{provider_key}"}
    if secret is None:
        secret, _src = api_providers.resolve_key(cfg.key)
    secret = image_ai.clean_api_key(secret)
    base = str(base_url if base_url is not None else cfg.base_url).strip().rstrip("/")
    cfg.base_url = base  # 后续各级（模型列表 / 推理）统一走本次测试的地址，避免误连真实云端
    timeout_use = float(timeout or cfg.timeout_s)
    llm_model = str(model or cfg.llm_model or DEFAULT_LLM_MODEL.get(cfg.provider, "")).strip()
    levels: list[dict] = []

    def add(idx: int, ok: bool, detail: str) -> None:
        levels.append({"level": idx, "id": ("connect", "key", "model", "text", "vision")[idx - 1],
                       "name": LEVEL_NAMES[idx - 1], "ok": bool(ok), "detail": str(detail)})

    # ① 地址连接
    problem = image_ai.validate_base_url(base)
    if problem:
        add(1, False, problem)
    else:
        res = image_ai._open_json(base, method="GET", timeout=min(timeout_use, 15.0))
        status = int(res.get("status") or 0)
        if status == 0:
            add(1, False, image_ai._sanitize(res.get("error") or "无法连接", secret)
                + "；" + image_ai._network_hint(res))
        else:
            add(1, True, f"地址可达（HTTP {status}）")
    if not levels[-1]["ok"]:
        return _finish(cfg, levels, llm_model)

    # ② Key 有效（复用 image_ai.probe_api 的只读探测与中文分类）
    if not secret:
        add(2, False, f"未配置 API 密钥（可填写密钥或设置环境变量 HCSP_API_KEY_{cfg.key}）")
        api_usage.record(cfg.key, kind="probe_key", ok=False, error="未配置 API 密钥")
    else:
        probe = image_ai.probe_api(cfg.key, secret, base_url=base, model=llm_model or cfg.model,
                                   timeout=min(timeout_use, 20.0))
        ok = bool(probe.get("ok"))
        detail = str(probe.get("message") or "") + (
            f"（{probe.get('hint')}）" if probe.get("hint") and not ok else "")
        add(2, ok, detail or probe.get("kind") or "")
        api_usage.record(cfg.key, kind="probe_key", ok=ok, error="" if ok else detail)
    if not levels[-1]["ok"]:
        return _finish(cfg, levels, llm_model)

    # ③ 模型权限
    if cfg.provider in UNSUPPORTED_LLM:
        add(3, False, UNSUPPORTED_LLM[cfg.provider])
    elif cfg.provider in ("gpt", "alibaba"):
        ok_list, names, err = _model_list(cfg, secret, min(timeout_use, 15.0))
        if ok_list and names:
            match = [n for n in names if n == llm_model or n.split("/")[-1] == llm_model
                     or llm_model in n or n.endswith("/" + llm_model)]
            if match:
                add(3, True, f"模型 {llm_model} 在密钥可用列表（共 {len(names)} 个）")
            else:
                add(3, False, f"模型 {llm_model} 不在该密钥的可用模型列表（共 {len(names)} 个）；"
                              f"请在配置里改用账号有权限的模型名")
        else:
            # 网关不提供 /models：用 1 token 的最小请求探模型权限
            res = _dispatch(cfg, secret, llm_model, [{"role": "user", "content": "ping"}],
                            min(timeout_use, 20.0), 1, 0.0)
            low = str(res.get("error") or "").lower()
            if res.get("ok"):
                add(3, True, f"模型 {llm_model} 最小请求被接受")
            elif res.get("status") in (400, 403, 404) and "model" in low:
                add(3, False, f"模型 {llm_model} 无权限或不存在：{res.get('error')}")
            else:
                add(3, False, str(res.get("error") or err or "模型权限检测失败"))
    elif cfg.provider == "gemini":
        ok_list, names, err = _model_list(cfg, secret, min(timeout_use, 15.0))
        if ok_list and names:
            norm = [n.split("/")[-1] for n in names]
            if llm_model in norm or any(llm_model in n for n in norm):
                add(3, True, f"模型 {llm_model} 在密钥可用列表（共 {len(names)} 个）")
            else:
                add(3, False, f"模型 {llm_model} 不在该密钥的可用模型列表（共 {len(names)} 个）")
        else:
            add(3, False, f"读取 Gemini 模型列表失败：{err or '空列表'}")
    api_usage.record(cfg.key, kind="probe_model", ok=levels[-1]["ok"],
                     error="" if levels[-1]["ok"] else levels[-1]["detail"])
    if not levels[-1]["ok"]:
        return _finish(cfg, levels, llm_model)

    # ④ 真实文字推理
    res = _dispatch(cfg, secret, llm_model,
                    [{"role": "user", "content": "请只回复两个字：你好"}],
                    min(timeout_use, 30.0), 16, 0.0)
    ok_text = bool(res.get("ok"))
    detail_text = (f"回复：{res.get('text')[:40]}" if ok_text
                   else str(res.get("error") or "没有返回文字"))
    add(4, ok_text, detail_text)
    api_usage.record(cfg.key, kind="probe_text", ok=ok_text,
                     prompt_tokens=res.get("prompt_tokens", 0),
                     completion_tokens=res.get("completion_tokens", 0),
                     error="" if ok_text else detail_text)
    if not ok_text:
        return _finish(cfg, levels, llm_model)

    # ⑤ 真实图片理解
    vision_model = llm_model
    vision_messages = [{"role": "user", "content": [
        {"type": "text", "text": "这张小图是什么颜色？只回答颜色。"},
        {"type": "image_url", "image_url": {"url": _tiny_png_data_url()}},
    ]}]
    res = _dispatch(cfg, secret, vision_model, vision_messages, min(timeout_use, 45.0), 24, 0.0)
    ok_vision = bool(res.get("ok"))
    detail_vision = (f"回复：{res.get('text')[:40]}" if ok_vision
                     else str(res.get("error") or "没有返回文字"))
    add(5, ok_vision, detail_vision)
    api_usage.record(cfg.key, kind="probe_vision", ok=ok_vision,
                     prompt_tokens=res.get("prompt_tokens", 0),
                     completion_tokens=res.get("completion_tokens", 0),
                     error="" if ok_vision else detail_vision)
    return _finish(cfg, levels, llm_model)


def _finish(cfg, levels: list[dict], model_used: str) -> dict:
    full = []
    for idx in range(1, 6):
        found = next((l for l in levels if l["level"] == idx), None)
        if found is None:
            found = {"level": idx, "id": ("connect", "key", "model", "text", "vision")[idx - 1],
                     "name": LEVEL_NAMES[idx - 1], "ok": False,
                     "detail": "前一级未通过，未继续测试"}
        full.append(found)
    failed = next((l for l in full if not l["ok"]), None)
    message = "五级测试全部通过" if failed is None else (
        f"第 {failed['level']} 级「{failed['name']}」未通过：{failed['detail']}")
    return {"key": cfg.key, "label": cfg.label, "provider": cfg.provider, "model": model_used,
            "ok": failed is None, "levels": full, "message": message}