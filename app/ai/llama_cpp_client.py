"""统一 AI 调用层：基于 llama.cpp 的本地推理（v6.3.2.1）。

v6.3.2.1 起统一采用官方 llama.cpp Windows CPU 版 ``llama-server.exe`` 作为
推理后端（不依赖 NVIDIA / CUDA，不需要编译 llama-cpp-python）：

- 运行时：``Models/llama/runtime/b13597/llama-server.exe``（官方 CPU x64 包，
  下载后按固定 SHA256 校验）；
- 主模型：``Qwen3VL-2B-Instruct-Q4_K_M.gguf``（约 1.06 GB，SHA256 校验）；
- 视觉投影：``mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf``（约 424 MB，SHA256 校验）；
- 本地服务只监听 ``127.0.0.1``，使用 OpenAI 兼容 ``/v1/chat/completions``
  做文字推理，图片以 ``image_url`` 的 base64 data URL 传入，不上传第三方；
- 对外接口保持与旧 ``ollama_client`` 兼容（chat / generate_json /
  chat_with_tools / available / ensure_installed / is_local_service_ready /
  ensure_local_service / pull_model / list_models / provider 等）。

安全：
- 运行时下载必须通过平台/架构检查与 SHA256 校验；
- 本地请求显式禁用系统代理（ProxyHandler({})），只访问 127.0.0.1；
- 推理服务进程在程序退出时回收，不留下孤立后台进程。
"""
from __future__ import annotations

import atexit
import base64
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from pathlib import Path

from ..core import hardware, net_ssl, secret_store
from ..core.error_log import note_swallowed
from ..core.paths import LOGS_DIR, MODELS_DIR
from ..core.settings import settings

# 兼容旧属性：v6.3.2.1 不再依赖 llama-cpp-python；导入成功与否不影响真实检测结果。
try:  # pragma: no cover - 依赖环境可选
    from llama_cpp import Llama  # type: ignore
    _LLAMA_CPP_AVAILABLE = True
except Exception:  # llama_cpp 未安装 / 导入失败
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

# 本地模型存放目录
LLAMA_MODELS_DIR = MODELS_DIR / "llama"

# ---- 主模型：Qwen3-VL-2B-Instruct Q4_K_M（HuggingFace 官方仓库）----
QWEN3_VL_2B_FILENAME = "Qwen3VL-2B-Instruct-Q4_K_M.gguf"
QWEN3_VL_2B_PATH = LLAMA_MODELS_DIR / QWEN3_VL_2B_FILENAME
QWEN3_VL_2B_URL = (
    "https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/"
    "resolve/main/Qwen3VL-2B-Instruct-Q4_K_M.gguf"
)
QWEN3_VL_2B_SHA256 = "089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae"
# 官方文件大小（HuggingFace LFS 元数据）：1,107,409,952 字节（约 1.03 GB）
QWEN3_VL_2B_EXPECTED_SIZE = 1_107_409_952
QWEN3_VL_2B_EXPECTED_GB = 1.03

# ---- 视觉投影模型（mmproj）：必须与主模型匹配，否则无法做图片视觉推理 ----
QWEN3_VL_2B_MMPROJ_FILENAME = "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf"
QWEN3_VL_2B_MMPROJ_PATH = LLAMA_MODELS_DIR / QWEN3_VL_2B_MMPROJ_FILENAME
QWEN3_VL_2B_MMPROJ_URL = (
    "https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/"
    "resolve/main/mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf"
)
QWEN3_VL_2B_MMPROJ_SHA256 = "f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82"
# 官方文件大小（HuggingFace LFS 元数据）：445,053,216 字节（约 424 MB）
QWEN3_VL_2B_MMPROJ_EXPECTED_SIZE = 445_053_216

# ---- llama.cpp 官方 Windows CPU x64 运行时（固定经过验证的版本 b13597）----
LLAMA_RUNTIME_VERSION = "b13597"
LLAMA_RUNTIME_URL = (
    "https://github.com/ggml-org/llama.cpp/releases/download/b13597/"
    "llama-b13597-bin-win-cpu-x64.zip"
)
LLAMA_RUNTIME_SHA256 = "3a8c3b12644b3a8ad30b72eab46c876f9cb96cfffc7fdec5f1503ba9573794f2"
LLAMA_RUNTIME_EXPECTED_SIZE = 27_749_835
LLAMA_RUNTIME_ROOT = LLAMA_MODELS_DIR / "runtime"
LLAMA_RUNTIME_DIR = LLAMA_RUNTIME_ROOT / LLAMA_RUNTIME_VERSION
LLAMA_SERVER_EXE = "llama-server.exe"
LLAMA_SERVER_PATH = LLAMA_RUNTIME_DIR / LLAMA_SERVER_EXE
_RUNTIME_REQUIRED_DLLS = (
    "ggml.dll", "ggml-cpu-cannonlake.dll", "ggml-cpu-cascadelake.dll",
    "ggml-cpu-cooperlake.dll", "ggml-cpu-haswell.dll", "ggml-cpu-ivybridge.dll",
    "ggml-cpu-piledriver.dll", "ggml-cpu-sandybridge.dll",
    "ggml-cpu-sapphirerapids.dll", "ggml-cpu-skylakex.dll", "ggml-rpc.dll",
)
LLAMA_RUNTIME_MIN_PYTHON = (3, 10)


def runtime_required_dlls() -> tuple[str, ...]:
    """Required DLL list shared by runtime validation and packaging tests."""
    return _RUNTIME_REQUIRED_DLLS

# 下载重试配置
_DOWNLOAD_MAX_RETRIES = 3
_DOWNLOAD_RETRY_DELAY = 2.0  # 秒
_DOWNLOAD_TIMEOUT = 60  # 单次读取超时（秒）

_LLM_LOCK = threading.RLock()
_SERVER_LOCK = threading.RLock()
_CACHE_LOCK = threading.RLock()

# llama-server 进程状态
_SERVER_PROC: subprocess.Popen | None = None
_SERVER_PORT: int = 0
_SERVER_LOG_HANDLE = None
_SERVER_LOG_PATH = LOGS_DIR / "llama-server.log"

# 推理检测缓存（按当前服务进程实例生效，服务重启会清零）
_PROBE_TEXT_OK = False
_PROBE_VISION_OK = False
_LAST_ERROR = ""
_LAST_TOOL_ERRORS: list[str] = []

# 文件完整性校验缓存：key = (路径, 大小, mtime_ns, 期望SHA)
_INTEGRITY_CACHE: dict[tuple[str, int, int, str], tuple[bool, str]] = {}


def _set_error(msg: str) -> None:
    global _LAST_ERROR
    _LAST_ERROR = str(msg or "")[:600]


def _clear_error() -> None:
    global _LAST_ERROR
    _LAST_ERROR = ""


def _reset_probe_cache() -> None:
    global _PROBE_TEXT_OK, _PROBE_VISION_OK
    _PROBE_TEXT_OK = False
    _PROBE_VISION_OK = False


# ---------------------------------------------------------------------------
# 文件校验与下载
# ---------------------------------------------------------------------------

def _check_gguf_header(path: Path) -> bool:
    """检查 GGUF 文件头魔数，防止把 HTML 错误页当模型。"""
    try:
        with Path(path).open("rb") as f:
            magic = f.read(4)
        return magic == GGUF_MAGIC
    except OSError:
        return False


def _compute_sha256(path: Path) -> str:
    """分块计算文件 SHA256，避免大文件整体读入内存。"""
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_file(path: Path, expected_size: int, expected_sha256: str, *,
                 label: str = "模型文件", magic: bytes | None = None,
                 min_size_ratio: float = 0.95) -> tuple[bool, str]:
    """通用下载校验：存在性 -> 体积 -> 文件头魔数 -> SHA256。"""
    p = Path(path)
    if not p.is_file():
        return False, f"{label}不存在，下载未完成"
    try:
        actual_size = p.stat().st_size
    except OSError as exc:
        return False, f"{label}无法读取：{exc}"
    if actual_size <= 0:
        return False, f"{label}为空（0 字节）"
    if expected_size and actual_size < expected_size * min_size_ratio:
        return False, (
            f"{label}体积不足（实际 {actual_size / 1048576:.1f} MB，"
            f"期望至少 {expected_size * min_size_ratio / 1048576:.1f} MB），"
            "下载可能不完整"
        )
    if magic is not None:
        try:
            with p.open("rb") as f:
                head = f.read(len(magic))
        except OSError as exc:
            return False, f"{label}无法读取：{exc}"
        if head != magic:
            if magic == GGUF_MAGIC:
                return False, (
                    f"{label}文件头不合法（不是 GGUF 格式），"
                    "可能下载到了错误页面"
                )
            return False, f"{label}文件头不合法，可能下载到了错误页面"
    if expected_sha256:
        try:
            actual_sha256 = _compute_sha256(p)
        except OSError as exc:
            return False, f"{label}读取失败：{exc}"
        if actual_sha256.lower() != str(expected_sha256).lower():
            return False, f"{label} SHA256 校验失败，文件可能损坏或被篡改"
    return True, ""


def _verify_downloaded_file(path: Path, expected_size: int,
                            expected_sha256: str) -> tuple[bool, str]:
    """GGUF 下载完整性校验（保留旧接口，供测试与历史调用）。"""
    return _verify_file(path, expected_size, expected_sha256,
                        label="模型文件", magic=GGUF_MAGIC, min_size_ratio=0.95)


