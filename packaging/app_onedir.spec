# -*- mode: python ; coding: utf-8 -*-
# onedir 形态：主程序 exe + _internal/ 依赖目录，启动不再解包到临时目录。
# 与 app.spec（onefile）共用数据/隐藏导入/排除清单，两者可互相替换。
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
APP = ROOT / "app"
RES = APP / "resources"
PACKAGING = ROOT / "packaging"

datas = [
    (str(RES / "icon.png"), "app/resources"),
    (str(RES / "icon_256.png"), "app/resources"),
    (str(RES / "icon_64.png"), "app/resources"),
    (str(RES / "功能说明书.html"), "app/resources"),
    (str(RES / "certs"), "app/resources/certs"),
    (str(RES / "icons"), "app/resources/icons"),
    (str(RES / "licenses"), "app/resources/licenses"),
    (str(ROOT / "assets" / "demo"), "assets/demo"),
    (str(ROOT / "vendor" / "obs-virtualcam"), "vendor/obs-virtualcam"),
]
datas += collect_data_files("imageio_ffmpeg")

hiddenimports = collect_submodules("app") + [
    "PySide6.QtSvg",  # v6.2.5：导航 SVG 单色图标（theme.nav_icon）
    "pygrabber",
    "pygrabber.dshow_graph",
    "comtypes",
    "comtypes.stream",
]
excludes = [
    "tkinter", "PIL", "torch", "mediapipe", "insightface", "matplotlib",
    "pandas", "scipy", "pytest", "IPython", "pyvirtualcam",
]

a = Analysis(
    [str(APP / "main.py")],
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
    [],
    exclude_binaries=True,  # onedir 关键：二进制/DLL 交给 COLLECT，不打进单文件
    name="夜灵 AI Face Studio",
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
    version=str(PACKAGING / "version_app.txt"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="夜灵 AI Face Studio",
)
