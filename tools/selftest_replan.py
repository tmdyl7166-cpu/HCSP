"""问题 2 专项自检：重规划、策略校验、GFPGAN 降级与停止条件。

只用真实图片、真实引擎；GFPGAN 缺失/崩溃用 monkeypatch 注入，不改模型文件。
"""
from __future__ import annotations

import json
import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ai import assistant, planner, policy, replanner  # noqa: E402
from app.engines import registry  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "assets" / "demo" / "source_face.jpg"
GROUP = ROOT / "assets" / "demo" / "target_group.jpg"
OUT = ROOT / "Cache" / "replan_test"
ONE = OUT / "single_face.jpg"
RESULTS: list[dict] = []


def check(name: str, ok: bool, detail="") -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def one_face() -> Path:
    ONE.parent.mkdir(parents=True, exist_ok=True)
    if ONE.exists():
        return ONE
    img = cv2.imdecode(np.fromfile(str(GROUP), dtype=np.uint8), cv2.IMREAD_COLOR)
    det = registry.get("detect_faces").run(image=img)
    boxes = [f["box"] for f in det["faces"]]
    box = max(boxes, key=lambda b: b[2] * b[3])
    x, y, w, h = [int(v) for v in box]
    pad = int(max(w, h) * 0.35)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(img.shape[1], x + w + pad), min(img.shape[0], y + h + pad)
    crop = img[y0:y1, x0:x1]
    cv2.imencode(".jpg", crop, [int(cv2.IMWRITE_JPEG_QUALITY), 95])[1].tofile(str(ONE))
    return ONE


def with_restore(plan: dict) -> dict:
    plan = dict(plan)
    plan["restore"] = True
    steps = [dict(s) for s in plan.get("steps") or []]
    steps = [s for s in steps if s.get("engine") != "restore_faces"]
    idx = next((i for i, s in enumerate(steps) if s.get("engine") == "evaluate_quality"),
               len(steps))
    steps.insert(idx, {"engine": "restore_faces", "why": "补修复",
                       "params": {"strength": 1.0, "usm": False}})
    plan["steps"] = steps
    return plan


