"""统一任务队列：严格单任务串行，资源不足时排队，不并发。

产品约束（2026-12 优化后）：
- 任何时候最多一个任务实际运行；
- 任务按提交顺序执行，不因为后面的任务更小就插队；
- 任务结束、失败或取消并释放资源后，才启动下一个；
- 预览、导出、AI 一键处理都走同一个队列；
- 队列状态写 ``Settings/task_state.json``，重启后只识别为“已中断”，由用户重试。

资源判定仍复用 ``resources``：内存/显存不足时停在队首等待，不跳过。
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from . import gpu, resources
from . import task_status as TS
from .jobs import Job, JobOptions, _Worker, _now
from .paths import LOGS_DIR
from .secret_store import redact_secrets
from .settings import settings
from .task_state import JobStateStore, job_from_record
from .error_log import note_swallowed

MAX_CONCURRENT = 1


def _clamp_concurrent(_value=None) -> int:
    """保留函数签名兼容旧调用，但产品规则固定为 1。"""
    return MAX_CONCURRENT


def release_threshold_mb() -> float:
    """v6.2.1：任务间释放引擎会话的可用内存阈值（至少 1 GB，或显存预留的 2 倍）。"""
    reserve = float(settings.get("vram_reserve_mb", 512) or 512)
    return max(1024.0, reserve * 2.0)


def should_release_sessions(avail_mb: float) -> bool:
    """可用内存低于阈值时回收会话；内存信息不可用（0）不触发。"""
    try:
        return 0.0 < float(avail_mb) < release_threshold_mb()
    except (TypeError, ValueError):
        return False


def maybe_release_engine() -> tuple[bool, int]:
    """v6.2.1：任务结束后按内存压力释放引擎会话，避免长会话内存/显存累积。"""
    try:
        if not should_release_sessions(resources.available_mb()):
            return False, 0
        from ..engines import registry

        eng = registry.engine()
        freed = int(eng.release_sessions()) if hasattr(eng, "release_sessions") else 0
        return True, freed
    except Exception:
        return False, 0


class JobScheduler(QObject):
    """严格单任务队列；``submit_task`` 支持 AI 等外部执行器。"""

    changed = Signal()
    log = Signal(str)
    resource_changed = Signal()

    def __init__(self, max_concurrent: int | None = None,
                 vram_reserve_mb: int | None = None,
                 probe=None, worker_factory=None,
                 state_path: Path | str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.jobs: list[Job] = []
        self._workers: dict[str, object] = {}
        self._launchers: dict[str, object] = {}
        self._queue: list[str] = []
        self._active: dict[str, dict] = {}
        self._t0: dict[str, float] = {}
        self._durations: dict[str, list[float]] = {}
        self._opts: dict[str, JobOptions] = {}
        self._probe = probe or self._default_probe
        self._worker_factory = worker_factory or (lambda job, opts: _Worker(job, opts))
        self._max_concurrent = MAX_CONCURRENT
        self._vram_reserve = float(
            settings.get("vram_reserve_mb", 512)
            if vram_reserve_mb is None else vram_reserve_mb)
        self._vram: dict = {}
        self._vram_pressure = False
        self._state = JobStateStore(state_path) if state_path else None
        self._last_persist = 0.0
        self._cleanup_errors: list[str] = []
        self._monitor = resources.VramMonitor(
            interval=2.0, reserve_mb=self._vram_reserve,
            log_path=LOGS_DIR / "vram.log", callback=self._on_vram)
        self._monitor.start()
        self.resource_changed.connect(self._pump)
        if self._state:
            self._restore()

    # ------------------------------------------------------------------
    # 资源快照/需求
    # ------------------------------------------------------------------
    def _default_probe(self) -> dict:
        g = resources.gpu_info()
        cuda = False
        try:
            # 提交任务在主界面线程执行：探测未完成时用快照（会顺手触发后台预热），
            # 不让一次 nvidia-smi/powershell 子进程卡住“开始处理”。
            info = gpu.probe() if gpu.ready() else gpu.snapshot()
            cuda = ("CUDAExecutionProvider" in (info.get("ort_providers") or [])
                    and str(settings.get("device", "auto")).lower() != "cpu")
        except Exception:
            cuda = False
        return {"available_mb": resources.available_mb(), "vram": g, "cuda": cuda}

    def _need(self, job: Job) -> dict:
        opts = self._opts.get(job.id) or JobOptions()
        # v6.3.2：AI 工作台任务按 payload.media 判定视频/图片需求（默认按视频）
        if job.kind == "ai_workbench":
            media = str(job.payload.get("media") or "video")
            base_kind = "video" if media != "image" else "image"
        else:
            base_kind = "video" if job.kind in ("video", "ai_video") else "image"
        mem = 900.0
        if base_kind == "video":
            h = {"480p": 480, "720p": 720, "1080p": 1080}.get(opts.resolution, 1080)
            mem = resources.video_need_mb(1920, h)
        vram = resources.vram_need_mb(base_kind, restore=bool(opts.restore))
        return {"mem_mb": mem, "vram_mb": vram, "kind": base_kind}

    def _fits(self, need: dict, snap: dict) -> bool:
        avail = float(snap.get("available_mb") or 0.0)
        used = sum(float(a.get("mem_mb") or 0.0) for a in self._active.values())
        if avail > 0 and avail - used - 256.0 < need["mem_mb"]:
            return False
        if not snap.get("cuda"):
            return True
        info = snap.get("vram") or {}
        if not info.get("available") or not info.get("free_known", True):
            return True
        free = float(info.get("free_mb") or 0.0)
        used_v = sum(float(a.get("vram_mb") or 0.0) for a in self._active.values())
        return free - used_v - self._vram_reserve >= need["vram_mb"]

    def _queue_reason(self, job: Job, snap: dict) -> str:
        need = self._need(job)
        if self._vram_pressure:
            return "显存紧张，暂停启动新任务"
        avail = float(snap.get("available_mb") or 0.0)
        used = sum(float(a.get("mem_mb") or 0.0) for a in self._active.values())
        if avail > 0 and avail - used - 256.0 < need["mem_mb"]:
            return "等待可用内存"
        if snap.get("cuda"):
            info = snap.get("vram") or {}
            if info.get("available") and info.get("free_known", True):
                free = float(info.get("free_mb") or 0.0)
                used_v = sum(float(a.get("vram_mb") or 0.0) for a in self._active.values())
                if free - used_v - self._vram_reserve < need["vram_mb"]:
                    return "等待空闲显存"
        return ""

    # ------------------------------------------------------------------
    # 提交/启动
    # ------------------------------------------------------------------
    def _duplicate(self, title: str, kind: str, payload: dict) -> Job | None:
        target = str(payload.get("target") or "")
        out = str(payload.get("out") or "")
        for job in self.jobs:
            if job.status not in (TS.QUEUED, TS.PAUSED, TS.RUNNING, TS.RETRYING):
                continue
            same_out = out and str(job.payload.get("out") or "") == out
            same_target = (target and str(job.payload.get("target") or "") == target
                           and job.kind == kind and job.title == title)
            if same_out or same_target:
                return job
        return None

    def _insert_queue(self, job_id: str, priority: int = 0) -> None:
        """按优先级插入队列；同优先级保持 FIFO（稳定插入）。"""
        idx = len(self._queue)
        for i, jid in enumerate(self._queue):
            other = self._find(jid)
            if other is not None and int(getattr(other, "priority", 0) or 0) < int(priority):
                idx = i
                break
        self._queue.insert(idx, job_id)

    def _new_job(self, title: str, kind: str, payload: dict, opts: JobOptions,
                 scene_id: str, duplicate: bool = True, priority: int = 0) -> Job:
        if duplicate:
            old = self._duplicate(title, kind, payload)
            if old:
                raise RuntimeError(f"同一任务已在队列中：{old.title}（{old.status}）")
        job = Job(id=f"job_{uuid.uuid4().hex[:6]}", title=title, kind=kind,
                  scene_id=scene_id, status=TS.QUEUED, started=_now(),
                  message="等待调度", payload=dict(payload),
                  priority=int(priority or 0),
                  # v6.3.2：统一任务中心关联（项目 / 镜头 / 阶段 / 引擎）
                  project_id=str(payload.get("project_id") or ""),
                  project_path=str(payload.get("project") or ""),
                  shot_ids=[str(x) for x in (payload.get("shot_ids") or [])],
                  stage=str(payload.get("stage") or ""),
                  engine=str(payload.get("engine") or ""))
        self.jobs.append(job)
        self._opts[job.id] = opts
        self._insert_queue(job.id, job.priority)
        self._record_history(job, "任务已提交，进入队列")
        return job

    def _record_history(self, job: Job, note: str = "") -> None:
        """给任务追加一条状态历史（有界，随任务一起持久化）。"""
        job.history.append({"time": _now(), "status": job.status,
                            "message": redact_secrets(str(note or job.message or ""))[:200]})
        if len(job.history) > 50:
            del job.history[:25]

    def job_duration(self, job_id: str) -> float:
        """任务耗时（秒）：运行中按当前时刻计算，已结束返回记录值。"""
        job = self._find(job_id)
        if job is None:
            return 0.0
        if job.id in self._active:
            t0 = self._t0.get(job.id) or job.started_ts
            return round(max(0.0, time.time() - t0), 1) if t0 else 0.0
        return round(float(job.duration or 0.0), 1)

    def _wire_worker(self, job: Job, worker) -> None:
        worker.tick.connect(self._on_tick)
        worker.done.connect(self._on_done)
        worker.fail.connect(self._on_fail)
        self._workers[job.id] = worker

    def submit(self, title: str, kind: str, payload: dict, opts: JobOptions,
               scene_id: str = "", priority: int = 0) -> Job:
        job = self._new_job(title, kind, payload, opts, scene_id, priority=priority)
        self._wire_worker(job, self._worker_factory(job, opts))
        self._queue_start(job)
        return job

    def submit_task(self, title: str, kind: str, payload: dict, opts: JobOptions,
                    launcher, scene_id: str = "", priority: int = 0) -> Job:
        """外部执行器（AI 一键处理、续跑）走同一队列。

        launcher(job) 必须返回带 ``tick/done/fail/start/cancel/isRunning`` 的对象。
        真正的任务在轮到它时才创建，避免并发占用模型。
        """
        job = self._new_job(title, kind, payload, opts, scene_id, priority=priority)
        self._launchers[job.id] = launcher
        self._queue_start(job)
        return job

    # ------------------------------------------------------------------
    # 暂停 / 恢复 / 优先级（v6.3.0）
    # ------------------------------------------------------------------
    def pause(self, job_id: str) -> bool:
        """暂停**排队中**的任务；正在运行的任务不做抢占式暂停（返回 False）。"""
        if job_id not in self._queue:
            job = self._find(job_id)
            if job is not None and TS.is_active(job.status):
                job.message = "运行中的任务不支持暂停，请使用取消或在任务结束后重试"
                self.changed.emit()
            return False
        self._queue.remove(job_id)
        job = self._find(job_id)
        if job is None:
            return False
        job.status = TS.PAUSED
        job.message = "已暂停，可在任务页继续"
        self._record_history(job, "排队中被暂停")
        self.log.emit(f"暂停任务 {job.title}")
        self._refresh_queue()
        self._persist(force=True)
        self.changed.emit()
        return True

    def resume(self, job_id: str) -> bool:
        """恢复已暂停的任务，并按原优先级重新入队。"""
        job = self._find(job_id)
        if job is None or TS.normalize(job.status) != TS.PAUSED:
            return False
        job.status = TS.QUEUED
        job.message = "等待调度"
        if job_id not in self._queue:
            self._insert_queue(job_id, int(getattr(job, "priority", 0) or 0))
        self._record_history(job, "已恢复排队")
        self.log.emit(f"恢复任务 {job.title}")
        self._queue_start(job)
        return True

    def prioritize(self, job_id: str, priority: int) -> bool:
        """调整排队任务的优先级并重新排序（运行中的任务只改记录不改顺序）。"""
        job = self._find(job_id)
        if job is None:
            return False
        job.priority = int(priority or 0)
        if job_id in self._queue:
            self._queue.remove(job_id)
            self._insert_queue(job_id, job.priority)
        self._record_history(job, f"优先级调整为 {job.priority}")
        self._refresh_queue()
        self._persist(force=True)
        self.changed.emit()
        return True

    def _queue_start(self, job: Job) -> None:
        self._refresh_queue()
        self.changed.emit()
        self._persist(force=True)
        self._pump()

    def _launch(self, job: Job) -> None:
        factory = self._launchers.get(job.id)
        if factory:
            worker = factory(job)
        else:
            opts = self._opts.get(job.id) or JobOptions()
            worker = self._worker_factory(job, opts)
        self._wire_worker(job, worker)
        need = self._need(job)
        job.status = TS.RUNNING
        job.message = "初始化"
        now = time.time()
        job.started_ts = now
        job.started = job.started or _now()
        self._active[job.id] = {**need, "started": now}
        self._t0[job.id] = now
        self._record_history(job, "开始执行")
        self._workers[job.id].start()
        self.log.emit(f"[{job.started}] 开始任务：{job.title}（单任务串行，"
                      f"队列 {len(self._queue)}）")
        self._persist(force=True)

    def _pump(self) -> None:
        if self._vram_pressure:
            self._refresh_queue()
            return
        # 严格队首：不同时启动，也不跳过队首去拿更小的任务
        if self._active or not self._queue:
            self._refresh_queue()
            return
        jid = self._queue[0]
        job = self._find(jid)
        if not job or job.status != TS.QUEUED:
            self._refresh_queue()
            return
        snap = self._probe()
        if self._fits(self._need(job), snap):
            self._queue.pop(0)
            self._launch(job)
        self._refresh_queue()
        self.changed.emit()

    # ------------------------------------------------------------------
    # 队列/ETA
    # ------------------------------------------------------------------
    def _avg_seconds(self, kind: str) -> float:
        base = "video" if kind == "ai_video" else "image" if kind == "ai_image" else kind
        hist = self._durations.get(base, [])
        return sum(hist) / len(hist) if hist else 0.0

    def _remaining(self, job: Job | None) -> float:
        if job is None:
            return 0.0
        avg = self._avg_seconds(job.kind)
        return max(0.0, avg * (1.0 - job.progress / 100.0))

    def _eta(self, pos: int) -> int:
        """串行 ETA：当前任务剩余 + 前面排队任务的历史平均耗时。"""
        wait = sum(self._remaining(self._find(jid)) for jid in self._active)
        for jid in self._queue[:max(0, pos - 1)]:
            q = self._find(jid)
            if q:
                wait += max(self._avg_seconds(q.kind), 1.0)
        if wait <= 0:
            return 0
        return max(1, int(wait))

    def job_eta(self, job_id: str) -> int:
        """指定任务的预计剩余秒数（处理中=当前剩余，排队中=前面任务累计）。

        非排队/处理中的任务返回 0，UI 据此显示“—”。估算基于历史平均耗时，
        仅作排队参考，不影响调度顺序。
        """
        job = self._find(job_id)
        if job is None:
            return 0
        if job.id in self._active:
            return self._eta(0)
        if job.id in self._queue:
            return self._eta(self._queue.index(job.id) + 1)
        return 0

    def _refresh_queue(self) -> None:
        snap = None
        for i, jid in enumerate(self._queue, 1):
            job = self._find(jid)
            if not job or job.status != TS.QUEUED:
                continue
            if snap is None:
                snap = self._probe()
            reason = self._queue_reason(job, snap)
            if reason:
                job.message = f"排队第 {i} 位 · {reason}"
            else:
                eta = self._eta(i)
                prefix = "等待前一个任务结束" if self._active else "即将开始"
                job.message = (f"排队第 {i} 位 · {prefix}，预计等待约 {eta}s"
                               if eta else f"排队第 {i} 位 · {prefix}")
        self.changed.emit()

    # ------------------------------------------------------------------
    # 持久化/恢复
    # ------------------------------------------------------------------
    def _restore(self) -> None:
        rows = self._state.load() if self._state else []
        for row in rows:
            try:
                job, opts = job_from_record(row)
            except Exception as exc:
                if self._state:
                    self._state.mark_load_error(
                        f"至少一条任务记录无法解析：{type(exc).__name__}: {exc}")
                note_swallowed("app/core/job_scheduler.py:JobScheduler._restore", exc,
                               level="warning")
                continue
            if not job.id:
                continue
            if job.status in (TS.RUNNING, TS.RETRYING, TS.QUEUED, TS.PAUSED):
                job.status = TS.INTERRUPTED
                job.message = "上次程序退出时未完成；可在任务页点“重试”"
                self._record_history(job, "上次程序退出时未完成，标记为已中断")
            if job.status in (TS.RUNNING, TS.RETRYING, TS.QUEUED, TS.PAUSED,
                              TS.INTERRUPTED):
                job.progress = min(job.progress, 0)
            self.jobs.append(job)
            self._opts[job.id] = opts
        self._persist(force=True)

    def _persist(self, force: bool = False) -> None:
        if not self._state:
            return
        now = time.time()
        if not force and now - self._last_persist < 1.0:
            return
        self._last_persist = now
        if not self._state.save(self.jobs, self._opts):
            self.log.emit("任务状态保存失败；上次成功保存的状态文件保持不变")

    def retry(self, job_id: str, patch: dict | None = None) -> bool:
        """把失败/中断任务按其原顺序回到队尾；不重复执行正在跑的任务。"""
        job = self._find(job_id)
        if not job or not TS.is_retryable(job.status):
            return False
        # 重试前清理可能残留的 worker 引用；launcher/opts 仍需保留用于重新启动
        self._workers.pop(job_id, None)
        job.payload.update(patch or {})
        job.status = TS.QUEUED
        job.progress = 0
        job.error = ""
        job.message = "等待重新执行"
        job.finished = ""
        job.retries = int(getattr(job, "retries", 0) or 0) + 1
        self._record_history(job, f"重新加入队列（第 {job.retries} 次重试）")
        if job_id not in self._queue:
            self._insert_queue(job_id, int(getattr(job, "priority", 0) or 0))
        self._queue_start(job)
        return True

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def _find(self, job_id: str) -> Job | None:
        return next((j for j in self.jobs if j.id == job_id), None)

    def running(self) -> list[Job]:
        return [j for j in self.jobs
                if TS.is_active(j.status) or TS.is_pending(j.status)]

    def _finish(self, job: Job) -> None:
        took = time.time() - self._t0.pop(job.id, time.time())
        self._durations.setdefault(self._need(job)["kind"], []).append(took)
        job.duration = round(max(0.0, took), 2)
        job.finished_ts = time.time()
        job.finished = job.finished or _now()
        self._active.pop(job.id, None)
        worker = self._workers.pop(job.id, None)
        if worker is not None:
            # 先请求线程退出，再等待结束，最后删除对象，避免
            # “QThread: Destroyed while thread is still running”（0xC0000409）。
            # 注意：外部测试用替身 worker 可能没有 quit/wait/deleteLater，缺哪个跳哪个。
            actions: list[tuple[object, str]] = []
            quit_fn = getattr(worker, "quit", None)
            if callable(quit_fn):
                actions.append((quit_fn, "quit"))
            wait_fn = getattr(worker, "wait", None)
            if callable(wait_fn):
                actions.append((lambda fn=wait_fn: fn(3000), "wait"))
            delete_fn = getattr(worker, "deleteLater", None)
            if callable(delete_fn):
                actions.append((delete_fn, "deleteLater"))
            for action, label in actions:
                try:
                    action()
                except Exception as exc:
                    # 清理失败不能掩盖任务结果，但必须留一条可追踪日志
                    self.log.emit(f"释放任务线程 {label} 失败：{type(exc).__name__}: {exc}")
        # 完成任务不再需要执行器与参数引用，立即释放，避免长会话内存累积；
        # 失败/取消/中断保留 launcher + opts，供 retry() 重新走同一队列
        # （AI 任务依赖 launcher 重建 worker，提前释放会导致重试走错执行器）。
        if job.status == TS.DONE:
            self._launchers.pop(job.id, None)
            self._opts.pop(job.id, None)
        released, freed = maybe_release_engine()
        if released:
            self.log.emit(f"内存偏低，任务间已释放 {freed} 个引擎会话")
        self._persist(force=True)
        self._pump()
        self.changed.emit()

    def _on_tick(self, job_id: str, pct: int, msg: str) -> None:
        job = self._find(job_id)
        if job:
            job.progress, job.message = pct, msg
            if job.kind == "ai_workbench":
                job.stage = str(msg)[:80]
            self._refresh_queue()
            self._persist()
            self.changed.emit()

    def _on_done(self, job_id: str, result: dict) -> None:
        job = self._find(job_id)
        if job is not None and job.kind == "ai_workbench":
            # Defense in depth at the queue boundary: a worker may not report
            # DONE merely because its Python method returned. Require verified
            # delivery, a real decodable output, and the matching report file.
            output = str(result.get("output") or "")
            report_path = str(result.get("report") or "")
            try:
                from .media import probe

                output_ok = bool(output and Path(output).is_file()
                                 and Path(output).stat().st_size > 0
                                 and probe(output) is not None)
            except Exception as exc:
                output_ok = False
                output_error = f"{type(exc).__name__}: {exc}"
            else:
                output_error = "文件缺失、为空或无法解码"
            report_ok = False
            report_error = "报告缺失或交付状态未验证"
            if report_path:
                try:
                    report = json.loads(Path(report_path).read_text("utf-8"))
                    report_ok = bool(Path(report_path).is_file()
                                     and report.get("delivery", {}).get("verified"))
                    if not report_ok:
                        report_error = "报告中没有 verified=true 的最终交付状态"
                except Exception as exc:
                    report_error = f"报告读取/解析失败：{type(exc).__name__}: {exc}"
            if not bool(result.get("delivered")) or not output_ok or not report_ok:
                reasons = []
                if not result.get("delivered"):
                    reasons.append("工作台未报告交付校验通过")
                if not output_ok:
                    reasons.append(f"输出校验失败：{output_error}")
                if not report_ok:
                    reasons.append(report_error)
                self._on_fail(job_id, "工作台任务拒绝标记完成：" + "；".join(reasons))
                return
        if job:
            job.status = TS.DONE
            job.progress = 100
            job.output = result.get("output", "")
            job.note = result.get("note", "")
            job.message = result.get("resolution", "") or "完成"
            job.finished = _now()
            job.payload["_result"] = {k: v for k, v in result.items()
                                      if k in ("kind", "frames", "resolution", "seconds",
                                               "quality", "note", "output",
                                               "shots", "shot_stats",
                                               "checkpoint_note", "task",
                                               "project_id", "project", "report",
                                               "delivered")}
            if job.kind == "ai_workbench":
                job.stage = "已完成"
            self._record_history(job, "任务完成")
            self.log.emit(f"[{job.finished}] 完成 {job.title} → {Path(job.output).name}")
            self._finish(job)
        self.changed.emit()
        # 任务完成后按需清理中间产物：后台线程执行，不阻塞主线程与任务队列
        try:
            if bool(settings.get("artifacts_clean", True)):
                import threading

                days = int(settings.get("artifacts_clean_days", 7) or 7)

                def _clean_after_job() -> None:
                    from . import cache
                    try:
                        cache.clean_artifacts(days=days)
                    except Exception as exc:  # 后台清理失败：记录原因，不影响任务结果
                        self._cleanup_errors.append(
                            f"{time.strftime('%H:%M:%S')} 清理中间产物失败：{exc}")
                        if len(self._cleanup_errors) > 20:
                            del self._cleanup_errors[:10]

                threading.Thread(target=_clean_after_job, daemon=True).start()
        except Exception as exc:
            self._cleanup_errors.append(f"{time.strftime('%H:%M:%S')} 启动清理线程失败：{exc}")

    def _on_fail(self, job_id: str, err: str) -> None:
        job = self._find(job_id)
        if job:
            err = redact_secrets(err)
            job.status = TS.CANCELLED if "取消" in err else TS.FAILED
            job.error = err
            job.message = err
            job.finished = _now()
            self._record_history(job, f"任务结束：{job.status}")
            self.log.emit(f"[{job.finished}] {job.status} {job.title}：{err}")
            self._finish(job)
        self.changed.emit()

    def cancel(self, job_id: str) -> None:
        if job_id in self._queue:
            self._queue.remove(job_id)
            job = self._find(job_id)
            if job:
                job.status = TS.CANCELLED
                job.message = "在排队时被取消"
                job.finished = _now()
                job.finished_ts = time.time()
                self._record_history(job, "排队时被取消")
            self.log.emit(f"取消排队任务 {job_id}")
            self._refresh_queue()
            self._persist(force=True)
            self.changed.emit()
            return
        job = self._find(job_id)
        if job is not None and TS.normalize(job.status) == TS.PAUSED:
            # 已暂停的任务不在队列里，直接标记取消
            job.status = TS.CANCELLED
            job.message = "在暂停状态下被取消"
            job.finished = _now()
            job.finished_ts = time.time()
            self._record_history(job, "暂停状态下被取消")
            self.log.emit(f"取消暂停任务 {job.title}")
            self._persist(force=True)
            self.changed.emit()
            return
        w = self._workers.get(job_id)
        if w and w.isRunning():
            w.cancel()
            job = self._find(job_id)
            if job:
                job.message = "取消请求已提交，当前可中断步骤结束后停止"
            self.log.emit(f"请求取消任务 {job_id}")
            self.changed.emit()

    # ------------------------------------------------------------------
    # 显存探针/配置
    # ------------------------------------------------------------------
    def _on_vram(self, status: dict) -> None:
        self._vram = dict(status)
        pressure = bool(status.get("available") and status.get("pressure"))
        if pressure != self._vram_pressure:
            self._vram_pressure = pressure
            self.log.emit("显存紧张，暂停启动新任务" if pressure
                          else "显存恢复，继续调度排队任务")
        if not pressure and self._queue:
            self.resource_changed.emit()

    def reconfigure(self) -> None:
        """并发数固定为 1；只允许调整显存预留。"""
        self._max_concurrent = MAX_CONCURRENT
        self._vram_reserve = float(settings.get("vram_reserve_mb", 512))
        self._monitor.reserve_mb = self._vram_reserve
        self._pump()

    def health(self) -> dict:
        vram = self._vram or (self._probe().get("vram") or {})
        return {"max_concurrent": self._max_concurrent,
                "active": len(self._active), "queued": len(self._queue),
                "paused": sum(1 for j in self.jobs
                              if TS.normalize(j.status) == TS.PAUSED),
                "interrupted": sum(1 for j in self.jobs if j.status == TS.INTERRUPTED),
                "serial": True,
                "vram": vram, "pressure": self._vram_pressure,
                "reserve_mb": self._vram_reserve,
                "monitor": self._monitor.status()}

    def queue_message(self, job_id: str) -> str:
        job = self._find(job_id)
        return job.message if job else ""

    def shutdown(self) -> None:
        self._persist(force=True)
        self._monitor.stop()
        # 关窗/退出时仍在运行的 worker 先请求取消再等待结束，避免 QThread
        # 在仍运行时被销毁（QThread: Destroyed while thread is still running）。
        workers = list(self._workers.values())
        for w in workers:
            try:
                if hasattr(w, "cancel"):
                    w.cancel()
            except Exception as exc:
                note_swallowed('app/core/job_scheduler.py:665 JobScheduler.shutdown', exc)
        for w in workers:
            try:
                w.quit()
            except Exception as exc:
                note_swallowed('app/core/job_scheduler.py:670 JobScheduler.shutdown', exc)
        for w in workers:
            try:
                w.wait(15000)
            except Exception as exc:
                note_swallowed('app/core/job_scheduler.py:675 JobScheduler.shutdown', exc)
