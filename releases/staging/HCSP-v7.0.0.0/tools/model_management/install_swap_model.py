"""安装/登记更大的换脸模型（画质升级通道）。

用法：
    python -m tools.install_swap_model                     # 下载并启用 hyperswap_1c_256
    python -m tools.install_swap_model alphaface_256       # 换用 AlphaFace 256
    python -m tools.install_swap_model --list              # 看可选模型与当前状态
    python -m tools.install_swap_model --register D:\\x\\my.onnx --name my_256 --family hyperswap
    python -m tools.install_swap_model --use inswapper_128 # 切回原 128 模型
    python -m tools.install_swap_model --verify-only       # 只跑一次换脸自检

做的事：
1. 从 FaceFusion 官方资产库下载 ONNX（断点续传，SHA256 记录）；
2. 通过 ``ModelManager.register_version`` 写进 ``Models/versions.json``，
   并把 ``family`` 一起登记（引擎靠它选对齐模板/归一化）；
3. 建立 ORT 会话校验输入输出，再用演示素材真实跑一次换脸并保存结果。

模型许可：hyperswap / alphaface 来自 FaceFusion 资产库，商用前请自行核对上游条款；
inswapper 与 ArcFace 仍是非商业研究许可。
"""
from __future__ import annotations

import argparse
import sys
import time
import urllib.request
from pathlib import Path

from app.core import models, swap_models
from app.core.model_install import download
from app.core.model_manager import manager as model_manager
from app.core.paths import CACHE_DIR, MODELS_DIR

# 官方资产库（与 FaceFusion 3.3.0 / master 的 create_static_model_set 一致）
CATALOG: dict[str, dict] = {
    "hyperswap_1c_256": {
        "url": "https://github.com/facefusion/facefusion-assets/releases/download/"
               "models-3.3.0/hyperswap_1c_256.onnx",
        "family": "hyperswap", "label": "HyperSwap 1C 256",
    },
    "hyperswap_1b_256": {
        "url": "https://github.com/facefusion/facefusion-assets/releases/download/"
               "models-3.3.0/hyperswap_1b_256.onnx",
        "family": "hyperswap", "label": "HyperSwap 1B 256",
    },
    "hyperswap_1a_256": {
        "url": "https://github.com/facefusion/facefusion-assets/releases/download/"
               "models-3.3.0/hyperswap_1a_256.onnx",
        "family": "hyperswap", "label": "HyperSwap 1A 256",
    },
    "alphaface_256": {
        "url": "https://github.com/facefusion/facefusion-assets/releases/download/"
               "models-3.9.0/alphaface_256.onnx",
        "family": "alphaface", "label": "AlphaFace 256",
    },
}

DEFAULT_MODEL = "hyperswap_1c_256"


def _remote_size(url: str, timeout: float = 20.0) -> int:
    """用 HEAD 拿 Content-Length；失败返回 0（下载函数会退回响应头估算）。"""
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


def list_models() -> int:
    try:
        active = model_manager.current("inswapper")
        path = model_manager.active_path("inswapper")
    except Exception:
        active, path = "", MODELS_DIR / "inswapper_128.onnx"
    print(f"当前换脸版本：{active or '(未登记)'} → {path}")
    print("可选模型：")
    for name, meta in CATALOG.items():
        spec = swap_models.get(name)
        dst = MODELS_DIR / f"{name}.onnx"
        state = "已下载" if dst.exists() else "未下载"
        size = _remote_size(meta["url"])
        print(f"  - {name:<18} {meta['label']:<16} "
              f"{spec.size if spec else '?'}px  自动增强 "
              f"{spec.default_boost if spec else '?'}px  约 {size / 1048576:.0f} MB  [{state}]")
    print("  - inswapper_128     inswapper 128（基线）  128px  自动增强 256px")
    return 0


def register(path: Path, name: str, family: str) -> dict:
    if not path.exists():
        raise SystemExit(f"[失败] 文件不存在：{path}")
    digest = models.sha256_file(path)
    size = path.stat().st_size
    spec = swap_models.spec_for(path.name, family or name)
    if spec is None:
        print(f"[警告] 无法识别 {path.name} 属于哪个模型族；请用 --family 指定 "
              f"{'/'.join(swap_models.supported_keys())}")
    elif not spec.supported:
        print(f"[警告] {spec.display} 当前引擎不支持：{spec.reason}")
    entry = model_manager.register_version(
        "inswapper", name, path, sha256=digest, size=size,
        family=(spec.family if spec else family), notes=f"导入 {path.name}",
        set_current=True)
    print(f"[OK] 已登记版本 {name}：{entry.get('path')}（{size / 1048576:.1f} MB，"
          f"family={entry.get('family', '-')}，SHA256 {digest[:12]}…）")
    return entry


