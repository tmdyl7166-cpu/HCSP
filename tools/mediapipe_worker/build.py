"""构建 MediaPipeWorker（独立 venv + PyInstaller onedir），产物落 ``<root>/MediaPipeWorker``。

为什么要独立构建：MediaPipe 0.10.21 依赖 numpy<2 与自带 opencv-contrib，和主程序
（OpenCV 4.14 / NumPy 2.5.5 / onnxruntime 1.32）不能共存。这里用
``Cache/mediapipe_build/venv``（Cache 已被 .gitignore 忽略），主程序环境零改动。

用法::

    python tools/mediapipe_worker/build.py            # 首次构建（装依赖较慢）
    python tools/mediapipe_worker/build.py --skip-install   # 依赖已装好，只重打包

产物：
    <root>/MediaPipeWorker/MediaPipeWorker.exe + _internal/ + probe_face.jpg
安装器/发布脚本按 ``MediaPipeWorker`` 目录名整目录复制，运行时由
``app.core.mediapipe_sidecar`` 直接启动 exe（目标机不需要 Python）。
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
VENV = ROOT / "Cache" / "mediapipe_build" / "venv"
WORK = ROOT / "Cache" / "mediapipe_build" / "pyi"
DIST = HERE / "dist"
TARGET = ROOT / "MediaPipeWorker"
BASE_PYTHON = ROOT / ".venv-build" / "Scripts" / "python.exe"
REQ = HERE / "requirements-worker.txt"


def _run(cmd: list[str], **kw) -> None:
    print("+", " ".join(cmd))
    subprocess.run(cmd, check=True, **kw)


def ensure_venv() -> Path:
    py = VENV / "Scripts" / "python.exe"
    if not py.is_file():
        if not BASE_PYTHON.is_file():
            raise SystemExit(f"缺少基础解释器：{BASE_PYTHON}")
        _run([str(BASE_PYTHON), "-m", "venv", str(VENV)])
    return py


def install_deps(py: Path) -> None:
    _run([str(py), "-m", "pip", "install", "--upgrade", "pip"], stdout=subprocess.DEVNULL)
    _run([str(py), "-m", "pip", "install", "--no-input", "-r", str(REQ)])


def build(py: Path) -> Path:
    if DIST.exists():
        shutil.rmtree(DIST)
    _run([
        str(py), "-m", "PyInstaller", "--noconfirm", "--onedir",
        "--name", "MediaPipeWorker",
        "--distpath", str(DIST), "--workpath", str(WORK),
        "--specpath", str(WORK.parent),
        "--add-data", f"{HERE / 'probe_face.jpg'};.",
        "--collect-all", "mediapipe",
        "--exclude-module", "jax", "--exclude-module", "jaxlib",
        "--exclude-module", "torch", "--exclude-module", "tensorflow",
        "--exclude-module", "tkinter",
        str(HERE / "worker.py"),
    ])
    out = DIST / "MediaPipeWorker"
    # 探活样本必须与 exe 同级（客户端 selftest 从这里读）
    shutil.copy2(HERE / "probe_face.jpg", out / "probe_face.jpg")
    return out


def publish(out: Path) -> None:
    if TARGET.exists():
        shutil.rmtree(TARGET)
    shutil.copytree(out, TARGET)
    size = sum(p.stat().st_size for p in TARGET.rglob("*") if p.is_file()) / 1048576
    print(f"已发布：{TARGET} · {size:.1f} MB")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-install", action="store_true", help="跳过依赖安装（已装好时）")
    ap.add_argument("--skip-publish", action="store_true", help="只构建，不复制到项目根")
    args = ap.parse_args()
    py = ensure_venv()
    if not args.skip_install:
        install_deps(py)
    out = build(py)
    if not args.skip_publish:
        publish(out)
    print("完成。验证：MediaPipeWorker\\MediaPipeWorker.exe --model <task> --selftest")
    return 0


if __name__ == "__main__":
    sys.exit(main())
