# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

ROOT = Path(SPECPATH).parent
PACKAGING = ROOT / "packaging"
PAYLOAD = ROOT / "build_payload"

datas = [
    (str(PAYLOAD / "夜灵 AI Face Studio.exe"), "payload"),
    (str(PAYLOAD / "卸载.exe"), "payload"),
    (str(ROOT / "app" / "resources" / "icon.png"), "app/resources"),
    (str(ROOT / "app" / "resources" / "功能说明书.html"), "app/resources"),
]
# onedir 形态：主程序依赖目录随载荷一起打包（onefile 包没有该目录）。
if (PAYLOAD / "_internal").is_dir():
    datas.append((str(PAYLOAD / "_internal"), "payload/_internal"))
# 人脸合成模型随安装载荷一起打包；Ollama 与 Ollama 大模型不在此列。
if (PAYLOAD / "Models").is_dir():
    datas.append((str(PAYLOAD / "Models"), "payload/Models"))
hiddenimports = [
    "app.core.licensing",
    "app.core.auth_config",
    "app.core.secret_store",
    "app.core.paths",
    "app.core.help_doc",
]
excludes = [
    "PySide6", "cv2", "numpy", "onnxruntime", "onnx", "PIL",
    "pyvirtualcam", "imageio_ffmpeg", "pygrabber", "comtypes",
]

a = Analysis(
    [str(ROOT / "installer" / "app_installer.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="夜灵 AI Face Studio 安装程序",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(PACKAGING / "yl.ico"),
    version=str(PACKAGING / "version_installer.txt"),
)
