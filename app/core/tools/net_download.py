"""可信下载器：Range 续传 + Content-Range 校验 + 隔离 + 体积/哈希校验。

语义与 ``app.ai.llama_cpp_client`` 的实现对齐（该实现已在 AI 大模型安装链路上线），
差异：本模块只关心"单文件 + 可选备用源 + 可选 SHA256"，不绑定任何业务。

安全约定：
- 只接受 HTTPS 地址（调用方已在清单层约束，这里再兜一次）；
- 不关闭 TLS 证书校验（统一走 ``app.core.net_ssl`` 的 CA 链）；
- 校验失败的文件一律隔离为 ``*.bad.<时间戳>``，绝不把半个文件当成功；
- 取消/断网保留 ``.part``，下次续传。
"""
from __future__ import annotations

import datetime
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from .. import net_ssl
from ..atomic import replace_with_retry
from ..paths import sha256_file

_TIMEOUT = 60
_RETRIES = 3
_CHUNK = 1024 * 512
_UA = "NightSpirit-HCSP/1.0 (tool-installer)"

Opener = urllib.request.OpenerDirector


def _opener() -> Opener:
    # 工具下载与 AI 模型下载一致：不走系统代理，避免大文件被代理截断/拖慢
    return net_ssl.build_opener(urllib.request.ProxyHandler({}))


def parse_content_range(header: str) -> tuple[int | None, int | None, int | None]:
    if not header:
        return None, None, None
    m = re.search(r"bytes\s+(\d+)-(\d+)(?:/(\d+|\*))?", header)
    if not m:
        return None, None, None
    total = None if m.group(3) in (None, "*") else int(m.group(3))
    return int(m.group(1)), int(m.group(2)), total


def quarantine(path: Path) -> Path | None:
    """把损坏文件隔离为带时间戳的备份；返回隔离后的路径（失败返回 None）。"""
    if not path.exists():
        return None
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    target = path.with_name(path.name + f".bad.{ts}")
    try:
        path.replace(target)
        return target
    except OSError:
        try:
            path.unlink()
        except OSError:
            return None
        return None


def verify_file(path: Path, expected_size: int = 0, expected_sha256: str = "",
                *, compute_hash: bool = True) -> tuple[bool, str]:
    """体积 + SHA256 校验。未锁定哈希时只校验体积，并明确告知"未做可信校验"。"""
    if not path.is_file():
        return False, "文件不存在"
    size = path.stat().st_size
    if expected_size and size != expected_size:
        return False, f"体积不符（期望 {expected_size}，实际 {size}）"
    if not expected_sha256:
        return True, "体积正确（未锁定 SHA256，未做可信校验）"
    if not compute_hash:
        return True, "跳过哈希校验"
    try:
        actual = sha256_file(path)
    except OSError as exc:
        return False, f"读取文件失败：{exc}"
    if actual.lower() != expected_sha256.lower():
        return False, f"哈希不一致（期望 {expected_sha256[:12]}…，实际 {actual[:12]}…）"
    return True, "哈希一致"


def https_head(url: str, timeout: int = 20) -> tuple[int, dict]:
    """HEAD 探测（部分 CDN 不支持 HEAD，调用方应回退 GET Range: bytes=0-0）。"""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": _UA})
    try:
        resp = _opener().open(req, timeout=timeout)
        try:
            return int(getattr(resp, "status", 200) or 200), dict(resp.headers or {})
        finally:
            close = getattr(resp, "close", None)
            if callable(close):
                close()
    except urllib.error.HTTPError as exc:
        return int(exc.code), dict(exc.headers or {})
    except Exception as exc:
        return 0, {"error": str(exc)}


def probe_remote(url: str, timeout: int = 20) -> tuple[bool, int, str]:
    """URL 可用性探测：返回（可用, 声明体积, 说明）。仅用于资产核实，不下载全文。"""
    if not url.startswith("https://"):
        return False, 0, "只允许 HTTPS"
    status, headers = https_head(url, timeout=timeout)
    if status in (405, 403, 501) or status == 0:
        status, headers = _range_probe(url, timeout)
    if status == 200 or status == 206:
        length = _length_from_headers(headers)
        return True, length, f"HTTP {status}"
    return False, 0, headers.get("error") or f"HTTP {status}"


def _range_probe(url: str, timeout: int) -> tuple[int, dict]:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Range": "bytes=0-0"})
    try:
        resp = _opener().open(req, timeout=timeout)
        try:
            return int(getattr(resp, "status", 200) or 200), dict(resp.headers or {})
        finally:
            close = getattr(resp, "close", None)
            if callable(close):
                close()
    except urllib.error.HTTPError as exc:
        return int(exc.code), dict(exc.headers or {})
    except Exception as exc:
        return 0, {"error": str(exc)}


def _length_from_headers(headers: dict) -> int:
    cr_total = parse_content_range(str(headers.get("Content-Range") or ""))[2]
    if cr_total:
        return int(cr_total)
    try:
        return int(headers.get("Content-Length") or 0)
    except (TypeError, ValueError):
        return 0


def _request(url: str, range_start: int) -> urllib.request.Request:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    if range_start > 0:
        req.add_header("Range", f"bytes={range_start}-")
    return req


