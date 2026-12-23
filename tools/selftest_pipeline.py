"""流水线 / 定向返工 / 质量维度自测。

跑法：.venv\\Scripts\\python.exe -m tools.selftest_pipeline
"""
from __future__ import annotations

import os
os.environ.pop("HCSP_HOME", None)  # 自测固定读项目本地 Models/，不受终端残留影响

import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.ai import assistant  # noqa: E402
from app.engines import registry  # noqa: E402
from app.pipeline import Ledger  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"  -> {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def _imread(path) -> np.ndarray | None:
    return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)


def _assets() -> tuple[str, str]:
    # 优先用既有项目素材；缺失时回退到运行器现造的 Cache/demo 演示素材
    from tools.make_demo import DEMO, ensure_demo_assets

    ensure_demo_assets()
    srcs = sorted(ROOT.glob("Projects/*/sources/*/source_face*.jpg"))
    if not srcs and (DEMO / "source_face.jpg").is_file():
        srcs = [DEMO / "source_face.jpg"]
    tgts = []
    for p in sorted(ROOT.glob("Projects/*/targets/*/photo_*.jpg")):
        img = _imread(p)
        if img is not None and img.shape[1] >= 800:
            tgts.append(p)
    if not tgts:
        for p in (DEMO / "target_group.jpg",):
            img = _imread(p)
            if img is not None and img.shape[1] >= 800:
                tgts.append(p)
    vids = sorted(ROOT.glob("Projects/*/targets/*/target_video.mp4"))
    if not vids and (DEMO / "target_video.mp4").is_file():
        vids = [DEMO / "target_video.mp4"]
    if not srcs or not tgts:
        raise RuntimeError("缺少演示素材，请先跑 python -m tools.make_demo")
    return str(srcs[0]), str(tgts[0]), (str(vids[0]) if vids else "")


def test_retry_mapping() -> None:
    check("清晰度不足 → 只重跑修复", assistant._retry_action(
        {"verdict": "retry", "defect": "sharpness"}) == "restore")
    check("边缘生硬 → 只重跑融合", assistant._retry_action(
        {"verdict": "retry", "defect": "seam"}) == "blend")
    check("身份不足 → 只重跑换脸", assistant._retry_action(
        {"verdict": "retry", "defect": "identity"}) == "swap")
    check("达标 → 不再返工", assistant._retry_action({"verdict": "pass"}) == "")


def test_quality_dims(src: str, tgt: str) -> None:
    base = cv2.imdecode(np.fromfile(tgt, np.uint8), cv2.IMREAD_COLOR)
    good = assistant.run_image(src, tgt, "自然真实", str(ROOT / "Cache" / "selftest_pipe"),
                               use_ai=False, threshold_override=0.30)
    img = cv2.imdecode(np.fromfile(good["output"], np.uint8), cv2.IMREAD_COLOR)
    before = cv2.resize(base, (img.shape[1], img.shape[0]))
    q_good = registry.get("evaluate_quality").run(
        image=img, source_path=src, before=before, threshold=0.3)

    faces = registry.get("detect_faces").run(image=img)["faces"]
    f = max(faces, key=lambda x: x["area"])
    x, y, w, h = [int(round(v)) for v in f["box"]]
    sf = cv2.imdecode(np.fromfile(src, np.uint8), cv2.IMREAD_COLOR)
    # 硬贴夹具：把来源人脸框裁剪直接贴进目标最大脸框（不做羽化/色彩匹配），
    # 并模拟来源光线更亮（+25），使框内改动覆盖与边缘突变都达到产品硬贴判据。
    sbox = max(registry.get("detect_faces").run(image=sf)["faces"],
               key=lambda z: z["area"])["box"]
    sx, sy, sw, sh = [int(round(v)) for v in sbox]
    crop = cv2.resize(sf[sy:sy + sh, sx:sx + sw], (w, h))
    crop = np.clip(crop.astype(np.float32) + 25.0, 0, 255).astype(np.uint8)
    bad = before.copy()
    bad[y:y + h, x:x + w] = crop
    q_bad = registry.get("evaluate_quality").run(
        image=bad, source_path=src, before=before, threshold=0.3)

    check("正常融合输出含改动覆盖率指标",
          "blended_ratio" in q_good and q_good["blended_ratio"] is not None,
          str(q_good.get("blended_ratio")))
    check("硬贴会被边缘指标识别",
          q_bad.get("blended_ratio", 0) > 0.90 and q_bad.get("edge_stop", 0) > 0.45,
          f"ratio={q_bad.get('blended_ratio')}, stop={q_bad.get('edge_stop')}")
    check("硬贴被判为需要返工", q_bad["verdict"] != "pass", q_bad["reason"])

    # 时序：把同一张结果复制三份，其中一份在脸部加噪声，闪烁指标必须升高
    frames = [img.copy(), img.copy(), img.copy()]
    crop = frames[1][y:y + h, x:x + w].astype(np.float32)
    rng = np.random.default_rng(7)
    frames[1][y:y + h, x:x + w] = np.clip(crop + rng.normal(0, 40, crop.shape), 0, 255).astype(np.uint8)
    seq = registry.evaluate_sequence(frames, src, None, 0.30)
    check("时序质评输出完整", {"identity_min", "identity_std", "flicker"} <= set(seq), json.dumps(
        {k: seq.get(k) for k in ("identity_min", "identity_std", "flicker")}))
    check("帧间噪声会抬高闪烁值", float(seq.get("flicker") or 0) > 0,
          str(seq.get("flicker")))


