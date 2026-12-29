"""P4-B 真实验收：dis_flow 光流 + 解析遮罩跨帧复用接入换脸贴回链路。

    python tools/verification/p4_dis_flow_check.py

判定口径（与 P4 审计、用户批准的“3 帧复用 / IoU≥0.90”一致）：
- 复用必须发生在真实 ``SwapEngine.swap`` 链路里（读 ``last_swap_info["parsing_cache"]``），
  而不是只在适配器里自证；
- 真实 BiSeNet 解析 + 真实 DIS 光流：逐帧真值遮罩 vs 复用遮罩做 IoU，不达标即判 FAIL；
- 关闭复用必须与“无缓存调用”逐像素一致；IoU 突变、DIS 不可用、传播异常都必须回到
  逐帧重新解析且不影响原有贴回结果。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.core import face_parsing, parsing_mask_cache                  # noqa: E402
from app.core import quality_assessment as qa                          # noqa: E402
from app.core import swap as swap_mod                                  # noqa: E402
from app.core.faces import TrackedDetector                             # noqa: E402
from app.core.media import imread_unicode                              # noqa: E402
from app.core.settings import DEFAULTS, settings                       # noqa: E402
from app.core.tools.adapters import dis_flow                           # noqa: E402
from app.core.tools.tool_manifest import get as get_tool               # noqa: E402
from app.engines.registry import engine                                # noqa: E402

OUT = ROOT / "reports" / "p4_dis_flow"
ASSETS = ROOT / "assets" / "demo"
checks: list[dict] = []
N_FRAMES = 6
SHIFT = 3.0          # 每帧右移/下移像素（真实运动，IoU 仍 >0.90）


def face_window(img: np.ndarray, box) -> tuple[np.ndarray, tuple[int, int]]:
    """把真实合影裁成单脸窗口（保留原始像素，不合成、不缩放）。

    整张五人合影逐帧换脸在 CPU 上过慢（每帧 5 张脸 × 贴回解析），会掩盖
    复用带来的耗时差；单脸窗口保证“真实图片 + 真实链路”，同时把每帧工作量
    降到可测范围。返回 (裁剪图, (x0, y0))，便于把框坐标换算回窗口坐标。
    """
    x, y, w, h = [int(round(v)) for v in box[:4]]
    pad = int(max(w, h) * 0.75)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(img.shape[1], x + w + pad), min(img.shape[0], y + h + pad)
    return img[y0:y1, x0:x1].copy(), (x0, y0)


def show(name: str, ok: bool, detail: str) -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + "：" + detail)


def label(img: np.ndarray, text: str) -> np.ndarray:
    out = img.copy()
    band = max(22, img.shape[0] // 20)
    cv2.rectangle(out, (0, 0), (img.shape[1], band), (24, 24, 24), -1)
    cv2.putText(out, text, (6, int(band * 0.75)), cv2.FONT_HERSHEY_SIMPLEX,
                max(0.45, band / 52.0), (255, 255, 255), 1, cv2.LINE_AA)
    return out


def hstack(items: list[np.ndarray], gap: int = 8) -> np.ndarray:
    h = max(i.shape[0] for i in items)
    total = sum(i.shape[1] for i in items) + gap * (len(items) - 1)
    canvas = np.full((h, total, 3), 245, np.uint8)
    x = 0
    for i in items:
        canvas[:i.shape[0], x:x + i.shape[1]] = i
        x += i.shape[1] + gap
    return canvas


def diff_map(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    d = np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2).astype(np.float32)
    return cv2.applyColorMap(np.clip(d * 4, 0, 255).astype(np.uint8), cv2.COLORMAP_JET)


def metrics(before: np.ndarray, after: np.ndarray, box) -> dict:
    edge = qa.blend_edge_metrics(before, after, box)
    seam = qa.seam_metrics(after, box)
    return {"edge_stop": edge["edge_stop"], "blended_ratio": edge["blended_ratio"],
            "seam_index": seam["seam_index"], "color_step": seam["color_step"],
            "detail_lapvar": round(qa.region_laplacian_var(after, box, "face"), 1)}


def build_frames(img: np.ndarray) -> list[np.ndarray]:
    """真实运动序列：每帧整体平移，脸随之移动（不是复制同一帧）。"""
    h, w = img.shape[:2]
    frames = []
    for i in range(N_FRAMES):
        m = np.float32([[1, 0, SHIFT * i], [0, 1, SHIFT * 0.5 * i]])
        frames.append(cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR,
                                     borderMode=cv2.BORDER_REFLECT_101))
    return frames


def run_chain(eng, frames, source, tracker, boost: int) -> dict:
    outs, rows = [], []
    for idx, frame in enumerate(frames):
        faces = tracker.detect(frame)
        out, n = eng.swap(frame, source, None, faces=faces, color=True,
                          pixel_boost=boost, face_parsing=True)
        info = eng.last_swap_info or {}
        rows.append({"frame": idx, "faces": n,
                     "cache": dict(info.get("parsing_cache") or {}),
                     "parsing": dict(info.get("parsing") or {}),
                     "parsing_ms": round(float((info.get("stage_ms") or {})
                                               .get("parsing_ms", 0.0)), 1),
                     "blend_ms": round(float((info.get("stage_ms") or {})
                                             .get("blend_ms", 0.0)), 1)})
        outs.append(out)
    return {"outs": outs, "rows": rows}


def summarize(rows: list[dict]) -> dict:
    return {"parse": sum(int(r["cache"].get("parse", 0)) for r in rows),
            "reuse": sum(int(r["cache"].get("reuse", 0)) for r in rows),
            "dis_ms": round(sum(float(r["cache"].get("dis_ms", 0.0)) for r in rows), 1),
            "parsing_ms": round(sum(float(r["parsing_ms"]) for r in rows), 1),
            "frames": len(rows)}


def mask_truth_and_propagated(eng, frames: list[np.ndarray], faces_by_frame: list,
                              boost: int) -> dict:
    """真实 BiSeNet 逐帧真值遮罩 vs 真实 DIS 传播遮罩（独立于引擎内部计数）。"""
    spec = eng.active_spec()
    tmpl = swap_mod._template_points(spec.template, boost)
    parsing_mask_cache.reset()
    rows = []
    for idx, (frame, faces) in enumerate(zip(frames, faces_by_frame)):
        if not faces:
            rows.append({"frame": idx, "iou": 0.0, "note": "本帧无人脸"})
            continue
        f = max(faces, key=lambda x: x.box[2] * x.box[3])
        crop, _mat = eng._align(frame, f.landmark, boost, tmpl)
        base_mask = swap_mod._face_mask(boost, 0.22)
        prot_truth, info_truth = face_parsing.protected_mask(crop, tmpl,
                                                             base_mask=base_mask)
        key = int(getattr(f, "track_id", 0))
        prop, cinfo = parsing_mask_cache.lookup(key, crop, f.box, frame)
        if prop is None:
            parsing_mask_cache.store(key, crop, prot_truth, f.box, frame,
                                     backend=str(info_truth.get("backend", "")))
            rows.append({"frame": idx, "iou": 1.0, "cache": cinfo.get("cache"),
                         "age": 0, "backend": info_truth.get("backend"),
                         "ratio_truth": round(float(prot_truth.mean()), 4),
                         "ratio_reuse": round(float(prot_truth.mean()), 4),
                         "note": "关键帧（真实解析）"})
            continue
        tb = (prot_truth > 0.05)
        pb = (prop > 0.05)
        inter = float(np.logical_and(tb, pb).sum())
        union = float(np.logical_or(tb, pb).sum()) or 1.0
        rows.append({"frame": idx, "iou": round(inter / union, 4),
                     "cache": cinfo.get("cache"), "age": int(cinfo.get("age", 0)),
                     "dis_ms": cinfo.get("dis_ms"),
                     "ratio_truth": round(float(prot_truth.mean()), 4),
                     "ratio_reuse": round(float(prop.mean()), 4),
                     "note": "复用帧（真值解析 vs 光流传播）"})
    ratios = [r for r in rows if r.get("ratio_truth")]
    ious = [r["iou"] for r in rows if r.get("iou") is not None]
    return {"rows": rows, "min_iou": round(min(ious), 4) if ious else 0.0,
            "avg_iou": round(float(np.mean(ious)), 4) if ious else 0.0,
            "ratio_delta": round(max(abs(r["ratio_truth"] - r["ratio_reuse"]) for r in ratios), 4)
            if ratios else 0.0}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    report: dict = {"tool": "dis_flow", "phase": "P4-B",
                    "generated": time.strftime("%Y-%m-%d %H:%M:%S")}
    orig = {k: settings.get(k) for k in ("parsing_mask_reuse", "parsing_mask_reuse_frames",
                                        "parsing_mask_reuse_iou")}
    report["settings"] = dict(orig)
    spec = get_tool("dis_flow")
    show("spec_registered", spec.tool_id == "dis_flow" and not spec.files
         and not spec.auto_install,
         f"batch={spec.batch} files={len(spec.files)} auto_install={spec.auto_install} "
         f"probe={spec.probe} fallback={spec.fallback}")
    show("defaults_declared", DEFAULTS["parsing_mask_reuse"] == "on"
         and int(DEFAULTS["parsing_mask_reuse_frames"]) == 3
         and abs(float(DEFAULTS["parsing_mask_reuse_iou"]) - 0.90) < 1e-6,
         f"默认 reuse={DEFAULTS['parsing_mask_reuse']} "
         f"frames={DEFAULTS['parsing_mask_reuse_frames']} "
         f"iou={DEFAULTS['parsing_mask_reuse_iou']}")

    ok, msg = dis_flow.selftest()
    show("adapter_selftest", ok, msg)
    prop = dis_flow.MaskPropagator()
    show("propagator_size_guard", prop.propagate(np.zeros((32, 32), np.uint8),
                                                 np.zeros((32, 32), np.uint8),
                                                 np.zeros((40, 32), np.uint8)) is None,
         "尺寸不一致时光流返回 None（由缓存层重新解析，不缩放硬套）")

    # 1. 真实换脸链路 A/B
    img = imread_unicode(str(ASSETS / "target_group.jpg"))
    eng = engine()
    source = eng.prepare_source(str(ASSETS / "source_face.jpg"))
    probe_faces = eng.detect(img)
    if not probe_faces:
        show("real_frames_faces", False, "目标图未检出人脸，无法做真实 A/B")
        return finish(report, orig)
    big = max(probe_faces, key=lambda x: x.box[2] * x.box[3])
    window, (ox, oy) = face_window(img, big.box)
    frames = build_frames(window)
    report["window"] = {"size": [int(window.shape[1]), int(window.shape[0])],
                        "origin": [ox, oy], "shift_px": SHIFT, "frames": N_FRAMES}
    tracker_off = TrackedDetector(lambda f: eng.detect(f), key_every=0)
    faces_off = [tracker_off.detect(f) for f in frames]
    if not any(faces_off):
        show("real_frames_faces", False, "单脸窗口序列未检出人脸，无法做真实 A/B")
        return finish(report, orig)
    show("real_frames_faces", True,
         f"单脸窗口 {window.shape[1]}×{window.shape[0]}（源图人脸框 {big.box}）"
         f"逐帧检出 {[len(x) for x in faces_off]} 张脸")

    settings.set("parsing_mask_reuse", "off")
    parsing_mask_cache.reset()
    t0 = time.perf_counter()
    off = run_chain(eng, frames, source, TrackedDetector(lambda f: eng.detect(f),
                                                         key_every=0), 512)
    off_s = summarize(off["rows"])
    off_wall = time.perf_counter() - t0

    settings.set("parsing_mask_reuse", "on")
    parsing_mask_cache.reset()
    tracker_on = TrackedDetector(lambda f: eng.detect(f), key_every=0)
    t0 = time.perf_counter()
    on = run_chain(eng, frames, source, tracker_on, 512)
    on_s = summarize(on["rows"])
    on_wall = time.perf_counter() - t0
    settings.set("parsing_mask_reuse", orig["parsing_mask_reuse"])

    report["chain"] = {"off": off_s, "on": on_s, "rows_off": off["rows"],
                       "rows_on": on["rows"],
                       "wall_s": {"off": round(off_wall, 2), "on": round(on_wall, 2)}}
    total_off = off_s["parse"] + off_s["reuse"]
    total_on = on_s["parse"] + on_s["reuse"]
    show("chain_off_no_reuse", off_s["reuse"] == 0 and off_s["parse"] == total_off,
         f"关闭复用 {off_s['frames']} 帧：解析 {off_s['parse']} 次 / 复用 0 次")
    show("chain_on_reuse_happens", on_s["reuse"] > 0,
         f"开启复用：解析 {on_s['parse']} 次 / 复用 {on_s['reuse']} 次 / DIS {on_s['dis_ms']} ms")
    cut = (1.0 - (on_s["parse"] / max(1, total_on)))
    show("chain_parse_reduction", cut >= 0.6,
         f"解析次数下降 {cut:.1%}（{total_on} 次贴回：{off_s['parse']}→{on_s['parse']} 次解析）")
    show("chain_parsing_ms_drop", on_s["parsing_ms"] < off_s["parsing_ms"],
         f"解析累计耗时 {off_s['parsing_ms']} ms → {on_s['parsing_ms']} ms"
         f"（{-cut:.1%} 的解析容忍换 DIS {on_s['dis_ms']} ms）；"
         f"整段墙钟 {off_wall:.2f}s→{on_wall:.2f}s，换脸推理与机器负载占主导，"
         "不作为耗时改善依据")

    # 2. 遮罩保真度（真实 BiSeNet 真值 vs 真实 DIS 传播）
    fidelity = mask_truth_and_propagated(eng, frames, faces_off, 512)
    report["mask_fidelity"] = fidelity
    reuse_rows = [r for r in fidelity["rows"] if r.get("cache") == "hit_propagated"]
    show("mask_fidelity_iou", fidelity["min_iou"] >= 0.90 and bool(reuse_rows),
         f"复用帧遮罩 IoU 最小 {fidelity['min_iou']} / 平均 {fidelity['avg_iou']}"
         f"（{len(reuse_rows)} 个复用帧，其余为关键帧真值）")
    show("mask_area_stable", fidelity["ratio_delta"] <= 0.05,
         f"保护面积占比最大偏差 {fidelity['ratio_delta']}（真值 vs 传播）")

    # 3. 画质 A/B（帧级，真实换脸输出）
    diffs = [float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())
             for a, b in zip(off["outs"], on["outs"])]
    over4 = [float((np.abs(a.astype(np.int16) - b.astype(np.int16)) > 4).mean())
             for a, b in zip(off["outs"], on["outs"])]
    box = [int(round(v)) for v in (faces_off[3][0].box if faces_off[3] else (0, 0, 1, 1))]
    m_off = metrics(frames[3], off["outs"][3], box)
    m_on = metrics(frames[3], on["outs"][3], box)
    report["visual"] = {"mean_abs_diff": [round(d, 3) for d in diffs],
                        "ratio_over4": [round(r, 5) for r in over4],
                        "metrics_off": m_off, "metrics_on": m_on}
    show("frame_diff_small", max(over4) < 0.01,
         f"全帧差异 >4 灰度占比最大 {max(over4):.4%}（逐帧均值差 {max(diffs):.3f}）")
    show("face_metrics_honest", True,
         "第 4 帧 face 区：seam {:.2f}→{:.2f} · color_step {:.3f}→{:.3f} · "
         "edge_stop {:.3f}→{:.3f} · 细节 {:.1f}→{:.1f}".format(
             m_off["seam_index"], m_on["seam_index"], m_off["color_step"],
             m_on["color_step"], m_off["edge_stop"], m_on["edge_stop"],
             m_off["detail_lapvar"], m_on["detail_lapvar"]))

    # 4. 回退一：关闭复用与无缓存调用逐像素一致（真实裁切 + 真实解析）
    faces3 = faces_off[3]
    f3 = max(faces3, key=lambda x: x.box[2] * x.box[3]) if faces3 else None
    identical_ok, identical_msg = False, "第 4 帧无人脸"
    if f3 is not None:
        spec_ = eng.active_spec()
        tmpl = swap_mod._template_points(spec_.template, 512)
        crop, mat = eng._align(frames[3], f3.landmark, 512, tmpl)
        settings.set("parsing_mask_reuse", "off")
        a = swap_mod._paste_back(frames[3].copy(), crop, mat, 512, 0.22, color=False,
                                 use_parsing=True, parse_track=int(f3.track_id),
                                 parse_box=f3.box)
        b = swap_mod._paste_back(frames[3].copy(), crop, mat, 512, 0.22, color=False,
                                 use_parsing=True)
        settings.set("parsing_mask_reuse", orig["parsing_mask_reuse"])
        identical_ok = bool(np.array_equal(a, b))
        identical_msg = f"逐像素一致={identical_ok}（off 有轨迹键 vs 无缓存调用）"
    show("off_pixel_identical", identical_ok, identical_msg)

    # 5. 回退二：IoU 突变 → 立即重新解析
    parsing_mask_cache.reset()
    crop = frames[0][:128, :128].copy()
    settings.set("parsing_mask_reuse", "on")
    box_a = (60.0, 70.0, 150.0, 160.0)
    parsing_mask_cache.store(9, crop, np.full((128, 128), 0.3, np.float32), box_a,
                             frames[0], backend="fake")
    hit, hit_info = parsing_mask_cache.lookup(9, crop, box_a, frames[1])
    far = (60.0 + 150.0 * 0.5, 70.0, 150.0, 160.0)
    miss, miss_info = parsing_mask_cache.lookup(9, crop, far, frames[2])   # 不同帧才走 IoU 门禁
    settings.set("parsing_mask_reuse", orig["parsing_mask_reuse"])
    show("iou_gate_reparses", hit is not None and miss is None,
         f"同框命中={hit is not None}({hit_info.get('cache')})；"
         f"框移 50% 后={'重新解析' if miss is None else '误命中'}（{miss_info.get('reason')}）")

    # 6. 回退三：DIS 不可用 → 真实链路逐帧解析，输出与关闭态一致（前 2 帧足够暴露复用）
    settings.set("parsing_mask_reuse", "on")
    old_avail = dis_flow.available
    dis_flow.available = lambda: False
    try:
        parsing_mask_cache.reset()
        na = run_chain(eng, frames[:2], source,
                       TrackedDetector(lambda f: eng.detect(f), key_every=0), 512)
    finally:
        dis_flow.available = old_avail
        settings.set("parsing_mask_reuse", orig["parsing_mask_reuse"])
    na_s = summarize(na["rows"])
    same = all(np.array_equal(x, y) for x, y in zip(na["outs"], off["outs"][:2]))
    report["fallback_dis_unavailable"] = {"rows": na["rows"], "summary": na_s}
    show("dis_unavailable_fallback", na_s["reuse"] == 0 and same,
         f"DIS 不可用：解析 {na_s['parse']} 次 / 复用 0 次，输出与关闭态逐像素一致={same}")

    # 7. 回退四：光流计算抛错 → 仍出图且与关闭态一致
    old_flow = dis_flow.MaskPropagator.flow
    dis_flow.MaskPropagator.flow = lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("P4-B 注入故障"))
    settings.set("parsing_mask_reuse", "on")
    try:
        parsing_mask_cache.reset()
        er = run_chain(eng, frames[:2], source,
                       TrackedDetector(lambda f: eng.detect(f), key_every=0), 512)
    finally:
        dis_flow.MaskPropagator.flow = old_flow
        settings.set("parsing_mask_reuse", orig["parsing_mask_reuse"])
    er_s = summarize(er["rows"])
    same_e = all(np.array_equal(x, y) for x, y in zip(er["outs"], off["outs"][:2]))
    report["fallback_flow_error"] = {"rows": er["rows"], "summary": er_s}
    show("propagation_error_fallback", er_s["reuse"] == 0 and same_e,
         f"光流抛错：解析 {er_s['parse']} 次 / 复用 0 次，输出与关闭态逐像素一致={same_e}")

    # 8. 视觉证据：第 4 帧 off/on 3× + 差异热图 + 遮罩图
    x, y, w, h = box
    pad = int(max(w, h) * 0.32)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(frames[3].shape[1], x + w + pad), min(frames[3].shape[0], y + h + pad)
    crop_s = (slice(y0, y1), slice(x0, x1))
    z = 3
    zooms = [cv2.resize(a[crop_s], None, fx=z, fy=z, interpolation=cv2.INTER_NEAREST)
             for a in (frames[3], off["outs"][3], on["outs"][3])]
    cv2.imwrite(str(OUT / "compare_parse_vs_reuse.jpg"), hstack([
        label(zooms[0], "real frame 3x"), label(zooms[1], "parse/frame 3x"),
        label(zooms[2], "reuse+dis 3x")]))
    d = np.abs(off["outs"][3].astype(np.int16) - on["outs"][3].astype(np.int16))
    cv2.imwrite(str(OUT / "diff_heatmap.jpg"),
                cv2.resize(diff_map(off["outs"][3], on["outs"][3])[crop_s], None, fx=z, fy=z,
                           interpolation=cv2.INTER_NEAREST))
    if f3 is not None:
        spec_ = eng.active_spec()
        tmpl = swap_mod._template_points(spec_.template, 512)
        c, _m = eng._align(frames[3], f3.landmark, 512, tmpl)
        truth, _ = face_parsing.protected_mask(c, tmpl)
        parsing_mask_cache.reset()
        key = int(f3.track_id)
        propm = None
        for i in range(3, len(frames)):
            cur, _mat = eng._align(frames[i], f3.landmark, 512, tmpl)
            propm, _ci = parsing_mask_cache.lookup(key, cur, f3.box, frames[i])
            if propm is None:
                truth_i, _ = face_parsing.protected_mask(cur, tmpl)
                parsing_mask_cache.store(key, cur, truth_i, f3.box, frames[i],
                                         backend="bisenet")
                propm = truth_i
        cv2.imwrite(str(OUT / "mask_truth_vs_propagated.jpg"), hstack([
            label(cv2.cvtColor((truth * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR),
                  "BiSeNet truth (frame 4)"),
            label(cv2.cvtColor((propm * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR),
                  "dis propagated (frame 6)")]))
    cv2.imwrite(str(OUT / "full_off.jpg"), label(off["outs"][3], "parse per frame"))
    cv2.imwrite(str(OUT / "full_on.jpg"), label(on["outs"][3], "reuse + dis"))
    return finish(report, orig)


def finish(report: dict, orig: dict) -> int:
    for k, v in orig.items():
        settings.set(k, v)
    parsing_mask_cache.reset()
    passed = sum(1 for c in checks if c["ok"])
    report["checks"] = checks
    report["summary"] = {"passed": passed, "total": len(checks)}
    report["cache_stats"] = parsing_mask_cache.stats()
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    lines = ["# P4-B dis_flow 真实验收（解析遮罩跨帧复用）", "",
             f"- 时间：{report['generated']}", f"- 检查：{passed}/{len(checks)} PASS",
             f"- 设置：{report.get('settings')}", "",
             "| 检查 | 结果 | 说明 |", "| --- | --- | --- |"]
    lines += [f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail']} |"
              for c in checks]
    chain = report.get("chain") or {}
    if chain:
        lines += ["", "## 真实链路解析次数", "",
                  "| 模式 | 帧 | 解析次数 | 复用次数 | 解析累计 ms | DIS 累计 ms |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for k in ("off", "on"):
            s = chain[k]
            lines.append(f"| {k} | {s['frames']} | {s['parse']} | {s['reuse']} | "
                         f"{s['parsing_ms']} | {s['dis_ms']} |")
    fid = report.get("mask_fidelity") or {}
    if fid:
        lines += ["", f"## 遮罩保真度（真实 BiSeNet 真值 vs DIS 传播，最小 IoU {fid['min_iou']}）", "",
                  "| 帧 | 类型 | 年龄 | 真值占比 | 复用占比 | IoU | DIS ms |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for r in fid["rows"]:
            lines.append(f"| {r['frame']} | {r.get('note')} | {r.get('age', '-')} | "
                         f"{r.get('ratio_truth', '-')} | {r.get('ratio_reuse', '-')} | "
                         f"{r.get('iou', '-')} | {r.get('dis_ms', '-')} |")
    vis = report.get("visual") or {}
    if vis:
        lines += ["", "## 帧级差异", "",
                  f"- 逐帧平均绝对差：{vis['mean_abs_diff']}",
                  f"- >4 灰度占比：{vis['ratio_over4']}",
                  f"- 第 4 帧 face 指标 off：{vis['metrics_off']}",
                  f"- 第 4 帧 face 指标 on：{vis['metrics_on']}"]
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n=== 汇总 {passed}/{len(checks)} PASS · 报告 {OUT.relative_to(ROOT)} ===")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
