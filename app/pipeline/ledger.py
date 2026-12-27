"""任务台账：把流水线每一步的输入、输出、状态、耗时、失败原因落盘。

存在意义有三个：
1. 让“处理到哪一步、哪一步失败”可追踪，而不是只有一句总耗时；
2. 让返工能定位到具体步骤（只重跑修复/融合），而不是整条链路重来；
3. 进程中断后可以从台账判断哪些阶段已完成、产物在哪。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime

from ..core.atomic import replace_with_retry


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
        self.stages: list[dict] = []
        self.meta: dict = {}
        self._t0 = time.time()

    # ------------------------------------------------------------------
    def _record(self, name: str, attempt: int = 1) -> dict:
        rec = {"stage": name, "attempt": attempt, "status": "running",
               "started": datetime.now().strftime("%H:%M:%S"),
               "seconds": 0.0, "inputs": {}, "outputs": {}, "error": "", "note": ""}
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
        rec["note"] = note
        rec["outputs"] = {k: v for k, v in outputs.items()}
        self.save()
        return rec

    def fail(self, rec: dict, error: str) -> dict:
        rec["status"] = "failed"
        rec["seconds"] = round(time.time() - rec.get("_t", time.time()), 2)
        rec["error"] = str(error)
        self.save()
        return rec

    def skip(self, name: str, why: str) -> dict:
        rec = self._record(name)
        rec["status"] = "skipped"
        rec["seconds"] = 0.0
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
        rec["degraded"] = True
        rec["fallback"] = str(why)
        rec["note"] = str(result or why)
        self.save()
        return rec

    # ------------------------------------------------------------------
    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        data = {"task": self.task, "created": self.created,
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
                            "error": s["error"]} for s in self.stages]}

    def retries(self) -> list[dict]:
        return [s for s in self.stages if s["stage"].startswith("retry_")]

    @staticmethod
    def load(path: str) -> dict:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