def test_pipeline_and_targeted_retry(src: str, tgt: str) -> None:
    out = str(ROOT / "Cache" / "selftest_pipe")
    normal = assistant.run_image(src, tgt, "自然真实", out, use_ai=False, threshold_override=0.30)
    stages = normal["stages"]
    order = [s["stage"] for s in stages]
    check("阶段包含关键节点", {"analyze_source", "analyze_target", "plan",
                             "engine_prepare", "swap", "blend", "evaluate"} <= set(order),
          str(order))
    check("全部阶段状态可追踪", all(s.get("status") in ("ok", "skipped") for s in stages),
          str([s for s in stages if s.get("status") not in ("ok", "skipped")]))
    data = Ledger.load(normal["pipeline"])
    check("台账文件可读且含耗时", data["stages"][4]["seconds"] >= 0 and data["task"] == "image",
          str(data["stages"][4]))
    md = Path(normal["report"]).read_text(encoding="utf-8")
    check("报告写明权限边界", "权限边界" in md)
    check("报告包含流水线", "流水线" in md and "swap" in md)

    # 强制不达标：身份判定现为多因子证据，单纯抬高阈值不再触发返工；
    # 这里让质评引擎返回“身份疑似丢失”，专门验证定向返工只重跑对应步骤、结论如实保留。
    q_eng = registry.get("evaluate_quality")
    orig_run = q_eng.run

    def _forced_fail(**kwargs):
        res = dict(orig_run(**kwargs))
        res.update({"verdict": "retry", "defect": "identity",
                    "reason": "自检强制注入的身份不达标"})
        return res

    q_eng.run = _forced_fail
    try:
        forced = assistant.run_image(src, tgt, "换脸", out, use_ai=False, max_replans=0)
    finally:
        q_eng.run = orig_run
    retry_stages = [s for s in forced["stages"] if s["stage"].startswith("retry_")]
    base_stages = [s for s in forced["stages"] if not s["stage"].startswith("retry_")]
    check("强制不达标会触发定向返工", len(retry_stages) == 1, str(retry_stages))
    check("返工只重跑一步", retry_stages and retry_stages[0]["stage"] == "retry_swap",
          str([s["stage"] for s in retry_stages]))
    check("基础阶段没有被重复执行",
          len([s for s in base_stages if s["stage"] == "analyze_source"]) == 1
          and len([s for s in base_stages if s["stage"] == "swap"]) == 1, str(
              [s["stage"] for s in base_stages]))
    check("返工次数有上限", forced["attempts"] <= 3, str(forced["attempts"]))
    check("不达标结论如实保留", forced["quality"]["verdict"] in {"retry", "fail"},
          forced["quality"]["verdict"])


def test_video_ledger(src: str, video: str) -> None:
    if not video:
        print("SKIP  没有演示视频")
        return
    res = assistant.run_video(src, video, "自然真实", str(ROOT / "Cache" / "selftest_pipe"),
                              use_ai=False, max_frames=4, threshold_override=0.30)
    order = [s["stage"] for s in res["stages"]]
    check("视频阶段包含处理与逐帧质评", {"process", "evaluate"} <= set(order), str(order))
    check("视频质量含时序指标", "flicker" in res["quality"] and "identity_min" in res["quality"],
          json.dumps({k: res["quality"].get(k) for k in ("identity_min", "identity_std", "flicker")}))
    check("视频输出真实存在", Path(res["output"]).exists() and Path(res["output"]).stat().st_size > 1000,
          str(res["output"]))


def main() -> int:
    src, tgt, video = _assets()
    print(f"素材：{Path(src).name} / {Path(tgt).name} / {Path(video).name if video else '无视频'}\n")
    test_retry_mapping()
    print()
    test_quality_dims(src, tgt)
    print()
    test_pipeline_and_targeted_retry(src, tgt)
    print()
    test_video_ledger(src, video)
    print()
    if FAILS:
        print(f"{len(FAILS)} 项失败：" + "、".join(FAILS))
        return 1
    print("流水线 / 定向返工 / 质量维度自测全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
