"""HCSP 落地探针 · 阶段四补充：临时补桩后验证界面/任务/项目/设置/模型中心。

⚠ 本脚本在内存中对 ImageService 打临时补丁（swap_ready），
  仅用于绕过已知 P0 阻断以继续验证其余链路；不修改任何源文件。
用法：python tools/verification/manual/landing_probe_stage4b.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
EVID = ROOT / "validation" / "evidence" / "landing_probe_2026-12-24"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def patch_image_service() -> None:
    """补上 UI 期待但 ImageService 缺失的 swap_ready()（内存补丁，不落盘）。"""
    from app.application.image_service import ImageService

    if hasattr(ImageService, "swap_ready"):
        return

    def swap_ready(self):
        st = self.status()
        ready = bool(st.get("swap_ready"))
        return {"ready": ready,
                "reason": str(st.get("reason") or st.get("detail") or ""),
                "backend": st.get("backend"), "device": st.get("device")}

    ImageService.swap_ready = swap_ready  # type: ignore[attr-defined]


def main() -> int:
    EVID.mkdir(parents=True, exist_ok=True)
    out: dict = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "note": "ImageService.swap_ready 为内存补桩，源码未改"}
    patch_image_service()

    # ---------- 1. 界面真实启动 ----------
    try:
        from PySide6.QtWidgets import QApplication, QPushButton
        from app.ui.main_window import MainWindow, NAV

        app = QApplication.instance() or QApplication([])
        t0 = time.perf_counter()
        win = MainWindow()
        win.show()
        for _ in range(3):
            app.processEvents()
        out["ui"] = {"started": True,
                     "startup_seconds": round(time.perf_counter() - t0, 2),
                     "title": win.windowTitle(),
                     "nav": [n[1] for n in NAV],
                     "stack_pages": [type(win.stack.widget(i)).__name__
                                     for i in range(win.stack.count())]}
        # 逐个导航（走真实路由）
        seen = {}
        for key, label in NAV:
            try:
                win.navigate(key)
                for _ in range(2):
                    app.processEvents()
                cur = win.stack.currentWidget()
                seen[label] = {"page": type(cur).__name__ if cur else None,
                               "buttons": len(cur.findChildren(QPushButton)) if cur else 0}
            except Exception as exc:
                seen[label] = {"error": f"{type(exc).__name__}: {exc}"}
        out["ui"]["navigate"] = seen
        print("[UI] 启动", out["ui"]["startup_seconds"], "s 标题:", out["ui"]["title"])
        print("[UI] 页面:", out["ui"]["stack_pages"])
        for k, v in seen.items():
            print(f"   {k}: {v}")
        win.close()
        app.processEvents()
    except Exception:
        out["ui"] = {"started": False, "error": traceback.format_exc()[-2000:]}
        print("[UI] 失败\n", out["ui"]["error"])

    # ---------- 2. 任务调度真实执行 ----------
    try:
        from app.core.job_scheduler import JobScheduler, JobOptions
        sch = JobScheduler(max_concurrent=1)
        ran = {}

        def job_fn(job, payload=None, progress=None, cancel=None, **kw):
            ran["args"] = sorted(kw.keys())
            if progress:
                progress(1, 2, "half")
            ran["done"] = True
            return {"ok": True}

        job = sch.submit("落地探针任务", "probe", {"n": 1}, JobOptions())
        deadline = time.time() + 30
        while time.time() < deadline:
            st = job.state if hasattr(job, "state") else getattr(job, "status", None)
            if str(st).lower() in ("done", "completed", "failed", "cancelled", "error"):
                break
            time.sleep(0.2)
        out["scheduler"] = {"job_id": getattr(job, "id", None),
                            "state": str(getattr(job, "state", None) or getattr(job, "status", None)),
                            "error": getattr(job, "error", "")}
        print("[调度器]", out["scheduler"])
    except Exception:
        out["scheduler"] = {"error": traceback.format_exc()[-1200:]}
        print("[调度器] 失败\n", out["scheduler"]["error"])

    # ---------- 3. 项目：创建 → 保存 → 重开 ----------
    try:
        from app.core.project import create_project, load_project
        prj = create_project("落地探针项目")
        ok_save = prj.save()
        p = Path(getattr(prj, "root")) / f"{prj.id}.hcsp.json" if hasattr(prj, "id") else None
        reloaded = load_project(getattr(prj, "root"))
        out["project"] = {"created": True, "save": ok_save,
                          "root": str(getattr(prj, "root", "")),
                          "reload": reloaded is not None,
                          "reload_name": getattr(reloaded, "name", None),
                          "reload_id_match": getattr(reloaded, "id", None) == getattr(prj, "id", None)}
        print("[项目]", out["project"])
    except Exception:
        out["project"] = {"error": traceback.format_exc()[-1200:]}
        print("[项目] 失败\n", out["project"]["error"])

    # ---------- 4. 设置持久化到磁盘并重读 ----------
    try:
        from app.core.settings import settings
        from app.core.paths import SETTINGS_DIR
        settings.set("probe_marker", "v1")
        settings.flush() if hasattr(settings, "flush") else None
        raw = (SETTINGS_DIR / "app.json")
        on_disk = "probe_marker" in raw.read_text(encoding="utf-8") if raw.exists() else False
        settings.set("probe_marker", None)
        out["settings"] = {"file": str(raw), "written_to_disk": on_disk,
                           "size": raw.stat().st_size if raw.exists() else 0}
        print("[设置]", out["settings"])
    except Exception:
        out["settings"] = {"error": traceback.format_exc()[-800:]}
        print("[设置] 失败\n", out["settings"]["error"])

    (EVID / "stage4b.json").write_text(json.dumps(out, ensure_ascii=False,
                                                  indent=2, default=str), encoding="utf-8")
    print(f"[证据] {EVID / 'stage4b.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