def _verify_gguf(path: Path, expected_size: int, expected_sha256: str,
                 verify_hash: bool = True) -> tuple[bool, str]:
    """严格的模型文件完整性检查：大小精确匹配 + GGUF 头 + SHA256（带缓存）。"""
    p = Path(path)
    try:
        if not p.is_file():
            return False, f"文件不存在：{p}"
        st = p.stat()
    except OSError as exc:
        return False, f"文件无法访问：{exc}"
    if st.st_size <= 0:
        return False, "文件为空（0 字节）"
    if expected_size and st.st_size != expected_size:
        return False, (
            f"文件大小不符（实际 {st.st_size} 字节 / {st.st_size / 1048576:.1f} MB，"
            f"期望 {expected_size} 字节 / {expected_size / 1048576:.1f} MB）"
        )
    if not _check_gguf_header(p):
        return False, "文件头不合法（不是 GGUF 格式）"
    if not verify_hash:
        return True, ""
    key = (str(p), int(st.st_size), int(st.st_mtime_ns), str(expected_sha256).lower())
    with _CACHE_LOCK:
        cached = _INTEGRITY_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        actual = _compute_sha256(p)
    except OSError as exc:
        return False, f"读取文件失败：{exc}"
    if actual.lower() != str(expected_sha256).lower():
        res = (False, f"SHA256 校验失败（实际 {actual[:16]}…，"
                      f"期望 {str(expected_sha256)[:16]}…）")
    else:
        res = (True, "")
    with _CACHE_LOCK:
        _INTEGRITY_CACHE[key] = res
    return res


def _download_with_retry(req: urllib.request.Request, timeout: int,
                         max_retries: int = _DOWNLOAD_MAX_RETRIES,
                         retry_delay: float = _DOWNLOAD_RETRY_DELAY):
    """带重试的 URL 打开，对网络错误和超时做退避重试。返回 (response, error)。"""
    last_exc: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            resp = net_ssl.urlopen(req, timeout=timeout)
            return resp, ""
        except urllib.error.HTTPError as exc:
            return None, f"服务器返回错误（HTTP {exc.code}）：{exc.reason}"
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(retry_delay * attempt)
                continue
            return None, f"网络连接失败（已重试 {max_retries} 次）：{exc}"
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(retry_delay * attempt)
                continue
            return None, f"下载出错：{exc}"
    return None, f"下载失败：{last_exc}"



def _parse_content_range(header: str) -> tuple[int | None, int | None, int | None]:
    """解析 ``Content-Range: bytes start-end/total``；解析失败返回 (None, None, None)。"""
    if not header:
        return None, None, None
    m = re.search(r"bytes\s+(\d+)-(\d+)(?:/(\d+|\*))?", header)
    if not m:
        return None, None, None
    start = int(m.group(1))
    end = int(m.group(2))
    total = None if m.group(3) in (None, "*") else int(m.group(3))
    return start, end, total


def _quarantine_file(path: Path) -> None:
    """把损坏/不可用文件隔离为带时间戳的备份，而不是直接删除有效旧模型。

    隔离失败时才退化为删除，避免残留损坏文件被下次续传误用。
    """
    if not path.exists():
        return
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    quarantined = path.with_name(path.name + f".bad.{ts}")
    try:
        path.replace(quarantined)
    except OSError:
        try:
            path.unlink()
        except OSError:
            pass


