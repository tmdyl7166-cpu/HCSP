"""P3-A 真实验收：Real-ESRGAN 超分（权重/IO/CPU 推理/分块接缝/画质/产品链/回退）。

    python tools/verification/p3_realesrgan_check.py

产出 ``reports/p3_realesrgan/``：report.json、summary.md、对比图与接缝测量。
只使用真实锁定权重与真实人像素材；任何一项失败都会让退出码非 0。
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

from app.core import upscaler                                   # noqa: E402
from app.core.tools import tool_health_check, tool_manifest      # noqa: E402
from app.core.tools.adapters import realesrgan                   # noqa: E402

OUT = ROOT / "reports" / "p3_realesrgan"
ASSETS = ROOT / "assets"
checks: list[dict] = []


def show(name: str, ok: bool, detail: str) -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + "：" + detail)


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = float(np.mean((a.astype(np.float32) - b.astype(np.float32)) ** 2))
    return 99.0 if mse <= 1e-6 else float(10 * np.log10(255.0 ** 2 / mse))


def sharp(img: np.ndarray) -> float:
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(g, cv2.CV_32F, ksize=3).var())


def label(img: np.ndarray, text: str) -> np.ndarray:
    out = img.copy()
    band = max(26, img.shape[0] // 18)
    cv2.rectangle(out, (0, 0), (img.shape[1], band), (24, 24, 24), -1)
    cv2.putText(out, text, (8, int(band * 0.72)), cv2.FONT_HERSHEY_SIMPLEX,
                max(0.5, band / 46.0), (255, 255, 255), 1, cv2.LINE_AA)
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


def process_mem_mb() -> float:
    """Windows 当前进程私有内存（无 psutil 依赖）。"""
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = k32.K32GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        if not fn(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return -1.0
        return pmc.WorkingSetSize / 1048576.0
    except Exception:
        return -1.0


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    report: dict = {"tool": "realesrgan", "phase": "P3-A", "generated": time.strftime("%Y-%m-%d %H:%M:%S")}

    # 1. 权重与清单锁
    spec = tool_manifest.get("realesrgan")
    from app.core.tools import tool_paths

    path = tool_paths.primary_model(spec)
    show("weight_present", path is not None and path.is_file(),
         f"{path} · {path.stat().st_size if path and path.is_file() else 0} B")
    if path and path.is_file():
        lock = spec.files[0]
        show("weight_size_lock", path.stat().st_size == lock.size,
             f"{path.stat().st_size} vs 锁定 {lock.size}")
        import hashlib

        h = hashlib.sha256(path.read_bytes()).hexdigest()
        show("weight_sha256_lock", h.lower() == lock.sha256.lower(), f"实测 {h[:16]}… vs 锁定 {lock.sha256[:16]}…")
    show("license_recorded", "BSD-3" in (spec.license_id or "") and spec.license_commercial == "ok",
         f"{spec.license_id} · 商用 {spec.license_commercial}")

    # 2. 真实语义探针
    ok, msg, ms = tool_health_check.run_probe(spec, persist=False)
    show("probe_semantic", ok, f"{ms:.0f} ms · {msg}")
    report["probe"] = {"ok": ok, "message": msg, "ms": round(ms, 1)}

    # 3. IO 与 CPU 推理
    h, w = realesrgan.input_shape()
    show("io_dynamic", h is None and w is None, f"输入轴 H={h} W={w}（None 为动态）")
    portrait = cv2.imread(str(ASSETS / "testset" / "portrait_probe.jpg"))
    native = cv2.imread(str(ASSETS / "demo" / "target_group.jpg"))[200:456, 200:456]

    t0 = time.perf_counter()
    up_native = realesrgan.upscale(native, tile=256, overlap=32)
    native_ms = (time.perf_counter() - t0) * 1000.0
    show("cpu_inference_native", up_native.shape == (native.shape[0] * 4, native.shape[1] * 4, 3),
         f"{native.shape[1]}×{native.shape[0]} → {up_native.shape[1]}×{up_native.shape[0]} · {native_ms:.0f} ms")
    t0 = time.perf_counter()
    up_small = realesrgan.upscale(cv2.resize(portrait, (64, 64)), tile=256, overlap=32)
    show("cpu_inference_small", up_small.shape == (256, 256, 3),
         f"64×64 → {up_small.shape[1]}×{up_small.shape[0]} · {(time.perf_counter() - t0) * 1000:.0f} ms")

    # 4. 分块接缝：整块 vs 分块，边界处差异应与块内差异同量级
    whole = realesrgan.upscale(native, tile=512, overlap=0)
    tiled = realesrgan.upscale(native, tile=128, overlap=32)
    diff = np.abs(tiled.astype(np.int16) - whole.astype(np.int16))
    seam_cols = [x for x in range(128 * 4, tiled.shape[1], 128 * 4)]
    seam_rows = [y for y in range(128 * 4, tiled.shape[0], 128 * 4)]
    seam_vals = []
    for x in seam_cols:
        seam_vals.append(float(diff[:, max(0, x - 2):x + 2].mean()))
    for y in seam_rows:
        seam_vals.append(float(diff[max(0, y - 2):y + 2, :].mean()))
    inner = float(np.mean([diff[:, x:x + 4].mean() for x in (200, 600, 1000)]))
    seam = float(np.mean(seam_vals)) if seam_vals else 0.0
    show("tile_seam", seam <= max(4.0, inner * 1.6),
         f"接缝处平均差 {seam:.2f} · 块内平均差 {inner:.2f}（tile=128/overlap=32 vs tile=512/overlap=0）")
    report["tile"] = {"seam_mean_abs": round(seam, 3), "inner_mean_abs": round(inner, 3),
                      "diff_max": int(diff.max())}

    mem_during = process_mem_mb()
    show("memory_sane", 0 < mem_during < 2500,
         f"进程私有内存 {mem_during:.0f} MB（含 ORT 会话，<2500 MB）")
    report["memory_mb"] = round(mem_during, 1)

    # 5. 画质对比：GT 256 / 128 下采样 → Lanczos / Real-ESRGAN 各 256
    gt = native
    low = cv2.resize(gt, (128, 128), interpolation=cv2.INTER_AREA)
    lz = cv2.resize(low, (256, 256), interpolation=cv2.INTER_LANCZOS4)
    sr256 = cv2.resize(realesrgan.upscale(low, tile=256, overlap=32), (256, 256), interpolation=cv2.INTER_LANCZOS4)
    q = {"esrgan_vs_gt": {"psnr": round(psnr(sr256, gt), 2), "sharp": round(sharp(sr256), 1)},
         "lanczos_vs_gt": {"psnr": round(psnr(lz, gt), 2), "sharp": round(sharp(lz), 1)},
         "esrgan_vs_lanczos": {"psnr": round(psnr(sr256, lz), 2)}}
    detail_gain = sharp(sr256) / max(sharp(lz), 1e-6)
    show("detail_gain", detail_gain >= 1.5, f"细节（Laplacian 方差）{sharp(sr256):.0f} vs Lanczos {sharp(lz):.0f}（{detail_gain:.1f}×）")
    show("fidelity_reported", True,
         f"对真值 PSNR：Real-ESRGAN {q['esrgan_vs_gt']['psnr']} dB / Lanczos {q['lanczos_vs_gt']['psnr']} dB"
         "（GAN 类锐化会牺牲插值保真度，如实记录，不等于画质更差）")
    report["quality"] = q

    # 视觉证据：GT / Lanczos / Real-ESRGAN 三联（2× 放大便于查看）
    tri = hstack([label(cv2.resize(x, (512, 512), interpolation=cv2.INTER_NEAREST), t)
                  for x, t in ((gt, "GT 256"), (lz, "Lanczos"), (sr256, "Real-ESRGAN"))])
    cv2.imwrite(str(OUT / "compare_gt_lanczos_esrgan.jpg"), tri)
    # 细节特写：面部区域 4×
    crop = cv2.resize(sr256[40:170, 40:190], (450, 390), interpolation=cv2.INTER_NEAREST)
    crop_lz = cv2.resize(lz[40:170, 40:190], (450, 390), interpolation=cv2.INTER_NEAREST)
    cv2.imwrite(str(OUT / "compare_face_zoom.jpg"),
                hstack([label(crop_lz, "Lanczos 4x"), label(crop, "Real-ESRGAN 4x")]))

    # 6. 产品链：upscaler.upscale 必须走真实工具权重
    status = upscaler.status()
    show("product_chain_uses_tool_weight", status["backend"] == "realesrgan" and status["source"] == "tool",
         status["reason"])
    t0 = time.perf_counter()
    prod = upscaler.upscale(cv2.resize(portrait, (150, 150)), 2)
    prod_ms = (time.perf_counter() - t0) * 1000.0
    show("product_chain_result", prod["backend"] == "realesrgan" and prod["ai"] and prod["image"].shape == (300, 300, 3),
         f"{prod['note']} · {prod_ms:.0f} ms")
    report["product"] = {"status": status, "note": prod["note"], "ms": round(prod_ms, 1)}
    cv2.imwrite(str(OUT / "product_upscale_x2.jpg"), label(prod["image"], "upscaler.upscale x2 (tool weight)"))

    # 7. 回退：权重不可用时必须走 Lanczos 且标注非 AI
    old_path, old_adapter = upscaler.model_path, upscaler._tool_adapter
    upscaler.model_path = lambda: None
    upscaler._tool_adapter = lambda: None
    try:
        fb = upscaler.upscale(np.full((60, 60, 3), 120, np.uint8), 2)
    finally:
        upscaler.model_path, upscaler._tool_adapter = old_path, old_adapter
    show("fallback_lanczos", fb["backend"] == "lanczos" and not fb["ai"] and fb["fallback"],
         fb["note"])

    cv2.imwrite(str(OUT / "lowres_input_128.jpg"), low)
    cv2.imwrite(str(OUT / "native_input_256.jpg"), native)

    passed = sum(1 for c in checks if c["ok"])
    report["checks"] = checks
    report["summary"] = {"passed": passed, "total": len(checks)}
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# P3-A Real-ESRGAN 真实验收", "",
             f"- 时间：{report['generated']}", f"- 权重：`{path}`",
             f"- 检查：{passed}/{len(checks)} PASS", "",
             "| 检查 | 结果 | 说明 |", "| --- | --- | --- |"]
    lines += [f"| {c['name']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail']} |" for c in checks]
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n=== 汇总 {passed}/{len(checks)} PASS · 报告 {OUT.relative_to(ROOT)} ===")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
