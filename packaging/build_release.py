"""构建 Windows 安装包：主程序 + 卸载器 + TOTP 安装器。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
PAYLOAD = ROOT / "build_payload"
DIST = ROOT / "dist"
BUILD = ROOT / "build"

# 随安装包内置的人脸合成资源；基础分析 AI（Qwen3-VL-2B）与本地生成型大模型不在其中。
MODEL_BUNDLE_FILES = (
    "Models/versions.json",
    "Models/face_detection_yunet_2023mar.onnx",
    "Models/insightface/arcface_w600k_r50.onnx",
    "Models/inswapper_128.onnx",
    "Models/inswapper_emap.npy",
    "Models/gfpgan_1.4.onnx",
    "Models/opencv_faces/deploy.prototxt",
    "Models/opencv_faces/res10_300x300_ssd_iter_140000.caffemodel",
)
MODEL_REQUIRED_FILES = (
    "Models/face_detection_yunet_2023mar.onnx",
    "Models/insightface/arcface_w600k_r50.onnx",
    "Models/inswapper_128.onnx",
    "Models/inswapper_emap.npy",
    "Models/gfpgan_1.4.onnx",
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_versions() -> None:
    """构建前版本一致性门禁：运行时常量、三个 Windows 版本资源必须一致。"""
    import re

    paths_py = (ROOT / "app" / "core" / "paths.py").read_text("utf-8")
    match = re.search(
        r'APP_VERSION\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)"', paths_py)
    if not match:
        raise SystemExit("无法从 app/core/paths.py 解析 APP_VERSION")
    version = match.group(1)
    parts = [int(x) for x in version.split(".")]
    if len(parts) not in (3, 4):
        raise SystemExit(f"APP_VERSION 必须为 x.y.z 或 x.y.z.w：{version}")
    parts += [0] * (4 - len(parts))
    expected_tuple = f"({parts[0]}, {parts[1]}, {parts[2]}, {parts[3]})"
    expected_text = ".".join(str(x) for x in parts)
    problems: list[str] = []
    for name in ("version_app.txt", "version_installer.txt", "version_uninstaller.txt"):
        path = PACKAGING / name
        if not path.is_file():
            problems.append(f"{name}: 文件缺失")
            continue
        text = path.read_text("utf-8")
        if expected_tuple not in text:
            problems.append(f"{name}: 缺少版本元组 {expected_tuple}")
        if f"'{expected_text}'" not in text:
            problems.append(f"{name}: 缺少版本字符串 '{expected_text}'")
    if problems:
        raise SystemExit("版本一致性检查未通过（构建已停止）：\n  " + "\n  ".join(problems))
    print(f"      版本一致：APP_VERSION={version} / Windows 文件版本 {expected_text}", flush=True)


def verify_bundled_assets() -> None:
    """构建前硬门禁：随包模型、哈希、ffmpeg、虚拟摄像头必须齐全。

    发布版不在运行时下载模型；如果这里的哈希为空或与文件不一致，
    安装包就无法证明模型完整性，直接停止构建。
    """
    print("[0/5] 随包资源预检", flush=True)
    missing = [rel for rel in MODEL_BUNDLE_FILES if not (ROOT / rel).is_file()]
    if missing:
        raise SystemExit("缺少随包资源（构建已停止）：\n  " + "\n  ".join(missing) +
                         "\n开发机可先运行： .\\.venv\\Scripts\\python.exe -m tools.fetch_models --all")

    manifest_path = ROOT / "Models" / "versions.json"
    try:
        manifest = json.loads(manifest_path.read_text("utf-8"))
    except Exception as exc:
        raise SystemExit(f"无法读取 {manifest_path}：{exc}")
    problems: list[str] = []
    for key, block in sorted((manifest.get("models") or {}).items()):
        for ver in block.get("versions") or []:
            rel = str(ver.get("path") or "")
            normalized = rel.replace("\\", "/").removeprefix("Models/")
            path = (ROOT / "Models" / normalized).resolve()
            if not path.is_relative_to((ROOT / "Models").resolve()):
                problems.append(f"{key}: 版本路径越出 Models 目录：{rel}")
                continue
            if not path.is_file():
                problems.append(f"{key}: 文件缺失 {rel}")
                continue
            expected = str(ver.get("sha256") or "")
            if not expected:
                problems.append(f"{key}: sha256 为空")
                continue
            got = _sha256(path)
            if got.lower() != expected.lower():
                problems.append(f"{key}: sha256 不一致（清单 {expected[:12]}…，"
                                f"实际 {got[:12]}…）")
            size = int(ver.get("size") or 0)
            if size and size != path.stat().st_size:
                problems.append(f"{key}: size 不一致（清单 {size}，"
                                f"实际 {path.stat().st_size}）")

    try:
        import imageio_ffmpeg
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        ffmpeg = ""
        problems.append(f"imageio-ffmpeg 不可用：{exc}")
    if not ffmpeg or not Path(ffmpeg).is_file():
        problems.append("随包 ffmpeg 二进制缺失")
    dll = ROOT / "vendor" / "obs-virtualcam" / "obs-virtualcam-module64.dll"
    if not dll.is_file():
        problems.append("OBS 虚拟摄像头 DLL 缺失")
    else:
        hash_file = dll.parent / "sha256.txt"
        declared = ""
        try:
            for line in hash_file.read_text("utf-8").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[-1].lstrip("*") == dll.name:
                    declared = parts[0].lower()
                    break
        except Exception:
            declared = ""
        if not declared:
            problems.append("虚拟摄像头哈希清单缺失或未登记（vendor/obs-virtualcam/sha256.txt）")
        elif _sha256(dll) != declared:
            problems.append(
                "虚拟摄像头 DLL 哈希不一致（请运行 tools/stamp_vendor_hash.py 重建清单）")
    for rel in ("app/resources/功能说明书.html",
                "app/resources/certs/AmazonRootCA1.pem",
                "app/resources/licenses/manifest.json",
                "app/resources/icons/overview.svg"):
        if not (ROOT / rel).is_file():
            problems.append(f"内置资源缺失：{rel}")

    if problems:
        raise SystemExit("随包资源预检未通过（构建已停止）：\n  " + "\n  ".join(problems) +
                         "\n请先运行： .\\.venv\\Scripts\\python.exe -m tools.stamp_model_hashes")
    print(f"      模型 {len(MODEL_BUNDLE_FILES)} 个、ffmpeg、虚拟摄像头、内置文档均已就绪",
          flush=True)


def stage_models() -> None:
    """把源目录 Models 中的已知人脸模型复制到安装载荷。

    只复制固定清单，避免把用户自选/测试模型误打进发布包；
    缺少必需模型时直接失败，防止出现“界面能开但换脸不可用”的包。
    """
    missing = [rel for rel in MODEL_REQUIRED_FILES if not (ROOT / rel).is_file()]
    if missing:
        raise SystemExit(
            "缺少随包人脸模型：\n  " + "\n  ".join(missing) +
            "\n开发机请先运行： .\\.venv\\Scripts\\python.exe -m tools.fetch_models --all")
    dst_root = PAYLOAD / "Models"
    total = 0
    for rel in MODEL_BUNDLE_FILES:
        src = ROOT / rel
        if not src.is_file():
            continue
        dst = dst_root / Path(rel).relative_to("Models")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        total += src.stat().st_size
    print(f"      人脸模型已随包：{total / 1024 / 1024:.1f} MB", flush=True)


def run(args: list[str], log_path: Path) -> None:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean"] + args
    print(">", " ".join(cmd), flush=True)
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {' '.join(cmd)}\n")
        log.flush()
        result = subprocess.run(cmd, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"PyInstaller 失败：{args[-1]}，日志见 {log_path}")


def _flatten_onedir() -> None:
    """把 PyInstaller onedir 产物平铺到 PAYLOAD 根。

    onedir 输出在 ``build_payload/夜灵 AI Face Studio/``（exe + _internal/）；
    平铺后安装器 ``payload_dir()`` 仍按根目录查找 APP_EXE，安装后布局与
    onefile 一致（exe 在安装目录根，``APP_ROOT`` 不变）。
    """
    onedir_dir = PAYLOAD / "夜灵 AI Face Studio"
    if not onedir_dir.is_dir():
        raise SystemExit("onedir 构建产物目录缺失")
    for item in onedir_dir.iterdir():
        dst = PAYLOAD / item.name
        if dst.exists():
            if dst.is_dir():
                shutil.rmtree(dst, ignore_errors=True)
            else:
                dst.unlink()
        shutil.move(str(item), str(dst))
    shutil.rmtree(onedir_dir, ignore_errors=True)
    internal = PAYLOAD / "_internal"
    if not internal.is_dir():
        raise SystemExit("onedir 构建缺少 _internal 依赖目录")
    print(f"      onedir 依赖目录已平铺：{internal.name}", flush=True)


def _prepare_output_dir(path: Path) -> Path | None:
    """Preserve any prior build output instead of recursively deleting it."""
    backup = None
    if path.exists():
        backup = path.with_name(f"{path.name}.previous_{time.time_ns()}")
        path.replace(backup)
    path.mkdir(parents=True, exist_ok=True)
    return backup


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 Windows 安装包")
    parser.add_argument("--layout", choices=("onefile", "onedir"), default="onefile",
                        help="主程序打包形态：onefile（单文件，默认）或 onedir（文件夹）")
    parser.add_argument("--preflight-only", action="store_true",
                        help="只做随包资源预检，不清理目录、不构建")
    args = parser.parse_args()
    if shutil.which("powershell") is None and os.name != "nt":
        raise SystemExit("当前构建脚本仅支持 Windows")
    verify_versions()
    verify_bundled_assets()
    if args.preflight_only:
        print("预检通过；未执行构建。", flush=True)
        return 0
    for path in (BUILD, PAYLOAD, DIST):
        _prepare_output_dir(path)
    log = BUILD / "release.log"
    log.write_text("NightSpirit AI Face Studio build log\n", encoding="utf-8")

    print("[1/4] 生成图标", flush=True)
    subprocess.run([sys.executable, "-m", "tools.make_icon"], cwd=str(ROOT), check=True)

    spec_file = PACKAGING / ("app_onedir.spec" if args.layout == "onedir" else "app.spec")
    print(f"[2/4] 构建主程序（{args.layout}）", flush=True)
    run(["--distpath", str(PAYLOAD), "--workpath", str(BUILD / "app"),
         str(spec_file)], log)
    if args.layout == "onedir":
        _flatten_onedir()
    app_exe = PAYLOAD / "夜灵 AI Face Studio.exe"
    if not app_exe.exists():
        raise SystemExit("主程序构建产物缺失")

    print("[3/4] 构建卸载器", flush=True)
    run(["--distpath", str(PAYLOAD), "--workpath", str(BUILD / "uninstaller"),
         str(PACKAGING / "uninstaller.spec")], log)
    uninstall_exe = PAYLOAD / "卸载.exe"
    if not uninstall_exe.exists():
        raise SystemExit("卸载器构建产物缺失")

    print("[4/4] 构建安装程序", flush=True)
    # 人脸合成模型作为安装载荷随包，安装在 Models 目录；不塞进主程序 onefile，
    # 避免每次启动都解包近 1 GB 模型。
    print("      暂存人脸合成模型", flush=True)
    stage_models()
    run(["--distpath", str(DIST), "--workpath", str(BUILD / "installer"),
         str(PACKAGING / "installer.spec")], log)
    installer = DIST / "夜灵 AI Face Studio 安装程序.exe"
    if not installer.exists():
        raise SystemExit("安装程序构建产物缺失")

    digest = hashlib.sha256(installer.read_bytes()).hexdigest()
    (DIST / "SHA256.txt").write_text(f"{digest}  {installer.name}\n", encoding="utf-8")
    print(f"完成：{installer.relative_to(ROOT)}")
    print(f"打包形态：{args.layout}")
    print(f"大小：{installer.stat().st_size / 1024 / 1024:.1f} MB")
    print(f"SHA256：{digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
