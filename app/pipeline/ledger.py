"""任务台账：把流水线每一步的输入、输出、状态、耗时、失败原因落盘。

存在意义有三个：
1. 让“处理到哪一步、哪一步失败”可追踪，而不是只有一句总耗时；
2. 让返工能定位到具体步骤（只重跑修复/融合），而不是整条链路重来；
3. 进程中断后可以从台账判断哪些阶段已完成、产物在哪。
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime

from ..core.atomic import replace_with_retry


# ---------------------------------------------------------------------------
# F5：统一错误分类、重试策略与处理过程追踪（纯函数 + Ledger 落盘）
# 口径与 reports/optimization_complete_006/06_F5/ERROR_CLASSIFICATION.md 对齐。
# ---------------------------------------------------------------------------

ERROR_SPECS: dict[str, dict] = {
    "video_probe_failed": {"label": "视频探测失败", "category": "input_probe",
                           "retryable": True, "max_retries": 1, "degradable": False,
                           "backoff_s": 0.2, "action": "retry_probe"},
    "video_decode_failed": {"label": "视频解码失败", "category": "decode",
                            "retryable": True, "max_retries": 2, "degradable": True,
                            "backoff_s": 0.1, "action": "reseek_or_skip_bad_frame"},
    "image_read_failed": {"label": "图片读取失败", "category": "input_read",
                          "retryable": False, "max_retries": 0, "degradable": False,
                          "backoff_s": 0.0, "action": "fail_fast"},
    "no_face": {"label": "未检测到人脸", "category": "detection",
                "retryable": False, "max_retries": 0, "degradable": True,
                "backoff_s": 0.0, "action": "keep_original_frame"},
    "multi_face_mismatch": {"label": "多人脸不匹配目标", "category": "detection",
                            "retryable": False, "max_retries": 0, "degradable": True,
                            "backoff_s": 0.0, "action": "keep_unmatched_faces"},
    "tracking_failed": {"label": "人脸跟踪失败", "category": "tracking",
                        "retryable": True, "max_retries": 2, "degradable": True,
                        "backoff_s": 0.0, "action": "hold_box_then_redetect"},
    "identity_match_failed": {"label": "身份匹配失败", "category": "identity",
                              "retryable": False, "max_retries": 0, "degradable": True,
                              "backoff_s": 0.0, "action": "quality_retry_or_keep"},
    "model_inference_failed": {"label": "模型推理失败", "category": "inference",
                               "retryable": True, "max_retries": 2, "degradable": True,
                               "backoff_s": 0.0, "action": "retry_then_keep_stage_input"},
    "blend_failed": {"label": "融合失败", "category": "blend",
                     "retryable": True, "max_retries": 1, "degradable": True,
                     "backoff_s": 0.0, "action": "fallback_inner_swap"},
    "restore_failed": {"label": "人脸恢复失败", "category": "restore",
                       "retryable": True, "max_retries": 1, "degradable": True,
                       "backoff_s": 0.0, "action": "reduce_strength_or_keep_swap"},
    "encode_failed": {"label": "视频编码失败", "category": "encode",
                      "retryable": True, "max_retries": 1, "degradable": False,
                      "backoff_s": 0.2, "action": "fallback_codec"},
    "audio_merge_failed": {"label": "音轨合并失败", "category": "audio",
                           "retryable": True, "max_retries": 1, "degradable": True,
                           "backoff_s": 0.1, "action": "degrade_to_video_only"},
    "file_write_failed": {"label": "文件写入失败", "category": "io",
                          "retryable": True, "max_retries": 1, "degradable": False,
                          "backoff_s": 0.3, "action": "atomic_retry"},
    "user_cancelled": {"label": "用户取消", "category": "cancel",
                       "retryable": False, "max_retries": 0, "degradable": False,
                       "backoff_s": 0.0, "action": "cancel_task"},
    "resource_insufficient": {"label": "资源不足", "category": "resource",
                              "retryable": True, "max_retries": 1, "degradable": True,
                              "backoff_s": 1.0, "action": "reduce_load_retry_once"},
    "unknown": {"label": "未分类异常", "category": "unknown",
                "retryable": False, "max_retries": 0, "degradable": False,
                "backoff_s": 0.0, "action": "report_and_fail"},
}

_STAGE_CODE_HINTS: tuple[tuple[str, str], ...] = (
    ("audio_mux", "audio_merge_failed"), ("mux_audio", "audio_merge_failed"),
    ("blend", "blend_failed"), ("restore", "restore_failed"),
    ("track", "tracking_failed"), ("probe", "video_probe_failed"),
    ("decode", "video_decode_failed"), ("encode", "encode_failed"),
    ("concat", "encode_failed"), ("swap", "model_inference_failed"),
    ("write", "file_write_failed"), ("evaluate", "model_inference_failed"),
)


def classify_error(error, stage: str = "", where: str = "", code: str = "") -> str:
    """异常类型 + 消息关键词 + 阶段提示双映射到标准错误码；未识别返回 ``unknown``。"""
    if code and str(code) in ERROR_SPECS:
        return str(code)
    text = f"{type(error).__name__ if isinstance(error, BaseException) else ''} {error or ''}".lower()
    stage_s = f"{stage} {where}".lower()
    # 用户取消优先于一切关键词
    if any(k in text for k in ("cancelled", "user cancel", "用户取消", "任务取消", "主动取消")):
        return "user_cancelled"
    if (any(k in text for k in ("out of memory", "memoryerror", "显存不足",
                                "内存不足", "资源不足", "cannot allocate memory"))
            or re.search(r"\boom\b", text)):
        return "resource_insufficient"
    if any(k in text for k in ("磁盘空间", "no space left", "disk full", "write error",
                               "errno 28")):
        return "file_write_failed"
    if any(k in text for k in ("没有检测到人脸", "未检测到人脸", "没有人脸", "no face detected")):
        return "no_face"
    if any(k in text for k in ("匹配到选中的人物", "multi_face", "多人脸不匹配")):
        return "multi_face_mismatch"
    if isinstance(error, PermissionError) or any(k in text for k in (
            "原子替换失败", "replace failed", "permission", "权限不足", "access denied")):
        return "file_write_failed"
    for key, mapped in _STAGE_CODE_HINTS:
        if key in stage_s:
            return mapped
    if "ffmpeg" in text or "音轨" in text or "mux" in text:
        return "audio_merge_failed"
    if any(k in text for k in ("identity_match", "身份匹配失败", "身份相似度不足", "身份余弦低于")):
        return "identity_match_failed"
    if any(k in text for k in ("编码器不可用", "编码失败", "video write failed")):
        return "encode_failed"
    if any(k in text for k in ("打不开视频", "无法打开视频", "video probe failed")):
        return "video_probe_failed"
    if any(k in text for k in ("解码", "decode", "读取视频")):
        return "video_decode_failed"
    if any(k in text for k in ("图片读取失败", "imread")):
        return "image_read_failed"
    if any(k in text for k in ("onnx", "inference", "session", "runtimeerror", "推理")):
        return "model_inference_failed"
    return "unknown"


def error_record(code: str, stage: str, where: str, detail: str,
                 attempt: int = 1) -> dict:
    code_v = code if code in ERROR_SPECS else "unknown"
    spec = ERROR_SPECS[code_v]
    return {"code": code_v, "category": spec["category"], "stage": str(stage or ""),
            "where": str(where or stage or ""), "detail": str(detail or ""),
            "attempt": int(attempt or 1), "retryable": bool(spec["retryable"]),
            "degradable": bool(spec["degradable"]),
            "label": spec["label"]}


def retry_decision(code: str, retries_done: int = 0, *,
                   max_retries: int | None = None,
                   budget_exceeded: bool = False,
                   user_cancelled: bool = False) -> dict:
    """集中重试策略：是否重试、剩余动作、退避秒数与降级策略，绝不无限重试。"""
    code_v = code if code in ERROR_SPECS else "unknown"
    spec = ERROR_SPECS[code_v]
    limit = int(spec["max_retries"] if max_retries is None else max(0, int(max_retries)))
    done = max(0, int(retries_done or 0))
    base = {"code": code_v, "action": spec["action"], "retryable": spec["retryable"]}
    if user_cancelled or code_v == "user_cancelled":
        return {**base, "retry": False, "backoff_s": 0.0, "degrade": False,
                "reason": "用户取消，立即停止且不重试"}
    if not spec["retryable"]:
        return {**base, "retry": False, "backoff_s": 0.0, "degrade": spec["degradable"],
                "reason": f"{spec['label']}按策略直接降级/保留，不做异常重试"}
    if budget_exceeded:
        return {**base, "retry": False, "backoff_s": 0.0, "degrade": spec["degradable"],
                "reason": "已达任务重试时间预算，停止重试并进入降级/收尾"}
    if done >= limit:
        return {**base, "retry": False, "backoff_s": 0.0, "degrade": spec["degradable"],
                "reason": f"已重试 {done} 次达上限 {limit}，停止重试"}
    return {**base, "retry": True, "backoff_s": float(spec["backoff_s"]),
            "degrade": bool(spec["degradable"]) and done + 1 >= limit,
            "reason": f"{spec['label']}第 {done + 1}/{limit} 次重试（策略：{spec['action']}）"}


def append_retry_trace(retries: list, record: dict, action_key: str = "action") -> dict:
    """把一次重试追加到列表，并跨多次尝试保留该动作的首次失败原因与错误码。"""
    action = str(record.get(action_key) or record.get("action") or "")
    prior_fails = [r for r in retries
                   if str(r.get(action_key) or r.get("action") or "") == action
                   and (r.get("error") or r.get("first_error") or r.get("verdict") in ("fail", "retry"))]
    entry = dict(record)
    if prior_fails:
        first = prior_fails[0]
        entry["first_error"] = str(first.get("first_error") or first.get("error")
                                   or first.get("reason") or "")
        entry["first_error_code"] = str(first.get("first_error_code")
                                        or first.get("error_code") or "")
    elif record.get("error") or record.get("first_error"):
        entry["first_error"] = str(record.get("first_error") or record.get("error") or "")
        entry["first_error_code"] = str(record.get("first_error_code")
                                        or record.get("error_code") or "")
    retries.append(entry)
    return entry


def build_process_trace(*, task_id: str, source_material, output_file, stages: list[dict],
                        retries: list[dict] | None = None, models: dict | None = None,
                        algorithm: dict | None = None, started_iso: str = "",
                        started_ts: float | None = None,
                        frames: list[dict] | None = None,
                        summary_extra: dict | None = None,
                        final_result: str = "",
                        fusion_status=None, restore_status=None,
                        lighting_status=None) -> dict:
    """按 PROCESS_TRACE_SCHEMA 组装任务级追踪文档（保留附加状态字段）。"""
    end_ts = time.time()
    end_iso = datetime.now().isoformat(timespec="seconds")
    m = {"detection": "YuNet", "identity": "ArcFace w600k_r50",
         "swap": "inswapper_128", "restore": "GFPGAN 1.4 (ONNX)"}
    if models:
        m.update(models)
    algo = {"blend": "engine_inner_plus_outer_seam", "illumination": "lab_skin_shadow_match",
            "restore_strength": None}
    if algorithm:
        algo.update(algorithm)
    clean_stages = [{k: v for k, v in s.items() if not k.startswith("_")}
                    for s in stages]
    degraded = sum(1 for s in clean_stages if s.get("degraded"))
    failed = sum(1 for s in clean_stages if s.get("status") == "failed")
    frame_list = list(frames or [])
    sum_doc = {"frames": len(frame_list),
               "face_swaps": sum(1 for f in frame_list if f.get("swapped", 0)
                                 or f.get("blend_status") == "blended"),
               "failed_frames": sum(1 for f in frame_list if f.get("error_code")),
               "degraded_stages": degraded, "verdict": final_result or ("fail" if failed else "pass")}
    if summary_extra:
        sum_doc.update(summary_extra)
    fusion_states = {str(s.get("stage")): (s.get("outputs", {}) or {}).get("blend_mode")
                     for s in clean_stages if s.get("stage") == "blend"}
    if fusion_status is not None:
        if isinstance(fusion_status, dict):
            fusion_states = {**fusion_status, **fusion_states}
        else:
            fusion_states = {"outer_blend": fusion_status, **fusion_states}
    elif not fusion_states:
        fusion_states = {"outer_blend": None}
    return {
        "task": {"task_id": str(task_id or ""), "source_material": source_material,
                 "output_file": str(output_file or ""), "model": m, "algorithm": algo,
                 "started_at": started_iso, "ended_at": end_iso,
                 "total_seconds": round(end_ts - float(started_ts or end_ts), 3)},
        "fusion_status": fusion_states,
        "restore_status": (restore_status if restore_status is not None
                           else (summary_extra or {}).get("restore_summary", "recorded_in_stages")),
        "lighting_status": (lighting_status if lighting_status is not None
                            else algo.get("illumination")),
        "stages": clean_stages,
        "frames": frame_list,
        "retries": [dict(r) for r in (retries or [])],
        "summary": sum_doc,
    }


def _quality_number(value) -> float:
    """把 0~1 分值或质量报告统一成 0~1 浮点（缺失返回 0）。"""
    if value is None:
        return 0.0
    if isinstance(value, dict):
        value = value.get("overall", value.get("quality_overall", 0.0))
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return 0.0


class Ledger:
    def __init__(self, path: str, task: str = "") -> None:
        self.path = path
        self.task = task
        self.created = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.started_iso = datetime.now().isoformat(timespec="seconds")
        self.task_id = f"{task or 'task'}-{datetime.now().strftime('%Y%m%d%H%M%S%f')[:-3]}"
        self.finished = ""
        self.stages: list[dict] = []
        self.meta: dict = {}
        self._t0 = time.time()

    # ------------------------------------------------------------------
    def _record(self, name: str, attempt: int = 1) -> dict:
        rec = {"stage": name, "attempt": attempt, "status": "running",
               "started": datetime.now().strftime("%H:%M:%S"), "finished": "",
               "seconds": 0.0, "inputs": {}, "outputs": {}, "error": "",
               "error_code": "", "note": ""}
        rec["_t"] = time.time()
        self.stages.append(rec)
        self.save()
        return rec

    def start(self, name: str, attempt: int = 1, **inputs) -> dict:
        rec = self._record(name, attempt)
        rec["inputs"] = {k: v for k, v in inputs.items()}
        self.save()
        return rec

    def ok(self, rec: dict, note: str = "", **outputs) -> dict:
        rec["status"] = "ok"
        rec["seconds"] = round(time.time() - rec.get("_t", time.time()), 2)
        rec["finished"] = datetime.now().strftime("%H:%M:%S")
        rec["note"] = note
        rec["outputs"] = {k: v for k, v in outputs.items()}
        self.save()
        return rec

    def fail(self, rec: dict, error: str, code: str = "", where: str = "") -> dict:
        err_code = classify_error(error, rec.get("stage", ""), where, code)
        rec["status"] = "failed"
        rec["seconds"] = round(time.time() - rec.get("_t", time.time()), 2)
        rec["finished"] = datetime.now().strftime("%H:%M:%S")
        rec["error"] = str(error)
        rec["error_code"] = err_code
        rec["error_info"] = error_record(err_code, rec.get("stage", ""),
                                         where or rec.get("stage", ""),
                                         str(error), rec.get("attempt", 1))
        if not rec.get("first_error"):
            rec["first_error"] = str(error)
            rec["first_error_code"] = err_code
        self.save()
        return rec

    def skip(self, name: str, why: str) -> dict:
        rec = self._record(name)
        rec["status"] = "skipped"
        rec["seconds"] = 0.0
        rec["finished"] = datetime.now().strftime("%H:%M:%S")
        rec["note"] = why
        self.save()
        return rec

    # ---- v6.1：质量增强阶段追踪 ----
    def set_meta(self, key: str, value) -> None:
        """写入任务级元数据（如质量报告/调度计划），随台账一起落盘。"""
        self.meta[str(key)] = value
        self.save()

    def module(self, name: str, module: str = "", fallback: str = "",
               **inputs) -> dict:
        """开始一个质量增强模块阶段；记录模块名与失败回退说明。"""
        rec = self.start(name, **inputs)
        rec["module"] = str(module or name)
        rec["fallback"] = str(fallback or "")
        self.save()
        return rec

    def ok_with_quality(self, rec: dict, *, before=None, after=None,
                        note: str = "", **outputs) -> dict:
        """结束阶段并记录执行前后的质量分（0~1 分值或含 overall 的报告）。"""
        out = dict(outputs)
        if before is not None:
            value = _quality_number(before)
            rec["quality_before"] = value
            out["quality_before"] = value
        if after is not None:
            value = _quality_number(after)
            rec["quality_after"] = value
            out["quality_after"] = value
            if "quality_before" in rec:
                delta = round(value - float(rec["quality_before"]), 4)
                rec["quality_delta"] = delta
                out["quality_delta"] = delta
        return self.ok(rec, note=note, **out)

    def fallback(self, rec: dict, why: str, result: str = "") -> dict:
        """记录模块失败并已回退：阶段视为完成但标记 degraded + fallback 原因。

        不新增 ``status="fallback"`` 取值，保持台账状态集合仍为 ok/failed/skipped，
        既兼容现有阶段统计，又能从 ``degraded/fallback/note`` 看清回退路径。
        """
        rec["status"] = "ok"
        rec["seconds"] = round(time.time() - rec.get("_t", time.time()), 2)
        rec["finished"] = datetime.now().strftime("%H:%M:%S")
        rec["degraded"] = True
        rec["fallback"] = str(why)
        rec["note"] = str(result or why)
        self.save()
        return rec

    def finish_trace(self, **trace_kwargs) -> dict:
        """收尾写入任务级 process_trace 到 meta 并落盘，供报告/验收直接读取。"""
        self.finished = datetime.now().isoformat(timespec="seconds")
        trace_kwargs.setdefault("task_id", self.task_id)
        trace_kwargs.setdefault("source_material", self.meta.get("source_material", ""))
        trace_kwargs.setdefault("output_file", self.meta.get("output_file", ""))
        trace_kwargs.setdefault("started_iso", self.started_iso)
        trace_kwargs.setdefault("started_ts", self._t0)
        trace_kwargs.setdefault("stages", self.stages)
        trace_kwargs.setdefault("retries", self.retries())
        doc = build_process_trace(**trace_kwargs)
        self.meta["process_trace"] = doc
        self.save()
        return doc

    # ------------------------------------------------------------------
    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        data = {"task": self.task, "task_id": self.task_id, "created": self.created,
                "finished": self.finished or None,
                "elapsed": round(time.time() - self._t0, 2),
                "meta": self.meta,
                "stages": [{k: v for k, v in s.items() if not k.startswith("_")}
                           for s in self.stages]}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
        replace_with_retry(tmp, self.path)

    def summary(self) -> dict:
        return {"path": self.path,
                "stages": [{"stage": s["stage"], "status": s["status"],
                            "attempt": s["attempt"], "seconds": s["seconds"],
                            "error": s["error"], "error_code": s.get("error_code", ""),
                            "degraded": bool(s.get("degraded"))} for s in self.stages]}

    def retries(self) -> list[dict]:
        return [s for s in self.stages if s["stage"].startswith("retry_")]

    @staticmethod
    def load(path: str) -> dict:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
