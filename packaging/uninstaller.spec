# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

ROOT = Path(SPECPATH).parent
PACKAGING = ROOT / "packaging"

datas = [
    (str(ROOT / "app" / "resources" / "icon.png"), "app/resources"),
]
hiddenimports = [
    "app.core.licensing",
    "app.core.auth_config",
    "app.core.secret_store",
]
excludes = [
    "PySide6", "cv2", "numpy", "onnxruntime", "onnx", "PIL",
    "pyvirtualcam", "imageio_ffmpeg", "pygrabber", "comtypes",
]

a = Analysis(
    [str(ROOT / "installer" / "uninstaller.py")],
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
    name="卸载",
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
    version=str(PACKAGING / "version_uninstaller.txt"),
)
