"""v5.0.1 真机缺陷修复复验：授权落盘 / 中间产物清理 / 修复开关 / --shot 门禁 / Tk 窗口。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app.core.error_log import note_swallowed

from app.core import auth_config, cache, licensing, paths  # noqa: E402
from installer import app_installer, uninstaller  # noqa: E402

CODE = "ba5a-980C-2d3b-0d3a-A3CB"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        RESULTS.append((name, True, str(fn() or "")))
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))


def make_payload(base: Path) -> Path:
    payload = base / "payload"
    payload.mkdir(parents=True)
    (payload / app_installer.APP_EXE).write_bytes(b"MZ" + b"0" * 2048)
    (payload / app_installer.UNINSTALL_EXE).write_bytes(b"MZ" + b"0" * 512)
    models = payload / app_installer.MODELS_DIR_NAME
    models.mkdir()
    (models / "versions.json").write_text("{}", "utf-8")
    return payload


def case_license() -> str:
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_fix_lic_"))
    payload = make_payload(tmp)
    target = tmp / "install"
    saved = app_installer.payload_dir
    app_installer.payload_dir = lambda: payload
    try:
        app_installer.install(target, shortcuts=False, registry=False,
                              gate=("permanent", CODE))
        lic = target / "Settings" / "license.dat"
        assert lic.is_file() and lic.stat().st_size > 0, "gate 安装后 license.dat 不存在"
        ok, msg = licensing.license_status_at(target)
        assert ok, msg
        bad = tmp / "bad"
        try:
            app_installer.install(bad, shortcuts=False, registry=False,
                                  gate=("permanent", "1111-1111-1111-1111-1111"))
        except RuntimeError as exc:
            note_swallowed('tools/verification/_verify_v501_fixes.py:56 case_license', exc)
        else:
            raise AssertionError("无效永久码未被拒绝")
        assert not (bad / "Settings" / "license.dat").exists(), "无效码却写出了 license"
        return "永久码安装后 license.dat 落盘且 license_status_at 通过；无效码被拒绝"
    finally:
        app_installer.payload_dir = saved
        shutil.rmtree(tmp, ignore_errors=True)


def case_cache() -> str:
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_fix_cache_"))
    out, settings = tmp / "Outputs", tmp / "Settings"
    out.mkdir()
    settings.mkdir()
    art = out / "artifacts_x"
    (art / "segments").mkdir(parents=True)
    (art / "segments" / "seg.mp4").write_bytes(b"x" * 100)
    (out / "result_x.mp4").write_bytes(b"r" * 200)
    (out / "resume_run.json").write_text(json.dumps({"status": "running"}), "utf-8")
    old_out, old_set = paths.OUTPUTS_DIR, paths.SETTINGS_DIR
    paths.OUTPUTS_DIR, paths.SETTINGS_DIR = out, settings
    try:
        cache.clean_artifacts(days=7)
        assert art.exists(), "7 天策略误删了新 artifacts"
        res = cache.clean_artifacts(days=0)
        assert not art.exists(), "立即清理未删除 artifacts"
        assert (out / "result_x.mp4").exists(), "最终结果被误删"
        assert (out / "resume_run.json").exists(), "可续跑任务被误删"
        assert res["days"] == 0 and res["removed_files"] >= 1
        return f"days=7 保留新产物；days=0 清理 {res['removed_files']} 个文件且保留结果/续跑"
    finally:
        paths.OUTPUTS_DIR, paths.SETTINGS_DIR = old_out, old_set
        shutil.rmtree(tmp, ignore_errors=True)
def case_restore() -> str:
    from app.ui.ai_page import apply_restore_constraint
    plan = {"restore": False, "steps": [
        {"engine": "swap_faces"}, {"engine": "evaluate_quality"}]}
    assert apply_restore_constraint(plan, True) is True
    assert plan["restore"] is True
    engines = [s["engine"] for s in plan["steps"]]
    assert engines.count("restore_faces") == 1
    assert engines.index("restore_faces") < engines.index("evaluate_quality")
    apply_restore_constraint(plan, True)
    assert [s["engine"] for s in plan["steps"]].count("restore_faces") == 1
    assert apply_restore_constraint({"restore": False, "steps": []}, False) is False
    return "restore 开关并入计划、位置在质评前、不重复插入、关闭时保持原值"


def case_shot_gate() -> str:
    import app.main as main_mod
    assert main_mod.shot_mode_enabled(["--shot", "x.png"]) is True
    had = getattr(sys, "frozen", None)
    sys.frozen = True  # type: ignore[attr-defined]
    old = os.environ.pop(main_mod.SHOT_ENV, None)
    try:
        assert main_mod.shot_mode_enabled(["--shot", "x.png"]) is False
        os.environ[main_mod.SHOT_ENV] = "1"
        assert main_mod.shot_mode_enabled(["--shot", "x.png"]) is True
        assert main_mod.shot_mode_enabled([]) is False
    finally:
        os.environ.pop(main_mod.SHOT_ENV, None)
        if old is not None:
            os.environ[main_mod.SHOT_ENV] = old
        if had is None:
            del sys.frozen  # type: ignore[attr-defined]
        else:
            sys.frozen = had  # type: ignore[attr-defined]
    return "打包版 --shot 需环境变量；源码运行保持允许"


def _tk_available() -> bool:
    try:
        import tkinter as tk
        root = tk.Tk()
        root.destroy()
        return True
    except Exception:
        return False


def case_uninstaller_ui() -> str:
    if not _tk_available():
        raise RuntimeError("当前环境无 Tk 显示，需真机复验")
    ui = uninstaller.UninstallUI(ROOT)
    ui.root.update_idletasks()
    ui.root.update()
    assert ui.purge.get() is False
    ui.root.destroy()
    return "卸载器界面可构建，BooleanVar 在 Tk() 之后创建"


def case_installer_button() -> str:
    if not _tk_available():
        raise RuntimeError("当前环境无 Tk 显示，需真机复验")
    ui = app_installer.InstallerUI()
    ui.root.update_idletasks()
    ui.root.update()
    win_h = ui.root.winfo_height()
    top = ui.verify_btn.winfo_rooty() - ui.root.winfo_rooty()
    bottom = top + ui.verify_btn.winfo_height()
    mapped = bool(ui.verify_btn.winfo_ismapped())
    ui.root.destroy()
    assert mapped and bottom <= win_h, f"按钮被裁切 mapped={mapped} bottom={bottom} h={win_h}"
    return f"验证并安装按钮完整可见（bottom={bottom} / window={win_h}）"


def case_uninstall_scope() -> str:
    """临时目录卸载不得删除本机真实安装的 HKCU 登记与快捷方式。"""
    tmp = Path(tempfile.mkdtemp(prefix="hcsp_fix_uninst_"))
    real = tmp / "real_install"
    other = tmp / "other_install"
    real.mkdir()
    other.mkdir()
    link = tmp / "fake.lnk"
    link.write_bytes(b"lnk")
    calls: list[str] = []
    saved = (uninstaller._registered_target, uninstaller.shortcut_paths,
             uninstaller._delete_tree, uninstaller._remove_vcam_registration)
    try:
        uninstaller._registered_target = lambda: str(real)
        uninstaller.shortcut_paths = lambda: [link]
        uninstaller._delete_tree = lambda key: calls.append("reg")
        uninstaller._remove_vcam_registration = lambda: None
        uninstaller.uninstall(other)
        assert link.exists(), "临时目录卸载删除了真实安装的快捷方式"
        assert "reg" not in calls, "临时目录卸载删除了真实安装的 HKCU 登记"
        uninstaller.uninstall(real)
        assert not link.exists(), "卸载真实目录时快捷方式未删除"
        assert "reg" in calls, "卸载真实目录时 HKCU 登记未删除"
        return "注册表/快捷方式仅在 InstallLocation 与目标一致时清理"
    finally:
        (uninstaller._registered_target, uninstaller.shortcut_paths,
         uninstaller._delete_tree, uninstaller._remove_vcam_registration) = saved
        shutil.rmtree(tmp, ignore_errors=True)


def case_totp() -> str:
    declared = auth_config.get_totp_secret_base32()
    assert len(declared) == 32, f"Base32 密钥长度应为 32，实际 {len(declared)}"
    assert licensing.totp_secret_base32() == declared, "生效密钥与 auth_config 常量不一致"
    at = 1_700_000_000.0
    code = licensing.current_totp(at)
    assert len(code) == 6 and code.isdigit(), code
    assert licensing.verify_totp(code, at), "current_totp 生成的码未通过 verify_totp"
    assert not licensing.verify_totp("000000", at), "错误码被放行"
    assert 1 <= licensing.totp_seconds_left(at) <= licensing.TOTP_PERIOD
    return f"当前码 {code}（固定时刻）可校验，倒计时 {licensing.totp_seconds_left(at)}s"


check("FIX-8 TOTP 当前码与校验一致", case_totp)
check("FIX-1 永久码安装授权落盘并自检", case_license)
check("FIX-2 中间产物立即清理与保留规则", case_cache)
check("FIX-3 修复开关并入 AI 计划", case_restore)
check("FIX-4 --shot 打包版门禁", case_shot_gate)
check("FIX-5 卸载器界面可启动", case_uninstaller_ui)
check("FIX-6 安装器按钮完整可见", case_installer_button)
check("FIX-7 卸载作用域隔离", case_uninstall_scope)

print("=" * 72)
for name, ok, detail in RESULTS:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}：{detail}")
failed = [r for r in RESULTS if not r[1]]
print("=" * 72)
print(f"合计 {len(RESULTS)} 项，PASS {len(RESULTS) - len(failed)} 项，FAIL {len(failed)} 项")
sys.exit(1 if failed else 0)