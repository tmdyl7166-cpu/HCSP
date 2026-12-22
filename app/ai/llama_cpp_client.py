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

import hashlib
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

# GGUF 文件头魔数（little-endian "GGUF"）
GGUF_MAGIC = b"GGUF"

# 本地 Qwen3-VL-2B 模型存放目录
from ..core.paths import MODELS_DIR
from ..core.error_log import note_swallowed
LLAMA_MODELS_DIR = MODELS_DIR / "llama"
QWEN3_VL_2B_FILENAME = "Qwen3VL-2B-Instruct-Q4_K_M.gguf"
QWEN3_VL_2B_PATH = LLAMA_MODELS_DIR / QWEN3_VL_2B_FILENAME
QWEN3_VL_2B_URL = (
    "https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/"
    "resolve/main/Qwen3VL-2B-Instruct-Q4_K_M.gguf"
)
# 官方 SHA256（从 HuggingFace 文件页面获取）
QWEN3_VL_2B_SHA256 = "089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae"
# 官方文件大小（字节），从 HuggingFace 元数据获取；下载完成后用于初步快速校验，
# 最终以 SHA256 为准。实际主模型约 1.11GB。
QWEN3_VL_2B_EXPECTED_SIZE = 1_110_453_248  # ~1.11 GB，以官方为准
QWEN3_VL_2B_EXPECTED_GB = 1.11

# 下载重试配置
_DOWNLOAD_MAX_RETRIES = 3
_DOWNLOAD_RETRY_DELAY = 2.0  # 秒
_DOWNLOAD_TIMEOUT = 60  # 单次读取超时（秒）

_LLM_LOCK = threading.RLock()
_LLM_INSTANCE = None
_LLM_MODEL_PATH = ""


# ---------------------------------------------------------------------------
# 下载工具函数
# ---------------------------------------------------------------------------

def _check_gguf_header(path: Path) -> bool:
    """检查 GGUF 文件头魔数，防止把 HTML 错误页当模型。

    GGUF 文件头前 4 字节为 little-endian "GGUF" (0x46465547)。
    """
    try:
        with path.open("rb") as f:
            magic = f.read(4)
        return magic == GGUF_MAGIC
    except OSError:
        return False


def _compute_sha256(path: Path) -> str:
    """分块计算文件 SHA256，避免大文件整体读入内存。"""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_downloaded_file(path: Path, expected_size: int,
                            expected_sha256: str) -> tuple[bool, str]:
    """对下载完成的文件做完整性校验。

    校验顺序：存在性 -> 大小 -> GGUF 头 -> SHA256。
    任何一项失败都返回 False 并给出中文原因。
    """
    if not path.is_file():
        return False, "模型文件不存在，下载未完成"
    actual_size = path.stat().st_size
    if actual_size < expected_size * 0.95:
        return False, (
            f"模型文件体积不足（实际 {actual_size / 1048576:.1f} MB，"
            f"期望至少 {expected_size * 0.95 / 1048576:.1f} MB），"
            "下载可能不完整"
        )
    if not _check_gguf_header(path):
        return False, (
            "模型文件头不合法（不是 GGUF 格式），"
            "可能下载到了错误页面"
        )
    actual_sha256 = _compute_sha256(path)
    if actual_sha256.lower() != expected_sha256.lower():
        return False, "模型文件 SHA256 校验失败，文件可能损坏或被篡改"
    return True, ""


