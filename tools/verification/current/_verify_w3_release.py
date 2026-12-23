"""W3 验证：重建后的发布包大小 / SHA256 / 文件版本 / 归档内容。

主程序从安装器归档提取到临时文件后校验，不依赖已清理的 build_payload。
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.core.paths import APP_VERSION  # noqa: E402

EXPECTED_VERSION = f"{APP_VERSION}.0"
DIST = ROOT / "dist"
INSTALLER = DIST / "夜灵 AI Face Studio 安装程序.exe"
TMP_APP = ROOT / "Cache" / "_w3_payload_app.exe"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        RESULTS.append((name, True, str(fn() or "")))
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def file_version(path: Path) -> str:
    """读 VS_FIXEDFILEINFO 的 FileVersionMS/LS（不依赖 pywin32）。"""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415
    ver = ctypes.WinDLL("version", use_last_error=True)
    size = ver.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        raise RuntimeError("无版本资源")
    buf = ctypes.create_string_buffer(size)
    if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
        raise RuntimeError("GetFileVersionInfoW 失败")
    ptr = ctypes.c_void_p()
    length = wintypes.UINT()
    if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
        raise RuntimeError("VerQueryValueW 失败")
    words = ctypes.cast(ptr, ctypes.POINTER(wintypes.DWORD))
    ms, ls = words[2], words[3]
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"


def toc_names(path: Path) -> list[str]:
    from PyInstaller.archive.readers import CArchiveReader  # noqa: PLC0415
    reader = CArchiveReader(str(path))
    toc = reader.toc
    return list(toc) if isinstance(toc, dict) else [e[-1] for e in toc]


def c_size() -> str:
    size = INSTALLER.stat().st_size
    assert size > 900 * 1024 * 1024, f"安装包过小：{size}"
    return f"{size} 字节（{size / 1024 / 1024:.1f} MB）"


def c_sha() -> str:
    recorded = (DIST / "SHA256.txt").read_text("utf-8")
    actual = sha256(INSTALLER)
    assert actual in recorded, f"SHA256 不一致：{actual} vs {recorded.strip()}"
    return actual


def payload_app() -> Path:
    """从安装器归档提取随包主程序，避免依赖已清理的 build_payload。"""
    if TMP_APP.exists() and TMP_APP.stat().st_size > 100 * 1024 * 1024:
        return TMP_APP
    from PyInstaller.archive.readers import CArchiveReader  # noqa: PLC0415

    reader = CArchiveReader(str(INSTALLER))
    key = next((k for k in reader.toc
                if k.replace("\\", "/") == "payload/夜灵 AI Face Studio.exe"), None)
    assert key, "安装器归档中找不到 payload/夜灵 AI Face Studio.exe"
    # 构建后按流程会清理 Cache/，这里先确保临时目录存在再写提取产物。
    TMP_APP.parent.mkdir(parents=True, exist_ok=True)
    TMP_APP.write_bytes(reader.extract(key))
    return TMP_APP


def c_version() -> str:
    app_exe = payload_app()
    v_app = file_version(app_exe)
    v_inst = file_version(INSTALLER)
    assert v_app == EXPECTED_VERSION, v_app
    assert v_inst == EXPECTED_VERSION, v_inst
    return f"主程序 {v_app} / 安装器 {v_inst}"


def c_app_archive() -> str:
    names = toc_names(payload_app())
    joined = "\n".join(names)
    must = ["ffmpeg", "obs-virtualcam-module64.dll", "Qt6Core.dll", "onnxruntime",
            "功能说明书.html", "AmazonRootCA1.pem"]
    missing = [m for m in must if m not in joined]
    assert not missing, f"主程序归档缺少：{missing}"
    # v6.2.5：导航 SVG 图标与 QtSvg 必须随包（否则侧栏只能回退 Unicode 字形）
    norm = joined.replace("\\", "/")
    for svg in ("app/resources/icons/overview.svg",
                "app/resources/icons/ai.svg",
                "app/resources/icons/ar.svg",
                "app/resources/icons/outputs.svg",
                "app/resources/icons/camera.svg",
                "app/resources/icons/settings.svg"):
        assert svg in norm, f"主程序归档缺少导航图标：{svg}"
    assert "Qt6Svg" in joined or "QtSvg" in joined, "主程序归档缺少 QtSvg"
    cv2_ok = any("cv2" in n or "opencv" in n for n in names)
    assert cv2_ok, "主程序归档缺少 OpenCV"
    banned = [n for n in names
              if n.startswith("Models\\") or n.startswith("Models/")
              or ".gguf" in n or "ollama" in n.lower() or "blobs" in n]
    assert not banned, f"主程序归档含不该打包的内容：{banned[:5]}"
    return (f"{len(names)} 项；ffmpeg/OBS DLL/Qt/QtSvg/OpenCV/ORT/说明书/6 个导航图标齐全；"
            "无 Models/ollama/.gguf")


def c_installer_archive() -> str:
    names = [n.replace("\\", "/") for n in toc_names(INSTALLER)]
    joined = "\n".join(names)
    must = ["payload/夜灵 AI Face Studio.exe", "payload/卸载.exe", "payload/Models/"]
    missing = [m for m in must if m not in joined]
    assert not missing, f"安装器归档缺少：{missing}"
    models = [n for n in names if n.startswith("payload/Models/")]
    assert len(models) >= 8, f"随包模型不足：{models}"
    banned = [n for n in names if ".gguf" in n or "ollama" in n.lower() or "blobs" in n]
    assert not banned, f"安装器归档含不该打包的内容：{banned[:5]}"
    return f"{len(names)} 项；payload 主程序/卸载器/Models({len(models)} 文件)齐全；无 ollama/.gguf"


try:
    check("W3-1 安装包体积", c_size)
    check("W3-2 SHA256 与 dist/SHA256.txt 一致", c_sha)
    check(f"W3-3 文件版本 {EXPECTED_VERSION}", c_version)
    check("W3-4 主程序归档内容", c_app_archive)
    check("W3-5 安装器归档内容", c_installer_archive)
finally:
    TMP_APP.unlink(missing_ok=True)

print("=" * 72)
for name, ok, detail in RESULTS:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}：{detail}")
failed = [r for r in RESULTS if not r[1]]
print("=" * 72)
print(f"合计 {len(RESULTS)} 项，PASS {len(RESULTS) - len(failed)} 项，FAIL {len(failed)} 项")
sys.exit(1 if failed else 0)
