"""安装/登记更强的人脸修复模型（CodeFormer / GPEN）。

用法：
    python -m tools.install_restore_model                # 默认装 CodeFormer
    python -m tools.install_restore_model gpen_bfr_512
    python -m tools.install_restore_model --list
    python -m tools.install_restore_model --use gfpgan_1.4   # 切回原 GFPGAN
    python -m tools.install_restore_model --verify-only

流程：下载 → 登记到 ``models.gfpgan.versions``（带 family）→ 建立会话校验
→ 在演示素材上真实跑一次修复并输出前后清晰度对比。
许可：CodeFormer（NTU S-Lab）、GPEN（yangxy）均为研究用途许可，商用前请自行核对上游。
"""
from __future__ import annotations

import argparse
import sys
import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np

from app.core import models, restore_models
from app.core.media import imread_unicode, imwrite_unicode
from app.core.model_install import download
from app.core.model_manager import manager as model_manager
from app.core.paths import ASSETS_DIR, CACHE_DIR, MODELS_DIR

CATALOG: dict[str, dict] = {
    "codeformer": {
        "url": "https://github.com/facefusion/facefusion-assets/releases/download/"
               "models-3.0.0/codeformer.onnx",
        "family": "codeformer", "label": "CodeFormer",
    },
    "gpen_bfr_512": {
        "url": "https://github.com/facefusion/facefusion-assets/releases/download/"
               "models-3.0.0/gpen_bfr_512.onnx",
        "family": "gpen", "label": "GPEN-BFR 512",
    },
    "gpen_bfr_256": {
        "url": "https://github.com/facefusion/facefusion-assets/releases/download/"
               "models-3.0.0/gpen_bfr_256.onnx",
        "family": "gpen", "label": "GPEN-BFR 256",
    },
    "gfpgan_1.4": {
        "url": "https://github.com/facefusion/facefusion-assets/releases/download/"
               "models-3.0.0/gfpgan_1.4.onnx",
        "family": "gfpgan", "label": "GFPGAN 1.4（基线）",
    },
}

DEFAULT_MODEL = "codeformer"


def _remote_size(url: str, timeout: float = 20.0) -> int:
    try:
        req = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": "NightSpirit-Installer/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.headers.get("Content-Length") or 0)
    except Exception:
        return 0


def _progress(label: str, pct: float, done: float, total: float) -> None:
    if total:
        sys.stdout.write(f"\r  {label}  {pct:5.1f}%  {done:7.1f}/{total:7.1f} MB")
    else:
        sys.stdout.write(f"\r  {label}  {done:7.1f} MB")
    sys.stdout.flush()


def _sharp(image: np.ndarray, face) -> float:
    x, y, w, h = [int(round(v)) for v in face.box]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(image.shape[1], x + w), min(image.shape[0], y + h)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return 0.0
    gray = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def list_models() -> int:
    try:
        active = model_manager.current("gfpgan")
        path = model_manager.active_path("gfpgan")
    except Exception:
        active, path = "", MODELS_DIR / "gfpgan_1.4.onnx"
    spec = restore_models.spec_for(Path(str(path)).name) if path else None
    print(f"当前修复版本：{active or '(未登记)'} → {path}")
    print(f"识别到的规格：{spec.display if spec else '未知'}（{spec.size if spec else '?'}px）")
    print("可选修复模型：")
    for name, meta in CATALOG.items():
        dst = MODELS_DIR / f"{name}.onnx"
        size = _remote_size(meta["url"])
        state = "已下载" if dst.exists() else "未下载"
        print(f"  - {name:<16} {meta['label']:<18} 约 {size / 1048576:.0f} MB  [{state}]")
    return 0


def register(path: Path, name: str, family: str) -> dict:
    if not path.exists():
        raise SystemExit(f"[失败] 文件不存在：{path}")
    digest = models.sha256_file(path)
    size = path.stat().st_size
    entry = model_manager.register_version(
        "gfpgan", name, path, sha256=digest, size=size,
        family=family, notes=f"导入 {path.name}", set_current=True)
    print(f"[OK] 已登记修复版本 {name}：{entry.get('path')}"
          f"（{size / 1048576:.1f} MB，family={entry.get('family')}，SHA256 {digest[:12]}…）")
    return entry