def _download_file(url: str, dst: Path, expected_size: int, expected_sha256: str,
                   label: str, progress=None, cancel=None, *,
                   magic: bytes | None = None,
                   min_size_ratio: float = 0.95) -> tuple[bool, str]:
    """下载单个文件：支持断点续传、进度、取消、重试与完整性校验。"""
    dst = Path(dst)
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"无法创建目录 {dst.parent}：{exc}"
    part = dst.with_name(dst.name + ".part")

    def _verify(path: Path) -> tuple[bool, str]:
        # GGUF 模型走严格校验：大小精确匹配 + 文件头 + SHA256；其它类型按配置比例宽松校验。
        if magic == GGUF_MAGIC:
            return _verify_gguf(path, expected_size, expected_sha256,
                                verify_hash=bool(expected_sha256))
        return _verify_file(path, expected_size, expected_sha256, label=label,
                            magic=magic, min_size_ratio=min_size_ratio)

    # 已存在且校验通过：不重复下载
    if dst.is_file():
        ok, _msg = _verify(dst)
        if ok:
            if progress:
                try:
                    progress(f"{label} 已存在并校验通过", 100.0,
                             dst.stat().st_size / 1048576.0,
                             expected_size / 1048576.0)
                except Exception:
                    pass
            return True, f"{label} 已安装（文件完整）"
        try:
            dst.unlink()
        except OSError:
            pass

    def _open_request(range_start: int) -> urllib.request.Request:
        req = urllib.request.Request(
            url, headers={"User-Agent": "NightSpirit-Installer/1.0"})
        if range_start > 0:
            req.add_header("Range", f"bytes={range_start}-")
        return req

    def _refresh(resp_obj):
        st = int(getattr(resp_obj, "status", 200) or 200)
        hd = getattr(resp_obj, "headers", None) or {}
        cr, _, ct = _parse_content_range(hd.get("Content-Range", ""))
        return st, hd, cr, ct

    start = part.stat().st_size if part.exists() else 0
    resp, err = _download_with_retry(_open_request(start), _DOWNLOAD_TIMEOUT)
    if resp is None:
        return False, err
    status, headers, cr_start, cr_total = _refresh(resp)

    def _restart_from_zero():
        nonlocal resp, status, headers, cr_start, cr_total, start
        _quarantine_file(part)
        start = 0
        r, e = _download_with_retry(_open_request(0), _DOWNLOAD_TIMEOUT)
        if r is None:
            return e
        resp = r
        status, headers, cr_start, cr_total = _refresh(resp)
        return ""

    # 416：本地 part 已超出远端长度，隔离后从头下载。
    if status == 416:
        err = _restart_from_zero()
        if err:
            return False, err

    # 200：服务器忽略 Range 返回完整文件，丢弃旧 part 从头写。
    if status == 200 and start > 0:
        err = _restart_from_zero()
        if err:
            return False, err

    # 206：Content-Range 起始必须与本地 part 大小一致；不一致即丢弃重下，禁止错误追加。
    resuming = False
    if status == 206:
        if cr_start is None or cr_start != start:
            err = _restart_from_zero()
            if err:
                return False, err
        else:
            resuming = True

    if status not in (200, 206):
        return False, f"服务器返回不支持的状态码 HTTP {status}"

    total = expected_size
    try:
        length = int(headers.get("Content-Length") or 0)
        if length:
            total = (cr_total or (start + length)) if (resuming and status == 206) else length
    except Exception:
        pass

    done = start
    last_emit = 0.0
    mode = "ab" if resuming else "wb"
    try:
        with part.open(mode) as f:
            while True:
                if cancel and cancel():
                    return False, f"已取消下载（已下载部分保留，可续传）：{label}"
                chunk = resp.read(1024 * 512)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                now = time.time()
                if progress and (now - last_emit > 0.25 or done >= total):
                    pct = min(100.0, done * 100.0 / max(1, total))
                    try:
                        progress(f"正在下载 {label}", pct,
                                 done / 1048576.0, total / 1048576.0)
                    except Exception:
                        pass
                    last_emit = now
    except Exception as exc:
        return False, f"下载中断：{exc}；已下载部分保留，可续传"
    finally:
        close = getattr(resp, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    ok, verify_msg = _verify(part)
    if not ok:
        _quarantine_file(part)
        return False, verify_msg
    try:
        part.replace(dst)
    except OSError as exc:
        return False, f"无法将文件移动到正式目录：{exc}"
    ok, verify_msg = _verify(dst)
    if not ok:
        _quarantine_file(dst)
        return False, verify_msg
    if progress:
        try:
            progress(f"{label} 下载并校验完成", 100.0,
                     dst.stat().st_size / 1048576.0,
                     expected_size / 1048576.0)
        except Exception:
            pass
    return True, ""



def _scaled_progress(cb, lo: float, hi: float):
    """把子阶段 0–100% 进度映射到总进度 [lo, hi] 区间。"""
    if cb is None:
        return None

    def fn(text: str, pct: float, done: float, total: float) -> None:
        try:
            p = float(pct)
        except Exception:
            p = 0.0
        mapped = lo + (hi - lo) * max(0.0, min(100.0, p)) / 100.0
        cb(text, mapped, done, total)

    return fn


def _emit(progress, text: str, pct: float = 0.0,
          done: float = 0.0, total: float = 0.0) -> None:
    if not progress:
        return
    try:
        progress(str(text), float(pct), float(done), float(total))
    except Exception as exc:
        note_swallowed("app/ai/llama_cpp_client.py:_emit", exc)


def _mmproj_path() -> Path:
    """当前视觉投影模型路径；跟随主模型所在目录（便于测试/自定义目录）。"""
    parent = QWEN3_VL_2B_PATH.parent
    if QWEN3_VL_2B_MMPROJ_PATH.parent == LLAMA_MODELS_DIR:
        return parent / QWEN3_VL_2B_MMPROJ_FILENAME
    return QWEN3_VL_2B_MMPROJ_PATH


def pull_model(model: str, base: str | None = None,
               progress=None, cancel=None, expected_gb: float = 0.0) -> tuple[bool, str]:
    """下载 Qwen3-VL-2B 主模型文件（支持续传、校验；不负责 mmproj）。"""
    name = str(model or DEFAULT_MODEL).strip()
    if not name:
        return False, "没有选择要安装的模型"
    try:
        LLAMA_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"无法创建模型目录 {LLAMA_MODELS_DIR}：{exc}"
    ok, msg = _download_file(
        QWEN3_VL_2B_URL, QWEN3_VL_2B_PATH,
        QWEN3_VL_2B_EXPECTED_SIZE, QWEN3_VL_2B_SHA256,
        "Qwen3-VL-2B 主模型", progress=progress, cancel=cancel,
        magic=GGUF_MAGIC, min_size_ratio=0.95)
    if ok:
        return True, f"{name} 已安装并校验通过（主模型）"
    return False, msg


def pull_mmproj(progress=None, cancel=None) -> tuple[bool, str]:
    """下载 Qwen3-VL-2B 视觉投影模型（mmproj），与主模型分别下载、分别校验。"""
    path = _mmproj_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"无法创建模型目录 {path.parent}：{exc}"
    ok, msg = _download_file(
        QWEN3_VL_2B_MMPROJ_URL, path,
        QWEN3_VL_2B_MMPROJ_EXPECTED_SIZE, QWEN3_VL_2B_MMPROJ_SHA256,
        "Qwen3-VL-2B 视觉投影（mmproj）", progress=progress, cancel=cancel,
        magic=GGUF_MAGIC, min_size_ratio=0.95)
    if ok:
        return True, "Qwen3-VL-2B 视觉投影（mmproj）已安装并校验通过"
    return False, msg


# ---------------------------------------------------------------------------
# llama.cpp CPU 运行时（官方 llama-server.exe）
# ---------------------------------------------------------------------------

def runtime_platform_problem() -> str:
    """检查当前系统/CPU 架构是否支持官方 Windows CPU 运行时。"""
    if sys.platform != "win32":
        return "当前系统不是 Windows；llama.cpp CPU 运行时只提供 Windows x64 版本"
    machine = (platform.machine() or "").lower()
    if machine not in ("amd64", "x86_64"):
        return f"当前 CPU 架构（{machine or '未知'}）不受支持；需要 Windows x64"
    if sys.version_info < LLAMA_RUNTIME_MIN_PYTHON:
        need = ".".join(str(x) for x in LLAMA_RUNTIME_MIN_PYTHON)
        return f"Python 版本过低（当前 {platform.python_version()}），需要 {need} 或更高"
    return ""


def runtime_validate() -> tuple[bool, str]:
    """检测 llama.cpp CPU 运行时是否存在且完整。

    校验项目：
    1. llama-server.exe 存在
    2. llama-server.exe 非空
    3. 必要 DLL 存在（ggml.dll, ggml-cpu-*.dll 等）
    4. EXE 可以启动并返回版本信息
    5. 版本信息与配置版本一致
    """
    server = Path(LLAMA_SERVER_PATH)
    if not server.is_file():
        return False, "未安装 llama.cpp CPU 运行时（缺少 llama-server.exe）"
    try:
        size = server.stat().st_size
    except OSError as exc:
        return False, f"无法读取 llama-server.exe：{exc}"
    if size <= 0:
        return False, "llama-server.exe 文件为空（0 字节）"
    # 检查必要 DLL
    dll_dir = server.parent
    missing: list[str] = []
    for dll_name in runtime_required_dlls():
        dll_path = dll_dir / dll_name
        if not dll_path.is_file():
            missing.append(dll_name)
    if missing:
        return False, f"运行时 DLL 缺失：{', '.join(missing)}"
    # 尝试启动 EXE 获取版本信息
    try:
        proc = subprocess.Popen(
            [str(server), "--version"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            **_hidden_process_kwargs())
        try:
            stdout, stderr = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            return False, "llama-server.exe 启动超时，可能缺少运行时依赖（如 Microsoft Visual C++ Redistributable）"
        if proc.returncode != 0:
            return False, f"llama-server.exe 启动失败（退出码 {proc.returncode}）：{stderr.decode('utf-8', 'ignore')[:200]}"
        # 尝试从输出中提取版本
        version_line = stdout.decode("utf-8", "ignore").strip().split("\\n")[0]
        # b13597 版本通常输出类似 "llama.cpp b13597" 的信息
        if LLAMA_RUNTIME_VERSION.lower() in version_line.lower():
            return True, ""
        else:
            # 版本不匹配，但可执行；返回警告而非失败，让用户知晓
            return True, f"EXE 可执行但版本不匹配：期望 {LLAMA_RUNTIME_VERSION}，实际 {version_line[:60]}"
    except Exception as exc:
        return False, f"检查运行时时出错：{exc}"


def runtime_installed() -> bool:
    return bool(runtime_validate()[0])


def runtime_version() -> str:
    return LLAMA_RUNTIME_VERSION if runtime_installed() else ""


def _server_log_tail(max_lines: int = 6) -> str:
    """读取 llama-server 日志末尾若干行，用于安装/启动失败原因提示。"""
    try:
        if not _SERVER_LOG_PATH.is_file():
            return ""
        data = _SERVER_LOG_PATH.read_bytes()[-4096:]
        text = data.decode("utf-8", "ignore")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        tail = " / ".join(lines[-max_lines:])
        try:
            from ..core.secret_store import redact_secrets
            tail = redact_secrets(tail)
        except Exception:
            pass
        return tail[:600]
    except Exception:
        return ""



def install_runtime(progress=None, cancel=None) -> tuple[bool, str]:
    """下载并安装官方 llama.cpp Windows CPU 运行时（固定版本 + SHA256 校验）。

    - 已安装且有效时不重复下载；
    - 目标系统/架构不满足时给出明确原因；
    - 压缩包校验失败、解压失败或缺少 llama-server.exe 都不视为安装成功。
    - 修复期间不删除唯一可用的旧版本；仅在新版本通过完整检查后再替换。
    """
    # 先检查现有运行时是否已有效：如果有效，直接返回而不重新下载
    ok, _msg = runtime_validate()
    if ok:
        _emit(progress, f"llama.cpp CPU 运行时 {LLAMA_RUNTIME_VERSION} 已安装", 100.0)
        return True, f"llama.cpp CPU 运行时 {LLAMA_RUNTIME_VERSION} 已安装"
    # 即使 validate 返回 False（可能是 DLL 缺失、版本不匹配等），
    # 也不应在未检查现有状态的情况下盲目删除；下面的流程会根据实际情况决定是否覆盖。
    problem = runtime_platform_problem()
    if problem:
        _set_error(problem)
        return False, problem
    try:
        LLAMA_RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        msg = f"无法创建运行时目录 {LLAMA_RUNTIME_ROOT}：{exc}"
        _set_error(msg)
        return False, msg
    zip_name = f"llama-{LLAMA_RUNTIME_VERSION}-bin-win-cpu-x64.zip"
    zip_dst = LLAMA_RUNTIME_ROOT / zip_name
    ok, msg = _download_file(
        LLAMA_RUNTIME_URL, zip_dst,
        LLAMA_RUNTIME_EXPECTED_SIZE, LLAMA_RUNTIME_SHA256,
        f"llama.cpp CPU 运行时 {LLAMA_RUNTIME_VERSION}",
        progress=_scaled_progress(progress, 5.0, 70.0), cancel=cancel,
        magic=b"PK\x03\x04", min_size_ratio=1.0)
    if not ok:
        msg = f"llama.cpp 运行时下载失败：{msg}"
        _set_error(msg)
        return False, msg
    _emit(progress, "正在解压 llama.cpp 运行时", 75.0)
    staging = LLAMA_RUNTIME_ROOT / (
        f".staging_{LLAMA_RUNTIME_VERSION}_{int(time.time() * 1000) % 100000}")
    try:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_dst) as zf:
            names = zf.namelist()
            bad = [n for n in names
                   if n.startswith(("/", "\\")) or ".." in Path(n).parts]
            if bad:
                msg = "运行时压缩包路径异常（包含越界路径），已拒绝解压"
                _set_error(msg)
                return False, msg
            zf.extractall(staging)
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        msg = f"llama.cpp 运行时解压失败：{exc}"
        _set_error(msg)
        return False, msg
    server_dir = staging
    if not (server_dir / LLAMA_SERVER_EXE).is_file():
        found = list(staging.rglob(LLAMA_SERVER_EXE))
        if found:
            server_dir = found[0].parent
        else:
            shutil.rmtree(staging, ignore_errors=True)
            msg = f"运行时压缩包中未找到 {LLAMA_SERVER_EXE}，安装失败"
            _set_error(msg)
            return False, msg
    missing_dlls = [name for name in runtime_required_dlls()
                    if not (server_dir / name).is_file()]
    if missing_dlls:
        shutil.rmtree(staging, ignore_errors=True)
        msg = "运行时压缩包缺少必要 DLL：" + ", ".join(missing_dlls)
        _set_error(msg)
        return False, msg
    # 若正式目录已存在且包含可用 llama-server.exe，则保留已有版本，不覆盖
    if LLAMA_RUNTIME_DIR.is_file() or LLAMA_RUNTIME_DIR.is_dir():
        # 检查现有目录是否包含有效 llama-server.exe
        existing_exe = LLAMA_RUNTIME_DIR if LLAMA_RUNTIME_DIR.is_file() else None
        if existing_exe and existing_exe.is_file():
            ok_existing, msg_existing = runtime_validate()
            if ok_existing:
                # 已有版本有效，跳过安装，直接返回
                _emit(progress, f"llama.cpp CPU 运行时 {LLAMA_RUNTIME_VERSION} 已安装（保留原有版本）", 100.0)
                try:
                    zip_dst.unlink(missing_ok=True)
                except OSError:
                    pass
                _clear_error()
                return True, f"llama.cpp CPU 运行时 {LLAMA_RUNTIME_VERSION} 已安装（保留原有版本）"
    # Preserve an unusable prior runtime as a sibling backup until the new one
    # passes post-install validation. Never delete the only previous copy first.
    backup_dir = LLAMA_RUNTIME_ROOT / (
        f".backup_{LLAMA_RUNTIME_VERSION}_{int(time.time() * 1000) % 100000}")
    moved_old = False
    try:
        if LLAMA_RUNTIME_DIR.exists():
            LLAMA_RUNTIME_DIR.replace(backup_dir)
            moved_old = True
        LLAMA_RUNTIME_DIR.parent.mkdir(parents=True, exist_ok=True)
        server_dir.replace(LLAMA_RUNTIME_DIR)
    except OSError as exc:
        if moved_old and backup_dir.exists() and not LLAMA_RUNTIME_DIR.exists():
            try:
                backup_dir.replace(LLAMA_RUNTIME_DIR)
            except OSError as restore_exc:
                msg = (f"新运行时安装失败：{exc}；旧运行时恢复失败：{restore_exc}，"
                       f"旧运行时保留在 {backup_dir}")
                _set_error(msg)
                return False, msg
        shutil.rmtree(staging, ignore_errors=True)
        msg = f"无法将运行时移动到正式目录 {LLAMA_RUNTIME_DIR}：{exc}"
        _set_error(msg)
        return False, msg
    ok, msg = runtime_validate()
    if not ok:
        msg = f"运行时安装后校验失败：{msg}"
        _set_error(msg)
        try:
            if LLAMA_RUNTIME_DIR.is_dir():
                shutil.rmtree(LLAMA_RUNTIME_DIR)
            else:
                LLAMA_RUNTIME_DIR.unlink(missing_ok=True)
            if moved_old and backup_dir.exists():
                backup_dir.replace(LLAMA_RUNTIME_DIR)
        except OSError as restore_exc:
            if moved_old:
                msg += f"；旧运行时恢复失败并保留在 {backup_dir}：{restore_exc}"
            else:
                msg += f"；无效新运行时清理失败：{restore_exc}"
            _set_error(msg)
        shutil.rmtree(staging, ignore_errors=True)
        return False, msg
    try:
        zip_dst.unlink(missing_ok=True)
    except OSError as exc:
        note_swallowed('app/ai/llama_cpp_client.py:install_runtime.archive_cleanup', exc)
    shutil.rmtree(staging, ignore_errors=True)
    _emit(progress, f"llama.cpp CPU 运行时 {LLAMA_RUNTIME_VERSION} 安装完成", 100.0)
    _clear_error()
    return True, f"llama.cpp CPU 运行时 {LLAMA_RUNTIME_VERSION} 安装完成"



# ---------------------------------------------------------------------------
# 本地推理服务（llama-server.exe，只监听 127.0.0.1）
# ---------------------------------------------------------------------------

LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _try_json(raw: bytes) -> dict | None:
    try:
        data = json.loads((raw or b"").decode("utf-8", "ignore") or "{}")
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _http_json(method: str, url: str, payload: dict | None = None,
               timeout: float = 5.0) -> tuple[int, dict | None, str]:
    """访问本机 127.0.0.1 接口（显式禁用系统代理）。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"User-Agent": "NightSpirit-Studio/1.0", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        resp = LOCAL_OPENER.open(req, timeout=max(0.5, float(timeout)))
        raw = resp.read()
        status = int(getattr(resp, "status", 200) or 200)
        try:
            resp.close()
        except Exception:
            pass
        return status, _try_json(raw), ""
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except Exception:
            raw = b""
        status = int(exc.code or 0)
        detail = (raw or b"").decode("utf-8", "ignore")[:400] or str(exc.reason or "")
        return status, _try_json(raw), f"HTTP {status}: {detail}"
    except Exception as exc:
        return 0, None, str(exc)


def _server_healthy(port: int, timeout: float = 1.5) -> tuple[bool, str]:
    status, data, err = _http_json(
        "GET", f"http://127.0.0.1:{int(port)}/health", timeout=timeout)
    if status != 200 or not isinstance(data, dict):
        return False, err or f"HTTP {status}"
    state = str(data.get("status") or "").lower()
    if state in ("ok", "ready"):
        return True, ""
    return False, state or "服务尚未就绪"


def _server_alive() -> bool:
    proc = _SERVER_PROC
    return bool(proc is not None and proc.poll() is None)


def _port_is_free(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", int(port)))
        return True
    except OSError:
        return False


def _choose_port() -> int:
    """优先 11434 起顺延；端口冲突时自动改用系统分配的空闲端口。"""
    env = os.environ.get("HCSP_LLAMA_PORT", "").strip()
    if env.isdigit() and _port_is_free(int(env)):
        return int(env)
    for cand in (11434, 11435, 11436):
        if _port_is_free(cand):
            return cand
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])
    except OSError:
        return 0


def _hidden_process_kwargs() -> dict:
    kw: dict = {"stdin": subprocess.DEVNULL, "cwd": str(LLAMA_RUNTIME_DIR)}
    if sys.platform == "win32":
        kw["creationflags"] = int(getattr(subprocess, "CREATE_NO_WINDOW", 0) or 0)
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = int(getattr(subprocess, "SW_HIDE", 0) or 0)
            kw["startupinfo"] = si
        except Exception:
            pass
    return kw


def _server_cmd(port: int) -> list[str]:
    return [
        str(LLAMA_SERVER_PATH),
        "-m", str(QWEN3_VL_2B_PATH),
        "--mmproj", str(_mmproj_path()),
        "--host", "127.0.0.1",
        "--port", str(int(port)),
        "-c", "4096",
        "-t", str(_llm_threads()),
        "--jinja",
    ]



def _llm_threads() -> int:
    try:
        cores = int(hardware.physical_cores() or 0)
    except Exception:
        cores = 0
    if cores <= 0:
        cores = int(os.cpu_count() or 4)
    return max(1, min(6, cores))


def _stop_locked() -> None:
    """停止并回收 llama-server 进程（调用方需持有 _SERVER_LOCK）。"""
    global _SERVER_PROC, _SERVER_PORT, _SERVER_LOG_HANDLE
    proc = _SERVER_PROC
    _SERVER_PROC = None
    _SERVER_PORT = 0
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    try:
                        proc.wait(timeout=3)
                    except Exception:
                        pass
        except Exception as exc:
            note_swallowed("app/ai/llama_cpp_client.py:_stop_locked", exc)
    handle = _SERVER_LOG_HANDLE
    _SERVER_LOG_HANDLE = None
    if handle is not None:
        try:
            handle.close()
        except Exception:
            pass
    _reset_probe_cache()


def stop_local_service() -> None:
    """停止本地推理服务并回收进程，确保不留下孤立的 llama-server。"""
    with _SERVER_LOCK:
        _stop_locked()


def server_running(check_http: bool = True) -> bool:
    """本地推理服务是否在运行（进程存在，且可选检查 /health）。"""
    with _SERVER_LOCK:
        if not _server_alive() or _SERVER_PORT <= 0:
            return False
        if not check_http:
            return True
        port = int(_SERVER_PORT)
    ok, _why = _server_healthy(port, timeout=1.5)
    return bool(ok)


def start_local_service(progress=None, wait_seconds: float = 120.0) -> tuple[bool, str]:
    """启动 llama-server（只监听 127.0.0.1），等待模型加载完成。"""
    global _SERVER_PROC, _SERVER_PORT, _SERVER_LOG_HANDLE
    with _SERVER_LOCK:
        if _server_alive() and _SERVER_PORT > 0:
            okh, _why = _server_healthy(int(_SERVER_PORT), timeout=1.5)
            if okh:
                _clear_error()
                return True, f"llama.cpp 本地推理服务已运行（127.0.0.1:{_SERVER_PORT}）"
            _stop_locked()
        elif _SERVER_PROC is not None:
            _stop_locked()
        ok, msg = runtime_validate()
        if not ok:
            _set_error(msg)
            return False, msg
        ok, msg = _model_file_problem()
        if not ok:
            msg = f"主模型不可用：{msg}"
            _set_error(msg)
            return False, msg
        ok, msg = _mmproj_problem()
        if not ok:
            msg = f"视觉投影模型不可用：{msg}"
            _set_error(msg)
            return False, msg
        port = _choose_port()
        if port <= 0:
            msg = "127.0.0.1 没有可用端口（端口冲突），无法启动本地推理服务"
            _set_error(msg)
            return False, msg
        try:
            _SERVER_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            log_handle = _SERVER_LOG_PATH.open("ab")
            log_handle.write(
                f"\n\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] "
                f"start llama-server on 127.0.0.1:{port}\n".encode("utf-8"))
            log_handle.flush()
        except OSError as exc:
            msg = f"无法写入推理服务日志 {_SERVER_LOG_PATH}：{exc}"
            _set_error(msg)
            return False, msg
        try:
            proc = subprocess.Popen(
                _server_cmd(port), stdout=log_handle, stderr=subprocess.STDOUT,
                **_hidden_process_kwargs())
        except Exception as exc:
            try:
                log_handle.close()
            except Exception:
                pass
            msg = f"无法启动 llama-server.exe：{exc}"
            _set_error(msg)
            return False, msg
        _SERVER_PROC = proc
        _SERVER_PORT = port
        _SERVER_LOG_HANDLE = log_handle
        _reset_probe_cache()
        _emit(progress, "正在启动本地推理服务", 0.0)
        deadline = time.time() + max(5.0, float(wait_seconds))
        while time.time() < deadline:
            if proc.poll() is not None:
                code = proc.returncode
                tail = _server_log_tail()
                _stop_locked()
                msg = f"llama-server 启动后立即退出（退出码 {code}）"
                if tail:
                    msg += f"：{tail}"
                _set_error(msg)
                return False, msg
            okh, _why = _server_healthy(port, timeout=2.0)
            if okh:
                _clear_error()
                return True, f"llama.cpp 本地推理服务已启动（127.0.0.1:{port}）"
            time.sleep(0.5)
        tail = _server_log_tail()
        _stop_locked()
        msg = f"llama-server 启动超时（{wait_seconds:.0f} 秒）"
        if tail:
            msg += f"：{tail}"
        _set_error(msg)
        return False, msg



def _model_file_problem(verify_hash: bool = True) -> tuple[bool, str]:
    if not QWEN3_VL_2B_PATH.is_file():
        return False, f"主模型 {QWEN3_VL_2B_PATH.name} 不存在"
    return _verify_gguf(QWEN3_VL_2B_PATH, QWEN3_VL_2B_EXPECTED_SIZE,
                        QWEN3_VL_2B_SHA256, verify_hash=verify_hash)


def _mmproj_problem(verify_hash: bool = True) -> tuple[bool, str]:
    path = _mmproj_path()
    if not path.is_file():
        return False, f"视觉投影模型 {path.name} 不存在"
    return _verify_gguf(path, QWEN3_VL_2B_MMPROJ_EXPECTED_SIZE,
                        QWEN3_VL_2B_MMPROJ_SHA256, verify_hash=verify_hash)


def _precheck_installed(target: str) -> tuple[bool, str]:
    ok, msg = runtime_validate()
    if not ok:
        return False, msg
    if not QWEN3_VL_2B_PATH.is_file():
        return False, f"本地模型 {target} 尚未安装，无法进行 AI 分析"
    ok, msg = _model_file_problem()
    if not ok:
        return False, f"主模型完整性检查失败：{msg}"
    ok, msg = _mmproj_problem()
    if not ok:
        return False, f"视觉投影模型校验失败：{msg}"
    return True, ""


def ensure_local_service(base: str | None = None,
                         wait_seconds: float = 120.0) -> tuple[bool, str]:
    """确保本地基础分析 AI 服务就绪（运行时/主模型/mmproj 齐全才启动）。"""
    if server_running():
        return True, "本地基础分析 AI（Qwen3-VL-2B）已就绪"
    ok, msg = runtime_validate()
    if not ok:
        return False, msg
    ok, msg = _model_file_problem()
    if not ok:
        return False, f"主模型不可用：{msg}"
    ok, msg = _mmproj_problem()
    if not ok:
        return False, f"视觉投影模型不可用：{msg}"
    return start_local_service(wait_seconds=wait_seconds)


def is_local_service_ready(base: str | None = None, timeout: float = 3.0) -> bool:
    """本地推理是否真正可用：运行时/主模型/mmproj 完整且服务运行中。"""
    ok, _msg = runtime_validate()
    if not ok:
        return False
    ok, _msg = _model_file_problem()
    if not ok:
        return False
    ok, _msg = _mmproj_problem()
    if not ok:
        return False
    return server_running()


def _tiny_png_bytes(width: int = 32, height: int = 32, color: tuple[int, int, int] = (208, 32, 32)) -> bytes:
    """生成一张纯色 PNG（用于视觉推理探针，不落盘、不联网）。
    
    支持自定义 RGB 三通道颜色，默认红色探针色。
    """
    # 检查 width、height 必须大于零
    if width <= 0 or height <= 0:
        raise ValueError(f"width 和 height 必须大于零，当前 width={width}, height={height}")
    # 检查 RGB 值范围为 0～255
    for i, v in enumerate(color):
        if not 0 <= v <= 255:
            raise ValueError(f"color 的第 {i} 个分量必须在 0-255 范围内，当前值={v}")
    
    # 每条 PNG 扫描线前增加 filter byte (0x00 = None)，
    # 否则生成的文件不符合 PNG 格式（每行必须以 filter type 开头）
    filter_byte = b'\x00'
    row_data = filter_byte + bytes([color[0], color[1], color[2]]) * width
    raw = row_data * height

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _strip_reasoning(text: str) -> str:
    """去掉 Qwen3 系列可能输出的 <think>…</think> 思考段。"""
    value = str(text or "")
    value = re.sub(r"<think>.*?</think>", "", value, flags=re.IGNORECASE | re.DOTALL)
    if "<think>" in value:
        value = value.split("<think>", 1)[0]
    return value.strip()



def _request_chat(messages: list[dict], *, max_tokens: int = 512,
                  temperature: float = 0.4, timeout: float = 120.0,
                  tools: list[dict] | None = None,
                  tool_choice: str | None = None) -> dict:
    """调用本机 llama-server 的 OpenAI 兼容聊天接口，返回 message 字典。"""
    if not _server_alive():
        ok, msg = start_local_service()
        if not ok:
            raise RuntimeError(msg)
    port = int(_SERVER_PORT)
    payload: dict = {
        "model": "qwen3-vl-2b",
        "messages": messages,
        "max_tokens": int(max_tokens),
        "temperature": float(temperature),
        "stream": False,
    }
    if tools:
        payload["tools"] = list(tools)
        payload["tool_choice"] = tool_choice or "auto"
    status, data, err = _http_json(
        "POST", f"http://127.0.0.1:{port}/v1/chat/completions",
        payload, timeout=max(1.0, float(timeout)))
    if status != 200 or not isinstance(data, dict):
        detail = ""
        if isinstance(data, dict):
            e = data.get("error")
            if isinstance(e, dict):
                detail = str(e.get("message") or e)
            elif e:
                detail = str(e)
        detail = (detail or err or f"HTTP {status}")[:400]
        _set_error(f"本地推理请求失败：{detail}")
        raise RuntimeError(f"本地推理请求失败：{detail}")
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("本地推理服务返回空结果")
    first = choices[0] if isinstance(choices[0], dict) else {}
    msg = first.get("message")
    if not isinstance(msg, dict):
        msg = {"content": str(first.get("text") or "")}
    return msg


def _probe_text(timeout: float = 60.0) -> tuple[bool, str]:
    """真实文字推理探针：发送最小对话请求并检查是否返回内容。"""
    global _PROBE_TEXT_OK
    try:
        msg = _request_chat(
            [{"role": "user", "content": "只回复 ok"}],
            max_tokens=2, temperature=0.0, timeout=timeout)
        text = _strip_reasoning(str(msg.get("content") or "")).strip()
        if not text:
            _PROBE_TEXT_OK = False
            return False, "文字推理返回空内容"
        _PROBE_TEXT_OK = True
        return True, ""
    except Exception as exc:
        _PROBE_TEXT_OK = False
        return False, f"文字推理失败：{exc}"


def _probe_vision(timeout: float = 120.0) -> tuple[bool, str]:
    """真实图片视觉推理探针：用两张不同颜色的测试图片验证视觉能力。

    发送一张纯红色图片和一张纯蓝色图片，模型必须分别识别为红色和蓝色。
    只有两张图片都通过，才视为探针成功。
    """
    global _PROBE_VISION_OK
    try:
        color_keywords_en = {"red", "blue", "green", "yellow", "black", "white", "gray"}
        color_keywords_cn = {"红色", "蓝色", "绿色", "黄色", "黑色", "白色", "灰色"}

        def _normalize(text: str) -> set[str]:
            t = str(text or "").lower()
            # 中英混合提取颜色关键词
            found = set()
            for kw in color_keywords_en | color_keywords_cn:
                if kw in t:
                    found.add(kw)
            return found

        # 第一张：纯红色图片
        png_red = _tiny_png_bytes(20, 20)
        data_url_red = "data:image/png;base64," + base64.b64encode(png_red).decode("ascii")
        messages_red = [{
            "role": "user",
            "content": [
                {"type": "text",
                 "text": "这张图片的主要颜色是？只回复颜色名称（如：红色、蓝色等）。"},
                {"type": "image_url", "image_url": {"url": data_url_red}},
            ],
        }]
        msg_red = _request_chat(messages_red, max_tokens=8, temperature=0.0,
                                timeout=timeout)
        # 安全检查：确保返回值是 dict
        if not isinstance(msg_red, dict):
            _PROBE_VISION_OK = False
            return False, f"视觉请求返回非字典结果：{type(msg_red).__name__}"
        red_result = _normalize(str(msg_red.get("content") or ""))

        # 第二张：纯蓝色图片
        png_blue = _tiny_png_bytes(20, 20, color=(30, 30, 200))  # 蓝色调
        data_url_blue = "data:image/png;base64," + base64.b64encode(png_blue).decode("ascii")
        messages_blue = [{
            "role": "user",
            "content": [
                {"type": "text",
                 "text": "这张图片的主要颜色是？只回复颜色名称（如：红色、蓝色等）。"},
                {"type": "image_url", "image_url": {"url": data_url_blue}},
            ],
        }]
        msg_blue = _request_chat(messages_blue, max_tokens=8, temperature=0.0,
                                 timeout=timeout)
        # 安全检查：确保返回值是 dict
        if not isinstance(msg_blue, dict):
            _PROBE_VISION_OK = False
            return False, f"视觉请求返回非字典结果：{type(msg_blue).__name__}"
        blue_result = _normalize(str(msg_blue.get("content") or ""))

        # 判定标准：
        # 1. 红色图片必须包含 "红色"，蓝色图片必须包含 "蓝色"
        # 2. 两张图片得到的结果不能完全相同（否则无法区分颜色）
        # 3. 任何一张返回空或无法识别，都判定失败
        red_ok = "红色" in red_result
        blue_ok = "蓝色" in blue_result
        different = red_result != blue_result

        if red_ok and blue_ok and different:
            _PROBE_VISION_OK = True
            return True, ""
        else:
            _PROBE_VISION_OK = False
            reasons = []
            if not red_ok:
                reasons.append(f"红色图片未识别为红色（结果: {red_result}）")
            if not blue_ok:
                reasons.append(f"蓝色图片未识别为蓝色（结果: {blue_result}）")
            if not different:
                reasons.append("两张图片识别结果相同，无法区分颜色")
            return False, "; ".join(reasons)
    except Exception as exc:
        _PROBE_VISION_OK = False
        return False, f"图片视觉推理失败：{exc}"



def get_status(*, verify_hash: bool = True, check_server: bool = True,
               probe_inference: bool = False) -> dict:
    """统一状态接口：只返回实际检测结果，不使用 settings 安装标记代替。

    ``probe_inference=True`` 时会执行真实文字/图片推理探针（同一服务实例内
    成功后缓存，避免重复加载与重复推理；服务重启后缓存自动清零）。
    """
    ok_rt, rt_msg = runtime_validate()
    model_exists = QWEN3_VL_2B_PATH.is_file()
    if model_exists:
        model_ok, model_msg = _model_file_problem(verify_hash=verify_hash)
    else:
        model_ok, model_msg = False, f"主模型 {QWEN3_VL_2B_PATH.name} 不存在"
    mmp = _mmproj_path()
    mm_exists = mmp.is_file()
    if mm_exists:
        mm_ok, mm_msg = _mmproj_problem(verify_hash=verify_hash)
    else:
        mm_ok, mm_msg = False, f"视觉投影模型 {mmp.name} 不存在"
    srv = server_running(check_http=True) if check_server else bool(_server_alive())
    probe_notes: list[str] = []
    if probe_inference:
        if not (ok_rt and model_ok and srv):
            probe_notes.append("未执行推理探针：运行时/主模型/本地服务未就绪")
        else:
            if not _PROBE_TEXT_OK:
                ok_t, msg_t = _probe_text()
                if not ok_t:
                    probe_notes.append(msg_t)
            if _PROBE_TEXT_OK and mm_ok and not _PROBE_VISION_OK:
                ok_v, msg_v = _probe_vision()
                if not ok_v:
                    probe_notes.append(msg_v)
    text_ready = bool(ok_rt and model_ok and srv and _PROBE_TEXT_OK)
    vision_ready = bool(text_ready and mm_ok and _PROBE_VISION_OK)
    errors: list[str] = []
    if not ok_rt:
        errors.append(rt_msg)
    if not model_ok:
        errors.append(f"主模型：{model_msg}")
    if not mm_ok:
        errors.append(f"视觉投影模型：{mm_msg}")
    if not srv and ok_rt and model_ok and mm_ok:
        errors.append("本地推理服务未启动")
    errors.extend(probe_notes)
    last_error = "；".join(x for x in errors if x) or _LAST_ERROR
    return {
        "runtime_installed": bool(ok_rt),
        "runtime_version": LLAMA_RUNTIME_VERSION if ok_rt else "",
        "runtime_path": str(LLAMA_RUNTIME_DIR),
        "runtime_error": "" if ok_rt else rt_msg,
        "model_file_exists": bool(model_exists),
        "model_integrity": bool(model_ok),
        "model_path": str(QWEN3_VL_2B_PATH),
        "model_error": "" if model_ok else model_msg,
        "mmproj_exists": bool(mm_exists),
        "mmproj_integrity": bool(mm_ok),
        "mmproj_path": str(mmp),
        "mmproj_error": "" if mm_ok else mm_msg,
        "server_running": bool(srv),
        "server_url": (f"http://127.0.0.1:{_SERVER_PORT}"
                       if srv and _SERVER_PORT else ""),
        "text_inference_ready": bool(text_ready),
        "vision_inference_ready": bool(vision_ready),
        "last_error": last_error,
        "probed": bool(probe_inference),
    }



def available(model: str | None = None) -> tuple[bool, str]:
    """基础分析 AI 是否可用：运行时/主模型/mmproj 完整且本地服务运行中。

    不再执行模型加载测试（避免重复加载模型、阻塞界面）；模型加载与推理
    验证由 ``ensure_installed`` / ``test_local`` /
    ``get_status(probe_inference=True)`` 在后台线程完成。
    """
    target = current_model(model)
    ok, msg = runtime_validate()
    if not ok:
        _set_error(msg)
        return False, msg
    if not QWEN3_VL_2B_PATH.is_file():
        return False, f"本地模型 {target} 尚未安装，无法进行 AI 分析"
    ok, msg = _model_file_problem()
    if not ok:
        return False, f"模型文件完整性检查失败：{msg}"
    ok, msg = _mmproj_problem()
    if not ok:
        return False, f"视觉投影模型检查失败：{msg}"
    if not server_running():
        return False, ("本地推理服务未启动；请在「模型中心」点击测试连接，"
                       "或等待首次启动自动安装完成")
    suffix = ("（文字与图片推理已验证）"
              if (_PROBE_TEXT_OK and _PROBE_VISION_OK) else "（推理待验证）")
    return True, f"llama.cpp 本地推理就绪，使用 {target}{suffix}"


def ensure_installed(progress=None, cancel=None) -> tuple[bool, str]:
    """完整安装/修复基础分析 AI：运行时 → 主模型 → mmproj → 服务 → 文字/视觉探针。"""
    s = _settings()

    def _fail(msg: str) -> tuple[bool, str]:
        _set_error(msg)
        if s:
            try:
                s.set("ai_analysis_installed", False)
            except Exception as exc:
                note_swallowed("app/ai/llama_cpp_client.py:ensure_installed", exc)
        return False, msg

    # 1) 运行时
    ok, msg = runtime_validate()
    if not ok:
        _emit(progress, "安装 llama.cpp CPU 运行时", 1.0)
        ok, msg = install_runtime(progress=_scaled_progress(progress, 1.0, 10.0),
                                  cancel=cancel)
        if not ok:
            return _fail(msg)
    else:
        _emit(progress, f"运行时 {LLAMA_RUNTIME_VERSION} 已安装", 10.0)

    # 2) 主模型
    if QWEN3_VL_2B_PATH.is_file():
        ok, msg = _model_file_problem()
    else:
        ok, msg = False, "主模型不存在"
    if not ok:
        _emit(progress, "下载 Qwen3-VL-2B 主模型", 12.0)
        ok, msg = pull_model(DEFAULT_MODEL,
                             progress=_scaled_progress(progress, 10.0, 62.0),
                             cancel=cancel)
        if not ok:
            return _fail(f"主模型安装失败：{msg}")
    else:
        _emit(progress, "主模型已安装并校验通过", 62.0)

    # 3) 视觉投影（mmproj）
    if _mmproj_path().is_file():
        ok, msg = _mmproj_problem()
    else:
        ok, msg = False, "视觉投影模型不存在"
    if not ok:
        _emit(progress, "下载 Qwen3-VL-2B 视觉投影（mmproj）", 64.0)
        ok, msg = pull_mmproj(progress=_scaled_progress(progress, 62.0, 88.0),
                              cancel=cancel)
        if not ok:
            return _fail(f"视觉投影模型安装失败：{msg}")
    else:
        _emit(progress, "视觉投影模型已安装并校验通过", 88.0)

    # 4) 本地推理服务
    _emit(progress, "启动本地推理服务", 90.0)
    ok, msg = start_local_service(progress=_scaled_progress(progress, 90.0, 94.0))
    if not ok:
        return _fail(f"本地推理服务启动失败：{msg}")

    # 5) 文字推理探针
    _emit(progress, "检测文字推理", 95.0)
    ok, msg = _probe_text()
    if not ok:
        return _fail(f"文字推理检测失败：{msg}")

    # 6) 图片视觉推理探针
    _emit(progress, "检测图片视觉推理", 98.0)
    ok, msg = _probe_vision()
    if not ok:
        return _fail(f"图片视觉推理检测失败：{msg}")

    if s:
        try:
            s.set("ai_analysis_installed", True)
        except Exception as exc:
            note_swallowed("app/ai/llama_cpp_client.py:ensure_installed", exc)
    _clear_error()
    _emit(progress, "基础分析 AI 安装并验证完成", 100.0)
    return True, "基础分析 AI（运行时 + 主模型 + 视觉投影）已安装，文字与图片推理验证通过"



# ---------------------------------------------------------------------------
# 文字 / 图片推理
# ---------------------------------------------------------------------------

def chat(prompt: str, system: str = "", model: str | None = None,
         timeout: float = 120.0) -> str:
    """基于 llama-server 的本地文字对话。"""
    target = current_model(model)
    ok, msg = _precheck_installed(target)
    if not ok:
        _set_error(msg)
        raise RuntimeError(msg)
    ok, msg = ensure_local_service()
    if not ok:
        raise RuntimeError(msg)
    messages: list[dict] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": str(prompt or "")})
    try:
        msg_obj = _request_chat(messages, max_tokens=512, temperature=0.4,
                                timeout=float(timeout))
    except Exception as exc:
        raise RuntimeError(f"llama.cpp 对话失败：{exc}") from exc
    text = _strip_reasoning(str(msg_obj.get("content") or ""))
    _clear_error()
    return text


def generate_json(prompt: str, system: str = "", model: str | None = None,
                  timeout: float = 180.0, temperature: float = 0.15,
                  num_predict: int | None = None,
                  keep_alive: str | None = None) -> dict:
    """让模型只输出 JSON，并容错解析（去掉 ``` 包裹、截取首尾大括号）。"""
    target = current_model(model)
    ok, msg = _precheck_installed(target)
    if not ok:
        _set_error(msg)
        raise RuntimeError(msg)
    ok, msg = ensure_local_service()
    if not ok:
        raise RuntimeError(msg)
    messages: list[dict] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": str(prompt or "")})
    try:
        msg_obj = _request_chat(messages, max_tokens=int(num_predict or 600),
                                temperature=float(temperature),
                                timeout=float(timeout))
        text = _strip_reasoning(str(msg_obj.get("content") or ""))
    except Exception as exc:
        _set_error(str(exc))
        raise RuntimeError(f"llama.cpp 推理失败：{exc}") from exc
    if not text:
        raise RuntimeError("模型没有返回内容")
    text = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.MULTILINE)
    text = re.sub(r"\s*```$", "", text.strip(), flags=re.MULTILINE).strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            _clear_error()
            return data
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(text[start:end + 1])
            if isinstance(data, dict):
                _clear_error()
                return data
        except json.JSONDecodeError:
            pass
    raise RuntimeError("模型返回内容不是合法 JSON")



_IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".bmp": "image/bmp", ".webp": "image/webp"}
_IMAGE_MAGIC = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff",
                ".jpeg": b"\xff\xd8\xff", ".bmp": b"BM"}


