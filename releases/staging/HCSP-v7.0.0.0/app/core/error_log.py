"""受控异常记录（v6.3.2 异常治理）。

背景：v6.3.1 静态检查发现 193 处 ``except ...: pass``。逐条复核后，大部分属于
“清理/探测/降级不影响主流程”的非关键路径——直接删除 ``pass`` 会让这类路径在
异常时崩溃，而保留 ``pass`` 又让问题无法追踪。本模块提供一个极轻量的记录器：

- ``note_swallowed(where, exc)``：记录“已知并允许继续”的异常（调用点、异常类型/信息、
  发生次数），进程内环形缓冲 + 计数；不写磁盘、不抛异常，开销纳秒级；
- 需要落盘排查时，设置环境变量 ``HCSP_SWALLOW_LOG=1`` 或调用 ``configure(path)``，
  会把记录追加写入 ``Logs/swallowed.log``；
- ``recent()/counts()/summary()`` 供“系统设置 → 健康检查”、异常治理报告与测试断言使用。

约定：
- 只记录**非关键**异常；关键业务异常（任务失败、项目保存失败、模型加载失败等）
  仍必须走明确的错误返回或 ``record_error``，不能只调用 ``note_swallowed``；
- 不使用 ``except: pass`` 的宽泛兜底；调用点应写明 ``where``（模块:函数/行号）。
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from pathlib import Path

from .secret_store import redact_secrets

MAX_RECENT = 500

_LOCK = threading.Lock()
_RECENT: "deque[dict]" = deque(maxlen=MAX_RECENT)
_COUNTS: dict[str, int] = {}
_TOTAL = 0
_LOG_PATH: Path | None = None


def configure(log_path: str | Path | None) -> None:
    """设置可选落盘路径（None 关闭落盘）。"""
    global _LOG_PATH
    with _LOCK:
        _LOG_PATH = Path(log_path) if log_path else None


def _auto_log_path() -> Path | None:
    flag = os.environ.get("HCSP_SWALLOW_LOG", "").strip().lower()
    if flag not in ("1", "true", "yes", "on"):
        return None
    try:
        from .paths import LOGS_DIR
        return LOGS_DIR / "swallowed.log"
    except Exception:
        return None


def _append_line(path: Path, line: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        return  # 记录失败不能影响业务；内存缓冲仍保留


def note_swallowed(where: str, exc: BaseException | str | None = None, *,
                   level: str = "debug") -> None:
    """记录一次“允许继续”的异常；绝不抛异常，绝不阻塞。"""
    global _TOTAL
    key = redact_secrets(str(where or "unknown"))
    if isinstance(exc, BaseException):
        detail = f"{type(exc).__name__}: {exc}"
    else:
        detail = str(exc or "")
    detail = redact_secrets(detail)[:300]
    entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "where": key,
             "detail": detail, "level": str(level or "debug")}
    with _LOCK:
        _RECENT.append(entry)
        _COUNTS[key] = int(_COUNTS.get(key, 0)) + 1
        _TOTAL += 1
        path = _LOG_PATH or _auto_log_path()
    if path is not None:
        _append_line(path, f"[{entry['time']}] ({entry['level']}) {key} | {detail}")


def recent(limit: int = 50) -> list[dict]:
    """最近 N 条被记录（允许继续）的异常。"""
    with _LOCK:
        items = list(_RECENT)
    if limit and limit > 0:
        items = items[-int(limit):]
    return items


def counts() -> dict[str, int]:
    """按调用点统计次数（只读副本）。"""
    with _LOCK:
        return dict(_COUNTS)


def summary() -> dict:
    """给健康检查/异常治理报告用的汇总。"""
    with _LOCK:
        total = _TOTAL
        top = sorted(_COUNTS.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
        sites = len(_COUNTS)
    return {"total": int(total), "sites": int(sites), "top": [{"where": k, "count": v}
                                                              for k, v in top]}


def clear() -> None:
    """清空内存记录（测试与用户主动清理使用）。"""
    global _TOTAL
    with _LOCK:
        _RECENT.clear()
        _COUNTS.clear()
        _TOTAL = 0