def verify_demo() -> int:
    """在演示素材上跑一次真实修复，输出修复前后清晰度。"""
    from app.core.swap import SwapEngine

    src = ASSETS_DIR / "demo" / "target_group.jpg"
    if not src.exists():
        print("[跳过] 缺少演示素材 assets/demo/target_group.jpg")
        return 0
    eng = SwapEngine()
    if not eng.ensure_loaded():
        print(f"[失败] 引擎未就绪：{eng.status.detail}")
        return 2
    image = imread_unicode(str(src))
    faces = eng.detect(image)
    if not faces:
        print("[跳过] 目标图没有检测到人脸")
        return 0
    spec = eng.restore_spec()
    print(f"[修复] 当前模型：{spec.display if spec else '未知'}")
    t0 = time.time()
    fixed = eng._restore_one(image, faces[0].landmark, strength=1.0)
    dt = time.time() - t0
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    name = (model_manager.current("gfpgan") or "unknown").replace("/", "_")
    out = CACHE_DIR / f"restore_{name}.jpg"
    imwrite_unicode(out, fixed, quality=95)
    d = np.abs(fixed.astype(np.int16) - image.astype(np.int16))
    print(f"[结果] {dt:.2f}s（单脸）；人脸清晰度 {_sharp(image, faces[0]):.0f} → "
          f"{_sharp(fixed, faces[0]):.0f}；改动像素 "
          f"{float((d.max(axis=2) > 2).mean() * 100):.2f}%")
    print(f"[产出] {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="安装/登记人脸修复模型")
    parser.add_argument("model", nargs="?", default="", help="模型名，如 codeformer")
    parser.add_argument("--list", action="store_true", help="列出可选模型")
    parser.add_argument("--use", default="", help="只切换已登记的版本（不下载）")
    parser.add_argument("--verify-only", action="store_true", help="只跑修复自检")
    parser.add_argument("--no-verify", action="store_true", help="安装后不跑自检")
    args = parser.parse_args(argv)

    if args.list:
        return list_models()
    if args.use:
        res = model_manager.swap_model("gfpgan", args.use)
        print(f"[{'OK' if res.get('ok') else '失败'}] {res.get('message')}")
        return 0 if res.get("ok") else 1
    if args.verify_only:
        return verify_demo()

    name = args.model or DEFAULT_MODEL
    meta = CATALOG.get(name)
    if not meta:
        print(f"[失败] 未知模型：{name}；可选：{', '.join(CATALOG)}")
        return 1
    dst = MODELS_DIR / f"{name}.onnx"
    spec = restore_models.get(name)
    expect = _remote_size(meta["url"])
    print(f"[1/3] 下载 {meta['label']}（约 {expect / 1048576:.0f} MB）→ {dst}")
    if dst.exists() and expect and dst.stat().st_size >= expect * 0.98:
        print("      已存在且体积一致，跳过下载。")
    elif not download(meta["url"], dst, expect, meta["label"], _progress):
        print("\n[失败] 下载未完成；可重跑本命令续传。")
        return 1
    print(f"\n      完成：{dst.stat().st_size / 1048576:.1f} MB")

    print("[2/3] 登记版本并校验会话")
    register(dst, name, meta["family"])
    res = model_manager.swap_model("gfpgan", name)
    if not res.get("ok"):
        print(f"[失败] 会话校验没通过：{res.get('message')}")
        print("       已回滚到上一版本，程序仍可用。")
        return 2
    print(f"      {res.get('message')}")
    if spec:
        print(f"      规格：{spec.size}px，{spec.note}")
    print("[3/3] 真实修复自检")
    return 0 if args.no_verify else verify_demo()


if __name__ == "__main__":
    raise SystemExit(main())