def _validate_image_file(path: str | Path) -> tuple[bool, str, int, int]:
    """校验视觉输入图片：格式（PNG/JPG/JPEG/BMP/WEBP）、存在、非空、魔数。"""
    p = Path(str(path or ""))
    suffix = p.suffix.lower()
    if suffix not in _IMAGE_MIME:
        return False, (
            f"不支持的图片格式（{suffix or '无扩展名'}）；"
            "仅支持 PNG / JPG / JPEG / BMP / WEBP"), 0, 0
    try:
        if not p.is_file():
            return False, f"图片文件不存在：{p}", 0, 0
        size = p.stat().st_size
    except OSError as exc:
        return False, f"图片无法读取：{exc}", 0, 0
    if size <= 0:
        return False, f"图片文件为空（0 字节）：{p}", 0, 0
    try:
        with p.open("rb") as f:
            head = f.read(16)
    except OSError as exc:
        return False, f"图片无法读取：{exc}", 0, 0
    expect = _IMAGE_MAGIC.get(suffix)
    if expect is not None and not head.startswith(expect):
        return False, f"图片格式错误：文件内容与扩展名 {suffix} 不符", 0, 0
    if suffix == ".webp" and not (head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
        return False, "图片格式错误：文件内容不是 WEBP", 0, 0
    width = height = 0
    try:
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(p.read_bytes(), dtype=np.uint8),
                           cv2.IMREAD_COLOR)
        if img is None or getattr(img, "size", 0) == 0:
            return False, f"图片无法解码（文件损坏）：{p}", 0, 0
        height, width = int(img.shape[0]), int(img.shape[1])
    except ImportError:
        pass
    except Exception as exc:
        return False, f"图片无法解码：{exc}", 0, 0
    return True, "", width, height


