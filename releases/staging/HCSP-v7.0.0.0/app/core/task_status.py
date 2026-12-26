"""统一任务状态定义（v6.3.0 §5.6）。

问题：v6.2 及以前，UI（任务页）、``core.jobs``、``core.job_scheduler``、
``core.task_state``、AI 流水线各自写中文状态字符串，容易出现
“导演页显示已中断、任务队列还在排队”“UI 认为可重试、调度器认为已完成”这类不一致。

本模块把状态收敛成**唯一来源**：

    QUEUED 排队中 / RUNNING 处理中 / PAUSED 已暂停 / RETRYING 重试中
    DONE 已完成 / FAILED 失败 / CANCELLED 已取消 / INTERRUPTED 已中断

并保持与既有中文取值完全一致（``排队中`` 等），因此旧的任务状态文件、
``Settings/task_state.json``、UI 文案都不需要迁移；新增的只是
``normalize()`` / ``is_*()`` 这类判定函数，以及英文别名到中文的映射。
"""
from __future__ import annotations

QUEUED = "排队中"
RUNNING = "处理中"
PAUSED = "已暂停"
RETRYING = "重试中"
DONE = "已完成"
FAILED = "失败"
CANCELLED = "已取消"
INTERRUPTED = "已中断"

ALL: tuple[str, ...] = (QUEUED, RUNNING, PAUSED, RETRYING, DONE, FAILED,
                        CANCELLED, INTERRUPTED)
#: 正在占用执行资源
ACTIVE: tuple[str, ...] = (RUNNING, RETRYING)
#: 在队列里等待（含暂停，可恢复）
PENDING: tuple[str, ...] = (QUEUED, PAUSED)
#: 已结束，不会再变化
TERMINAL: tuple[str, ...] = (DONE, FAILED, CANCELLED, INTERRUPTED)
#: 允许用户点“重试”
RETRYABLE: tuple[str, ...] = (FAILED, CANCELLED, INTERRUPTED)
#: 允许用户取消
CANCELLABLE: tuple[str, ...] = (QUEUED, PAUSED, RUNNING, RETRYING)
#: 允许暂停（运行中的任务不做抢占式暂停，只允许暂停排队中的任务）
PAUSABLE: tuple[str, ...] = (QUEUED,)

#: 英文/历史别名 → 规范中文取值
ALIASES: dict[str, str] = {
    "pending": QUEUED, "queued": QUEUED, "waiting": QUEUED, "queue": QUEUED,
    "running": RUNNING, "processing": RUNNING, "in_progress": RUNNING,
    "working": RUNNING,
    "paused": PAUSED, "hold": PAUSED,
    "retrying": RETRYING, "retry": RETRYING,
    "done": DONE, "success": DONE, "succeeded": DONE, "completed": DONE,
    "complete": DONE, "ok": DONE,
    "failed": FAILED, "fail": FAILED, "error": FAILED, "errored": FAILED,
    "cancelled": CANCELLED, "canceled": CANCELLED, "aborted": CANCELLED,
    "interrupted": INTERRUPTED, "abandoned": INTERRUPTED,
}

#: 状态对应的英文键（日志/报告用）
KEYS: dict[str, str] = {
    QUEUED: "queued", RUNNING: "running", PAUSED: "paused",
    RETRYING: "retrying", DONE: "done", FAILED: "failed",
    CANCELLED: "cancelled", INTERRUPTED: "interrupted",
}

#: 流水线阶段 → 任务状态（video_task / LEDGER 阶段可以映射到统一状态）
STAGE_TO_STATUS: dict[str, str] = {
    "prepare": RUNNING, "process": RUNNING, "merge": RUNNING, "audio": RUNNING,
    "verify": RUNNING, "done": DONE, "failed": FAILED, "cancelled": CANCELLED,
}


def normalize(value: object) -> str:
    """把任意写法收敛成规范中文状态；无法识别时按“排队中”处理。"""
    text = str(value or "").strip()
    if text in ALL:
        return text
    low = text.lower()
    if low in ALIASES:
        return ALIASES[low]
    for status, key in KEYS.items():
        if low == key:
            return status
    return QUEUED


def from_stage(stage: str) -> str:
    """流水线阶段名 → 统一任务状态。"""
    return STAGE_TO_STATUS.get(str(stage or "").lower(), RUNNING)


def key_of(status: object) -> str:
    """规范状态的英文键；未知状态返回原字符串的小写形式。"""
    text = normalize(status)
    return KEYS.get(text, str(status or "").lower())


def is_active(status: object) -> bool:
    return normalize(status) in ACTIVE


def is_pending(status: object) -> bool:
    return normalize(status) in PENDING


def is_terminal(status: object) -> bool:
    return normalize(status) in TERMINAL


def is_retryable(status: object) -> bool:
    return normalize(status) in RETRYABLE


def is_cancellable(status: object) -> bool:
    return normalize(status) in CANCELLABLE


def is_pausable(status: object) -> bool:
    return normalize(status) in PAUSABLE


def label(status: object) -> str:
    return normalize(status)
