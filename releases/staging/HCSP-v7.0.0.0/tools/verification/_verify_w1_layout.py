"""W1 验证：安装器/卸载器对 onedir（_internal）与 onefile 两种载荷的处理。"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app.core.error_log import note_swallowed

from installer import app_installer, uninstaller  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def _restore_vcam() -> None:
    """卸载用例会清理 HKCU 虚拟摄像头注册；测试结束恢复到本机原有状态。"""
    try:
        from app.core import vcam
        vcam.ensure_registered()
    except Exception as exc:
        note_swallowed('tools/verification/_verify_w1_layout.py:23 _restore_vcam', exc)


def check(name: str, fn) -> None:
    try:
        RESULTS.append((name, True, str(fn() or "")))
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))


def make_payload(base: Path, onedir: bool) -> Path:
    payload = base / ("payload_onedir" if onedir else "payload_onefile")
    payload.mkdir(parents=True)
    (payload / app_installer.APP_EXE).write_bytes(b"MZ" + b"0" * 2048)
    (payload / app_installer.UNINSTALL_EXE).write_bytes(b"MZ" + b"0" * 512)
    models = payload / app_installer.MODELS_DIR_NAME
    models.mkdir()
    (models / "versions.json").write_text("{}", "utf-8")
    if onedir:
        internal = payload / "_internal"
        (internal / "PySide6").mkdir(parents=True)
        (internal / "base_library.zip").write_bytes(b"z" * 4096)
        (internal / "PySide6" / "Qt6Core.dll").write_bytes(b"d" * 8192)
    return payload


def run_case(onedir: bool) -> str:
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_w1_"))
    payload = make_payload(tmp, onedir)
    target = tmp / "install"
    saved = app_installer.payload_dir
    app_installer.payload_dir = lambda: payload
    try:
        seen: list[int] = []
        res = app_installer.install(target, shortcuts=False, registry=False,
                                    progress=lambda p, m: seen.append(int(p)))
        expect = "onedir" if onedir else "onefile"
        assert res["layout"] == expect, res
        info = json.loads((target / "install.json").read_text("utf-8"))
        assert info["layout"] == expect, info
        assert (target / app_installer.APP_EXE).is_file()
        assert (target / "Models" / "versions.json").is_file()
        if onedir:
            assert (target / "_internal" / "base_library.zip").is_file()
            assert (target / "_internal" / "PySide6" / "Qt6Core.dll").is_file()
            assert not list(target.rglob("*.new")), "存在未清理的 .new 临时文件"
        else:
            assert not (target / "_internal").exists()
        assert seen and max(seen) >= 90, seen[-3:]
        out = uninstaller.uninstall(target, purge=True)
        assert out["ok"], out
        leftovers = [p.name for p in target.iterdir()] if target.exists() else []
        assert not leftovers, f"卸载残留：{leftovers}"
    finally:
        app_installer.payload_dir = saved
        shutil.rmtree(tmp, ignore_errors=True)
        _restore_vcam()
    return f"layout={expect}；复制/进度/install.json 正确；卸载无残留"


def run_switch_case() -> str:
    """onedir 安装后再装 onefile：旧 _internal 必须被清掉，避免 400 MB 残留。"""
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_w1_switch_"))
    onedir_payload = make_payload(tmp, True)
    onefile_payload = make_payload(tmp, False)
    target = tmp / "install"
    saved = app_installer.payload_dir
    try:
        app_installer.payload_dir = lambda: onedir_payload
        first = app_installer.install(target, shortcuts=False, registry=False)
        assert first["layout"] == "onedir", first
        assert (target / "_internal" / "base_library.zip").is_file()
        app_installer.payload_dir = lambda: onefile_payload
        second = app_installer.install(target, shortcuts=False, registry=False)
        assert second["layout"] == "onefile", second
        info = json.loads((target / "install.json").read_text("utf-8"))
        assert info["layout"] == "onefile", info
        assert not (target / "_internal").exists(), "onedir→onefile 切换后 _internal 残留"
        assert (target / app_installer.APP_EXE).is_file()
    finally:
        app_installer.payload_dir = saved
        shutil.rmtree(tmp, ignore_errors=True)
        _restore_vcam()
    return "onedir→onefile 覆盖安装后 _internal 已清理，install.json 更新为 onefile"


check("W1-1 onedir 载荷安装与卸载", lambda: run_case(True))
check("W1-2 onefile 载荷安装与卸载", lambda: run_case(False))
check("W1-3 onedir→onefile 覆盖安装清理", run_switch_case)

print("=" * 72)
for name, ok, detail in RESULTS:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}：{detail}")
failed = [r for r in RESULTS if not r[1]]
print("=" * 72)
print(f"合计 {len(RESULTS)} 项，PASS {len(RESULTS) - len(failed)} 项，FAIL {len(failed)} 项")
sys.exit(1 if failed else 0)