def _active_name() -> str:
    try:
        return (model_manager.current("inswapper") or "unknown").replace("/", "_")
    except Exception:
        return "unknown"


def verify_demo() -> int:
    """真实跑一次换脸：会话校验 + 演示素材 + 计时 + 保存结果。"""
    from app.core.media import imread_unicode, imwrite_unicode
    from app.core.paths import ASSETS_DIR
    from app.core.swap import SwapEngine

    src = ASSETS_DIR / "demo" / "source_face.jpg"
    tgt = ASSETS_DIR / "demo" / "target_group.jpg"
    eng = SwapEngine()
    print(f"[状态] {eng.status.reason} · {eng.status.detail}")
    if not eng.status.swap_ready:
        print("[失败] 换脸引擎未就绪，先处理上面的原因。")
        return 2
    if not src.exists() or not tgt.exists():
        print("[跳过] 缺少演示素材 assets/demo，无法做真实换脸自检。")
        return 0
    t0 = time.time()
    source = eng.prepare_source(src)
    if source is None:
        print("[失败] 来源照片里没有找到人脸")
        return 3
    target = imread_unicode(str(tgt))
    faces = eng.detect(target)
    print(f"[检测] 目标图 {len(faces)} 张脸；首次加载 {time.time() - t0:.2f}s")
    t1 = time.time()
    out, count = eng.swap_image(target, source)
    dt = time.time() - t1
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"quality_{_active_name()}.jpg"
    imwrite_unicode(path, out, quality=95)
    info = eng.last_swap_info or {}
    print(f"[换脸] {count} 张脸，{dt:.2f}s（{dt / max(1, count):.2f}s/脸）；"
          f"阶段耗时 {info.get('stage_ms')}")
    print(f"[结果] {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="安装/登记更大的换脸模型")
    parser.add_argument("model", nargs="?", default="", help="模型名，如 hyperswap_1c_256")
    parser.add_argument("--list", action="store_true", help="列出可选模型")
    parser.add_argument("--register", default="", help="登记本地 ONNX 文件路径")
    parser.add_argument("--name", default="", help="登记时使用的版本名")
    parser.add_argument("--family", default="", help="登记时指定模型族")
    parser.add_argument("--use", default="", help="只切换已登记的版本（不下载）")
    parser.add_argument("--verify-only", action="store_true", help="只跑换脸自检")
    parser.add_argument("--no-verify", action="store_true", help="安装后不跑自检")
    args = parser.parse_args(argv)

    if args.list:
        return list_models()

    if args.use:
        res = model_manager.swap_model("inswapper", args.use)
        print(f"[{'OK' if res.get('ok') else '失败'}] {res.get('message')}")
        return 0 if res.get("ok") else 1

    if args.register:
        name = args.name or Path(args.register).stem
        register(Path(args.register), name, args.family)
        return 0 if args.no_verify else verify_demo()

    if args.verify_only:
        return verify_demo()

    name = args.model or DEFAULT_MODEL
    if name == "inswapper_128":
        register(MODELS_DIR / "inswapper_128.onnx", "inswapper_128", "inswapper")
        return 0 if args.no_verify else verify_demo()

    meta = CATALOG.get(name)
    if not meta:
        print(f"[失败] 未知模型：{name}；可选：{', '.join(CATALOG)}")
        return 1

    dst = MODELS_DIR / f"{name}.onnx"
    spec = swap_models.get(name)
    expect = _remote_size(meta["url"])
    print(f"[1/3] 下载 {meta['label']}（约 {expect / 1048576:.0f} MB）→ {dst}")
    if dst.exists() and expect and dst.stat().st_size >= expect * 0.98:
        print("      已存在且体积一致，跳过下载。")
    elif not download(meta["url"], dst, expect, meta["label"], _progress):
        print("\n[失败] 下载未完成；可重跑本命令续传。")
        return 1
    print(f"\n      完成：{dst.stat().st_size / 1048576:.1f} MB")

    print("[2/3] 登记版本（写 Models/versions.json）")
    register(dst, name, meta["family"])

    print("[3/3] 建立会话并做真实换脸自检")
    res = model_manager.swap_model("inswapper", name)
    if not res.get("ok"):
        print(f"[失败] 会话校验没通过：{res.get('message')}")
        print("       已自动回滚到上一个版本，程序仍可用。")
        return 2
    print(f"      {res.get('message')}")
    if spec:
        print(f"      规模：{spec.size}px，自动像素增强 {spec.default_boost}px；{spec.note}")
    return 0 if args.no_verify else verify_demo()


if __name__ == "__main__":
    raise SystemExit(main())