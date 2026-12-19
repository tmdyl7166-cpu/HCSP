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
            json.dump(data, f, ensure_ascii=False, indent=2)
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