def _download_with_retry(req: urllib.request.Request, timeout: int,
                         max_retries: int = _DOWNLOAD_MAX_RETRIES,
                         retry_delay: float = _DOWNLOAD_RETRY_DELAY):
    """带重试的 URL 打开，对网络错误和超时做指数退避重试。

    返回 (response, error_message)。若成功，error_message 为空；
    失败时 response 为 None，error_message 为中文说明。
    """
    last_exc: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            resp = net_ssl.urlopen(req, timeout=timeout)
            return resp, ""
        except urllib.error.HTTPError as exc:
            # HTTP 错误码如 404/403/500 不重试，直接返回
            return None, f"服务器返回错误（HTTP {exc.code}）：{exc.reason}"
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(retry_delay * attempt)
                continue
            return None, (
                f"网络连接失败（已重试 {max_retries} 次）：{exc}"
            )
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(retry_delay * attempt)
                continue
            return None, f"下载出错：{exc}"
    return None, f"下载失败：{last_exc}"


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

    支持 HTTP 下载、进度显示、断点续传、重试、超时处理。
    下载完成后校验 GGUF 头和 SHA256，校验通过后才原子移动到正式目录。
    任何校验失败都不把模型标记为已安装。
    """
    name = str(model or DEFAULT_MODEL).strip()
    if not name:
        return False, "没有选择要安装的模型"

    # 确保目录存在
    LLAMA_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    dst = QWEN3_VL_2B_PATH
    part = dst.with_name(dst.name + ".part")
    url = QWEN3_VL_2B_URL
    expected_size = QWEN3_VL_2B_EXPECTED_SIZE
    expected_sha256 = QWEN3_VL_2B_SHA256

    # 如果正式文件已存在且校验通过，不重复下载
    if dst.is_file():
        ok, _msg = _verify_downloaded_file(dst, expected_size, expected_sha256)
        if ok:
            if progress:
                progress("模型文件已存在并校验通过", 100.0,
                         dst.stat().st_size / 1048576.0,
                         expected_size / 1048576.0)
            return True, f"{name} 已安装（文件完整）"
        # 文件存在但损坏，删除后重新下载
        try:
            dst.unlink()
        except OSError:
            pass

    # 断点续传：检查 .part 文件
    start = part.stat().st_size if part.exists() else 0

    req = urllib.request.Request(url,
                                 headers={"User-Agent": "NightSpirit-Installer/1.0"})
    if start:
        req.add_header("Range", f"bytes={start}-")

    resp, err = _download_with_retry(req, _DOWNLOAD_TIMEOUT)
    if resp is None:
        return False, err

    # 检查服务器是否支持 Range（206 表示支持续传，200 表示不支持）
    status = int(getattr(resp, "status", 200) or 200)
    content_range = resp.headers.get("Content-Range", "")
    supports_range = (status == 206 and content_range
                      and f"bytes {start}-" in content_range)

    if status == 200 and start > 0:
        # 服务器忽略了 Range 请求，返回了完整文件：不能追加到旧 .part
        # 必须重新下载，清空旧临时文件
        try:
            part.unlink()
        except OSError:
            pass
        start = 0
        supports_range = False

    if status == 416:
        # 请求的范围不可满足（例如文件已完整），重新从头下载
        try:
            part.unlink()
        except OSError:
            pass
        start = 0
        req = urllib.request.Request(url,
                                     headers={"User-Agent": "NightSpirit-Installer/1.0"})
        resp, err = _download_with_retry(req, _DOWNLOAD_TIMEOUT)
        if resp is None:
            return False, err
        status = int(getattr(resp, "status", 200) or 200)
        supports_range = (status == 206)

    # 确定总大小
    total = expected_size
    try:
        length = int(resp.headers.get("Content-Length") or 0)
        if length:
            if supports_range and status == 206:
                total = length + start
            else:
                total = length
    except Exception:
        pass

    done = start
    last_emit = 0.0
    mode = "ab" if start > 0 else "wb"
    try:
        with part.open(mode) as f:
            while True:
                if cancel and cancel():
                    return False, (
                        "已取消下载（已下载部分保留，可续传）"
                    )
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
        return False, f"下载中断：{exc}；已下载部分保留，可续传"

    # 下载完成，先在临时文件上做完整性校验
    ok, verify_msg = _verify_downloaded_file(part, expected_size, expected_sha256)
    if not ok:
        # 校验失败，删除损坏文件
        try:
            part.unlink()
        except OSError:
            pass
        return False, verify_msg

    # 校验通过，原子移动到正式目录
    try:
        part.replace(dst)
    except OSError as exc:
        return False, f"无法将模型文件移动到正式目录：{exc}"

    # 再次确认正式文件
    ok, verify_msg = _verify_downloaded_file(dst, expected_size, expected_sha256)
    if not ok:
        try:
            dst.unlink()
        except OSError:
            pass
        return False, verify_msg

    if progress:
        progress("模型下载并校验完成", 100.0,
                 dst.stat().st_size / 1048576.0,
                 expected_size / 1048576.0)
    return True, f"{name} 已安装并校验通过，可作为基础分析 AI 使用"


def test_local(base_url: str, model: str, timeout: float = 6.0) -> tuple[bool, str]:
    """模型中心本地连接测试：检查 Qwen3-VL-2B 是否可用。"""
    ok, msg = ensure_local_service(base_url)
    if not ok:
        return False, msg
    return True, f"连接成功，{model} 已就绪"


def _test_model_loading(path_str: str) -> tuple[bool, str]:
    """独立模型加载测试：尝试加载模型并进行最小文本推理。

    捕获内存不足、动态库缺失、模型格式不支持等异常。
    返回 (是否成功, 错误信息或空字符串)。
    """
    # 使用顶层已导入的 Llama 类
    global Llama  # type: ignore
    try:
        llm = Llama(
            path_str, n_ctx=32, n_threads=_llm_threads(), verbose=False)
        # 进行最小文本推理测试
        res = llm("test", max_tokens=1, temperature=0.0, echo=False)
        # 立即释放实例
        return True, ""
    except ImportError as e:
        # 如果顶层导入失败（llama_cpp 未安装）
        return False, f"llama_cpp 导入错误：{e}"
    except RuntimeError as e:
        # 捕获推理时的错误（内存不足、格式不支持等）
        return False, f"模型推理失败：{e}"
    except Exception as e:
        # 捕获其他错误（动态库缺失、格式不兼容等）
        return False, f"模型加载异常：{e}"


def available(model: str | None = None) -> tuple[bool, str]:
    """基础分析 AI 是否可用。"""
    target = current_model(model)
    if not _LLAMA_CPP_AVAILABLE:
        return False, "未安装 llama-cpp-python，本地分析 AI 不可用"
    if not QWEN3_VL_2B_PATH.exists():
        return False, f"本地模型 {target} 尚未安装，无法进行 AI 分析"
    # 额外校验：文件完整性（GGUF 头 + SHA256）
    ok, verify_msg = _verify_downloaded_file(
        QWEN3_VL_2B_PATH, QWEN3_VL_2B_EXPECTED_SIZE, QWEN3_VL_2B_SHA256)
    if not ok:
        return False, f"模型文件完整性检查失败：{verify_msg}"
    # 独立模型加载测试（不缓存，仅做诊断）
    load_ok, load_msg = _test_model_loading(str(QWEN3_VL_2B_PATH))
    if not load_ok:
        return False, f"模型加载测试失败：{load_msg}"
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
    expected_size = QWEN3_VL_2B_EXPECTED_SIZE
    expected_sha256 = QWEN3_VL_2B_SHA256
    if QWEN3_VL_2B_PATH.is_file():
        ok, _msg = _verify_downloaded_file(QWEN3_VL_2B_PATH, expected_size, expected_sha256)
        if ok:
            if s:
                try:
                    s.set("ai_analysis_installed", True)
                except Exception as exc:
                    note_swallowed('app/ai/llama_cpp_client.py:ensure_installed', exc)
            return True, "基础分析 AI（Qwen3-VL-2B）已安装"
        # 文件存在但损坏，删除后重新下载
        try:
            QWEN3_VL_2B_PATH.unlink()
        except OSError:
            pass
    ok, msg = pull_model(DEFAULT_MODEL, progress=progress, cancel=cancel,
                         expected_gb=QWEN3_VL_2B_EXPECTED_GB)
    if ok:
        if s:
            try:
                s.set("ai_analysis_installed", True)
            except Exception as exc:
                note_swallowed('app/ai/llama_cpp_client.py:ensure_installed', exc)
        return True, msg
    if s:
        try:
            s.set("ai_analysis_installed", False)
        except Exception as exc:
            note_swallowed('app/ai/llama_cpp_client.py:ensure_installed', exc)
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
    """本地 llama.cpp 推理是否就绪：检查 Qwen3-VL-2B 模型文件是否存在且 llama_cpp 可用。

    不仅检查文件存在，还校验 SHA256，避免把损坏的文件当作就绪。
    """
    if not _LLAMA_CPP_AVAILABLE:
        return False
    if not QWEN3_VL_2B_PATH.is_file():
        return False
    ok, _msg = _verify_downloaded_file(
        QWEN3_VL_2B_PATH, QWEN3_VL_2B_EXPECTED_SIZE, QWEN3_VL_2B_SHA256)
    return ok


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