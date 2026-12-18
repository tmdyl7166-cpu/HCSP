"""Session 生命周期自检：参数切换后旧 Session 引用必须失效，加载失败返回原帧。"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import json
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.model_manager import RuntimeConfig, manager as model_manager  # noqa: E402
from app.engines import registry  # noqa: E402

OUT = ROOT / "Cache" / "m1_regression" / "session_lifecycle.json"
RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""))


def main() -> int:
    e = registry.engine()
    if not e.prewarm():
        print("预热失败：" + (e.status.detail or e._last_error))
        return 2
    img = cv2.imread(str(ROOT / "assets" / "demo" / "target_group.jpg"))
    src = e.prepare_source(str(ROOT / "assets" / "demo" / "source_face.jpg"))
    old = model_manager.session("arcface")
    gen0 = model_manager.generation

    # 模拟运行参数切换：Manager 清空缓存，Engine 下次 ensure_loaded 必须发现代数变化
    model_manager.set_runtime_config(RuntimeConfig(
        execution_mode="parallel", intra_op_threads=4, inter_op_threads=1,
        enable_mem_pattern=False, providers=("CPUExecutionProvider",)))
    check("参数切换推进代际", model_manager.generation > gen0, str(model_manager.generation))
    check("Manager 缓存已清空", model_manager.session_count() == 0, str(model_manager.session_count()))
    check("Engine 旧引用暂存但不复用", e._sessions.get("arcface") is old, "engine cache still points old")
    ok = e.ensure_loaded()
    new = model_manager.session("arcface")
    check("ensure_loaded 重新建会话", ok and new is not old, f"old={id(old)} new={id(new)}")
    check("Engine 缓存已刷新", e._sessions.get("arcface") is new, "refreshed")

    # 加载失败时 swap 应返回原帧，不抛出中断。用受控异常模拟模型加载/推理失败。
    e._sessions.clear()
    e._manager_generation = -1
    orig_session = e._session

    def boom(*args, **kwargs):
        raise RuntimeError("selftest: simulated session load failure")

    e._session = boom
    try:
        out, n = e.swap(img, src)
        same = out is img and n == 0
    finally:
        e._session = orig_session
    check("加载失败返回原帧且不抛异常", same, f"n={n} same={out is img}")

    # 恢复默认运行参数，避免影响后续 UI 进程
    model_manager.set_runtime_config(RuntimeConfig())
    e.refresh()
    e.prewarm()
    payload = {"status": "PASS" if all(x["ok"] for x in RESULTS) else "FAIL",
               "checks": RESULTS,
               "generation_before": gen0,
               "generation_after": model_manager.generation}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
    print(f"\n结果：{sum(1 for x in RESULTS if x['ok'])}/{len(RESULTS)} 通过")
    return 0 if payload["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
