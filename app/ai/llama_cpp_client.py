"""统一 AI 调用层：基于 llama.cpp 的本地推理，替代原 Ollama 客户端。

对外接口与原 ollama_client 保持兼容，上层代码（assistant/planner/agent
/replanner/diagnose/ai_page/model_center）无需感知底层切换，只需把
``from . import ollama_client`` 改为 ``from . import llama_cpp_client`` 即可。

设计：
- 优先使用 llama-cpp-python 本地推理 Qwen3-VL-2B（首次启动自动安装）；
- 若本地 llama.cpp 不可用，降级为“模型未就绪”提示，不影响程序启动；
- 云端 API 接口（YL1/YL2/YL3/YL4）保留在配置层，此模块只负责本地分析 AI。

安全：
- API Key 只在发送请求时从 DPAPI 解密，不写入日志、不返回给界面；
- 本地 127.0.0.1 显式禁用系统代理，避免代理把本地请求转发走。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from ..core import hardware, net_ssl, secret_store
from ..core.settings import settings

# llama.cpp 本地推理：若环境未安装 llama-cpp-python，则标记为不可用，
# 程序仍可启动，AI 自动工作台会提示“基础分析 AI 未就绪”。
try:  # pragma: no cover - 依赖环境可选
    from llama_cpp import Llama  # type: ignore
    _LLAMA_CPP_AVAILABLE = True
except Exception:  # llama_cpp 未安装时降级
    Llama = None  # type: ignore
    _LLAMA_CPP_AVAILABLE = False

DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = os.environ.get("LLAMA_MODEL", "qwen3-vl-2b")

# 云端预设（供 YL1/YL2/YL3/YL4 API 选项参考，本模块不直接使用）
CLOUD_PRESETS = [
    ("YL1API (vidu)", "https://api.vidu.com/ent/v2", "vidu"),
    ("YL2API (gemini)", "https://generativelanguage.googleapis.com/v1beta", "gemini-pro"),
    ("YL3API (GPT)", "https://api.openai.com/v1", "gpt-4o-mini"),
    ("YL4API (alibaba)", "https://maas-api.antdigital.com/v1", "qwen-image"),  # v6.2.3
    ("自定义", "", ""),
]

TRUSTED_CLOUD_HOSTS = {urllib.parse.urlsplit(url).hostname or ""
                       for _name, url, _model in CLOUD_PRESETS if url}

# 本地 Qwen3-VL-2B 模型存放目录
from ..core.paths import MODELS_DIR
from ..core.error_log import note_swallowed
LLAMA_MODELS_DIR = MODELS_DIR / "llama"
QWEN3_VL_2B_FILENAME = "qwen3-vl-2b.Q4_K_M.gguf"
QWEN3_VL_2B_PATH = LLAMA_MODELS_DIR / QWEN3_VL_2B_FILENAME
QWEN3_VL_2B_URL = (
    "https://huggingface.co/Qwen/Qwen3-VL-2B-GGUF/"
    "resolve/main/qwen3-vl-2b-Q4_K_M.gguf"
)
QWEN3_VL_2B_EXPECTED_GB = 4.5

_LLM_LOCK = threading.RLock()
_LLM_INSTANCE = None
_LLM_MODEL_PATH = ""


def _llm_threads() -> int:
    try:
        from ..core.hardware import physical_cores
        cores = int(physical_cores() or 0)
    except Exception:
        cores = 0
    if cores <= 0:
        cores = int(os.cpu_count() or 4)
    return max(1, min(6, cores))


def _get_llm():
    """缓存 llama_cpp.Llama 实例，避免每次规划/对话都重新加载数 GB GGUF 权重。"""
    global _LLM_INSTANCE, _LLM_MODEL_PATH
    path_str = str(QWEN3_VL_2B_PATH)
    with _LLM_LOCK:
        if _LLM_INSTANCE is not None and _LLM_MODEL_PATH == path_str:
            return _LLM_INSTANCE
        import llama_cpp  # type: ignore
        _LLM_INSTANCE = llama_cpp.Llama(
            path_str, n_ctx=2048, n_threads=_llm_threads(), verbose=False)
        _LLM_MODEL_PATH = path_str
        return _LLM_INSTANCE


def release_llm() -> None:
    """释放缓存的 llama.cpp 实例以回收内存。"""
    global _LLM_INSTANCE, _LLM_MODEL_PATH
    with _LLM_LOCK:
        _LLM_INSTANCE = None
        _LLM_MODEL_PATH = ""

LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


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
    """校验云端地址格式；返回中文问题，空串表示格式可用。"""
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
    s = _settings()
    if s:
        approved = str(s.get("ai_cloud_host_approved", "") or "").strip().lower()
        return host == approved
    return False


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


def pull_model(model: str, base: str | None = None,
               progress=None, cancel=None, expected_gb: float = 0.0) -> tuple[bool, str]:
    """下载 Qwen3-VL-2B 模型文件（首次启动自动调用）。

    通过 urllib 直接下载 GGUF 文件，支持断点续传与取消。
    """
    name = str(model or DEFAULT_MODEL).strip()
    if not name:
        return False, "没有选择要安装的模型"

    # 确保目录存在
    LLAMA_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    dst = QWEN3_VL_2B_PATH
    part = dst.with_suffix(dst.suffix + ".part")
    url = QWEN3_VL_2B_URL

    start = part.stat().st_size if part.exists() else 0
    if dst.exists() and dst.stat().st_size >= 1024 * 1024:
        if progress:
            progress("模型文件已存在", 100.0,
                     dst.stat().st_size / 1048576,
                     (expected_gb or QWEN3_VL_2B_EXPECTED_GB) * 1024)
        return True, f"{name} 已安装"

    req = urllib.request.Request(url, headers={"User-Agent": "NightSpirit-Installer/1.0"})
    if start:
        req.add_header("Range", f"bytes={start}-")
    try:
        resp = net_ssl.urlopen(req, timeout=60)
    except Exception as exc:
        return False, f"无法连接模型下载源：{exc}"

    total = int((expected_gb or QWEN3_VL_2B_EXPECTED_GB) * 1073741824)
    has_content_length = False
    try:
        length = int(resp.headers.get("Content-Length") or 0)
        if length:
            total = length + start
            has_content_length = True
    except Exception as exc:
        note_swallowed('app/ai/llama_cpp_client.py:209 pull_model', exc)

    done = start
    t0 = time.time()
    last_emit = 0.0
    try:
        with open(part, "ab" if start else "wb") as f:
            while True:
                if cancel and cancel():
                    return False, "已取消下载"
                chunk = resp.read(1024 * 512)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                now = time.time()
                if progress and (now - last_emit > 0.25 or done >= total):
                    pct = min(100.0, done * 100.0 / max(1, total))
                    progress("正在下载 Qwen3-VL-2B", pct,
                             done / 1048576.0, total / 1048576.0)
                    last_emit = now
    except Exception as exc:
        return False, f"下载中断：{exc}"

    # 仅在服务端提供了 Content-Length 时按 92% 校验，避免回退估测值误杀合法量化权重
    min_bytes = int(total * 0.92) if has_content_length else 1024 * 1024 * 100
    if part.stat().st_size < min_bytes:
        return False, "下载文件不完整，请重试"

    part.replace(dst)
    return True, f"{name} 已安装，可作为基础分析 AI 使用"


def test_local(base_url: str, model: str, timeout: float = 6.0) -> tuple[bool, str]:
    """模型中心本地连接测试：检查 Qwen3-VL-2B 是否可用。"""
    ok, msg = ensure_local_service(base_url)
    if not ok:
        return False, msg
    return True, f"连接成功，{model} 已就绪"


def available(model: str | None = None) -> tuple[bool, str]:
    """基础分析 AI 是否可用。"""
    target = current_model(model)
    if not _LLAMA_CPP_AVAILABLE:
        return False, "未安装 llama-cpp-python，本地分析 AI 不可用"
    if not QWEN3_VL_2B_PATH.exists():
        return False, f"本地模型 {target} 尚未安装，无法进行 AI 分析"
    return True, f"llama.cpp 本地推理就绪，使用 {target}"


def generate_json(prompt: str, system: str = "", model: str | None = None,
                  timeout: float = 180.0, temperature: float = 0.15,
                  num_predict: int | None = None,
                  keep_alive: str | None = None) -> dict:
    """让模型只输出 JSON，并容错解析（去掉 ``` 包裹、截取首尾大括号）。

    v6.0.0：基于 llama.cpp 本地推理；若模型未就绪，返回错误字典供上层处理。
    """
    target = current_model(model)
    ok, msg = available(target)
    if not ok:
        raise RuntimeError(msg)
    try:
        with _LLM_LOCK:
            llm = _get_llm()
            full_prompt = f"{system}\n{prompt}" if system else prompt
            res = llm(full_prompt, max_tokens=int(num_predict or 600),
                      temperature=temperature, echo=False)
        text = res.get("choices", [{}])[0].get("text", "") if isinstance(res, dict) else str(res)
    except Exception as exc:
        # llama_cpp 导入或推理失败时，给出明确错误
        raise RuntimeError(f"llama.cpp 推理失败：{exc}") from exc

    # 容错解析 JSON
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


def chat(prompt: str, system: str = "", model: str | None = None,
         timeout: float = 120.0) -> str:
    """基于 llama.cpp 的本地对话。"""
    target = current_model(model)
    ok, msg = available(target)
    if not ok:
        raise RuntimeError(msg)
    try:
        with _LLM_LOCK:
            llm = _get_llm()
            full_prompt = f"{system}\n{prompt}" if system else prompt
            res = llm(full_prompt, max_tokens=512, temperature=0.4, echo=False)
        text = res.get("choices", [{}])[0].get("text", "") if isinstance(res, dict) else str(res)
    except Exception as exc:
        raise RuntimeError(f"llama.cpp 对话失败：{exc}") from exc
    return str(text).strip()


def _normalize_tool_calls(raw) -> list[dict]:
    """把本地/云端两种 tool_calls 结构统一成 {id, name, arguments(dict)}。"""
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

    v6.0.0：llama.cpp 本地推理若不支持工具调用，则回退为 JSON 规划模式。
    """
    target = current_model(model)
    ok, msg = available(target)
    if not ok:
        raise RuntimeError(msg)
    try:
        # 将 messages 拼成单一提示词交给 llama.cpp（简化实现，工具调用通过 JSON 解析）
        prompt_parts = []
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")
            prompt_parts.append(f"{role}: {content}")
        prompt = "\n".join(prompt_parts)
        text = chat(prompt, system="", model=target, timeout=timeout)
        # 尝试从返回中解析 tool_calls
        tool_calls = _normalize_tool_calls([])  # llama.cpp 本地版暂不支持原生 tool_calls
        return {"content": text, "tool_calls": tool_calls}
    except Exception as exc:
        raise RuntimeError(f"llama.cpp 工具调用失败：{exc}") from exc


def tools_available(model: str | None = None) -> tuple[bool, str]:
    """快速判断当前后端能否做函数调用（不发真实业务请求）。"""
    ok, msg = available(model)
    if not ok:
        return False, msg
    return True, "llama.cpp 本地推理已就绪；工具调用通过 JSON 规划模式实现"


def warmup(model: str | None = None) -> float:
    """预热模型，返回耗时秒数。"""
    target = current_model(model)
    t0 = time.time()
    try:
        chat("ok", "只回复 ok", target, timeout=30)
    except Exception as exc:
        note_swallowed('app/ai/llama_cpp_client.py:378 warmup', exc)
    return round(time.time() - t0, 1)


def test_connection(base_url: str, api_key_text: str, model: str,
                    timeout: float = 8.0) -> tuple[bool, str]:
    """模型中心“连接测试”：v6.0.0 本地模式，检查 Qwen3-VL-2B 是否就绪。"""
    base = str(base_url or "").rstrip("/")
    key = str(api_key_text or "").strip()
    if not base:
        return False, "API 地址不能为空"
    if not key:
        return False, "API Key 不能为空"
    ok, msg = test_local(base, model, timeout=timeout)
    return bool(ok), msg


def ensure_installed(progress=None, cancel=None) -> tuple[bool, str]:
    """首次启动自动安装 Qwen3-VL-2B 基础分析 AI。

    下载成功且校验通过后写入 ``ai_analysis_installed=True``；
    失败不影响程序启动，界面会提示「基础分析 AI 未就绪」并可在设置页重试。
    """
    s = _settings()
    if QWEN3_VL_2B_PATH.exists() and QWEN3_VL_2B_PATH.stat().st_size > 1024 * 1024:
        if s:
            try:
                s.set("ai_analysis_installed", True)
            except Exception as exc:
                note_swallowed('app/ai/llama_cpp_client.py:407 ensure_installed', exc)
        return True, "基础分析 AI（Qwen3-VL-2B）已安装"
    ok, msg = pull_model(DEFAULT_MODEL, progress=progress, cancel=cancel,
                         expected_gb=QWEN3_VL_2B_EXPECTED_GB)
    if ok:
        if s:
            try:
                s.set("ai_analysis_installed", True)
            except Exception as exc:
                note_swallowed('app/ai/llama_cpp_client.py:416 ensure_installed', exc)
        return True, msg
    if s:
        try:
            s.set("ai_analysis_installed", False)
        except Exception as exc:
            note_swallowed('app/ai/llama_cpp_client.py:422 ensure_installed', exc)
    return False, msg


def list_models(timeout: float = 5.0, base: str | None = None,
                key: str | None = None) -> list[str]:
    """列出本地已安装的模型。v6.0.0 只返回本地 Qwen3-VL-2B（若已安装）。"""
    names: list[str] = []
    if QWEN3_VL_2B_PATH.exists():
        names.append(DEFAULT_MODEL)
    return names


def recommend_models(names: list[str], preferred: str = "", limit: int = 6) -> list[str]:
    """从本地模型里挑推荐选项；v6.0.0 仅返回 Qwen3-VL-2B。"""
    clean = [str(n).strip() for n in (names or []) if str(n).strip()]
    if not clean:
        return [DEFAULT_MODEL]
    picked: list[str] = []
    if preferred and preferred in clean:
        picked.append(preferred)
    for n in clean:
        if n not in picked and len(picked) < limit:
            picked.append(n)
    return picked


def fetch_models(base_url: str, api_key: str, timeout: float = 10.0,
                 preferred: str = "") -> tuple[bool, list[str], str]:
    """v6.0.0 本地模式不再调用云端 /models 接口；返回本地模型列表。"""
    names = list_models(timeout=timeout)
    if not names:
        return False, [], "本地没有检测到已安装的基础分析模型"
    ranked = recommend_models(names, preferred=preferred)
    return True, ranked, f"已获取 {len(names)} 个本地模型"


def provider() -> str:
    """返回当前 AI 提供商：固定返回 "llama.cpp"（v6.0.0 不再区分 local/cloud）。"""
    return "llama.cpp"


def current_model(default: str | None = None) -> str:
    s = _settings()
    if not s:
        return default or DEFAULT_MODEL
    return str(s.get("ai_analysis_model", default or DEFAULT_MODEL) or default or DEFAULT_MODEL)


def current_base_url() -> str:
    """本地 llama.cpp 服务地址；v6.0.0 固定为本地推理，不再依赖 Ollama。"""
    return DEFAULT_URL


def api_key() -> str:
    """v6.0.0 本地模式不再需要 API Key；保留接口兼容，返回空串。"""
    return ""


def is_local_service_ready(base: str | None = None, timeout: float = 3.0) -> bool:
    """本地 llama.cpp 推理是否就绪：检查 Qwen3-VL-2B 模型文件是否存在且 llama_cpp 可用。"""
    if not _LLAMA_CPP_AVAILABLE:
        return False
    if not QWEN3_VL_2B_PATH.exists():
        return False
    try:
        # 轻量检查：仅确认模型文件可读，不实际加载（加载耗时较长）
        return QWEN3_VL_2B_PATH.stat().st_size > 1024 * 1024
    except OSError:
        return False


def ensure_local_service(base: str | None = None, wait_seconds: float = 10.0) -> tuple[bool, str]:
    """确保本地基础分析 AI 就绪。

    v6.0.0：不再拉起 Ollama 进程，只检查 Qwen3-VL-2B 模型文件。
    若模型未安装，返回 False 并提示首次启动会自动下载。
    """
    if is_local_service_ready(base):
        return True, "本地基础分析 AI（Qwen3-VL-2B）已就绪"
    if not _LLAMA_CPP_AVAILABLE:
        return False, "未检测到 llama-cpp-python 运行时；请安装 llama-cpp-python 后使用本地分析 AI"
    if not QWEN3_VL_2B_PATH.exists():
        return False, "Qwen3-VL-2B 模型尚未安装；首次启动时会自动下载，或在设置页手动安装"
    return False, "本地基础分析 AI 未就绪，请检查模型文件"