def _encode_image_data_url(path: str | Path) -> str:
    p = Path(path)
    suffix = p.suffix.lower()
    mime = _IMAGE_MIME.get(suffix, "image/jpeg")
    raw = p.read_bytes()
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def analyze_image(image_path: str, prompt: str, system: str = "",
                  model: str | None = None, timeout: float = 180.0,
                  temperature: float = 0.2) -> str:
    """用本地 Qwen3-VL-2B（主模型 + mmproj）做真实图片视觉推理。

    图片以 base64 data URL 发送到本机 127.0.0.1 的 llama-server，
    不上传第三方服务；返回模型对图片的实际分析文本。
    """
    target = current_model(model)
    ok, msg = _precheck_installed(target)
    if not ok:
        _set_error(msg)
        raise RuntimeError(msg)
    ok, msg = ensure_local_service()
    if not ok:
        raise RuntimeError(msg)
    ok, msg, _w, _h = _validate_image_file(image_path)
    if not ok:
        raise RuntimeError(msg)
    messages: list[dict] = []
    if system:
        messages.append({"role": "system", "content": system})
    content = [
        {"type": "text", "text": str(prompt or "请描述这张图片的内容。")},
        {"type": "image_url",
         "image_url": {"url": _encode_image_data_url(image_path)}},
    ]
    messages.append({"role": "user", "content": content})
    try:
        msg_obj = _request_chat(messages, max_tokens=512,
                                temperature=float(temperature),
                                timeout=float(timeout))
    except Exception as exc:
        raise RuntimeError(f"llama.cpp 图片推理失败：{exc}") from exc
    text = _strip_reasoning(str(msg_obj.get("content") or ""))
    if not text.strip():
        raise RuntimeError("视觉推理没有返回内容")
    _clear_error()
    return text