def main() -> int:
    print("问题 2 重规划自检")
    print("-" * 56)
    target = one_face()

    prev = assistant.preview_plan(str(SRC), str(target), "自然换脸", use_ai=False)
    check("预览只返回计划不执行", prev.get("kind") == "image" and "plan" in prev
          and not prev.get("output"), prev.get("kind"))
    check("预览包含可执行步骤", any(s.get("engine") == "swap_faces"
                                    for s in prev["plan"]["steps"]), "")

    facts = replanner.FailureFacts(kind="image", attempt=1, stage="执行",
                                   reason="模拟 GFPGAN 推理崩溃", quality={})
    plan = planner.replan(facts, prev["plan"], use_ai=False)
    engines = [s.engine for s in plan.steps]
    usm = next((s.params for s in plan.steps if s.engine == "restore_faces"), {})
    check("修复失败重规划为 USM", usm.get("usm") is True, usm)
    check("重规划不再走生成式修复", plan.restore is False, plan.restore)
    check("重规划计划可执行", policy.ensure_executable(plan.steps) is None, engines)
    check("重规划经过策略层", isinstance(plan.policy, dict), plan.policy)

    # 真正跑一次：让引擎的 GFPGAN 修复抛出异常，外层应自动改计划并出图
    eng = registry.engine()
    if not eng.ensure_loaded():
        check("引擎加载", False, eng.status.detail)
        return 1
    orig = eng._restore_one

    def boom(*_a, **_k):
        raise RuntimeError("模拟 GFPGAN 推理崩溃")

    eng._restore_one = boom
    try:
        res = assistant.run_image(str(SRC), str(target), "自然换脸", str(OUT),
                                  use_ai=False, plan_override=with_restore(prev["plan"]),
                                  max_replans=2)
    finally:
        eng._restore_one = orig
    rep = Path(res.get("report") or "")
    text = rep.read_text("utf-8") if rep.exists() else ""
    check("GFPGAN 失败后仍产出图片", Path(res.get("output") or "").exists(), res.get("output"))
    # 设计变更：swap 内部把 GFPGAN 失败降级为“保留换脸结果”，不再整帧失败，
    # 因此不会触发外层重规划；但必须在报告里写明降级，避免静默变糊。
    rpl = res.get("replan") or {}
    check("修复失败不触发整轮重规划",
          isinstance(rpl, dict) and rpl.get("attempts") == 1 and not rpl.get("history"), rpl)
    check("结果标注修复失败降级", bool(res.get("degrade")) and "保留换脸结果" in res["degrade"],
          res.get("degrade"))
    check("报告标注 USM 降级建议", "降级说明" in text and "USM" in text, "")
    pipe = Path(res.get("pipeline") or "")
    pj = json.loads(pipe.read_text("utf-8")) if pipe.exists() else {}
    swap_stage = next((s for s in pj.get("stages", []) if s.get("stage") == "swap"), {})
    check("流水线记录修复失败次数",
          int((swap_stage.get("outputs") or {}).get("restore_failed") or 0) >= 1,
          swap_stage.get("outputs"))
    check("最终计划保留 GFPGAN 修复（未改 USM）",
          next((s.get("params", {}).get("usm") for s in
                (res.get("plan_doc") or {}).get("steps", [])
                if s.get("engine") == "restore_faces"), None) is False, "")

    # 连续质评不合格：第二次同动作失败后必须停，而不是无限重规划
    fail_out = ROOT / "Cache" / "replan_test_fail3"
    orig_eval = registry.get("evaluate_quality").run

    def always_fail(**_k):
        return {"verdict": "retry", "defect": "identity",
                "reason": "身份相似度偏低（测试注入）", "identity_best": 0.30,
                "identity_avg": 0.30, "sharpness": 100.0}

    registry.get("evaluate_quality")._fn = always_fail
    try:
        res2 = assistant.run_image(str(SRC), str(target), "测试连续失败", str(fail_out),
                                   use_ai=False, plan_override=prev["plan"], max_replans=2)
    finally:
        registry.get("evaluate_quality")._fn = orig_eval
    rp = Path(res2.get("report") or "")
    text2 = rp.read_text("utf-8") if rp.exists() else ""
    hist = (res2.get("replan") or {}).get("history") or []
    check("连续失败停止重规划", (res2.get("replan") or {}).get("stopped") is True, hist)
    check("同动作失败 2 次即停", len(hist) == 2 and hist[-1].get("stop_reason"),
          hist[-1].get("stop_reason") if hist else "")
    check("失败报告仍存在", rp.exists(), rp)
    check("失败报告列已尝试方案", "已尝试方案" in text2, "")
    check("失败报告列建议操作", "建议用户操作" in text2, "")

    # 策略层对带可疑字段的步骤必须拦截
    bad = {"summary": "坏计划", "steps": [
        {"engine": "swap_faces", "params": {"feather": 0.99, "shell": "rm -rf"}},
        {"engine": "evaluate_quality", "params": {"threshold": 0.45}}]}
    poor = planner._validate(bad, planner.MaterialFacts(kind="image"))
    audit = policy.validate_plan(poor)
    pol = poor.policy or {}
    check("策略层拦截命令字段", bool(pol.get("blocked") or pol.get("dropped")), pol)
    check("重规划计划复检干净", audit.clean, audit.as_dict())
    check("羽化被夹紧到安全范围",
          next((s.params.get("feather") for s in poor.steps
                if s.engine == "swap_faces"), 0) <= 0.60, "")

    passed = sum(1 for r in RESULTS if r["ok"])
    print("-" * 56)
    print(f"结果：{passed}/{len(RESULTS)} 通过")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