def download_file(url: str, dst: Path, *, expected_size: int = 0,
                  expected_sha256: str = "", label: str = "",
                  progress=None, cancel=None, mirrors: tuple[str, ...] = (),
                  timeout: int = _TIMEOUT) -> tuple[bool, str]:
    """下载单文件到 ``dst``。返回（成功, 中文结果）。"""
    label = label or dst.name
    if not url.startswith("https://"):
        return False, "拒绝非 HTTPS 下载源"
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"无法创建目录 {dst.parent}：{exc}"
    part = dst.with_name(dst.name + ".part")

    ok, msg = verify_file(dst, expected_size, expected_sha256)
    if dst.is_file() and ok:
        _emit(progress, f"{label} 已存在并校验通过", 100.0, dst, expected_size)
        return True, f"{label} 已具备（{msg}）"
    if dst.is_file() and not ok:
        # 已存在但损坏：隔离后重下，避免把坏文件当成品
        quarantine(dst)

    candidates = [url, *[m for m in mirrors if m and m.startswith("https://")]]
    last_error = ""
    for idx, candidate in enumerate(candidates):
        ok, msg = _download_one(candidate, part, dst, expected_size, expected_sha256,
                                label, progress, cancel, timeout)
        if ok:
            return True, msg
        last_error = msg
        if cancel and cancel():
            break
        if idx + 1 < len(candidates):
            _emit(progress, f"{label} 切换备用下载源", 0.0, None, expected_size)
    return False, last_error or "下载失败"


def _download_one(url: str, part: Path, dst: Path, expected_size: int,
                  expected_sha256: str, label: str, progress, cancel,
                  timeout: int) -> tuple[bool, str]:
    start = part.stat().st_size if part.exists() else 0
    resp, err = _open_with_retry(_request(url, start), timeout)
    if resp is None:
        return False, err
    status, headers, cr_start, cr_total = _refresh(resp)

    def restart(reason: str) -> str:
        nonlocal resp, status, headers, cr_start, cr_total, start
        quarantine(part)
        start = 0
        r, e = _open_with_retry(_request(url, 0), timeout)
        if r is None:
            return e
        resp = r
        status, headers, cr_start, cr_total = _refresh(resp)
        _emit(progress, f"{label} 重新开始下载（{reason}）", 0.0, None, expected_size)
        return ""

    if status == 416:
        err = restart("本地分段超出远端长度")
        if err:
            return False, err
    if status == 200 and start > 0:
        err = restart("服务器忽略 Range")
        if err:
            return False, err
    resuming = False
    if status == 206:
        if cr_start is None or cr_start != start:
            err = restart("Content-Range 起点不一致")
            if err:
                return False, err
        else:
            resuming = True
    if status not in (200, 206):
        return False, f"服务器返回不支持的 HTTP {status}"

    total = expected_size
    try:
        length = int(headers.get("Content-Length") or 0)
        if length:
            total = (cr_total or (start + length)) if (resuming and status == 206) else length
    except (TypeError, ValueError):
        total = expected_size

    done = start
    last_emit = 0.0
    mode = "ab" if resuming else "wb"
    try:
        with part.open(mode) as fh:
            while True:
                if cancel and cancel():
                    return False, f"已取消（已下载部分保留可续传）：{label}"
                chunk = resp.read(_CHUNK)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                now = time.time()
                if progress and (now - last_emit > 0.25 or done >= total):
                    pct = min(100.0, done * 100.0 / max(1, total))
                    _emit(progress, f"正在下载 {label}", pct, done, total)
                    last_emit = now
    except Exception as exc:
        return False, f"下载中断：{exc}（已下载部分保留可续传）"
    finally:
        close = getattr(resp, "close", None)
        if callable(close):
            try:
                close()
            except Exception as exc:  # noqa: swallow - 关闭句柄失败不影响结果
                note_swallowed("app/core/tools/net_download.py:close", exc)
                pass

    ok, verify_msg = verify_file(part, expected_size, expected_sha256)
    if not ok:
        quarantine(part)
        return False, f"校验失败：{verify_msg}"
    try:
        replace_with_retry(str(part), str(dst))
    except OSError as exc:
        return False, f"无法移动到正式路径：{exc}"
    ok, verify_msg = verify_file(dst, expected_size, expected_sha256)
    if not ok:
        quarantine(dst)
        return False, f"落地校验失败：{verify_msg}"
    _emit(progress, f"{label} 下载并校验完成", 100.0, dst, expected_size)
    return True, f"{label} 下载完成"


def _refresh(resp) -> tuple[int, dict, int | None, int | None]:
    status = int(getattr(resp, "status", 200) or 200)
    headers = dict(getattr(resp, "headers", None) or {})
    cr_start, _cr_end, cr_total = parse_content_range(str(headers.get("Content-Range") or ""))
    return status, headers, cr_start, cr_total


def _open_with_retry(req: urllib.request.Request, timeout: int):
    last: str = ""
    for attempt in range(_RETRIES):
        try:
            return _opener().open(req, timeout=timeout), ""
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < _RETRIES:
                time.sleep(1.5 * (attempt + 1))
                continue
            return None, f"下载被拒绝：HTTP {exc.code}"
        except Exception as exc:
            last = str(exc)
            if attempt + 1 < _RETRIES:
                time.sleep(1.5 * (attempt + 1))
                continue
            return None, f"下载出错：{exc}"
    return None, f"下载失败：{last}"


def _emit(progress, text: str, pct: float, done, total) -> None:
    if progress is None:
        return
    try:
        done_mb = (Path(done).stat().st_size / 1048576.0) if isinstance(done, Path) else (
            float(done) / 1048576.0 if done else 0.0)
    except OSError:
        done_mb = 0.0
    try:
        progress(text, float(pct), done_mb, float(total) / 1048576.0)
    except Exception as exc:  # noqa: swallow - 进度回调异常不得影响下载本身
        note_swallowed("app/core/tools/net_download.py:progress", exc)
        pass
