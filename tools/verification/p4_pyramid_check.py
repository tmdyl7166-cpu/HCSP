"""P4-A 真实验收：pyramid_blender 多尺度融合接入 ``_paste_back``（真实换脸 A/B）。

    python tools/verification/p4_pyramid_check.py

产出 ``reports/p4_pyramid/``：report.json、summary.md、真实换脸对比图。
判定口径：
- 链路必须由真实 ``SwapEngine.swap`` 走通，``last_swap_info["pyramid"]`` 如实反映后端；
- 关闭/超限/工具不可用/适配器异常四种情形都必须退回原单尺度，且输出与关闭态逐像素一致；
- 画质差异只做“实测记录 + 是否改善”的如实判断，不拿 selftest PASS 冒充画质提升。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.core import quality_assessment as qa                        # noqa: E402
from app.core.media import imread_unicode                           # noqa: E402
from app.core.settings import DEFAULTS, settings                    # noqa: E402
from app.core.swap import _pyramid_plan                            # noqa: E402
from app.core.tools.adapters import pyramid_blender                 # noqa: E402
from app.core.tools.tool_manifest import get as get_tool            # noqa: E402
from app.engines.registry import engine                              # noqa: E402

OUT = ROOT / "reports" / "p4_pyramid"
ASSETS = ROOT / "assets" / "demo"
checks: list[dict] = []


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


def face_box(eng, frame: np.ndarray) -> tuple:
    faces = eng.detect(frame)
    if not faces:
        return None
    f = max(faces, key=lambda x: x.box[2] * x.box[3])
    return [int(round(v)) for v in f.box[:4]]


def swap_once(eng, frame: np.ndarray, source, boost: int):
    out, done = eng.swap(frame, source, color=True, pixel_boost=boost)
    info = eng.last_swap_info or {}
    return out, done, dict(info.get("pyramid") or {}), float(
        (info.get("stage_ms") or {}).get("blend_ms", 0.0))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    report: dict = {"tool": "pyramid_blender", "phase": "P4-A",
                    "generated": time.strftime("%Y-%m-%d %H:%M:%S")}
    spec = get_tool("pyramid_blender")
    orig_mode = settings.get("pyramid_blend", "off")
    orig_cap = settings.get("pyramid_blend_max_roi", 384)
    orig_levels = settings.get("pyramid_blend_levels", 4)
    report["settings"] = {"pyramid_blend": orig_mode, "max_roi": orig_cap, "levels": orig_levels}
    show("spec_pure_algorithm", len(spec.files) == 0 and not spec.auto_install,
         f"files={len(spec.files)} auto_install={spec.auto_install} license={spec.license_id}")
    show("default_off", DEFAULTS["pyramid_blend"] == "off",
         f"出厂默认 pyramid_blend={DEFAULTS['pyramid_blend']}（实测无可测改善后的决定），"
         f"运行态当前={orig_mode}")

    # 1. 适配器
    ok, msg = pyramid_blender.selftest()
    show("adapter_selftest", ok, msg)
    show("adapter_available", pyramid_blender.available(),
         "OpenCV pyrDown/pyrUp 可用（纯算法工具，无需权重）")

    # 2. 判定表（默认值已改为 off，这里显式切到 auto 验证兼容模式）
    settings.set("pyramid_blend", "auto")
    plan_auto = _pyramid_plan(122, 164)
    plan_cap = _pyramid_plan(600, 420)
    settings.set("pyramid_blend", "off")
    plan_off = _pyramid_plan(122, 164)
    settings.set("pyramid_blend", orig_mode)
    show("plan_auto_under_cap", plan_auto[0], f"{plan_auto}")
    show("plan_off_single", not plan_off[0], f"{plan_off}")
    show("plan_over_cap_single", not plan_cap[0], f"{plan_cap}")
    report["plan"] = {"auto_under_cap": list(plan_auto), "off": list(plan_off),
                      "over_cap": list(plan_cap)}

    # 3. 真实换脸 A/B
    frame = imread_unicode(str(ASSETS / "target_group.jpg"))
    eng = engine()
    source = eng.prepare_source(str(ASSETS / "source_face.jpg"))
    box = face_box(eng, frame)
    if box is None:
        show("real_swap_faces", False, "目标图未检测到人脸，无法做真实 A/B")
        return finish(report, orig_mode)
    show("real_swap_faces", True, f"目标框 {box}")

    settings.set("pyramid_blend", "off")
    off, n_off, info_off, ms_off = swap_once(eng, frame, source, 512)
    settings.set("pyramid_blend", "on")
    on, n_on, info_on, ms_on = swap_once(eng, frame, source, 512)
    settings.set("pyramid_blend", orig_mode)

    show("chain_off_single", info_off.get("backend") == "single",
         f"{info_off} · 换脸 {n_off} 张 · 贴回 {ms_off:.1f} ms")
    show("chain_on_tool", info_on.get("backend") == "tool" and info_on.get("ms", 0) > 0,
         f"{info_on} · 换脸 {n_on} 张 · 贴回 {ms_on:.1f} ms")
    diff = np.abs(off.astype(np.int16) - on.astype(np.int16))
    show("chain_output_differs", int(diff.max()) > 0,
         f"真实换脸输出差异 max={int(diff.max())} mean={float(diff.mean()):.3f} "
         f">4 像素占比={float((diff > 4).mean()):.4%}")

    m_off, m_on = metrics(frame, off, box), metrics(frame, on, box)
    report["metrics"] = {"single": m_off, "pyramid": m_on}
    report["blend_ms"] = {"single": round(ms_off, 2), "pyramid": round(ms_on, 2)}
    keys = ("seam_index", "color_step", "edge_stop", "detail_lapvar")
    # 前三个越低越好（接缝梯度比、色阶差、边缘截断比）；细节拉普拉斯越高越好
    better = {k: bool(m_on[k] <= m_off[k]) if k != "detail_lapvar"
              else bool(m_on[k] >= m_off[k]) for k in keys}
    report["metric_better"] = better
    show("metrics_measured", True,
         "单尺度 vs 多尺度：seam {:.2f}→{:.2f} · color_step {:.3f}→{:.3f} · "
         "edge_stop {:.3f}→{:.3f} · 细节拉普拉斯 {:.1f}→{:.1f}".format(
             m_off["seam_index"], m_on["seam_index"], m_off["color_step"],
             m_on["color_step"], m_off["edge_stop"], m_on["edge_stop"],
             m_off["detail_lapvar"], m_on["detail_lapvar"]))
    margins = {"seam_index": 0.05, "color_step": 0.005, "edge_stop": 0.05,
               "detail_lapvar": 5.0}
    improved = [k for k in keys if better[k] and
                abs(m_on[k] - m_off[k]) > margins[k]]
    worse = [k for k in keys if not better[k]]
    verdict = ("可测改善：" + "、".join(improved) if len(improved) >= 3 else
               "无可测量的整体改善（改善项 {}，变差项 {}）".format(
                   "、".join(improved) or "无", "、".join(worse) or "无"))
    report["verdict"] = verdict
    report["pyramid_ms"] = round(float(info_on.get("ms", 0.0)), 2)
    show("metrics_honest", True,
         f"{verdict}；金字塔本身单次 {report['pyramid_ms']:.2f} ms"
         "（贴回阶段总含面部解析，不能用作融合开销对比）")

    # 3b. 更大的 ROI（仍在上限内）：人脸周边裁切 2 倍放大，ROI≈236×320
    x, y, w, h = box
    pad = int(max(w, h) * 1.6)
    cx0, cy0 = max(0, x - pad), max(0, y - pad)
    cx1, cy1 = min(frame.shape[1], x + w + pad), min(frame.shape[0], y + h + pad)
    mid = cv2.resize(frame[cy0:cy1, cx0:cx1], None, fx=2, fy=2,
                     interpolation=cv2.INTER_CUBIC)
    mid_box = face_box(eng, mid)
    if mid_box is not None:
        settings.set("pyramid_blend", "off")
        mid_off, _, mid_info_off, mid_ms_off = swap_once(eng, mid, source, 512)
        settings.set("pyramid_blend", "on")
        mid_on, _, mid_info_on, mid_ms_on = swap_once(eng, mid, source, 512)
        settings.set("pyramid_blend", orig_mode)
        mm_off, mm_on = metrics(mid, mid_off, mid_box), metrics(mid, mid_on, mid_box)
        report["metrics_roi2x"] = {"box": mid_box, "single": mm_off, "pyramid": mm_on,
                                   "ms": [round(mid_ms_off, 2), round(mid_ms_on, 2)]}
        show("roi_2x_chain_tool", mid_info_on.get("backend") == "tool",
             f"ROI 框 {mid_box} · {mid_info_on}")
        show("roi_2x_metrics", True,
             "ROI≈{}×{}：seam {:.2f}→{:.2f} · color_step {:.3f}→{:.3f} · "
             "edge_stop {:.3f}→{:.3f} · 细节 {:.1f}→{:.1f} · 贴回 {:.1f}→{:.1f} ms".format(
                 mid_box[2], mid_box[3], mm_off["seam_index"], mm_on["seam_index"],
                 mm_off["color_step"], mm_on["color_step"],
                 mm_off["edge_stop"], mm_on["edge_stop"],
                 mm_off["detail_lapvar"], mm_on["detail_lapvar"],
                 mid_ms_off, mid_ms_on))

    # 4. 回退：工具不可用
    old_avail = pyramid_blender.available
    pyramid_blender.available = lambda: False
    try:
        settings.set("pyramid_blend", "on")
        fb, n_fb, info_fb, _ms_fb = swap_once(eng, frame, source, 512)
    finally:
        pyramid_blender.available = old_avail
        settings.set("pyramid_blend", orig_mode)
    show("fallback_unavailable_single", info_fb.get("backend") == "single"
         and n_fb == n_off, f"{info_fb} · 换脸 {n_fb} 张")
    show("fallback_unavailable_identical", np.array_equal(fb, off),
         "工具不可用时的输出与关闭态逐像素一致")

    # 5. 回退：适配器抛错
    old_blend = pyramid_blender.blend
    pyramid_blender.blend = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("P4-A 注入故障"))
    try:
        settings.set("pyramid_blend", "on")
        err, n_err, info_err, _ms_err = swap_once(eng, frame, source, 512)
    finally:
        pyramid_blender.blend = old_blend
        settings.set("pyramid_blend", orig_mode)
    show("fallback_error_recorded", info_err.get("backend") == "fallback"
         and "RuntimeError" in str(info_err.get("reason", "")),
         f"{info_err} · 换脸 {n_err} 张")
    show("fallback_error_identical", np.array_equal(err, off),
         "适配器异常时仍出图且与原单尺度逐像素一致（不影响原功能）")

    # 6. ROI 超限真实链路：3 倍放大后 ROI≈480 > 384，应自动单尺度
    big = cv2.resize(frame, (frame.shape[1] * 3, frame.shape[0] * 3),
                     interpolation=cv2.INTER_CUBIC)
    big_box = face_box(eng, big)
    if big_box is not None:
        settings.set("pyramid_blend", "on")
        big_out, n_big, info_big, _ms_big = swap_once(eng, big, source, 512)
        settings.set("pyramid_blend", orig_mode)
        over = info_big.get("backend") == "single" and "超过上限" in str(info_big.get("reason", ""))
        show("real_chain_over_cap_single", over, f"{info_big} · ROI 框 {big_box}")
        report["over_cap"] = {"box": big_box, "info": info_big}
    else:
        show("real_chain_over_cap_single", False, "放大图上未检出人脸，未能验证超限回退")

    # 7. 与原实现的等价性（项目既有 legacy_paste 对照，独立进程跑，避免环境副作用）
    code = ("import numpy as np, tools.selftest_perf_p0 as m;"
            "m.FAILS.clear(); m.test_paste_equivalence(np.random.default_rng(2024));"
            "print('FAILS', len(m.FAILS), m.FAILS[:3])")
    t0 = time.perf_counter()
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT),
                          capture_output=True, text=True)
    tail = (proc.stdout or "").strip().splitlines()[-1:] or ["(无输出)"]
    show("legacy_paste_equivalence", proc.returncode == 0 and "FAILS 0" in tail[0],
         f"{tail[0]} · {(time.perf_counter() - t0) * 1000:.0f} ms · stderr={((proc.stderr or '').strip()[-160:])}")

    # 8. 视觉证据：真实换脸人脸区域 3× 放大 + 差异热图
    x, y, w, h = box
    pad = int(max(w, h) * 0.32)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(frame.shape[1], x + w + pad), min(frame.shape[0], y + h + pad)
    crop = (slice(y0, y1), slice(x0, x1))
    z = 3
    zooms = [cv2.resize(a[crop], None, fx=z, fy=z, interpolation=cv2.INTER_NEAREST)
             for a in (frame, off, on)]
    cv2.imwrite(str(OUT / "compare_single_vs_pyramid.jpg"), hstack([
        label(zooms[0], "real frame 3x"), label(zooms[1], "single-scale 3x"),
        label(zooms[2], "pyramid 3x")]))
    cv2.imwrite(str(OUT / "diff_heatmap.jpg"),
                cv2.resize(diff_map(off, on)[crop], None, fx=z, fy=z,
                           interpolation=cv2.INTER_NEAREST))
    cv2.imwrite(str(OUT / "full_single.jpg"), label(off, "single-scale full"))
    cv2.imwrite(str(OUT / "full_pyramid.jpg"), label(on, "pyramid full"))

    return finish(report, orig_mode)


def finish(report: dict, orig_mode: str) -> int:
    settings.set("pyramid_blend", orig_mode)
    passed = sum(1 for c in checks if c["ok"])
    report["checks"] = checks
    report["summary"] = {"passed": passed, "total": len(checks)}
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    lines = ["# P4-A pyramid_blender 真实验收", "",
             f"- 时间：{report['generated']}", f"- 检查：{passed}/{len(checks)} PASS",
             f"- 设置：{report.get('settings')}", "",
             "| 检查 | 结果 | 说明 |", "| --- | --- | --- |"]
    lines += [f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail']} |"
              for c in checks]
    if report.get("metrics"):
        m, b = report["metrics"], report["blend_ms"]
        lines += ["", "## 真实换脸 A/B（同一帧、同一来源、boost=512）", "",
                  f"- 结论：{report.get('verdict')}",
                  f"- 金字塔单次融合：{report.get('pyramid_ms')} ms"
                  "（贴回阶段总耗时含面部解析，仅作参考：单尺度 "
                  f"{b['single']} ms / 金字塔 {b['pyramid']} ms）", "",
                  "| 指标 | 单尺度 | 金字塔 | 更优 |", "| --- | --- | --- | --- |"]
        for k in m["single"]:
            tag = ("金字塔" if report["metric_better"].get(k) else "单尺度"
                   ) if k in report["metric_better"] else "-"
            lines.append(f"| {k} | {m['single'][k]} | {m['pyramid'][k]} | {tag} |")
        roi2 = report.get("metrics_roi2x") or {}
        if roi2:
            r1, r2 = roi2["single"], roi2["pyramid"]
            lines += ["", f"## 2× ROI（{roi2['box']}）对照", "",
                      "| 指标 | 单尺度 | 金字塔 |", "| --- | --- | --- |"]
            for k in ("seam_index", "color_step", "edge_stop", "detail_lapvar"):
                lines.append(f"| {k} | {r1[k]} | {r2[k]} |")
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n=== 汇总 {passed}/{len(checks)} PASS · 报告 {OUT.relative_to(ROOT)} ===")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())



