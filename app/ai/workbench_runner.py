"""AI 工作台统一任务执行器（v6.3.2）。

把 ``ai.workbench.Workbench`` 的执行接入既有 ``core.job_scheduler.JobScheduler``：

- 统一任务中心：工作台任务以 ``ai_workbench`` 类型进入同一个串行队列，
  带 ``project_id / project / shot_ids / stage / engine`` 关联信息；
- 进度实时回报（每个镜头开始/结束各一次），失败原因来自 Workbench 真实状态；
- 取消：``worker.cancel()`` 调 ``bench.request_cancel()``，在下一个镜头前停止，
  已完成镜头保留；取消后以“任务已取消”失败上报（与其它任务语义一致）；
- 完成：执行后在后台调用 ``bench.deliver()``（多镜头拼接 + 音轨 + 校验 + 报告），
  只有 Workbench 真实状态为“全部交付校验通过/图片就绪”才上报成功。

真实业务逻辑全部在 ``Workbench``；本模块只负责 Qt 线程与调度器适配，
界面必须读取 ``Workbench.status()/report()`` 显示状态，禁止自行显示虚假成功。
"""
from __future__ import annotations

import time
from threading import Event
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..core.job_scheduler import JobScheduler
from ..core.jobs import JobOptions
from .workbench import Workbench, WorkbenchError

KIND = "ai_workbench"
KIND_LABEL = "AI 工作台"


class WorkbenchJob(QThread):
    """在独立线程里执行 Workbench，并对外发出统一任务信号。"""

    tick = Signal(str, int, str)
    done = Signal(str, dict)
    fail = Signal(str, str)

    def __init__(self, job, bench: Workbench, shot_ids: list[str] | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.job_id = str(getattr(job, "id", "job"))
        self.bench = bench
        self.shot_ids = list(shot_ids) if shot_ids else None
        # Created before QThread.start(): cancel() can set it before run() begins
        # and run() never clears a request that already arrived.
        self._cancel_requested = Event()
        self.result: dict = {}

    # ---- 调度器接口 ----
    def cancel(self) -> None:
        self._cancel_requested.set()
        self.bench.request_cancel()

    def _progress(self, pct: int, msg: str) -> None:
        self.tick.emit(self.job_id, max(0, min(100, int(pct))), str(msg))

    def _cancelled(self) -> bool:
        return bool(self._cancel_requested.is_set() or self.bench.cancelled)

    def _save_final_state(self, context: str) -> str:
        try:
            self.bench.save()
            return ""
        except Exception as exc:
            message = f"{context}：项目状态保存失败：{type(exc).__name__}: {exc}"
            self.bench.errors.append(message)
            self.bench._set_stage("save_failed", message)
            return message

    def run(self) -> None:  # noqa: D401
        started = time.time()
        try:
            self.bench.execute(progress=self._progress, shot_ids=self.shot_ids,
                               cancel=self._cancelled, checkpoint=self.bench.save)
        except Exception as exc:
            message = f"AI 工作台执行失败：{type(exc).__name__}: {exc}"
            save_error = self._save_final_state("任务失败状态")
            self.fail.emit(self.job_id, f"{message}；{save_error}" if save_error else message)
            return
        status = self.bench.status()
        if self._cancelled() or status.get("stage") == "cancelled":
            save_error = self._save_final_state("取消状态")
            if save_error:
                self.fail.emit(self.job_id, save_error)
            else:
                self.fail.emit(self.job_id, "任务已取消（已完成镜头保留，可继续执行）")
            return
        # 交付：拼接 + 音轨 + 校验 + 写报告（失败不伪造成功）
        try:
            delivery = self.bench.deliver()
        except WorkbenchError as exc:
            self.bench.errors.append(f"交付失败：{exc}")
            self.fail.emit(self.job_id, str(exc))
            return
        except Exception as exc:
            self.bench.errors.append(f"交付失败：{type(exc).__name__}: {exc}")
            self.fail.emit(self.job_id, f"交付失败：{exc}")
            return
        if not delivery.get("verified"):
            message = str(delivery.get("message") or "交付输出未通过真实性校验")
            save_error = self._save_final_state("未验证交付状态")
            if save_error:
                message = f"{message}；{save_error}"
            self.fail.emit(self.job_id, f"工作台交付未完成：{message}")
            return
        notes: list[str] = []
        if delivery.get("message"):
            notes.append(str(delivery["message"]))
        output = str(delivery.get("video") or self.bench.primary_output())
        res = {
            "output": output,
            "kind": KIND,
            "note": "；".join(x for x in notes if x),
            "quality": {"counts": status.get("counts") or {},
                        "delivery": delivery,
                        "consistent": bool((delivery.get("consistency") or {}).get("identity",
                                                                                 {}).get("consistent"))},
            "shots": [s.as_dict() for s in self.bench.shots],
            "shot_stats": status.get("counts") or {},
            "project_id": self.bench.project_id,
            "project": str(self.bench.project_path or ""),
            "report": str(delivery.get("report_path") or ""),
            "delivered": bool(delivery.get("verified")),
            "seconds": round(time.time() - started, 2),
        }
        self.result = res
        # Scheduler DONE is emitted only after the full shot and delivery state
        # is on disk. A disk error must not degrade into a success signal.
        save_error = self._save_final_state("最终交付状态")
        if save_error:
            self.fail.emit(self.job_id, save_error)
            return
        self.done.emit(self.job_id, res)


def submit_workbench(scheduler: JobScheduler, bench: Workbench, *,
                     shot_ids: list[str] | None = None, priority: int = 0,
                     title: str = "", save_project: bool = True):
    """把 Workbench 未完成镜头提交到统一任务中心，返回 ``Job``。

    - 提交前保存项目（若设置了 project_path），确保任务中断后能恢复；
    - 任务带 ``project_id / project / shot_ids / stage / engine`` 关联，
      任务中心可据此定位项目与镜头；
    - 已完成的镜头不会重复执行（``shot_ids`` 为空时只传未完成镜头）。
    """
    # Reset stale cancellation only before the new job is visible to the
    # scheduler. The worker's per-job Event is created before start and is
    # never reset in run(), so an immediate cancellation cannot be lost.
    bench.reset_cancel()
    if save_project:
        # 未手动保存过的项目在提交前自动落盘：任务中断/重启后仍能从任务中心定位恢复
        if bench.project_path is None:
            bench.save(bench.out_dir / f"workbench_{bench.project_id}.json")
        else:
            bench.save()
    ids = list(shot_ids) if shot_ids else [
        s.id for s in bench.shots if s.status != "done"]
    caps = sorted({s.capability for s in bench.shots
                   if shot_ids is None or s.id in ids})
    has_video = any(s.kind == "video" for s in bench.shots
                    if shot_ids is None or s.id in ids)
    payload = {
        "project_id": bench.project_id,
        "project": str(bench.project_path or ""),
        "shot_ids": ids,
        "purpose": "workbench",
        "stage": bench.stage,
        "engine": ",".join(caps) or "none",
        "media": "video" if has_video else "image",
        "out_dir": str(bench.out_dir),
    }
    title = title or f"AI 工作台 · {bench.name}（{len(ids)} 个待执行镜头）"

    def launch(job):
        return WorkbenchJob(job, bench, shot_ids=shot_ids or None)

    return scheduler.submit_task(title, KIND, payload, JobOptions(), launcher=launch,
                                 priority=priority)
