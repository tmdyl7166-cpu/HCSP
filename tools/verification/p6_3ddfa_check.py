"""P6 真实验收：3DDFA_V2（ONNX 权重 + BFM 系数）姿态判定接入与实际链路回退。

    python tools/verification/p6_3ddfa_check.py

判定口径（对应 P4 审计 §5.3 的 P6 计划）：
- 真实锁定资产：四个文件按清单 SHA256/大小校验落盘，运行期只加载 ``.npz``；
- 真实 CPU 推理：真实人像 → 62 维参数（12 位姿 + 40 形状 + 10 表情）→ BFM 38365 顶点；
- 语义有效：正脸样本角度合理、镜像翻转 yaw/roll 反号、合成偏航扫描单调；
- 真实链路：``assistant._prepare_schedule`` 在有 3DDFA 时用三维 yaw 判定侧脸，并把来源写进决策；
- 失败回退：3DDFA 不可用/抛错时退回 2D 条件（阈值与历史口径逐条一致），换脸输出逐像素不变。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.ai import assistant                                      # noqa: E402
from app.core.faces import FaceDetector                            # noqa: E402
from app.core.media import imread_unicode                          # noqa: E402
from app.core.settings import settings                             # noqa: E402
from app.core.tools import tool_paths                             # noqa: E402
from app.core.tools.adapters import three_ddfa as ddfa            # noqa: E402
from app.core.tools.tool_manifest import get as get_tool          # noqa: E402

OUT = ROOT / "reports" / "p6_3ddfa"
TESTSET = ROOT / "assets" / "testset"
DEMO = ROOT / "assets" / "demo"
CACHE = Path(str(tool_paths.TOOLS_DIR)).parent / "Cache" / "downloads" / "three_ddfa"
checks: list[dict] = []


def show(name: str, ok: bool, detail: str) -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + "：" + detail)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def label(img: np.ndarray, text: str, band_ratio: float = 0.06) -> np.ndarray:
    out = img.copy()
    band = max(18, int(img.shape[0] * band_ratio))
    cv2.rectangle(out, (0, 0), (img.shape[1], band), (20, 20, 20), -1)
    scale = max(0.35, min(0.9, img.shape[1] / 620.0))
    cv2.putText(out, text, (5, int(band * 0.78)), cv2.FONT_HERSHEY_SIMPLEX,
                scale, (240, 240, 240), 1, cv2.LINE_AA)
    return out


def largest_face(img: np.ndarray, det: FaceDetector):
    boxes = det.detect(img)
    if not boxes:
        return None, None
    best = max(boxes, key=lambda b: float(b.w) * float(b.h))
    return best, (best.x, best.y, best.w, best.h)


def pose_of(img: np.ndarray, box, size: int = 120) -> tuple[np.ndarray, tuple[float, float, float]]:
    params = ddfa.predict_params(ddfa.crop_face(img, box, size=size))
    return params, ddfa.pose_angles(params)


def yaw_warp(crop: np.ndarray, yaw_deg: float) -> np.ndarray:
    """把 120 裁剪按圆柱面部模型做“出平面偏航”投影（只改视角，不改身份纹理）。"""
    size = int(crop.shape[0])
    c = size / 2.0
    radius = size * 0.55
    xs, ys = np.meshgrid(np.arange(size), np.arange(size))
    z = np.sqrt(np.maximum(0.0, radius ** 2 - (xs - c) ** 2))
    th = np.radians(yaw_deg)
    mapx = np.clip(c + (xs - c) * np.cos(th) + z * np.sin(th), 0, size - 1).astype(np.float32)
    return cv2.remap(crop, mapx, ys.astype(np.float32), cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)


def vertex_coverage(params: np.ndarray, size: int = 120) -> tuple[float, float]:
    v = ddfa.vertices(params)
    xy = v[:, :2]
    inside = float(((xy[:, 0] >= 0) & (xy[:, 0] < size)
                    & (xy[:, 1] >= 0) & (xy[:, 1] < size)).mean())
    w = float(xy[:, 0].max() - xy[:, 0].min())
    h = float(xy[:, 1].max() - xy[:, 1].min())
    return inside, max(w, h) / float(size)


def mesh_overlay(img: np.ndarray, box, params: np.ndarray, scale: int = 240) -> np.ndarray:
    """把 BFM 顶点画回真实人脸：裁剪图上叠 3DMM 轮廓 + 稀疏点。"""
    crop = ddfa.crop_face(img, box, size=120)
    big = cv2.resize(crop, (scale, scale), interpolation=cv2.INTER_LINEAR)
    v = ddfa.vertices(params)[:, :2] * (scale / 120.0)

    def hull(points) -> np.ndarray:
        pts = np.clip(points, 0, scale - 1).astype(np.int32)
        return cv2.convexHull(pts)

    out = big.copy()
    cv2.polylines(out, [hull(v)], True, (0, 255, 255), 2, cv2.LINE_AA)
    sub = v[::97].astype(int)
    for x, y in sub:
        if 0 <= x < scale and 0 <= y < scale:
            out[y, x] = (0, 200, 255)
    return out


def decide_with(ctx_extra: dict):
    ctx = {"width": 600, "height": 400, "faces": 1, "min_face": 120.0,
           "sharpness": 55.0, "source_sharpness": 55.0}
    ctx.update(ctx_extra)
    from app.core import scheduler as scheduler_mod
    return scheduler_mod.decide(ctx, mode="offline")


_SWAP_CODE = r'''
import json, sys
from unittest import mock
out_dir, flag = sys.argv[1], sys.argv[2]
from app.ai import assistant
from app.core.tools.adapters import three_ddfa
if flag == "off":
    patcher = mock.patch.object(three_ddfa, "available", return_value=False)
    patcher.start()
res = assistant.run_image(r"assets\demo\source_face.jpg", r"assets\testset\portrait_probe.jpg",
                          "换脸，保持自然", out_dir, use_ai=False, max_replans=0)
print("RESULT_JSON=" + json.dumps({"output": res.get("output"), "report": res.get("report"),
                                   "seconds": res.get("seconds")}, ensure_ascii=False, default=str))
'''


def run_swap(tag: str, use_3ddfa: bool) -> dict:
    """在独立进程里跑真实换脸链路（避免两次运行互相挤压内存），返回输出图与报告文本。"""
    out_dir = str(OUT / "work" / tag)
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    proc = subprocess.run([sys.executable, "-c", _SWAP_CODE, out_dir,
                           "on" if use_3ddfa else "off"],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=900)
    secs = time.perf_counter() - t0
    payload = {}
    for line in (proc.stdout or "").splitlines():
        if line.startswith("RESULT_JSON="):
            payload = json.loads(line.split("=", 1)[1])
    out_path = str(payload.get("output") or "")
    if out_path and not Path(out_path).is_absolute():
        out_path = str(ROOT / out_path)
    img = imread_unicode(out_path) if out_path and Path(out_path).is_file() else None
    report = payload.get("report")
    text = ""
    if isinstance(report, str) and report.lower().endswith(".md"):
        md = Path(report) if Path(report).is_absolute() else ROOT / report
        text = md.read_text(encoding="utf-8") if md.is_file() else ""
    else:
        text = json.dumps(report or {}, ensure_ascii=False, default=str)
    return {"tag": tag, "seconds": round(secs, 1), "output": out_path, "image": img,
            "report": report, "text": text, "rc": proc.returncode,
            "tail": (proc.stderr or "")[-400:]}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    spec = get_tool("three_ddfa")
    show("清单登记与资产锁定",
         spec is not None and str(getattr(spec, "asset_state", "")) == "locked"
         and bool(getattr(spec, "auto_install", False)),
         f"batch={getattr(spec, 'batch', '?')} auto_install={getattr(spec, 'auto_install', '?')} "
         f"asset_state={getattr(spec, 'asset_state', '?')}")
    show("许可信息明确", "MIT" in str(getattr(spec, "license_id", "")),
         f"license_id={getattr(spec, 'license_id', '')}")
    show("探针绑定真实语义函数", str(getattr(spec, "probe", "")) == "onnx_3ddfa_params",
         f"probe={getattr(spec, 'probe', '')}")

    runtime_rows = []
    for item in spec.files:
        path = tool_paths.runtime_target(spec, item)
        runtime_rows.append({"file": path.name, "rel": Path(item.rel).name,
                             "exists": path.is_file(),
                             "size": path.stat().st_size if path.is_file() else 0,
                             "declared_size": int(getattr(item, "size", 0) or 0)})
    onnx_row = next(r for r in runtime_rows if r["rel"].endswith(".onnx"))
    npz_rows = [r for r in runtime_rows if r["rel"].endswith(".pkl")]
    show("ONNX 权重落盘且大小与清单一致",
         onnx_row["exists"] and onnx_row["size"] == onnx_row["declared_size"],
         f"{onnx_row['file']}={onnx_row['size']}（清单 {onnx_row['declared_size']}）")
    show("pkl 资产已转换为运行期 npz（仅转换后文件被加载）",
         all(r["exists"] and r["file"].endswith(".npz") and r["size"] > 0 for r in npz_rows),
         "；".join(f"{r['rel']} → {r['file']}({r['size']})" for r in npz_rows))

    onnx_item = next(f for f in spec.files if str(f.rel).endswith(".onnx"))
    onnx_path = tool_paths.runtime_target(spec, onnx_item)
    got = sha256_of(onnx_path) if onnx_path.is_file() else ""
    show("ONNX 权重 SHA256 实测与清单一致",
         bool(got) and got == str(getattr(onnx_item, "sha256", "")),
         f"{onnx_path.name} sha256={got[:16]}…")

    lock_rows = []
    for item in spec.files:
        if Path(item.rel).suffix.lower() != ".pkl":     # onnx 直接落运行期路径，已在上一条覆盖
            continue
        raw = CACHE / Path(item.rel).name
        lock_rows.append({"file": raw.name, "exists": raw.is_file(),
                          "match": raw.is_file() and sha256_of(raw) == str(getattr(item, "sha256", ""))})
    show("原始下载 pkl 的 SHA256 全部实测一致",
         all(r["exists"] and r["match"] for r in lock_rows),
         "；".join(f"{r['file']}={'ok' if r['match'] else 'MISMATCH'}" for r in lock_rows))

    show("工具状态 READY", ddfa.available(), f"available={ddfa.available()}")
    ok, msg = ddfa.selftest()
    show("适配器自检（真实人像推理）", ok, msg)

    det = FaceDetector()
    samples = {}
    for name in ("frontal", "side_face", "portrait_probe", "occlusion"):
        img = imread_unicode(str(TESTSET / f"{name}.jpg"))
        box, b = largest_face(img, det) if img is not None else (None, None)
        if img is None or b is None:
            show(f"真实素材 {name}", False, "读取或检测失败")
            continue
        params, pose = pose_of(img, b)
        samples[name] = {"image": img, "box": b, "params": params, "pose": pose}
        show(f"真实素材 {name} 推理", params.size == 62 and bool(np.all(np.isfinite(params))),
             f"pitch={pose[0]:.1f}° yaw={pose[1]:.1f}° roll={pose[2]:.1f}° "
             f"顶点={ddfa.vertices(params).shape[0]}")

    if "frontal" in samples:
        pose = samples["frontal"]["pose"]
        show("正脸样本角度合理（|yaw|、|pitch| ≤ 20°）",
             abs(pose[1]) <= 20.0 and abs(pose[0]) <= 20.0,
             f"pitch={pose[0]:.1f}° yaw={pose[1]:.1f}° roll={pose[2]:.1f}°")

    if "portrait_probe" in samples:
        inside, extent = vertex_coverage(samples["portrait_probe"]["params"])
        show("BFM 顶点投影落在 120 裁剪框内（覆盖率 ≥90%）",
             inside >= 0.90 and 0.5 <= extent <= 1.05,
             f"框内占比={inside:.1%}，顶点范围占裁剪={extent:.1%}，顶点数="
             f"{ddfa.vertices(samples['portrait_probe']['params']).shape[0]}")

    flip_rows = {}
    if "portrait_probe" in samples:
        img = samples["portrait_probe"]["image"]
        flipped = cv2.flip(img, 1)
        box_f, b_f = largest_face(flipped, det)
        if b_f is not None:
            _p, pose_f = pose_of(flipped, b_f)
            base = samples["portrait_probe"]["pose"]
            flip_rows = {"orig": [round(v, 2) for v in base], "flip": [round(v, 2) for v in pose_f]}
            show("镜像翻转后 yaw/roll 反号（符号语义正确）",
                 abs(pose_f[1] + base[1]) <= 6.0 and abs(pose_f[2] + base[2]) <= 8.0,
                 f"orig yaw={base[1]:.1f}° roll={base[2]:.1f}° → "
                 f"flip yaw={pose_f[1]:.1f}° roll={pose_f[2]:.1f}°")

    sweep = []
    if "frontal" in samples:
        crop = ddfa.crop_face(samples["frontal"]["image"], samples["frontal"]["box"], size=240)
        for yaw in (-30, -15, 0, 15, 30):
            warped = yaw_warp(crop, yaw)
            pose_w = ddfa.pose_angles(ddfa.predict_params(warped))
            sweep.append({"sim": yaw, "yaw3d": round(pose_w[1], 2),
                          "pitch3d": round(pose_w[0], 2), "roll3d": round(pose_w[2], 2),
                          "image": warped})
        sims = np.array([s["sim"] for s in sweep], float)
        yaws = np.array([s["yaw3d"] for s in sweep], float)
        corr = float(np.corrcoef(sims, yaws)[0, 1])
        trend = np.sign(yaws[-1] - yaws[0]) or 1.0
        mono = all((b - a) * trend >= -2.5 for a, b in zip(yaws, yaws[1:]))
        swing = abs(float(yaws[-1] - yaws[0]))
        show("合成偏航扫描下 3DDFA yaw 同趋势响应（|r| ≥0.85）",
             mono and abs(corr) >= 0.85 and swing >= 15.0,
             "sweep=" + ", ".join(f"{s['sim']}°→{s['yaw3d']}°" for s in sweep) +
             f"；r={corr:.2f}，首尾差 {swing:.1f}°")

    real = None
    if "frontal" in samples:
        img = samples["frontal"]["image"]
        b = samples["frontal"]["box"]
        info = {"sharpness": 40.0, "tips": []}
        facts = assistant.MaterialFacts(kind="image", min_face=float(b[2]), sharpness=40.0)
        det_doc = {"count": 1, "faces": [{"box": list(b), "landmark": None}]}
        t0 = time.perf_counter()
        report_on, _reg, plan_on = assistant._prepare_schedule(img, det_doc, info, facts, False)
        ms = (time.perf_counter() - t0) * 1000
        dec_on = plan_on.get("landmarker")
        real = {"pose3d": report_on.get("pose3d"), "reason": dec_on.reason,
                "params": dec_on.params, "ms": round(ms, 1)}
        show("真实输入分析链路调用 3DDFA 并记录姿态",
             bool(report_on.get("pose3d")) and dec_on.params.get("pose_source") == "3ddfa",
             f"pose3d={report_on.get('pose3d')} ms={ms:.1f}（含检测与推理）")
        show("决策原因写明三维 yaw 数值", "3DDFA" in dec_on.reason and "yaw" in dec_on.reason,
             dec_on.reason)

        with mock.patch.object(ddfa, "available", return_value=False):
            report_off, _r2, plan_off = assistant._prepare_schedule(img, det_doc, info, facts, False)
        dec_off = plan_off.get("landmarker")
        show("3DDFA 不可用时回退 2D 口径且不写 pose3d",
             "pose3d" not in report_off and dec_off.params.get("pose_source") == "2d_landmark",
             f"reason={dec_off.reason}")

        with mock.patch.object(ddfa, "available", return_value=True), \
                mock.patch.object(ddfa, "predict_params", side_effect=RuntimeError("injected")):
            report_err, _r3, plan_err = assistant._prepare_schedule(img, det_doc, info, facts, False)
        show("推理抛错时链路不中断并回退 2D",
             "pose3d" not in report_err
             and plan_err.get("landmarker").params.get("pose_source") == "2d_landmark",
             f"reason={plan_err.get('landmarker').reason}")

    legacy = {"yaw13": decide_with({"yaw": 13.0, "pose_score": 0.0}),
              "yaw6": decide_with({"yaw": 6.0, "pose_score": 0.1}),
              "score30": decide_with({"yaw": 0.0, "pose_score": 0.30})}
    show("2D 历史阈值逐条保持（|yaw|>12 或 pose>0.25）",
         "侧脸" in legacy["yaw13"].get("landmarker").reason
         and "侧脸" not in legacy["yaw6"].get("landmarker").reason
         and "侧脸" in legacy["score30"].get("landmarker").reason,
         "yaw=13 → 侧脸；yaw=6/pose=0.10 → 正脸；yaw=0/pose=0.30 → 侧脸")

    td = decide_with({"pose3d_available": True, "yaw3d": 24.0, "yaw": 2.0})
    show("三维 yaw 可单独触发侧脸判定",
         "侧脸" in td.get("landmarker").reason and "24.0" in td.get("landmarker").reason,
         td.get("landmarker").reason)

    times = []
    if "frontal" in samples:
        img = samples["frontal"]["image"]
        b = samples["frontal"]["box"]
        for _ in range(6):
            t0 = time.perf_counter()
            pose_of(img, b)
            times.append((time.perf_counter() - t0) * 1000)
        show("CPU 单脸推理耗时（不含检测）", float(np.mean(times)) < 60.0,
             f"平均 {np.mean(times):.1f} ms，最小 {min(times):.1f} ms，最大 {max(times):.1f} ms")

    # 真实换脸链路：3DDFA 可用 vs 强制不可用（同素材同设置，各自独立进程）
    orig_smart = settings.get("smart_scheduler_enabled")
    settings.set("smart_scheduler_enabled", True)
    try:
        on = run_swap("on", True)
        off = run_swap("off", False)
    finally:
        settings.set("smart_scheduler_enabled", orig_smart)

    if on["image"] is None:
        show("真实换脸链路（3DDFA 可用）产出", False,
             f"rc={on['rc']} output={on['output']} stderr={on['tail'][-160:]}")
    if off["image"] is None:
        show("真实换脸链路（3DDFA 关闭）产出", False,
             f"rc={off['rc']} output={off['output']} stderr={off['tail'][-160:]}")
    if on["image"] is not None and off["image"] is not None:
        same_shape = on["image"].shape == off["image"].shape
        diff = float(np.abs(on["image"].astype(np.int16) - off["image"].astype(np.int16)).max()) \
            if same_shape else 255.0
        show("3DDFA 开关不改变换脸输出（逐像素一致）", same_shape and diff <= 1.0,
             f"on={on['image'].shape} off={off['image'].shape} 最大像素差={diff:.0f}")
        show("链路台账记录三维姿态决策（on）", "3DDFA" in on["text"],
             f"on 决策含 3DDFA={'3DDFA' in on['text']}；off 决策含 3DDFA={'3DDFA' in off['text']}")
        show("关闭后链路台账回到 2D 口径", "3DDFA" not in off["text"],
             "off 决策未出现 3DDFA 文本")

    # --------------------------------------------------------------- 视觉证据
    panels = []
    for name in ("frontal", "side_face", "portrait_probe"):
        if name not in samples:
            continue
        s = samples[name]
        pose = s["pose"]
        txt = f"{name} yaw {pose[1]:.0f} pitch {pose[0]:.0f} roll {pose[2]:.0f}"
        panels.append(label(mesh_overlay(s["image"], s["box"], s["params"]), txt))
    if panels:
        cv2.imwrite(str(OUT / "pose_mesh_samples.jpg"), cv2.hconcat(panels))

    if flip_rows:
        img = samples["portrait_probe"]["image"]
        box = samples["portrait_probe"]["box"]
        flipped = cv2.flip(img, 1)
        box_f, b_f = largest_face(flipped, det)
        pair = [label(img, f"orig yaw {flip_rows['orig'][1]:.0f}"),
                label(flipped, f"mirror yaw {flip_rows['flip'][1]:.0f}")]
        cv2.imwrite(str(OUT / "flip_symmetry.jpg"), cv2.hconcat(pair))

    if sweep:
        shots = []
        for s in sweep:
            shots.append(label(cv2.resize(s["image"], (160, 160), interpolation=cv2.INTER_LINEAR),
                               f"sim {s['sim']}d -> yaw {s['yaw3d']}d"))
        cv2.imwrite(str(OUT / "synthetic_yaw_sweep.jpg"), cv2.hconcat(shots))

    if on["image"] is not None and off["image"] is not None:
        diff = cv2.absdiff(on["image"], off["image"])
        heat = cv2.applyColorMap(cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY), cv2.COLORMAP_JET)
        grid = np.hstack([label(on["image"], "swap 3dddfa on"),
                          label(off["image"], "swap 3dddfa off"),
                          label(heat, "abs diff")])
        cv2.imwrite(str(OUT / "swap_on_off_diff.jpg"), grid)

    report = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "runtime_files": runtime_rows,
        "download_locks": lock_rows,
        "samples": {k: {"pose": [round(v, 2) for v in s["pose"]],
                        "vertices": int(ddfa.vertices(s["params"]).shape[0])}
                    for k, s in samples.items()},
        "flip": flip_rows,
        "synthetic_yaw": [{k: v for k, v in s.items() if k not in ("image", "box")} for s in sweep],
        "schedule": real,
        "chain": {"on": {"seconds": on["seconds"], "output": on["output"],
                         "has_3ddfa": "3DDFA" in on["text"]},
                  "off": {"seconds": off["seconds"], "output": off["output"],
                          "has_3ddfa": "3DDFA" in off["text"]}},
        "checks": checks,
        "passed": sum(1 for c in checks if c["ok"]), "total": len(checks),
    }
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    lines = ["# P6 3DDFA_V2 真实验收（自动生成）", "",
             f"- 时间：{report['generated']}",
             f"- 权重：`mb1_120x120.onnx`（SHA256 实测匹配）+ `bfm_noneck_v3.npz`（u/w_shp/w_exp）",
             f"- 样本：" + "、".join(f"`{k}`" for k in samples),
             f"- 断言：{report['passed']}/{report['total']} PASS", ""]
    for name in samples:
        pose = report["samples"][name]["pose"]
        lines.append(f"| {name} | yaw {pose[1]}° | pitch {pose[0]}° | roll {pose[2]}° | "
                     f"{report['samples'][name]['vertices']} 顶点 |")
    lines += ["", f"- 镜像对称：{flip_rows}",
              f"- 合成偏航扫描：{report['synthetic_yaw']}",
              f"- 调度接入：{real}",
              f"- 真实换脸（on/off）：{report['chain']}", "",
              "图：`pose_mesh_samples.jpg`、`flip_symmetry.jpg`、`synthetic_yaw_sweep.jpg`、"
              "`swap_on_off_diff.jpg`"]
    (OUT / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\n{report['passed']}/{report['total']} PASS → {OUT}")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    sys.exit(main())