def chat_with_image(image_path: str, prompt: str, system: str = "",
                    model: str | None = None, timeout: float = 180.0) -> str:
    """``analyze_image`` 的别名（兼容旧命名习惯）。"""
    return analyze_image(image_path, prompt, system=system, model=model,
                         timeout=timeout)


def warmup(model: str | None = None) -> float:
    """预热本地推理服务，返回耗时秒数。"""
    target = current_model(model)
    t0 = time.time()
    try:
        ensure_local_service()
        chat("只回复 ok", "只回复 ok", target, timeout=60)
    except Exception as exc:
        note_swallowed("app/ai/llama_cpp_client.py:warmup", exc)
    return round(time.time() - t0, 1)



# ---------------------------------------------------------------------------
# 工具调用（原生 tools 优先，失败/不支持时走结构化 JSON 规划兼容模式）
# ---------------------------------------------------------------------------

def _normalize_tool_calls(raw) -> list[dict]:
    """把本地/云端两种 tool_calls 结构统一成 {id, name, arguments(dict)}。"""
    out: list[dict] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else {}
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


def _tool_specs(tools: list[dict]) -> dict[str, dict]:
    """解析 tools 定义为 {name: {description, properties, required}}。"""
    out: dict[str, dict] = {}
    for item in tools or []:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else item
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        params = fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {}
        props = params.get("properties") if isinstance(params.get("properties"), dict) else {}
        out[name] = {
            "description": str(fn.get("description") or ""),
            "properties": props,
            "required": [str(x) for x in (params.get("required") or [])],
        }
    return out



