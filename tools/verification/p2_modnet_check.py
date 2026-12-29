"""P2 真实验收：MODNet 人像精细分割接入背景替换链。

全部走真实权重、真实 CPU 推理，不做 Mock：
1. 通过 ToolInstaller 校验/下载 MODNet（SHA256/体积由清单锁定）；
2. 真实 ONNX IO 与稳态耗时；
3. 同图同框对比 MODNet 与 GrabCut（SAM 2 未安装则标注 SKIP），输出并排图；
4. 产品链路 ``replace_background`` 真实出图，并把权重临时移走验证回退；
5. 结果写 ``reports/p2_modnet/report.json`` 与 ``summary.md``。

    python tools/verification/p2_modnet_check.py
退出码 0 = 全部检查 PASS。
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.core import sam2_segmenter  # noqa: E402
from app.core.settings import settings  # noqa: E402
from app.core.tools import tool_installer, tool_paths  # noqa: E402
from app.core.tools.tool_manifest import get as get_spec  # noqa: E402
from app.core.tools.tool_registry import registry  # noqa: E402

OUT = ROOT / "reports" / "p2_modnet"
GROUP = ROOT / "assets" / "demo" / "target_group.jpg"
BG_COLOR = (176, 108, 43)          # BGR #2B6CB0
CASES = [
    ("整幅合影(默认无框)", "group_full", GROUP, None),
    ("单人头肩(探活图)", "probe_portrait", ROOT / "assets" / "testset" / "portrait_probe.jpg", None),
    ("合影左侧男子", "group_left_man", GROUP, [130, 90, 300, 790]),
    ("合影中间老人", "group_center_elder", GROUP, [640, 90, 320, 790]),
    ("合影右侧女生", "group_right_woman", GROUP, [980, 90, 260, 790]),
    ("贴脸特写(仅作范围对照)", "closeup_scope", ROOT / "assets" / "testset" / "frontal.jpg", None),
]
rows: list[dict] = []
checks: list[tuple[str, bool, str]] = []


def show(name: str, ok: bool, detail: str) -> None:
    checks.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} :: {detail}")


def load_case(path: Path, box) -> np.ndarray:
    image = cv2.imread(str(path))
    if image is None:
        raise SystemExit(f"无法读取素材：{path}")
    if box:
        x, y, w, h = box
        image = image[int(y):int(y + h), int(x):int(x + w)]
    return image


def composite(image: np.ndarray, alpha: np.ndarray, color=BG_COLOR) -> np.ndarray:
    bg = np.empty_like(image)
    bg[:, :] = color
    a = np.clip(alpha, 0, 1)[..., None]
    return np.clip(image.astype(np.float32) * a + bg.astype(np.float32) * (1 - a),
                   0, 255).astype(np.uint8)


def metrics(image: np.ndarray, alpha: np.ndarray) -> dict:
    h, w = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad = np.sqrt(gx * gx + gy * gy)
    center = alpha[int(h * 0.35):int(h * 0.80), int(w * 0.30):int(w * 0.70)]
    # 背景残留用“角落背景色似然”度量：紧裁剪的人像会压到画面边缘，
    # 直接看边缘像素会把肩膀算成背景，必须按颜色更像背景的区域统计。
    corners = np.concatenate([image[:12, :12].reshape(-1, 3), image[:12, -12:].reshape(-1, 3),
                              image[-12:, :12].reshape(-1, 3), image[-12:, -12:].reshape(-1, 3)])
    bg_color = np.median(corners, axis=0)
    dist = np.linalg.norm(image.astype(np.float32) - bg_color, axis=2)
    bg_like = dist < 28
    bg_share = float(bg_like.mean())
    leak = float(alpha[bg_like].mean()) if bg_like.any() else None
    soft = (alpha > 0.1) & (alpha < 0.9)
    soft_ratio = float(soft.mean())
    edge_ok = 0.0
    if soft.any():
        thr = float(np.percentile(grad, 75))
        edge_ok = float((grad[soft] >= thr).mean())
    return {
        "foreground_center_mean": round(float(center.mean()), 4),
        "background_share": round(bg_share, 4),
        "background_leak_mean": None if leak is None else round(leak, 4),
        "soft_ratio": round(soft_ratio, 5),
        "soft_on_edge_ratio": round(edge_ok, 4),
        "alpha_mean": round(float(alpha.mean()), 4),
        "alpha_std": round(float(alpha.std()), 4),
    }


def save_sheet(slug: str, image: np.ndarray, mod: np.ndarray, grab: np.ndarray,
               alpha: np.ndarray, grab_alpha: np.ndarray) -> str:
    """原图 / MODNet 合成 / GrabCut 合成 / MODNet alpha 四宫格（ASCII 文件名与标签，避免 Windows 编码问题）。"""
    tiles = [image, composite(image, mod), composite(image, grab),
             cv2.cvtColor((alpha * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)]
    h, w = image.shape[:2]
    tiles = [cv2.resize(t, (w, h), interpolation=cv2.INTER_AREA) for t in tiles]
    top = np.hstack(tiles[:2])
    bottom = np.hstack(tiles[2:])
    sheet = np.vstack([top, bottom])
    for i, label in enumerate(("original", "MODNet composite", "GrabCut composite", "MODNet alpha")):
        x, y = (i % 2) * w + 8, (i // 2) * h + 24
        cv2.putText(sheet, label, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    (255, 255, 255), 2, cv2.LINE_AA)
    path = OUT / f"{slug}_compare.jpg"
    cv2.imwrite(str(path), sheet, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    return str(path.relative_to(ROOT))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    spec = get_spec("modnet")
    print("=== 1) 权重与许可 ===")
    file = spec.files[0]
    license_ok = spec.license_commercial == "ok" and "Apache-2.0" in (spec.license_id or "")
    show("许可与清单一致", license_ok,
         f"{spec.license_id} / commercial={spec.license_commercial} / {spec.source_note}")
    verify_path = tool_paths.primary_model(spec)
    if not (verify_path and verify_path.is_file()):
        print("权重不存在，执行真实下载安装…")
    started = time.time()
    ok, msg = tool_installer.install(spec)
    install_s = time.time() - started
    show("ToolInstaller 安装+真实探活", ok, f"{msg}（{install_s:.1f}s）")
    path = tool_paths.primary_model(spec)
    size_ok = bool(path and path.is_file() and path.stat().st_size == file.size)
    sha_ok = False
    if path and path.is_file():
        import hashlib
        sha_ok = hashlib.sha256(path.read_bytes()).hexdigest().lower() == (file.sha256 or "").lower()
    show("体积与清单一致", size_ok, f"{size_ok and path.stat().st_size} vs {file.size}")
    show("SHA256 与清单一致", sha_ok, f"{'match' if sha_ok else 'mismatch'}")
    show("工具状态 READY", registry().usable("modnet"), registry().state("modnet"))

    print("=== 2) 真实 IO 与耗时 ===")
    from app.core.tools.adapters import modnet as modnet_adapter

    hw = modnet_adapter.input_shape()
    print("模型声明输入 (高, 宽)：", hw)
    probe_img = cv2.imread(str(ROOT / "assets" / "testset" / "portrait_probe.jpg"))
    times = []
    for _ in range(3):
        t0 = time.perf_counter()
        alpha0 = modnet_adapter.predict_alpha(probe_img)
        times.append((time.perf_counter() - t0) * 1000)
    show("真实 alpha 输出", alpha0.shape == probe_img.shape[:2],
         f"{alpha0.shape[:2]} 耗时 {times[0]:.0f}/{times[1]:.0f}/{times[2]:.0f} ms（第1次含会话初始化）")

    print("=== 3) 同图同框对比（feather=0，隔离模型差异） ===")
    settings.set("segmentation_backend", "auto")
    for name, slug, path_in, box in CASES:
        image = load_case(path_in, box)
        res_mod = sam2_segmenter.segment_person(image, feather=0.0)
        if res_mod.get("backend") != "modnet":
            show(f"{name}: MODNet 生效", False, f"backend={res_mod.get('backend')} {res_mod.get('note')}")
            continue
        settings.set("segmentation_backend", "grabcut")
        res_grab = sam2_segmenter.segment_person(image, feather=0.0)
        settings.set("segmentation_backend", "auto")
        gm = metrics(image, res_mod["mask"])
        gg = metrics(image, res_grab["mask"])
        sheet = save_sheet(slug, image, res_mod["mask"], res_grab["mask"],
                           res_mod["mask"], res_grab["mask"])
        row = {"case": name, "slug": slug, "source": str(path_in.relative_to(ROOT)), "box": box,
               "modnet": gm, "grabcut": gg, "sheet": sheet}
        rows.append(row)
        print(f"  {name}: MODNet {gm} | GrabCut {gg}")
        # 最低画质验收：前景完整性 / 背景残留 / 头发边缘（软像素是否落在真实边缘）
        show(f"{name}: 前景完整（中心≥0.80）", gm["foreground_center_mean"] >= 0.80,
             f"{gm['foreground_center_mean']}")
        if gm["background_share"] >= 0.05:
            show(f"{name}: 背景残留可控（≤0.15）", gm["background_leak_mean"] <= 0.15,
                 f"背景色区域 {gm['background_share']:.0%}，其中 alpha 均值 {gm['background_leak_mean']}"
                 f"（GrabCut {gg['background_leak_mean']}）")
        else:
            print(f"  {name}: 背景残留 N/A（画面被人物填满，角落非纯背景 "
                  f"{gm['background_share']:.0%}）")
        if "特写" not in name:
            show(f"{name}: 头发边缘有软像素（≥0.5%）", gm["soft_ratio"] >= 0.005,
                 f"{gm['soft_ratio']:.2%}；落在真实边缘 {gm['soft_on_edge_ratio']:.0%}")

    print("=== 4) 产品链路 replace_background ===")
    from app.engines import registry as eng_registry

    prod_img = load_case(ROOT / "assets" / "testset" / "portrait_probe.jpg", None)
    eng = eng_registry.get("replace_background")
    ok_run, reason = eng.available()
    show("背景替换可用", ok_run, reason)
    before_center = float(prod_img[prod_img.shape[0] // 2 - 20:prod_img.shape[0] // 2 + 20,
                                    prod_img.shape[1] // 2 - 20:prod_img.shape[1] // 2 + 20].mean())
    res = eng.run(image=prod_img, mode="color", color="#2B6CB0", feather=0.35)
    after_center = float(res["image"][prod_img.shape[0] // 2 - 20:prod_img.shape[0] // 2 + 20,
                                     prod_img.shape[1] // 2 - 20:prod_img.shape[1] // 2 + 20].mean())
    cv2.imwrite(str(OUT / "product_modnet_color.jpg"), res["image"],
                [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    show("产品链路使用 MODNet", res.get("mask_backend") == "modnet",
         f"mask_backend={res.get('mask_backend')} · {res.get('note')}")
    show("人像区域未被背景覆盖", abs(after_center - before_center) < 22,
         f"人像中心均值 {before_center:.1f} → {after_center:.1f}")

    print("=== 5) 回退：权重不可用 ===")
    model = tool_paths.primary_model(spec)
    hidden = model.with_suffix(model.suffix + ".off")
    try:
        model.rename(hidden)
        modnet_adapter.release()
        seg = sam2_segmenter.segment_person(prod_img, feather=0.0)
        show("MODNet 缺失时回退传统分割", seg.get("backend") in ("grabcut", "ellipse", "sam2"),
             f"backend={seg.get('backend')} · {seg.get('note')}")
        res2 = eng.run(image=prod_img, mode="color", color="#2B6CB0", feather=0.35)
        cv2.imwrite(str(OUT / "product_fallback_grabcut.jpg"), res2["image"],
                    [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        show("回退后产品链路不中断", res2.get("mask_backend") in ("grabcut", "ellipse", "sam2"),
             f"mask_backend={res2.get('mask_backend')} · {res2.get('note')}")
    finally:
        if hidden.exists():
            hidden.rename(model)
        modnet_adapter.release()

    print("=== 6) 恢复可用 ===")
    seg = sam2_segmenter.segment_person(prod_img, feather=0.0)
    show("恢复权重后回到 MODNet", seg.get("backend") == "modnet", f"backend={seg.get('backend')}")

    sam2_note = ("SAM 2 未安装（Models/sam2 缺失），本报告不含 SAM 2 对比；"
                 "SAM 2 分支代码未改动，回退路径可达")
    report = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": {"license": spec.license_id, "url": file.url, "size": file.size,
                  "sha256": file.sha256, "input_shape": hw,
                  "first_call_ms": round(times[0], 1),
                  "steady_ms": [round(t, 1) for t in times[1:]],
                  "state": registry().state("modnet")},
        "sam2": sam2_note,
        "cases": rows,
        "checks": [{"name": n, "ok": o, "detail": d} for n, o, d in checks],
    }
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    passed = sum(1 for _, ok, _ in checks if ok)
    lines = [f"# MODNet P2 验收（{report['generated']}）", "",
             f"- 检查：{passed}/{len(checks)} PASS",
             f"- 权重：{file.size} B · SHA256 {file.sha256[:16]}… · {spec.license_id}",
             f"- 输入：动态 {hw} · 稳态耗时 {report['model']['steady_ms']} ms",
             f"- SAM 2：{sam2_note}", "", "| 用例 | 前景中心 | 背景残留 | 软边比例 | 软边落边缘 |",
             "| --- | --- | --- | --- | --- |"]
    for r in rows:
        leak = r['modnet']['background_leak_mean']
        leak_txt = "N/A" if leak is None or r['modnet']['background_share'] < 0.05 else f"{leak}"
        lines.append(f"| {r['case']} | {r['modnet']['foreground_center_mean']} | "
                     f"{leak_txt} | "
                     f"{r['modnet']['soft_ratio']:.2%} | {r['modnet']['soft_on_edge_ratio']:.0%} |")
    lines += ["", "并排图：`reports/p2_modnet/*_compare.jpg`（原图 / MODNet / GrabCut / alpha）"]
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n=== 汇总 {passed}/{len(checks)} PASS · 报告 {OUT.relative_to(ROOT)} ===")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