def _clamp_number(spec: dict, num):
    try:
        if spec.get("minimum") is not None and num < float(spec["minimum"]):
            num = int(spec["minimum"]) if isinstance(num, int) else float(spec["minimum"])
        if spec.get("maximum") is not None and num > float(spec["maximum"]):
            num = int(spec["maximum"]) if isinstance(num, int) else float(spec["maximum"])
    except (TypeError, ValueError):
        pass
    return True, num, ""


def _coerce_arg(spec: dict, value) -> tuple[bool, object, str]:
    """按工具参数的 JSON Schema 校验并收敛单个参数值。"""
    typ = str((spec or {}).get("type") or "").lower()
    if not typ:
        return True, value, ""
    if typ == "integer":
        if isinstance(value, bool):
            return False, None, "需要整数"
        if isinstance(value, int):
            num = value
        elif isinstance(value, float):
            if abs(value - int(value)) > 1e-6:
                return False, None, "需要整数"
            num = int(value)
        elif isinstance(value, str) and re.fullmatch(r"[-+]?\d+", value.strip()):
            num = int(value.strip())
        else:
            return False, None, "需要整数"
        return _clamp_number(spec, num)
    if typ == "number":
        if isinstance(value, bool):
            return False, None, "需要数字"
        try:
            num = float(value)
        except (TypeError, ValueError):
            return False, None, "需要数字"
        return _clamp_number(spec, num)
    if typ == "boolean":
        if isinstance(value, bool):
            return True, value, ""
        if isinstance(value, (int, float)) and value in (0, 1):
            return True, bool(value), ""
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return True, value.strip().lower() == "true", ""
        return False, None, "需要布尔值"
    if typ == "string":
        text = value if isinstance(value, str) else ("" if value is None else str(value))
        choices = spec.get("enum")
        if isinstance(choices, (list, tuple)) and choices:
            if text.strip().lower() not in [str(x).lower() for x in choices]:
                return False, None, f"必须是 {list(choices)} 之一"
            return True, text.strip().lower(), ""
        return True, text, ""
    if typ == "array":
        if isinstance(value, (list, tuple)):
            return True, list(value), ""
        return False, None, "需要数组"
    if typ == "object":
        if isinstance(value, dict):
            return True, value, ""
        return False, None, "需要对象"
    return True, value, ""


def _validate_tool_calls(calls: list[dict], specs: dict[str, dict]) -> tuple[list[dict], list[str]]:
    """校验工具名与参数格式；未知工具/非法参数被丢弃并记录原因。

    返回值：(validated_calls, errors)
    - 未知参数和类型错误参数逐项忽略并记录，不把其余合法参数一并丢弃；
    - 未知工具或缺少必填参数的调用整体丢弃。
    """
    global _LAST_TOOL_ERRORS
    validated: list[dict] = []
    errors: list[str] = []
    for call in calls:
        call_ok = True
        name = str(call.get("name") or "").strip()
        if name not in specs:
            errors.append(f"未知工具：{name or '空'}")
            continue
        args = call.get("arguments")
        if args is None:
            args = {}
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                errors.append(f"{name} 参数不是合法 JSON")
                continue
        if not isinstance(args, dict):
            errors.append(f"{name} 参数不是对象")
            continue
        props = specs[name].get("properties") or {}
        clean: dict = {}
        for key, value in args.items():
            if key not in props:
                errors.append(f"{name}.{key} 是未知参数，已忽略")
                continue
            ok, val, why = _coerce_arg(props.get(key) or {}, value)
            if not ok:
                errors.append(f"{name}.{key} 参数格式错误：{why}")
                continue
            clean[key] = val
        for req in specs[name].get("required") or []:
            if req not in clean:
                errors.append(f"{name} 缺少必填参数 {req}")
                call_ok = False
        if call_ok:
            validated.append({"id": str(call.get("id") or f"call_{len(validated)}"),
                              "name": name, "arguments": clean})
    _LAST_TOOL_ERRORS = errors
    return validated, errors


def last_tool_errors() -> list[str]:
    """最近一次工具调用解析/校验发现的问题（供日志与测试查看）。"""
    return list(_LAST_TOOL_ERRORS)



def _openai_messages(messages: list[dict]) -> list[dict]:
    """把内部消息（arguments 可为 dict）规范成 OpenAI 兼容格式。"""
    out: list[dict] = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        item: dict = {"role": str(msg.get("role") or "user"),
                      "content": msg.get("content", "")}
        calls = msg.get("tool_calls") or []
        if calls:
            norm: list[dict] = []
            for idx, call in enumerate(calls):
                if not isinstance(call, dict):
                    continue
                fn = call.get("function") if isinstance(call.get("function"), dict) else call
                name = str(fn.get("name") or call.get("name") or "").strip()
                if not name:
                    continue
                args = fn.get("arguments", call.get("arguments", {}))
                if not isinstance(args, str):
                    args = json.dumps(args if isinstance(args, dict) else {},
                                      ensure_ascii=False)
                norm.append({"id": str(call.get("id") or f"call_{idx}"),
                             "type": "function",
                             "function": {"name": name, "arguments": args}})
            if norm:
                item["tool_calls"] = norm
        if msg.get("tool_call_id"):
            item["tool_call_id"] = str(msg.get("tool_call_id"))
        out.append(item)
    return out


def _parse_tool_json(text: str, specs: dict[str, dict]) -> dict | None:
    """解析模型输出的工具调用 JSON（容错 ``` 包裹与前后说明文字）。"""
    raw = _strip_reasoning(str(text or "")).strip()
    if not raw:
        return None
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw).strip()
    data = None
    try:
        data = json.loads(raw)
    except Exception:
        start, end = raw.find("{"), raw.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(raw[start:end + 1])
            except Exception:
                data = None
        if data is None:
            b0, b1 = raw.find("["), raw.rfind("]")
            if b0 >= 0 and b1 > b0:
                try:
                    data = json.loads(raw[b0:b1 + 1])
                except Exception:
                    data = None
    if data is None:
        return None
    content = ""
    raw_calls: list = []
    if isinstance(data, list):
        raw_calls = data
    elif isinstance(data, dict):
        content = str(data.get("content") or data.get("text") or "").strip()
        if isinstance(data.get("tool_calls"), list):
            raw_calls = data["tool_calls"]
        elif data.get("name") or data.get("tool"):
            raw_calls = [{"name": data.get("name") or data.get("tool"),
                          "arguments": data.get("arguments", data.get("params", {}))}]
    calls, errors = _validate_tool_calls(_normalize_tool_calls(raw_calls), specs)
    if errors and not calls:
        _LAST_TOOL_ERRORS = errors
    return {"content": content, "tool_calls": calls}



def _flatten_conversation(messages: list[dict], specs: dict[str, dict]) -> str:
    """把对话（含 tool 结果）压成纯文本，供 JSON 规划兼容模式使用。"""
    tool_lines: list[str] = []
    for name, spec in specs.items():
        props = spec.get("properties") or {}
        detail = "，".join(
            f"{k}({v.get('type') or 'any'})" for k, v in props.items()) or "无参数"
        tool_lines.append(
            f"- {name}：{spec.get('description') or ''}；参数：{detail}")
    parts = ["可用工具：\n" + "\n".join(tool_lines), "", "对话记录："]
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "user")
        content = msg.get("content")
        if isinstance(content, list):
            texts = [str(x.get("text") or "") for x in content
                     if isinstance(x, dict) and x.get("type") == "text"]
            content = "\n".join(texts)
        parts.append(f"[{role}] {str(content or '').strip()}")
        for call in msg.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            fn = call.get("function") if isinstance(call.get("function"), dict) else call
            args = fn.get("arguments", {})
            if not isinstance(args, str):
                args = json.dumps(args if isinstance(args, dict) else {},
                                  ensure_ascii=False)
            parts.append(f"[assistant_tool_call] {fn.get('name')} {args}")
        if msg.get("tool_call_id"):
            parts.append(f"[tool_result:{msg.get('tool_call_id')}] 已收到上一步工具结果")
    return "\n".join(parts)


def _tools_json_fallback(messages: list[dict], specs: dict[str, dict], *,
                         timeout: float, temperature: float) -> dict:
    """兼容模式：模型不支持原生 tools 时，用结构化 JSON 规划调用工具。"""
    system = (
        "你是夜灵 AI Face Studio 的工具调用规划器。只能调用给定工具，不能编造工具名或参数。"
        "只输出 JSON，不要输出其它文字："
        '{"content": "给用户的一句话，可为空", '
        '"tool_calls": [{"name": "工具名", "arguments": {}}]}。'
        "如果不需要调用工具，tool_calls 返回空数组。")
    user = _flatten_conversation(messages, specs)
    msg_obj = _request_chat(
        [{"role": "system", "content": system},
         {"role": "user", "content": user}],
        max_tokens=600, temperature=float(temperature), timeout=float(timeout))
    text = _strip_reasoning(str(msg_obj.get("content") or ""))
    parsed = _parse_tool_json(text, specs)
    if parsed is None:
        if not text.strip():
            return {"content": "", "tool_calls": []}
        # 模型没有输出结构化 JSON：如实返回文本，不伪造工具调用
        return {"content": text.strip(), "tool_calls": []}
    return parsed


def chat_with_tools(messages: list[dict], tools: list[dict], model: str | None = None,
                    timeout: float = 180.0, temperature: float = 0.2) -> dict:
    """支持工具调用的对话：返回 {content, tool_calls}。

    优先使用 llama-server 原生 OpenAI tools；模型不支持或调用失败时，
    退回“结构化 JSON 规划”兼容模式。工具名与参数都会校验，非法项丢弃并记录。
    工具执行循环（最大次数）由上层 ``agent._ai_pass`` 控制，工具执行仍走
    ``toolcall.execute_tool`` → ``policy`` 审计与权限控制。
    """
    target = current_model(model)
    ok, msg = _precheck_installed(target)
    if not ok:
        _set_error(msg)
        raise RuntimeError(msg)
    ok, msg = ensure_local_service()
    if not ok:
        raise RuntimeError(msg)
    specs = _tool_specs(tools)
    if not specs:
        raise RuntimeError("没有可用的工具定义")
    normal = _openai_messages(messages)
    native_error = ""
    try:
        msg_obj = _request_chat(
            normal, max_tokens=700, temperature=float(temperature),
            timeout=float(timeout), tools=list(tools), tool_choice="auto")
        content = _strip_reasoning(str(msg_obj.get("content") or ""))
        raw_calls = _normalize_tool_calls(msg_obj.get("tool_calls") or [])
        if raw_calls:
            calls, errors = _validate_tool_calls(raw_calls, specs)
            _clear_error()
            return {"content": content.strip(), "tool_calls": calls}
        parsed = _parse_tool_json(content, specs)
        if parsed is not None and (parsed["tool_calls"] or parsed["content"]):
            _clear_error()
            return parsed
        _clear_error()
        return {"content": content.strip(), "tool_calls": []}
    except Exception as exc:
        native_error = str(exc)
    try:
        result = _tools_json_fallback(normal, specs, timeout=float(timeout),
                                      temperature=float(temperature))
    except Exception as exc:
        raise RuntimeError(
            f"llama.cpp 工具调用失败：{native_error}；JSON 规划模式也失败：{exc}"
        ) from exc
    _clear_error()
    return result


def tools_available(model: str | None = None) -> tuple[bool, str]:
    """判断当前后端能否做函数调用（原生 tools + JSON 规划兼容）。"""
    ok, msg = available(model)
    if not ok:
        return False, msg
    return True, "llama.cpp 本地推理已就绪；工具调用优先原生 tools，失败时走 JSON 规划兼容模式"



def test_local(base_url: str, model: str, timeout: float = 6.0) -> tuple[bool, str]:
    """模型中心本地连接测试：启动服务并用真实文字+图片推理验证。"""
    ok, msg = ensure_local_service(base_url)
    if not ok:
        return False, msg
    ok, msg = _probe_text(timeout=max(10.0, float(timeout) * 4))
    if not ok:
        return False, msg
    ok, msg = _probe_vision(timeout=max(20.0, float(timeout) * 8))
    if not ok:
        return False, f"文字推理正常，但{msg}"
    return True, f"连接成功，{model} 文字与图片视觉推理均已验证"


def test_connection(base_url: str, api_key_text: str, model: str,
                    timeout: float = 8.0) -> tuple[bool, str]:
    """模型中心“连接测试”（保留旧接口）：本地模式验证基础分析 AI。"""
    base = str(base_url or "").rstrip("/")
    key = str(api_key_text or "").strip()
    if not base:
        return False, "API 地址不能为空"
    if not key:
        return False, "API Key 不能为空"
    return test_local(base, model, timeout=timeout)


def list_models(timeout: float = 5.0, base: str | None = None,
                key: str | None = None) -> list[str]:
    """列出本地已安装的主模型（文件存在即列出，完整性由 get_status 判定）。"""
    names: list[str] = []
    if QWEN3_VL_2B_PATH.is_file():
        names.append(DEFAULT_MODEL)
    return names


def recommend_models(names: list[str], preferred: str = "", limit: int = 6) -> list[str]:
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
    names = list_models(timeout=timeout)
    if not names:
        return False, [], "本地没有检测到已安装的基础分析模型"
    ranked = recommend_models(names, preferred=preferred)
    return True, ranked, f"已获取 {len(names)} 个本地模型"


def provider() -> str:
    return "llama.cpp"


def current_model(default: str | None = None) -> str:
    s = _settings()
    if not s:
        return default or DEFAULT_MODEL
    return str(s.get("ai_analysis_model", default or DEFAULT_MODEL)
               or default or DEFAULT_MODEL)


def current_base_url() -> str:
    """本地 llama.cpp 服务地址（服务运行中返回实际端口，否则返回默认地址）。"""
    with _SERVER_LOCK:
        port = int(_SERVER_PORT) if _SERVER_PORT else 0
    return f"http://127.0.0.1:{port}" if port else DEFAULT_URL


def api_key() -> str:
    """本地模式不需要 API Key；保留接口兼容。"""
    return ""


# ---------------------------------------------------------------------------
# 云端地址校验（保留供作图 AI / 接口设置使用）
# ---------------------------------------------------------------------------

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
    """发送 API Key 前的完整检查：格式 + 主机信任；空串表示通过。"""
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


# ---------------------------------------------------------------------------
# 服务生命周期
# ---------------------------------------------------------------------------

def release_llm() -> None:
    """释放本地模型服务资源（停止 llama-server 并清零推理检测缓存）。"""
    stop_local_service()


def shutdown() -> None:
    """程序退出前调用：回收 llama-server 进程，避免留下孤立后台服务。"""
    try:
        stop_local_service()
    except Exception as exc:
        note_swallowed("app/ai/llama_cpp_client.py:shutdown", exc)


atexit.register(shutdown)


